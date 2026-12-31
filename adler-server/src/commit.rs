//! Cooperating writers serialize mutations of a history directory. Reads
//! require no lock because the only publication point is atomic replacement.
use std::collections::VecDeque;
use std::fs::File;
use std::io;
use std::path::Path;
use std::sync::Mutex;

use adler_core::CheckOutcome;
use serde::Serialize;
use sha2::{Digest, Sha256};

use crate::persist::PersistedScan;
use crate::scan::ScanId;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum StorageStatus {
    Ephemeral,
    Saved,
    WriteFailed,
}

impl PersistedScan {
    /// Content revision of the interpreted record, before history overlays.
    /// Opaque to clients. Excludes unrelated extensions of the source JSON.
    #[must_use]
    pub fn revision(&self) -> String {
        // Reserve once for typical rows. Never size this from a declared
        // site_count, which can be arbitrarily large in imported history.
        let mut bytes = Vec::with_capacity(256 + 384 * self.outcomes.len().min(128));
        serde_json::to_writer(&mut bytes, self).expect("scan fields serialize to JSON");
        let mut revision = String::with_capacity(64);
        let hex = b"0123456789abcdef";
        for byte in Sha256::digest(bytes) {
            revision.push(char::from(hex[usize::from(byte >> 4)]));
            revision.push(char::from(hex[usize::from(byte & 15)]));
        }
        revision
    }

    /// A retry replaces exactly one existing row. Never append a site or
    /// guess which row a duplicated label might refer to.
    pub(crate) fn row_index(&self, site: &str) -> Result<usize, EditError> {
        let mut indices = self
            .outcomes
            .iter()
            .enumerate()
            .filter_map(|(index, row)| (row.site == site).then_some(index));
        match (indices.next(), indices.next()) {
            (Some(index), None) if !self.undated && self.integrity.is_none() => Ok(index),
            _ => Err(EditError::InvalidRow),
        }
    }

    pub(crate) fn edit_row(&mut self, base: &str, row: CheckOutcome) -> Result<usize, EditError> {
        if self.revision() != base {
            return Err(EditError::Conflict);
        }
        let index = self.row_index(&row.site)?;
        self.outcomes[index] = row;
        self.summary_mismatch = false;
        self.refresh_derived_fields();
        Ok(index)
    }
}

#[derive(Debug)]
pub(crate) enum EditError {
    Conflict,
    Missing,
    InvalidRow,
    Read(io::Error),
    Write(io::Error),
}

impl From<io::Error> for EditError {
    fn from(err: io::Error) -> Self {
        Self::Write(err)
    }
}

pub(crate) fn lock(dir: &Path) -> io::Result<File> {
    // Never unlink this file. Existing waiters must share a lock with new arrivals.
    let file = File::options()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(dir.join(".history.lock"))?;
    fs4::FileExt::lock(&file)?;
    Ok(file)
}

// Only a typed serializer can establish that every JSON object has unique
// fields. Never remember a payload, filename or interpreted decision. Readers
// still open the file, check its exact bytes, validate and derive fresh fields.
type Fingerprint = [u8; 32];
static WRITES: Mutex<VecDeque<Fingerprint>> = Mutex::new(VecDeque::new());

pub(crate) fn native_write(bytes: &[u8]) -> bool {
    let digest: Fingerprint = Sha256::digest(bytes).into();
    WRITES.lock().is_ok_and(|recent| recent.contains(&digest))
}

struct HashWriter<'a> {
    file: &'a mut File,
    hash: &'a mut Sha256,
}

impl io::Write for HashWriter<'_> {
    fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
        let n = self.file.write(bytes)?;
        self.hash.update(&bytes[..n]);
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        self.file.flush()
    }
}

pub(crate) fn publish_native(dir: &Path, scan: &PersistedScan, create: bool) -> io::Result<()> {
    let mut hash = Sha256::new();
    publish_with(dir, &scan.scan_id, create, |file| {
        write_record(
            HashWriter {
                file,
                hash: &mut hash,
            },
            scan,
            serde_json::ser::CompactFormatter,
        )
    })?;
    let digest = hash.finalize().into();
    if let Ok(mut recent) = WRITES.lock() {
        // Search the most recent publication first on immediate readback.
        if recent.len() == crate::persist::MAX_PERSISTED_SCANS {
            recent.pop_back();
        }
        recent.push_front(digest);
    }
    Ok(())
}

fn write_record(
    file: impl io::Write,
    record: &impl Serialize,
    formatter: impl serde_json::ser::Formatter,
) -> io::Result<()> {
    use std::io::Write;
    // A typical 32-row native record takes about 11 KiB. Coalesce it into
    // one write while keeping memory bounded for large profile payloads.
    let mut buffer = io::BufWriter::with_capacity(16 * 1024, file);
    record
        .serialize(&mut serde_json::Serializer::with_formatter(
            &mut buffer,
            formatter,
        ))
        .map_err(io::Error::other)?;
    buffer.flush()
}

/// A successful save promises atomic visibility after restart, not power-loss
/// durability of the directory entry. Failures before rename keep prior bytes.
pub(crate) fn publish(
    dir: &Path,
    id: &ScanId,
    record: &impl Serialize,
    create: bool,
) -> io::Result<()> {
    publish_with(dir, id, create, |file| {
        write_record(file, record, serde_json::ser::PrettyFormatter::new())
    })
}

fn publish_with(
    dir: &Path,
    id: &ScanId,
    create: bool,
    write: impl FnOnce(&mut File) -> io::Result<()>,
) -> io::Result<()> {
    let path = dir.join(format!("{id}.json"));
    let mut tmp = tempfile::NamedTempFile::new_in(dir)?;
    write(tmp.as_file_mut())?;
    tmp.as_file().sync_all()?;
    if create {
        tmp.persist_noclobber(path)
    } else {
        tmp.persist(path)
    }
    .map_err(|e| e.error)?;
    Ok(())
}

/// Never hold a history lock while waiting for a probe. Reload under the lock
/// to catch concurrent edits, pruning or deletion, including from another process.
pub(crate) async fn retry(
    dir: &Path,
    id: ScanId,
    base: String,
    row: CheckOutcome,
) -> Result<PersistedScan, EditError> {
    let dir = dir.to_owned();
    tokio::task::spawn_blocking(move || {
        let _lock = lock(&dir)?;
        let (record, mut source) =
            crate::history_store::read_document(&dir, id.as_str()).map_err(|e| {
                if e.kind() == io::ErrorKind::NotFound {
                    EditError::Missing
                } else {
                    EditError::Read(e)
                }
            })?;
        let mut scan = record.scan;
        let index = scan.edit_row(&base, row)?;
        // Keep unknown top-level metadata, the original scope and other rows
        // intact. Only the retried observation and its derived values change.
        source["outcomes"][index] = serde_json::json!(scan.outcomes[index]);
        crate::history_store::encode_reason(&mut source["outcomes"][index]);
        source["summary"] = serde_json::json!(scan.summary);
        source["identity_clusters"] = serde_json::json!(scan.identity_clusters);
        publish(&dir, &id, &source, false)?;
        Ok(scan)
    })
    .await
    .map_err(io::Error::other)?
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::persist;
    use std::fmt::Write;
    use std::fs;
    use tempfile::TempDir;

    fn fixture() -> PersistedScan {
        let mut scan: PersistedScan = serde_json::from_value(serde_json::json!({
            "schema_version": 5, "scan_id": "local", "username": "fixture",
            "created_at_ms": 1, "elapsed_ms": 0, "site_count": 2,
            "summary": {"found": 2, "not_found": 0, "uncertain": 0},
            "outcomes": [
                {"site": "A", "url": "https://a.invalid", "kind": "found", "elapsed_ms": 0, "evidence": []},
                {"site": "B", "url": "https://b.invalid", "kind": "found", "elapsed_ms": 0, "evidence": []}
            ]
        })).unwrap();
        scan.refresh_derived_fields();
        scan
    }

    #[test]
    fn native_records_coalesce_small_writes_and_stream_large_rows() {
        #[derive(Default)]
        struct Sink {
            bytes: Vec<u8>,
            writes: usize,
        }
        impl io::Write for Sink {
            fn write(&mut self, bytes: &[u8]) -> io::Result<usize> {
                self.writes += 1;
                self.bytes.extend_from_slice(bytes);
                Ok(bytes.len())
            }

            fn flush(&mut self) -> io::Result<()> {
                Ok(())
            }
        }

        let mut scan = fixture();
        for size in [10 * 1024, 128 * 1024] {
            scan.outcomes[0].evidence = vec!["x".repeat(size)];
            let mut sink = Sink::default();
            write_record(&mut sink, &scan, serde_json::ser::CompactFormatter).unwrap();
            assert_eq!(sink.bytes, serde_json::to_vec(&scan).unwrap());
            assert_eq!(sink.writes == 1, size == 10 * 1024);
        }
    }

    #[test]
    fn only_successful_typed_writes_are_recognized_by_exact_bytes() {
        let tmp = TempDir::new().unwrap();
        let dir = tmp.path();
        let mut scan = fixture();
        scan.username = "fingerprint".repeat(1024);
        publish_native(dir, &scan, true).unwrap();
        let mut bytes = fs::read(dir.join("local.json")).unwrap();
        assert_eq!(bytes, serde_json::to_vec(&scan).unwrap());
        assert!(native_write(&bytes));
        bytes.push(b' ');
        assert!(!native_write(&bytes));
        scan.username.push('x');
        assert!(publish_native(dir, &scan, true).is_err());
        assert!(!native_write(&serde_json::to_vec(&scan).unwrap()));
        publish(dir, &scan.scan_id, &serde_json::json!(scan), false).unwrap();
        assert!(!native_write(&fs::read(dir.join("local.json")).unwrap()));
    }

    #[test]
    fn revision_matches_original_json_bytes_across_buffer_sizes() {
        let mut scan = fixture();
        scan.site_count = usize::MAX;
        scan.username = "ä\n\"".into();
        let row = scan.outcomes[0].clone();
        for count in [0, 1, 32, 128, 260] {
            scan.outcomes.resize(count, row.clone());
            let digest = Sha256::digest(serde_json::to_vec(&scan).unwrap());
            let mut expected = String::new();
            for byte in digest {
                write!(expected, "{byte:02x}").unwrap();
            }
            assert_eq!(scan.revision(), expected);
        }
    }

    #[tokio::test]
    async fn disk_reason_fallback_survives_retry_and_reopen_without_reinterpreting_legacy_text() {
        use adler_core::{MatchKind, UncertainReason};
        let root = TempDir::new().unwrap();
        let dir = root.path();
        let mut scan = fixture();
        for row in &mut scan.outcomes {
            row.kind = MatchKind::Uncertain;
        }
        scan.outcomes[0].reason = Some(UncertainReason::InconclusiveEvidence);
        scan.outcomes[1].reason = Some(UncertainReason::Other("inconclusive_evidence".into()));
        scan.refresh_derived_fields();
        persist::create(dir, scan.clone()).await.unwrap();
        let mut previous = scan;
        for reason in [
            UncertainReason::InvalidInput,
            UncertainReason::PlaintextBlocked,
            UncertainReason::UnsupportedConstraint,
            UncertainReason::InconclusiveEvidence,
        ] {
            let (record, raw) = crate::history_store::read_document(dir, "local").unwrap();
            let row = &raw["outcomes"][0];
            let code = previous.outcomes[0].reason.as_ref().unwrap().code();
            assert_eq!(row["reason"], serde_json::json!({"other":code}));
            assert_eq!(row["adler_reason_v1"], code);
            assert!(raw["outcomes"][1].get("adler_reason_v1").is_none());
            assert!(matches!(
                record.scan.outcomes[1].reason,
                Some(UncertainReason::Other(_))
            ));
            assert_eq!(record.scan.revision(), previous.revision());
            assert_eq!(record.scan.execution().unresolved, 2);
            let mut next = previous.outcomes[0].clone();
            next.reason = Some(reason);
            previous = retry(dir, previous.scan_id.clone(), previous.revision(), next)
                .await
                .unwrap();
        }
        let bytes = fs::read(dir.join("local.json")).unwrap();
        assert_eq!(
            crate::history_store::classify_snapshot("local", &bytes),
            (true, true)
        );
    }

    #[test]
    fn unknown_history_is_preserved_on_private_rows_and_never_retried_or_pruned() {
        use adler_core::{MatchKind, UncertainReason};
        for unknown in [
            serde_json::json!("future_reason"),
            serde_json::json!({"future":{"private":"marker"}}),
        ] {
            let mut raw = serde_json::json!(fixture());
            raw["outcomes"][0]["reason"] = unknown.clone();
            raw["outcomes"][1]["kind"] = serde_json::json!("uncertain");
            raw["outcomes"][1]["reason"] = unknown.clone();
            let bytes = serde_json::to_vec(&raw).unwrap();
            let scan = crate::history_store::decode(raw, "local").unwrap().scan;
            for row in &scan.outcomes {
                assert_eq!(row.kind, MatchKind::Uncertain);
                assert_eq!(
                    row.reason,
                    Some(UncertainReason::UnknownHistorical(unknown.clone()))
                );
                assert!(scan.row_index(&row.site).is_err());
            }
            assert_eq!(scan.execution().unresolved, 2);
            assert_eq!(
                crate::history_store::classify_snapshot("local", &bytes),
                (true, false)
            );
            let private = crate::build_investigation_report(scan, &[]);
            let redacted = crate::RedactedReport::from(&private);
            assert!(!serde_json::to_string(&redacted).unwrap().contains("marker"));
        }
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn competing_edits_keep_one_revision_and_reject_the_stale_writer() {
        let root = TempDir::new().unwrap();
        let dir = root.path();
        let scan = fixture();
        let mut source = serde_json::json!(scan);
        source["extension"] = serde_json::json!({"original": true});
        fs::write(dir.join("local.json"), serde_json::to_vec(&source).unwrap()).unwrap();
        let barrier = tokio::sync::Barrier::new(2);
        let edit = async |index: usize| {
            let current = persist::load(dir, &scan.scan_id).await.unwrap();
            let mut row = current.outcomes[index].clone();
            row.kind = adler_core::MatchKind::NotFound;
            barrier.wait().await;
            retry(dir, current.scan_id.clone(), current.revision(), row).await
        };
        let (a, b) = tokio::join!(edit(0), edit(1));
        let committed = match (a, b) {
            (Ok(committed), Err(EditError::Conflict))
            | (Err(EditError::Conflict), Ok(committed)) => committed,
            other => panic!("expected one conflict, got {other:?}"),
        };
        let (record, source) = crate::history_store::read_document(dir, "local").unwrap();
        assert_eq!(source["extension"]["original"], true);
        assert_eq!(record.scan.summary.found, 1);
        assert_eq!(record.scan.revision(), committed.revision());

        assert_eq!(persist::prune(dir, 0).await, 1);
        assert!(matches!(
            retry(
                dir,
                committed.scan_id.clone(),
                committed.revision(),
                scan.outcomes[0].clone()
            )
            .await,
            Err(EditError::Missing)
        ));
        assert!(!dir.join("local.json").exists());
    }

    #[tokio::test]
    async fn failed_creation_and_retry_preserve_original_bytes() {
        let root = TempDir::new().unwrap();
        let dir = root.path();
        let mut scan = fixture();
        persist::create(dir, scan.clone()).await.unwrap();
        let path = dir.join("local.json");
        let before = fs::read(&path).unwrap();
        let base = scan.revision();
        scan.outcomes[0].elapsed_ms = 42;
        assert!(persist::create(dir, scan.clone()).await.is_err());
        assert_eq!(fs::read(&path).unwrap(), before);
        // Fail before opening a temporary file, even as a privileged test runner.
        let lock_path = dir.join(".history.lock");
        fs::remove_file(&lock_path).unwrap();
        fs::create_dir(&lock_path).unwrap();
        let edit = || {
            retry(
                dir,
                scan.scan_id.clone(),
                base.clone(),
                scan.outcomes[0].clone(),
            )
        };
        assert!(matches!(edit().await, Err(EditError::Write(_))));
        assert_eq!(fs::read(&path).unwrap(), before);
        fs::remove_dir(&lock_path).unwrap();
        let updated = edit().await.unwrap();
        assert_eq!(updated.outcomes[0].elapsed_ms, 42);
        assert_eq!(fs::read_dir(dir).unwrap().count(), 2);
    }

    #[test]
    fn writers_are_exclusive_across_processes() {
        const PROBE: &str = "ADLER_TEST_HISTORY_LOCK_PATH";
        if let Some(path) = std::env::var_os(PROBE) {
            let file = File::options().read(true).write(true).open(path).unwrap();
            assert!(matches!(
                fs4::FileExt::try_lock(&file),
                Err(fs4::TryLockError::WouldBlock)
            ));
            return;
        }
        let root = TempDir::new().unwrap();
        let _lock = lock(root.path()).unwrap();
        let output = std::process::Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "commit::tests::writers_are_exclusive_across_processes",
            ])
            .env(PROBE, root.path().join(".history.lock"))
            .output()
            .unwrap();
        assert!(output.status.success(), "{output:?}");
        assert!(String::from_utf8_lossy(&output.stdout).contains("1 passed"));
    }

    #[test]
    fn reject_ambiguous_missing_and_undated_rows() {
        let mut scan = fixture();
        assert!(matches!(scan.row_index("C"), Err(EditError::InvalidRow)));
        scan.outcomes[0].site = "B".into();
        assert!(matches!(scan.row_index("B"), Err(EditError::InvalidRow)));
        scan.undated = true;
        scan.outcomes[0].site = "A".into();
        assert!(matches!(scan.row_index("A"), Err(EditError::InvalidRow)));
    }
}
