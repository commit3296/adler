//! Test-only attribution of synchronous work in the list endpoint. The
//! separate loopback harness also includes dispatch and socket transfer.
use std::{
    cell::RefCell,
    collections::{BTreeMap, HashMap},
    fmt::Write,
    fs,
    path::Path,
    time::Instant,
};

use axum::{Json, body::to_bytes, response::IntoResponse};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

use super::handlers::{merge_saved, sorted_entries};
use crate::history_store;

type Times = BTreeMap<&'static str, u128>;

struct Clock {
    started: Instant,
    phase: &'static str,
    totals: Times,
}

thread_local! {
    static CLOCK: RefCell<Option<Clock>> = const { RefCell::new(None) };
}

// Attribution is thread-local. Profile the serial path and measure actual
// parallel request latency separately through the release loopback runner.
pub(crate) fn active() -> bool {
    CLOCK.with_borrow(Option::is_some)
}

pub(crate) fn begin(next: &'static str) {
    CLOCK.with_borrow_mut(|slot| {
        if let Some(clock) = slot {
            let now = Instant::now();
            *clock.totals.entry(clock.phase).or_default() += (now - clock.started).as_nanos();
            clock.started = now;
            clock.phase = next;
        }
    });
}

fn record(index: u64) -> Value {
    let rows: Vec<_> = (0..32)
        .map(|n| {
            json!({
                "site":format!("Fixture {n}"), "url":format!("https://example.invalid/{n}"),
                "kind":"found", "elapsed_ms":1, "evidence":["Synthetic record"]
            })
        })
        .collect();
    json!({
        "schema_version":5, "scan_id":format!("{index:012}"), "username":"fixture",
        "created_at_ms":1_700_000_000_000_u64 + index, "elapsed_ms":1, "site_count":32,
        "summary":{"found":32,"not_found":0,"uncertain":0}, "outcomes":rows,
    })
}

// Pin exactly the byte stream produced by bench/runtime/measure.py.
fn fixture(dir: &Path) -> String {
    let mut digest = Sha256::new();
    for index in 0..200 {
        let name = format!("{index:012}.json");
        let mut row = record(index);
        row.sort_all_objects();
        let bytes = serde_json::to_vec(&row).unwrap();
        fs::write(dir.join(&name), &bytes).unwrap();
        for value in [name.as_bytes(), &bytes] {
            digest.update(value);
            digest.update([0]);
        }
    }
    let mut hash = String::new();
    for byte in digest.finalize() {
        write!(hash, "{byte:02x}").unwrap();
    }
    assert_eq!(
        hash,
        "a161d38211eda0a8fae2ac6f5f2e28969affb5b8372f22236eb76bc9ac75a22d"
    );
    hash
}

async fn sample(dir: &Path) -> (Times, Value) {
    let start = Instant::now();
    CLOCK.set(Some(Clock {
        started: start,
        phase: "enumeration",
        totals: Times::new(),
    }));
    let (rows, skipped) = history_store::read_summaries(dir, None).unwrap();
    begin("merge");
    let mut by_id = HashMap::new();
    merge_saved(&mut by_id, rows);
    begin("sort_web");
    let entries = sorted_entries(by_id);
    begin("serialization");
    let response = Json(entries).into_response();
    begin("done");
    let mut times = CLOCK.take().unwrap().totals;
    times.insert("total", start.elapsed().as_nanos());
    assert_eq!(skipped, 0);
    let bytes = to_bytes(response.into_body(), usize::MAX).await.unwrap();
    (times, serde_json::from_slice(&bytes).unwrap())
}

#[tokio::test]
#[ignore = "manual profiling of the local history list"]
async fn history_phases() {
    let temp = tempfile::tempdir().unwrap();
    let hash = fixture(temp.path());
    let warmup = 3;
    let mut samples = Vec::new();
    let mut reference = None;
    for round in 0..(warmup + 41) {
        let (times, rows) = sample(temp.path()).await;
        assert_eq!(rows.as_array().unwrap().len(), 200);
        assert_eq!(rows, *reference.get_or_insert_with(|| rows.clone()));
        if round >= warmup {
            samples.push(times);
        }
    }
    let mut stats = BTreeMap::new();
    for name in samples[0].keys() {
        let mut ns: Vec<_> = samples.iter().map(|s| s[name]).collect();
        ns.sort_unstable();
        let rank = |p: usize| ns[(ns.len() * p).div_ceil(100) - 1];
        stats.insert(name, json!({"median_ns":rank(50),"p95_ns":rank(95)}));
    }
    println!(
        "{}",
        json!({
            "fixture_sha256":hash, "warmup":warmup, "samples":samples.len(),
            "kind":"in_process_warm", "workers":1, "phases":stats, "samples_ns":samples,
        })
    );
}

// No timing threshold. Exercise the profiled projection and the public routes
// on native, stale, unrecognized, undated and unreadable inputs together.
#[tokio::test]
async fn list_snapshot_and_report_agree_on_interpreted_history() {
    use axum::{body::Body, http::Request};
    use tower::ServiceExt;

    let temp = tempfile::tempdir().unwrap();
    let dir = temp.path();
    let mut stale = record(1);
    stale["outcomes"][0]["reason"] = json!({"future_reason":7});
    let legacy = json!({"id":"legacy","username":"fixture","outcomes":[]});
    for (name, row) in [
        ("000000000000", record(0)),
        ("000000000001", stale),
        ("legacy", legacy),
    ] {
        fs::write(dir.join(format!("{name}.json")), row.to_string()).unwrap();
    }
    let (times, projected) = sample(dir).await;
    for phase in [
        "enumeration",
        "file_io",
        "json_decode",
        "typed_decode",
        "validation",
        "integrity",
        "derived_evidence",
        "execution",
        "revision",
        "projection_and_drop",
        "sort_listing",
        "merge",
        "sort_web",
        "serialization",
        "total",
    ] {
        assert!(times.contains_key(phase), "missing phase {phase}");
    }
    fs::write(dir.join("corrupt.json"), "{").unwrap();
    let client = adler_core::Client::builder().build().unwrap();
    let app = super::router(crate::AppState::new(vec![], client, 1).with_scans_dir(dir.to_owned()));
    let get = |path: String| {
        let app = app.clone();
        async move {
            let response = app
                .oneshot(Request::builder().uri(path).body(Body::empty()).unwrap())
                .await
                .unwrap();
            assert!(response.status().is_success());
            let bytes = to_bytes(response.into_body(), usize::MAX).await.unwrap();
            serde_json::from_slice::<Value>(&bytes).unwrap()
        }
    };
    let list = get("/api/scans".into()).await;
    assert_eq!(list, projected);
    assert_eq!(list.as_array().unwrap().len(), 3);
    assert_eq!(list[0]["summary"]["uncertain"], 1);
    assert_eq!(list[0]["summary_mismatch"], true);
    assert_eq!(list[2]["undated"], true);
    for row in list.as_array().unwrap() {
        let id = row["scan_id"].as_str().unwrap();
        let detail = get(format!("/api/scan/{id}")).await;
        let report = get(format!("/api/scan/{id}/report")).await;
        assert_eq!(row["execution"], detail["execution"]);
        assert_eq!(row["revision"], detail["revision"]);
        assert_eq!(row["revision"], report["revision"]);
        assert_eq!(row["summary"], detail["summary"]);
        for key in ["found", "not_found", "uncertain"] {
            assert_eq!(row["summary"][key], report["summary"][key]);
        }
        for key in ["undated", "summary_mismatch"] {
            assert_eq!(row[key], report[key].as_bool().unwrap_or(false));
        }
    }
}
