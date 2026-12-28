// Offline census using the release's registry loader and regex dependency.
use adler_core::{Registry, SiteFilter};
use regex::Regex;
use std::collections::HashSet;

fn main() {
    if std::env::args().nth(1).as_deref() == Some("--review") {
        return review();
    }
    let registry = Registry::default_embedded_with_wmn().unwrap();
    for (cohort, include_nsfw) in [("default", false), ("enabled", true)] {
        let rows = registry.filter_with(&SiteFilter {
            include_nsfw,
            ..Default::default()
        });
        let mut declared = 0;
        let mut invalid = 0;
        let mut rejected = 0;
        let mut checked = 0;
        let mut patterns = HashSet::new();
        for site in &rows {
            let Some(pattern) = &site.regex_check else {
                continue;
            };
            declared += 1;
            let Ok(regex) = Regex::new(pattern) else {
                invalid += 1;
                patterns.insert(pattern);
                continue;
            };
            if let Some(examples) = &site.known_present {
                checked += 1;
                if !examples.as_slice().iter().any(|s| regex.is_match(s)) {
                    rejected += 1;
                }
            }
        }
        println!(
            "{cohort} {} {declared} {invalid} {} {checked} {rejected}",
            rows.len(),
            patterns.len()
        );
    }
}

// Emit opaque IDs only. Check every row before overlap and visibility filtering.
fn review() {
    use adler_core::{
        UncertainReason, Username,
        provenance::{Ledger, Source},
    };
    let synthetic = Username::new("fixture").unwrap();
    for (source, raw) in [
        (
            Source::Base,
            include_str!("../../adler-core/data/sites.json"),
        ),
        (
            Source::WhatsMyName,
            include_str!("../../adler-core/data/sites_wmn.json"),
        ),
    ] {
        let registry = Registry::from_json_str(raw).unwrap();
        let ledger = Ledger::bundled(source).unwrap();
        assert_eq!(registry.len(), ledger.rows.len());
        for engine in registry.engines().values() {
            if let Some(pattern) = &engine.regex_check {
                assert!(
                    !pattern.trim().is_empty() && Regex::new(pattern).is_ok(),
                    "unsupported engine declaration"
                );
            }
        }
        for (site, row) in registry.sites().iter().zip(ledger.rows) {
            assert!(site.name == row.name);
            let state = match &site.regex_check {
                None => "none",
                Some(pattern) => match Regex::new(pattern) {
                    Ok(re) if !pattern.trim().is_empty() => {
                        if site.known_present.as_ref().is_some_and(|examples| {
                            !examples.as_slice().iter().any(|value| re.is_match(value))
                        }) {
                            "conflict"
                        } else {
                            "compiled"
                        }
                    }
                    _ => "unsupported",
                },
            };
            assert_eq!(
                site.eligibility_error(&synthetic) == Some(UncertainReason::UnsupportedConstraint),
                state == "unsupported"
            );
            if site.url.as_str().starts_with("http://") {
                let mut transport_only = site.clone();
                transport_only.regex_check = None;
                assert_eq!(
                    transport_only.eligibility_error(&synthetic),
                    Some(UncertainReason::PlaintextBlocked)
                );
            }
            println!("raw {} {state}", row.id);
        }
    }
    let registry = Registry::default_embedded_with_wmn().unwrap();
    for (name, rows) in [
        ("default", registry.filter_with(&SiteFilter::default())),
        (
            "enabled",
            registry.filter_with(&SiteFilter {
                include_nsfw: true,
                ..Default::default()
            }),
        ),
        (
            "base_default",
            Registry::default_embedded()
                .unwrap()
                .filter_with(&SiteFilter::default()),
        ),
    ] {
        for site in rows {
            let source = site.rule_provenance().expect("unbound bundled row");
            println!("{name} {} {}", source.site_id, source.rule_revision);
        }
    }
}
