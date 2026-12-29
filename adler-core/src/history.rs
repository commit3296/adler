//! History-derived confidence signals shared by persisted read surfaces.

use std::collections::BTreeMap;

use crate::{CheckOutcome, MatchKind, ProfileEvidenceKind};

/// Borrowed scan metadata needed to compare one scan against prior scans.
#[derive(Debug, Clone, Copy)]
pub struct HistoricalScanRef<'a> {
    /// Stable scan identifier.
    pub scan_id: &'a str,
    /// Username this scan observed.
    pub username: &'a str,
    /// Scan start timestamp in Unix epoch milliseconds.
    pub created_at_ms: u64,
    /// Per-site outcomes in this scan.
    pub outcomes: &'a [CheckOutcome],
}

/// Count previous stable Found observations per current Found site.
///
/// A site is stable while previous scans for the same username keep returning
/// Found with the same normalized profile evidence signature. Scans that did
/// not mention the site are ignored; explicit non-Found outcomes and evidence
/// changes break the consecutive window.
#[must_use]
pub fn historical_consistency_counts<'a>(
    current: HistoricalScanRef<'a>,
    related_scans: impl IntoIterator<Item = HistoricalScanRef<'a>>,
) -> BTreeMap<String, usize> {
    let prior_scans = distinct_prior_scans(current, related_scans);
    // The public overlay is keyed by display label. If it identifies multiple
    // outcomes, even a correct per-ID count would leak to the other rows.
    let mut labels = BTreeMap::new();
    for row in current.outcomes {
        labels
            .entry(&row.site)
            .and_modify(|unique| *unique = false)
            .or_insert(true);
    }

    current
        .outcomes
        .iter()
        .filter(|outcome| outcome.kind == MatchKind::Found && labels[&outcome.site])
        .filter_map(|outcome| {
            let count = stable_found_history_count(outcome, current.username, &prior_scans);
            (count >= 2).then(|| (outcome.site.clone(), count))
        })
        .collect()
}

/// Newest eligible observation per ID for both outcome and cluster confidence.
pub(crate) fn distinct_prior_scans<'a>(
    current: HistoricalScanRef<'a>,
    related_scans: impl IntoIterator<Item = HistoricalScanRef<'a>>,
) -> Vec<HistoricalScanRef<'a>> {
    let mut prior_scans: Vec<_> = related_scans
        .into_iter()
        .filter(|scan| scan.username == current.username)
        .filter(|scan| scan.scan_id != current.scan_id)
        .filter(|scan| scan_is_before(*scan, current))
        .collect();
    prior_scans.sort_by(|left, right| {
        right
            .created_at_ms
            .cmp(&left.created_at_ms)
            .then_with(|| right.scan_id.cmp(left.scan_id))
    });

    let mut seen = std::collections::BTreeSet::new();
    prior_scans.retain(|scan| seen.insert(scan.scan_id));
    prior_scans
}

fn scan_is_before(left: HistoricalScanRef<'_>, right: HistoricalScanRef<'_>) -> bool {
    (left.created_at_ms, left.scan_id) < (right.created_at_ms, right.scan_id)
}

fn stable_found_history_count(
    current: &CheckOutcome,
    username: &str,
    prior_scans: &[HistoricalScanRef<'_>],
) -> usize {
    let current_signature = current.profile_facts_for(username);
    if current_signature.is_empty() {
        return 0;
    }
    let mut seen = std::collections::BTreeSet::new();
    seen.extend(current.confidence.observation_id.as_deref());
    let mut count = 0;

    for scan in prior_scans {
        let Ok(previous) = comparable_prior(scan.outcomes, current) else {
            break;
        };
        let Some(previous) = previous else {
            continue;
        };

        if previous.profile_facts_for(username) != current_signature {
            break;
        }

        if previous
            .confidence
            .observation_id
            .as_deref()
            .is_some_and(|id| !seen.insert(id))
        {
            continue;
        }
        count += 1;
    }

    count
}

/// A gap can be skipped. An ambiguous or incompatible observation stops support.
pub(crate) fn comparable_prior<'a>(
    rows: &'a [CheckOutcome],
    current: &CheckOutcome,
) -> Result<Option<&'a CheckOutcome>, ()> {
    let mut matches = rows
        .iter()
        .filter(|row| match (&row.provenance, &current.provenance) {
            (Some(a), Some(b)) => a.site_id.trim() == b.site_id.trim(),
            _ => row.site == current.site,
        });
    let Some(previous) = matches.next() else {
        return Ok(None);
    };
    if matches.next().is_some()
        || previous.provenance != current.provenance
        || !previous.kind.is_found()
        || previous.reason.is_some()
    {
        return Err(());
    }
    Ok(Some(previous))
}

pub(crate) fn profile_evidence_signature(
    outcome: &CheckOutcome,
) -> std::collections::HashSet<(ProfileEvidenceKind, Option<String>, String)> {
    // The cluster path has no explicit username context.
    outcome.profile_facts_for("")
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;

    use super::*;
    use crate::{CheckOutcome, ConfidenceScore, ProfileEvidence};

    fn scan<'a>(
        scan_id: &'a str,
        created_at_ms: u64,
        outcomes: &'a [CheckOutcome],
    ) -> HistoricalScanRef<'a> {
        HistoricalScanRef {
            scan_id,
            username: "alice",
            created_at_ms,
            outcomes,
        }
    }

    fn outcome(site: &str, kind: MatchKind) -> CheckOutcome {
        CheckOutcome {
            provenance: None,
            site: site.to_owned(),
            url: format!("https://{site}.example/alice"),
            kind,
            reason: None,
            elapsed_ms: 10,
            enrichment: BTreeMap::new(),
            evidence: Vec::new(),
            profile_evidence: Vec::new(),
            confidence: ConfidenceScore::default(),
            transport: None,
            escalations: 0,
        }
    }

    #[test]
    fn empty_profiles_and_replayed_observations_do_not_establish_consistency() {
        let mut row = found_with_website("Example", "https://example.invalid", None);
        row.confidence.observation_id = Some("source".into());
        for rows in [[outcome("Example", MatchKind::Found)], [row]] {
            let counts = historical_consistency_counts(
                scan("a", 3, &rows),
                [scan("b", 2, &rows), scan("c", 1, &rows)],
            );
            assert!(counts.is_empty());
        }
    }

    #[test]
    fn repeated_ids_are_not_independent_observations() {
        let outcomes = [found_with_website(
            "Example",
            "https://example.invalid",
            None,
        )];
        let current = scan("current", 4, &outcomes);
        let previous = scan("previous", 3, &outcomes);
        let copy = scan("previous", 1, &outcomes);
        assert!(historical_consistency_counts(current, [previous, copy]).is_empty());
        let other = scan("other", 2, &outcomes);
        assert_eq!(
            historical_consistency_counts(current, [previous, other, copy])["Example"],
            2
        );
    }

    fn found_with_website(site: &str, value: &str, observed_at_ms: Option<u64>) -> CheckOutcome {
        let mut outcome = outcome(site, MatchKind::Found);
        outcome
            .profile_evidence
            .push(ProfileEvidence::from_enrichment_with_source(
                site,
                &outcome.url,
                "website",
                value,
                observed_at_ms,
                None,
            ));
        outcome
    }

    #[test]
    fn history_never_pools_different_rule_revisions_or_site_ids() {
        let mut row = found_with_website("Example", "https://example.invalid/", None);
        row.provenance = Some(crate::provenance::RuleProvenance {
            site_id: "one".into(),
            rule_revision: "v1".into(),
        });
        let current = [row.clone()];
        let mut other = row.clone();
        other.provenance.as_mut().unwrap().site_id = "other".into();
        let ambiguous = [row.clone(), other];
        let counts = historical_consistency_counts(
            scan("current", 30, &ambiguous),
            [scan("previous", 20, &current), scan("older", 10, &current)],
        );
        assert!(counts.is_empty());
        for candidate in [None, Some(("two", "v1")), Some(("one", "v2"))] {
            row.provenance = candidate.map(|(id, rev)| crate::provenance::RuleProvenance {
                site_id: id.into(),
                rule_revision: rev.into(),
            });
            let previous = std::slice::from_ref(&row);
            let counts = historical_consistency_counts(
                scan("current", 30, &current),
                [scan("previous", 20, previous), scan("older", 10, previous)],
            );
            assert!(counts.is_empty());
        }
    }

    #[test]
    fn two_prior_stable_found_observations_count() {
        let current = [found_with_website("GitHub", "https://alice.dev", Some(3))];
        let previous = [found_with_website("GitHub", "https://alice.dev", Some(2))];
        let older = [found_with_website("GitHub", "https://alice.dev", Some(1))];

        let counts = historical_consistency_counts(
            scan("current", 30, &current),
            [scan("previous", 20, &previous), scan("older", 10, &older)],
        );

        assert_eq!(counts.get("GitHub"), Some(&2));
    }

    #[test]
    fn one_prior_found_is_below_threshold() {
        let current = [found_with_website("GitHub", "https://alice.dev", None)];
        let previous = [found_with_website("GitHub", "https://alice.dev", None)];

        let counts = historical_consistency_counts(
            scan("current", 20, &current),
            [scan("previous", 10, &previous)],
        );

        assert!(counts.is_empty());
    }

    #[test]
    fn non_found_interrupts_history_window() {
        let current = [found_with_website("GitHub", "https://alice.dev", None)];
        let previous = [outcome("GitHub", MatchKind::NotFound)];
        let older = [found_with_website("GitHub", "https://alice.dev", None)];
        let oldest = [found_with_website("GitHub", "https://alice.dev", None)];

        let counts = historical_consistency_counts(
            scan("current", 40, &current),
            [
                scan("previous", 30, &previous),
                scan("older", 20, &older),
                scan("oldest", 10, &oldest),
            ],
        );

        assert!(counts.is_empty());
    }

    #[test]
    fn missing_filtered_scan_is_ignored() {
        let current = [found_with_website("GitHub", "https://alice.dev", None)];
        let missing = [found_with_website("GitLab", "https://alice.dev", None)];
        let older = [found_with_website("GitHub", "https://alice.dev", None)];
        let oldest = [found_with_website("GitHub", "https://alice.dev", None)];

        let counts = historical_consistency_counts(
            scan("current", 40, &current),
            [
                scan("missing", 30, &missing),
                scan("older", 20, &older),
                scan("oldest", 10, &oldest),
            ],
        );

        assert_eq!(counts.get("GitHub"), Some(&2));
    }

    #[test]
    fn profile_evidence_change_breaks_history_window() {
        let current = [found_with_website("GitHub", "https://alice.dev", None)];
        let previous = [found_with_website("GitHub", "https://other.example", None)];
        let older = [found_with_website("GitHub", "https://alice.dev", None)];
        let oldest = [found_with_website("GitHub", "https://alice.dev", None)];

        let counts = historical_consistency_counts(
            scan("current", 40, &current),
            [
                scan("previous", 30, &previous),
                scan("older", 20, &older),
                scan("oldest", 10, &oldest),
            ],
        );

        assert!(counts.is_empty());
    }
}
