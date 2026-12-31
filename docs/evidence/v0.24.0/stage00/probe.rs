//! Reproduce the v0.23.0 audit with synthetic data in a temporary directory.
use adler_core::{CheckOutcome, ExecutionStatus, InvestigationReport};
use adler_server::{build_investigation_report, history_store};
use serde_json::json;

#[test]
fn audit_023() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("audit.json");
    let pos =
        json!({"site":"Fixture","url":"https://fixture.invalid/x","elapsed_ms":1,"kind":"found"});
    let mut neg = pos.clone();
    neg["kind"] = json!("not_found");
    let rows: Vec<CheckOutcome> = serde_json::from_value(json!([pos, neg])).unwrap();
    let raw = InvestigationReport::builder("x", &rows)
        .execution_scope(1, None, ExecutionStatus::Finished)
        .build();
    let base = json!({"schema_version":5,"scan_id":"audit","username":"x","elapsed_ms":1,"site_count":1,"created_at_ms":1,"outcomes":[pos],"summary":{"found":1,"not_found":0,"uncertain":0}});
    let mut conflict = base.clone();
    conflict["outcomes"] = json!(rows);
    std::fs::write(&path, conflict.to_string()).unwrap();
    let saved = history_store::read_scan(dir.path(), "audit").unwrap();
    let checked = build_investigation_report(saved.clone(), &[]);
    let mut edited = saved;
    edited.outcomes = rows;
    let stale = build_investigation_report(edited, &[]);
    for (key, r) in [("raw", raw), ("checked", checked), ("edited", stale)] {
        let e = r.execution.unwrap();
        println!(
            "{key} found={} negative={} unresolved={} issues={}",
            r.found_accounts.len(),
            r.summary.not_found,
            e.unresolved,
            r.integrity.is_some()
        );
    }
    for (key, extra) in [
        ("control", json!({})),
        ("time", json!({"started_at":"2020-01-01T00:00:00Z"})),
        ("legacy", json!({"schema_version":1})),
        ("future", json!({"schema_version":6})),
        ("missing", json!({})),
        ("projected", json!({"status":"finished"})),
        (
            "padded_revision",
            json!({"outcomes":[{"site":"Fixture","url":"https://fixture.invalid/x","elapsed_ms":1,"kind":"found","provenance":{"site_id":"fixture","rule_revision":" v1 "}}]}),
        ),
    ] {
        let mut doc = base.clone();
        doc.as_object_mut()
            .unwrap()
            .extend(extra.as_object().unwrap().clone());
        if key == "missing" {
            doc.as_object_mut().unwrap().remove("schema_version");
        }
        let bytes = serde_json::to_vec(&doc).unwrap();
        std::fs::write(&path, &bytes).unwrap();
        println!(
            "{key} {:?} completed={:?}",
            history_store::classify_snapshot("audit", &bytes),
            history_store::read_scan(dir.path(), "audit")
                .ok()
                .map(|s| s.execution().completed)
        );
    }
}
