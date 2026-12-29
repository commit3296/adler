//! Private, versioned input lists for deterministic saved-report replay.
//! A manifest contains sensitive identifiers. It is neither a backup nor a signature.

use std::collections::BTreeSet;
use std::fmt::Write as _;
use std::{fs, io, path::Path};

use adler_core::InvestigationReport;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::{PersistedScan, build_investigation_report, history_store};

const POLICY: &str = "earlier_dated_same_username_then_id_v1";
const INTERPRETATION: &str = "saved_report_v6_points_v3_timeline_v3";

#[derive(Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
struct Input {
    id: String,
    revision: String,
    sha256: String,
}

#[derive(Debug, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Exclusions {
    invalid_or_unreadable: usize,
    other_username: usize,
    undated: usize,
    outside_window: usize,
}

/// Private source metadata. Write only to an explicitly chosen local file.
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    version: u16,
    interpretation: String,
    time_policy: String,
    target: Input,
    prior: Vec<Input>,
    excluded: Exclusions,
    report_sha256: String,
}

fn digest(bytes: &[u8]) -> String {
    let mut out = String::with_capacity(64);
    for byte in Sha256::digest(bytes) {
        write!(&mut out, "{byte:02x}").expect("writing to string");
    }
    out
}

fn invalid(message: &str) -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, message.to_owned())
}

fn read(dir: &Path, id: &str) -> io::Result<(Input, PersistedScan)> {
    if !history_store::valid_id(id) {
        return Err(invalid("invalid input ID"));
    }
    let path = dir.join(format!("{id}.json"));
    if !fs::symlink_metadata(&path)?.is_file() {
        return Err(invalid("expected regular history input"));
    }
    let bytes = fs::read(path)?;
    let scan = history_store::decode(history_store::parse_document(&bytes)?, id)?.scan;
    let input = Input {
        id: id.to_owned(),
        revision: scan.revision(),
        sha256: digest(&bytes),
    };
    Ok((input, scan))
}

/// Pin only eligible records, hashing the exact bytes decoded for this report.
///
/// # Errors
/// Returns an error for a missing or invalid target or an unreadable directory.
pub fn capture(dir: &Path, id: &str) -> io::Result<(InvestigationReport, Manifest)> {
    let (target, current) = read(dir, id)?;
    let mut excluded = Exclusions::default();
    let mut inputs = Vec::new();
    for entry in fs::read_dir(dir)? {
        let path = entry?.path();
        if path.extension().is_none_or(|v| v != "json") {
            continue;
        }
        let Some(key) = path.file_stem().and_then(|s| s.to_str()) else {
            excluded.invalid_or_unreadable += 1;
            continue;
        };
        if key == id {
            continue;
        }
        let Ok((input, scan)) = read(dir, key) else {
            excluded.invalid_or_unreadable += 1;
            continue;
        };
        if scan.username != current.username {
            excluded.other_username += 1;
        } else if scan.undated || current.undated {
            excluded.undated += 1;
        } else if !history_store::earlier(&scan, &current) {
            excluded.outside_window += 1;
        } else {
            inputs.push((input, scan));
        }
    }
    inputs.sort_unstable_by(|a, b| a.0.id.cmp(&b.0.id));
    let (prior, scans): (Vec<_>, Vec<_>) = inputs.into_iter().unzip();
    let mut report = build_investigation_report(current, &scans);
    report.history_directory_skipped = std::num::NonZeroUsize::new(excluded.invalid_or_unreadable);
    let manifest = Manifest {
        version: 1,
        interpretation: INTERPRETATION.into(),
        time_policy: POLICY.into(),
        target,
        prior,
        excluded,
        report_sha256: digest(&serde_json::to_vec(&report)?),
    };
    Ok((report, manifest))
}

fn verified(dir: &Path, input: &Input) -> io::Result<PersistedScan> {
    let (actual, scan) = read(dir, &input.id).map_err(|_| {
        invalid(&format!(
            "incomplete replay: missing or unreadable input {:?}",
            input.id
        ))
    })?;
    if &actual != input {
        return Err(invalid(&format!(
            "incomplete replay: changed input {:?}",
            input.id
        )));
    }
    Ok(scan)
}

impl Manifest {
    /// Number of invalid or unreadable neighboring records during capture.
    #[must_use]
    pub const fn skipped(&self) -> usize {
        self.excluded.invalid_or_unreadable
    }

    /// Rebuild the report without consulting any unlisted file.
    ///
    /// # Errors
    /// Refuses unsupported manifests, changed inputs and nonidentical results.
    pub fn replay(&self, dir: &Path) -> io::Result<InvestigationReport> {
        if self.version != 1 || self.interpretation != INTERPRETATION || self.time_policy != POLICY
        {
            return Err(invalid(
                "incomplete replay: unsupported manifest or interpretation",
            ));
        }
        let current = verified(dir, &self.target)?;
        let mut seen = BTreeSet::from([self.target.id.as_str()]);
        let mut scans = Vec::new();
        for input in &self.prior {
            let scan = verified(dir, input)?;
            if !seen.insert(input.id.as_str()) || !history_store::earlier(&scan, &current) {
                return Err(invalid("incomplete replay: duplicate or ineligible input"));
            }
            scans.push(scan);
        }
        let mut report = build_investigation_report(current, &scans);
        report.history_directory_skipped = std::num::NonZeroUsize::new(self.skipped());
        if digest(&serde_json::to_vec(&report)?) != self.report_sha256 {
            return Err(invalid("incomplete replay: report digest mismatch"));
        }
        Ok(report)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ORIGINAL: &str = r#"{"scan_id":"case","username":"fixture","created_at_ms":123,"extra":{"kept":true},"outcomes":[{"site":"Example","url":"https://example.invalid/fixture","kind":"found","elapsed_ms":1}]}"#;

    #[test]
    fn directory_skips_are_private_and_frozen_at_capture() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let path = root.join("case.json");
        fs::write(&path, ORIGINAL).unwrap();
        let scan = history_store::read_scan(root, "case").unwrap();
        let (clean, _) = history_store::saved_report(root, scan.clone()).unwrap();
        assert!(
            serde_json::to_value(&clean)
                .unwrap()
                .get("history_directory_skipped")
                .is_none()
        );
        let redacted = |report: &InvestigationReport| {
            serde_json::to_value(crate::RedactedReport::from(report)).unwrap()
        };
        for count in 1..=2 {
            let name = format!("private{count}.json");
            fs::write(root.join(&name), "{").unwrap();
            let (report, skips) = history_store::saved_report(root, scan.clone()).unwrap();
            assert_eq!(skips, count);
            assert_eq!(report.revision, clean.revision);
            assert_eq!(redacted(&report), redacted(&clean));
            assert_eq!(
                serde_json::to_value(&report).unwrap()["history_directory_skipped"],
                count
            );
            assert!(!serde_json::to_string(&report).unwrap().contains(&name));
            let (captured, mut manifest) = capture(root, "case").unwrap();
            assert_eq!(captured, report);
            fs::remove_file(root.join(&name)).unwrap();
            assert_eq!(manifest.replay(root).unwrap(), report);
            manifest.excluded.invalid_or_unreadable = 0;
            assert!(manifest.replay(root).is_err());
            fs::write(root.join(name), "{").unwrap();
        }
        let missing = root.join("gone");
        assert!(
            history_store::read_history(&missing)
                .unwrap()
                .records
                .is_empty()
        );
        assert!(history_store::saved_report(&missing, scan.clone()).is_err());
        assert!(history_store::saved_report(&path, scan).is_err());
        assert_eq!(fs::read_to_string(path).unwrap(), ORIGINAL);
    }

    #[test]
    fn ambiguous_documents_cannot_supply_targets_neighbors_or_exact_replays() {
        let dir = tempfile::tempdir().unwrap();
        let root = dir.path();
        let path = root.join("case.json");
        fs::write(&path, ORIGINAL).unwrap();
        fs::write(
            root.join("next.json"),
            ORIGINAL.replace("case", "next").replace("123", "456"),
        )
        .unwrap();
        let (_, manifest) = capture(root, "case").unwrap();
        manifest.replay(root).unwrap();
        let (_, later) = capture(root, "next").unwrap();
        assert_eq!(later.prior.len(), 1);
        let (_, original) = history_store::read_document(root, "case").unwrap();
        assert_eq!(original["extra"]["kept"], true);

        for fields in [
            r#""kind":"not_found","kind":"found""#,
            r#""kind":"found","kind":"not_found""#,
            r#""kind":"found","provenance":null,"provenance":null"#,
            r#""kind":"uncertain","reason":{"other":"a","other":"b"}"#,
            r#""kind":"found","extension":{"sensitive":0,"sensitive":1}"#,
        ] {
            let text = ORIGINAL.replace(r#""kind":"found""#, fields);
            fs::write(&path, &text).unwrap();
            let err = history_store::read_document(root, "case").unwrap_err();
            assert_eq!(err.kind(), io::ErrorKind::InvalidData);
            assert!(!err.to_string().contains("sensitive"));
            assert!(history_store::read_scan(root, "case").is_err());
            assert_eq!(
                history_store::classify_snapshot("case", text.as_bytes()),
                (false, false)
            );
            assert!(capture(root, "case").is_err());
            assert!(manifest.replay(root).is_err());
            assert!(later.replay(root).is_err());
            let (_, clean) = capture(root, "next").unwrap();
            assert_eq!(clean.skipped(), 1);
            assert_eq!(clean.prior, Vec::<Input>::new());
            assert_eq!(history_store::read_history(root).unwrap().skipped, 1);
            assert_eq!(fs::read_to_string(&path).unwrap(), text);
        }
    }

    #[test]
    fn repeated_scan_ids_and_manifest_fields_are_rejected() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("case.json");
        fs::write(&path, ORIGINAL).unwrap();
        let (_, manifest) = capture(dir.path(), "case").unwrap();
        let manifest = serde_json::to_string(&manifest).unwrap();
        for duplicate in [
            r#""id":"other","id":"case""#,
            r#""id":"case","\u0069d":"other""#,
        ] {
            let text = manifest.replace(r#""id":"case""#, duplicate);
            assert!(serde_json::from_str::<Manifest>(&text).is_err());
        }
        for duplicate in [
            r#""scan_id":"other","scan_id":"case""#,
            r#""scan_id":"case","scan_\u0069d":"other""#,
        ] {
            let text = ORIGINAL.replace(r#""scan_id":"case""#, duplicate);
            fs::write(&path, text).unwrap();
            assert!(history_store::read_scan(dir.path(), "case").is_err());
        }
    }
}
