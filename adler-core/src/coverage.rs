//! Offline accounting for an already filtered registry. Never render rule details.
use std::collections::HashMap;

use serde::Serialize;

use crate::{
    Site, SiteFilter,
    provenance::{Ledger, Source},
};

/// Catalog selected before applying site filters.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum CoverageCatalog {
    /// Embedded base registry.
    Base,
    /// Embedded base with the supplementary registry merged.
    Combined,
    /// An externally provided registry without trusted lineage.
    Custom,
}

/// Static explanation of a selection. These states carry no profile verdict.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum CoverageState {
    /// No enabled entries matched the non-rank filters.
    Empty,
    /// The rank cutoff removed every otherwise matching entry.
    RankEmpty,
    /// Entries matched, but all are statically blocked.
    AllBlocked,
    /// Both blocked and potentially eligible entries remain.
    Partial,
    /// Every listed entry passed static checks. Input checks still apply.
    Unblocked,
}

/// Schema 2. All counts describe one current catalog view, never a saved scan.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct CoveragePreview {
    /// Same aggregate keys as schema 1, with the version of this projection.
    #[serde(flatten)]
    pub counts: Coverage,
    /// State after applying all requested filters.
    pub state: CoverageState,
    /// Requested inclusive rank cutoff, or null when omitted.
    pub top: Option<u32>,
    /// Matching enabled sites with a rank, before the cutoff.
    pub ranked: usize,
    /// Matching enabled sites without a rank, before the cutoff.
    pub unranked: usize,
    /// Ranked sites excluded by the cutoff. Excludes unranked entries.
    pub above_top: usize,
}

impl CoveragePreview {
    /// Apply exactly the scan selection policy within the supplied startup view.
    /// This needs neither a username nor any network or storage client.
    ///
    /// # Errors
    /// Returns an error if bundled provenance cannot be decoded.
    pub fn for_filter(
        sites: &[Site],
        filter: &SiteFilter,
        catalog: CoverageCatalog,
    ) -> serde_json::Result<Self> {
        let mut matches = filter.before_rank(sites);
        let ranked = matches
            .iter()
            .filter(|site| site.popularity.is_some())
            .count();
        let unranked = matches.len() - ranked;
        filter.apply_rank(&mut matches);
        let mut counts = Coverage::for_selection(&matches, catalog)?;
        counts.schema_version = 2;
        let state = if ranked + unranked == 0 {
            CoverageState::Empty
        } else if counts.listed == 0 {
            CoverageState::RankEmpty
        } else if counts.eligible_ceiling == 0 {
            CoverageState::AllBlocked
        } else if counts.policy_blocked > 0 {
            CoverageState::Partial
        } else {
            CoverageState::Unblocked
        };
        Ok(Self {
            counts,
            state,
            top: filter.top,
            ranked,
            unranked,
            above_top: if filter.top.is_some() {
                ranked - counts.listed
            } else {
                0
            },
        })
    }
}

/// Aggregate preflight data only. No identifiers, examples or outcome details.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct Coverage {
    /// Version of this aggregate projection.
    pub schema_version: u8,
    /// Catalog used for the selection.
    pub catalog: CoverageCatalog,
    /// `bundled` for bound rules, `unknown` for custom or unbound selections.
    pub lineage: &'static str,
    /// Enabled sites after all current filters.
    pub listed: usize,
    /// Blocked plaintext destinations, excluding allowed loopback fixtures.
    pub plaintext_blocked: usize,
    /// Rules with constraints unsupported by the current runtime.
    pub unsupported_constraints: usize,
    /// Sites blocked for both reasons.
    pub overlap: usize,
    /// Distinct sites blocked by at least one of the above reasons.
    pub policy_blocked: usize,
    /// Upper bound before input-specific checks or any requests.
    pub eligible_ceiling: usize,
    /// Sites without a bound ledger entry documenting their upstream.
    pub unknown_upstream: usize,
    /// Sites with no tags or only source tags.
    pub without_non_source_tag: usize,
    /// Sites lacking a dated validation record for this revision.
    /// Presence alone does not establish freshness.
    pub unknown_validation: usize,
}

impl Coverage {
    /// Count the enabled selection without introducing a username or opening a client.
    /// A custom registry never borrows a bundled attribution, even on a name match.
    ///
    /// # Errors
    /// Returns an error if a requested bundled ledger cannot be decoded.
    pub fn for_selection(sites: &[Site], catalog: CoverageCatalog) -> serde_json::Result<Self> {
        let sources: &[Source] = match catalog {
            CoverageCatalog::Base => &[Source::Base],
            CoverageCatalog::Combined => &[Source::Base, Source::WhatsMyName],
            CoverageCatalog::Custom => &[],
        };
        let mut metadata = HashMap::new();
        for source in sources {
            for row in Ledger::bundled(*source)?.rows {
                metadata.insert(row.id.clone(), row);
            }
        }
        let mut counts = Self {
            schema_version: 1,
            catalog,
            lineage: if sources.is_empty() {
                "unknown"
            } else {
                "bundled"
            },
            listed: 0,
            plaintext_blocked: 0,
            unsupported_constraints: 0,
            overlap: 0,
            policy_blocked: 0,
            eligible_ceiling: 0,
            unknown_upstream: 0,
            without_non_source_tag: 0,
            unknown_validation: 0,
        };
        for site in sites.iter().filter(|site| !site.disabled) {
            counts.listed += 1;
            let template = site.url.as_str();
            let plaintext = template.starts_with("http://") && !site.allows_transport(template);
            let unsupported = site.invalid_constraint();
            counts.plaintext_blocked += usize::from(plaintext);
            counts.unsupported_constraints += usize::from(unsupported);
            counts.overlap += usize::from(plaintext && unsupported);
            counts.policy_blocked += usize::from(plaintext || unsupported);
            counts.without_non_source_tag +=
                usize::from(site.tags.iter().all(|tag| tag.starts_with("source:")));
            let entry = site.rule_provenance().and_then(|binding| {
                metadata
                    .get(&binding.site_id)
                    .filter(|row| row.rule_revision == binding.rule_revision)
            });
            if entry.is_none() {
                counts.lineage = "unknown";
            }
            counts.unknown_upstream += usize::from(entry.is_none_or(|row| row.upstream.is_none()));
            counts.unknown_validation += usize::from(entry.is_none_or(|row| {
                row.validation
                    .as_ref()
                    .is_none_or(|claim| claim.rule_revision != row.rule_revision)
            }));
        }
        counts.eligible_ceiling = counts.listed - counts.policy_blocked;
        Ok(counts)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Registry;

    fn sample() -> Registry {
        Registry::from_json_str(r#"{"sites":[
            {"name":"A","url":"https://a.invalid/{username}","tags":["demo"],"popularity":5,"signals":[{"kind":"status_found","codes":[200]}]},
            {"name":"B","url":"http://b.invalid/{username}","tags":["demo"],"popularity":8,"regex_check":"[","signals":[{"kind":"status_found","codes":[200]}]},
            {"name":"C","url":"https://c.invalid/{username}","tags":["demo"],"signals":[{"kind":"status_found","codes":[200]}]},
            {"name":"D","url":"https://d.invalid/{username}","tags":["nsfw"],"popularity":1,"signals":[{"kind":"status_found","codes":[200]}]},
            {"name":"E","url":"https://e.invalid/{username}","disabled":true,"disabled_reason":"fixture","popularity":2,"signals":[{"kind":"status_found","codes":[200]}]}
        ]}"#).unwrap()
    }

    #[test]
    fn rank_partition_excludes_parked_and_hidden_sites() {
        let catalog = sample();
        for (only, top, expected, ranked, unranked, above_top, listed) in [
            ("", None, CoverageState::Partial, 2, 1, 0, 3),
            ("", Some(0), CoverageState::RankEmpty, 2, 1, 2, 0),
            ("", Some(5), CoverageState::Unblocked, 2, 1, 1, 1),
            ("", Some(8), CoverageState::Partial, 2, 1, 0, 2),
            ("B", Some(8), CoverageState::AllBlocked, 1, 0, 0, 1),
            ("C", Some(u32::MAX), CoverageState::RankEmpty, 0, 1, 0, 0),
            ("E", Some(8), CoverageState::Empty, 0, 0, 0, 0),
            ("D", None, CoverageState::Empty, 0, 0, 0, 0),
        ] {
            let filter = SiteFilter {
                include: vec![only.into()],
                top,
                ..SiteFilter::default()
            };
            let view =
                CoveragePreview::for_filter(catalog.sites(), &filter, CoverageCatalog::Custom)
                    .unwrap();
            assert_eq!(view.state, expected);
            assert_eq!(
                (
                    view.ranked,
                    view.unranked,
                    view.above_top,
                    view.counts.listed
                ),
                (ranked, unranked, above_top, listed)
            );
            let legacy =
                Coverage::for_selection(&catalog.filter_with(&filter), CoverageCatalog::Custom)
                    .unwrap();
            assert_eq!(legacy.schema_version, 1);
            assert_eq!(
                view.counts,
                Coverage {
                    schema_version: 2,
                    ..legacy
                }
            );
            assert_eq!(view.counts.lineage, "unknown");
            let json = serde_json::to_value(view).unwrap();
            assert_eq!(json["schema_version"], 2);
            assert_eq!(json["top"], serde_json::json!(top));
            assert_eq!(json.as_object().unwrap().len(), 17);
            assert_eq!(view.counts.overlap, view.counts.policy_blocked);
        }
    }

    #[test]
    fn rank_counts_are_relative_to_startup_and_all_non_rank_filters() {
        let registry = sample();
        let startup = registry.filter_with(&SiteFilter {
            include_nsfw: true,
            top: Some(5),
            ..SiteFilter::default()
        });
        let filter = SiteFilter {
            tags: vec!["NSFW".into(), "Demo".into()],
            exclude: vec!["a".into()],
            top: Some(1),
            ..SiteFilter::default()
        };
        let view = CoveragePreview::for_filter(&startup, &filter, CoverageCatalog::Custom).unwrap();
        assert_eq!(
            (
                view.ranked,
                view.unranked,
                view.above_top,
                view.counts.listed
            ),
            (1, 0, 0, 1)
        );
        assert_eq!(view.state, CoverageState::Unblocked);
    }

    #[test]
    fn an_edited_bundled_rule_cannot_inherit_trusted_attribution() {
        let registry = Registry::default_embedded().unwrap();
        let mut row = registry
            .sites()
            .iter()
            .find(|s| !s.disabled && s.tags.iter().any(|t| t.starts_with("source:")))
            .unwrap()
            .clone();
        let summarize = |site: &Site, catalog| {
            Coverage::for_selection(std::slice::from_ref(site), catalog).unwrap()
        };
        assert_eq!(summarize(&row, CoverageCatalog::Base).unknown_upstream, 0);
        assert_eq!(summarize(&row, CoverageCatalog::Custom).unknown_upstream, 1);
        row.regex_check = Some("[".to_owned());
        let stale = summarize(&row, CoverageCatalog::Base);
        assert_eq!(stale.lineage, "unknown");
        assert_eq!(stale.unknown_upstream, 1);
        assert_eq!(stale.unknown_validation, 1);
        assert_eq!(stale.unsupported_constraints, 1);
        assert_eq!(stale.eligible_ceiling, 0);
    }
}
