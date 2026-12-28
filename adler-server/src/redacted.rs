//! Fixed allowlist for public summaries. Never serialize a full report here.
use adler_core::InvestigationReport;
use serde::Serialize;

/// Aggregate counts only, with no strings or identifiers copied from a scan.
#[derive(Serialize)]
pub struct RedactedReport {
    redacted: bool,
    replayable: bool,
    total: usize,
    found: usize,
    not_found: usize,
    uncertain: usize,
}

impl From<&InvestigationReport> for RedactedReport {
    fn from(report: &InvestigationReport) -> Self {
        let summary = &report.summary;
        Self {
            redacted: true,
            replayable: false,
            total: summary.total,
            found: summary.found,
            not_found: summary.not_found,
            uncertain: summary.uncertain,
        }
    }
}

impl RedactedReport {
    /// Render only fixed labels and counts.
    #[must_use]
    pub fn markdown(&self) -> String {
        format!(
            "# Adler redacted summary\n\nExact replay unavailable.\n\n- Total {}\n- Found {}\n- Not found {}\n- Uncertain {}\n",
            self.total, self.found, self.not_found, self.uncertain
        )
    }

    /// Self-contained summary without external links or embedded source data.
    #[must_use]
    pub fn html(&self) -> String {
        format!(
            "<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><title>Adler redacted summary</title><body><h1>Adler redacted summary</h1><p>Exact replay unavailable.</p><ul><li>Total {}</li><li>Found {}</li><li>Not found {}</li><li>Uncertain {}</li></ul></body></html>\n",
            self.total, self.found, self.not_found, self.uncertain
        )
    }
}
