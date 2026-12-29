//! Offline coverage contract. Use the same filters as the execution path but never run a scan.
use super::{AdlerMcp, Parameters, Registry, ScanFilter};
use serde_json::{Value, json};
use std::sync::Arc;

async fn preview(server: &AdlerMcp, args: Value) -> Value {
    let filter: ScanFilter = serde_json::from_value(args).unwrap();
    let expected = server.filtered_sites(&filter);
    let result = server
        .catalog_coverage(Parameters(filter))
        .await
        .unwrap()
        .structured_content
        .unwrap();
    assert_eq!(result["schema_version"], 2);
    assert_eq!(result["listed"], expected.len());
    assert!(result.get("execution").is_none());
    result
}

#[tokio::test]
async fn base_preview_explains_rank_plateau_and_all_blocked_cuts() {
    let tmp = tempfile::tempdir().unwrap();
    let server = AdlerMcp::new().unwrap().with_scans_dir(tmp.path());
    let default = preview(&server, json!({})).await;
    assert_eq!(default["catalog"], "base");
    assert_eq!(default["lineage"], "bundled");
    assert_eq!(default["state"], "partial");
    assert_eq!(default["listed"], 1821);
    assert_eq!(default["policy_blocked"], 636);
    assert_eq!(default["eligible_ceiling"], 1185);
    assert_eq!(default["unknown_upstream"], 279);
    assert_eq!(default.get("top"), Some(&Value::Null));
    assert_eq!(default["above_top"], 0);

    for (top, listed) in [(5, 3), (10, 7), (25, 16), (50, 32), (100, 32), (500, 32)] {
        let cut = preview(&server, json!({"top": top})).await;
        assert_eq!(cut["top"], top);
        assert_eq!(cut["ranked"], 32);
        assert_eq!(cut["unranked"], 1789);
        assert_eq!(cut["listed"], listed);
        assert_eq!(cut["above_top"], 32 - listed);
    }

    // The base-only catalog has one more fully blocked cut than the combined catalog.
    for (tag, listed) in [
        ("bd", 1),
        ("by", 4),
        ("hu", 1),
        ("kg", 1),
        ("maps", 2),
        ("military", 1),
        ("region:tr", 1),
        ("se", 1),
        ("ve", 1),
    ] {
        let cut = preview(&server, json!({"tag": [tag]})).await;
        assert_eq!(cut["state"], "all_blocked", "{tag}");
        assert_eq!(cut["listed"], listed);
        assert_eq!(cut["policy_blocked"], listed);
        assert_eq!(cut["eligible_ceiling"], 0);
    }
    assert_eq!(std::fs::read_dir(tmp.path()).unwrap().count(), 0);
}

#[tokio::test]
async fn custom_preview_applies_all_other_filters_before_rank_without_borrowing_lineage() {
    let tmp = tempfile::tempdir().unwrap();
    let rows = [
        ("GitHub", Some(3), "a"),
        ("MatchUnranked", None, "a"),
        ("MatchExcluded", Some(4), "a"),
        ("MatchWrongTag", Some(5), "b"),
        ("MatchDropTag", Some(6), "drop"),
        ("WrongName", Some(7), "a"),
        ("MatchHidden", Some(8), "nsfw"),
    ]
    .map(|(name, rank, tag)| {
        let mut row = json!({
            "name": name,
            "tags": [tag, "common"],
            "url": format!("https://example.invalid/{name}/{{username}}"),
            "signals": [{"kind": "status_found", "codes": [200]}]
        });
        if let Some(rank) = rank {
            row["popularity"] = json!(rank);
        }
        row
    });
    let registry = Registry::from_json_str(&json!({"sites": rows}).to_string()).unwrap();
    let dir = tmp.path().join("history");
    let server = AdlerMcp::with_registry(Arc::new(registry))
        .unwrap()
        .with_scans_dir(&dir);
    let mut args = json!({
        "only": ["match", "GITHUB"], "exclude": ["excluded"],
        "tag": ["A", "drop"], "exclude_tag": ["DROP"], "top": 3
    });
    assert_eq!(
        preview(&server, args.clone()).await,
        json!({
            "schema_version": 2, "catalog": "custom", "lineage": "unknown",
            "state": "unblocked", "top": 3, "ranked": 1, "unranked": 1, "above_top": 0,
            "listed": 1, "eligible_ceiling": 1, "plaintext_blocked": 0,
            "unsupported_constraints": 0, "overlap": 0, "policy_blocked": 0,
            "unknown_upstream": 1, "unknown_validation": 1, "without_non_source_tag": 0
        })
    );
    args["top"] = json!(2);
    let cut = preview(&server, args.clone()).await;
    assert_eq!(cut["state"], "rank_empty");
    assert_eq!(cut["above_top"], 1);
    assert_eq!(cut["unranked"], 1);
    args["only"] = json!(["missing"]);
    let empty = preview(&server, args).await;
    assert_eq!(empty["state"], "empty");
    assert_eq!(empty["ranked"], 0);
    assert_eq!(empty["unranked"], 0);
    assert_eq!(preview(&server, json!({"top": 8})).await["ranked"], 5);
    let opt_in = preview(&server, json!({"top": 8, "include_nsfw": true})).await;
    assert_eq!(opt_in["ranked"], 6);
    assert!(!dir.exists());
}

#[tokio::test]
async fn saved_scope_preserves_interruption_even_when_the_current_preview_is_empty() {
    let tmp = tempfile::tempdir().unwrap();
    let server = AdlerMcp::new().unwrap().with_scans_dir(tmp.path());
    let path = tmp.path().join("scope.json");
    let original = json!({
        "schema_version":5, "scan_id":"scope", "username":"fixture", "created_at_ms":1000,
        "site_count":3, "elapsed_ms":1, "interrupted":true,
        "summary":{"found":1,"not_found":0,"uncertain":0},
        "request_context":{"username":"fixture", "nsfw":false, "catalog_size":2},
        "outcomes":[{"site":"Local", "url":"https://example.invalid/fixture",
                     "kind":"found", "elapsed_ms":1, "evidence":[]}]
    })
    .to_string();
    std::fs::write(&path, &original).unwrap();
    let empty = preview(&server, json!({"only": ["missingFixtureScope"]})).await;
    assert_eq!(empty["state"], "empty");
    let history: Value =
        serde_json::from_str(&server.render_resource("adler://scans/recent").unwrap()).unwrap();
    let report: Value =
        serde_json::from_str(&server.render_resource("adler://reports/scope").unwrap()).unwrap();
    assert_eq!(history["scans"][0]["execution"], report["execution"]);
    assert_eq!(
        report["execution"],
        json!({
            "selected":3,"completed":1,"unresolved":0,"cancelled":2,"unreturned":0,
            "excluded":null,"status":"incomplete","source_interrupted":true
        })
    );
    assert_eq!(std::fs::read_to_string(path).unwrap(), original);
}
