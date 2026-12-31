//! Use with bench/runtime/save08.py. This test is shared verbatim with v0.20.0.
//! The source directory is read-only. All writes go to a fresh temporary copy.
use std::{env, fs, path::PathBuf, time::Instant};

use crate::{PersistedScan, ScanId, persist};

#[tokio::test]
#[ignore = "manual paired save and retention measurement"]
async fn retention_sample() {
    let source = PathBuf::from(env::var_os("ADLER_BENCH_SOURCE").unwrap());
    let files: usize = env::var("ADLER_BENCH_FILES").unwrap().parse().unwrap();
    let repeats: usize = env::var("ADLER_BENCH_REPEATS").unwrap().parse().unwrap();
    let limit = persist::MAX_PERSISTED_SCANS;
    assert_eq!(limit, 200);
    assert!(files == limit || files == limit + 1);
    let tmp = tempfile::tempdir().unwrap();
    let dir = tmp.path();
    let filename = |index| format!("{index:012}.json");
    for i in 0..limit {
        let name = filename(i);
        fs::copy(source.join(&name), dir.join(name)).unwrap();
    }
    let original = fs::read(source.join(filename(limit - 1))).unwrap();
    let mut record: PersistedScan = serde_json::from_slice(&original).unwrap();
    let evicted = files - limit;
    record.scan_id = ScanId::from(format!("{:012}", files - 1));
    record.created_at_ms += u64::try_from(evicted).unwrap();
    let changed = dir.join(filename(files - 1));
    let oldest = dir.join(filename(0));
    for run in 1..=repeats {
        // Progress markers are outside timed intervals. Keep them visible if
        // the supervisor terminates a stalled child mid-sample.
        println!("SAVE08 {run} save");
        let start = Instant::now();
        persist::save(dir, &record).await.unwrap();
        let save = start.elapsed();
        println!("SAVE08 {run} prune");
        let start = Instant::now();
        let removed = persist::try_prune(dir, limit).await.unwrap();
        let prune = start.elapsed();
        println!("SAVE08 {run} direct");
        let start = Instant::now();
        let loaded = persist::try_load(dir, &record.scan_id)
            .await
            .unwrap()
            .unwrap();
        let read = start.elapsed();

        println!("SAVE08 {run} verify");
        assert_eq!(removed, evicted);
        assert_eq!(oldest.exists(), evicted == 0);
        assert_eq!(loaded.scan_id, record.scan_id);
        assert_eq!(loaded.created_at_ms, record.created_at_ms);
        assert_eq!(loaded.username, "fixture");
        assert_eq!(loaded.site_count, 32);
        assert_eq!(loaded.outcomes.len(), 32);
        assert_eq!(loaded.summary.found, 32);
        for (n, row) in loaded.outcomes.iter().enumerate() {
            assert_eq!(row.site, format!("Fixture {n}"));
            assert_eq!(row.kind, adler_core::MatchKind::Found);
            assert!(row.reason.is_none());
        }
        // Restore the same inputs before every sample. The warm process
        // retains the real validation cache, the cold process begins empty.
        if evicted == 1 {
            fs::remove_file(&changed).unwrap();
            fs::copy(source.join(filename(0)), &oldest).unwrap();
        } else {
            fs::write(&changed, &original).unwrap();
        }
        println!(
            "SAVE08 {run} ok {} {} {} {}",
            save.as_nanos(),
            prune.as_nanos(),
            read.as_nanos(),
            loaded.outcomes[0].confidence.model_version,
        );
    }
    for i in 0..limit {
        let name = filename(i);
        assert_eq!(
            fs::read(source.join(&name)).unwrap(),
            fs::read(dir.join(name)).unwrap()
        );
    }
}

mod stage24;
