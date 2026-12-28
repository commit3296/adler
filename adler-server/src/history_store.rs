//! Shared, read-only validation of saved scans for CLI, HTTP and MCP.

use std::{fs, io, path::Path};

use jiff::Timestamp;
use serde_json::{Value, json};

use crate::{PersistedScan, persist::PERSISTED_SCAN_SCHEMA_VERSION};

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
    let value = read_value(dir, id)?;
    let record = decode(value.clone(), id)?;
    Ok((record, value))
}

fn valid_id(id: &str) -> bool {
    !id.trim().is_empty() && !matches!(id, "." | "..") && !id.contains(['/', '\\', '\0'])
}

fn read_value(dir: &Path, id: &str) -> io::Result<Value> {
    if !valid_id(id) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "invalid scan id",
        ));
    }
    let path = dir.join(format!("{id}.json"));
    if !fs::symlink_metadata(&path)?.is_file() {
        return Err(invalid(
            "expected a regular scan file, not a link or directory",
        ));
    }
    serde_json::from_slice(&fs::read(path)?)
        .map_err(|e| invalid(format!("invalid saved scan JSON: {e}")))
}

fn decode(value: Value, id: &str) -> io::Result<Record> {
    let has_summary = value.get("summary").is_some();
    let mut record = validate(value, id)?;
    let original = record.scan.summary;
    record.scan.refresh_derived_fields();
    let actual = record.scan.summary;
    record.scan.summary_mismatch = has_summary
        && (original.found, original.not_found, original.uncertain)
            != (actual.found, actual.not_found, actual.uncertain);
    Ok(record)
}

/// Retention requires the original complete native shape as well as the
/// current read contract. Never select a legacy import by normalizing it.
pub(crate) fn retention_key(path: &Path) -> Option<(u64, crate::ScanId)> {
    let id = path.file_stem()?.to_str()?;
    if !valid_id(id) || !fs::symlink_metadata(path).ok()?.is_file() {
        return None;
    }
    let bytes = fs::read(path).ok()?;
    // Strict native deserialization also rejects duplicate fields.
    serde_json::from_slice::<PersistedScan>(&bytes).ok()?;
    let scan = validate(serde_json::from_slice(&bytes).ok()?, id)
        .ok()?
        .scan;
    Some((scan.created_at_ms, scan.scan_id))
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
    let started_at = if let Some(ms) = value.get("created_at_ms") {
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
    let mut scan: PersistedScan =
        serde_json::from_value(value).map_err(|e| invalid(format!("invalid saved scan: {e}")))?;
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
    decode(read_value(dir, id)?, id).map(|record| record.scan)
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
    let history = read_history(dir)?;
    let related: Vec<_> = history
        .records
        .into_iter()
        .map(|r| r.scan)
        .filter(|other| {
            !other.undated && other.username == scan.username && other.scan_id != scan.scan_id
        })
        .collect();
    Ok((
        crate::persist::build_investigation_report(scan, &related),
        history.skipped,
    ))
}

/// Read candidate JSON files. A directory not created yet is empty.
///
/// # Errors
/// Directory access and enumeration failures propagate to the caller.
pub fn read_history(dir: &Path) -> io::Result<History> {
    let entries = match fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(History::default()),
        Err(error) => return Err(error),
    };
    let mut history = History::default();
    for entry in entries {
        let path = entry?.path();
        if path.extension().is_none_or(|ext| ext != "json") {
            continue;
        }
        let Some(id) = path.file_stem().and_then(|s| s.to_str()) else {
            history.skipped += 1;
            continue;
        };
        match read_value(dir, id).and_then(|value| decode(value, id)) {
            Ok(record) => history.records.push(record),
            Err(_) => history.skipped += 1,
        }
    }
    history.records.sort_unstable_by(|a, b| {
        a.scan.undated.cmp(&b.scan.undated).then_with(|| {
            crate::persist::history_key(a.scan.created_at_ms, &a.scan.scan_id).cmp(
                &crate::persist::history_key(b.scan.created_at_ms, &b.scan.scan_id),
            )
        })
    });
    Ok(history)
}

#[cfg(test)]
mod tests {
    use super::*;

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
