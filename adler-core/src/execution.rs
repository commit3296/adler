//! Accounting is separate from row verdicts. A filtered site is never
//! an absent profile, and cancellation cannot manufacture result rows.
use crate::{CheckOutcome, integrity};
use serde::{Deserialize, Serialize};

/// State of the requested scope, independent of individual outcomes.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ExecutionStatus {
    /// Unreturned selections may still produce outcomes.
    Running,
    /// All selected sites returned outcomes, possibly uncertain.
    Finished,
    /// Work stopped before a successful commit.
    Interrupted,
    /// Recorded scope disagrees with the distinct outcomes available.
    Incomplete,
}

/// Site counts derived from an immutable snapshot.
///
/// Summary counts source rows including repeated deliveries. The four disjoint
/// buckets completed + unresolved + cancelled + unreturned equal selected.
/// Excluded sites are outside that partition.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct ExecutionCounts {
    /// Original scope, at least the number of distinct sites observed.
    pub selected: usize,
    /// Startup catalog outside this request. Unknown on legacy imports.
    pub excluded: Option<usize>,
    /// Distinct sites with a conclusive observation.
    pub completed: usize,
    /// Distinct sites returning uncertain or inconsistent observations.
    pub unresolved: usize,
    /// Selected sites with no row when execution was interrupted.
    pub cancelled: usize,
    /// No row yet, or missing in a completed source.
    pub unreturned: usize,
    /// Execution state, never a site verdict.
    pub status: ExecutionStatus,
    /// Set only when an inconsistent scope overrides the interrupted phase.
    /// Missing rows can be zero even when a source explicitly stopped.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub source_interrupted: bool,
}

impl ExecutionCounts {
    /// Derive terminal counts without consulting today's registry.
    #[must_use]
    pub fn finished(
        selected: usize,
        catalog_size: Option<usize>,
        outcomes: &[CheckOutcome],
    ) -> Self {
        Self::derive(selected, catalog_size, outcomes, ExecutionStatus::Finished)
    }

    /// Reconcile the recorded scope and execution phase with the returned sites.
    #[must_use]
    pub fn derive(
        requested: usize,
        catalog_size: Option<usize>,
        outcomes: &[CheckOutcome],
        status: ExecutionStatus,
    ) -> Self {
        let (received, completed) = integrity::decision_counts(outcomes);
        Self::from_counts(requested, catalog_size, received, completed, status)
    }

    /// Reconcile a prevalidated distinct-site summary without inspecting rows again.
    /// Use [`Self::derive`] instead if inputs can include duplicate or invalid rows.
    #[must_use]
    pub fn from_counts(
        requested: usize,
        catalog_size: Option<usize>,
        received: usize,
        completed: usize,
        mut status: ExecutionStatus,
    ) -> Self {
        // Underdeclared legacy scopes must not truncate distinct results.
        // An invalid scope can invalidate completion without changing why
        // the outstanding rows are missing.
        let interrupted = status == ExecutionStatus::Interrupted;
        let selected = requested.max(received);
        let excluded = catalog_size.and_then(|size| size.checked_sub(selected));
        if completed > received
            || received > requested
            || catalog_size.is_some_and(|size| size < selected)
            || (status == ExecutionStatus::Finished && received != requested)
        {
            status = ExecutionStatus::Incomplete;
        }
        let completed = completed.min(received);
        let remaining = selected - received;
        let cancelled = if interrupted { remaining } else { 0 };
        Self {
            selected,
            excluded,
            completed,
            unresolved: received - completed,
            cancelled,
            unreturned: remaining - cancelled,
            source_interrupted: interrupted && status == ExecutionStatus::Incomplete,
            status,
        }
    }
}
