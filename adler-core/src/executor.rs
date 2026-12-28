//! Concurrent fan-out runner for site probes.
//!
//! At most one task per concurrency slot. While a sink waits, no more
//! work starts. The global deadline also applies to tasks still queued.
//! Incomplete checks are reported as [`MatchKind::Uncertain`].

use std::num::NonZeroUsize;
use std::time::Duration;

use tokio::task::JoinSet;
use tokio::time::{Instant as TokioInstant, timeout_at};

use crate::check::{CheckOutcome, MatchKind, UncertainReason};
use crate::client::Client;
use crate::confidence::ConfidenceScore;
use crate::site::Site;
use crate::username::Username;

/// Default concurrency for [`run`].
///
/// Most sites are distinct hosts, so the per-host throttle rarely serialises;
/// the bottleneck is network round-trips, and 32 in-flight probes keeps the
/// pipe full without hammering any single host.
const DEFAULT_CONCURRENCY: NonZeroUsize = match NonZeroUsize::new(32) {
    Some(n) => n,
    None => unreachable!(),
};

/// Tunables for [`run`].
#[derive(Debug, Clone)]
#[must_use = "ExecutorOptions does nothing until passed to executor::run"]
pub struct ExecutorOptions {
    /// Maximum number of in-flight site probes.
    pub concurrency: NonZeroUsize,
    /// Total wall-clock deadline for the entire scan. Sites still in flight
    /// when this elapses produce [`MatchKind::Uncertain`] outcomes.
    pub deadline: Option<Duration>,
}

impl Default for ExecutorOptions {
    fn default() -> Self {
        Self {
            concurrency: DEFAULT_CONCURRENCY,
            deadline: None,
        }
    }
}

impl ExecutorOptions {
    /// Override [`Self::concurrency`].
    pub fn concurrency(mut self, n: NonZeroUsize) -> Self {
        self.concurrency = n;
        self
    }

    /// Set a total scan deadline.
    pub fn deadline(mut self, d: Duration) -> Self {
        self.deadline = Some(d);
        self
    }
}

/// Run a fan-out scan over `sites`, returning one outcome per site.
///
/// Results come back in completion order (not input order) — sort by name
/// for stable presentation. A failed join is accounted for as an uncertain
/// scheduler failure on the original input site.
pub async fn run(
    client: &Client,
    sites: &[Site],
    username: &Username,
    options: ExecutorOptions,
) -> Vec<CheckOutcome> {
    run_with_progress(client, sites, username, options, |_| {}).await
}

/// Variant of [`run`] that invokes `on_outcome` for each completed probe.
///
/// Useful for driving a live progress indicator or for emitting streaming
/// output before the full scan finishes. The callback runs on the executor
/// task between completions; long work inside it will throttle the loop.
pub async fn run_with_progress<F>(
    client: &Client,
    sites: &[Site],
    username: &Username,
    options: ExecutorOptions,
    mut on_outcome: F,
) -> Vec<CheckOutcome>
where
    F: FnMut(&CheckOutcome),
{
    let mut rows = Vec::with_capacity(sites.len());
    let Ok(()) = run_with_sink(client, sites, username, options, |row| {
        on_outcome(&row);
        rows.push(row);
        std::future::ready(Ok::<_, std::convert::Infallible>(()))
    })
    .await;
    rows
}

/// Deliver owned rows directly, applying backpressure before scheduling
/// another check. A stalled sink keeps at most the configured number of
/// rows in flight, including the row awaiting delivery.
///
/// # Errors
/// Returns the first sink error. Dropping this future or failing the sink
/// aborts outstanding tasks and leaves queued work unstarted.
pub async fn run_with_sink<F, Fut, E>(
    client: &Client,
    sites: &[Site],
    username: &Username,
    options: ExecutorOptions,
    sink: F,
) -> Result<(), E>
where
    F: FnMut(CheckOutcome) -> Fut,
    Fut: Future<Output = Result<(), E>>,
{
    schedule(
        sites,
        username,
        options,
        |site| {
            let client = client.clone();
            let username = username.clone();
            let site = site.clone();
            async move { client.check(&site, &username).await }
        },
        sink,
    )
    .await
}

async fn schedule<P, Task, F, Fut, E>(
    sites: &[Site],
    username: &Username,
    options: ExecutorOptions,
    mut prepare: P,
    mut sink: F,
) -> Result<(), E>
where
    P: FnMut(&Site) -> Task,
    Task: Future<Output = CheckOutcome> + Send + 'static,
    F: FnMut(CheckOutcome) -> Fut,
    Fut: Future<Output = Result<(), E>>,
{
    let deadline = options.deadline.map(|d| TokioInstant::now() + d);
    let mut waiting = sites.iter();
    let mut tasks = JoinSet::new();
    let mut active = std::collections::HashMap::new();

    loop {
        while tasks.len() < options.concurrency.get() {
            if deadline.is_some_and(|at| TokioInstant::now() >= at) {
                break;
            }
            let Some(site) = waiting.next() else { break };
            let task = prepare(site);
            let handle = tasks.spawn(async move {
                match deadline {
                    Some(at) if TokioInstant::now() >= at => None,
                    Some(at) => timeout_at(at, task).await.ok(),
                    None => Some(task.await),
                }
            });
            active.insert(handle.id(), site);
        }
        let Some(joined) = tasks.join_next_with_id().await else {
            break;
        };
        let (id, result) = match joined {
            Ok((id, outcome)) => (id, outcome.ok_or(UncertainReason::Deadline)),
            Err(error) => {
                tracing::error!(%error, "check task terminated without a result");
                (error.id(), Err(UncertainReason::SchedulerClosed))
            }
        };
        let site = active.remove(&id).expect("every spawned task is tracked");
        sink(result.unwrap_or_else(|reason| incomplete(site, username, reason))).await?;
    }
    // Never spawn already-expired checks, even if they could complete
    // synchronously on the first poll of timeout_at.
    for site in waiting {
        sink(incomplete(site, username, UncertainReason::Deadline)).await?;
    }
    Ok(())
}

fn incomplete(site: &Site, username: &Username, reason: UncertainReason) -> CheckOutcome {
    CheckOutcome {
        provenance: site.rule_provenance().cloned(),
        site: site.name.clone(),
        url: site.url_for(username),
        kind: MatchKind::Uncertain,
        confidence: ConfidenceScore::from_parts(MatchKind::Uncertain, Some(&reason), 0, 0),
        reason: Some(reason),
        elapsed_ms: 0,
        enrichment: std::collections::BTreeMap::new(),
        evidence: Vec::new(),
        profile_evidence: Vec::new(),
        transport: None,
        escalations: 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::site::Signal;
    use crate::test_fixtures::{default_site, test_client_builder};
    use wiremock::matchers::{any, path};
    use wiremock::{Mock, MockServer, ResponseTemplate};

    #[test]
    fn incomplete_bundled_result_preserves_rule_but_has_no_observation() {
        let registry = crate::Registry::default_embedded().unwrap();
        let site = &registry.sites()[0];
        let row = incomplete(
            site,
            &Username::new("fixture").unwrap(),
            UncertainReason::Deadline,
        );
        let source = site.rule_provenance().unwrap();
        assert_eq!(row.provenance.as_ref(), Some(source));
        assert!(row.confidence.observation_id.is_none());
        let json = serde_json::to_value(row).unwrap();
        assert_eq!(json["provenance"]["site_id"], source.site_id);
        assert_eq!(json["provenance"]["rule_revision"], source.rule_revision);
    }

    /// Test sites are uniformly defined with a Found/NotFound status pair,
    /// matching how production sites.json migrates from Phase 1.
    fn site(server: &MockServer, name: &str, segment: &str) -> Site {
        let mut s = default_site(name, &format!("{}/{}/{{username}}", server.uri(), segment));
        s.signals = vec![
            Signal::StatusFound { codes: vec![200] },
            Signal::StatusNotFound { codes: vec![404] },
        ];
        s
    }

    /// Wider timeout than the default test client — executor
    /// concurrency tests fan out 10–30 mock calls and the 2s default
    /// is too tight on a loaded CI runner.
    fn fast_client() -> Client {
        test_client_builder()
            .timeout(Duration::from_secs(5))
            .build()
            .expect("fast_client builds")
    }

    fn opts_with_concurrency(n: usize) -> ExecutorOptions {
        ExecutorOptions::default().concurrency(NonZeroUsize::new(n).unwrap())
    }

    #[tokio::test]
    async fn runs_all_sites_concurrently() {
        let server = MockServer::start().await;

        Mock::given(any())
            .and(path("/a/alice"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&server)
            .await;
        Mock::given(any())
            .and(path("/b/alice"))
            .respond_with(ResponseTemplate::new(404))
            .mount(&server)
            .await;
        Mock::given(any())
            .and(path("/c/alice"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&server)
            .await;

        let sites = vec![
            site(&server, "A", "a"),
            site(&server, "B", "b"),
            site(&server, "C", "c"),
        ];
        let user = Username::new("alice").unwrap();
        let mut out = run(&fast_client(), &sites, &user, opts_with_concurrency(4)).await;
        out.sort_by(|a, b| a.site.cmp(&b.site));

        assert_eq!(out.len(), 3);
        assert_eq!(out[0].kind, MatchKind::Found);
        assert_eq!(out[1].kind, MatchKind::NotFound);
        assert_eq!(out[2].kind, MatchKind::Found);
    }

    #[tokio::test]
    async fn respects_concurrency_limit() {
        let server = MockServer::start().await;
        for i in 0..6 {
            Mock::given(any())
                .and(path(format!("/{i}/alice")))
                .respond_with(ResponseTemplate::new(200).set_delay(Duration::from_millis(50)))
                .mount(&server)
                .await;
        }
        let sites: Vec<Site> = (0..6)
            .map(|i| site(&server, &format!("S{i}"), &i.to_string()))
            .collect();
        let user = Username::new("alice").unwrap();
        let started = std::time::Instant::now();
        let out = run(&fast_client(), &sites, &user, opts_with_concurrency(2)).await;
        let elapsed = started.elapsed();
        assert_eq!(out.len(), 6);
        // 6 sites / 2 concurrent * 50 ms = 150 ms floor.
        assert!(
            elapsed >= Duration::from_millis(120),
            "expected ≥120 ms, got {elapsed:?}",
        );
    }

    #[tokio::test]
    async fn empty_input_returns_empty() {
        let user = Username::new("alice").unwrap();
        let out = run(&fast_client(), &[], &user, opts_with_concurrency(4)).await;
        assert!(out.is_empty());
    }

    #[tokio::test]
    async fn run_with_progress_invokes_callback_per_outcome() {
        use std::sync::Mutex;
        let server = MockServer::start().await;
        Mock::given(any())
            .and(path("/a/alice"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&server)
            .await;
        Mock::given(any())
            .and(path("/b/alice"))
            .respond_with(ResponseTemplate::new(404))
            .mount(&server)
            .await;
        let sites = vec![site(&server, "A", "a"), site(&server, "B", "b")];
        let user = Username::new("alice").unwrap();
        let calls = Mutex::new(0);
        let outcomes = run_with_progress(
            &fast_client(),
            &sites,
            &user,
            opts_with_concurrency(4),
            |_| *calls.lock().unwrap() += 1,
        )
        .await;
        assert_eq!(outcomes.len(), 2);
        assert_eq!(*calls.lock().unwrap(), 2);
    }

    #[tokio::test]
    async fn deadline_marks_slow_sites_uncertain() {
        let server = MockServer::start().await;
        Mock::given(any())
            .and(path("/slow/alice"))
            .respond_with(ResponseTemplate::new(200).set_delay(Duration::from_secs(2)))
            .mount(&server)
            .await;
        Mock::given(any())
            .and(path("/fast/alice"))
            .respond_with(ResponseTemplate::new(200))
            .mount(&server)
            .await;
        let sites = vec![site(&server, "Slow", "slow"), site(&server, "Fast", "fast")];
        let user = Username::new("alice").unwrap();
        let options = ExecutorOptions::default()
            .concurrency(NonZeroUsize::new(4).unwrap())
            .deadline(Duration::from_millis(200));
        let started = std::time::Instant::now();
        let mut out = run(&fast_client(), &sites, &user, options).await;
        let elapsed = started.elapsed();
        out.sort_by(|a, b| a.site.cmp(&b.site));

        assert_eq!(out.len(), 2);
        // Fast site completed; slow one hit the deadline.
        let fast = out.iter().find(|o| o.site == "Fast").unwrap();
        let slow = out.iter().find(|o| o.site == "Slow").unwrap();
        assert_eq!(fast.kind, MatchKind::Found);
        assert_eq!(slow.kind, MatchKind::Uncertain);
        assert_eq!(slow.reason, Some(crate::check::UncertainReason::Deadline));
        assert!(
            elapsed < Duration::from_millis(800),
            "scan should abort near the deadline, got {elapsed:?}",
        );
    }
    fn offline_sites(count: usize) -> Vec<Site> {
        (0..count)
            .map(|n| default_site(&format!("site{n}"), "https://example.invalid/{username}"))
            .collect()
    }

    #[tokio::test]
    async fn stalled_sink_stops_refill_and_dropped_receiver_aborts() {
        use std::sync::{
            Arc,
            atomic::{AtomicUsize, Ordering},
        };
        let prepared = Arc::new(AtomicUsize::new(0));
        let observed = prepared.clone();
        let (tx, mut rx) = tokio::sync::mpsc::channel(1);
        let (entered, mut delivered) = tokio::sync::mpsc::channel(1);
        let job = tokio::spawn(async move {
            let user = Username::new("fixture").unwrap();
            schedule(
                &offline_sites(100),
                &user,
                opts_with_concurrency(3),
                |site| {
                    prepared.fetch_add(1, Ordering::Relaxed);
                    std::future::ready(incomplete(site, &user, UncertainReason::Deadline))
                },
                |row| async {
                    entered.send(()).await.unwrap();
                    tx.send(row).await
                },
            )
            .await
        });
        delivered.recv().await.unwrap();
        delivered.recv().await.unwrap();
        assert_eq!(observed.load(Ordering::Relaxed), 4);
        assert_eq!(rx.len(), 1);
        rx.close();
        assert!(job.await.unwrap().is_err());
        assert_eq!(observed.load(Ordering::Relaxed), 4);
    }

    #[tokio::test(start_paused = true)]
    async fn expired_queue_never_starts_and_each_input_is_accounted_for() {
        let mut started = 0;
        let user = Username::new("fixture").unwrap();
        let mut names = std::collections::BTreeSet::new();
        schedule(
            &offline_sites(100),
            &user,
            opts_with_concurrency(2).deadline(Duration::from_secs(1)),
            |_| {
                started += 1;
                std::future::pending()
            },
            |row| {
                assert_eq!(row.reason, Some(UncertainReason::Deadline));
                assert_eq!(row.kind, MatchKind::Uncertain);
                assert!(names.insert(row.site));
                std::future::ready(Ok::<_, ()>(()))
            },
        )
        .await
        .unwrap();
        assert_eq!(started, 2);
        assert_eq!(names.len(), 100);
    }

    #[tokio::test]
    async fn failed_join_reports_the_original_input_and_refills() {
        let user = Username::new("fixture").unwrap();
        let mut rows = Vec::new();
        schedule(
            &offline_sites(4),
            &user,
            opts_with_concurrency(1),
            |site| {
                let row = incomplete(site, &user, UncertainReason::Deadline);
                async move {
                    assert_ne!(row.site, "site1", "synthetic worker failure");
                    row
                }
            },
            |row| {
                rows.push(row);
                std::future::ready(Ok::<_, ()>(()))
            },
        )
        .await
        .unwrap();
        assert_eq!(rows.len(), 4);
        assert_eq!(rows[1].site, "site1");
        assert_eq!(rows[1].reason, Some(UncertainReason::SchedulerClosed));
        assert_eq!(rows[1].kind, MatchKind::Uncertain);
        assert_eq!(rows[3].site, "site3");
    }

    #[tokio::test]
    async fn cancelling_schedule_drops_active_workers() {
        let (tx, mut rx) = tokio::sync::mpsc::channel(2);
        let job = tokio::spawn(async move {
            let user = Username::new("fixture").unwrap();
            schedule(
                &offline_sites(8),
                &user,
                opts_with_concurrency(2),
                |_| {
                    let tx = tx.clone();
                    async move {
                        tx.send(()).await.unwrap();
                        std::future::pending().await
                    }
                },
                |_| std::future::ready(Ok::<_, ()>(())),
            )
            .await
        });
        rx.recv().await.unwrap();
        rx.recv().await.unwrap();
        job.abort();
        assert!(job.await.unwrap_err().is_cancelled());
        let closed = tokio::time::timeout(Duration::from_secs(5), rx.recv())
            .await
            .unwrap();
        assert_eq!(closed, None);
    }
}
