//! Overlay these tests on both revisions. No changes to production code.
use std::{
    env, fs,
    path::{Path, PathBuf},
    time::{Instant, SystemTime, UNIX_EPOCH},
};

use crate::{PersistedScan, ScanId, persist};

#[test]
#[ignore = "inspect attested release test binary"]
fn identity() {
    fn fingerprint(bytes: &[u8]) -> String {
        use sha2::{Digest, Sha256};
        use std::fmt::Write;
        let mut digest = String::with_capacity(64);
        for byte in Sha256::digest(bytes) {
            write!(digest, "{byte:02x}").unwrap();
        }
        digest
    }
    println!(
        "HARNESS24 {} {}",
        fingerprint(include_bytes!("../stage08.rs")),
        fingerprint(include_bytes!("stage24.rs"))
    );
    println!(
        "IDENTITY24 {} {} {} {}",
        env!("CARGO_PKG_VERSION"),
        option_env!("ADLER_BENCH_COMMIT").unwrap_or("unknown"),
        option_env!("ADLER_BENCH_RUSTC").unwrap_or("unknown"),
        option_env!("ADLER_BENCH_TARGET").unwrap_or("unknown"),
    );
}

fn epoch_ns() -> u128 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos()
}

fn filename(index: usize) -> String {
    format!("{index:012}.json")
}

struct Trial {
    tmp: tempfile::TempDir,
    source: PathBuf,
    record: PersistedScan,
    limit: usize,
    files: usize,
    production: bool,
}

impl Trial {
    fn new(source: PathBuf, files: usize, production: bool) -> Self {
        let limit = persist::MAX_PERSISTED_SCANS;
        assert_eq!(limit, 200);
        assert!(files == limit || files == limit + 1);
        let tmp = tempfile::tempdir().unwrap();
        let initial = if production { files - 1 } else { limit };
        for i in 0..initial {
            let name = filename(i);
            fs::copy(source.join(&name), tmp.path().join(name)).unwrap();
        }
        let bytes = fs::read(source.join(filename(limit - 1))).unwrap();
        let mut record: PersistedScan = serde_json::from_slice(&bytes).unwrap();
        record.scan_id = ScanId::from(format!("{:012}", files - 1));
        record.created_at_ms += u64::try_from(files - limit).unwrap();
        Self {
            tmp,
            source,
            record,
            limit,
            files,
            production,
        }
    }

    fn verify_survivors(&self, end: usize) {
        let dir = self.tmp.path();
        let first = self.files - self.limit;
        for i in first..end {
            let name = filename(i);
            assert_eq!(
                fs::read(dir.join(&name)).unwrap(),
                fs::read(self.source.join(name)).unwrap()
            );
        }
        // In addition to the retained JSON documents there is one permanent lock.
        assert_eq!(fs::read_dir(dir).unwrap().count(), self.limit + 1);
        assert!(dir.join(".history.lock").is_file());
    }

    async fn sample(&self, run: usize) {
        let dir = self.tmp.path();
        let changed = dir.join(filename(self.files - 1));
        let evicted = self.files - self.limit;
        let oldest = dir.join(filename(0));
        // The production writer receives an owned record from scan.rs. Preserve
        // the historical clone inside save() only in the legacy comparison.
        let owned = self.production.then(|| self.record.clone());
        println!("SAVE24 {run} save");
        let started = epoch_ns();
        let start = Instant::now();
        if let Some(record) = owned {
            persist::create(dir, record).await.unwrap();
        } else {
            persist::save(dir, &self.record).await.unwrap();
        }
        let save = start.elapsed();
        println!("SAVE24 {run} prune");
        let prune_start = Instant::now();
        let removed = persist::try_prune(dir, self.limit).await.unwrap();
        let prune = prune_start.elapsed();
        println!("SAVE24 {run} direct");
        let read_start = Instant::now();
        let loaded = persist::try_load(dir, &self.record.scan_id)
            .await
            .unwrap()
            .unwrap();
        let read = read_start.elapsed();
        let interval = start.elapsed();
        let ended = epoch_ns();
        println!("SAVE24 {run} verify");
        assert_eq!(removed, evicted);
        assert_eq!(oldest.exists(), evicted == 0);
        let mut expected = self.record.clone();
        expected.refresh_derived_fields();
        let revision = loaded.revision();
        assert_eq!(revision, expected.revision());
        assert_eq!(loaded.summary.found, 32);
        assert_eq!(loaded.outcomes.len(), 32);
        assert_eq!(loaded.outcomes[0].confidence.model_version, 3);
        if self.production {
            assert_eq!(
                fs::read(&changed).unwrap(),
                serde_json::to_vec(&expected).unwrap()
            );
        }
        if evicted == 1 {
            fs::remove_file(&changed).unwrap();
            fs::copy(self.source.join(filename(0)), &oldest).unwrap();
        } else if self.production {
            fs::remove_file(&changed).unwrap();
        } else {
            fs::write(
                &changed,
                fs::read(self.source.join(filename(self.limit - 1))).unwrap(),
            )
            .unwrap();
        }
        println!(
            "SAVE24 {run} ok {} {} {} {started} {ended} {} {} {revision}",
            save.as_nanos(),
            prune.as_nanos(),
            read.as_nanos(),
            interval.as_nanos(),
            std::process::id()
        );
    }

    async fn verify_final(&self) {
        if self.production {
            let dir = self.tmp.path();
            persist::create(dir, self.record.clone()).await.unwrap();
            assert_eq!(
                persist::try_prune(dir, self.limit).await.unwrap(),
                self.files - self.limit
            );
            let path = dir.join(filename(self.files - 1));
            let bytes = fs::read(&path).unwrap();
            let mut collision = self.record.clone();
            collision.username = "collision".into();
            assert!(persist::create(dir, collision).await.is_err());
            assert_eq!(fs::read(path).unwrap(), bytes);
            self.verify_survivors(self.files - 1);
        } else {
            // The overwrite/insert test restored the original 200 files.
            self.verify_survivors(self.limit);
            assert_eq!(
                fs::read(self.tmp.path().join(filename(0))).unwrap(),
                fs::read(self.source.join(filename(0))).unwrap()
            );
        }
    }
}

#[tokio::test]
#[ignore = "manual paired save and production create comparison"]
async fn retention_sample() {
    let source = PathBuf::from(env::var_os("ADLER_BENCH_SOURCE").unwrap());
    let files = env::var("ADLER_BENCH_FILES").unwrap().parse().unwrap();
    let repeats: usize = env::var("ADLER_BENCH_REPEATS").unwrap().parse().unwrap();
    let production = env::var("ADLER_BENCH_CREATE").unwrap().parse().unwrap();
    let trial = Trial::new(source, files, production);
    for run in 1..=repeats {
        trial.sample(run).await;
    }
    trial.verify_final().await;
}

#[tokio::test]
async fn production_creates_do_not_clobber_or_change_survivors() {
    let source = tempfile::tempdir().unwrap();
    for i in 0..persist::MAX_PERSISTED_SCANS {
        fs::write(
            source.path().join(filename(i)),
            serde_json::to_vec(&super::super::fixture(i)).unwrap(),
        )
        .unwrap();
    }
    for files in [200, 201] {
        let trial = Trial::new(source.path().to_owned(), files, true);
        trial.sample(1).await;
        trial.verify_final().await;
    }
}

// Diagnostic microbenchmarks isolate individual operations. These are not
// components to subtract from the end-to-end save or direct read timings.
fn diagnostic(label: &str, path: &Path, expected: &PersistedScan) {
    use std::io::Write;
    let mut scratch = tempfile::tempfile().unwrap();
    let epoch = epoch_ns();
    let start = Instant::now();
    let bytes = fs::read(path).unwrap();
    let read = start.elapsed();
    let start = Instant::now();
    let mut decoded: PersistedScan = serde_json::from_slice(&bytes).unwrap();
    let decode = start.elapsed();
    let start = Instant::now();
    decoded.refresh_derived_fields();
    let projection = start.elapsed();
    let start = Instant::now();
    let mut writer = std::io::BufWriter::new(&mut scratch);
    serde_json::to_writer(&mut writer, &decoded).unwrap();
    writer.flush().unwrap();
    drop(writer);
    let write = start.elapsed();
    let start = Instant::now();
    scratch.sync_all().unwrap();
    let sync = start.elapsed();
    let end = epoch_ns();
    assert_eq!(decoded.revision(), expected.revision());
    println!(
        "PHASE24 {}",
        serde_json::json!({
            "label":label, "started_ns":epoch, "ended_ns":end,
            "read_ns":read.as_nanos(), "decode_ns":decode.as_nanos(),
            "projection_ns":projection.as_nanos(), "serialize_write_ns":write.as_nanos(),
            "sync_ns":sync.as_nanos(), "result_sha256":decoded.revision(),
            "bytes":bytes.len(), "pid":std::process::id(),
        })
    );
}

#[tokio::test]
#[ignore = "manual diagnostic phases only, excluded from latency gate"]
async fn phases() {
    let root = tempfile::tempdir().unwrap();
    let dir = root.path();
    let mut scan = super::super::fixture(0);
    let path = dir.join(filename(0));
    persist::create(dir, scan.clone()).await.unwrap();
    diagnostic("native", &path, &scan);
    let row = &mut scan.outcomes[0];
    row.evidence.push("x".repeat(128 * 1024));
    row.profile_evidence
        .push(adler_core::ProfileEvidence::from_enrichment_with_source(
            &row.site,
            &row.url,
            "website",
            "https://example.invalid/",
            None,
            None,
        ));
    scan.refresh_derived_fields();
    persist::save(dir, &scan).await.unwrap();
    let bytes = fs::read(&path).unwrap();
    assert!(bytes.len() > 128 * 1024);
    assert!(crate::commit::native_write(&bytes));
    diagnostic("large_profile", &path, &scan);
    for i in 1..=persist::MAX_PERSISTED_SCANS {
        persist::create(dir, super::super::fixture(i))
            .await
            .unwrap();
    }
    assert!(!crate::commit::native_write(&bytes));
    check_reload("evicted", dir, &scan).await;
    scan.elapsed_ms += 1;
    fs::write(&path, serde_json::to_vec_pretty(&scan).unwrap()).unwrap();
    diagnostic("edited", &path, &scan);
    check_reload("edited", dir, &scan).await;
    let output = std::process::Command::new(env::current_exe().unwrap())
        .args([
            "--exact",
            "--ignored",
            "--nocapture",
            "history_bench::stage08::stage24::restart",
        ])
        .env("ADLER_RESTART_DIR", dir)
        .env("ADLER_EXPECTED_REVISION", scan.revision())
        .output()
        .unwrap();
    assert!(output.status.success());
    let text = String::from_utf8(output.stdout).unwrap();
    assert!(text.contains("RELOAD24 "));
    print!("{text}");
}

async fn check_reload(label: &str, dir: &Path, scan: &PersistedScan) {
    let start = Instant::now();
    let loaded = persist::try_load(dir, &scan.scan_id)
        .await
        .unwrap()
        .unwrap();
    let elapsed = start.elapsed().as_nanos();
    assert_eq!(loaded.revision(), scan.revision());
    println!("RELOAD24 {label} {elapsed} {}", loaded.revision());
}

#[tokio::test]
#[ignore = "internal child process for phases"]
async fn restart() {
    let dir = PathBuf::from(env::var_os("ADLER_RESTART_DIR").unwrap());
    let start = Instant::now();
    let loaded = persist::try_load(&dir, &ScanId::from("000000000000".to_owned()))
        .await
        .unwrap()
        .unwrap();
    let elapsed = start.elapsed().as_nanos();
    assert_eq!(
        loaded.revision(),
        env::var("ADLER_EXPECTED_REVISION").unwrap()
    );
    println!("RELOAD24 restart {elapsed} {}", loaded.revision());
}
