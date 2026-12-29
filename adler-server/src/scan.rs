//! Per-scan state: the live broadcast channel + the final aggregate.
//!
//! A scan is started in the background via [`worker`]. Outcomes flow
//! into [`ScanHandle::outcomes_snapshot`] in append-only order; each push fans
//! out an index notification on [`ScanHandle::subscribe`] so SSE subscribers
//! can stream them as they arrive. When the executor finishes, the
//! aggregate is published in [`ScanHandle::finished`] and waiters
//! parked on [`ScanHandle::wait_done`] are released.

use std::fmt;
use std::path::PathBuf;
use std::sync::{Arc, OnceLock};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use adler_core::{
    CheckOutcome, Client, ExecutorOptions, IdentityCluster, MatchKind, Site, Username,
    build_identity_clusters, executor,
};
use serde::{Deserialize, Serialize};
use tokio::sync::{RwLock, broadcast, watch};

use crate::commit::{EditError, StorageStatus};
use crate::persist::{self, PersistedScan, ScanRequestContext};

/// Identifier for a running or finished scan.
///
/// Short alphanumeric token (12 chars, ~71 bits of entropy) suitable
/// for URLs. Not a cryptographic identifier — it is a *capability* in
/// the sense that knowing the ID lets you read scan results, so it is
/// random enough not to be guessable in a single-process session, but
/// no replacement for proper auth if the server is ever exposed
/// publicly (it isn't, by default — see [`crate::AppConfig`]).
#[derive(Debug, Clone, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(transparent)]
pub struct ScanId(String);

impl ScanId {
    /// Mint a fresh random ID using the workspace `fastrand` PRNG.
    #[must_use]
    pub fn new() -> Self {
        const ALPHABET: &[u8] = b"abcdefghijklmnopqrstuvwxyz0123456789";
        let mut s = String::with_capacity(12);
        for _ in 0..12 {
            let idx = fastrand::usize(..ALPHABET.len());
            s.push(char::from(ALPHABET[idx]));
        }
        Self(s)
    }

    /// Borrow the ID as a string slice.
    #[must_use]
    pub fn as_str(&self) -> &str {
        &self.0
    }
}

impl Default for ScanId {
    fn default() -> Self {
        Self::new()
    }
}

impl fmt::Display for ScanId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl From<String> for ScanId {
    fn from(s: String) -> Self {
        Self(s)
    }
}

/// Aggregate published once a scan finishes.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FinishedScan {
    /// Counts by verdict.
    pub summary: Summary,
    /// All outcomes, in completion order (same order as the live stream).
    pub outcomes: Vec<CheckOutcome>,
    /// Deterministic identity candidates derived from found outcomes
    /// with structured profile evidence.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub identity_clusters: Vec<IdentityCluster>,
    /// Wall-clock duration of the whole scan, milliseconds.
    pub elapsed_ms: u64,
}

impl From<PersistedScan> for FinishedScan {
    fn from(scan: PersistedScan) -> Self {
        Self {
            summary: scan.summary,
            outcomes: scan.outcomes,
            identity_clusters: scan.identity_clusters,
            elapsed_ms: scan.elapsed_ms,
        }
    }
}

impl FinishedScan {
    pub(crate) fn from_outcomes(
        username: &str,
        outcomes: Vec<CheckOutcome>,
        elapsed_ms: u64,
    ) -> Self {
        let summary = Summary::from_outcomes(&outcomes);
        let identity_clusters = build_identity_clusters(username, &outcomes);
        Self {
            summary,
            outcomes,
            identity_clusters,
            elapsed_ms,
        }
    }
}

/// Verdict counts for a finished scan.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Summary {
    /// Sites where the account exists.
    pub found: usize,
    /// Sites where the account doesn't exist.
    pub not_found: usize,
    /// Sites with inconclusive verdicts.
    pub uncertain: usize,
}

impl Summary {
    /// Tally verdicts from a slice of outcomes.
    #[must_use]
    pub fn from_outcomes(outcomes: &[CheckOutcome]) -> Self {
        let mut s = Self::default();
        for o in outcomes {
            match o.kind {
                MatchKind::Found => s.found += 1,
                MatchKind::NotFound => s.not_found += 1,
                MatchKind::Uncertain => s.uncertain += 1,
            }
        }
        s
    }

    /// Total number of probed sites.
    #[must_use]
    pub const fn total(&self) -> usize {
        self.found + self.not_found + self.uncertain
    }
}

/// Live state of one scan.
///
/// All fields are `Arc<…>` because handles are shared between the
/// background scan task and any number of HTTP request handlers.
#[derive(Debug, Clone)]
pub struct ScanHandle {
    inner: Arc<Inner>,
}

#[derive(Debug, Copy, Clone, PartialEq, Eq)]
enum Phase {
    Running,
    // Completion owns the result from here, including any disk write.
    Committing,
    Finished,
    Cancelled(Duration),
}

impl Phase {
    const fn terminal(self) -> bool {
        matches!(self, Self::Finished | Self::Cancelled(_))
    }
}

#[derive(Debug)]
struct Inner {
    username: String,
    request_context: Option<ScanRequestContext>,
    site_count: usize,
    started_at: Instant,
    created_at_ms: u64,
    outcomes: RwLock<Vec<CheckOutcome>>,
    #[cfg(test)]
    stream_copies: std::sync::atomic::AtomicUsize,
    // A subscriber that started during the run must drain the same
    // revision even if a retry completes before it reads the terminal event.
    initial: OnceLock<(Arc<FinishedScan>, StorageStatus)>,
    finished: RwLock<Option<Arc<FinishedScan>>>,
    // Broadcast carries the *index* of a newly appended outcome rather
    // than the outcome itself — subscribers re-read from `outcomes` so
    // a slow subscriber that misses a notification can still resync by
    // re-snapshotting on the next event.
    tx: broadcast::Sender<usize>,
    phase: watch::Sender<Phase>,
}

impl ScanHandle {
    /// Construct an empty handle ready to accept outcomes.
    ///
    /// `site_count` is the size of the site list this scan will run
    /// against — surfaced through [`Self::site_count`] so the UI can
    /// render `423 / 1890` progress without holding open an SSE
    /// stream. `outcome_buffer` sizes the broadcast ring buffer; a
    /// value substantially larger than `site_count` is fine — the cost
    /// is one `Arc<…>` slot per buffered notification.
    #[must_use]
    pub fn new(username: impl Into<String>, site_count: usize, outcome_buffer: usize) -> Self {
        Self::new_with_context(username, site_count, outcome_buffer, None)
    }

    pub(crate) fn new_with_context(
        username: impl Into<String>,
        site_count: usize,
        outcome_buffer: usize,
        request_context: Option<ScanRequestContext>,
    ) -> Self {
        let (tx, _) = broadcast::channel(outcome_buffer.max(1));
        let created_at_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |d| u64::try_from(d.as_millis()).unwrap_or(u64::MAX));
        Self {
            inner: Arc::new(Inner {
                username: username.into(),
                request_context,
                site_count,
                started_at: Instant::now(),
                created_at_ms,
                outcomes: RwLock::new(Vec::new()),
                #[cfg(test)]
                stream_copies: std::sync::atomic::AtomicUsize::new(0),
                initial: OnceLock::new(),
                finished: RwLock::new(None),
                tx,
                phase: watch::channel(Phase::Running).0,
            }),
        }
    }

    /// Use the original scan scope for reports even if the catalog has changed.
    pub(crate) fn snapshot_for_storage(
        &self,
        scan_id: ScanId,
        finished: FinishedScan,
    ) -> PersistedScan {
        let mut snapshot = PersistedScan::from_finished(
            scan_id,
            self.username().to_owned(),
            self.site_count(),
            self.created_at_ms(),
            finished,
        );
        snapshot
            .request_context
            .clone_from(&self.inner.request_context);
        snapshot
    }

    /// Username being scanned (for display / debugging).
    #[must_use]
    pub fn username(&self) -> &str {
        &self.inner.username
    }

    /// Total number of sites this scan will / did probe.
    #[must_use]
    pub fn site_count(&self) -> usize {
        self.inner.site_count
    }

    /// Wall-clock time since the handle was created.
    #[must_use]
    pub fn elapsed(&self) -> Duration {
        let phase = *self.inner.phase.borrow();
        match phase {
            Phase::Cancelled(elapsed) => elapsed,
            _ => self.inner.started_at.elapsed(),
        }
    }

    /// Unix epoch milliseconds when this handle was constructed. Used
    /// by the history endpoint so the UI can render relative times.
    #[must_use]
    pub fn created_at_ms(&self) -> u64 {
        self.inner.created_at_ms
    }

    /// Snapshot of outcomes recorded so far. Cheap clone — `Vec` deep-clones
    /// only the small number of strings inside each [`CheckOutcome`].
    pub async fn outcomes_snapshot(&self) -> Vec<CheckOutcome> {
        if let Some(finished) = self.inner.finished.read().await.as_ref() {
            return finished.outcomes.clone();
        }
        self.live_rows().await
    }

    /// Take phase and partial rows under one read lock so a cancellation
    /// cannot label an older prefix as a terminal snapshot.
    pub(crate) async fn partial_snapshot(&self) -> (crate::ExecutionCounts, Vec<CheckOutcome>) {
        let rows = self.inner.outcomes.read().await;
        (self.partial_execution(&rows), rows.clone())
    }

    pub(crate) async fn partial_counts(&self) -> crate::ExecutionCounts {
        self.partial_execution(&self.inner.outcomes.read().await)
    }

    fn partial_execution(&self, rows: &[CheckOutcome]) -> crate::ExecutionCounts {
        crate::ExecutionCounts::derive(
            self.site_count(),
            self.inner
                .request_context
                .as_ref()
                .and_then(|scope| scope.catalog_size),
            rows,
            if self.is_cancelled() {
                crate::ExecutionStatus::Interrupted
            } else {
                crate::ExecutionStatus::Running
            },
        )
    }

    pub(crate) async fn live_rows(&self) -> Vec<CheckOutcome> {
        self.live_suffix(0).await
    }

    /// Each subscription advances its own cursor in this append-only log.
    /// Release the read lock before serializing or waiting on a client.
    pub(crate) async fn live_suffix(&self, from: usize) -> Vec<CheckOutcome> {
        let rows = self.inner.outcomes.read().await[from..].to_vec();
        #[cfg(test)]
        self.inner
            .stream_copies
            .fetch_add(rows.len(), std::sync::atomic::Ordering::Relaxed);
        rows
    }

    #[cfg(test)]
    pub(crate) fn stream_copies(&self) -> usize {
        self.inner
            .stream_copies
            .load(std::sync::atomic::Ordering::Relaxed)
    }

    pub(crate) fn terminal_snapshot(&self, id: ScanId) -> Option<(PersistedScan, StorageStatus)> {
        let (finished, storage) = self.initial()?;
        #[cfg(test)]
        self.inner.stream_copies.fetch_add(
            finished.outcomes.len(),
            std::sync::atomic::Ordering::Relaxed,
        );
        Some((self.snapshot_for_storage(id, finished.clone()), storage))
    }

    pub(crate) fn initial(&self) -> Option<(&FinishedScan, StorageStatus)> {
        self.inner
            .initial
            .get()
            .map(|(scan, status)| (scan.as_ref(), *status))
    }

    /// Final aggregate, once the scan has completed. `None` while running.
    pub async fn finished(&self) -> Option<FinishedScan> {
        self.inner.finished.read().await.as_deref().cloned()
    }

    /// Whether a complete aggregate is available.
    #[must_use]
    pub fn is_finished_now(&self) -> bool {
        *self.inner.phase.borrow() == Phase::Finished
    }

    /// Cancelled scans have no final aggregate.
    #[must_use]
    pub fn is_cancelled(&self) -> bool {
        matches!(*self.inner.phase.borrow(), Phase::Cancelled(_))
    }

    pub(crate) fn is_terminal(&self) -> bool {
        self.inner.phase.borrow().terminal()
    }

    fn claim(&self, next: Phase) -> bool {
        self.inner.phase.send_if_modified(|phase| {
            if *phase != Phase::Running {
                return false;
            }
            *phase = next;
            true
        })
    }

    pub(crate) fn cancel(&self) -> bool {
        self.claim(Phase::Cancelled(self.inner.started_at.elapsed()))
    }

    /// The worker has exited. A panic or an early return must not
    /// strand waiters, even if it happened during finalization.
    pub(crate) fn retire(&self) {
        self.inner.phase.send_if_modified(|phase| {
            if phase.terminal() {
                return false;
            }
            *phase = Phase::Cancelled(self.inner.started_at.elapsed());
            true
        });
    }

    /// Subscribe to "new outcome appended at index N" notifications.
    /// Combine with [`Self::outcomes_snapshot`] for "replay then live" semantics.
    #[must_use]
    pub fn subscribe(&self) -> broadcast::Receiver<usize> {
        self.inner.tx.subscribe()
    }

    /// Wait for success or cancellation. A watch subscription observes
    /// terminal states even if the transition preceded the first poll.
    pub async fn wait_done(&self) {
        let mut phases = self.inner.phase.subscribe();
        let _ = phases.wait_for(|phase| phase.terminal()).await;
    }

    async fn append(&self, outcome: CheckOutcome) {
        let mut buf = self.inner.outcomes.write().await;
        let phase = self.inner.phase.borrow();
        if *phase != Phase::Running {
            return;
        }
        let idx = buf.len();
        buf.push(outcome);
        drop(phase);
        drop(buf);
        // Broadcast send is non-blocking; an `Err` means no live
        // subscribers, which is fine — `outcomes_snapshot` still works.
        let _ = self.inner.tx.send(idx);
    }

    /// Bulk-append outcomes carried over from a previous scan run
    /// (the overlap subset on a refilter). Used to pre-populate a
    /// handle before [`worker`] starts probing the rest, so the SSE
    /// stream a subscriber attaches to surfaces the carried-over
    /// outcomes immediately. Acquires one write-lock and emits one
    /// broadcast per outcome so subscribers see them as ordinary
    /// `index N appended` events.
    // The write lock is held for the whole bulk-insert deliberately
    // so subscribers never see a half-populated buffer; the
    // "tighten the drop" nursery lint would defeat that.
    #[allow(clippy::significant_drop_tightening)]
    pub(crate) async fn extend_outcomes(&self, carried: Vec<CheckOutcome>) {
        if carried.is_empty() {
            return;
        }
        let mut buf = self.inner.outcomes.write().await;
        for outcome in carried {
            let idx = buf.len();
            buf.push(outcome);
            let _ = self.inner.tx.send(idx);
        }
    }

    #[cfg(test)]
    pub(crate) async fn publish(&self, finished: FinishedScan) {
        if self.claim(Phase::Committing) {
            self.complete(finished, StorageStatus::Ephemeral).await;
        }
    }

    async fn complete(&self, finished: FinishedScan, storage: StorageStatus) {
        let mut aggregate = self.inner.finished.write().await;
        let finished = Arc::new(finished);
        self.inner
            .initial
            .set((finished.clone(), storage))
            .expect("only one commit wins");
        *aggregate = Some(finished);
        self.inner.phase.send_replace(Phase::Finished);
        drop(aggregate);
    }

    /// Publish locally only once the file replacement succeeds. The lock
    /// also prevents two local completions being published in reverse order.
    #[allow(clippy::significant_drop_tightening)]
    pub(crate) async fn edit_saved(
        &self,
        dir: &std::path::Path,
        id: ScanId,
        base: String,
        new: CheckOutcome,
    ) -> Result<PersistedScan, EditError> {
        let mut guard = self.inner.finished.write().await;
        let updated = crate::commit::retry(dir, id, base, new).await?;
        *guard = Some(Arc::new(updated.clone().into()));
        Ok(updated)
    }

    /// Compare and publish a new memory-only revision. A persisted edit uses
    /// the same check against its authoritative file instead.
    #[allow(clippy::significant_drop_tightening)]
    pub(crate) async fn replace_outcome(
        &self,
        id: ScanId,
        base: &str,
        new: CheckOutcome,
    ) -> Result<PersistedScan, EditError> {
        let mut guard = self.inner.finished.write().await;
        let current = guard.as_deref().ok_or(EditError::Missing)?;
        let mut updated = self.snapshot_for_storage(id, current.clone());
        updated.edit_row(base, new)?;
        *guard = Some(Arc::new(updated.clone().into()));
        Ok(updated)
    }
}

/// Optional persistence context handed to [`worker`]: when present, the
/// finished scan is written to `<dir>/<scan_id>.json` before the `done`
/// event fires — so a UI refresh right after completion can reload the
/// scan from disk.
#[derive(Debug, Clone)]
pub(crate) struct PersistContext {
    pub scan_id: ScanId,
    pub dir: Arc<PathBuf>,
}

/// Construct the future before admission. Only `AppState` may spawn it.
pub(crate) async fn worker(
    handle: ScanHandle,
    client: Arc<Client>,
    sites: Arc<[Site]>,
    username: Username,
    options: ExecutorOptions,
    persist_ctx: Option<PersistContext>,
) {
    run(handle, &client, &sites, &username, options, persist_ctx).await;
}

async fn run(
    handle: ScanHandle,
    client: &Client,
    sites: &[Site],
    username: &Username,
    options: ExecutorOptions,
    persist_ctx: Option<PersistContext>,
) {
    let Ok(()) = executor::run_with_sink(client, sites, username, options, |row| async {
        handle.append(row).await;
        Ok::<_, std::convert::Infallible>(())
    })
    .await;

    // The live buffer includes carried and fresh rows in presentation order.
    let all_outcomes = handle.outcomes_snapshot().await;
    let elapsed_ms = u64::try_from(handle.elapsed().as_millis()).unwrap_or(u64::MAX);
    let finished = FinishedScan::from_outcomes(username.as_str(), all_outcomes, elapsed_ms);

    // A cancellation that won the race must prevent even the first write.
    if !handle.claim(Phase::Committing) {
        return;
    }

    // Persist before publishing the `done` event so a UI that refreshes
    // immediately after seeing `done` still finds the scan on disk.
    let storage = if let Some(ctx) = &persist_ctx {
        let snapshot = handle.snapshot_for_storage(ctx.scan_id.clone(), finished.clone());
        if let Err(err) = persist::create(&ctx.dir, snapshot).await {
            tracing::warn!(error = %err, scan_id = %ctx.scan_id, "failed to persist scan");
            StorageStatus::WriteFailed
        } else {
            match persist::try_prune(&ctx.dir, persist::MAX_PERSISTED_SCANS).await {
                Ok(0) => {}
                Ok(removed) => tracing::debug!(removed, "pruned older persisted scans"),
                Err(error) => tracing::warn!(%error, "scan saved but history maintenance failed"),
            }
            StorageStatus::Saved
        }
    } else {
        StorageStatus::Ephemeral
    };

    handle.complete(finished, storage).await;
}

#[cfg(test)]
mod tests {
    use super::*;
    use adler_core::{ProfileEvidence, UncertainReason};

    fn outcome(name: &str, kind: MatchKind) -> CheckOutcome {
        CheckOutcome {
            provenance: None,
            site: name.into(),
            url: format!("https://{name}.example/u"),
            kind,
            reason: matches!(kind, MatchKind::Uncertain)
                .then_some(UncertainReason::Other("test".into())),
            elapsed_ms: 1,
            enrichment: std::collections::BTreeMap::new(),
            evidence: Vec::new(),
            profile_evidence: Vec::new(),
            confidence: adler_core::ConfidenceScore::default(),
            transport: None,
            escalations: 0,
        }
    }

    fn found_with_website(site: &str, website: &str) -> CheckOutcome {
        let mut outcome = outcome(site, MatchKind::Found);
        outcome
            .profile_evidence
            .push(ProfileEvidence::from_enrichment(
                site,
                &outcome.url,
                "website",
                website,
            ));
        outcome
    }

    #[test]
    fn summary_tallies_by_verdict() {
        let s = Summary::from_outcomes(&[
            outcome("a", MatchKind::Found),
            outcome("b", MatchKind::NotFound),
            outcome("c", MatchKind::NotFound),
            outcome("d", MatchKind::Uncertain),
        ]);
        assert_eq!(s.found, 1);
        assert_eq!(s.not_found, 2);
        assert_eq!(s.uncertain, 1);
        assert_eq!(s.total(), 4);
    }

    #[test]
    fn scan_id_is_url_safe_and_random() {
        let a = ScanId::new();
        let b = ScanId::new();
        assert_eq!(a.as_str().len(), 12);
        assert!(
            a.as_str()
                .chars()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit()),
        );
        // Birthday-collision probability on two 71-bit IDs is negligible.
        assert_ne!(a, b);
    }

    #[test]
    fn finished_scan_includes_identity_clusters() {
        let finished = FinishedScan::from_outcomes(
            "alice",
            vec![
                found_with_website("GitHub", "https://alice.dev"),
                found_with_website("GitLab", "https://alice.dev"),
            ],
            42,
        );

        assert_eq!(finished.summary.found, 2);
        assert_eq!(finished.identity_clusters.len(), 1);
        assert_eq!(finished.identity_clusters[0].members.len(), 2);
    }

    #[tokio::test]
    async fn append_publishes_to_subscribers_and_history() {
        let handle = ScanHandle::new("alice", 2, 16);
        let mut rx = handle.subscribe();

        handle.append(outcome("GitHub", MatchKind::Found)).await;
        handle.append(outcome("GitLab", MatchKind::NotFound)).await;

        // History was recorded in order.
        let snap = handle.outcomes_snapshot().await;
        assert_eq!(snap.len(), 2);
        assert_eq!(snap[0].site, "GitHub");
        assert_eq!(snap[1].site, "GitLab");

        // Indices were broadcast in order.
        assert_eq!(rx.recv().await.unwrap(), 0);
        assert_eq!(rx.recv().await.unwrap(), 1);
    }

    #[tokio::test]
    async fn refilter_preserves_live_order_and_counts_in_history() {
        const URL_TEMPLATE: &str = "http://127.0.0.1:1/{username}";
        let client = Client::builder().build().unwrap();
        // The username is rejected locally before any HTTP request.
        let fresh: Site = serde_json::from_value(serde_json::json!({
            "name": "fresh",
            "url": URL_TEMPLATE,
            "regex_check": "^[0-9]+$",
            "signals": [{"kind": "status_found", "codes": [200]}]
        }))
        .unwrap();
        let username = Username::new("fixture").unwrap();
        let retained = vec![
            outcome("previous-b", MatchKind::Found),
            outcome("previous-a", MatchKind::NotFound),
        ];
        let pending = std::slice::from_ref(&fresh);
        for (carried, sites, expected) in [
            (vec![], pending, vec!["fresh"]),
            (
                retained.clone(),
                pending,
                vec!["previous-b", "previous-a", "fresh"],
            ),
            (retained, &[][..], vec!["previous-b", "previous-a"]),
        ] {
            let dir = tempfile::tempdir().unwrap();
            let id = ScanId::new();
            let handle = ScanHandle::new("fixture", expected.len(), 4);
            let has_retained = usize::from(!carried.is_empty());
            handle.extend_outcomes(carried).await;

            run(
                handle.clone(),
                &client,
                sites,
                &username,
                ExecutorOptions::default(),
                Some(PersistContext {
                    scan_id: id.clone(),
                    dir: Arc::new(dir.path().to_owned()),
                }),
            )
            .await;

            let live = handle.outcomes_snapshot().await;
            let finished = handle.finished().await.unwrap();
            let saved = persist::load(dir.path(), &id).await.unwrap();
            for rows in [&live, &finished.outcomes, &saved.outcomes] {
                let names: Vec<_> = rows.iter().map(|row| row.site.as_str()).collect();
                assert_eq!(names, expected);
            }
            assert_eq!(saved.site_count, expected.len());
            for summary in [finished.summary, saved.summary] {
                assert_eq!(summary.total(), expected.len());
                assert_eq!(summary.found, has_retained);
                assert_eq!(summary.not_found, has_retained);
                assert_eq!(summary.uncertain, sites.len());
            }
        }
    }

    #[tokio::test]
    async fn publish_releases_wait_done_and_exposes_finished() {
        let handle = ScanHandle::new("alice", 1, 4);

        let waiter = {
            let h = handle.clone();
            tokio::spawn(async move { h.wait_done().await })
        };

        // Give the waiter a chance to park.
        tokio::task::yield_now().await;

        handle
            .publish(FinishedScan::from_outcomes(
                "alice",
                vec![outcome("GitHub", MatchKind::Found)],
                42,
            ))
            .await;

        waiter.await.unwrap();
        let f = handle.finished().await.expect("finished");
        assert_eq!(f.summary.found, 1);
        assert_eq!(f.elapsed_ms, 42);
        assert_eq!(f.outcomes.len(), 1);
    }

    #[tokio::test]
    async fn wait_done_returns_immediately_if_already_finished() {
        let handle = ScanHandle::new("alice", 1, 4);
        handle
            .publish(FinishedScan::from_outcomes("alice", Vec::new(), 0))
            .await;
        // Should not deadlock — the fast path checks `finished` first.
        tokio::time::timeout(Duration::from_millis(100), handle.wait_done())
            .await
            .expect("wait_done must return immediately when already finished");
    }

    #[tokio::test]
    async fn replace_outcome_recomputes_identity_clusters() {
        let handle = ScanHandle::new("alice", 2, 4);
        handle
            .publish(FinishedScan::from_outcomes(
                "alice",
                vec![
                    found_with_website("GitHub", "https://alice.dev"),
                    outcome("GitLab", MatchKind::NotFound),
                ],
                10,
            ))
            .await;

        let mut finished = handle.finished().await.expect("finished");
        assert_eq!(finished.identity_clusters, []);

        let id = ScanId::new();
        let revision = handle
            .snapshot_for_storage(id.clone(), finished.clone())
            .revision();
        handle
            .replace_outcome(
                id,
                &revision,
                found_with_website("GitLab", "https://alice.dev"),
            )
            .await
            .unwrap();
        assert_eq!(handle.outcomes_snapshot().await[1].kind, MatchKind::Found);
        assert_eq!(
            handle.initial().unwrap().0.outcomes[1].kind,
            MatchKind::NotFound
        );

        finished = handle.finished().await.expect("finished");
        assert_eq!(finished.summary.found, 2);
        assert_eq!(finished.identity_clusters.len(), 1);
        assert_eq!(finished.identity_clusters[0].members.len(), 2);
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn competing_cancel_and_completion_agree_with_waiters_and_disk() {
        let dir = tempfile::tempdir().unwrap();
        let client = Client::builder().build().unwrap();
        let username = Username::new("fixture").unwrap();
        let handle = ScanHandle::new("fixture", 0, 1);
        let id = ScanId::new();
        let barrier = Arc::new(tokio::sync::Barrier::new(2));
        let other = handle.clone();
        let ready = barrier.clone();
        let cancel = tokio::spawn(async move {
            ready.wait().await;
            other.cancel()
        });
        let mut first = Box::pin(handle.wait_done());
        let mut second = Box::pin(handle.wait_done());
        assert!(futures::poll!(&mut first).is_pending());
        assert!(futures::poll!(&mut second).is_pending());
        barrier.wait().await;
        run(
            handle.clone(),
            &client,
            &[],
            &username,
            ExecutorOptions::default(),
            Some(PersistContext {
                scan_id: id.clone(),
                dir: Arc::new(dir.path().to_owned()),
            }),
        )
        .await;
        let cancelled = cancel.await.unwrap();
        assert!(futures::poll!(&mut first).is_ready());
        assert!(futures::poll!(&mut second).is_ready());
        assert_eq!(handle.is_cancelled(), cancelled);
        assert_eq!(handle.finished().await.is_some(), !cancelled);
        assert_eq!(persist::load(dir.path(), &id).await.is_some(), !cancelled);
    }

    #[tokio::test]
    async fn cancellation_and_commit_are_mutually_exclusive_before_disk_io() {
        let dir = tempfile::tempdir().unwrap();
        let id = ScanId::new();
        let handle = ScanHandle::new("fixture", 0, 1);
        assert!(handle.cancel());
        run(
            handle.clone(),
            &Client::builder().build().unwrap(),
            &[],
            &Username::new("fixture").unwrap(),
            ExecutorOptions::default(),
            Some(PersistContext {
                scan_id: id.clone(),
                dir: Arc::new(dir.path().to_owned()),
            }),
        )
        .await;
        assert!(handle.is_cancelled());
        assert!(handle.finished().await.is_none());
        assert!(!dir.path().join(format!("{id}.json")).exists());

        let winner = ScanHandle::new("fixture", 0, 1);
        assert!(winner.claim(Phase::Committing));
        assert!(!winner.cancel());
        winner
            .complete(
                FinishedScan::from_outcomes("fixture", vec![], 0),
                StorageStatus::Ephemeral,
            )
            .await;
        assert!(!winner.cancel());
        assert!(winner.is_finished_now());
    }
}
