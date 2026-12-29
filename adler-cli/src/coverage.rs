//! Read-only coverage mode. Only localized labels and aggregate counts reach stdout.
use std::io::Write;

use adler_core::{Coverage, CoverageCatalog, Site};
use anyhow::{Result, ensure};

use crate::{Cli, OutputFormat, investigation_report::Language};

impl Cli {
    pub(crate) fn coverage_catalog(&self) -> CoverageCatalog {
        if self.sites.is_some() {
            CoverageCatalog::Custom
        } else if self.no_wmn {
            CoverageCatalog::Base
        } else {
            CoverageCatalog::Combined
        }
    }
}

pub(crate) fn write(
    cli: &Cli,
    sites: &[Site],
    language: Language,
    out: &mut impl Write,
) -> Result<()> {
    ensure!(
        matches!(cli.format, OutputFormat::Json | OutputFormat::Text),
        "--coverage requires --format text or json"
    );
    let counts = Coverage::for_selection(sites, cli.coverage_catalog())?;
    if matches!(cli.format, OutputFormat::Json) {
        serde_json::to_writer_pretty(&mut *out, &counts)?;
        writeln!(out)?;
        return Ok(());
    }

    let tr = |en, ru| match language {
        Language::En => en,
        Language::Ru => ru,
    };
    let catalog = match counts.catalog {
        CoverageCatalog::Base => tr("Base catalog", "Базовый каталог"),
        CoverageCatalog::Combined => tr("Combined catalog", "Объединённый каталог"),
        CoverageCatalog::Custom => tr("Custom catalog", "Пользовательский каталог"),
    };
    writeln!(out, "{catalog}")?;
    if counts.lineage == "unknown" {
        writeln!(out, "{}", tr("Unknown lineage", "Происхождение неизвестно"))?;
    }
    for (en, ru, value) in [
        ("Listed", "В выборке", counts.listed),
        (
            "Blocked by policy",
            "Заблокировано правилами",
            counts.policy_blocked,
        ),
        (
            "  Plaintext HTTP",
            "  Незашифрованный HTTP",
            counts.plaintext_blocked,
        ),
        (
            "  Unsupported constraints",
            "  Неподдерживаемые ограничения",
            counts.unsupported_constraints,
        ),
        ("  Both reasons", "  Обе причины", counts.overlap),
        (
            "Ceiling before username checks",
            "Максимум до проверки никнейма",
            counts.eligible_ceiling,
        ),
        (
            "Unknown upstream",
            "Источник неизвестен",
            counts.unknown_upstream,
        ),
        (
            "No tags beyond attribution",
            "Нет тегов помимо источника",
            counts.without_non_source_tag,
        ),
        (
            "No dated validation",
            "Нет проверки с датой",
            counts.unknown_validation,
        ),
    ] {
        writeln!(out, "{}  {value}", tr(en, ru))?;
    }
    writeln!(
        out,
        "{}",
        tr("No sites contacted.", "Запросы к сайтам не выполнялись.")
    )?;
    Ok(())
}
