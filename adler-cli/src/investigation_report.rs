//! Investigation reports built on `adler-core`'s report model.

use std::io::Write;
use std::path::Path;

use adler_core::{
    InvestigationReport, render_investigation_report_html, render_investigation_report_markdown,
};
use adler_server::{ExecutionStatus, history_store};
use anyhow::{Context as _, Result};
use clap::ValueEnum;

/// Output format for persisted-scan investigation reports.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, ValueEnum)]
pub(crate) enum ReportFormat {
    /// Human-readable Markdown report.
    #[default]
    Markdown,
    /// Machine-readable `InvestigationReport` JSON.
    Json,
    /// Self-contained HTML case file.
    Html,
}

/// Generate an investigation report from a persisted scan id.
pub(crate) fn run_report_scan(
    scans_dir: Option<&Path>,
    scan_id: &str,
    format: ReportFormat,
    out: &mut impl Write,
) -> Result<()> {
    let dir = scans_dir.map_or_else(adler_server::default_scans_dir, Path::to_path_buf);
    let scan = history_store::read_scan(&dir, scan_id)
        .map_err(|err| anyhow::anyhow!("reading saved scan {scan_id:?}: {err}"))?;
    let (report, skipped) =
        history_store::saved_report(&dir, scan).context("reading saved history")?;
    if skipped > 0 {
        eprintln!("Skipped {skipped} invalid or unreadable history entries");
    }
    write_report(&report, format, out)
}

/// Pilot for the human-readable saved-report overview.
#[derive(Clone, Copy, Debug, ValueEnum)]
pub(crate) enum Language {
    En,
    Ru,
}

/// Local text only. Private detail strings never enter the translation lookup.
pub(crate) fn reason_label(
    reason: Option<&adler_core::UncertainReason>,
    language: Language,
) -> &'static str {
    use adler_core::UncertainReason as R;
    let tr = |en, ru| match language {
        Language::En => en,
        Language::Ru => ru,
    };
    match reason {
        Some(R::InconclusiveEvidence) => {
            tr("No conclusive evidence", "Недостаточно данных для вывода")
        }
        Some(R::InvalidInput) => tr("Invalid input", "Некорректные входные данные"),
        Some(R::UnknownHistorical(_)) => tr(
            "Unknown historical reason",
            "Неизвестная причина из истории",
        ),
        Some(R::Deadline) => tr("Deadline reached", "Истекло время проверки"),
        Some(R::RateLimited) => tr("Rate limited", "Превышен лимит запросов"),
        Some(R::Network(_)) => tr("Network error", "Ошибка сети"),
        Some(R::SessionRequired) => tr("Session required", "Требуется сеанс"),
        Some(R::UnsupportedConstraint) => tr(
            "Unsupported input rule",
            "Правило проверки имени не поддерживается",
        ),
        Some(R::PlaintextBlocked) => tr(
            "Plaintext HTTP blocked",
            "Незашифрованный HTTP заблокирован",
        ),
        Some(R::InvalidSavedOutcome) => tr(
            "Invalid saved outcome",
            "Некорректный сохранённый результат",
        ),
        Some(R::UsernameNotAllowed) => tr("Unsupported username", "Имя не поддерживается"),
        Some(R::BrowserFailed(_) | R::BrowserBudget) => {
            tr("Browser unavailable", "Браузер недоступен")
        }
        Some(R::BodyRead(_)) => tr("Unreadable response", "Не удалось прочитать ответ"),
        Some(R::Captcha | R::ClientChallenge | R::CloudfrontChallenge | R::CloudflareChallenge) => {
            tr("Challenge page", "Страница дополнительной проверки")
        }
        Some(R::GeoUnavailable | R::RobotsDisallowed) => {
            tr("Access restricted", "Доступ ограничен")
        }
        Some(R::SchedulerClosed) => tr("Scheduler closed", "Планировщик остановлен"),
        None | Some(R::Other(_)) => tr("Unknown reason", "Причина неизвестна"),
    }
}

fn execution_overview(
    scope: adler_server::ExecutionCounts,
    language: Language,
    out: &mut impl Write,
) -> Result<()> {
    let tr = |en, ru| match language {
        Language::En => en,
        Language::Ru => ru,
    };
    writeln!(out, "{}", tr("Saved execution", "Сохранённая проверка"))?;
    for (label, count) in [
        (tr("Selected sites", "Выбрано сайтов"), scope.selected),
        (tr("Conclusive", "Однозначный результат"), scope.completed),
        (
            tr("Unresolved", "Без однозначного результата"),
            scope.unresolved,
        ),
        (
            tr("Missing results", "Нет результата"),
            scope.cancelled + scope.unreturned,
        ),
        (tr("  Cancelled", "  Отменено"), scope.cancelled),
        (tr("  Unreturned", "  Ответ не получен"), scope.unreturned),
    ] {
        writeln!(out, "{label} {count}")?;
    }
    writeln!(
        out,
        "{} {}",
        tr("Excluded", "Исключено"),
        scope
            .excluded
            .map_or_else(|| tr("unknown", "неизвестно").to_owned(), |n| n.to_string())
    )?;
    let status = match scope.status {
        ExecutionStatus::Incomplete => tr("Incomplete scope", "Неполные данные"),
        ExecutionStatus::Interrupted => tr("Interrupted scan", "Проверка прервана"),
        ExecutionStatus::Running => tr("Running", "Выполняется"),
        ExecutionStatus::Finished => tr("Finished", "Завершено"),
    };
    writeln!(out, "{status}")?;
    if scope.source_interrupted {
        writeln!(out, "{}", tr("Interrupted scan", "Проверка прервана"))?;
    }
    Ok(())
}

fn overview(report: &InvestigationReport, language: Language, out: &mut impl Write) -> Result<()> {
    let tr = |en, ru| match language {
        Language::En => en,
        Language::Ru => ru,
    };
    let summary = &report.summary;
    writeln!(
        out,
        "{} {}",
        tr("Saved revision", "Сохранённая ревизия"),
        report.revision.as_deref().unwrap_or("—")
    )?;
    writeln!(
        out,
        "{} {} · {} {} · {} {}",
        tr("Found", "Найдено"),
        summary.found,
        tr("Not found", "Не найдено"),
        summary.not_found,
        tr("Uncertain", "Не определено"),
        summary.uncertain
    )?;
    writeln!(
        out,
        "{} {}",
        tr("Outcome rows", "Строк результатов"),
        summary.total
    )?;
    if let Some(scope) = report.execution {
        execution_overview(scope, language, out)?;
    }
    if let Some(count) = report.history_directory_skipped {
        writeln!(
            out,
            "{} {}",
            tr(
                "Skipped entries across the history directory",
                "Пропущено записей во всём каталоге истории"
            ),
            count
        )?;
    }
    if report.undated {
        writeln!(
            out,
            "{}",
            tr(
                "Unknown date. Excluded from timeline.",
                "Дата неизвестна. Запись исключена из хронологии."
            )
        )?;
    } else {
        writeln!(
            out,
            "{} {}",
            tr("Timeline events", "Событий в хронологии"),
            summary.timeline_events
        )?;
    }
    if let Some(audit) = &report.integrity {
        writeln!(
            out,
            "{} {} / {}",
            tr(
                "Definite sites / source rows",
                "Однозначные решения по сайтам / исходные строки"
            ),
            audit.definite_sites,
            audit.source_rows
        )?;
    }
    if report.summary_mismatch {
        writeln!(
            out,
            "{}",
            tr(
                "Stored totals differed. Counts were recalculated.",
                "Сохранённые итоги расходились с результатами. Счётчики пересчитаны."
            )
        )?;
    }
    for row in &report.uncertain_accounts {
        let reason = reason_label(row.reason.as_ref(), language);
        writeln!(out, "  {:?} — {reason}", row.site)?;
    }
    Ok(())
}

/// Local-only report options. Never send private manifests over HTTP.
pub(crate) fn private_report(cli: &crate::Cli, out: &mut impl Write) -> Result<()> {
    let dir = crate::history_dir(cli);
    let report = if let Some(path) = &cli.replay_manifest {
        let manifest: adler_server::replay::Manifest =
            serde_json::from_slice(&std::fs::read(path).context("reading private manifest")?)
                .context("invalid private manifest")?;
        manifest.replay(&dir)?
    } else {
        let id = cli
            .report_scan
            .as_deref()
            .context("missing saved scan ID")?;
        if let Some(path) = &cli.report_manifest {
            let parent = path
                .parent()
                .filter(|p| !p.as_os_str().is_empty())
                .unwrap_or_else(|| Path::new("."));
            anyhow::ensure!(
                !parent.canonicalize()?.starts_with(dir.canonicalize()?),
                "store the private manifest outside the history directory"
            );
            let (report, manifest) = adler_server::replay::capture(&dir, id)?;
            if manifest.skipped() > 0 {
                eprintln!(
                    "Skipped {} invalid or unreadable history entries",
                    manifest.skipped()
                );
            }
            let mut file = tempfile::NamedTempFile::new_in(parent)?;
            serde_json::to_writer_pretty(file.as_file_mut(), &manifest)?;
            file.as_file().sync_all()?;
            file.persist_noclobber(path)
                .context("cannot publish private manifest without overwriting")?;
            report
        } else {
            let scan = history_store::read_scan(&dir, id)?;
            history_store::saved_report(&dir, scan)?.0
        }
    };
    if let Some(language) = cli.report_overview {
        return overview(&report, language, out);
    }
    if cli.redacted {
        let safe = adler_server::RedactedReport::from(&report);
        match cli.report_format {
            ReportFormat::Json => writeln!(out, "{}", serde_json::to_string_pretty(&safe)?)?,
            ReportFormat::Markdown => out.write_all(safe.markdown().as_bytes())?,
            ReportFormat::Html => out.write_all(safe.html().as_bytes())?,
        }
        return Ok(());
    }
    write_report(&report, cli.report_format, out)
}

fn write_report(
    report: &InvestigationReport,
    format: ReportFormat,
    out: &mut impl Write,
) -> Result<()> {
    match format {
        ReportFormat::Markdown => out
            .write_all(render_markdown(report).as_bytes())
            .context("writing Markdown report"),
        ReportFormat::Json => {
            serde_json::to_writer_pretty(&mut *out, report).context("writing JSON report")?;
            writeln!(out).context("writing JSON report newline")
        }
        ReportFormat::Html => out
            .write_all(render_investigation_report_html(report).as_bytes())
            .context("writing HTML report"),
    }
}

/// Render a deterministic Markdown report. Public inside the crate for unit
/// tests; CLI users reach it through `--report-scan`.
pub(crate) fn render_markdown(report: &InvestigationReport) -> String {
    render_investigation_report_markdown(report)
}

#[cfg(test)]
mod tests {
    use std::collections::BTreeMap;

    use adler_core::{
        CheckOutcome, ConfidenceScore, MatchKind, ProfileEvidence, ReportDisabledSite,
        ReportLimitation, ReportLimitationKind, ReportTimelineEvent, ReportTimelineEventKind,
        TransportTier, build_identity_clusters,
    };
    use adler_server::{PersistedScan, ScanId, Summary};
    use tempfile::tempdir;

    use super::*;

    fn found(site: &str, website: &str) -> CheckOutcome {
        let url = format!("https://{}.example/alice", site.to_lowercase());
        let mut outcome = CheckOutcome {
            provenance: None,
            site: site.to_owned(),
            url: url.clone(),
            kind: MatchKind::Found,
            reason: None,
            elapsed_ms: 12,
            enrichment: BTreeMap::new(),
            evidence: vec!["HTTP 200 (status_found)".to_owned()],
            profile_evidence: vec![ProfileEvidence::from_enrichment(
                site, &url, "website", website,
            )],
            confidence: ConfidenceScore::default(),
            transport: Some(TransportTier::Http),
            escalations: 0,
        };
        outcome.refresh_confidence();
        outcome
    }

    fn persisted(scan_id: &str, username: &str, outcomes: Vec<CheckOutcome>) -> PersistedScan {
        PersistedScan {
            schema_version: 2,
            scan_id: ScanId::from(scan_id.to_owned()),
            username: username.to_owned(),
            request_context: None,
            undated: false,
            interrupted: false,
            source_status: None,
            summary_mismatch: false,
            integrity: None,
            site_count: outcomes.len(),
            created_at_ms: 1_781_192_451_000,
            summary: Summary::from_outcomes(&outcomes),
            identity_clusters: build_identity_clusters(username, &outcomes),
            outcomes,
            elapsed_ms: 42,
        }
    }

    #[test]
    fn localized_overview_leaves_the_wire_reason_and_private_details_intact() {
        use adler_core::UncertainReason as R;
        let outcomes = [
            R::InconclusiveEvidence,
            R::UnknownHistorical(serde_json::json!({"future":"privateMarker"})),
        ]
        .into_iter()
        .zip(["Inconclusive", "Historical"])
        .map(|(reason, site)| {
            let mut row = found(site, "https://example.invalid/");
            row.kind = MatchKind::Uncertain;
            row.reason = Some(reason);
            row.refresh_confidence();
            row
        })
        .collect::<Vec<_>>();
        let mut report = InvestigationReport::from_scan("fixture", &outcomes, Vec::new());
        report.history_directory_skipped = std::num::NonZeroUsize::new(2);
        for (lang, label, warning) in [
            (
                Language::En,
                "No conclusive evidence",
                "history directory 2",
            ),
            (
                Language::Ru,
                "Недостаточно данных для вывода",
                "каталоге истории 2",
            ),
        ] {
            let mut bytes = Vec::new();
            overview(&report, lang, &mut bytes).unwrap();
            let text = String::from_utf8(bytes).unwrap();
            assert!(text.contains(label));
            assert!(text.contains(warning));
            assert!(!text.contains("privateMarker"));
        }
        let raw = serde_json::to_string(&report).unwrap();
        assert!(raw.contains("inconclusive_evidence"));
        assert!(raw.contains("privateMarker"));
        assert!(!render_markdown(&report).contains("privateMarker"));
        assert!(!render_investigation_report_html(&report).contains("privateMarker"));
    }

    #[test]
    fn markdown_renders_report_sections() {
        let outcomes = vec![
            found("GitHub", "https://alice.dev"),
            found("GitLab", "https://alice.dev"),
        ];
        let report = InvestigationReport::from_scan(
            "alice",
            &outcomes,
            build_identity_clusters("alice", &outcomes),
        );
        let markdown = render_markdown(&report);

        assert!(markdown.contains("# Adler investigation report: alice"));
        assert!(markdown.contains("## High-Confidence Accounts"));
        assert!(markdown.contains("## Identity Clusters"));
        assert!(markdown.contains("identity-0001"));
        assert!(markdown.contains("shared external link"));
        assert!(markdown.contains("## Evidence Table"));
    }

    #[test]
    fn report_scan_reads_persisted_scan_and_outputs_markdown() {
        let dir = tempdir().unwrap();
        let scan = persisted(
            "scan123",
            "alice",
            vec![
                found("GitHub", "https://alice.dev"),
                found("GitLab", "https://alice.dev"),
            ],
        );
        std::fs::write(
            dir.path().join("scan123.json"),
            serde_json::to_vec(&scan).unwrap(),
        )
        .unwrap();

        let mut out = Vec::new();
        run_report_scan(
            Some(dir.path()),
            "scan123",
            ReportFormat::Markdown,
            &mut out,
        )
        .unwrap();
        let markdown = String::from_utf8(out).unwrap();

        insta::assert_snapshot!(markdown.trim_end(), @r###"
# Adler investigation report: alice

## Summary

- Schema version: 6
- Report model: 6
- Distinct sites (finished) — 2 selected, 2 completed, 0 unresolved, 0 cancelled, 0 unreturned. Excluded outside selection: unknown.
- Outcome rows: 2 total, 2 found, 0 not found, 0 uncertain
- Evidence: 2 found with profile evidence, 2 evidence items
- Identity clusters: 1 total, 0 uncertain, 2 clustered profiles
- Timeline events: 2
- Disabled/parked sites: 0

## High-Confidence Accounts

| Site | URL | Confidence | Transport | Cluster | Evidence |
| --- | --- | --- | --- | --- | --- |
| GitHub | <https://github.example/alice> | high 85 points (verification unknown) (found by signal; 1 signal evidence line(s); 1 profile metadata field(s)) | http | identity-0001 | 1 |
| GitLab | <https://gitlab.example/alice> | high 85 points (verification unknown) (found by signal; 1 signal evidence line(s); 1 profile metadata field(s)) | http | identity-0001 | 1 |

## Found Accounts

| Site | URL | Confidence | Transport | Cluster | Evidence |
| --- | --- | --- | --- | --- | --- |
| GitHub | <https://github.example/alice> | high 85 points (verification unknown) (found by signal; 1 signal evidence line(s); 1 profile metadata field(s)) | http | identity-0001 | 1 |
| GitLab | <https://gitlab.example/alice> | high 85 points (verification unknown) (found by signal; 1 signal evidence line(s); 1 profile metadata field(s)) | http | identity-0001 | 1 |

## Identity Clusters

- `identity-0001`: 90 points
  - Reasons: shared external link: https://alice.dev/
  - GitHub: https://github.example/alice (high 85 points (verification unknown) (found by signal; 1 signal evidence line(s); 1 profile metadata field(s)))
  - GitLab: https://gitlab.example/alice (high 85 points (verification unknown) (found by signal; 1 signal evidence line(s); 1 profile metadata field(s)))

## Uncertain Accounts

No uncertain accounts.

## Evidence Table

| Site | Kind | Field | Value | Source URL |
| --- | --- | --- | --- | --- |
| GitHub | external_link | website | https://alice.dev | <https://github.example/alice> |
| GitLab | external_link | website | https://alice.dev | <https://gitlab.example/alice> |

## Timeline

| At ms | Kind | Site | Scan | Detail |
| --- | --- | --- | --- | --- |
| 1781192451000 | added_found | GitHub | scan123 | new found |
| 1781192451000 | added_found | GitLab | scan123 | new found |

## Parked Or Disabled Sites

No matching disabled sites recorded.

## Limitations

No limitations recorded.
"###);
        assert!(markdown.contains("# Adler investigation report: alice"));
        assert!(markdown.contains("GitHub"));
        assert!(markdown.contains("identity-0001"));
        assert!(markdown.contains("## Timeline"));
    }

    #[test]
    fn history_copy_does_not_inflate_report_and_direct_reads_explain_rejections() {
        let tmp = tempdir().unwrap();
        let dir = tmp.path();
        let mut old = persisted(
            "old",
            "alice",
            vec![found("Example", "https://example.invalid")],
        );
        old.created_at_ms = 1_000;
        let mut current = old.clone();
        current.scan_id = ScanId::from("current".to_owned());
        current.created_at_ms = 2_000;
        for scan in [&old, &current] {
            std::fs::write(
                dir.join(format!("{}.json", scan.scan_id)),
                serde_json::to_vec(scan).unwrap(),
            )
            .unwrap();
        }
        let report = |id| {
            let mut output = Vec::new();
            run_report_scan(Some(dir), id, ReportFormat::Json, &mut output).map(|()| output)
        };
        let mut expected: serde_json::Value =
            serde_json::from_slice(&report("current").unwrap()).unwrap();
        assert!(expected.get("history_directory_skipped").is_none());
        std::fs::copy(dir.join("old.json"), dir.join("copy.json")).unwrap();
        old.scan_id = ScanId::from("future".to_owned());
        old.schema_version = 99;
        std::fs::write(dir.join("future.json"), serde_json::to_vec(&old).unwrap()).unwrap();
        expected["history_directory_skipped"] = serde_json::json!(2);
        assert_eq!(
            expected,
            serde_json::from_slice::<serde_json::Value>(&report("current").unwrap()).unwrap()
        );
        assert!(report("copy").unwrap_err().to_string().contains("filename"));
        assert!(report("future").unwrap_err().to_string().contains("99"));
    }

    #[test]
    fn report_scan_applies_historical_confidence_overlay_without_rewriting_json() {
        let dir = tempdir().unwrap();
        let mut older = persisted("older", "alice", vec![found("GitHub", "https://alice.dev")]);
        older.created_at_ms = 1_000;
        let mut previous = persisted(
            "previous",
            "alice",
            vec![found("GitHub", "https://alice.dev")],
        );
        previous.created_at_ms = 2_000;
        let mut current = persisted(
            "current",
            "alice",
            vec![found("GitHub", "https://alice.dev")],
        );
        current.created_at_ms = 3_000;

        for scan in [&older, &previous, &current] {
            std::fs::write(
                dir.path().join(format!("{}.json", scan.scan_id)),
                serde_json::to_vec(scan).unwrap(),
            )
            .unwrap();
        }
        let current_path = dir.path().join("current.json");
        let before = std::fs::read(&current_path).unwrap();

        let mut out = Vec::new();
        run_report_scan(Some(dir.path()), "current", ReportFormat::Json, &mut out).unwrap();
        let json: serde_json::Value = serde_json::from_slice(&out).unwrap();

        let reasons = json["found_accounts"][0]["confidence"]["reasons"]
            .as_array()
            .unwrap();
        assert!(
            reasons.iter().any(|reason| {
                reason["kind"] == "historical_consistency" && reason["count"] == 2
            })
        );
        let after = std::fs::read(current_path).unwrap();
        assert_eq!(before, after);
    }

    #[test]
    fn json_report_serializes_core_model() {
        let outcomes = vec![
            found("GitHub", "https://alice.dev"),
            found("GitLab", "https://alice.dev"),
        ];
        let clusters = build_identity_clusters("alice", &outcomes);
        let timeline = vec![ReportTimelineEvent {
            kind: ReportTimelineEventKind::AddedFound,
            site: Some("GitHub".to_owned()),
            scan_id: Some("scan123".to_owned()),
            observed_at_ms: Some(1_781_192_451_000),
            detail: Some("new found".to_owned()),
        }];
        let disabled = ReportDisabledSite {
            name: "Threads".to_owned(),
            url: "https://threads.net/@{username}".to_owned(),
            tags: vec!["social".to_owned()],
            disabled_reason: "login wall".to_owned(),
        };
        let report = InvestigationReport::builder("alice", &outcomes)
            .identity_clusters(clusters)
            .timeline(timeline)
            .disabled_sites(vec![disabled])
            .build();

        let mut out = Vec::new();
        write_report(&report, ReportFormat::Json, &mut out).unwrap();
        let json: serde_json::Value = serde_json::from_slice(&out).unwrap();

        assert_eq!(json["schema_version"], 6);
        assert_eq!(json["username"], "alice");
        assert_eq!(json["summary"]["found"], 2);
        assert_eq!(json["found_accounts"].as_array().unwrap().len(), 2);
        assert_eq!(json["identity_clusters"].as_array().unwrap().len(), 1);
        assert_eq!(json["evidence_table"].as_array().unwrap().len(), 2);
        assert_eq!(json["timeline"].as_array().unwrap().len(), 1);
        assert_eq!(json["limitations"].as_array().unwrap().len(), 1);
    }

    #[test]
    fn html_report_serializes_case_file_model() {
        let outcomes = vec![
            found("GitHub", "https://alice.dev"),
            found("GitLab", "https://alice.dev"),
        ];
        let report = InvestigationReport::from_scan(
            "alice<script>",
            &outcomes,
            build_identity_clusters("alice", &outcomes),
        );

        let mut out = Vec::new();
        write_report(&report, ReportFormat::Html, &mut out).unwrap();
        let html = String::from_utf8(out).unwrap();

        assert!(html.contains("<!doctype html>"));
        assert!(html.contains("<h2>Summary</h2>"));
        assert!(html.contains("<h2>High-Confidence Accounts</h2>"));
        assert!(html.contains("<h2>Identity Clusters</h2>"));
        assert!(html.contains("<h2>Evidence Table</h2>"));
        assert!(html.contains("<h2>Timeline</h2>"));
        assert!(html.contains("<h2>Limitations</h2>"));
        assert!(html.contains("alice&lt;script&gt;"));
        assert!(!html.contains("<script>"));
        assert!(!html.contains("<img"));
    }

    #[test]
    fn invalid_scan_ids_are_rejected() {
        let dir = tempdir().unwrap();
        let err = run_report_scan(
            Some(dir.path()),
            "../scan",
            ReportFormat::Markdown,
            &mut Vec::new(),
        )
        .unwrap_err();
        assert!(err.to_string().contains("invalid scan id"));
    }

    #[test]
    fn limitations_are_rendered() {
        let mut report = InvestigationReport::from_scan("alice", &[], Vec::new());
        report.limitations.push(ReportLimitation {
            kind: ReportLimitationKind::MissingProfileEvidence,
            site: Some("GitHub".to_owned()),
            detail: None,
        });
        let markdown = render_markdown(&report);

        assert!(markdown.contains("missing profile evidence on GitHub"));
    }
}
