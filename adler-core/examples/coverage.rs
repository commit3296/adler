//! Print the base catalog preview without creating a network client.
use adler_core::{CoverageCatalog, CoveragePreview, Registry, SiteFilter};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let registry = Registry::default_embedded()?;
    let preview = CoveragePreview::for_filter(
        registry.sites(),
        &SiteFilter::default(),
        CoverageCatalog::Base,
    )?;
    println!("{}", serde_json::to_string(&preview)?);
    Ok(())
}
