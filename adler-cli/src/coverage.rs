//! Read-only coverage mode. Only localized labels and aggregate counts reach stdout.
use std::io::Write;

use adler_core::{CoverageCatalog, CoveragePreview, CoverageState, Registry, SiteFilter};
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
    registry: &Registry,
    filter: &SiteFilter,
    language: Language,
    out: &mut impl Write,
) -> Result<()> {
    ensure!(
        matches!(cli.format, OutputFormat::Json | OutputFormat::Text),
        "--coverage requires --format text or json"
    );
    let preview = CoveragePreview::for_filter(registry.sites(), filter, cli.coverage_catalog())?;
    if matches!(cli.format, OutputFormat::Json) {
        serde_json::to_writer_pretty(&mut *out, &preview)?;
        writeln!(out)?;
        return Ok(());
    }
    write_text(&preview, language, out)
}

fn write_text(preview: &CoveragePreview, language: Language, out: &mut impl Write) -> Result<()> {
    let counts = &preview.counts;
    let tr = |en, ru| match language {
        Language::En => en,
        Language::Ru => ru,
    };
    let catalog = match counts.catalog {
        CoverageCatalog::Base => tr("Base catalog", "Базовый каталог"),
        CoverageCatalog::Combined => tr("Combined catalog", "Объединённый каталог"),
        CoverageCatalog::Custom => tr("Custom catalog", "Пользовательский каталог"),
    };
    writeln!(
        out,
        "{} · {catalog}",
        tr("Coverage preview", "Предпросмотр покрытия")
    )?;
    if counts.lineage == "unknown" {
        writeln!(out, "{}", tr("Unknown lineage", "Происхождение неизвестно"))?;
    }
    explain_selection(preview, language, out)?;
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

fn explain_selection(
    preview: &CoveragePreview,
    language: Language,
    out: &mut impl Write,
) -> Result<()> {
    let tr = |en, ru| match language {
        Language::En => en,
        Language::Ru => ru,
    };
    let state = match preview.state {
        CoverageState::Empty => tr(
            "No enabled sites match the filters.",
            "Ни один активный сайт не подходит под фильтры.",
        ),
        CoverageState::RankEmpty => tr(
            "The rank cutoff removed all matching sites.",
            "Фильтр рейтинга исключил все подходящие сайты.",
        ),
        CoverageState::AllBlocked => tr(
            "Static rules block every listed site.",
            "Статические правила блокируют все сайты в выборке.",
        ),
        CoverageState::Partial => tr(
            "Static rules block some listed sites.",
            "Статические правила блокируют часть сайтов в выборке.",
        ),
        CoverageState::Unblocked => tr(
            "No listed sites are blocked by static rules.",
            "Статические правила не блокируют сайты в выборке.",
        ),
    };
    writeln!(out, "{state}")?;
    if let Some(top) = preview.top {
        writeln!(
            out,
            "{} ≤ {top}. {}",
            tr("Rank", "Позиция в рейтинге"),
            tr(
                "Unranked sites are excluded.",
                "Сайты без рейтинга исключены."
            )
        )?;
        writeln!(out, "{}", tr("Before --top", "До фильтра --top"))?;
    }
    writeln!(out, "  {}  {}", tr("Ranked", "С рейтингом"), preview.ranked)?;
    writeln!(
        out,
        "  {}  {}",
        tr("Unranked", "Без рейтинга"),
        preview.unranked
    )?;
    if preview.top.is_some() {
        writeln!(
            out,
            "  {}  {}",
            tr("Ranked outside cutoff", "С рейтингом за пределами --top"),
            preview.above_top
        )?;
        if preview.above_top == 0 && preview.ranked + preview.unranked > 0 {
            writeln!(
                out,
                "{}",
                tr(
                    "A higher --top value would add no sites with these filters.",
                    "При этих фильтрах увеличение --top не добавит сайтов."
                )
            )?;
        }
    }
    Ok(())
}
