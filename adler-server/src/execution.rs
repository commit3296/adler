//! Accounting is separate from row verdicts. A filtered site is never
//! an absent profile, and cancellation cannot manufacture result rows.
use std::collections::HashSet;

use adler_core::{CheckOutcome, MatchKind, integrity};
use serde::{Deserialize, Serialize};

use crate::PersistedScan;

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

    pub(crate) fn derive(
        requested: usize,
        catalog_size: Option<usize>,
        outcomes: &[CheckOutcome],
        mut status: ExecutionStatus,
    ) -> Self {
        let received = outcomes
            .iter()
            .map(integrity::identity)
            .collect::<HashSet<_>>()
            .len();
        let completed = integrity::decisions(outcomes)
            .values()
            .filter(|row| row.kind != MatchKind::Uncertain)
            .count();
        // Underdeclared legacy scopes must not truncate distinct results.
        let selected = requested.max(received);
        let excluded = catalog_size.and_then(|size| size.checked_sub(selected));
        if status == ExecutionStatus::Finished
            && (received != requested || catalog_size.is_some_and(|size| size < selected))
        {
            status = ExecutionStatus::Incomplete;
        }
        let remaining = selected - received;
        let cancelled = if status == ExecutionStatus::Interrupted {
            remaining
        } else {
            0
        };
        Self {
            selected,
            excluded,
            completed,
            unresolved: received - completed,
            cancelled,
            unreturned: remaining - cancelled,
            status,
        }
    }
}

impl PersistedScan {
    /// Recompute execution counts from source scope and interpreted rows.
    #[must_use]
    pub fn execution(&self) -> ExecutionCounts {
        ExecutionCounts::finished(
            self.site_count,
            self.request_context
                .as_ref()
                .and_then(|scope| scope.catalog_size),
            &self.outcomes,
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(site: &str, kind: &str) -> CheckOutcome {
        serde_json::from_value(serde_json::json!({
            "site":site, "url":"https://fixture.invalid", "elapsed_ms":1, "kind":kind
        }))
        .unwrap()
    }

    #[test]
    fn duplicate_delivery_and_conflicts_never_inflate_scope() {
        let found = row("a", "found");
        let repeated = [found.clone(), found.clone()];
        let result = ExecutionCounts::finished(1, Some(5), &repeated);
        assert_eq!(
            (result.completed, result.unresolved, result.excluded),
            (1, 0, Some(4))
        );
        let negative = row("a", "not_found");
        for pair in [[negative.clone(), found.clone()], [found, negative]] {
            let result = ExecutionCounts::finished(1, None, &pair);
            assert_eq!(
                (result.completed, result.unresolved, result.excluded),
                (0, 1, None)
            );
        }
    }

    #[test]
    fn a_gap_is_only_cancelled_on_interruption() {
        let rows = [row("a", "uncertain"), row("b", "not_found")];
        for status in [
            ExecutionStatus::Running,
            ExecutionStatus::Interrupted,
            ExecutionStatus::Finished,
        ] {
            let result = ExecutionCounts::derive(5, Some(9), &rows, status);
            assert_eq!(
                result.completed + result.unresolved + result.cancelled + result.unreturned,
                5
            );
            assert_eq!(
                (result.completed, result.unresolved, result.excluded),
                (1, 1, Some(4))
            );
            assert_eq!(
                result.cancelled,
                if status == ExecutionStatus::Interrupted {
                    3
                } else {
                    0
                }
            );
            assert_eq!(
                result.status == ExecutionStatus::Incomplete,
                status == ExecutionStatus::Finished
            );
        }
        let underreported = ExecutionCounts::finished(1, Some(1), &rows);
        assert_eq!(underreported.status, ExecutionStatus::Incomplete);
        assert_eq!(underreported.selected, 2);
        assert_eq!(underreported.excluded, None);
    }
}
