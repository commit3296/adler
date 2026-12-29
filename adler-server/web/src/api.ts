// Typed wrappers around the `adler-server` HTTP API.
//
// Everything goes through the same `fetch` helper so error handling
// is uniform: server-emitted `{ error, message }` envelopes throw
// `ApiClientError` with both fields preserved.

import type {
    AccessResponse,
    CatalogCoverage,
    CancelledScan,
    CheckOutcome,
    DisabledSiteSummary,
    FinishedScan,
    InvestigationReport,
    RefilterBody,
    RefilterResponse,
    RetryResponse,
    ScanDiff,
    ScanListEntry,
    ScanSnapshot,
    SiteSummary,
    SitesResponse,
    StartScanBody,
    StartScanResponse,
} from "./types";

export type ReportFormat = "json" | "markdown" | "html";

export class ApiClientError extends Error {
    code: string;
    disabledMatches: DisabledSiteSummary[];
    constructor(
        code: string,
        message: string,
        disabledMatches: DisabledSiteSummary[] = [],
    ) {
        super(message);
        this.code = code;
        this.disabledMatches = disabledMatches;
        this.name = "ApiClientError";
    }
}

async function request<T>(input: string, init?: RequestInit): Promise<T> {
    const r = await fetch(input, init);
    if (!r.ok) {
        const body = (await r.json().catch(() => null)) as
            | { error?: string; message?: string }
            | null;
        throw new ApiClientError(
            body?.error ?? "http_error",
            body?.message ?? r.statusText,
            Array.isArray((body as { disabled_matches?: unknown } | null)?.disabled_matches)
                ? ((body as { disabled_matches: DisabledSiteSummary[] }).disabled_matches)
                : [],
        );
    }
    return (await r.json()) as T;
}

async function sites(): Promise<SitesResponse> {
    const payload = await request<SitesResponse | SiteSummary[]>("/api/sites");
    if (Array.isArray(payload)) return { sites: payload, disabled: [] };
    return {
        sites: payload.sites ?? [],
        disabled: payload.disabled ?? [],
    };
}

export const api = {
    health: () => request<{ ok: boolean; version: string }>("/api/health"),
    sites,
    coverage: ({ only, exclude, tag, exclude_tag, top, nsfw }: RefilterBody) =>
        request<CatalogCoverage>("/api/coverage", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ only, exclude, tag, exclude_tag, top, nsfw }),
        }),
    access: () => request<AccessResponse>("/api/access"),
    scans: () => request<ScanListEntry[]>("/api/scans"),
    scanDiff: (from: string, to: string) =>
        request<ScanDiff>(`/api/scans/${from}/diff/${to}`),
    scan: (id: string) => request<ScanSnapshot>(`/api/scan/${id}`),
    reportUrl: (id: string, format: ReportFormat = "json", redacted = false) =>
        `/api/scan/${encodeURIComponent(id)}/report?format=${format}${redacted ? "&redacted=true" : ""}`,
    investigationReport: (id: string) =>
        request<InvestigationReport>(api.reportUrl(id, "json")),
    startScan: (body: StartScanBody) =>
        request<StartScanResponse>("/api/scan", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }),
    retrySite: (id: string, site: string, revision?: string) =>
        request<RetryResponse>(`/api/scan/${id}/retry`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ site, revision }),
        }),
    refilterScan: (id: string, body: RefilterBody) =>
        request<RefilterResponse>(`/api/scan/${id}/refilter`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        }),
};

export interface SseHandlers {
    onStart?: (data: { username: string }) => void;
    onOutcome: (outcome: CheckOutcome) => void;
    onDone: (finished: FinishedScan) => void;
    onCancelled?: (data?: CancelledScan) => void;
    onError?: () => void;
}

function validRows(rows: CheckOutcome[]) {
    return Array.isArray(rows) && rows.every(row =>
        typeof row?.site === "string" && typeof row.url === "string" &&
        ["found", "not_found", "uncertain"].includes(row.kind));
}

/// Subscribe to a scan's Server-Sent Events stream. Returns a `close`
/// function that detaches the source.
export function streamScan(id: string, h: SseHandlers): () => void {
    const src = new EventSource(`/api/scan/${id}/stream`);
    let closed = false;
    function close() {
        closed = true;
        src.close();
    }
    function error() {
        if (closed) return;
        close();
        h.onError?.();
    }
    src.addEventListener("start", (ev) => {
        if (closed) return;
        try {
            h.onStart?.(JSON.parse((ev as MessageEvent).data));
        } catch {
            // The start event is informational.
        }
    });
    src.addEventListener("outcome", (ev) => {
        if (closed) return;
        try {
            h.onOutcome(JSON.parse((ev as MessageEvent).data));
        } catch {
            // The terminal snapshot supplies the authoritative rows.
        }
    });
    src.addEventListener("done", (ev) => {
        if (closed) return;
        let data: FinishedScan;
        try {
            data = JSON.parse((ev as MessageEvent).data);
            if (!validRows(data.outcomes) || !data.summary || !Number.isFinite(data.elapsed_ms)) return error();
            const counts = { found: 0, uncertain: 0, not_found: 0 };
            for (const row of data.outcomes) counts[row.kind]++;
            if (data.summary.found !== counts.found || data.summary.uncertain !== counts.uncertain ||
                data.summary.not_found !== counts.not_found) return error();
        } catch {
            return error();
        }
        close();
        h.onDone(data);
    });
    src.addEventListener("cancelled", (ev) => {
        if (closed) return;
        let data: CancelledScan;
        try {
            data = JSON.parse((ev as MessageEvent).data);
            if (!data || typeof data !== "object" || Array.isArray(data) ||
                (data.partial !== undefined && !validRows(data.partial)) ||
                (data.execution !== undefined && !data.partial)) return error();
        } catch {
            return error();
        }
        close();
        h.onCancelled?.(data);
    });
    src.addEventListener("error", error);
    return close;
}
