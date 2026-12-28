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
const INTERPRETATION: &str = "saved_report_v5_points_v2_timeline_v1";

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
    let scan = history_store::decode(serde_json::from_slice(&bytes)?, id)?.scan;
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
    let report = build_investigation_report(current, &scans);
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
        let report = build_investigation_report(current, &scans);
        if digest(&serde_json::to_vec(&report)?) != self.report_sha256 {
            return Err(invalid("incomplete replay: report digest mismatch"));
        }
        Ok(report)
    }
}
