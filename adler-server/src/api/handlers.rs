use std::collections::HashMap;
use std::convert::Infallible;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use adler_core::{
    ExecutorOptions, Site, Username, render_investigation_report_html,
    render_investigation_report_markdown,
};
use async_stream::stream;
use axum::Json;
use axum::extract::{Path as AxumPath, Query, State};
use axum::http::header;
use axum::response::sse::{Event, KeepAlive, KeepAliveStream, Sse};
use axum::response::{IntoResponse, Response};
use futures::Stream;
use serde::Deserialize;

use super::dto::{
    AccessSummary, CoverageRequest, DisabledSiteSummary, Done, Health, RefilterRequest,
    RefilterResponse, RetryRequest, RetryResponse, ScanListEntry, ScanSnapshot, SessionName,
    SiteSummary, SitesResponse, SnapshotMeta, StartEvent, StartScanRequest, StartScanResponse,
};
use super::error::ApiError;
use super::filter::filter_catalog;
use crate::commit::{EditError, StorageStatus};
use crate::persist::{PersistedDisabledMatch, PersistedScan, ScanRequestContext};
use crate::scan::{PersistContext, ScanHandle, ScanId};
use crate::state::AppState;

pub(super) async fn health() -> Json<Health> {
    Json(Health {
        ok: true,
        version: env!("CARGO_PKG_VERSION"),
    })
}

/// Match the same startup and request filters as a scan without needing a username.
pub(super) async fn coverage(
    State(state): State<AppState>,
    body: Result<Json<CoverageRequest>, axum::extract::rejection::JsonRejection>,
) -> Result<Json<adler_core::CoveragePreview>, ApiError> {
    let request = match body {
        Ok(Json(request)) if request.unexpected.is_empty() => request.filter,
        _ => {
            return Err(ApiError::bad_request(
                "invalid_filter",
                "invalid coverage filter",
            ));
        }
    };
    tokio::task::spawn_blocking(move || {
        let filter = super::filter::scan_filter(&StartScanRequest::from(&request));
        adler_core::CoveragePreview::for_filter(&state.sites, &filter, state.coverage_catalog)
    })
    .await
    .map_err(|_| ApiError::coverage_unavailable())?
    .map(Json)
    .map_err(|_| ApiError::coverage_unavailable())
}

pub(super) async fn list_sites(State(state): State<AppState>) -> Json<SitesResponse> {
    let sites = state
        .sites
        .iter()
        .map(SiteSummary::from)
        .collect::<Vec<_>>();
    let disabled = state
        .catalog
        .iter()
        .filter(|s| s.disabled)
        .map(DisabledSiteSummary::from)
        .collect::<Vec<_>>();
    Json(SitesResponse { sites, disabled })
}

/// Read-only view of the access engine's runtime config — what's
/// configured via `--proxy-pool` and `--sessions`, *without* leaking
/// any secrets the operator supplied:
///   - egress entries surface only `(country, kind)` — proxy URLs
///     typically embed credentials (`socks5://user:pass@host:1080`),
///     so we never put them in the response;
///   - sessions surface only their *names* — session header values
///     are cookies / auth tokens that have no business reaching a
///     browser over this HTTP API.
///
/// Editing happens out-of-band: the operator updates the pool / session
/// TOML files and restarts the server. The SPA exposes this view as a
/// read-only panel so an operator can confirm what's loaded without
/// shell access to the server.
pub(super) async fn list_access(State(state): State<AppState>) -> Json<AccessSummary> {
    let egress = state.client.egress_summary();
    let sessions = state
        .client
        .session_names()
        .into_iter()
        .map(|name| SessionName { name })
        .collect();
    Json(AccessSummary { egress, sessions })
}

pub(super) async fn list_scans(
    State(state): State<AppState>,
) -> Result<Json<Vec<ScanListEntry>>, ApiError> {
    // Snapshot the in-memory handles out from under the lock so the
    // per-handle `.finished()` awaits don't serialise on the outer
    // map's read guard.
    let handles: Vec<(ScanId, ScanHandle)> = {
        let scans = state.scans.read().await;
        scans
            .iter()
            .map(|(id, h)| (id.clone(), h.clone()))
            .collect()
    };
    let mut by_id: HashMap<ScanId, ScanListEntry> = HashMap::with_capacity(handles.len());
    for (id, handle) in handles {
        // Saved records can be changed or removed by another process.
        if handle
            .initial()
            .is_some_and(|(_, status)| status == StorageStatus::Saved)
        {
            continue;
        }
        let finished = handle.finished().await;
        let meta = finished.as_ref().and_then(|scan| {
            let (_, storage) = handle.initial()?;
            Some(SnapshotMeta::new(
                &handle.snapshot_for_storage(id.clone(), scan.clone()),
                storage,
            ))
        });
        let partial_execution = if meta.is_none() {
            Some(handle.partial_counts().await)
        } else {
            None
        };
        by_id.insert(
            id.clone(),
            ScanListEntry {
                partial_execution,
                meta,
                scan_id: id,
                username: handle.username().to_owned(),
                site_count: handle.site_count(),
                started_at_ms: handle.created_at_ms(),
                elapsed_ms: finished.as_ref().map_or_else(
                    || u64::try_from(handle.elapsed().as_millis()).unwrap_or(u64::MAX),
                    |scan| scan.elapsed_ms,
                ),
                status: if finished.is_some() {
                    "finished"
                } else if partial_execution
                    .is_some_and(|e| e.status == crate::ExecutionStatus::Interrupted)
                {
                    "cancelled"
                } else {
                    "running"
                },
                summary: finished.map(|f| f.summary),
            },
        );
    }
    // Layer in on-disk archive (older scans evicted from memory).
    // In-memory entries always win — they may still be running.
    if let Some(dir) = &state.scans_dir {
        let dir = dir.clone();
        let (rows, skipped) =
            tokio::task::spawn_blocking(move || crate::history_store::read_summaries(&dir, None))
                .await
                .map_err(|e| ApiError::history(&std::io::Error::other(e)))?
                .map_err(|e| ApiError::history(&e))?;
        if skipped > 0 {
            tracing::warn!(skipped, "invalid or unreadable history entries");
        }
        merge_saved(&mut by_id, rows);
    }
    Ok(Json(sorted_entries(by_id)))
}

pub(super) fn merge_saved(
    by_id: &mut HashMap<ScanId, ScanListEntry>,
    rows: Vec<crate::history_store::Listing>,
) {
    for row in rows {
        by_id
            .entry(row.id.clone())
            .or_insert_with(|| ScanListEntry {
                partial_execution: None,
                meta: Some(SnapshotMeta {
                    execution: row.execution,
                    revision: row.revision,
                    undated: row.created_at_ms.is_none(),
                    summary_mismatch: row.summary_mismatch,
                    integrity: None,
                    storage_status: StorageStatus::Saved,
                }),
                scan_id: row.id,
                username: row.username,
                site_count: row.site_count,
                started_at_ms: row.created_at_ms.unwrap_or_default(),
                elapsed_ms: row.elapsed_ms,
                status: "finished",
                summary: Some(row.summary),
            });
    }
}

pub(super) fn sorted_entries(by_id: HashMap<ScanId, ScanListEntry>) -> Vec<ScanListEntry> {
    let mut entries: Vec<ScanListEntry> = by_id.into_values().collect();
    // Newest first — convenient for a history sidebar.
    entries.sort_by(|a, b| {
        let undated = |entry: &ScanListEntry| entry.meta.as_ref().is_some_and(|meta| meta.undated);
        undated(a).cmp(&undated(b)).then_with(|| {
            crate::persist::history_key(a.started_at_ms, &a.scan_id)
                .cmp(&crate::persist::history_key(b.started_at_ms, &b.scan_id))
        })
    });
    entries
}

pub(super) async fn list_scan_timeline(
    State(state): State<AppState>,
    AxumPath(username): AxumPath<String>,
) -> Result<Json<crate::persist::ScanTimeline>, ApiError> {
    let username = Username::new(username)
        .map_err(|e| ApiError::bad_request("invalid_username", e.to_string()))?;
    let scans = load_finished_scans_for_username(&state, username.as_str()).await?;
    let mut timeline = crate::persist::build_scan_timeline(&scans);
    if timeline.username.is_empty() {
        username.as_str().clone_into(&mut timeline.username);
    }
    Ok(Json(timeline))
}

pub(super) async fn start_scan(
    State(state): State<AppState>,
    Json(req): Json<StartScanRequest>,
) -> Result<Json<StartScanResponse>, ApiError> {
    let username = Username::new(req.username.clone())
        .map_err(|e| ApiError::bad_request("invalid_username", e.to_string()))?;

    let sites = filter_catalog(&state.sites, &req);
    if sites.is_empty() {
        let disabled = disabled_matches(&state.catalog, &req);
        return Err(ApiError::bad_request(
            "empty_site_filter",
            empty_filter_message(disabled.is_empty()),
        )
        .with_disabled_matches(disabled));
    }

    // Validate per-scan egress subset (if any) against the configured
    // pool. Unknown names are rejected at the boundary rather than
    // silently dropping to "no egress matched" — that would make a
    // user-facing typo look like a deeper config problem.
    if !req.egress_names.is_empty() {
        let known: std::collections::HashSet<String> =
            state.client.egress_names().into_iter().collect();
        let bad: Vec<&String> = req
            .egress_names
            .iter()
            .filter(|n| !known.contains(n.as_str()))
            .collect();
        if !bad.is_empty() {
            let names: Vec<&str> = bad.iter().map(|s| s.as_str()).collect();
            return Err(ApiError::bad_request(
                "unknown_egress",
                format!("egress not in pool: {}", names.join(", ")),
            ));
        }
    }

    let mut options = ExecutorOptions::default();
    if let Some(c) = req.concurrency {
        options = options.concurrency(c);
    }
    if let Some(d) = req.deadline_secs {
        options = options.deadline(Duration::from_secs(d));
    }

    let site_count = sites.len();
    let (id, handle, persist_ctx) = prepare_scan(&state, &req, site_count, None);

    // Per-scan client: when egress_names is non-empty, swap the pool
    // for a subset. The new Client shares all other state (throttle,
    // sessions, budgets) with the parent. When egress_names is empty,
    // skip the wrap entirely so the shared default client is re-used.
    let scan_client: Arc<adler_core::Client> = if req.egress_names.is_empty() {
        state.client.clone()
    } else {
        Arc::new(state.client.with_egress_subset(&req.egress_names))
    };

    let work = crate::scan::worker(
        handle.clone(),
        scan_client,
        Arc::from(sites.into_boxed_slice()),
        username,
        options,
        persist_ctx,
    );
    state.admit(id.clone(), handle, None, Some(work)).await?;

    Ok(Json(StartScanResponse {
        scan_id: id,
        username: req.username,
        site_count,
    }))
}

/// Cancel an in-flight scan and replace it with a successor driven by
/// a new filter, carrying over outcomes for sites the two filters share.
///
/// Outcomes already on disk for the old scan stay there; nothing about
/// the historic record is rewritten. The new scan is a fresh entry in
/// `state.scans` with its own id. A finished scan can't be refiltered —
/// just call `POST /api/scan` to start a fresh one instead.
pub(super) async fn refilter_scan(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
    Json(req): Json<RefilterRequest>,
) -> Result<Json<RefilterResponse>, ApiError> {
    let prev_id = ScanId::from(id);
    let prev_handle = state
        .get_scan(&prev_id)
        .await
        .ok_or_else(|| ApiError::not_found("scan_not_found", "no scan with that ID"))?;

    if prev_handle.is_cancelled() {
        return Err(ApiError::cancelled());
    }
    if prev_handle.is_finished_now() {
        return Err(ApiError::bad_request(
            "scan_finished",
            "scan has already finished; start a new one with POST /api/scan",
        ));
    }

    // Pre-validate egress subset against the live pool. Same boundary
    // check as `start_scan`; rejecting a typo before cancelling the
    // running scan avoids "operator clicks Apply, scan dies, then sees
    // the error" surprise.
    if !req.egress_names.is_empty() {
        let known: std::collections::HashSet<String> =
            state.client.egress_names().into_iter().collect();
        let bad: Vec<&String> = req
            .egress_names
            .iter()
            .filter(|n| !known.contains(n.as_str()))
            .collect();
        if !bad.is_empty() {
            let names: Vec<&str> = bad.iter().map(|s| s.as_str()).collect();
            return Err(ApiError::bad_request(
                "unknown_egress",
                format!("egress not in pool: {}", names.join(", ")),
            ));
        }
    }

    // Resolve new filter against the catalog.
    let mut start_shape = StartScanRequest::from(&req);
    let new_sites = filter_catalog(&state.sites, &start_shape);
    if new_sites.is_empty() {
        let disabled = disabled_matches(&state.catalog, &start_shape);
        return Err(ApiError::bad_request(
            "empty_site_filter",
            empty_filter_message(disabled.is_empty()),
        )
        .with_disabled_matches(disabled));
    }

    // Snapshot the predecessor's outcomes; partition by whether the
    // site is still in the new filter. Sites in both → carried over;
    // sites in the new filter but not yet probed → spawn task probes
    // them; sites only in the old filter → dropped (the operator
    // narrowed scope deliberately).
    let prev_outcomes = prev_handle.outcomes_snapshot().await;
    let new_site_names: std::collections::HashSet<String> =
        new_sites.iter().map(|s| s.name.clone()).collect();
    let carried: Vec<adler_core::CheckOutcome> = prev_outcomes
        .into_iter()
        .filter(|o| new_site_names.contains(&o.site))
        .map(|mut row| {
            row.confidence.origin = adler_core::ObservationOrigin::Reused;
            row
        })
        .collect();
    let carried_names: std::collections::HashSet<String> =
        carried.iter().map(|o| o.site.clone()).collect();
    let sites_to_probe: Vec<Site> = new_sites
        .iter()
        .filter(|s| !carried_names.contains(&s.name))
        .cloned()
        .collect();

    // Apply per-scan executor knobs.
    let mut options = ExecutorOptions::default();
    if let Some(c) = req.concurrency {
        options = options.concurrency(c);
    }
    if let Some(d) = req.deadline_secs {
        options = options.deadline(Duration::from_secs(d));
    }

    start_shape.username = prev_handle.username().to_owned();
    let username = Username::new(start_shape.username.clone())
        .map_err(|e| ApiError::bad_request("invalid_username", e.to_string()))?;

    let site_count = new_sites.len();
    let (id, handle, persist_ctx) =
        prepare_scan(&state, &start_shape, site_count, Some(prev_id.clone()));

    // Pre-populate the new handle with the carried-over outcomes so a
    // subscriber that connects after the refilter sees them
    // immediately via the same `index N appended` events the
    // executor produces.
    handle.extend_outcomes(carried.clone()).await;

    let scan_client: Arc<adler_core::Client> = if req.egress_names.is_empty() {
        state.client.clone()
    } else {
        Arc::new(state.client.with_egress_subset(&req.egress_names))
    };

    let work = crate::scan::worker(
        handle.clone(),
        scan_client,
        Arc::from(sites_to_probe.into_boxed_slice()),
        username,
        options,
        persist_ctx,
    );
    state
        .admit(id.clone(), handle, Some(&prev_id), Some(work))
        .await?;

    Ok(Json(RefilterResponse {
        scan_id: id,
        derived_from: prev_id,
        carried_outcomes: carried.len(),
        site_count,
    }))
}

fn disabled_matches(catalog: &[Site], req: &StartScanRequest) -> Vec<DisabledSiteSummary> {
    super::filter::disabled_matches(catalog, req)
        .iter()
        .map(DisabledSiteSummary::from)
        .collect()
}

fn prepare_scan(
    state: &AppState,
    req: &StartScanRequest,
    site_count: usize,
    derived_from: Option<ScanId>,
) -> (ScanId, ScanHandle, Option<PersistContext>) {
    let id = ScanId::new();
    let handle = ScanHandle::new_with_context(
        req.username.clone(),
        site_count,
        site_count.max(64),
        Some(request_context(req, state, derived_from)),
    );
    let persist_ctx = state.scans_dir.as_ref().map(|dir| PersistContext {
        scan_id: id.clone(),
        dir: dir.clone(),
    });
    (id, handle, persist_ctx)
}

fn request_context(
    req: &StartScanRequest,
    state: &AppState,
    derived_from: Option<ScanId>,
) -> ScanRequestContext {
    // Embedders may supply a diagnostics catalog containing only parked
    // sites. Count enabled entries from the actual startup scan view.
    let parked = state.catalog.iter().filter(|site| site.disabled).count();
    ScanRequestContext {
        catalog_size: Some(state.sites.len() + parked),
        username: req.username.clone(),
        derived_from,
        only: req.only.clone(),
        exclude: req.exclude.clone(),
        tag: req.tag.clone(),
        exclude_tag: req.exclude_tag.clone(),
        top: req.top,
        nsfw: req.nsfw,
        concurrency: req.concurrency.map(std::num::NonZeroUsize::get),
        deadline_secs: req.deadline_secs,
        egress_names: req.egress_names.clone(),
        disabled_matches: super::filter::disabled_matches(&state.catalog, req)
            .iter()
            .map(PersistedDisabledMatch::from)
            .collect(),
    }
}

fn empty_filter_message(disabled_empty: bool) -> &'static str {
    if disabled_empty {
        "no sites match the requested filter"
    } else {
        "no enabled sites match the requested filter"
    }
}

pub(super) async fn get_scan(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
) -> Result<Json<ScanSnapshot>, ApiError> {
    let scan_id = ScanId::from(id);
    if let Some(scan) = state.get_scan(&scan_id).await
        && !scan.is_finished_now()
    {
        let username = scan.username().to_owned();
        let site_count = scan.site_count();
        let elapsed_ms = u64::try_from(scan.elapsed().as_millis()).unwrap_or(u64::MAX);
        let (execution, partial) = scan.partial_snapshot().await;
        return Ok(Json(
            if execution.status == crate::ExecutionStatus::Interrupted {
                ScanSnapshot::Cancelled {
                    username,
                    site_count,
                    elapsed_ms,
                    execution,
                    partial,
                }
            } else {
                ScanSnapshot::Running {
                    username,
                    site_count,
                    elapsed_ms,
                    execution,
                    partial,
                }
            },
        ));
    }
    let (mut ps, storage) = load_current(&state, &scan_id).await?;
    let meta = SnapshotMeta::new(&ps, storage);
    apply_context(state.scans_dir.as_deref(), &mut ps, storage).await?;
    Ok(Json(ScanSnapshot::Finished {
        username: ps.username.clone(),
        site_count: ps.site_count,
        done: Done {
            history_unavailable: false,
            meta,
            finished: ps.into(),
        },
    }))
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct ReportQuery {
    #[serde(default)]
    redacted: bool,
    format: Option<String>,
}

pub(super) async fn get_scan_report(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
    Query(query): Query<ReportQuery>,
) -> Result<Response, ApiError> {
    let format = ReportResponseFormat::parse(query.format.as_deref())?;
    let scan_id = ScanId::from(id);
    let (scan, storage) = load_current(&state, &scan_id).await?;
    let report = match storage {
        StorageStatus::Saved => {
            let dir = state.scans_dir.clone().ok_or(EditError::Missing)?;
            let (report, skipped) =
                tokio::task::spawn_blocking(move || crate::history_store::saved_report(&dir, scan))
                    .await
                    .map_err(|e| ApiError::history(&std::io::Error::other(e)))?
                    .map_err(|e| ApiError::history(&e))?;
            if skipped > 0 {
                tracing::warn!(skipped, "invalid or unreadable history entries");
            }
            report
        }
        // A failed write must remain exportable even if the directory is unavailable.
        StorageStatus::WriteFailed => crate::persist::build_investigation_report(scan, &[]),
        StorageStatus::Ephemeral => {
            let related = load_finished_scans_for_username(&state, &scan.username).await?;
            crate::persist::build_investigation_report(scan, &related)
        }
    };

    if query.redacted {
        let summary = crate::RedactedReport::from(&report);
        return Ok(match format {
            ReportResponseFormat::Json => Json(summary).into_response(),
            ReportResponseFormat::Markdown => (
                [(header::CONTENT_TYPE, "text/markdown; charset=utf-8")],
                summary.markdown(),
            )
                .into_response(),
            ReportResponseFormat::Html => (
                [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
                summary.html(),
            )
                .into_response(),
        });
    }
    Ok(match format {
        ReportResponseFormat::Json => Json(report).into_response(),
        ReportResponseFormat::Markdown => (
            [(header::CONTENT_TYPE, "text/markdown; charset=utf-8")],
            render_investigation_report_markdown(&report),
        )
            .into_response(),
        ReportResponseFormat::Html => (
            [(header::CONTENT_TYPE, "text/html; charset=utf-8")],
            render_investigation_report_html(&report),
        )
            .into_response(),
    })
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ReportResponseFormat {
    Json,
    Markdown,
    Html,
}

impl ReportResponseFormat {
    fn parse(value: Option<&str>) -> Result<Self, ApiError> {
        match value.unwrap_or("json") {
            "json" => Ok(Self::Json),
            "markdown" => Ok(Self::Markdown),
            "html" => Ok(Self::Html),
            _ => Err(ApiError::bad_request(
                "invalid_report_format",
                "report format must be json, markdown, or html",
            )),
        }
    }
}

pub(super) async fn diff_scans(
    State(state): State<AppState>,
    AxumPath((from, to)): AxumPath<(String, String)>,
) -> Result<Json<crate::persist::ScanDiff>, ApiError> {
    let from_id = ScanId::from(from);
    let to_id = ScanId::from(to);
    let previous = load_finished_scan(&state, &from_id).await?;
    let current = load_finished_scan(&state, &to_id).await?;
    Ok(Json(crate::persist::diff_scans(&previous, &current)))
}

async fn load_finished_scans_for_username(
    state: &AppState,
    username: &str,
) -> Result<Vec<PersistedScan>, ApiError> {
    let handles: Vec<(ScanId, ScanHandle)> = {
        let scans = state.scans.read().await;
        scans
            .iter()
            .map(|(id, handle)| (id.clone(), handle.clone()))
            .collect()
    };
    let mut by_id: HashMap<ScanId, PersistedScan> = HashMap::with_capacity(handles.len());

    for (id, handle) in handles {
        if handle.username() != username
            || handle
                .initial()
                .is_some_and(|(_, status)| status == StorageStatus::Saved)
        {
            continue;
        }
        if let Some(finished) = handle.finished().await {
            by_id.insert(id.clone(), handle.snapshot_for_storage(id, finished));
        }
    }

    if let Some(dir) = &state.scans_dir {
        for scan in crate::persist::try_load_all(dir)
            .await
            .map_err(|e| ApiError::history(&e))?
        {
            if scan.username == username {
                by_id.entry(scan.scan_id.clone()).or_insert(scan);
            }
        }
    }

    Ok(by_id.into_values().collect())
}

async fn load_finished_scan(state: &AppState, scan_id: &ScanId) -> Result<PersistedScan, ApiError> {
    Ok(load_current(state, scan_id).await?.0)
}

async fn load_current(
    state: &AppState,
    scan_id: &ScanId,
) -> Result<(PersistedScan, StorageStatus), ApiError> {
    if let Some(scan) = state.get_scan(scan_id).await {
        if scan.is_cancelled() {
            return Err(ApiError::cancelled());
        }
        let Some((_, storage)) = scan.initial() else {
            return Err(ApiError::bad_request(
                "scan_not_finished",
                "scan is still running",
            ));
        };
        if storage != StorageStatus::Saved {
            let finished = scan.finished().await.ok_or(EditError::Missing)?;
            return Ok((
                scan.snapshot_for_storage(scan_id.clone(), finished),
                storage,
            ));
        }
    }
    let dir = state.scans_dir.as_ref().ok_or(EditError::Missing)?;
    let scan = crate::persist::try_load(dir, scan_id)
        .await
        .map_err(|e| ApiError::history(&e))?
        .ok_or(EditError::Missing)?;
    Ok((scan, StorageStatus::Saved))
}

async fn apply_context(
    history_dir: Option<&PathBuf>,
    scan: &mut PersistedScan,
    storage: StorageStatus,
) -> Result<(), ApiError> {
    if storage == StorageStatus::Saved
        && let Some(dir) = history_dir
    {
        let history = crate::persist::overlay_history(dir, scan)
            .await
            .map_err(|e| ApiError::history(&e))?;
        crate::persist::apply_historical_confidence_overlay(scan, &history);
    }
    Ok(())
}

/// Boxed alias used by [`stream_scan`] to unify two same-Item streams
/// (live broadcast vs. on-disk replay) under a single return type.
type SseStream = std::pin::Pin<Box<dyn Stream<Item = Result<Event, Infallible>> + Send>>;

pub(super) async fn retry_site(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
    Json(req): Json<RetryRequest>,
) -> Result<Json<RetryResponse>, ApiError> {
    let scan_id = ScanId::from(id);

    let site = state
        .sites
        .iter()
        .find(|s| s.name.eq_ignore_ascii_case(&req.site))
        .cloned()
        .ok_or_else(|| {
            ApiError::bad_request("site_not_in_catalog", "site not in current catalog")
        })?;

    let (scan, storage) = load_current(&state, &scan_id).await?;
    let base = scan.revision();
    if req.revision.is_some_and(|revision| revision != base) {
        return Err(EditError::Conflict.into());
    }

    let index = scan.row_index(&site.name)?;
    let username = Username::new(scan.username)
        .map_err(|e| ApiError::bad_request("invalid_username", e.to_string()))?;
    // Display names can be reused. Custom rules have no bundled identity,
    // so also check the original destination before making a request.
    let saved = &scan.outcomes[index];
    if saved.provenance.as_ref() != site.rule_provenance() || saved.url != site.url_for(&username) {
        return Err(ApiError::bad_request(
            "retry_rule_mismatch",
            "saved and current site rules differ, start a new scan",
        ));
    }
    let row = state.client.check(&site, &username).await;
    let updated = if storage == StorageStatus::Saved {
        let dir = state.scans_dir.as_ref().ok_or(EditError::Missing)?;
        if let Some(handle) = state.get_scan(&scan_id).await {
            handle.edit_saved(dir, scan_id, base, row).await?
        } else {
            crate::commit::retry(dir, scan_id, base, row).await?
        }
    } else {
        // Hold membership through publication so eviction cannot silently
        // turn a retry into an edit of a detached handle.
        let scans = state.scans.read().await;
        let handle = scans.get(&scan_id).ok_or(EditError::Missing)?;
        let updated = handle.replace_outcome(scan_id, &base, row).await?;
        drop(scans);
        updated
    };

    Ok(Json(RetryResponse {
        meta: SnapshotMeta::new(&updated, storage),
        outcome: updated.outcomes[index].clone(),
        identity_clusters: updated.identity_clusters,
    }))
}

pub(super) async fn stream_scan(
    State(state): State<AppState>,
    AxumPath(id): AxumPath<String>,
) -> Result<Sse<KeepAliveStream<SseStream>>, ApiError> {
    let scan_id = ScanId::from(id);
    let stream: SseStream = if let Some(scan) = state.get_scan(&scan_id).await
        && !scan.is_finished_now()
    {
        Box::pin(scan_event_stream(scan_id, scan, state.scans_dir.clone()))
    } else {
        // Pin a single immutable revision before yielding the first row.
        let (mut ps, storage) = load_current(&state, &scan_id).await?;
        let meta = SnapshotMeta::new(&ps, storage);
        apply_context(state.scans_dir.as_deref(), &mut ps, storage).await?;
        Box::pin(persisted_event_stream(
            ps.username.clone(),
            Done {
                history_unavailable: false,
                meta,
                finished: ps.into(),
            },
        ))
    };
    Ok(Sse::new(stream).keep_alive(KeepAlive::new()))
}

fn persisted_event_stream(
    username: String,
    done: Done,
) -> impl Stream<Item = Result<Event, Infallible>> + Send {
    stream! {
        yield Ok(Event::default().event("start").json_data(StartEvent { username }).unwrap_or_default());
        for row in &done.finished.outcomes {
            yield Ok(outcome_event(row));
        }
        yield Ok(Event::default().event("done").json_data(&done).unwrap_or_default());
    }
}

/// Build the per-subscription SSE event stream.
///
/// Replay and follow outcomes after `start`. The final event is either
/// `done` with a complete aggregate or `cancelled` without one. Clients
/// must close their `EventSource` for either event to avoid reconnects.
fn scan_event_stream(
    id: ScanId,
    scan: ScanHandle,
    history_dir: Option<Arc<PathBuf>>,
) -> impl Stream<Item = Result<Event, Infallible>> {
    stream! {
        yield Ok(Event::default()
            .event("start")
            .json_data(StartEvent { username: scan.username().to_owned() })
            .unwrap_or_default());

        // Subscribe before replay. Notifications are hints: a snapshot
        // can already contain the row, including after a lagged receiver.
        let mut rx = scan.subscribe();
        let mut last_index = 0;
        loop {
            let snap = scan.live_suffix(last_index).await;
            for outcome in &snap {
                yield Ok(outcome_event(outcome));
            }
            last_index += snap.len();
            tokio::select! {
                biased;
                () = scan.wait_done() => break,
                recv = rx.recv() => match recv {
                    Ok(_) | Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => {},
                    Err(tokio::sync::broadcast::error::RecvError::Closed) => break,
                }
            }
        }

        // Emit any outcomes the live loop missed (shouldn't happen in
        // practice, but cheap insurance).
        let final_snap = scan.live_suffix(last_index).await;
        for outcome in &final_snap {
            yield Ok(outcome_event(outcome));
        }

        if let Some((mut snapshot, storage)) = scan.terminal_snapshot(id) {
            // Live row events are provisional. Pin the revision before the
            // same history overlay applied on reconnect and after restart.
            let meta = SnapshotMeta::new(&snapshot, storage);
            let history_unavailable = apply_context(history_dir.as_deref(), &mut snapshot, storage).await.is_err();
            let done = Done { meta, history_unavailable, finished: snapshot.into() };
            yield Ok(Event::default()
                .event("done")
                .json_data(&done)
                .unwrap_or_default());
        } else if scan.is_cancelled() {
            let (execution, partial) = scan.partial_snapshot().await;
            yield Ok(Event::default().event("cancelled").json_data(serde_json::json!({
                "execution": execution, "partial": partial
            })).unwrap_or_default());
        }
    }
}

fn outcome_event(outcome: &adler_core::CheckOutcome) -> Event {
    Event::default()
        .event("outcome")
        .json_data(outcome)
        .unwrap_or_default()
}

#[cfg(test)]
mod stream_tests {
    use super::*;
    use futures::StreamExt;

    /// Poll the fast stream once per row. A second client falls behind
    /// a one-element ring buffer and must catch up from the same revision.
    async fn copies_for(size: usize) -> usize {
        let scan = ScanHandle::new("fixture", size, 1);
        let id = ScanId::new();
        let subscribe = || {
            Sse::new(scan_event_stream(id.clone(), scan.clone(), None))
                .into_response()
                .into_body()
                .into_data_stream()
        };
        let mut fast = subscribe();
        let mut slow = subscribe();
        for stream in [&mut fast, &mut slow] {
            let bytes = stream.next().await.unwrap().unwrap();
            assert!(bytes.starts_with(b"event: start"));
        }

        let mut rows = Vec::new();
        for index in 0..size {
            let mut row: adler_core::CheckOutcome = serde_json::from_value(serde_json::json!({
                "site":format!("fixture{index}"), "url":"https://example.invalid",
                "kind":"found", "elapsed_ms":1
            }))
            .unwrap();
            row.refresh_confidence();
            rows.push(row.clone());
            scan.extend_outcomes(vec![row]).await;
            let bytes = fast.next().await.unwrap().unwrap();
            let expected = format!(
                "event: outcome\ndata: {}\n\n",
                serde_json::to_string(&rows[index]).unwrap()
            );
            assert_eq!(bytes.as_ref(), expected.as_bytes());
            if index == 0 {
                assert_eq!(slow.next().await.unwrap().unwrap(), bytes);
            }
        }
        scan.publish(crate::FinishedScan::from_outcomes(
            "fixture",
            rows.clone(),
            10,
        ))
        .await;
        for row in &rows[1..] {
            let bytes = slow.next().await.unwrap().unwrap();
            let expected = format!(
                "event: outcome\ndata: {}\n\n",
                serde_json::to_string(row).unwrap()
            );
            assert_eq!(bytes.as_ref(), expected.as_bytes());
        }
        for stream in [&mut fast, &mut slow] {
            let bytes = stream.next().await.unwrap().unwrap();
            let data = std::str::from_utf8(&bytes)
                .unwrap()
                .strip_prefix("event: done\ndata: ")
                .unwrap();
            let done: serde_json::Value = serde_json::from_str(data).unwrap();
            assert_eq!(done["outcomes"], serde_json::json!(rows));
            assert!(stream.next().await.is_none());
        }
        scan.stream_copies()
    }

    #[tokio::test]
    async fn two_live_subscriptions_copy_only_new_rows_and_one_terminal_snapshot() {
        let small = copies_for(32).await;
        let large = copies_for(64).await;
        assert_eq!(small, 2 * (32 + 32));
        assert_eq!(large, 2 * small);
    }
}
