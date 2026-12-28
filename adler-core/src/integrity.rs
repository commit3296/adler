//! Read-time interpretation of saved verdicts. Offsets are zero-based.
use crate::{CheckOutcome, MatchKind, UncertainReason};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

/// Diagnostics on private projections only. Original rows stay on disk.
#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Integrity {
    /// Total source rows including duplicates.
    pub source_rows: usize,
    /// Distinct, conclusive site decisions.
    pub definite_sites: usize,
    /// Groups requiring review.
    pub issues: Vec<Issue>,
}

/// A decision and the source offsets that informed it.
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub struct Issue {
    /// Reason the source needs review.
    pub kind: IssueKind,
    /// Indices in the source outcomes array.
    pub offsets: Vec<usize>,
}

/// Issues never confer additional evidence.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum IssueKind {
    /// Exact copies count once.
    Duplicate,
    /// Nonidentical observations of a single site.
    Conflict,
    /// No usable site identity.
    InvalidIdentity,
    /// Missing, unsupported or contradictory reason.
    InvalidReason,
    /// A previous rule cannot corroborate this one.
    RuleChanged,
}

/// Disjoint namespaces prevent collisions between historical labels and IDs.
#[must_use]
pub fn identity(row: &CheckOutcome) -> String {
    row.provenance.as_ref().map_or_else(
        || format!("label:{}", row.site.trim()),
        |p| format!("id:{}", p.site_id),
    )
}

fn problem(row: &CheckOutcome) -> Option<IssueKind> {
    if row.site.trim().is_empty()
        || row
            .provenance
            .as_ref()
            .is_some_and(|p| p.site_id.trim().is_empty() || p.rule_revision.trim().is_empty())
    {
        Some(IssueKind::InvalidIdentity)
    } else if (row.kind == MatchKind::Uncertain) != row.reason.is_some()
        || matches!(
            row.reason,
            Some(UncertainReason::InvalidSavedOutcome | UncertainReason::UnknownHistorical(_))
        )
    {
        Some(IssueKind::InvalidReason)
    } else {
        None
    }
}

fn groups(rows: &[CheckOutcome], watch: bool) -> BTreeMap<(String, &str), Vec<usize>> {
    let mut by_site = BTreeMap::new();
    for (i, row) in rows.iter().enumerate() {
        let url = if watch { row.url.as_str() } else { "" };
        by_site
            .entry((identity(row), url))
            .or_insert_with(Vec::new)
            .push(i);
    }
    by_site
}

fn classify(rows: &[CheckOutcome], offsets: &[usize]) -> Option<IssueKind> {
    let first = &rows[offsets[0]];
    if offsets.len() > 1 {
        let Ok(original) = serde_json::to_value(first) else {
            return Some(IssueKind::Conflict);
        };
        if offsets[1..]
            .iter()
            .any(|&i| serde_json::to_value(&rows[i]).as_ref().ok() != Some(&original))
        {
            return Some(IssueKind::Conflict);
        }
    }
    problem(first).or_else(|| (offsets.len() > 1).then_some(IssueKind::Duplicate))
}

/// Normalize a private working copy before deriving scores or summaries.
/// Watch snapshots can contain multiple profile URLs for a site.
#[must_use]
pub fn normalize(rows: &mut [CheckOutcome], watch: bool) -> Option<Integrity> {
    let mut audit = Integrity {
        source_rows: rows.len(),
        ..Integrity::default()
    };
    let groups: Vec<_> = groups(rows, watch).into_values().collect();
    for offsets in groups {
        let issue = classify(rows, &offsets);
        if matches!(issue, None | Some(IssueKind::Duplicate)) {
            audit.definite_sites += usize::from(rows[offsets[0]].kind != MatchKind::Uncertain);
        } else {
            for &i in &offsets {
                let row = &mut rows[i];
                row.kind = MatchKind::Uncertain;
                if !matches!(row.reason, Some(UncertainReason::UnknownHistorical(_))) {
                    row.reason = Some(UncertainReason::InvalidSavedOutcome);
                }
                row.enrichment.clear();
                row.evidence.clear();
                row.profile_evidence.clear();
                row.confidence = crate::ConfidenceScore::default();
            }
        }
        if let Some(kind) = issue {
            audit.issues.push(Issue { kind, offsets });
        }
    }
    (!audit.issues.is_empty()).then_some(audit)
}

/// One comparable row per site, including when handed unprojected input.
#[must_use]
pub fn decisions(rows: &[CheckOutcome]) -> BTreeMap<String, &CheckOutcome> {
    groups(rows, false)
        .into_iter()
        .filter_map(|((key, _), offsets)| {
            (matches!(classify(rows, &offsets), None | Some(IssueKind::Duplicate))
                || (offsets.len() == 1 && rows[offsets[0]].kind == MatchKind::Uncertain))
                .then(|| (key, &rows[offsets[0]]))
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn unknown_values_survive_as_private_diagnostics_without_a_decision() {
        let payload = json!({"future": ["privateMarker", 42]});
        for kind in ["not_found", "found", "uncertain"] {
            let mut row: CheckOutcome = serde_json::from_value(json!({
                "site": "Fixture", "url": "https://example.invalid/",
                "elapsed_ms": 0, "kind": kind,
                "reason": {"unknown_historical": payload}
            }))
            .unwrap();
            let integrity = normalize(std::slice::from_mut(&mut row), false).unwrap();
            assert_eq!(integrity.definite_sites, 0);
            assert_eq!(integrity.issues[0].kind, IssueKind::InvalidReason);
            assert_eq!(row.kind, MatchKind::Uncertain);
            let reason = row.reason.as_ref().unwrap();
            assert_eq!(serde_json::json!(reason)["unknown_historical"], payload);
            assert!(!reason.to_string().contains("privateMarker"));
        }
    }
}
