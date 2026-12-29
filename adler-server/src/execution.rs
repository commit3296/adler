//! Adapt persisted scope and normalized outcomes to shared execution counts.
pub use adler_core::{ExecutionCounts, ExecutionStatus};

use crate::PersistedScan;

impl PersistedScan {
    pub(crate) fn execution_status(&self) -> ExecutionStatus {
        if self.interrupted {
            ExecutionStatus::Interrupted
        } else {
            self.source_status.unwrap_or(ExecutionStatus::Finished)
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
        assert!(scan.execution().source_interrupted);
        let bad = ExecutionCounts::derive(
            4,
            Some(2),
            &[row("A", "found")],
            ExecutionStatus::Interrupted,
        );
        assert_eq!(bad.status, ExecutionStatus::Incomplete);
        assert_eq!((bad.excluded, bad.cancelled, bad.unreturned), (None, 3, 0));
    }

    #[test]
    fn imported_phases_survive_listing_report_and_round_trip() {
        use crate::history_store::{
            classify_snapshot, decode, read_scan, read_summaries, saved_report,
        };
        use serde_json::json;
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("local.json");
        for (scope, extra, cancelled) in [
            (1, json!({"status":"incomplete"}), 0),
            (
                1,
                json!({"interrupted":false, "execution":{"status":"incomplete","selected":99}}),
                0,
            ),
            (
                1,
                json!({"status":"incomplete", "execution":{"status":"incomplete"}}),
                0,
            ),
            (
                3,
                json!({"interrupted":true,"request_context":{"username":"fixture","nsfw":false,"catalog_size":2}}),
                2,
            ),
        ] {
            let original = serde_json::to_vec(&imported(scope, extra)).unwrap();
            std::fs::write(&path, &original).unwrap();
            let scan = read_scan(dir.path(), "local").unwrap();
            let counts = scan.execution();
            assert_eq!(counts.status, ExecutionStatus::Incomplete);
            assert_eq!(counts.source_interrupted, cancelled > 0);
            assert_eq!(
                (counts.excluded, counts.cancelled, counts.unreturned),
                (None, cancelled, 0)
            );
            assert_eq!(
                counts.selected,
                counts.completed + counts.unresolved + counts.cancelled + counts.unreturned
            );
            let (listing, skipped) = read_summaries(dir.path(), None).unwrap();
            assert_eq!(skipped, 0);
            assert_eq!(listing[0].execution, counts);
            assert_eq!(listing[0].revision, scan.revision());
            let canonical = serde_json::to_value(&scan).unwrap();
            for bytes in [&original, &serde_json::to_vec(&canonical).unwrap()] {
                assert_eq!(classify_snapshot("local", bytes), (true, false));
            }
            let restored = decode(canonical, "local").unwrap().scan;
            assert_eq!(restored.revision(), scan.revision());
            assert_eq!(restored.execution(), counts);
            let (report, skipped) = saved_report(dir.path(), restored).unwrap();
            assert_eq!(skipped, 0);
            assert_eq!(report.execution, Some(counts));
            if counts.source_interrupted {
                for text in [
                    adler_core::render_investigation_report_html(&report),
                    adler_core::render_investigation_report_markdown(&report),
                ] {
                    assert!(text.contains("Incomplete scope") && text.contains("Interrupted scan"));
                }
                let mut projected = serde_json::to_value(&scan).unwrap();
                projected["execution"] = json!(counts);
                assert_eq!(decode(projected, "local").unwrap().scan.execution(), counts);
            }
            assert_eq!(std::fs::read(&path).unwrap(), original);
        }
    }

    #[test]
    fn invalid_projection_or_foreign_context_never_qualifies_for_retention() {
        use crate::history_store::{classify_snapshot, decode, read_summaries};
        use serde_json::json;
        let parked =
            json!({"name":"parked","url":"https://parked.invalid","disabled_reason":"test"});
        let context = |name: &str, size, disabled| {
            json!({"request_context":{
                "username":name, "nsfw":false, "catalog_size":size, "disabled_matches":disabled
            }})
        };
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("local.json");
        for extra in [
            json!({"status":"finished","execution":{"status":"incomplete"}}),
            json!({"status":"incomplete","execution":{"status":"finished"}}),
            json!({"status":"incomplete","interrupted":true}),
            json!({"execution":"finished"}),
            json!({"execution":null}),
            json!({"execution":{"status":"incomplete","source_interrupted":true}}),
            json!({"execution":{"status":"finished","source_interrupted":true}}),
            json!({"execution":{}}),
            json!({"execution":{"status":"finished","completed":"1"}}),
            json!({"execution":{"status":"finished","excluded":-1}}),
            context("other", 1, json!([])),
            context("Fixture", 1, json!([])),
            context("fixture ", 1, json!([])),
            context("fixture", 1, json!([parked])),
            context("fixture", 3, json!([parked, parked])),
        ] {
            let source = imported(1, extra);
            let bytes = serde_json::to_vec(&source).unwrap();
            assert!(decode(source, "local").is_err());
            assert_eq!(classify_snapshot("local", &bytes), (false, false));
            std::fs::write(&path, &bytes).unwrap();
            let (listing, skipped) = read_summaries(dir.path(), None).unwrap();
            assert!(listing.is_empty());
            assert_eq!(skipped, 1);
            assert_eq!(std::fs::read(&path).unwrap(), bytes);
        }
        let mut value = imported(1, context("fixture", 2, json!([parked])));
        assert_eq!(
            classify_snapshot("local", &serde_json::to_vec(&value).unwrap()),
            (true, true)
        );
        value["outcomes"] = json!([row("A", "found"), row("B", "found")]);
        assert!(decode(value.clone(), "local").is_err());
        value["outcomes"] = json!([row("A", "found"), row("A", "found")]);
        let scan = decode(value, "local").unwrap().scan;
        assert_eq!(scan.execution().excluded, Some(1));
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
