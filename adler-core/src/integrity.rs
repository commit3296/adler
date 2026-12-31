//! Read-time interpretation of saved verdicts. Offsets are zero-based.
mod document;
pub(crate) use document::CheckedValue;
pub use document::parse_document;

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
    /// The most recent prior scan supplied conflicting rule revisions.
    AmbiguousPrior,
}

// Keep the same diagnostic ordering as the wire prefixes ("id" < "label")
// without comparing those strings on every sort comparison.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum SiteKey<'a> {
    Id(&'a str),
    Label(&'a str),
}

fn site_key(row: &CheckOutcome) -> SiteKey<'_> {
    row.provenance.as_ref().map_or_else(
        || SiteKey::Label(row.site.trim()),
        |p| SiteKey::Id(p.site_id.trim()),
    )
}

/// Disjoint namespaces prevent collisions between historical labels and IDs.
#[must_use]
pub fn identity(row: &CheckOutcome) -> String {
    match site_key(row) {
        SiteKey::Id(id) => format!("id:{id}"),
        SiteKey::Label(label) => format!("label:{label}"),
    }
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

// Borrow the labels and URLs. Sorting by offset last keeps both the original
// order within each group and the previous diagnostic order across groups.
fn visit_groups(rows: &[CheckOutcome], watch: bool, mut visit: impl FnMut(&[usize])) {
    // Trim each borrowed label or ID once, including on immediate history reload.
    let keys: Vec<_> = rows
        .iter()
        .map(|row| (site_key(row), if watch { row.url.as_str() } else { "" }))
        .collect();
    let mut offsets: Vec<_> = (0..rows.len()).collect();
    offsets.sort_unstable_by_key(|&i| (keys[i], i));
    for group in offsets.chunk_by(|&a, &b| keys[a] == keys[b]) {
        visit(group);
    }
}

fn classify(rows: &[CheckOutcome], offsets: &[usize]) -> Option<IssueKind> {
    let first = &rows[offsets[0]];
    // Canonical IDs are opaque and case-sensitive. Trim only for grouping so
    // a padded alias cannot supply a second decision or validate its peer.
    if offsets.iter().any(|&i| {
        rows[i]
            .provenance
            .as_ref()
            .is_some_and(|p| p.site_id.trim() != p.site_id)
    }) {
        return Some(IssueKind::InvalidIdentity);
    }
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
    normalize_and_count(rows, watch).0
}

/// Report sections and execution buckets must share one classification, even
/// when projection erases the differences between contradictory inputs.
pub(crate) fn normalize_and_count(
    rows: &mut [CheckOutcome],
    watch: bool,
) -> (Option<Integrity>, usize, usize) {
    let mut audit = Integrity {
        source_rows: rows.len(),
        ..Integrity::default()
    };
    let mut received = 0;
    visit_groups(rows, watch, |offsets| {
        received += 1;
        let issue = classify(rows, offsets);
        if matches!(issue, None | Some(IssueKind::Duplicate)) {
            audit.definite_sites += usize::from(rows[offsets[0]].kind != MatchKind::Uncertain);
        }
        if let Some(kind) = issue {
            audit.issues.push(Issue {
                kind,
                offsets: offsets.to_vec(),
            });
        }
    });
    for issue in &audit.issues {
        if issue.kind == IssueKind::Duplicate {
            continue;
        }
        for &i in &issue.offsets {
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
    let completed = audit.definite_sites;
    (
        (!audit.issues.is_empty()).then_some(audit),
        received,
        completed,
    )
}

/// Count distinct sites and the subset with conclusive decisions, including
/// when handed unprojected input. Conflicting rows contribute one site only.
#[must_use]
pub fn decision_counts(rows: &[CheckOutcome]) -> (usize, usize) {
    let mut received = 0;
    let mut completed = 0;
    visit_groups(rows, false, |offsets| {
        received += 1;
        if rows[offsets[0]].kind != MatchKind::Uncertain
            && matches!(classify(rows, offsets), None | Some(IssueKind::Duplicate))
        {
            completed += 1;
        }
    });
    (received, completed)
}

/// One comparable row per site, including when handed unprojected input.
#[must_use]
pub fn decisions(rows: &[CheckOutcome]) -> BTreeMap<String, &CheckOutcome> {
    decisions_with_rules(rows, |_, _| {})
}

/// Visit all source rules before filtering conflicting decisions. A conflict
/// can still establish that the previous timeline baseline is incompatible.
#[must_use]
pub fn decisions_with_rules(
    rows: &[CheckOutcome],
    mut observe: impl FnMut(&str, &crate::provenance::RuleProvenance),
) -> BTreeMap<String, &CheckOutcome> {
    let mut result = BTreeMap::new();
    visit_groups(rows, false, |offsets| {
        let first = &rows[offsets[0]];
        let key = identity(first);
        for &offset in offsets {
            if let Some(rule) = &rows[offset].provenance {
                observe(&key, rule);
            }
        }
        if matches!(classify(rows, offsets), None | Some(IssueKind::Duplicate))
            || (offsets.len() == 1 && first.kind == MatchKind::Uncertain)
        {
            result.insert(key, first);
        }
    });
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn row(site: &str, url: &str, kind: &str) -> CheckOutcome {
        serde_json::from_value(json!({
            "site":site, "url":url, "elapsed_ms":1, "kind":kind,
        }))
        .unwrap()
    }

    #[test]
    fn grouping_preserves_namespace_watch_urls_and_diagnostic_order() {
        let mut id = row("same", "b", "found");
        id.provenance = Some(
            serde_json::from_value(json!({
                "site_id":"same", "rule_revision":"r1"
            }))
            .unwrap(),
        );
        let label = row("same", "b", "found");
        let mut rows = vec![
            label.clone(),
            id.clone(),
            row(" same ", "a", "not_found"),
            id,
            row("  ", "a", "found"),
            label,
        ];
        let watch = normalize(&mut rows.clone(), true).unwrap();
        assert_eq!(watch.definite_sites, 3);
        let offsets = |audit: Integrity| {
            audit
                .issues
                .into_iter()
                .map(|issue| (issue.kind, issue.offsets))
                .collect::<Vec<_>>()
        };
        assert_eq!(
            offsets(watch),
            vec![
                (IssueKind::Duplicate, vec![1, 3]),
                (IssueKind::InvalidIdentity, vec![4]),
                (IssueKind::Duplicate, vec![0, 5]),
            ]
        );
        assert_eq!(decision_counts(&rows), (3, 1));
        let audit = normalize(&mut rows, false).unwrap();
        assert_eq!(audit.definite_sites, 1);
        assert_eq!(
            offsets(audit),
            vec![
                (IssueKind::Duplicate, vec![1, 3]),
                (IssueKind::InvalidIdentity, vec![4]),
                (IssueKind::Conflict, vec![0, 2, 5]),
            ]
        );
        assert_eq!(decision_counts(&rows), (3, 1));
        assert_eq!(
            decisions(&rows).keys().cloned().collect::<Vec<_>>(),
            ["id:same", "label:"]
        );
    }

    #[test]
    fn padded_ids_invalidate_the_group_in_either_order() {
        let bound = |id: &str, kind: &str| {
            let mut candidate = row("same", "a", kind);
            candidate.provenance = Some(crate::provenance::RuleProvenance {
                site_id: id.into(),
                rule_revision: "A".into(),
            });
            candidate
        };
        let valid = bound("id", "not_found");
        for padding in [" id", "id ", "\tid\u{2003}"] {
            let padded = bound(padding, "found");
            assert_eq!(decision_counts(std::slice::from_ref(&padded)), (1, 0));
            for mut rows in [[valid.clone(), padded.clone()], [padded, valid.clone()]] {
                assert_eq!(decision_counts(&rows), (1, 0));
                let audit = normalize(&mut rows, false).unwrap();
                assert_eq!(
                    audit.issues,
                    [Issue {
                        kind: IssueKind::InvalidIdentity,
                        offsets: vec![0, 1]
                    }]
                );
                assert!(rows.iter().all(|r| r.kind == MatchKind::Uncertain));
                assert_eq!(decision_counts(&rows), (1, 0));
            }
        }
        let mut rows = [
            valid.clone(),
            valid,
            bound("ID", "found"),
            row("id", "b", "found"),
        ];
        assert_eq!(decision_counts(&rows), (3, 3));
        assert_eq!(
            normalize(&mut rows, false).unwrap().issues[0].kind,
            IssueKind::Duplicate
        );
    }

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
