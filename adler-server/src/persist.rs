//! On-disk persistence for finished scans.
//!
//! Each scan is serialised as a single JSON file under [`default_dir`]
//! (`$XDG_CACHE_HOME/adler/scans/`, falling back to
//! `$HOME/.cache/adler/scans/`). The on-disk format is the full
//! [`PersistedScan`] — enough for the history listing AND for replaying
//! the scan into the UI without a fresh probe.
//!
//! Writes use unique temporary files and atomic publication under the
//! same directory lock as retry and retention.

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

use adler_core::{
    CheckOutcome, HistoricalScanRef, IdentityCluster, InvestigationReport, MatchKind,
    ProfileEvidence, ReportDisabledSite, ReportTimelineEvent, ReportTimelineEventKind, Site,
};
use serde::{Deserialize, Serialize};
#[cfg(test)]
use tokio::fs;

use crate::error::{Error, Result};
use crate::scan::{FinishedScan, ScanId, Summary};

/// Keep the newest eligible scans on save. Protected imports do not count
/// toward this limit and require manual review.
pub(crate) const MAX_PERSISTED_SCANS: usize = 200;
/// Current on-disk schema version for [`PersistedScan`].
pub(crate) const PERSISTED_SCAN_SCHEMA_VERSION: u16 = 5;

/// Self-contained snapshot of a completed scan. Round-trips losslessly
/// through JSON; tests assert that.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PersistedScan {
    /// Version of this persisted scan artifact.
    #[serde(default = "default_schema_version")]
    pub schema_version: u16,
    /// Stable identifier — same value as in-memory [`ScanId`].
    pub scan_id: ScanId,
    /// Username that was scanned.
    pub username: String,
    /// Request scope and parked-site diagnostics that explain how this
    /// artifact was produced. Missing on scans saved before v1 context
    /// support landed.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub request_context: Option<ScanRequestContext>,
    /// Total number of sites probed in this scan.
    pub site_count: usize,
    /// Unix epoch milliseconds when the scan was started.
    pub created_at_ms: u64,
    /// Legacy import without an observation time. Zero alone is a valid epoch.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub undated: bool,
    /// Explicit interruption of an imported scan. Missing outcomes alone are
    /// insufficient to infer cancellation.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub interrupted: bool,
    /// Explicit projection phase. Native finished scans omit it. Interruption
    /// is normalized to the existing flag for compatibility with older readers.
    #[serde(default, rename = "status", skip_serializing_if = "Option::is_none")]
    pub source_status: Option<crate::ExecutionStatus>,
    /// Read-time diagnostic. Never trust a stored diagnostic.
    #[serde(skip_deserializing, skip_serializing_if = "std::ops::Not::not")]
    pub summary_mismatch: bool,
    /// Private diagnostics derived from the source outcomes.
    #[serde(skip_deserializing, skip_serializing_if = "Option::is_none")]
    pub integrity: Option<adler_core::integrity::Integrity>,
    /// Per-verdict tally over [`Self::outcomes`].
    pub summary: Summary,
    /// All outcomes, in completion order.
    pub outcomes: Vec<CheckOutcome>,
    /// Deterministic identity candidates derived from found outcomes
    /// with structured profile evidence.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub identity_clusters: Vec<IdentityCluster>,
    /// Wall-clock duration, milliseconds.
    pub elapsed_ms: u64,
}

impl PersistedScan {
    /// Build a snapshot from a freshly-completed in-memory scan.
    #[must_use]
    pub fn from_finished(
        scan_id: ScanId,
        username: String,
        site_count: usize,
        created_at_ms: u64,
        finished: FinishedScan,
    ) -> Self {
        let mut scan = Self {
            schema_version: PERSISTED_SCAN_SCHEMA_VERSION,
            scan_id,
            username,
            request_context: None,
            undated: false,
            interrupted: false,
            source_status: None,
            summary_mismatch: false,
            integrity: None,
            site_count,
            created_at_ms,
            summary: finished.summary,
            outcomes: finished.outcomes,
            identity_clusters: finished.identity_clusters,
            elapsed_ms: finished.elapsed_ms,
        };
        scan.refresh_derived_fields();
        scan
    }

    /// Attach request-scope metadata to this persisted scan.
    #[must_use]
    pub fn with_request_context(mut self, context: ScanRequestContext) -> Self {
        self.request_context = Some(context);
        self
    }

    pub(crate) fn refresh_derived_fields(&mut self) {
        #[cfg(test)]
        crate::api::history_profile::begin("integrity");
        self.refresh_integrity();
        #[cfg(test)]
        crate::api::history_profile::begin("derived_evidence");
        for outcome in &mut self.outcomes {
            outcome.refresh_confidence_for(&self.username);
        }
        self.summary = Summary::from_outcomes(&self.outcomes);
        self.identity_clusters =
            adler_core::build_identity_clusters(&self.username, &self.outcomes);
    }

    fn refresh_integrity(&mut self) {
        use adler_core::{UncertainReason, integrity::IssueKind};
        // Public callers may have replaced the rows since the previous
        // projection. Always validate again. If opposing rows collapsed to
        // identical placeholders, retain the original conflict explanation
        // only for that same group. Never use diagnostics to decide a verdict.
        let conflicts: std::collections::BTreeSet<_> = self
            .integrity
            .take()
            .filter(|old| old.source_rows == self.outcomes.len())
            .into_iter()
            .flat_map(|old| old.issues)
            .filter(|issue| issue.kind == IssueKind::Conflict && issue.offsets.len() > 1)
            .filter(|issue| {
                issue.offsets.iter().all(|&i| {
                    self.outcomes.get(i).is_some_and(|row| {
                        row.kind == MatchKind::Uncertain
                            && matches!(
                                row.reason,
                                Some(
                                    UncertainReason::InvalidSavedOutcome
                                        | UncertainReason::UnknownHistorical(_)
                                )
                            )
                    })
                })
            })
            .map(|issue| issue.offsets)
            .collect();
        self.integrity = adler_core::integrity::normalize(&mut self.outcomes, false);
        if let Some(new) = self.integrity.as_mut() {
            for issue in &mut new.issues {
                if issue.kind == IssueKind::InvalidReason && conflicts.contains(&issue.offsets) {
                    issue.kind = IssueKind::Conflict;
                }
            }
        }
    }
}

/// Apply a non-persisted confidence overlay from previous scans of the same
/// username.
///
/// The on-disk artifact remains the stateless source of truth. This helper is
/// intended for history-aware read surfaces such as reports and persisted scan
/// API/resource views.
pub fn apply_historical_confidence_overlay(
    current: &mut PersistedScan,
    related_scans: &[PersistedScan],
) {
    current.refresh_derived_fields();
    if current.undated {
        return;
    }
    let history_counts = historical_consistency_counts(current, related_scans);

    for outcome in &mut current.outcomes {
        let count = history_counts.get(&outcome.site).copied().unwrap_or(0);
        outcome.refresh_confidence_for_with_history(&current.username, count);
    }

    current.identity_clusters = historical_identity_clusters(current, related_scans);
}

/// Build a history-aware investigation report from a scan artifact.
///
/// The input scan is consumed and enriched in memory only. Persisted JSON files
/// are never rewritten by this helper.
#[must_use]
pub fn build_investigation_report(
    mut scan: PersistedScan,
    related_scans: &[PersistedScan],
) -> InvestigationReport {
    let revision = scan.revision();
    apply_historical_confidence_overlay(&mut scan, related_scans);
    let timeline = report_timeline_from_scans(related_scans, &scan);
    let disabled_sites = scan
        .request_context
        .as_ref()
        .map(|context| {
            context
                .disabled_matches
                .iter()
                .map(|site| ReportDisabledSite {
                    name: site.name.clone(),
                    url: site.url.clone(),
                    tags: site.tags.clone(),
                    disabled_reason: site.disabled_reason.clone(),
                })
                .collect()
        })
        .unwrap_or_default();

    let mut previous = BTreeMap::new();
    for prior in related_scans
        .iter()
        .filter(|other| crate::history_store::earlier(other, &scan))
    {
        for row in &prior.outcomes {
            if let Some(p) = &row.provenance {
                let key = timeline_key(prior);
                let revision = Some(&p.rule_revision);
                let entry = previous.entry(p.site_id.trim()).or_insert((key, revision));
                if entry.0 < key {
                    *entry = (key, revision);
                } else if entry.0 == key && entry.1 != revision {
                    // A conflict stays ambiguous until a newer observation.
                    entry.1 = None;
                }
            }
        }
    }
    let status = scan.execution_status();
    let mut report = InvestigationReport::builder(scan.username, &scan.outcomes)
        .execution_scope(
            scan.site_count,
            scan.request_context
                .as_ref()
                .and_then(|scope| scope.catalog_size),
            status,
        )
        .identity_clusters(scan.identity_clusters)
        .disabled_sites(disabled_sites)
        .build();
    // History events have already been computed from checked decisions
    // per revision. Preserve valid earlier events even when a later
    // conflicting scan shares the same display label.
    report.summary.timeline_events = timeline.len();
    report.timeline = timeline;
    report.revision = Some(revision);
    report.undated = scan.undated;
    report.summary_mismatch = scan.summary_mismatch;
    report.integrity = scan.integrity;
    for (index, row) in scan.outcomes.iter().enumerate() {
        use adler_core::integrity::IssueKind;
        let Some(p) = &row.provenance else { continue };
        let Some((_, prior)) = previous.get(p.site_id.trim()) else {
            continue;
        };
        let kind = match prior {
            None => IssueKind::AmbiguousPrior,
            Some(rev) if **rev != p.rule_revision => IssueKind::RuleChanged,
            Some(_) => continue,
        };
        report
            .integrity
            .get_or_insert_with(|| adler_core::integrity::Integrity {
                source_rows: scan.outcomes.len(),
                definite_sites: outcomes_by_site(&scan.outcomes)
                    .values()
                    .filter(|o| o.kind != MatchKind::Uncertain)
                    .count(),
                issues: Vec::new(),
            })
            .issues
            .push(adler_core::integrity::Issue {
                kind,
                offsets: vec![index],
            });
    }
    report
}

fn report_timeline_from_scans(
    related_scans: &[PersistedScan],
    current: &PersistedScan,
) -> Vec<ReportTimelineEvent> {
    if current.undated {
        return Vec::new();
    }
    let scans = related_scans
        .iter()
        .filter(|scan| crate::history_store::earlier(scan, current))
        .chain(std::iter::once(current));
    timeline_from_refs(scans.collect())
        .events
        .into_iter()
        .map(report_timeline_event)
        .collect()
}

fn report_timeline_event(event: TimelineEvent) -> ReportTimelineEvent {
    ReportTimelineEvent {
        kind: match event.kind {
            TimelineEventKind::FirstSeen => ReportTimelineEventKind::AddedFound,
            TimelineEventKind::Disappeared => ReportTimelineEventKind::RemovedFound,
            TimelineEventKind::Reappeared => ReportTimelineEventKind::Reappeared,
            TimelineEventKind::EvidenceChanged => ReportTimelineEventKind::EvidenceChanged,
        },
        site: Some(event.site),
        scan_id: Some(event.scan_id.to_string()),
        observed_at_ms: Some(event.at_ms),
        detail: Some(timeline_detail(event.before, event.after)),
    }
}

fn timeline_detail(before: Option<MatchKind>, after: Option<MatchKind>) -> String {
    match (before, after) {
        (Some(before), Some(after)) => format!("{} -> {}", kind_label(before), kind_label(after)),
        (None, Some(after)) => format!("new {}", kind_label(after)),
        (Some(before), None) => format!("after {}", kind_label(before)),
        (None, None) => "changed".to_owned(),
    }
}

fn kind_label(kind: MatchKind) -> &'static str {
    match kind {
        MatchKind::Found => "found",
        MatchKind::NotFound => "not_found",
        MatchKind::Uncertain => "uncertain",
    }
}

fn historical_consistency_counts(
    current: &PersistedScan,
    related_scans: &[PersistedScan],
) -> BTreeMap<String, usize> {
    let current_ref = HistoricalScanRef {
        scan_id: current.scan_id.as_str(),
        username: &current.username,
        created_at_ms: current.created_at_ms,
        outcomes: &current.outcomes,
    };
    let related_refs = related_scans
        .iter()
        .filter(|scan| !scan.undated)
        .map(|scan| HistoricalScanRef {
            scan_id: scan.scan_id.as_str(),
            username: &scan.username,
            created_at_ms: scan.created_at_ms,
            outcomes: &scan.outcomes,
        });
    adler_core::historical_consistency_counts(current_ref, related_refs)
}

fn historical_identity_clusters(
    current: &PersistedScan,
    related_scans: &[PersistedScan],
) -> Vec<IdentityCluster> {
    let current_ref = HistoricalScanRef {
        scan_id: current.scan_id.as_str(),
        username: &current.username,
        created_at_ms: current.created_at_ms,
        outcomes: &current.outcomes,
    };
    let related_refs = related_scans
        .iter()
        .filter(|scan| !scan.undated)
        .map(|scan| HistoricalScanRef {
            scan_id: scan.scan_id.as_str(),
            username: &scan.username,
            created_at_ms: scan.created_at_ms,
            outcomes: &scan.outcomes,
        });
    adler_core::build_identity_clusters_with_history(current_ref, related_refs)
}

const fn default_schema_version() -> u16 {
    PERSISTED_SCAN_SCHEMA_VERSION
}

/// Request scope persisted with a finished scan so future timelines and
/// reports can explain what was scanned and what was intentionally out of
/// scope.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ScanRequestContext {
    /// Startup catalog size including parked entries, unknown on older scans.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub catalog_size: Option<usize>,
    /// Username supplied by the operator.
    pub username: String,
    /// Previous scan id when this scan was created by refiltering.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub derived_from: Option<ScanId>,
    /// Site name include filters.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub only: Vec<String>,
    /// Site name exclude filters.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub exclude: Vec<String>,
    /// Tag include filters.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tag: Vec<String>,
    /// Tag exclude filters.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub exclude_tag: Vec<String>,
    /// Popularity ceiling, when supplied.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub top: Option<u32>,
    /// Whether NSFW-tagged entries were included.
    pub nsfw: bool,
    /// Per-scan concurrency override, when supplied.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub concurrency: Option<usize>,
    /// Per-scan deadline override, seconds.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub deadline_secs: Option<u64>,
    /// Egress subset requested for this scan.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub egress_names: Vec<String>,
    /// Disabled/parked sites that matched the same filter and were not
    /// included in the enabled scan set.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub disabled_matches: Vec<PersistedDisabledMatch>,
}

/// Compact disabled-site diagnostic persisted with scan context.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct PersistedDisabledMatch {
    /// Site name.
    pub name: String,
    /// Profile URL template.
    pub url: String,
    /// Registry tags.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub tags: Vec<String>,
    /// Human-readable reason the site is parked.
    pub disabled_reason: String,
}

impl From<&Site> for PersistedDisabledMatch {
    fn from(site: &Site) -> Self {
        Self {
            name: site.name.clone(),
            url: site.url.as_str().to_owned(),
            tags: site.tags.clone(),
            disabled_reason: site
                .disabled_reason
                .clone()
                .unwrap_or_else(|| "disabled in registry".to_owned()),
        }
    }
}

/// Deterministic scan-to-scan diff used as the basis for timelines and
/// watchlists.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScanDiff {
    /// Previous scan id.
    pub from_scan_id: ScanId,
    /// Current scan id.
    pub to_scan_id: ScanId,
    /// Found accounts that were not Found in the previous scan.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub added_found: Vec<CheckOutcome>,
    /// Previously Found accounts explicitly reported `NotFound` in the current scan.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub removed_found: Vec<CheckOutcome>,
    /// Sites present in both scans whose verdict changed.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub verdict_changes: Vec<VerdictChange>,
    /// Found sites whose normalized profile evidence changed.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub evidence_changes: Vec<EvidenceChange>,
}

/// A verdict transition for one site.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct VerdictChange {
    /// Site name.
    pub site: String,
    /// Previous verdict.
    pub before: MatchKind,
    /// Current verdict.
    pub after: MatchKind,
}

/// Profile evidence transition for one still-found site.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EvidenceChange {
    /// Site name.
    pub site: String,
    /// Previous legacy enrichment fields.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub before_enrichment: BTreeMap<String, String>,
    /// Current legacy enrichment fields.
    #[serde(default, skip_serializing_if = "BTreeMap::is_empty")]
    pub after_enrichment: BTreeMap<String, String>,
    /// Previous normalized profile evidence.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub before_profile_evidence: Vec<ProfileEvidence>,
    /// Current normalized profile evidence.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub after_profile_evidence: Vec<ProfileEvidence>,
}

/// Historical view derived from a sequence of persisted scans.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScanTimeline {
    /// Username shared by the scans used to build this timeline.
    pub username: String,
    /// Number of scans considered.
    pub scan_count: usize,
    /// Oldest scan timestamp, when at least one scan was supplied.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub from_ms: Option<u64>,
    /// Newest scan timestamp, when at least one scan was supplied.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub to_ms: Option<u64>,
    /// Per-site lifecycle summary.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub profiles: Vec<TimelineProfile>,
    /// Chronological lifecycle events.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub events: Vec<TimelineEvent>,
}

/// Per-site lifecycle state in a scan timeline.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TimelineProfile {
    /// Site name.
    pub site: String,
    /// Last known profile URL for the site.
    pub url: String,
    /// First scan timestamp where the profile was Found.
    pub first_seen_ms: u64,
    /// Most recent scan timestamp where the profile was Found.
    pub last_seen_ms: u64,
    /// Whether the profile is Found in the newest scan.
    pub present_in_latest: bool,
    /// Last verdict observed for this site, if the newest scan mentioned it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub last_verdict: Option<MatchKind>,
}

/// Timeline event category.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TimelineEventKind {
    /// Site was Found for the first time in the supplied scan sequence.
    FirstSeen,
    /// Site was `Found` before, then explicitly `NotFound`.
    Disappeared,
    /// Site was absent/not found after a previous hit, then Found again.
    Reappeared,
    /// Site stayed Found but normalized profile evidence changed.
    EvidenceChanged,
}

/// One lifecycle event for a profile across scans.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TimelineEvent {
    /// Scan id where the event was observed.
    pub scan_id: ScanId,
    /// Scan start timestamp.
    pub at_ms: u64,
    /// Site name.
    pub site: String,
    /// Best URL known for the site at this point in the timeline.
    pub url: String,
    /// Event category.
    pub kind: TimelineEventKind,
    /// Previous verdict, when known.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub before: Option<MatchKind>,
    /// Current verdict, when the current scan mentioned the site.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub after: Option<MatchKind>,
    /// Evidence transition for [`TimelineEventKind::EvidenceChanged`].
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub evidence_change: Option<EvidenceChange>,
}

/// Compare two persisted scans.
///
/// A removal requires an explicit `Found` to `NotFound` transition.
/// Missing and uncertain rows cannot establish a removal. Profile
/// evidence changes are reported only for sites that are Found in both
/// scans.
#[must_use]
pub fn diff_scans(previous: &PersistedScan, current: &PersistedScan) -> ScanDiff {
    let previous_by_site = outcomes_by_site(&previous.outcomes);
    let current_by_site = outcomes_by_site(&current.outcomes);

    let mut added_found = Vec::new();
    let mut removed_found = Vec::new();
    let mut verdict_changes = Vec::new();
    let mut evidence_changes = Vec::new();

    for (site, current_outcome) in &current_by_site {
        let previous_outcome = previous_by_site.get(site);
        if previous_outcome.is_some_and(|o| o.provenance != current_outcome.provenance) {
            continue;
        }
        if current_outcome.kind == MatchKind::Found
            && previous_outcome.is_none_or(|o| o.kind != MatchKind::Found)
        {
            added_found.push((*current_outcome).clone());
        }
        if let Some(previous_outcome) = previous_outcome {
            if previous_outcome.kind != current_outcome.kind {
                verdict_changes.push(VerdictChange {
                    site: current_outcome.site.clone(),
                    before: previous_outcome.kind,
                    after: current_outcome.kind,
                });
            }
            if previous_outcome.kind == MatchKind::Found
                && current_outcome.kind == MatchKind::Found
                && previous_outcome.profile_content_for(&previous.username)
                    != current_outcome.profile_content_for(&current.username)
            {
                evidence_changes.push(EvidenceChange {
                    site: current_outcome.site.clone(),
                    before_enrichment: previous_outcome.enrichment.clone(),
                    after_enrichment: current_outcome.enrichment.clone(),
                    before_profile_evidence: previous_outcome.profile_evidence.clone(),
                    after_profile_evidence: current_outcome.profile_evidence.clone(),
                });
            }
        }
    }

    for (site, previous_outcome) in &previous_by_site {
        if previous_outcome.kind == MatchKind::Found
            && current_by_site.get(site).is_some_and(|o| {
                o.kind == MatchKind::NotFound && o.provenance == previous_outcome.provenance
            })
        {
            removed_found.push((*previous_outcome).clone());
        }
    }

    ScanDiff {
        from_scan_id: previous.scan_id.clone(),
        to_scan_id: current.scan_id.clone(),
        added_found,
        removed_found,
        verdict_changes,
        evidence_changes,
    }
}

/// Build a chronological timeline from persisted scans.
///
/// Scans may be supplied in any order; the builder sorts them oldest-first.
/// Only `Found` creates a profile. Only a subsequent `NotFound`
/// can produce a disappearance event.
#[must_use]
pub fn build_scan_timeline(scans: &[PersistedScan]) -> ScanTimeline {
    timeline_from_refs(scans.iter().collect())
}

pub(crate) fn timeline_key(scan: &PersistedScan) -> (u64, &str) {
    (scan.created_at_ms, scan.scan_id.as_str())
}

fn timeline_from_refs(mut ordered: Vec<&PersistedScan>) -> ScanTimeline {
    ordered.sort_by_key(|scan| timeline_key(scan));

    let username = ordered
        .first()
        .map(|scan| scan.username.clone())
        .unwrap_or_default();
    ordered.retain(|scan| !scan.undated);
    let from_ms = ordered.first().map(|scan| scan.created_at_ms);
    let to_ms = ordered.last().map(|scan| scan.created_at_ms);
    let mut states: BTreeMap<String, TimelineProfileState> = BTreeMap::new();
    let mut events = Vec::new();

    for scan in &ordered {
        let current_by_site =
            adler_core::integrity::decisions_with_rules(&scan.outcomes, |site, rule| {
                if let Some(state) = states.get_mut(site)
                    && state.provenance.as_ref() != Some(rule)
                {
                    state.last_confirmed_found = None;
                }
            });
        let sites = timeline_site_names(&states, &current_by_site);

        for site in sites {
            apply_timeline_site(
                scan,
                &site,
                current_by_site.get(&site).copied(),
                &mut states,
                &mut events,
            );
        }
    }

    let profiles = states
        .into_values()
        .map(|state| TimelineProfile {
            site: state.label,
            url: state.url,
            first_seen_ms: state.first_seen_ms,
            last_seen_ms: state.last_seen_ms,
            present_in_latest: state.last_verdict == Some(MatchKind::Found),
            last_verdict: state.last_verdict,
        })
        .collect();

    ScanTimeline {
        username,
        scan_count: ordered.len(),
        from_ms,
        to_ms,
        profiles,
        events,
    }
}

fn timeline_site_names(
    states: &BTreeMap<String, TimelineProfileState>,
    current_by_site: &BTreeMap<String, &CheckOutcome>,
) -> Vec<String> {
    let mut sites: Vec<String> = states.keys().cloned().collect();
    for site in current_by_site.keys() {
        if !states.contains_key(site.as_str()) {
            sites.push((*site).clone());
        }
    }
    sites.sort();
    sites.dedup();
    sites
}

fn apply_timeline_site(
    scan: &PersistedScan,
    site: &str,
    current: Option<&CheckOutcome>,
    states: &mut BTreeMap<String, TimelineProfileState>,
    events: &mut Vec<TimelineEvent>,
) {
    if let (Some(row), Some(state)) = (current, states.get_mut(site)) {
        if state.last_confirmed_found.is_none() {
            // A new rule starts an independent baseline. It cannot remove
            // a previous match or retroactively change the earlier facts.
            if row.kind.is_found() {
                state.update_found(row, scan.created_at_ms, &scan.username);
            } else {
                state.last_verdict = Some(MatchKind::Uncertain);
            }
            return;
        }
        state.label.clone_from(&row.site);
    }
    let current_kind = current.map(|outcome| outcome.kind);
    let was_present = states
        .get(site)
        .is_some_and(|state| state.last_confirmed_found == Some(true));

    if current_kind == Some(MatchKind::Found) {
        apply_found_timeline_site(scan, site, current.expect("found outcome"), states, events);
    } else if was_present && current_kind == Some(MatchKind::NotFound) {
        apply_disappeared_timeline_site(scan, site, current, current_kind, states, events);
    } else if let Some(state) = states.get_mut(site) {
        // Gaps change the latest observation but preserve the last conclusive verdict.
        state.last_verdict = current_kind;
        if let Some(outcome) = current {
            state.url.clone_from(&outcome.url);
        }
    }
}

fn apply_found_timeline_site(
    scan: &PersistedScan,
    site: &str,
    outcome: &CheckOutcome,
    states: &mut BTreeMap<String, TimelineProfileState>,
    events: &mut Vec<TimelineEvent>,
) {
    let current_kind = Some(outcome.kind);
    let had_state = states.contains_key(site);
    let was_present = states
        .get(site)
        .is_some_and(|state| state.last_confirmed_found == Some(true));
    let state = states
        .entry(site.to_owned())
        .or_insert_with(|| TimelineProfileState::new(outcome, scan.created_at_ms, &scan.username));

    if !had_state {
        events.push(timeline_event(
            scan,
            &outcome.site,
            &outcome.url,
            TimelineEventKind::FirstSeen,
            None,
            current_kind,
            None,
        ));
    } else if !was_present {
        events.push(timeline_event(
            scan,
            &outcome.site,
            &outcome.url,
            TimelineEventKind::Reappeared,
            Some(MatchKind::NotFound),
            current_kind,
            None,
        ));
    } else if state.content != outcome.profile_content_for(&scan.username) {
        events.push(timeline_event(
            scan,
            &outcome.site,
            &outcome.url,
            TimelineEventKind::EvidenceChanged,
            Some(MatchKind::Found),
            current_kind,
            Some(EvidenceChange {
                site: outcome.site.clone(),
                before_enrichment: state.last_found_enrichment.clone(),
                after_enrichment: outcome.enrichment.clone(),
                before_profile_evidence: state.last_found_profile_evidence.clone(),
                after_profile_evidence: outcome.profile_evidence.clone(),
            }),
        ));
    }

    states
        .get_mut(site)
        .expect("state inserted before found update")
        .update_found(outcome, scan.created_at_ms, &scan.username);
}

fn apply_disappeared_timeline_site(
    scan: &PersistedScan,
    site: &str,
    current: Option<&CheckOutcome>,
    current_kind: Option<MatchKind>,
    states: &mut BTreeMap<String, TimelineProfileState>,
    events: &mut Vec<TimelineEvent>,
) {
    let state = states
        .get_mut(site)
        .expect("present state exists before disappearance");
    let url = current.map_or_else(|| state.url.clone(), |outcome| outcome.url.clone());
    events.push(timeline_event(
        scan,
        &state.label,
        &url,
        TimelineEventKind::Disappeared,
        Some(MatchKind::Found),
        current_kind,
        None,
    ));
    state.last_confirmed_found = Some(false);
    state.last_verdict = current_kind;
    if let Some(outcome) = current {
        state.url.clone_from(&outcome.url);
    }
}

fn timeline_event(
    scan: &PersistedScan,
    site: &str,
    url: &str,
    kind: TimelineEventKind,
    before: Option<MatchKind>,
    after: Option<MatchKind>,
    evidence_change: Option<EvidenceChange>,
) -> TimelineEvent {
    TimelineEvent {
        scan_id: scan.scan_id.clone(),
        at_ms: scan.created_at_ms,
        site: site.to_owned(),
        url: url.to_owned(),
        kind,
        before,
        after,
        evidence_change,
    }
}

#[derive(Debug, Clone)]
struct TimelineProfileState {
    label: String,
    provenance: Option<adler_core::provenance::RuleProvenance>,
    url: String,
    first_seen_ms: u64,
    last_seen_ms: u64,
    // None means a revision boundary invalidated the comparison baseline.
    last_confirmed_found: Option<bool>,
    last_verdict: Option<MatchKind>,
    content: adler_core::ProfileContent,
    last_found_enrichment: BTreeMap<String, String>,
    last_found_profile_evidence: Vec<ProfileEvidence>,
}

impl TimelineProfileState {
    fn new(outcome: &CheckOutcome, at_ms: u64, username: &str) -> Self {
        Self {
            label: outcome.site.clone(),
            provenance: outcome.provenance.clone(),
            url: outcome.url.clone(),
            first_seen_ms: at_ms,
            last_seen_ms: at_ms,
            last_confirmed_found: Some(true),
            last_verdict: Some(outcome.kind),
            content: outcome.profile_content_for(username),
            last_found_enrichment: outcome.enrichment.clone(),
            last_found_profile_evidence: outcome.profile_evidence.clone(),
        }
    }

    fn update_found(&mut self, outcome: &CheckOutcome, at_ms: u64, username: &str) {
        self.label.clone_from(&outcome.site);
        self.provenance.clone_from(&outcome.provenance);
        self.content = outcome.profile_content_for(username);
        self.url.clone_from(&outcome.url);
        self.last_seen_ms = at_ms;
        self.last_confirmed_found = Some(true);
        self.last_verdict = Some(outcome.kind);
        self.last_found_enrichment = outcome.enrichment.clone();
        self.last_found_profile_evidence
            .clone_from(&outcome.profile_evidence);
    }
}

fn outcomes_by_site(outcomes: &[CheckOutcome]) -> BTreeMap<String, &CheckOutcome> {
    adler_core::integrity::decisions(outcomes)
}

/// Default directory for persisted scans.
///
/// Mirrors [`adler_core::Cache::default_path`]'s discovery rules:
/// `$XDG_CACHE_HOME/adler/scans/` → `$HOME/.cache/adler/scans/` →
/// a relative fallback. The directory is created lazily on first save.
#[must_use]
pub fn default_dir() -> PathBuf {
    if let Some(xdg) = std::env::var_os("XDG_CACHE_HOME") {
        return PathBuf::from(xdg).join("adler").join("scans");
    }
    if let Some(home) = std::env::var_os("HOME") {
        return PathBuf::from(home)
            .join(".cache")
            .join("adler")
            .join("scans");
    }
    PathBuf::from("adler-scans")
}

/// First publication must never replace an unrelated file with the same ID.
pub(crate) async fn create(dir: &Path, scan: PersistedScan) -> Result<()> {
    write_scan(dir, scan, true).await
}

#[cfg(test)]
pub(crate) async fn save(dir: &Path, scan: &PersistedScan) -> Result<()> {
    write_scan(dir, scan.clone(), false).await
}

async fn write_scan(dir: &Path, mut scan: PersistedScan, create: bool) -> Result<()> {
    let dir = dir.to_owned();
    tokio::task::spawn_blocking(move || {
        std::fs::create_dir_all(&dir)?;
        let _lock = crate::commit::lock(&dir)?;
        scan.refresh_derived_fields();
        if crate::history_store::needs_fallback(&scan) {
            let mut document = serde_json::to_value(&scan)?;
            if let Some(rows) = document["outcomes"].as_array_mut() {
                for row in rows {
                    crate::history_store::encode_reason(row);
                }
            }
            crate::commit::publish(&dir, &scan.scan_id, &document, create)
        } else {
            crate::commit::publish_native(&dir, &scan, create)
        }
    })
    .await
    .map_err(|e| Error::Persist(std::io::Error::other(e)))?
    .map_err(Error::Persist)
}

/// Missing IDs are distinct from invalid or inaccessible saved scans.
pub(crate) async fn try_load(
    dir: &Path,
    scan_id: &ScanId,
) -> std::io::Result<Option<PersistedScan>> {
    let dir = dir.to_owned();
    let id = scan_id.as_str().to_owned();
    match tokio::task::spawn_blocking(move || crate::history_store::read_scan(&dir, &id))
        .await
        .map_err(std::io::Error::other)?
    {
        Ok(scan) => Ok(Some(scan)),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error),
    }
}

/// Snapshot and SSE views only use neighbours to corroborate profile facts.
/// Reports, timelines and listings still need the full directory contents.
pub(crate) async fn overlay_history(
    dir: &Path,
    scan: &PersistedScan,
) -> std::io::Result<Vec<PersistedScan>> {
    if scan
        .outcomes
        .iter()
        .any(|row| !row.profile_evidence.is_empty())
    {
        return try_load_all(dir).await;
    }
    // Preserve directory access and enumeration errors even when no previous
    // profile can affect the result. Match read_history before the first save.
    let dir = dir.to_owned();
    tokio::task::spawn_blocking(move || {
        match std::fs::read_dir(dir) {
            Ok(mut entries) => entries.try_for_each(|entry| entry.map(drop))?,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(e),
        }
        Ok(Vec::new())
    })
    .await
    .map_err(std::io::Error::other)?
}

pub(crate) async fn try_load_all(dir: &Path) -> std::io::Result<Vec<PersistedScan>> {
    let dir = dir.to_owned();
    let history = tokio::task::spawn_blocking(move || crate::history_store::read_history(&dir))
        .await
        .map_err(std::io::Error::other)??;
    if history.skipped > 0 {
        tracing::warn!(
            skipped = history.skipped,
            "invalid or unreadable history entries"
        );
    }
    Ok(history.records.into_iter().map(|r| r.scan).collect())
}

#[cfg(test)]
pub(crate) async fn load(dir: &Path, scan_id: &ScanId) -> Option<PersistedScan> {
    try_load(dir, scan_id).await.unwrap()
}

#[cfg(test)]
pub(crate) async fn load_all(dir: &Path) -> Vec<PersistedScan> {
    try_load_all(dir).await.unwrap()
}

/// Keep the same deterministic order for listings and retention, including ties.
pub(crate) fn history_key(created_at_ms: u64, id: &ScanId) -> (std::cmp::Reverse<u64>, &str) {
    history_order(created_at_ms, id.as_str())
}

fn history_order(created_at_ms: u64, id: &str) -> (std::cmp::Reverse<u64>, &str) {
    (std::cmp::Reverse(created_at_ms), id)
}

type Fingerprint = [u8; 32];

/// Process-local cache of strict validation results. Never store paths,
/// usernames or outcomes. Bind the validation to the filename as well as
/// all file bytes. Size and mtime alone cannot establish freshness.
#[derive(Default)]
struct RetentionCache {
    entries: std::collections::HashMap<Fingerprint, Option<u64>>,
    order: std::collections::VecDeque<Fingerprint>,
}

impl RetentionCache {
    fn remember(&mut self, digest: Fingerprint, time: Option<u64>) {
        const CAPACITY: usize = 1024;
        if self.entries.insert(digest, time).is_none() {
            self.order.push_back(digest);
        }
        if self.order.len() > CAPACITY
            && let Some(oldest) = self.order.pop_front()
        {
            self.entries.remove(&oldest);
        }
    }
}

fn fingerprint(id: &str, bytes: &[u8]) -> Fingerprint {
    use sha2::{Digest, Sha256};
    Sha256::new()
        .chain_update(b"adler-retention-v1\0")
        .chain_update(id)
        .chain_update([0])
        .chain_update(bytes)
        .finalize()
        .into()
}

fn validated_timestamp(id: &str, bytes: &[u8], digest: Fingerprint) -> Option<u64> {
    use std::sync::{LazyLock, Mutex};
    static CACHE: LazyLock<Mutex<RetentionCache>> = LazyLock::new(Mutex::default);
    if let Ok(cache) = CACHE.lock()
        && let Some(time) = cache.entries.get(&digest)
    {
        return *time;
    }
    let time = crate::history_store::retention_key_bytes(id, bytes).map(|key| key.0);
    if let Ok(mut cache) = CACHE.lock() {
        cache.remember(digest, time);
    }
    time
}

struct Candidate {
    path: PathBuf,
    id: ScanId,
    time: u64,
    digest: Fingerprint,
}

impl Candidate {
    /// Never trust the memoized timestamp to authorize deletion. This
    /// check runs under the same lock as publication and retry.
    fn remove(self) -> std::io::Result<()> {
        let changed = || std::io::Error::other("retention candidate changed during pruning");
        if !std::fs::symlink_metadata(&self.path)?.is_file() {
            return Err(changed());
        }
        let bytes = std::fs::read(&self.path)?;
        let id = self.id.as_str();
        if fingerprint(id, &bytes) != self.digest
            || crate::history_store::retention_key_bytes(id, &bytes) != Some((self.time, self.id))
        {
            return Err(changed());
        }
        std::fs::remove_file(self.path)
    }
}

/// Validation is independent of the read projection. Below capacity we
/// still avoid reading file bodies altogether. Never retain payload bytes
/// across iterations or derive a deletion path from a record.
fn expired_paths(dir: &Path, keep_newest: usize) -> std::io::Result<Vec<Candidate>> {
    // A normal save reaches the limit or exceeds it by one. At the limit
    // there is no need to allocate a full path for each directory entry.
    let mut names = Vec::with_capacity(keep_newest.min(MAX_PERSISTED_SCANS) + 1);
    for entry in std::fs::read_dir(dir)? {
        let entry = entry?;
        let name = PathBuf::from(entry.file_name());
        if name.extension().is_some_and(|ext| ext == "json") && entry.file_type()?.is_file() {
            names.push(name);
        }
    }
    if names.len() <= keep_newest {
        return Ok(Vec::new());
    }
    let mut scans = Vec::with_capacity(names.len().min(MAX_PERSISTED_SCANS + 1));
    // Only validation runs concurrently. Keep large payloads serialized,
    // and finish every check before selecting or deleting any candidate.
    let large = std::sync::Mutex::new(());
    let parts = crate::history_store::map_file_chunks(&names, |group| {
        let mut path = dir.to_owned();
        let mut valid = Vec::with_capacity(group.len());
        for name in group {
            let Some(id) = name.file_stem().and_then(|s| s.to_str()) else {
                continue;
            };
            path.push(name);
            let metadata = std::fs::symlink_metadata(&path)?;
            if metadata.is_file() {
                let _guard = if metadata.len() > 128 * 1024 {
                    let guard = large
                        .lock()
                        .unwrap_or_else(std::sync::PoisonError::into_inner);
                    if !std::fs::symlink_metadata(&path)?.is_file() {
                        return Err(std::io::Error::other(
                            "retention source changed during validation",
                        ));
                    }
                    Some(guard)
                } else {
                    None
                };
                let bytes = std::fs::read(&path)?;
                let digest = fingerprint(id, &bytes);
                if let Some(time) = validated_timestamp(id, &bytes, digest) {
                    valid.push((history_order(time, id), name, digest));
                }
            }
            path.pop();
        }
        Ok(valid)
    });
    for part in parts {
        scans.extend(part?);
    }
    if scans.len() <= keep_newest {
        return Ok(Vec::new());
    }
    // Keepers need no relative ordering. Preserve deterministic deletion
    // order for the expired suffix, even if an individual removal fails.
    scans.select_nth_unstable_by_key(keep_newest, |scan| scan.0);
    scans[keep_newest..].sort_unstable_by_key(|scan| scan.0);
    Ok(scans
        .into_iter()
        .skip(keep_newest)
        .map(|((std::cmp::Reverse(time), id), name, digest)| Candidate {
            id: ScanId::from(id.to_owned()),
            time,
            path: dir.join(name),
            digest,
        })
        .collect())
}

/// Distinguish maintenance failure from a successful save that evicted
/// nothing. Any remaining work is retried on the next publication.
pub(crate) async fn try_prune(dir: &Path, keep_newest: usize) -> std::io::Result<usize> {
    let dir = dir.to_owned();
    tokio::task::spawn_blocking(move || {
        let _lock = crate::commit::lock(&dir)?;
        let expired = expired_paths(&dir, keep_newest)?;
        let removed = expired.len();
        for candidate in expired {
            candidate.remove()?;
        }
        Ok(removed)
    })
    .await
    .map_err(std::io::Error::other)?
}

#[cfg(test)]
pub(crate) async fn prune(dir: &Path, keep_newest: usize) -> usize {
    try_prune(dir, keep_newest)
        .await
        .expect("retention succeeded")
}

#[cfg(test)]
mod tests {
    use super::*;
    use adler_core::{
        ConfidenceLabel, ConfidenceReason, EvidenceAccessPath, MatchKind, ProfileEvidence,
        TransportTier, UncertainReason,
    };
    use std::collections::BTreeMap;
    use tempfile::TempDir;

    fn sample(scan_id: &str, ts: u64) -> PersistedScan {
        PersistedScan {
            schema_version: PERSISTED_SCAN_SCHEMA_VERSION,
            scan_id: ScanId::from(scan_id.to_owned()),
            username: "alice".into(),
            request_context: None,
            undated: false,
            interrupted: false,
            source_status: None,
            summary_mismatch: false,
            integrity: None,
            site_count: 2,
            created_at_ms: ts,
            summary: Summary {
                found: 1,
                not_found: 1,
                uncertain: 0,
            },
            outcomes: vec![
                CheckOutcome {
                    provenance: None,
                    site: "GitHub".into(),
                    url: "https://github.com/alice".into(),
                    kind: MatchKind::Found,
                    reason: None,
                    elapsed_ms: 120,
                    enrichment: BTreeMap::new(),
                    evidence: vec!["HTTP 200 (status_found)".into()],
                    profile_evidence: Vec::new(),
                    confidence: adler_core::ConfidenceScore::default(),
                    transport: None,
                    escalations: 0,
                },
                CheckOutcome {
                    provenance: None,
                    site: "GitLab".into(),
                    url: "https://gitlab.com/alice".into(),
                    kind: MatchKind::NotFound,
                    reason: None,
                    elapsed_ms: 90,
                    enrichment: BTreeMap::new(),
                    evidence: vec!["HTTP 404 (status_not_found)".into()],
                    profile_evidence: Vec::new(),
                    confidence: adler_core::ConfidenceScore::default(),
                    transport: None,
                    escalations: 0,
                },
            ],
            identity_clusters: Vec::new(),
            elapsed_ms: 210,
        }
    }

    fn outcome(site: &str, kind: MatchKind) -> CheckOutcome {
        CheckOutcome {
            provenance: None,
            site: site.into(),
            url: format!("https://{site}.example/alice"),
            kind,
            reason: None,
            elapsed_ms: 10,
            enrichment: BTreeMap::new(),
            evidence: Vec::new(),
            profile_evidence: Vec::new(),
            confidence: adler_core::ConfidenceScore::default(),
            transport: None,
            escalations: 0,
        }
    }

    fn scan_with_outcomes(
        scan_id: &str,
        username: &str,
        ts: u64,
        outcomes: Vec<CheckOutcome>,
    ) -> PersistedScan {
        PersistedScan {
            schema_version: PERSISTED_SCAN_SCHEMA_VERSION,
            scan_id: ScanId::from(scan_id.to_owned()),
            username: username.to_owned(),
            request_context: None,
            undated: false,
            interrupted: false,
            source_status: None,
            summary_mismatch: false,
            integrity: None,
            site_count: outcomes.len(),
            created_at_ms: ts,
            summary: Summary::from_outcomes(&outcomes),
            outcomes,
            identity_clusters: Vec::new(),
            elapsed_ms: 10,
        }
    }

    fn found_with_website(site: &str, website: &str) -> CheckOutcome {
        found_with_website_at(site, website, None)
    }

    fn found_with_website_at(
        site: &str,
        website: &str,
        observed_at_ms: Option<u64>,
    ) -> CheckOutcome {
        let mut outcome = outcome(site, MatchKind::Found);
        outcome
            .profile_evidence
            .push(ProfileEvidence::from_enrichment_with_source(
                site,
                &outcome.url,
                "website",
                website,
                observed_at_ms,
                None,
            ));
        outcome
    }

    fn has_historical_reason(outcome: &CheckOutcome, count: usize) -> bool {
        outcome.confidence.reasons.iter().any(|reason| {
            matches!(
                reason,
                ConfidenceReason::HistoricalConsistency { count: actual } if *actual == count
            )
        })
    }

    fn large_outcomes(count: usize, generation: usize) -> Vec<CheckOutcome> {
        (0..count)
            .map(|idx| large_outcome(idx, generation))
            .collect()
    }

    fn large_outcome(idx: usize, generation: usize) -> CheckOutcome {
        let site = format!("LargeSite{idx:04}");
        let url = format!("https://large{idx:04}.example/alice");
        let mut kind = match idx % 20 {
            0 | 1 => MatchKind::Found,
            3 => MatchKind::Uncertain,
            _ => MatchKind::NotFound,
        };
        if generation > 0 && idx.is_multiple_of(20) {
            kind = MatchKind::NotFound;
        } else if generation > 0 && idx % 20 == 2 {
            kind = MatchKind::Found;
        }

        let mut outcome = CheckOutcome {
            provenance: None,
            site: site.clone(),
            url: url.clone(),
            kind,
            reason: (kind == MatchKind::Uncertain).then_some(UncertainReason::RateLimited),
            elapsed_ms: 10 + (idx % 75) as u64,
            enrichment: BTreeMap::new(),
            evidence: Vec::new(),
            profile_evidence: Vec::new(),
            confidence: adler_core::ConfidenceScore::default(),
            transport: Some(if idx.is_multiple_of(7) {
                TransportTier::Browser
            } else {
                TransportTier::Http
            }),
            escalations: u8::from(idx.is_multiple_of(7)),
        };

        match kind {
            MatchKind::Found => {
                let observed_at_ms = 1_781_192_451_000 + generation as u64 * 1_000 + idx as u64;
                let website = format!("https://identity-{:02}.example", idx % 25);
                let name = format!("Alice Group {:02}", idx % 50);
                let bio = if generation > 0 && idx % 20 == 1 {
                    format!("updated profile generation {generation} for {idx}")
                } else {
                    format!("stable profile generation 0 for {idx}")
                };
                for (field, value) in [
                    ("website", website.as_str()),
                    ("name", name.as_str()),
                    ("bio", bio.as_str()),
                ] {
                    outcome
                        .enrichment
                        .insert(field.to_owned(), value.to_owned());
                    outcome
                        .profile_evidence
                        .push(ProfileEvidence::from_enrichment_with_source(
                            &site,
                            &url,
                            field,
                            value,
                            Some(observed_at_ms),
                            Some(EvidenceAccessPath::new(
                                outcome.transport.unwrap_or(TransportTier::Http),
                                outcome.escalations,
                                idx.is_multiple_of(11),
                            )),
                        ));
                }
                outcome.evidence = vec![
                    "HTTP 200 (status_found)".to_owned(),
                    "body matched profile marker".to_owned(),
                ];
            }
            MatchKind::NotFound => {
                outcome.evidence = vec!["HTTP 404 (status_not_found)".to_owned()];
            }
            MatchKind::Uncertain => {}
        }
        outcome.refresh_confidence();
        outcome
    }

    fn large_persisted_scan(scan_id: &str, generation: usize) -> PersistedScan {
        let outcomes = large_outcomes(2_500, generation);
        let finished = FinishedScan {
            summary: Summary::from_outcomes(&outcomes),
            identity_clusters: adler_core::build_identity_clusters("alice", &outcomes),
            elapsed_ms: 30_000 + generation as u64,
            outcomes,
        };
        PersistedScan::from_finished(
            ScanId::from(scan_id.to_owned()),
            "alice".to_owned(),
            2_500,
            1_781_192_451_000 + generation as u64 * 10_000,
            finished,
        )
    }

    #[tokio::test]
    async fn save_then_load_roundtrips() {
        let tmp = TempDir::new().unwrap();
        let s = sample("abc123", 1_700_000_000_000);
        save(tmp.path(), &s).await.unwrap();

        let loaded = load(tmp.path(), &s.scan_id).await.expect("loaded");
        assert_eq!(loaded.scan_id, s.scan_id);
        assert_eq!(loaded.schema_version, PERSISTED_SCAN_SCHEMA_VERSION);
        assert_eq!(loaded.username, "alice");
        assert_eq!(loaded.outcomes.len(), 2);
        assert_eq!(loaded.outcomes[0].site, "GitHub");
        assert_eq!(loaded.summary.found, 1);
    }

    #[tokio::test]
    async fn overlay_skips_neighbours_only_when_no_profile_facts_can_match() {
        let tmp = TempDir::new().unwrap();
        let dir = tmp.path();
        let mut current = sample("current", 30);
        let previous = sample("previous", 20);
        save(dir, &previous).await.unwrap();
        let mut expected = current.clone();
        apply_historical_confidence_overlay(&mut expected, &[previous]);
        let history = overlay_history(dir, &current).await.unwrap();
        assert!(history.is_empty());
        apply_historical_confidence_overlay(&mut current, &history);
        assert_eq!(
            serde_json::to_value(&current).unwrap(),
            serde_json::to_value(expected).unwrap()
        );
        assert!(
            overlay_history(&dir.join("previous.json"), &current)
                .await
                .is_err()
        );
        current.outcomes[0] = found_with_website("GitHub", "https://alice.dev");
        assert_eq!(overlay_history(dir, &current).await.unwrap().len(), 1);
    }

    #[test]
    fn historical_overlay_adds_reason_after_two_prior_stable_found_observations() {
        let mut current = scan_with_outcomes(
            "current",
            "alice",
            30,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let previous = scan_with_outcomes(
            "previous",
            "alice",
            20,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let older = scan_with_outcomes(
            "older",
            "alice",
            10,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );

        apply_historical_confidence_overlay(&mut current, &[previous, older]);

        assert!(has_historical_reason(&current.outcomes[0], 2));
        assert_eq!(current.outcomes[0].confidence.score, 75);
    }

    #[test]
    fn historical_overlay_ignores_single_prior_found() {
        let mut current = scan_with_outcomes(
            "current",
            "alice",
            20,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let previous = scan_with_outcomes(
            "previous",
            "alice",
            10,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );

        apply_historical_confidence_overlay(&mut current, &[previous]);

        assert!(!has_historical_reason(&current.outcomes[0], 1));
        assert_eq!(current.outcomes[0].confidence.score, 75);
    }

    #[test]
    fn historical_overlay_resets_on_explicit_non_found() {
        let mut current = scan_with_outcomes(
            "current",
            "alice",
            40,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let previous = scan_with_outcomes(
            "previous",
            "alice",
            30,
            vec![outcome("GitHub", MatchKind::NotFound)],
        );
        let older = scan_with_outcomes(
            "older",
            "alice",
            20,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let oldest = scan_with_outcomes(
            "oldest",
            "alice",
            10,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );

        apply_historical_confidence_overlay(&mut current, &[previous, older, oldest]);

        assert!(!has_historical_reason(&current.outcomes[0], 2));
        assert_eq!(current.outcomes[0].confidence.score, 75);
    }

    #[test]
    fn historical_overlay_ignores_source_timestamp_changes() {
        let mut current = scan_with_outcomes(
            "current",
            "alice",
            30,
            vec![found_with_website_at(
                "GitHub",
                "https://alice.dev",
                Some(30),
            )],
        );
        let previous = scan_with_outcomes(
            "previous",
            "alice",
            20,
            vec![found_with_website_at(
                "GitHub",
                "https://alice.dev",
                Some(20),
            )],
        );
        let older = scan_with_outcomes(
            "older",
            "alice",
            10,
            vec![found_with_website_at(
                "GitHub",
                "https://alice.dev",
                Some(10),
            )],
        );

        apply_historical_confidence_overlay(&mut current, &[previous, older]);

        assert!(has_historical_reason(&current.outcomes[0], 2));
    }

    #[test]
    fn historical_overlay_adds_cluster_co_occurrence_reason() {
        let mut current = scan_with_outcomes(
            "current",
            "alice",
            30,
            vec![
                found_with_website("GitHub", "https://alice.dev"),
                found_with_website("GitLab", "https://alice.dev"),
            ],
        );
        let previous = scan_with_outcomes(
            "previous",
            "alice",
            20,
            vec![
                found_with_website("GitHub", "https://alice.dev"),
                found_with_website("GitLab", "https://alice.dev"),
            ],
        );
        let older = scan_with_outcomes(
            "older",
            "alice",
            10,
            vec![
                found_with_website("GitHub", "https://alice.dev"),
                found_with_website("GitLab", "https://alice.dev"),
            ],
        );

        apply_historical_confidence_overlay(&mut current, &[previous, older]);

        assert_eq!(current.identity_clusters.len(), 1);
        assert_eq!(current.identity_clusters[0].confidence, 90);
        assert!(
            current.identity_clusters[0]
                .reasons
                .contains(&adler_core::ClusterReason::HistoricalCoOccurrence)
        );
    }

    #[test]
    fn weak_status_only_result_remains_medium_capped_with_history() {
        let mut current_outcome = outcome("GitHub", MatchKind::Found);
        current_outcome.evidence = vec!["HTTP 200 (status_found)".to_owned()];
        let mut previous_outcome = outcome("GitHub", MatchKind::Found);
        previous_outcome.evidence = current_outcome.evidence.clone();
        let mut older_outcome = outcome("GitHub", MatchKind::Found);
        older_outcome.evidence = current_outcome.evidence.clone();

        let mut current = scan_with_outcomes("current", "alice", 30, vec![current_outcome]);
        let previous = scan_with_outcomes("previous", "alice", 20, vec![previous_outcome]);
        let older = scan_with_outcomes("older", "alice", 10, vec![older_outcome]);

        apply_historical_confidence_overlay(&mut current, &[previous, older]);

        assert!(!has_historical_reason(&current.outcomes[0], 2));
        assert_eq!(
            current.outcomes[0].confidence.label,
            ConfidenceLabel::Medium
        );
        assert_eq!(current.outcomes[0].confidence.score, 70);
    }

    #[tokio::test]
    async fn historical_overlay_does_not_rewrite_persisted_json() {
        let tmp = TempDir::new().unwrap();
        let current = scan_with_outcomes(
            "current",
            "alice",
            30,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let previous = scan_with_outcomes(
            "previous",
            "alice",
            20,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        let older = scan_with_outcomes(
            "older",
            "alice",
            10,
            vec![found_with_website("GitHub", "https://alice.dev")],
        );
        save(tmp.path(), &current).await.unwrap();
        save(tmp.path(), &previous).await.unwrap();
        save(tmp.path(), &older).await.unwrap();

        let current_path = tmp.path().join("current.json");
        let before = fs::read(&current_path).await.unwrap();
        let related = load_all(tmp.path()).await;
        let mut loaded = load(tmp.path(), &ScanId::from("current".to_owned()))
            .await
            .unwrap();

        apply_historical_confidence_overlay(&mut loaded, &related);

        let after = fs::read(&current_path).await.unwrap();
        assert_eq!(before, after);
        assert!(has_historical_reason(&loaded.outcomes[0], 2));
    }

    #[tokio::test]
    async fn save_writes_schema_version() {
        let tmp = TempDir::new().unwrap();
        let s = sample("abc123", 1_700_000_000_000);
        save(tmp.path(), &s).await.unwrap();

        let raw = fs::read_to_string(tmp.path().join("abc123.json"))
            .await
            .unwrap();
        let value: serde_json::Value = serde_json::from_str(&raw).unwrap();
        assert_eq!(
            value["schema_version"],
            serde_json::json!(PERSISTED_SCAN_SCHEMA_VERSION)
        );
    }

    #[tokio::test]
    async fn save_skips_empty_identity_clusters() {
        let tmp = TempDir::new().unwrap();
        let s = sample("empty-clusters", 1_700_000_000_000);
        save(tmp.path(), &s).await.unwrap();

        let raw = fs::read_to_string(tmp.path().join("empty-clusters.json"))
            .await
            .unwrap();
        let value: serde_json::Value = serde_json::from_str(&raw).unwrap();
        assert_eq!(
            value["schema_version"],
            serde_json::json!(PERSISTED_SCAN_SCHEMA_VERSION)
        );
        assert!(
            value.get("identity_clusters").is_none(),
            "empty cluster cache should stay absent from persisted JSON"
        );
    }

    #[tokio::test]
    async fn save_writes_derived_identity_clusters() {
        let tmp = TempDir::new().unwrap();
        let mut s = sample("clusters", 1_700_000_000_000);
        s.outcomes = vec![
            found_with_website("GitHub", "https://alice.dev"),
            found_with_website("GitLab", "https://alice.dev"),
        ];

        save(tmp.path(), &s).await.unwrap();

        let raw = fs::read_to_string(tmp.path().join("clusters.json"))
            .await
            .unwrap();
        let value: serde_json::Value = serde_json::from_str(&raw).unwrap();
        assert_eq!(value["identity_clusters"].as_array().unwrap().len(), 1);
        assert_eq!(
            value["identity_clusters"][0]["members"]
                .as_array()
                .unwrap()
                .len(),
            2
        );
    }

    #[tokio::test]
    async fn save_roundtrips_request_context() {
        let tmp = TempDir::new().unwrap();
        let context = ScanRequestContext {
            catalog_size: Some(12),
            username: "alice".into(),
            derived_from: Some(ScanId::from("previous".to_owned())),
            only: vec!["Git".into()],
            exclude: Vec::new(),
            tag: vec!["coding".into()],
            exclude_tag: vec!["nsfw".into()],
            top: Some(100),
            nsfw: false,
            concurrency: Some(8),
            deadline_secs: Some(30),
            egress_names: vec!["us-resi".into()],
            disabled_matches: vec![PersistedDisabledMatch {
                name: "Threads".into(),
                url: "https://www.threads.net/@{username}".into(),
                tags: vec!["social".into()],
                disabled_reason: "Honest Limits: login wall".into(),
            }],
        };
        let s = sample("ctx", 1_700_000_000_000).with_request_context(context.clone());
        save(tmp.path(), &s).await.unwrap();

        let loaded = load(tmp.path(), &s.scan_id).await.expect("loaded");
        assert_eq!(loaded.request_context, Some(context));
    }

    #[test]
    fn diff_scans_reports_added_removed_and_verdict_changes() {
        let mut previous = sample("old", 1_000);
        previous.outcomes = vec![
            outcome("GitHub", MatchKind::Found),
            outcome("Reddit", MatchKind::Found),
            outcome("Mastodon", MatchKind::NotFound),
        ];
        let mut current = sample("new", 2_000);
        current.outcomes = vec![
            outcome("GitHub", MatchKind::Found),
            outcome("Reddit", MatchKind::NotFound),
            outcome("Mastodon", MatchKind::Found),
        ];

        let diff = diff_scans(&previous, &current);

        assert_eq!(diff.from_scan_id.as_str(), "old");
        assert_eq!(diff.to_scan_id.as_str(), "new");
        assert_eq!(
            diff.added_found
                .iter()
                .map(|outcome| outcome.site.as_str())
                .collect::<Vec<_>>(),
            ["Mastodon"]
        );
        assert_eq!(
            diff.removed_found
                .iter()
                .map(|outcome| outcome.site.as_str())
                .collect::<Vec<_>>(),
            ["Reddit"]
        );
        assert_eq!(diff.verdict_changes.len(), 2);
        assert_eq!(diff.verdict_changes[0].site, "Mastodon");
        assert_eq!(diff.verdict_changes[0].before, MatchKind::NotFound);
        assert_eq!(diff.verdict_changes[0].after, MatchKind::Found);
        assert_eq!(diff.verdict_changes[1].site, "Reddit");
        assert!(diff.evidence_changes.is_empty());
    }

    #[test]
    fn diff_scans_reports_profile_evidence_changes_for_still_found_sites() {
        let mut previous = sample("old", 1_000);
        let mut old_github = outcome("GitHub", MatchKind::Found);
        old_github.enrichment.insert("name".into(), "Alice".into());
        old_github
            .profile_evidence
            .push(adler_core::ProfileEvidence::from_enrichment(
                "GitHub",
                "https://github.example/alice",
                "name",
                "Alice",
            ));
        previous.outcomes = vec![old_github];

        let mut current = sample("new", 2_000);
        let mut new_github = outcome("GitHub", MatchKind::Found);
        new_github
            .enrichment
            .insert("name".into(), "Alice Liddell".into());
        new_github
            .profile_evidence
            .push(adler_core::ProfileEvidence::from_enrichment(
                "GitHub",
                "https://github.example/alice",
                "name",
                "Alice Liddell",
            ));
        current.outcomes = vec![new_github];

        let diff = diff_scans(&previous, &current);

        assert!(diff.added_found.is_empty());
        assert!(diff.removed_found.is_empty());
        assert!(diff.verdict_changes.is_empty());
        assert_eq!(diff.evidence_changes.len(), 1);
        assert_eq!(diff.evidence_changes[0].site, "GitHub");
        assert_eq!(
            diff.evidence_changes[0]
                .before_enrichment
                .get("name")
                .unwrap(),
            "Alice"
        );
        assert_eq!(
            diff.evidence_changes[0]
                .after_enrichment
                .get("name")
                .unwrap(),
            "Alice Liddell"
        );
    }

    #[test]
    fn timeline_tracks_first_seen_disappeared_and_reappeared() {
        let mut first = sample("first", 1_000);
        first.outcomes = vec![outcome("GitHub", MatchKind::Found)];
        let mut second = sample("second", 2_000);
        second.outcomes = vec![outcome("GitHub", MatchKind::NotFound)];
        let mut third = sample("third", 3_000);
        third.outcomes = vec![outcome("GitHub", MatchKind::Found)];

        let timeline = build_scan_timeline(&[third, first, second]);

        assert_eq!(timeline.username, "alice");
        assert_eq!(timeline.scan_count, 3);
        assert_eq!(timeline.from_ms, Some(1_000));
        assert_eq!(timeline.to_ms, Some(3_000));
        assert_eq!(timeline.profiles.len(), 1);
        assert_eq!(timeline.profiles[0].site, "GitHub");
        assert_eq!(timeline.profiles[0].first_seen_ms, 1_000);
        assert_eq!(timeline.profiles[0].last_seen_ms, 3_000);
        assert!(timeline.profiles[0].present_in_latest);
        assert_eq!(
            timeline
                .events
                .iter()
                .map(|event| event.kind)
                .collect::<Vec<_>>(),
            [
                TimelineEventKind::FirstSeen,
                TimelineEventKind::Disappeared,
                TimelineEventKind::Reappeared
            ]
        );
        assert_eq!(timeline.events[1].before, Some(MatchKind::Found));
        assert_eq!(timeline.events[1].after, Some(MatchKind::NotFound));
    }

    #[test]
    fn saved_conflict_is_read_only_and_does_not_erase_a_confirmed_match() {
        let found = outcome("Example", MatchKind::Found);
        let absent = outcome("Example", MatchKind::NotFound);
        let old = scan_with_outcomes("old", "alice", 1, vec![found.clone()]);
        let new = scan_with_outcomes("new", "alice", 3, vec![absent.clone()]);
        let input = scan_with_outcomes("bad", "alice", 2, vec![found, absent]);
        let bytes = serde_json::to_vec(&input).unwrap();
        assert_eq!(
            crate::history_store::classify_snapshot("bad", &bytes),
            (true, false)
        );
        let bad = crate::history_store::decode(serde_json::from_slice(&bytes).unwrap(), "bad")
            .unwrap()
            .scan;
        assert!(bad.row_index("Example").is_err());
        assert_eq!(bad.summary.uncertain, 2);
        assert!(diff_scans(&old, &bad).removed_found.is_empty());
        let timeline = build_scan_timeline(&[old, bad, new]);
        assert_eq!(timeline.events.len(), 2);
        assert_eq!(timeline.events[1].at_ms, 3);
        assert_eq!(timeline.events[1].kind, TimelineEventKind::Disappeared);
    }

    #[tokio::test]
    async fn undated_projection_stays_outside_history_after_save_and_reimport() {
        use crate::history_store::{decode, earlier, read_document, read_summaries};
        use serde_json::json;

        let tmp = TempDir::new().unwrap();
        let mut legacy = json!(sample("legacy", 0));
        legacy["schema_version"] = json!(2);
        legacy.as_object_mut().unwrap().remove("created_at_ms");
        let imported = decode(legacy, "legacy").unwrap().scan;
        assert!(imported.undated);
        create(tmp.path(), imported).await.unwrap();
        let (record, mut projection) = read_document(tmp.path(), "legacy").unwrap();
        assert_eq!(record.started_at, None);
        assert_eq!(projection["undated"], true);
        assert_eq!(projection["created_at_ms"], 0);
        let (list, skipped) = read_summaries(tmp.path(), None).unwrap();
        assert_eq!(skipped, 0);
        assert_eq!(list[0].created_at_ms, None);
        assert_eq!(list[0].started_at, None);

        projection["schema_version"] = json!(5);
        let undated = decode(projection.clone(), "legacy").unwrap().scan;
        let dated = sample("dated", 1);
        assert!(!earlier(&undated, &dated));
        assert_eq!(
            build_investigation_report(undated.clone(), std::slice::from_ref(&dated))
                .timeline
                .len(),
            0
        );
        assert_eq!(
            build_investigation_report(dated.clone(), &[undated]),
            build_investigation_report(dated.clone(), &[])
        );
        create(tmp.path(), dated.clone()).await.unwrap();
        for id in ["dated", "legacy"] {
            let (_, manifest) = crate::replay::capture(tmp.path(), id).unwrap();
            assert_eq!(json!(manifest)["prior"], json!([]));
            assert_eq!(json!(manifest)["excluded"]["undated"], 1);
        }
        projection["created_at_ms"] = json!(1);
        assert!(decode(projection.clone(), "legacy").is_err());
        projection["created_at_ms"] = json!(0);
        projection["started_at"] = json!("1970-01-01T00:00:00Z");
        assert!(decode(projection, "legacy").is_err());
        let epoch = decode(json!(sample("epoch", 0)), "epoch").unwrap();
        assert!(epoch.started_at.is_some());
        assert!(earlier(&epoch.scan, &dated));
    }

    #[test]
    fn latest_prior_revision_conflict_is_order_independent_and_stops_support() {
        use adler_core::integrity::IssueKind;
        let row = |revision: &str| {
            let mut row = found_with_website("Example", "https://fixture.invalid");
            row.provenance = Some(adler_core::provenance::RuleProvenance {
                site_id: "stable".into(),
                rule_revision: revision.into(),
            });
            row
        };
        let old = scan_with_outcomes("first", "alice", 1, vec![row("A")]);
        let next = scan_with_outcomes("second", "alice", 2, vec![row("A")]);
        let current = scan_with_outcomes("current", "alice", 4, vec![row("A")]);
        let prior = |revisions: &[&str]| {
            scan_with_outcomes(
                "prior",
                "alice",
                3,
                revisions.iter().map(|revision| row(revision)).collect(),
            )
        };
        assert_eq!(
            historical_consistency_counts(&current, &[old.clone(), next.clone()])["Example"],
            2
        );
        let mut expected = None;
        for revisions in [["A", "B"], ["B", "A"]] {
            let conflict = prior(&revisions);
            for scans in [
                [old.clone(), next.clone(), conflict.clone()],
                [old.clone(), conflict.clone(), next.clone()],
                [next.clone(), old.clone(), conflict.clone()],
                [next.clone(), conflict.clone(), old.clone()],
                [conflict.clone(), old.clone(), next.clone()],
                [conflict, next.clone(), old.clone()],
            ] {
                assert!(historical_consistency_counts(&current, &scans).is_empty());
                let report = build_investigation_report(current.clone(), &scans);
                let issues = &report.integrity.as_ref().unwrap().issues;
                assert_eq!(issues.len(), 1);
                assert_eq!(issues[0].kind, IssueKind::AmbiguousPrior);
                assert_eq!(issues[0].offsets, [0]);
                assert_eq!(expected.get_or_insert_with(|| report.clone()), &report);
            }
        }
        for rows in [&["A"][..], &["A", "A"]] {
            assert!(
                build_investigation_report(current.clone(), &[prior(rows)])
                    .integrity
                    .is_none()
            );
        }
        let changed = build_investigation_report(current, &[prior(&["B"])]);
        assert_eq!(
            changed.integrity.unwrap().issues[0].kind,
            IssueKind::RuleChanged
        );
    }

    #[test]
    fn timeline_resets_after_revision_changes_and_ambiguous_rules() {
        use MatchKind::{Found, NotFound, Uncertain};
        let row = |revision: &str, kind| {
            let mut row = outcome("Fixture", kind);
            row.provenance = Some(adler_core::provenance::RuleProvenance {
                site_id: "stable".into(),
                rule_revision: revision.into(),
            });
            if kind == Uncertain {
                row.reason = Some(adler_core::UncertainReason::InconclusiveEvidence);
            }
            row
        };
        let old = scan_with_outcomes("first", "fixture", 1, vec![row("A", Found)]);
        for middle in [
            vec![row("B", Uncertain)],
            vec![row("B", NotFound)],
            vec![row("A", Found), row("B", NotFound)],
            vec![row("B", NotFound), row("A", Found)],
            vec![row("B", Found), row("B", NotFound)],
        ] {
            let mid = scan_with_outcomes("mid", "fixture", 2, middle);
            for revision in ["A", "B"] {
                let last = scan_with_outcomes("last", "fixture", 3, vec![row(revision, NotFound)]);
                let mut scans = vec![old.clone(), mid.clone(), last.clone()];
                let timeline = build_scan_timeline(&scans);
                assert_eq!(timeline.events.len(), 1);
                assert_eq!(timeline.profiles[0].last_verdict, Some(Uncertain));
                let report = build_investigation_report(last, &scans[..2]);
                assert_eq!(report.timeline.len(), 1);
                assert_eq!(report.timeline[0].scan_id.as_deref(), Some("first"));
                // A fresh positive re-establishes a baseline without a false reappearance.
                scans.push(scan_with_outcomes(
                    "fresh",
                    "fixture",
                    4,
                    vec![row(revision, Found)],
                ));
                scans.push(scan_with_outcomes(
                    "gone",
                    "fixture",
                    5,
                    vec![row(revision, NotFound)],
                ));
                let timeline = build_scan_timeline(&scans);
                assert_eq!(timeline.events.len(), 2);
                assert_eq!(timeline.events[1].kind, TimelineEventKind::Disappeared);
                assert_eq!(timeline.events[1].at_ms, 5);
            }
        }
        let same = scan_with_outcomes("mid", "fixture", 2, vec![row("A", Uncertain)]);
        let last = scan_with_outcomes("last", "fixture", 3, vec![row("A", NotFound)]);
        assert_eq!(
            build_scan_timeline(&[old, same, last]).events[1].kind,
            TimelineEventKind::Disappeared
        );
    }

    #[test]
    fn saved_identity_and_rule_comparability() {
        let mut row = outcome("Before", MatchKind::Found);
        row.provenance = Some(adler_core::provenance::RuleProvenance {
            site_id: "stable".into(),
            rule_revision: "r1".into(),
        });
        let first = scan_with_outcomes("first", "alice", 1, vec![row.clone()]);
        row.site = "After".into();
        let second = scan_with_outcomes("second", "alice", 2, vec![row.clone()]);
        assert!(diff_scans(&first, &second).added_found.is_empty());
        let timeline = build_scan_timeline(&[first.clone(), second]);
        assert_eq!(timeline.profiles.len(), 1);
        assert_eq!(timeline.profiles[0].site, "After");
        row.kind = MatchKind::NotFound;
        row.provenance.as_mut().unwrap().rule_revision = "r2".into();
        let changed = scan_with_outcomes("changed", "alice", 3, vec![row.clone()]);
        assert!(diff_scans(&first, &changed).removed_found.is_empty());
        let report = build_investigation_report(changed, std::slice::from_ref(&first));
        assert_eq!(
            report.integrity.unwrap().issues[0].kind,
            adler_core::integrity::IssueKind::RuleChanged
        );
        row.site = "Before".into();
        row.provenance.as_mut().unwrap().site_id = "another".into();
        let other = scan_with_outcomes("other", "alice", 4, vec![row]);
        assert!(diff_scans(&first, &other).removed_found.is_empty());
    }

    #[test]
    fn changed_inputs_cannot_reuse_a_prior_diagnostic() {
        use adler_core::integrity::IssueKind;
        let positive = outcome("Fixture", MatchKind::Found);
        let negative = outcome("Fixture", MatchKind::NotFound);
        let mut scan = scan_with_outcomes(
            "now",
            "fixture",
            2,
            vec![positive.clone(), negative.clone()],
        );
        scan.site_count = 1;
        scan.refresh_derived_fields();
        let audit = scan.integrity.clone().unwrap();
        assert_eq!(audit.issues[0].kind, IssueKind::Conflict);
        scan.refresh_derived_fields();
        assert_eq!(scan.integrity.as_ref(), Some(&audit));
        let prior = scan_with_outcomes("old", "fixture", 1, vec![positive.clone()]);
        let mut unknown = scan.clone();
        unknown.outcomes = vec![negative.clone(), positive.clone()];
        for row in &mut unknown.outcomes {
            row.reason = Some(adler_core::UncertainReason::UnknownHistorical(
                serde_json::json!("future"),
            ));
        }
        unknown.refresh_derived_fields();
        unknown.refresh_derived_fields();
        assert_eq!(unknown.integrity.as_ref(), Some(&audit));
        scan.outcomes = vec![negative, positive.clone()];
        let report = build_investigation_report(scan.clone(), &[prior]);
        assert_eq!(report.summary.found, 0);
        assert_eq!(report.summary.not_found, 0);
        assert_eq!(report.execution.unwrap().unresolved, 1);
        assert_eq!(report.integrity.unwrap(), audit);
        assert_eq!(report.timeline.len(), 1);
        assert_eq!(report.timeline[0].scan_id.as_deref(), Some("old"));
        scan.outcomes = vec![positive];
        let fixed = build_investigation_report(scan, &[]);
        assert!(fixed.integrity.is_none());
        assert_eq!(fixed.execution.unwrap().completed, 1);
        assert_eq!(fixed.found_accounts.len(), 1);
    }

    #[test]
    fn revision_tokens_are_opaque_and_never_trimmed_for_continuity() {
        let mut first = outcome("Fixture", MatchKind::Found);
        first.provenance = Some(adler_core::provenance::RuleProvenance {
            site_id: "stable".into(),
            rule_revision: "legacy:token".into(),
        });
        let prior = scan_with_outcomes("first", "fixture", 1, vec![first.clone()]);
        for revision in [Some(" legacy:token "), Some("next"), None] {
            let mut row = first.clone();
            row.kind = MatchKind::NotFound;
            row.provenance = revision.map(|token| adler_core::provenance::RuleProvenance {
                site_id: "stable".into(),
                rule_revision: token.into(),
            });
            let next = scan_with_outcomes("next", "fixture", 2, vec![row]);
            assert_eq!(next.execution().completed, 1);
            assert!(diff_scans(&prior, &next).removed_found.is_empty());
            let timeline = build_scan_timeline(&[prior.clone(), next]);
            assert_eq!(timeline.events.len(), 1);
            assert_eq!(timeline.events[0].kind, TimelineEventKind::FirstSeen);
        }
    }

    #[test]
    fn invalid_saved_reasons_and_empty_labels_are_never_negative() {
        for (site, kind, reason) in [
            ("", "not_found", None),
            ("Example", "uncertain", None),
            ("Example", "not_found", Some("future_reason")),
            ("Example", "found", Some("deadline")),
        ] {
            let mut value = serde_json::to_value(sample("bad", 2)).unwrap();
            value["outcomes"] = serde_json::json!([{"site":site,"kind":kind,"reason":reason,"url":"about:blank","elapsed_ms":1}]);
            let scan = crate::history_store::decode(value, "bad").unwrap().scan;
            assert_eq!(scan.summary.uncertain, 1);
            assert_eq!(scan.integrity.unwrap().definite_sites, 0);
        }
    }

    #[test]
    fn gaps_preserve_the_last_conclusive_observation() {
        let mut first = sample("first", 1_000);
        first.outcomes = vec![outcome("Example", MatchKind::Found)];
        for gap in [None, Some(MatchKind::Uncertain)] {
            let mut second = sample("second", 2_000);
            second.outcomes = gap
                .map(|kind| {
                    let mut row = outcome("Example", kind);
                    row.reason = Some(adler_core::UncertainReason::Captcha);
                    row
                })
                .into_iter()
                .collect();
            assert!(diff_scans(&first, &second).removed_found.is_empty());
            let mut scans = vec![first.clone(), second];
            let timeline = build_scan_timeline(&scans);
            assert!(!timeline.profiles[0].present_in_latest);
            assert_eq!(timeline.profiles[0].last_verdict, gap);
            assert_eq!(timeline.events.len(), 1);
            let mut third = sample("third", 3_000);
            third.outcomes.clone_from(&first.outcomes);
            scans.push(third);
            assert_eq!(build_scan_timeline(&scans).events.len(), 1);
            scans[2].outcomes[0].kind = MatchKind::NotFound;
            let timeline = build_scan_timeline(&scans);
            assert_eq!(timeline.events[1].kind, TimelineEventKind::Disappeared);
            assert_eq!(timeline.events[1].before, Some(MatchKind::Found));
        }
    }

    #[test]
    fn report_cutoff_orders_timestamp_ties_by_id_and_excludes_other_users() {
        let mut current = sample("middle", 1000);
        current.outcomes = vec![outcome("Current", MatchKind::Found)];
        let mut older = sample("a", 1000);
        older.outcomes = vec![outcome("Earlier", MatchKind::Found)];
        let mut newer = sample("z", 1000);
        newer.outcomes = vec![outcome("Later", MatchKind::Found)];
        let mut other = sample("other", 500);
        other.username = "another".into();
        other.outcomes = vec![outcome("Other", MatchKind::Found)];
        let events = report_timeline_from_scans(&[older, newer, other, current.clone()], &current);
        assert_eq!(
            events.iter().map(|e| e.site.as_deref()).collect::<Vec<_>>(),
            [Some("Earlier"), Some("Current")]
        );
    }

    #[test]
    fn diff_and_timeline_compare_facts_independently_of_observation_time() {
        let make = |id, time, value: &str| {
            scan_with_outcomes(
                id,
                "alice",
                time,
                vec![found_with_website_at("Example", value, Some(time))],
            )
        };
        let first = make("first", 1, "https://example.invalid/a");
        let second = make("second", 2, "https://example.invalid/a");
        let third = make("third", 3, "https://example.invalid/b");
        assert!(diff_scans(&first, &second).evidence_changes.is_empty());
        assert_eq!(diff_scans(&second, &third).evidence_changes.len(), 1);
        let timeline = build_scan_timeline(&[first, second, third]);
        assert_eq!(timeline.events.len(), 2);
        assert_eq!(timeline.events[1].at_ms, 3);
        assert_eq!(timeline.events[1].kind, TimelineEventKind::EvidenceChanged);
    }

    #[test]
    fn timeline_tracks_evidence_changes_for_still_found_profile() {
        let mut first = sample("first", 1_000);
        let mut old_github = outcome("GitHub", MatchKind::Found);
        old_github.enrichment.insert("name".into(), "Alice".into());
        old_github
            .profile_evidence
            .push(adler_core::ProfileEvidence::from_enrichment(
                "GitHub",
                "https://github.example/alice",
                "name",
                "Alice",
            ));
        first.outcomes = vec![old_github];

        let mut second = sample("second", 2_000);
        let mut new_github = outcome("GitHub", MatchKind::Found);
        new_github
            .enrichment
            .insert("name".into(), "Alice Liddell".into());
        new_github
            .profile_evidence
            .push(adler_core::ProfileEvidence::from_enrichment(
                "GitHub",
                "https://github.example/alice",
                "name",
                "Alice Liddell",
            ));
        second.outcomes = vec![new_github];

        let timeline = build_scan_timeline(&[first, second]);

        assert_eq!(
            timeline
                .events
                .iter()
                .map(|event| event.kind)
                .collect::<Vec<_>>(),
            [
                TimelineEventKind::FirstSeen,
                TimelineEventKind::EvidenceChanged
            ]
        );
        let evidence_change = timeline.events[1].evidence_change.as_ref().unwrap();
        assert_eq!(
            evidence_change.before_enrichment.get("name").unwrap(),
            "Alice"
        );
        assert_eq!(
            evidence_change.after_enrichment.get("name").unwrap(),
            "Alice Liddell"
        );
    }

    #[tokio::test]
    async fn load_all_returns_newest_first() {
        let tmp = TempDir::new().unwrap();
        save(tmp.path(), &sample("old", 1_000)).await.unwrap();
        save(tmp.path(), &sample("mid", 2_000)).await.unwrap();
        save(tmp.path(), &sample("new", 3_000)).await.unwrap();
        let all = load_all(tmp.path()).await;
        assert_eq!(all.len(), 3);
        assert_eq!(all[0].scan_id.as_str(), "new");
        assert_eq!(all[1].scan_id.as_str(), "mid");
        assert_eq!(all[2].scan_id.as_str(), "old");
    }

    #[tokio::test]
    async fn load_returns_none_for_missing() {
        let tmp = TempDir::new().unwrap();
        let missing = load(tmp.path(), &ScanId::from("nope".to_owned())).await;
        assert!(missing.is_none());
    }

    #[tokio::test]
    async fn load_defaults_schema_version_for_legacy_scan_json() {
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("legacy.json");
        fs::write(
            &path,
            br#"{
                "scan_id": "legacy",
                "username": "alice",
                "site_count": 0,
                "created_at_ms": 1700000000000,
                "summary": { "found": 0, "not_found": 0, "uncertain": 0 },
                "outcomes": [],
                "elapsed_ms": 0
            }"#,
        )
        .await
        .unwrap();

        let loaded = load(tmp.path(), &ScanId::from("legacy".to_owned()))
            .await
            .expect("legacy scan loads");
        assert_eq!(loaded.schema_version, PERSISTED_SCAN_SCHEMA_VERSION);
    }

    #[tokio::test]
    async fn load_accepts_v2_scan_json_after_schema_bump() {
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("v2.json");
        fs::write(
            &path,
            br#"{
                "schema_version": 2,
                "scan_id": "v2",
                "username": "alice",
                "site_count": 1,
                "created_at_ms": 1700000000000,
                "summary": { "found": 1, "not_found": 0, "uncertain": 0 },
                "outcomes": [
                    {
                        "site": "GitHub",
                        "url": "https://github.example/alice",
                        "kind": "found",
                        "elapsed_ms": 10,
                        "evidence": ["HTTP 200 (status_found)"]
                    }
                ],
                "elapsed_ms": 10
            }"#,
        )
        .await
        .unwrap();

        let loaded = load(tmp.path(), &ScanId::from("v2".to_owned()))
            .await
            .expect("v2 scan loads");

        assert_eq!(loaded.schema_version, 2);
        assert_eq!(loaded.summary.found, 1);
        assert_eq!(
            loaded.outcomes[0].confidence.label,
            adler_core::ConfidenceLabel::Medium
        );
    }

    #[tokio::test]
    async fn load_derives_identity_clusters_for_legacy_scan_json() {
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("legacy-clusters.json");
        fs::write(
            &path,
            br#"{
                "schema_version": 1,
                "scan_id": "legacy-clusters",
                "username": "alice",
                "site_count": 2,
                "created_at_ms": 1700000000000,
                "summary": { "found": 2, "not_found": 0, "uncertain": 0 },
                "outcomes": [
                    {
                        "site": "GitHub",
                        "url": "https://github.example/alice",
                        "kind": "found",
                        "elapsed_ms": 10,
                        "profile_evidence": [
                            {
                                "kind": "external_link",
                                "field": "website",
                                "value": "https://alice.dev",
                                "source": {
                                    "site": "GitHub",
                                    "url": "https://github.example/alice",
                                    "origin": "extractor"
                                }
                            }
                        ]
                    },
                    {
                        "site": "GitLab",
                        "url": "https://gitlab.example/alice",
                        "kind": "found",
                        "elapsed_ms": 10,
                        "profile_evidence": [
                            {
                                "kind": "external_link",
                                "field": "website",
                                "value": "https://alice.dev/",
                                "source": {
                                    "site": "GitLab",
                                    "url": "https://gitlab.example/alice",
                                    "origin": "extractor"
                                }
                            }
                        ]
                    }
                ],
                "elapsed_ms": 20
            }"#,
        )
        .await
        .unwrap();

        let loaded = load(tmp.path(), &ScanId::from("legacy-clusters".to_owned()))
            .await
            .expect("legacy scan loads");

        assert_eq!(loaded.identity_clusters.len(), 1);
        assert_eq!(loaded.identity_clusters[0].members.len(), 2);
        assert!(!loaded.identity_clusters[0].uncertain);
    }

    #[test]
    fn large_scan_artifact_paths_handle_identity_graph_payloads() {
        let previous = large_persisted_scan("large-old", 0);
        let current = large_persisted_scan("large-new", 1);

        assert_eq!(previous.outcomes.len(), 2_500);
        assert_eq!(previous.site_count, 2_500);
        assert_eq!(
            previous.summary.found + previous.summary.not_found + previous.summary.uncertain,
            2_500
        );
        assert_ne!(previous.identity_clusters, []);

        let raw = serde_json::to_string(&previous).unwrap();
        let decoded: PersistedScan = serde_json::from_str(&raw).unwrap();
        assert_eq!(decoded.outcomes.len(), 2_500);
        assert_eq!(
            decoded.identity_clusters.len(),
            previous.identity_clusters.len()
        );

        let diff = diff_scans(&previous, &current);
        assert!(!diff.added_found.is_empty());
        assert!(!diff.removed_found.is_empty());
        assert!(!diff.verdict_changes.is_empty());
        assert!(!diff.evidence_changes.is_empty());

        let timeline = build_scan_timeline(&[previous, current]);
        assert_eq!(timeline.scan_count, 2);
        assert_eq!(timeline.profiles.len(), 375);
        assert!(timeline.events.len() > timeline.profiles.len());
    }

    #[tokio::test]
    async fn load_all_skips_unrelated_files() {
        let tmp = TempDir::new().unwrap();
        // Drop a non-JSON file and a malformed JSON file alongside.
        fs::write(tmp.path().join("README"), b"not json")
            .await
            .unwrap();
        fs::write(tmp.path().join("broken.json"), b"{ invalid")
            .await
            .unwrap();
        save(tmp.path(), &sample("good", 9_999)).await.unwrap();
        let all = load_all(tmp.path()).await;
        assert_eq!(all.len(), 1);
        assert_eq!(all[0].scan_id.as_str(), "good");
    }

    #[tokio::test]
    async fn prune_keeps_only_newest_n() {
        let tmp = TempDir::new().unwrap();
        for i in 0u64..5 {
            save(tmp.path(), &sample(&format!("s{i}"), i * 1_000))
                .await
                .unwrap();
        }
        let removed = prune(tmp.path(), 2).await;
        assert_eq!(removed, 3);
        let remaining = load_all(tmp.path()).await;
        assert_eq!(remaining.len(), 2);
        assert_eq!(remaining[0].scan_id.as_str(), "s4");
        assert_eq!(remaining[1].scan_id.as_str(), "s3");
    }

    #[tokio::test]
    async fn prune_counts_only_complete_native_snapshots_and_preserves_survivor_digests() {
        use crate::history_store::classify_snapshot;
        use serde_json::json;
        use std::fs;

        let tmp = TempDir::new().unwrap();
        let path = |id: &str| tmp.path().join(format!("{id}.json"));
        let one = |id: &str, time| {
            scan_with_outcomes(
                id,
                "fixture",
                time,
                vec![outcome("Example", MatchKind::Found)],
            )
        };
        let mut survivors = BTreeMap::new();
        for (id, field, value, recognized) in [
            ("under", "site_count", json!(0), true),
            ("over", "site_count", json!(100), true),
            (
                "broken",
                "summary",
                json!({"found":0,"not_found":1,"uncertain":0}),
                true,
            ),
            ("future", "schema_version", json!(999), false),
            ("legacy", "schema_version", json!(2), true),
            ("alias", "started_at", json!("1970-01-01T00:00:00Z"), true),
            (
                "mismatch",
                "started_at",
                json!("2020-01-01T00:00:00Z"),
                false,
            ),
            ("bad_date", "started_at", json!("invalid"), false),
            ("unversioned", "schema_version", json!(1), true),
            ("unknown", "undated", json!(true), true),
            (
                "interrupted",
                "execution",
                json!({"status":"interrupted"}),
                true,
            ),
            ("duplicate", "site_count", json!(1), false),
            ("malformed", "site_count", json!(1), false),
        ] {
            let mut document = json!(one(id, 0));
            document[field] = value;
            if id == "unversioned" {
                document.as_object_mut().unwrap().remove(field);
            }
            let mut bytes = serde_json::to_vec(&document).unwrap();
            if id == "duplicate" {
                bytes.splice(1..1, br#""site_count":1,"#.iter().copied());
            }
            if id == "malformed" {
                bytes.pop();
            }
            assert_eq!(classify_snapshot(id, &bytes), (recognized, false), "{id}");
            fs::write(path(id), &bytes).unwrap();
            survivors.insert(id.to_owned(), fingerprint(id, &bytes));
        }
        for count in 1..=MAX_PERSISTED_SCANS + 1 {
            let id = count.to_string();
            create(tmp.path(), one(&id, count as u64)).await.unwrap();
            let bytes = fs::read(path(&id)).unwrap();
            assert_eq!(classify_snapshot(&id, &bytes), (true, true));
            survivors.insert(id.clone(), fingerprint(&id, &bytes));
            if count >= MAX_PERSISTED_SCANS - 1 {
                let over = count > MAX_PERSISTED_SCANS;
                assert_eq!(
                    prune(tmp.path(), MAX_PERSISTED_SCANS).await,
                    usize::from(over)
                );
                if over {
                    assert!(!path("1").exists());
                    survivors.remove("1");
                }
                for (id, digest) in &survivors {
                    assert_eq!(
                        fingerprint(id, &fs::read(path(id)).unwrap()),
                        *digest,
                        "{id}"
                    );
                }
            }
        }
    }

    #[tokio::test]
    async fn retention_matches_history_order_across_the_capacity_boundary() {
        let tmp = TempDir::new().unwrap();
        let dir = tmp.path();
        for (id, time) in [("z", 1), ("a-1", 2), ("a", 2), ("latest", 3), ("a.b", 2)] {
            save(dir, &sample(id, time)).await.unwrap();
        }
        fs::write(dir.join("invalid.json"), b"{").await.unwrap();
        let order = ["latest", "a", "a-1", "a.b", "z"];
        for keep in 0..=order.len() {
            let expired = expired_paths(dir, keep).unwrap();
            assert_eq!(expired.len(), order.len() - keep);
            for (candidate, id) in expired.iter().zip(&order[keep..]) {
                assert_eq!(candidate.id.as_str(), *id);
                assert_eq!(candidate.path, dir.join(format!("{id}.json")));
            }
        }
        assert!(expired_paths(dir, usize::MAX).unwrap().is_empty());
    }

    #[tokio::test]
    async fn parallel_retention_orders_ties_and_preserves_large_imports() {
        let tmp = TempDir::new().unwrap();
        let dir = tmp.path();
        for index in (0..41).rev() {
            let id = format!("scan{index:02}");
            let mut bytes = serde_json::to_vec(&sample(&id, 42)).unwrap();
            if index % 5 == 0 {
                bytes.resize(140 * 1024, b' ');
            }
            fs::write(dir.join(format!("{id}.json")), bytes)
                .await
                .unwrap();
        }
        let invalid = vec![b'{'; 140 * 1024];
        fs::write(dir.join("import.json"), &invalid).await.unwrap();
        assert_eq!(try_prune(dir, 19).await.unwrap(), 22);
        for index in 0..41 {
            assert_eq!(
                dir.join(format!("scan{index:02}.json")).exists(),
                index < 19
            );
        }
        assert_eq!(fs::read(dir.join("import.json")).await.unwrap(), invalid);
    }

    #[tokio::test]
    async fn prune_breaks_timestamp_ties_by_id_and_obeys_zero_limit() {
        let tmp = TempDir::new().unwrap();
        for id in ["z", "a-1", "a", "b"] {
            save(tmp.path(), &sample(id, 200)).await.unwrap();
        }
        assert_eq!(prune(tmp.path(), 4).await, 0);
        assert_eq!(prune(tmp.path(), 2).await, 2);
        let ids: Vec<_> = load_all(tmp.path())
            .await
            .into_iter()
            .map(|s| s.scan_id.to_string())
            .collect();
        assert_eq!(ids, ["a", "a-1"]);
        assert_eq!(prune(tmp.path(), 2).await, 0);
        assert_eq!(prune(tmp.path(), 0).await, 2);
        assert_eq!(prune(tmp.path(), 0).await, 0);
    }

    #[tokio::test]
    async fn prune_ignores_invalid_misnamed_and_unrelated_files() {
        let tmp = TempDir::new().unwrap();
        let dir = tmp.path();
        save(dir, &sample("old", 1)).await.unwrap();
        save(dir, &sample("keep", 2)).await.unwrap();

        // A stale copy must never select the file named by its embedded ID.
        let copy = serde_json::to_vec(&sample("keep", 0)).unwrap();
        let mut damaged = serde_json::to_value(sample("damaged", 5)).unwrap();
        damaged["outcomes"][0]["elapsed_ms"] = serde_json::json!([]);
        let mut future = sample("future", 6);
        future.schema_version += 1;
        let mut zero = sample("zero", 7);
        zero.schema_version = 0;
        let mut conflicting = serde_json::to_value(sample("conflict", 8)).unwrap();
        conflicting["id"] = serde_json::json!("other");
        let files = [
            ("zero.json", serde_json::to_vec(&zero).unwrap()),
            ("conflict.json", serde_json::to_vec(&conflicting).unwrap()),
            (
                "legacy.json",
                br#"{"id":"legacy","username":"alice","outcomes":[]}"#.to_vec(),
            ),
            ("backup.json", copy),
            ("damaged.json", serde_json::to_vec(&damaged).unwrap()),
            ("future.json", serde_json::to_vec(&future).unwrap()),
            ("broken.json", b"{".to_vec()),
            (
                "other.json",
                br#"{"scan_id":"other","created_at_ms":8}"#.to_vec(),
            ),
            (
                "writing.json.tmp",
                serde_json::to_vec(&sample("writing", 9)).unwrap(),
            ),
        ];
        for (name, bytes) in &files {
            fs::write(dir.join(name), bytes).await.unwrap();
        }
        assert_eq!(prune(dir, 1).await, 1);
        assert!(dir.join("keep.json").exists());
        assert!(!dir.join("old.json").exists());
        assert_eq!(prune(dir, 0).await, 1);
        for (name, bytes) in files {
            assert_eq!(fs::read(dir.join(name)).await.unwrap(), bytes);
        }
    }

    #[cfg(unix)]
    #[tokio::test]
    async fn prune_does_not_count_or_remove_symlinks() {
        let tmp = TempDir::new().unwrap();
        let archive = TempDir::new().unwrap();
        save(tmp.path(), &sample("local", 1)).await.unwrap();
        save(archive.path(), &sample("external", 2)).await.unwrap();
        let link = tmp.path().join("external.json");
        std::os::unix::fs::symlink(archive.path().join("external.json"), &link).unwrap();
        assert_eq!(prune(tmp.path(), 1).await, 0);
        assert_eq!(prune(tmp.path(), 0).await, 1);
        assert!(link.is_symlink());
    }
    #[tokio::test]
    async fn warm_retention_rechecks_content_and_rejects_changed_candidates() {
        let tmp = TempDir::new().unwrap();
        let dir = tmp.path();
        save(dir, &sample("first", 1)).await.unwrap();
        save(dir, &sample("other", 2)).await.unwrap();
        let old = expired_paths(dir, 1).unwrap().pop().unwrap();
        let path = dir.join("first.json");
        let before = std::fs::metadata(&path).unwrap();
        save(dir, &sample("first", 3)).await.unwrap();
        let file = std::fs::File::options().write(true).open(&path).unwrap();
        file.set_modified(before.modified().unwrap()).unwrap();
        assert_eq!(file.metadata().unwrap().len(), before.len());
        drop(file);
        assert!(old.remove().is_err());
        assert_eq!(try_prune(dir, 1).await.unwrap(), 1);
        assert!(path.exists());
        assert!(!dir.join("other.json").exists());
        assert!(try_prune(&path, 1).await.is_err());
    }

    #[tokio::test]
    async fn compact_listings_match_full_validation_and_never_retain_payloads() {
        let tmp = TempDir::new().unwrap();
        let dir = tmp.path();
        for (id, user) in [("a", "one"), ("z", "one"), ("b", "other")] {
            let mut row = sample(id, 0);
            row.username = user.to_owned();
            save(dir, &row).await.unwrap();
        }
        fs::write(dir.join("broken.json"), "{").await.unwrap();
        fs::write(
            dir.join("legacy.json"),
            r#"{"id":"legacy","username":"one","outcomes":[]}"#,
        )
        .await
        .unwrap();
        let (rows, skipped) = crate::history_store::read_summaries(dir, Some("one")).unwrap();
        assert_eq!(skipped, 1);
        assert_eq!(
            rows.iter().map(|row| row.id.as_str()).collect::<Vec<_>>(),
            ["a", "z", "legacy"]
        );
        assert_eq!(rows[0].created_at_ms, Some(0));
        assert_eq!(rows[2].created_at_ms, None);
        for row in rows {
            let record = crate::history_store::read_scan(dir, row.id.as_str()).unwrap();
            assert_eq!(row.revision, record.revision());
            assert_eq!(row.summary.total(), record.outcomes.len());
        }
    }
}
