// Offline census using the release's registry loader and regex dependency.
use adler_core::{Registry, SiteFilter};
use regex::Regex;
use std::collections::HashSet;

fn main() {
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
