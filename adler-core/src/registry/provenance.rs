//! Offline provenance for the two bundled registry inputs.
//!
//! Read the input you need explicitly. A custom registry can reuse a display
//! name, so it must never inherit a bundled ID or validation by name alone.
//! The supplementary ledger, like its source, is distributed under CC BY-SA 4.0.

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::Site;

/// Source identity of one resolved bundled rule, independent of a scan or observation ID.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct RuleProvenance {
    /// Persistent identifier from the bundled ledger.
    pub site_id: String,
    /// Ledger revision, including inherited engine settings.
    pub rule_revision: String,
}

/// Runtime binding. Public site fields can change after registry loading, so
/// verify their effective definition before attributing a result to the ledger.
#[derive(Debug, Clone)]
pub struct BundledRule {
    source: RuleProvenance,
    definition: [u8; 32],
}

impl Site {
    /// Identify an unmodified bundled definition. Never infer identity from a label.
    #[must_use]
    pub fn rule_provenance(&self) -> Option<&RuleProvenance> {
        let binding = self.bundled.as_ref()?;
        (binding.definition == self.definition_digest()?).then_some(&binding.source)
    }

    pub(crate) fn definition_digest(&self) -> Option<[u8; 32]> {
        Some(Sha256::digest(serde_json::to_vec(self).ok()?).into())
    }
}

/// Only called on the corresponding embedded input after resolution and merge.
/// A supplement can omit overlapping rows, so match retained names within
/// that source only. Never call this on a custom registry.
pub(super) fn bind(sites: &mut [Site], source: Source) -> serde_json::Result<()> {
    let ledger = Ledger::bundled(source)?;
    let mut rows: std::collections::HashMap<_, _> = ledger
        .rows
        .into_iter()
        .map(|entry| (entry.name.clone(), entry))
        .collect();
    for site in sites {
        if let Some(entry) = rows.remove(&site.name)
            && let Some(definition) = site.definition_digest()
        {
            site.bundled = Some(BundledRule {
                source: RuleProvenance {
                    site_id: entry.id,
                    rule_revision: entry.rule_revision,
                },
                definition,
            });
        }
    }
    Ok(())
}

/// A bundled source before overlapping entries are removed.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Source {
    /// Base registry, distributed under MIT.
    Base,
    /// Supplement from `WhatsMyName`, distributed under CC BY-SA 4.0.
    WhatsMyName,
}

/// What happens to a row in the merged catalogue.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Disposition {
    /// Visible by default.
    Default,
    /// Enabled but hidden by the default visibility filter.
    Restricted,
    /// Parked, including duplicates with canonical targets.
    Disabled,
    /// A base entry reserves the same name.
    OverlapNameOnly,
    /// An enabled base entry retains this URL template.
    OverlapUrlOnly,
    /// Both name and URL collide, possibly with different base entries.
    OverlapBoth,
}

/// Dated review with an evidence reference to a repository artifact.
#[derive(Debug, Deserialize)]
pub struct Review {
    /// Calendar date in YYYY-MM-DD.
    pub date: String,
    /// SHA-256 of the reviewed Markdown note.
    pub evidence_sha256: String,
}

/// Dated validation of a specific rule revision.
#[derive(Debug, Deserialize)]
pub struct Validation {
    /// Observation and supporting evidence.
    #[serde(flatten)]
    pub evidence: Review,
    /// Exclusive validity boundary in YYYY-MM-DD.
    pub expires: String,
    /// Revision for which the validation was recorded.
    pub rule_revision: String,
}

/// Stable identity, source and merge decision for one input row.
#[derive(Debug, Deserialize)]
pub struct Entry {
    /// Persistent identifier scoped to the original input.
    pub id: String,
    /// Current display name.
    pub name: String,
    /// Historical names in chronological order, oldest first.
    #[serde(default)]
    pub aliases: Vec<String>,
    /// SHA-256 of the canonical rule inputs including any inherited template.
    pub rule_revision: String,
    /// Explicit upstream label, absent when attribution is unknown.
    pub upstream: Option<String>,
    /// Mirror relationship declared by the source row.
    pub mirror_of: Option<String>,
    /// Whether the raw row carries a visibility restriction.
    pub restricted: bool,
    /// Disposition in the combined catalogue.
    pub disposition: Disposition,
    /// Stable ID of the canonical target for an annotated duplicate.
    pub canonical_id: Option<String>,
    /// Stable IDs of all base winners when a supplement row is excluded.
    #[serde(default)]
    pub winner_ids: Vec<String>,
    /// Last documented maintenance review, independent of validation.
    pub maintenance: Option<Review>,
    /// Dated validation if available. Check expiry before using it.
    pub validation: Option<Validation>,
}

/// Input order matches the corresponding bundled JSON file.
#[derive(Debug, Deserialize)]
pub struct Ledger {
    /// Version of this metadata format, independent of the scan schema.
    pub schema_version: u16,
    /// Registry filename within the crate's data directory.
    pub source: String,
    /// One record per input row including all overlaps.
    pub rows: Vec<Entry>,
}

impl Ledger {
    /// Parse one bundled ledger on demand, outside normal registry loading.
    ///
    /// # Errors
    /// Returns the decoder error if the embedded artifact is malformed.
    pub fn bundled(source: Source) -> serde_json::Result<Self> {
        let mut ledger: Self = serde_json::from_str(match source {
            Source::Base => include_str!("../../data/sites.provenance.json"),
            Source::WhatsMyName => include_str!("../../data/sites_wmn.provenance.json"),
        })?;
        if source == Source::Base {
            // Keep attribution separate from searchable tags and rule definitions.
            let reviewed = serde_json::from_str(include_str!("../../data/sherlock.reviewed.json"))?;
            ledger.apply_review(&reviewed);
        }
        Ok(ledger)
    }

    fn apply_review(&mut self, reviewed: &std::collections::HashMap<&str, &str>) {
        for row in &mut self.rows {
            if row.upstream.is_none()
                && row.disposition == Disposition::Default
                && !row.restricted
                && reviewed.get(row.id.as_str()).copied() == Some(row.rule_revision.as_str())
            {
                row.upstream = Some("sherlock".into());
            }
        }
    }

    /// Resolve a current or historical display name within this input only.
    #[must_use]
    pub fn by_name(&self, name: &str) -> Option<&Entry> {
        let name = name.to_lowercase();
        self.rows.iter().find(|entry| {
            entry.name.to_lowercase() == name
                || entry
                    .aliases
                    .iter()
                    .any(|alias| alias.to_lowercase() == name)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Registry;
    use std::collections::{HashMap, HashSet};

    #[test]
    fn attribution_is_revision_bound_and_never_replaces_an_existing_source() {
        let mut raw: Ledger =
            serde_json::from_str(include_str!("../../data/sites.provenance.json")).unwrap();
        let effective = Ledger::bundled(Source::Base).unwrap();
        let changed: Vec<_> = raw
            .rows
            .iter()
            .zip(&effective.rows)
            .enumerate()
            .filter_map(|(i, (a, b))| (a.upstream != b.upstream).then_some(i))
            .collect();
        assert_eq!(changed.len(), 25);
        for &i in &changed {
            assert!(raw.rows[i].upstream.is_none());
            assert_eq!(effective.rows[i].upstream.as_deref(), Some("sherlock"));
            assert_eq!(raw.rows[i].rule_revision, effective.rows[i].rule_revision);
            assert!(effective.rows[i].validation.is_none());
        }
        let reviewed =
            serde_json::from_str(include_str!("../../data/sherlock.reviewed.json")).unwrap();
        raw.rows[changed[0]].rule_revision.push('x');
        raw.rows[changed[1]].upstream = Some("existing".into());
        raw.rows[changed[2]].restricted = true;
        raw.rows[changed[3]].disposition = Disposition::Disabled;
        raw.rows[changed[4]].id.push('x');
        raw.apply_review(&reviewed);
        assert_eq!(raw.rows[changed[1]].upstream.as_deref(), Some("existing"));
        for n in [0, 2, 3, 4] {
            assert!(raw.rows[changed[n]].upstream.is_none());
        }
    }

    #[test]
    fn bundled_decisions_agree_with_resolved_registry() {
        let base = Ledger::bundled(Source::Base).unwrap();
        let supplement = Ledger::bundled(Source::WhatsMyName).unwrap();
        let mut ids = HashMap::new();
        for (ledger, raw) in [
            (&base, super::super::EMBEDDED_REGISTRY),
            (&supplement, super::super::EMBEDDED_WMN_REGISTRY),
        ] {
            let input: serde_json::Value = serde_json::from_str(raw).unwrap();
            let sites = input["sites"].as_array().unwrap();
            assert_eq!(ledger.schema_version, 1);
            assert_eq!(ledger.rows.len(), sites.len());
            for (row, site) in ledger.rows.iter().zip(sites) {
                assert_eq!(row.name, site["name"]);
                assert!(ids.insert(&row.id, row).is_none());
                assert_eq!(row.rule_revision.len(), 64);
            }
        }
        let catalog = Registry::default_embedded_with_wmn().unwrap();
        let by_name: HashMap<_, _> = catalog.sites().iter().map(|s| (&s.name, s)).collect();
        let mut retained = HashSet::new();
        for entry in ids.values() {
            if let Some(target) = &entry.canonical_id {
                assert_eq!(entry.disposition, Disposition::Disabled);
                assert!(!by_name[&ids[target].name].disabled);
            }
            match entry.disposition {
                Disposition::Default | Disposition::Restricted | Disposition::Disabled => {
                    let site = by_name[&entry.name];
                    let source = site.rule_provenance().unwrap();
                    assert_eq!(source.site_id, entry.id);
                    assert_eq!(source.rule_revision, entry.rule_revision);
                    assert!(retained.insert(&entry.name));
                    assert_eq!(entry.winner_ids, Vec::<String>::new());
                    assert_eq!(site.disabled, entry.disposition == Disposition::Disabled);
                    assert_eq!(super::super::is_restricted(site), entry.restricted);
                }
                _ => {
                    assert_ne!(entry.winner_ids, Vec::<String>::new());
                    for winner in &entry.winner_ids {
                        let target = ids[winner];
                        assert!(target.id.starts_with("base-"));
                        assert!(by_name.contains_key(&target.name));
                    }
                }
            }
        }
        assert_eq!(retained.len(), catalog.len());
    }

    #[test]
    fn imported_and_edited_rules_have_no_implicit_identity() {
        let registry = Registry::default_embedded().unwrap();
        let mut site = registry.sites()[0].clone();
        assert!(site.rule_provenance().is_some());
        let value = serde_json::to_value(&site).unwrap();
        assert!(value.get("bundled").is_none());
        let custom: Site = serde_json::from_value(value).unwrap();
        assert!(custom.rule_provenance().is_none());
        site.regex_check = Some("^changed$".into());
        assert!(site.rule_provenance().is_none());
    }

    #[test]
    fn lookup_preserves_identity_across_renames() {
        let ledger: Ledger = serde_json::from_str(
            r#"{
            "schema_version":1,"source":"sites.json","rows":[{
                "id":"base-example","name":"New","aliases":["Old"],
                "rule_revision":"example","restricted":false,"disposition":"default"
            }]}
        "#,
        )
        .unwrap();
        assert_eq!(
            ledger.by_name("OLD").unwrap().id,
            ledger.by_name("new").unwrap().id
        );
        assert!(ledger.by_name("unrelated").is_none());
    }
}
