//! Adapt persisted scope and normalized outcomes to shared execution counts.
pub use adler_core::{ExecutionCounts, ExecutionStatus};

use crate::PersistedScan;

impl PersistedScan {
    pub(crate) fn execution_status(&self) -> ExecutionStatus {
        if self.interrupted {
            ExecutionStatus::Interrupted
        } else {
            ExecutionStatus::Finished
        }
    }

    /// Only for fresh history projections after normalization and recounting.
    /// Every repeated or invalid site has an integrity diagnostic. On clean
    /// input the recomputed row summary is already a distinct-site summary.
    pub(crate) fn validated_execution(&self) -> ExecutionCounts {
        if self.integrity.is_some() {
            return self.execution();
        }
        ExecutionCounts::from_counts(
            self.site_count,
            self.request_context
                .as_ref()
                .and_then(|scope| scope.catalog_size),
            self.outcomes.len(),
            self.summary.found + self.summary.not_found,
            self.execution_status(),
        )
    }

    /// Recompute execution counts from source scope and interpreted rows.
    #[must_use]
    pub fn execution(&self) -> ExecutionCounts {
        ExecutionCounts::derive(
            self.site_count,
            self.request_context
                .as_ref()
                .and_then(|scope| scope.catalog_size),
            &self.outcomes,
            self.execution_status(),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use adler_core::CheckOutcome;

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
    fn fresh_projection_matches_full_count_even_when_stored_totals_lie() {
        let found = row("a", "found");
        let mut unknown = row("b", "uncertain");
        unknown.reason = Some(adler_core::UncertainReason::Deadline);
        for outcomes in [
            vec![],
            vec![found.clone(), unknown, row("c", "not_found")],
            vec![found.clone(), found.clone()],
            vec![found, row("a", "not_found")],
            vec![row(" ", "found"), row("b", "uncertain")],
        ] {
            let value = serde_json::json!({
                "schema_version":5, "scan_id":"fixture", "created_at_ms":1, "elapsed_ms":1,
                "username":"fixture", "site_count":3, "outcomes":outcomes,
                "summary":{"found":999,"not_found":999,"uncertain":999}
            });
            let scan = crate::history_store::decode(value, "fixture").unwrap().scan;
            assert!(scan.summary_mismatch);
            assert_eq!(scan.validated_execution(), scan.execution());
        }
    }

    fn imported(scope: usize, extra: serde_json::Value) -> serde_json::Value {
        let mut value = serde_json::json!({
            "schema_version":5, "scan_id":"local", "created_at_ms":1, "elapsed_ms":0,
            "username":"fixture", "site_count":scope, "outcomes":[row("A", "found")],
            "summary":{"found":1,"not_found":0,"uncertain":0}
        });
        let serde_json::Value::Object(fields) = extra else {
            panic!("test fixture must contain an object");
        };
        value.as_object_mut().unwrap().extend(fields);
        value
    }

    #[test]
    fn saved_reports_use_distinct_sites_and_saved_scope_even_with_one_definite_row() {
        use serde_json::json;
        for (selected, status, missing) in [
            (0, ExecutionStatus::Incomplete, 0),
            (1, ExecutionStatus::Finished, 0),
            (100, ExecutionStatus::Incomplete, 99),
        ] {
            let source = imported(
                selected,
                json!({"request_context": {
                    "username":"fixture", "catalog_size":120, "nsfw":false
                }}),
            );
            let scan = crate::history_store::decode(source, "local").unwrap().scan;
            let expected = scan.validated_execution();
            let report = crate::persist::build_investigation_report(scan, &[]);
            assert_eq!(report.execution, Some(expected));
            assert_eq!((report.summary.total, report.summary.found), (1, 1));
            assert_eq!(expected.status, status);
            assert_eq!(expected.unreturned, missing);
            assert_eq!(expected.excluded, Some(120 - selected.max(1)));
            assert_eq!(expected.selected, expected.completed + missing);
        }
        let mut duplicate = imported(1, json!({}));
        duplicate["outcomes"] = json!([row("A", "found"), row("A", "found")]);
        let scan = crate::history_store::decode(duplicate, "local")
            .unwrap()
            .scan;
        let report = crate::persist::build_investigation_report(scan, &[]);
        assert_eq!(report.summary.total, 2);
        let counts = report.execution.unwrap();
        assert_eq!(
            (counts.completed, counts.selected, counts.excluded),
            (1, 1, None)
        );
    }

    #[test]
    fn interruption_round_trips_without_trusting_imported_totals() {
        use crate::history_store::{classify_snapshot, decode};
        use serde_json::json;
        for marker in [
            json!({"status":"cancelled"}),
            json!({"interrupted":true}),
            json!({"cancelled":true}),
            json!({"execution":{"status":"interrupted","selected":30,"cancelled":0,"completed":30}}),
        ] {
            let source = imported(100, marker);
            assert_eq!(
                classify_snapshot("local", &serde_json::to_vec(&source).unwrap()),
                (true, false)
            );
            let scan = decode(source, "local").unwrap().scan;
            let counts = scan.execution();
            assert_eq!(counts, scan.validated_execution());
            assert_eq!(counts.status, ExecutionStatus::Interrupted);
            assert_eq!(
                (counts.completed, counts.cancelled, counts.unreturned),
                (1, 99, 0)
            );
            let projection = serde_json::to_value(&scan).unwrap();
            assert_eq!(
                classify_snapshot("local", &serde_json::to_vec(&projection).unwrap()),
                (true, false)
            );
            let restored = decode(projection, "local").unwrap().scan;
            assert_eq!(restored.revision(), scan.revision());
            let report = crate::persist::build_investigation_report(restored, &[]);
            assert_eq!(report.execution, Some(counts));
        }
    }

    #[test]
    fn contradictory_execution_states_fail_and_invalid_scopes_stay_incomplete() {
        use crate::history_store::decode;
        use serde_json::json;
        for extra in [
            json!({"interrupted":true,"status":"finished"}),
            json!({"interrupted":false,"execution":{"status":"interrupted"}}),
            json!({"cancelled":true,"interrupted":false}),
            json!({"status":"running"}),
            json!({"interrupted":"yes"}),
        ] {
            assert!(decode(imported(100, extra), "local").is_err());
        }
        let scan = decode(imported(0, json!({"interrupted":true})), "local")
            .unwrap()
            .scan;
        assert_eq!(scan.execution().status, ExecutionStatus::Incomplete);
        let bad = ExecutionCounts::derive(
            4,
            Some(2),
            &[row("A", "found")],
            ExecutionStatus::Interrupted,
        );
        assert_eq!(bad.status, ExecutionStatus::Incomplete);
        assert_eq!((bad.excluded, bad.cancelled, bad.unreturned), (None, 0, 3));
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
