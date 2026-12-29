//! Offline accounting for an already filtered registry. Never render rule details.
use std::collections::HashMap;

use serde::Serialize;

use crate::{
    Site,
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
