//! Shared, read-only validation of saved scans for CLI, HTTP and MCP.

use std::{
    fs, io,
    path::{Path, PathBuf},
    sync::Mutex,
    thread,
};

use jiff::Timestamp;
use serde_json::{Value, json};
use tokio::sync::Semaphore;

use crate::{PersistedScan, persist::PERSISTED_SCAN_SCHEMA_VERSION};

// Boundaries only exist in unit test builds. The manual profile runs on one
// thread and measures the real streaming reader without collecting raw scans.
macro_rules! phase {
    ($name:literal) => {
        #[cfg(test)]
        crate::api::history_profile::begin($name);
    };
}

/// A validated scan with its original version and display timestamp.
#[derive(Debug)]
pub struct Record {
    /// Version on disk, absent for pre-versioned scans.
    pub schema_version: Option<u16>,
    /// ISO 8601 creation time, absent for undated legacy scans.
    pub started_at: Option<String>,
    /// Normalized scan with recomputed derived fields.
    pub scan: PersistedScan,
}

/// Valid records in descending creation order, with ID ascending for ties.
#[derive(Debug, Default)]
pub struct History {
    /// Each ID appears at most once because it must match the filename.
    pub records: Vec<Record>,
    /// Rejected JSON entries, including files that could not be read.
    pub skipped: usize,
}

fn invalid(reason: impl Into<String>) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, reason.into())
}

/// Read one scan while preserving its original JSON for the MCP resource.
///
/// # Errors
/// Returns an I/O or validation error for missing, unreadable or invalid scans.
pub fn read_document(dir: &Path, id: &str) -> io::Result<(Record, Value)> {
    let value = read_value(&checked_path(dir, id)?.0)?;
    let record = decode(value.clone(), id)?;
    Ok((record, value))
}

pub(crate) fn valid_id(id: &str) -> bool {
    !id.trim().is_empty() && !matches!(id, "." | "..") && !id.contains(['/', '\\', '\0'])
}

fn checked_path(dir: &Path, id: &str) -> io::Result<(PathBuf, u64)> {
    phase!("file_io");
    if !valid_id(id) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "invalid scan id",
        ));
    }
    let path = dir.join(format!("{id}.json"));
    let metadata = fs::symlink_metadata(&path)?;
    if !metadata.is_file() {
        return Err(invalid(
            "expected a regular scan file, not a link or directory",
        ));
    }
    Ok((path, metadata.len()))
}

pub(crate) fn parse_document(bytes: &[u8]) -> io::Result<Value> {
    adler_core::integrity::parse_document(bytes).map_err(|_| invalid("invalid saved scan JSON"))
}

fn read_value(path: &Path) -> io::Result<Value> {
    let bytes = fs::read(path)?;
    phase!("json_decode");
    parse_document(&bytes)
}

pub(crate) fn decode(value: Value, id: &str) -> io::Result<Record> {
    phase!("validation");
    let has_summary = value.get("summary").is_some();
    Ok(refresh(validate(value, id)?, has_summary))
}

fn refresh(mut record: Record, has_summary: bool) -> Record {
    let original = record.scan.summary;
    record.scan.refresh_derived_fields();
    record.scan.summary_mismatch = has_summary && original != record.scan.summary;
    record
}

/// Only exact bytes from our typed writer can skip the intermediate JSON
/// tree. Recheck the filename and all scalar invariants even on a match.
fn known_native(bytes: &[u8], id: &str) -> Option<Record> {
    if !bytes.starts_with(b"{\n  \"schema_version\": ") || !crate::commit::native_write(bytes) {
        return None;
    }
    let scan: PersistedScan = serde_json::from_slice(bytes).ok()?;
    if scan.schema_version != PERSISTED_SCAN_SCHEMA_VERSION
        || scan.scan_id.as_str() != id
        || scan.username.trim().is_empty()
        || scan.undated
        || scan.interrupted
    {
        return None;
    }
    let timestamp = Timestamp::from_millisecond(i64::try_from(scan.created_at_ms).ok()?).ok()?;
    Some(Record {
        schema_version: Some(scan.schema_version),
        started_at: Some(timestamp.to_string()),
        scan,
    })
}

fn read_record(path: &Path, id: &str) -> io::Result<Record> {
    let bytes = fs::read(path)?;
    phase!("json_decode");
    if let Some(record) = known_native(&bytes, id) {
        return Ok(refresh(record, true));
    }
    decode(parse_document(&bytes)?, id)
}

/// Return (recognized, native retention candidate) without opening or mutating files.
#[must_use]
pub fn classify_snapshot(id: &str, bytes: &[u8]) -> (bool, bool) {
    match inspect_snapshot(id, bytes) {
        Some((_, eligible)) => (true, eligible),
        None => (false, false),
    }
}

pub(crate) fn retention_key_bytes(id: &str, bytes: &[u8]) -> Option<(u64, crate::ScanId)> {
    let (scan, eligible) = inspect_snapshot(id, bytes)?;
    eligible.then_some((scan.created_at_ms, scan.scan_id))
}

/// Never promote an import into the retention pool by filling legacy defaults.
/// Recompute only the fields used for eligibility, without building clusters.
fn inspect_snapshot(id: &str, bytes: &[u8]) -> Option<(PersistedScan, bool)> {
    if !valid_id(id) {
        return None;
    }
    if let Some(record) = known_native(bytes, id) {
        let mut scan = record.scan;
        let eligible = complete_snapshot(&mut scan);
        return Some((scan, eligible));
    }
    let value = parse_document(bytes).ok()?;
    // Native snapshots are written after completion. Execution metadata belongs
    // to other projections, which may describe interrupted work.
    let projected = ["execution", "status", "interrupted", "cancelled"]
        .iter()
        .any(|field| value.get(field).is_some());
    let mut scan = validate(value, id).ok()?.scan;
    let eligible = !projected
        && !scan.undated
        && serde_json::from_slice::<PersistedScan>(bytes).is_ok()
        && complete_snapshot(&mut scan);
    Some((scan, eligible))
}

fn complete_snapshot(scan: &mut PersistedScan) -> bool {
    adler_core::integrity::normalize(&mut scan.outcomes, false).is_none()
        && scan.summary == crate::Summary::from_outcomes(&scan.outcomes)
        && scan.validated_execution().status == crate::ExecutionStatus::Finished
}

/// Older readers understand `other` but reject new reason variants. Only
/// restore a typed reason when both independent fields agree. In particular,
/// never reinterpret arbitrary legacy `other` text as a known reason.
fn compatibility_reason(code: &str) -> bool {
    matches!(
        code,
        "invalid_saved_outcome"
            | "unsupported_constraint"
            | "plaintext_blocked"
            | "inconclusive_evidence"
            | "invalid_input"
    )
}

pub(crate) fn encode_reason(row: &mut Value) {
    if let Some(code) = row
        .get("reason")
        .and_then(Value::as_str)
        .filter(|code| compatibility_reason(code))
    {
        let fallback = json!({"other":code});
        row["adler_reason_v1"] = row["reason"].take();
        row["reason"] = fallback;
    }
}

pub(crate) fn needs_fallback(scan: &PersistedScan) -> bool {
    scan.outcomes.iter().any(|row| {
        row.reason
            .as_ref()
            .is_some_and(|r| compatibility_reason(r.code()))
    })
}

fn decode_reason(row: &mut Value) {
    if let Some(code) = row.get("adler_reason_v1").and_then(Value::as_str)
        && compatibility_reason(code)
        && row.get("reason") == Some(&json!({"other":code}))
    {
        row["reason"] = json!(code);
    }
    if let Some(reason) = row.get_mut("reason")
        && !reason.is_null()
        && serde_json::from_value::<adler_core::UncertainReason>(reason.clone()).is_err()
    {
        *reason = json!({"unknown_historical":reason.take()});
    }
}

// Imports can carry a phase alongside projected counters. The phase is the
// only information we need from the projection. Never trust its totals.
fn imported_interruption(value: &Value) -> io::Result<bool> {
    let mut interrupted = None;
    let mut record = |flag| {
        if interrupted.replace(flag).is_some_and(|old| old != flag) {
            return Err(invalid("contradictory saved execution states"));
        }
        Ok(())
    };
    for field in ["interrupted", "cancelled"] {
        if let Some(flag) = value.get(field) {
            record(
                flag.as_bool()
                    .ok_or_else(|| invalid("invalid interruption flag"))?,
            )?;
        }
    }
    for phase in [
        value.get("status"),
        value.get("execution").and_then(|e| e.get("status")),
    ]
    .into_iter()
    .flatten()
    {
        match phase.as_str() {
            Some("interrupted" | "cancelled") => record(true)?,
            Some("finished" | "incomplete") => record(false)?,
            _ => return Err(invalid("unsupported saved execution state")),
        }
    }
    Ok(interrupted.unwrap_or_default())
}

fn validate(mut value: Value, id: &str) -> io::Result<Record> {
    let schema_version = value
        .get("schema_version")
        .map(|v| {
            v.as_u64()
                .and_then(|raw| u16::try_from(raw).ok())
                .filter(|version| (1..=PERSISTED_SCAN_SCHEMA_VERSION).contains(version))
                .ok_or_else(|| invalid(format!("unsupported scan schema version {v}")))
        })
        .transpose()?;
    if value
        .get("scan_id")
        .or_else(|| value.get("id"))
        .and_then(Value::as_str)
        != Some(id)
        || value.get("id").is_some_and(|v| v != id)
    {
        return Err(invalid("saved scan ID missing or does not match filename"));
    }

    // Early MCP exports used id / started_at and omitted derived totals.
    let legacy = schema_version.unwrap_or(1) <= 2;
    let has_started_at = value.get("started_at").is_some();
    let mut started_at = if let Some(ms) = value.get("created_at_ms") {
        let timestamp = ms
            .as_i64()
            .and_then(|v| Timestamp::from_millisecond(v).ok())
            .ok_or_else(|| invalid("invalid created_at_ms"))?;
        Some(timestamp.to_string())
    } else if legacy {
        let time = value
            .get("started_at")
            .map(|v| {
                v.as_str()
                    .and_then(|s| s.parse::<Timestamp>().ok())
                    .ok_or_else(|| invalid("invalid legacy started_at"))
            })
            .transpose()?;
        value["created_at_ms"] = json!(time.map_or(0, Timestamp::as_millisecond));
        time.map(|t| t.to_string())
    } else {
        return Err(invalid("missing created_at_ms"));
    };

    if legacy {
        value["scan_id"] = json!(id);
        let count = value["outcomes"].as_array().map_or(0, Vec::len);
        let object = value
            .as_object_mut()
            .ok_or_else(|| invalid("expected scan object"))?;
        object.entry("site_count").or_insert(json!(count));
        object.entry("elapsed_ms").or_insert(json!(0));
        object
            .entry("summary")
            .or_insert_with(|| json!(crate::Summary::from_outcomes(&[])));
    }
    if let Some(rows) = value.get_mut("outcomes").and_then(Value::as_array_mut) {
        for row in rows {
            decode_reason(row);
        }
    }
    let interrupted = imported_interruption(&value)?;
    phase!("typed_decode");
    let mut scan: PersistedScan =
        serde_json::from_value(value).map_err(|e| invalid(format!("invalid saved scan: {e}")))?;
    phase!("validation");
    scan.interrupted = interrupted;
    if scan.undated {
        if scan.created_at_ms != 0 || has_started_at {
            return Err(invalid("undated scan has an observation time"));
        }
        started_at = None;
    }
    scan.undated = started_at.is_none();
    if scan.username.trim().is_empty() {
        return Err(invalid("empty scan username"));
    }
    Ok(Record {
        schema_version,
        started_at,
        scan,
    })
}

/// Read one scan by its filename stem.
///
/// # Errors
/// Returns an I/O or validation error for missing, unreadable or invalid scans.
pub fn read_scan(dir: &Path, id: &str) -> io::Result<PersistedScan> {
    read_record(&checked_path(dir, id)?.0, id).map(|record| record.scan)
}

/// Shared eligibility policy for report timelines and private replay.
pub(crate) fn earlier(other: &PersistedScan, target: &PersistedScan) -> bool {
    if target.undated || other.undated || other.scan_id == target.scan_id {
        return false;
    }
    other.username == target.username
        && crate::persist::timeline_key(other) < crate::persist::timeline_key(target)
}

/// Build the same saved report in CLI, Web and MCP. The selected revision
/// is already pinned. Other records are context only, never replacement rows.
///
/// # Errors
/// Propagates errors enumerating history. Invalid neighbors are counted
/// separately so a caller can warn without changing report content.
pub fn saved_report(
    dir: &Path,
    scan: PersistedScan,
) -> io::Result<(adler_core::InvestigationReport, usize)> {
    let (related, skipped) = project_records(dir, |r| earlier(&r.scan, &scan).then_some(r.scan))?;
    Ok((
        crate::persist::build_investigation_report(scan, &related),
        skipped,
    ))
}

/// Compact, validated history listing entry. No outcomes or evidence are held.
#[derive(Debug)]
pub struct Listing {
    /// Execution totals using the saved scope.
    pub execution: crate::ExecutionCounts,
    /// Source record ID.
    pub id: crate::ScanId,
    /// Source format, absent for pre-versioned records.
    pub schema_version: Option<u16>,
    /// Normalized content revision.
    pub revision: String,
    /// Username in the saved record.
    pub username: String,
    /// Absent for undated legacy records.
    pub created_at_ms: Option<u64>,
    /// ISO representation for MCP clients.
    pub started_at: Option<String>,
    /// Duration in milliseconds.
    pub elapsed_ms: u64,
    /// Original requested scope size.
    pub site_count: usize,
    /// Counts from outcomes.
    pub summary: crate::Summary,
    /// Original counts differed from outcomes.
    pub summary_mismatch: bool,
}

/// Project one record per worker at a time. Preserve validation, ordering and
/// rejection count as full history. Optional filtering precedes any caller limit.
///
/// # Errors
/// Directory access and enumeration failures propagate to the caller.
pub fn read_summaries(dir: &Path, username: Option<&str>) -> io::Result<(Vec<Listing>, usize)> {
    let (mut rows, skipped) = project_records(dir, |record| {
        let scan = record.scan;
        if username.is_some_and(|name| name != scan.username) {
            return None;
        }
        phase!("execution");
        let execution = scan.validated_execution();
        phase!("revision");
        let revision = scan.revision();
        phase!("projection_and_drop");
        Some(Listing {
            execution,
            revision,
            id: scan.scan_id,
            schema_version: record.schema_version,
            username: scan.username,
            created_at_ms: (!scan.undated).then_some(scan.created_at_ms),
            started_at: record.started_at,
            elapsed_ms: scan.elapsed_ms,
            site_count: scan.site_count,
            summary: scan.summary,
            summary_mismatch: scan.summary_mismatch,
        })
    })?;
    phase!("sort_listing");
    rows.sort_unstable_by(|a, b| {
        b.created_at_ms
            .cmp(&a.created_at_ms)
            .then_with(|| a.id.as_str().cmp(b.id.as_str()))
    });
    Ok((rows, skipped))
}

/// Read candidate JSON files. A directory not created yet is empty.
///
/// # Errors
/// Directory access and enumeration failures propagate to the caller.
pub fn read_history(dir: &Path) -> io::Result<History> {
    let (mut records, skipped) = project_records(dir, Some)?;
    records.sort_unstable_by(|a, b| {
        a.scan.undated.cmp(&b.scan.undated).then_with(|| {
            crate::persist::history_key(a.scan.created_at_ms, &a.scan.scan_id).cmp(
                &crate::persist::history_key(b.scan.created_at_ms, &b.scan.scan_id),
            )
        })
    });
    Ok(History { records, skipped })
}

// Keep a normal 200-entry directory in one batch without collecting all
// filenames from an unbounded import. Contending callers do their own work
// instead of waiting for helper threads. No decoded history is cached.
const BATCH: usize = 256;
const MAX_HELPERS: usize = 3;
static HELPERS: Semaphore = Semaphore::const_new(MAX_HELPERS);

fn workers(files: usize) -> usize {
    const MIN_PER_WORKER: usize = 16;
    #[cfg(test)]
    if crate::api::history_profile::active() {
        return 1;
    }
    if files < 2 * MIN_PER_WORKER || HELPERS.available_permits() == 0 {
        return 1;
    }
    thread::available_parallelism()
        .map_or(1, usize::from)
        .min(files / MIN_PER_WORKER)
        .min(MAX_HELPERS + 1)
}

fn project_batch<T: Send>(
    dir: &Path,
    ids: &[String],
    project: &(impl Fn(Record) -> Option<T> + Sync),
) -> (Vec<T>, usize) {
    // Only one large source per request may be expanded into a JSON tree at
    // a time, including the subsequent typed decoding and projection.
    let large = Mutex::new(());
    let process = |group: &[String]| {
        let mut rows = Vec::new();
        let mut skipped = 0;
        for id in group {
            let result = checked_path(dir, id).and_then(|(path, size)| {
                let _guard = if size > 128 * 1024 {
                    let guard = large
                        .lock()
                        .unwrap_or_else(std::sync::PoisonError::into_inner);
                    // A writer may have replaced the path while we waited.
                    checked_path(dir, id)?;
                    Some(guard)
                } else {
                    None
                };
                read_record(&path, id).map(project)
            });
            match result {
                Ok(Some(row)) => rows.push(row),
                Ok(None) => {}
                Err(_) => skipped += 1,
            }
            phase!("enumeration");
        }
        (rows, skipped)
    };
    let mut rows = Vec::with_capacity(ids.len());
    let mut skipped = 0;
    for (part, rejected) in map_file_chunks(ids, process) {
        rows.extend(part);
        skipped += rejected;
    }
    (rows, skipped)
}

/// Share the same bounded pool of helper permits for projection and retention.
/// Claim small groups on demand so a delayed worker does not own a quarter
/// of the directory. Return results in input order, including I/O errors.
pub(crate) fn map_file_chunks<'a, I: Sync, T: Send>(
    files: &'a [I],
    process: impl Fn(&'a [I]) -> T + Sync,
) -> Vec<T> {
    use std::sync::atomic::{AtomicUsize, Ordering};

    // Bound the number of result buffers even for large retention imports.
    let group = files.len().div_ceil(32).max(8);
    let width = workers(files.len());
    if width == 1 {
        return vec![process(files)];
    }
    let next = AtomicUsize::new(0);
    let work = || {
        let mut parts = Vec::new();
        loop {
            let start = next.fetch_add(group, Ordering::Relaxed);
            if start >= files.len() {
                break;
            }
            parts.push((
                start,
                process(&files[start..(start + group).min(files.len())]),
            ));
        }
        parts
    };
    thread::scope(|scope| {
        let mut handles = Vec::new();
        for _ in 1..width {
            let Ok(permit) = HELPERS.try_acquire() else {
                break;
            };
            let work = &work;
            let Ok(handle) = thread::Builder::new().spawn_scoped(scope, move || {
                let _permit = permit;
                work()
            }) else {
                break;
            };
            handles.push(handle);
        }
        let mut parts = work();
        for handle in handles {
            parts.extend(
                handle
                    .join()
                    .unwrap_or_else(|panic| std::panic::resume_unwind(panic)),
            );
        }
        parts.sort_unstable_by_key(|(start, _)| *start);
        parts.into_iter().map(|(_, part)| part).collect()
    })
}

fn project_records<T: Send>(
    dir: &Path,
    project: impl Fn(Record) -> Option<T> + Sync,
) -> io::Result<(Vec<T>, usize)> {
    phase!("enumeration");
    let entries = match fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok((Vec::new(), 0)),
        Err(error) => return Err(error),
    };
    let mut ids = Vec::new();
    let mut rows = Vec::new();
    let mut skipped = 0;
    for entry in entries {
        let path = PathBuf::from(entry?.file_name());
        if path.extension().is_none_or(|ext| ext != "json") {
            continue;
        }
        let Some(id) = path.file_stem().and_then(|s| s.to_str()) else {
            skipped += 1;
            continue;
        };
        ids.push(id.to_owned());
        if ids.len() == BATCH {
            let (part, rejected) = project_batch(dir, &ids, &project);
            rows.extend(part);
            skipped += rejected;
            ids.clear();
        }
    }
    let (part, rejected) = project_batch(dir, &ids, &project);
    rows.extend(part);
    Ok((rows, skipped + rejected))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn chunked_work_returns_each_input_once_in_order() {
        for len in [0, 1, 31, 32, 33, 200, 201, 513] {
            let files: Vec<_> = (0..len).collect();
            let parts = map_file_chunks(&files, |group| {
                thread::yield_now();
                group.to_vec()
            });
            assert_eq!(parts.concat(), files);
        }
    }

    #[test]
    fn batch_preserves_order_and_counts_rejected_sources_before_filtering() {
        let root = tempfile::tempdir().unwrap();
        let dir = root.path();
        let mut names = Vec::new();
        for i in 0..BATCH + 7 {
            let id = format!("scan{i:04}");
            let mut scan = json!({
                "id":id, "username": if i % 2 == 0 { "keep" } else { "other" },
                "outcomes":[{"site":"fixture","url":"https://example.invalid",
                    "kind":"found","elapsed_ms":1}],
                "created_at_ms":i % 3,
            });
            if i % 13 == 0 {
                scan["outcomes"][0]["reason"] = json!({"future":7});
            }
            if i % 42 == 0 {
                scan["extension"] = json!("x".repeat(130 * 1024));
            }
            fs::write(dir.join(format!("{id}.json")), scan.to_string()).unwrap();
            names.push(id);
        }
        fs::write(dir.join("bad.json"), "{").unwrap();
        names.reverse();
        let (ids, skipped) = project_batch(dir, &names, &|r| Some(r.scan.scan_id));
        assert_eq!(skipped, 0);
        assert!(
            ids.iter()
                .map(crate::ScanId::as_str)
                .eq(names.iter().map(String::as_str))
        );

        let full = read_history(dir).unwrap();
        let (rows, skipped) = read_summaries(dir, Some("keep")).unwrap();
        assert_eq!(full.skipped, 1);
        assert_eq!(skipped, 1);
        assert_eq!(full.records.len(), names.len());
        assert_eq!(rows.len(), names.len().div_ceil(2));
        let expected = full.records.iter().filter(|r| r.scan.username == "keep");
        for (row, record) in rows.iter().zip(expected) {
            let single = read_scan(dir, row.id.as_str()).unwrap();
            assert_eq!(row.id, record.scan.scan_id);
            assert_eq!(row.revision, record.scan.revision());
            assert_eq!(row.revision, single.revision());
            assert_eq!(row.execution, single.execution());
        }
    }

    #[test]
    fn native_projection_rechecks_identity_contents_and_eligibility() {
        let dir = tempfile::tempdir().unwrap();
        let scan: PersistedScan = serde_json::from_value(json!({
            "schema_version":PERSISTED_SCAN_SCHEMA_VERSION, "scan_id":"local",
            "username":"fixture", "site_count":1, "created_at_ms":1,
            "summary":{"found":1,"not_found":0,"uncertain":0},
            "outcomes":[{"site":"Sample","url":"https://example.invalid",
                "kind":"found","elapsed_ms":1}], "elapsed_ms":1,
        }))
        .unwrap();
        crate::commit::publish_native(dir.path(), &scan, true).unwrap();
        let path = dir.path().join("local.json");
        let bytes = fs::read(&path).unwrap();
        let direct = read_record(&path, "local").unwrap();
        let checked = decode(parse_document(&bytes).unwrap(), "local").unwrap();
        assert_eq!(direct.started_at, checked.started_at);
        assert_eq!(direct.scan.revision(), checked.scan.revision());
        assert_eq!(classify_snapshot("local", &bytes), (true, true));
        assert!(read_record(&path, "other").is_err());
        assert_eq!(classify_snapshot("other", &bytes), (false, false));

        let original = String::from_utf8(bytes).unwrap();
        let partial = original.replace(r#""site_count": 1"#, r#""site_count": 2"#);
        fs::write(&path, &partial).unwrap();
        assert_eq!(read_record(&path, "local").unwrap().scan.site_count, 2);
        assert_eq!(
            classify_snapshot("local", partial.as_bytes()),
            (true, false)
        );

        let duplicate = original.replacen(r#""site":"#, r#""x":1,"\u0078":2,"site":"#, 1);
        fs::write(&path, &duplicate).unwrap();
        assert!(read_record(&path, "local").is_err());
        assert_eq!(
            classify_snapshot("local", duplicate.as_bytes()),
            (false, false)
        );
    }

    #[test]
    fn history_validates_ids_versions_legacy_times_and_regular_files() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let legacy = json!({
            "id":"legacy", "username":"fixture","outcomes":[],
            "started_at":"2020-01-01T01:00:00+01:00",
        });
        fs::write(root.join("legacy.json"), legacy.to_string()).unwrap();
        fs::write(root.join("legacy.json.bak"), legacy.to_string()).unwrap();
        fs::write(root.join("copy.json"), legacy.to_string()).unwrap();
        fs::write(root.join("note.json"), r#"{"note":0}"#).unwrap();
        fs::write(root.join("broken.json"), "{").unwrap();
        for (id, version) in [("future", 99), ("zero", 0), ("incomplete", 5)] {
            fs::write(
                root.join(format!("{id}.json")),
                json!({
                    "schema_version":version, "scan_id":id, "username":"fixture", "outcomes":[],
                })
                .to_string(),
            )
            .unwrap();
        }
        #[cfg(unix)]
        {
            fs::write(
                root.join("target"),
                legacy.to_string().replace("legacy", "link"),
            )
            .unwrap();
            std::os::unix::fs::symlink(root.join("target"), root.join("link.json")).unwrap();
            assert!(
                read_scan(root, "link")
                    .unwrap_err()
                    .to_string()
                    .contains("regular")
            );
        }
        let history = read_history(root).unwrap();
        assert_eq!(history.skipped, 6 + usize::from(cfg!(unix)));
        assert_eq!(history.records.len(), 1);
        assert_eq!(history.records[0].scan.created_at_ms, 1_577_836_800_000);
        assert_eq!(
            history.records[0].started_at.as_deref(),
            Some("2020-01-01T00:00:00Z")
        );
        assert!(
            read_scan(root, "future")
                .unwrap_err()
                .to_string()
                .contains("99")
        );
        assert!(
            read_scan(root, "copy")
                .unwrap_err()
                .to_string()
                .contains("filename")
        );
        assert!(read_scan(root, "../legacy").is_err());
        assert!(read_history(&root.join("legacy.json")).is_err());
        assert_eq!(
            fs::read_to_string(root.join("copy.json")).unwrap(),
            legacy.to_string()
        );
    }
}
