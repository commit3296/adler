//! Manual, offline save-and-retention benchmark. No timings gate CI.
use std::time::{Duration, Instant};

use adler_core::{CheckOutcome, MatchKind};
use tempfile::TempDir;

use crate::{FinishedScan, PersistedScan, ScanId, persist};

fn fixture(index: usize) -> PersistedScan {
    let outcomes = (0..32)
        .map(|n| CheckOutcome {
            site: format!("Fixture {n}"),
            url: format!("https://example.invalid/{n}"),
            kind: MatchKind::Found,
            reason: None,
            elapsed_ms: 1,
            enrichment: std::collections::BTreeMap::new(),
            evidence: vec!["Synthetic record".into()],
            profile_evidence: vec![],
            confidence: adler_core::ConfidenceScore::default(),
            transport: None,
            escalations: 0,
        })
        .collect::<Vec<_>>();
    PersistedScan::from_finished(
        ScanId::from(format!("{index:012}")),
        "fixture".into(),
        outcomes.len(),
        u64::try_from(index).unwrap(),
        FinishedScan::from_outcomes("fixture", outcomes, 1),
    )
}

fn stats(mut samples: Vec<Duration>) -> (u128, u128) {
    samples.sort_unstable();
    let percentile = |p: usize| samples[(samples.len() * p).div_ceil(100) - 1].as_micros();
    (percentile(50), percentile(95))
}

#[tokio::test]
#[ignore = "manual timing exercise over temporary files"]
async fn history_retention_timings() {
    const WARMUP: usize = 3;
    const SAMPLES: usize = 41;
    let limit = persist::MAX_PERSISTED_SCANS;
    for count in [1, 50, limit, limit + 1] {
        let dir = TempDir::new().unwrap();
        for index in 0..(count - 1) {
            persist::save(dir.path(), &fixture(index)).await.unwrap();
        }
        let mut samples = vec![];
        for round in 0..(WARMUP + SAMPLES) {
            let index = if count > limit {
                limit + round
            } else {
                count - 1
            };
            let record = fixture(index);
            let start = Instant::now();
            persist::save(dir.path(), &record).await.unwrap();
            let removed = persist::prune(dir.path(), limit).await;
            let elapsed = start.elapsed();
            assert_eq!(removed, usize::from(count > limit));
            if round >= WARMUP {
                samples.push(elapsed);
            }
        }
        assert_eq!(persist::load_all(dir.path()).await.len(), count.min(limit));
        let (median, p95) = stats(samples);
        println!("files={count} samples={SAMPLES} median_us={median} p95_us={p95}");
    }
}
