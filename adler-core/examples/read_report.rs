//! Check the scope of a private report on stdin. Does not load local history.
use adler_core::{ExecutionStatus, INVESTIGATION_REPORT_SCHEMA_VERSION, InvestigationReport};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let report: InvestigationReport = serde_json::from_reader(std::io::stdin().lock())?;
    if report.schema_version != INVESTIGATION_REPORT_SCHEMA_VERSION {
        return Err("unsupported private report version".into());
    }
    let counts = report.execution.ok_or("unknown execution scope")?;
    let total = [
        counts.completed,
        counts.unresolved,
        counts.cancelled,
        counts.unreturned,
    ]
    .into_iter()
    .try_fold(0usize, usize::checked_add);
    if total != Some(counts.selected)
        || (counts.status == ExecutionStatus::Finished
            && (counts.unreturned != 0 || counts.cancelled != 0))
    {
        return Err("inconsistent execution scope".into());
    }
    // A missing observation has no site verdict. A negative is a returned row.
    println!(
        "{}",
        serde_json::json!({
            "execution": counts,
            "negative_rows": report.summary.not_found,
            "uncertain_rows": report.summary.uncertain,
        })
    );
    Ok(())
}
