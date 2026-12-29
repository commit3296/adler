import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiClientError, api, streamScan } from "./api";
import type {
    CheckOutcome,
    FinishedScan,
    InvestigationReport,
    StartScanBody,
} from "./types";

const jsonHeaders = { "Content-Type": "application/json" };

function okJson(body: unknown): Response {
    return new Response(JSON.stringify(body), {
        status: 200,
        headers: jsonHeaders,
    });
}

function failJson(status: number, body: unknown, statusText = "Bad Request"): Response {
    return new Response(JSON.stringify(body), {
        status,
        statusText,
        headers: jsonHeaders,
    });
}

function jsonBody(init: RequestInit | undefined): unknown {
    expect(init?.body).toEqual(expect.any(String));
    return JSON.parse(init!.body as string);
}

function fullOutcome(): CheckOutcome {
    return {
        site: "GitHub",
        url: "https://github.com/alice",
        kind: "found",
        elapsed_ms: 11,
        evidence: ["HTTP 200 (status_found)"],
        profile_evidence: [
            {
                kind: "external_link",
                field: "website",
                value: "https://alice.dev",
                source: {
                    site: "GitHub",
                    url: "https://github.com/alice",
                    origin: "extractor",
                    observed_at_ms: 1781192451000,
                    access_path: {
                        transport: "browser",
                        escalated: true,
                        authenticated: true,
                    },
                },
            },
            {
                kind: "username",
                value: "alice",
                source: {
                    site: "GitHub",
                    url: "https://github.com/alice",
                    origin: "signal",
                    observed_at_ms: 1781192451000,
                    access_path: {
                        transport: "browser",
                        escalated: true,
                        authenticated: true,
                    },
                },
            },
        ],
        confidence: {
            score: 95,
            label: "high",
            reasons: [
                { kind: "found_by_signal" },
                { kind: "signal_evidence", count: 1 },
                { kind: "profile_metadata_extracted", count: 1 },
                { kind: "exact_username_match", count: 1 },
                { kind: "historical_consistency", count: 2 },
                { kind: "browser_transport" },
                { kind: "escalated_transport" },
            ],
        },
        transport: "browser",
        escalations: 1,
    };
}

function finishedScan(): FinishedScan {
    const outcome = fullOutcome();
    return {
        summary: { found: 1, not_found: 0, uncertain: 0 },
        outcomes: [outcome],
        elapsed_ms: 25,
        identity_clusters: [
            {
                id: "identity-0001",
                confidence: 90,
                uncertain: false,
                reasons: [
                    {
                        kind: "shared_external_link",
                        value: "https://alice.dev/",
                    },
                ],
                members: [
                    {
                        site: "GitHub",
                        username: "alice",
                        url: "https://github.com/alice",
                        evidence: outcome.profile_evidence,
                        confidence: outcome.confidence!,
                        observed_at_ms: 1781192451000,
                    },
                ],
            },
        ],
    };
}

function investigationReport(): InvestigationReport {
    const finished = finishedScan();
    return {
        schema_version: 2,
        username: "alice",
        summary: {
            total: 1,
            found: 1,
            not_found: 0,
            uncertain: 0,
            high_confidence_found: 1,
            found_with_profile_evidence: 1,
            profile_evidence_items: 2,
            identity_clusters: 1,
            uncertain_identity_clusters: 0,
            clustered_profiles: 1,
            timeline_events: 1,
            disabled_sites: 0,
        },
        found_accounts: [
            {
                site: "GitHub",
                url: "https://github.com/alice",
                confidence: finished.outcomes[0]!.confidence!,
                signal_evidence: ["HTTP 200 (status_found)"],
                profile_evidence: finished.outcomes[0]!.profile_evidence,
                cluster_ids: ["identity-0001"],
                transport: "browser",
                escalations: 1,
                elapsed_ms: 11,
            },
        ],
        high_confidence_accounts: [
            {
                site: "GitHub",
                url: "https://github.com/alice",
                confidence: finished.outcomes[0]!.confidence!,
                profile_evidence: finished.outcomes[0]!.profile_evidence,
                cluster_ids: ["identity-0001"],
                elapsed_ms: 11,
            },
        ],
        evidence_table: [
            {
                site: "GitHub",
                url: "https://github.com/alice",
                kind: "external_link",
                field: "website",
                value: "https://alice.dev",
                source: finished.outcomes[0]!.profile_evidence![0]!.source,
            },
        ],
        identity_clusters: finished.identity_clusters,
        timeline: [
            {
                kind: "added_found",
                site: "GitHub",
                scan_id: "scan_1",
                observed_at_ms: 1781192451000,
                detail: "new found",
            },
        ],
        limitations: [],
    };
}

describe("adler-server HTTP API contract", () => {
    let fetchMock: ReturnType<typeof vi.fn>;

    beforeEach(() => {
        fetchMock = vi.fn().mockResolvedValue(okJson({ ok: true }));
        vi.stubGlobal("fetch", fetchMock);
    });

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it("maps read endpoints to the documented /api routes", async () => {
        fetchMock
            .mockResolvedValueOnce(okJson({ ok: true, version: "0.12.2" }))
            .mockResolvedValueOnce(okJson({ sites: [], disabled: [] }))
            .mockResolvedValueOnce(okJson({ egress: [], sessions: [] }))
            .mockResolvedValueOnce(okJson([]))
            .mockResolvedValueOnce(
                okJson({
                    from_scan_id: "old",
                    to_scan_id: "new",
                    added_found: [],
                    removed_found: [],
                    verdict_changes: [],
                    evidence_changes: [],
                }),
            )
            .mockResolvedValueOnce(
                okJson({
                    status: "running",
                    username: "alice",
                    site_count: 1,
                    elapsed_ms: 7,
                    partial: [],
                }),
            )
            .mockResolvedValueOnce(okJson(investigationReport()));

        await api.health();
        expect(await api.sites()).toEqual({ sites: [], disabled: [] });
        await api.access();
        await api.scans();
        await api.scanDiff("old", "new");
        await api.scan("scan_123");
        await api.investigationReport("scan_123");

        expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
            "/api/health",
            "/api/sites",
            "/api/access",
            "/api/scans",
            "/api/scans/old/diff/new",
            "/api/scan/scan_123",
            "/api/scan/scan_123/report?format=json",
        ]);
        expect(fetchMock.mock.calls.every(([, init]) => init === undefined)).toBe(
            true,
        );
    });

    it("builds report export URLs for browser downloads", () => {
        expect(api.reportUrl("scan_1", "json")).toBe(
            "/api/scan/scan_1/report?format=json",
        );
        expect(api.reportUrl("scan 1", "markdown")).toBe(
            "/api/scan/scan%201/report?format=markdown",
        );
        expect(api.reportUrl("scan_1", "html")).toBe(
            "/api/scan/scan_1/report?format=html",
        );
    });

    it("accepts direct InvestigationReport JSON from the report endpoint", async () => {
        const report = investigationReport();
        fetchMock.mockResolvedValueOnce(okJson(report));

        const response = await api.investigationReport("scan_1");

        expect(response).toEqual(report);
        expect(response.identity_clusters?.[0]?.id).toBe("identity-0001");
        expect(response.evidence_table?.[0]?.source.access_path?.transport).toBe(
            "browser",
        );
    });

    it("keeps the private v6 selection separate from returned rows", async () => {
        const report: InvestigationReport = {
            ...investigationReport(),
            schema_version: 6,
            history_directory_skipped: 2,
            execution: {
                selected: 100, excluded: null, completed: 1, unresolved: 0,
                unreturned: 99, cancelled: 0, status: "incomplete",
            },
        };
        fetchMock.mockResolvedValueOnce(okJson(report));
        const response = await api.investigationReport("scan_1");
        expect(response.summary.total).toBe(1);
        expect(response.execution).toEqual(report.execution);
        expect(response.history_directory_skipped).toBe(2);
    });

    it("accepts the legacy /api/sites array shape", async () => {
        fetchMock.mockResolvedValueOnce(
            okJson([{ name: "GitHub", url: "https://github.com/{username}", tags: [] }]),
        );

        await expect(api.sites()).resolves.toEqual({
            sites: [{ name: "GitHub", url: "https://github.com/{username}", tags: [] }],
            disabled: [],
        });
    });

    it("only sends site filters for a coverage preview", async () => {
        const body: StartScanBody = {
            username: "private", top: 5, tag: ["dev"], exclude_tag: ["gaming"],
            egress_names: ["private pool"], concurrency: 3, deadline_secs: 10,
        };
        fetchMock.mockResolvedValueOnce(okJson({}));
        await api.coverage(body);
        expect(fetchMock).toHaveBeenCalledWith("/api/coverage", expect.objectContaining({ method: "POST" }));
        expect(jsonBody(fetchMock.mock.calls[0][1])).toEqual({
            top: 5, tag: ["dev"], exclude_tag: ["gaming"],
        });
    });

    it("serializes write endpoints with JSON bodies accepted by adler-server", async () => {
        const scanBody: StartScanBody = {
            username: "alice",
            tag: ["coding"],
            exclude_tag: ["bot-protected"],
            top: 10,
            nsfw: false,
            concurrency: 4,
            deadline_secs: 15,
            egress_names: ["corp-de"],
        };

        fetchMock
            .mockResolvedValueOnce(
                okJson({ scan_id: "scan_1", username: "alice", site_count: 3 }),
            )
            .mockResolvedValueOnce(
                okJson({
                    outcome: {
                        site: "GitHub",
                        url: "https://github.com/alice",
                        kind: "found",
                        elapsed_ms: 11,
                    },
                }),
            )
            .mockResolvedValueOnce(
                okJson({
                    scan_id: "scan_2",
                    derived_from: "scan_1",
                    carried_outcomes: 1,
                    site_count: 2,
                }),
            );

        await api.startScan(scanBody);
        await api.retrySite("scan_1", "GitHub");
        await api.refilterScan("scan_1", {
            tag: ["social"],
            exclude: ["GitLab"],
            top: 5,
        });

        expect(fetchMock).toHaveBeenNthCalledWith(1, "/api/scan", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(scanBody),
        });
        expect(fetchMock).toHaveBeenNthCalledWith(
            2,
            "/api/scan/scan_1/retry",
            expect.objectContaining({
                method: "POST",
                headers: { "Content-Type": "application/json" },
            }),
        );
        expect(jsonBody(fetchMock.mock.calls[1][1])).toEqual({ site: "GitHub" });
        expect(fetchMock).toHaveBeenNthCalledWith(
            3,
            "/api/scan/scan_1/refilter",
            expect.objectContaining({
                method: "POST",
                headers: { "Content-Type": "application/json" },
            }),
        );
        expect(jsonBody(fetchMock.mock.calls[2][1])).toEqual({
            tag: ["social"],
            exclude: ["GitLab"],
            top: 5,
        });
    });

    it("preserves server error envelopes as ApiClientError", async () => {
        fetchMock.mockResolvedValueOnce(
            failJson(404, {
                error: "scan_not_found",
                message: "scan does not exist",
            }),
        );

        await expect(api.scan("missing")).rejects.toMatchObject({
            name: "ApiClientError",
            code: "scan_not_found",
            message: "scan does not exist",
        } satisfies Partial<ApiClientError>);
    });

    it("preserves disabled matches on API errors", async () => {
        fetchMock.mockResolvedValueOnce(
            failJson(400, {
                error: "empty_site_filter",
                message: "no enabled sites match the requested filter",
                disabled_matches: [
                    {
                        name: "Threads",
                        url: "https://www.threads.net/@{username}",
                        tags: ["social"],
                        disabled_reason: "Honest Limits",
                    },
                ],
            }),
        );

        const err = await api
            .startScan({ username: "alice", only: ["Threads"] })
            .then(
                () => null,
                (e) => e,
            );

        expect(err).toBeInstanceOf(ApiClientError);
        expect(err.disabledMatches[0].name).toBe("Threads");
    });

    it("accepts finished scan snapshots with evidence, confidence, and clusters", async () => {
        const finished = finishedScan();
        fetchMock.mockResolvedValueOnce(
            okJson({
                status: "finished",
                username: "alice",
                site_count: 1,
                ...finished,
            }),
        );

        const snapshot = await api.scan("scan_1");

        expect(snapshot.status).toBe("finished");
        if (snapshot.status !== "finished") throw new Error("expected finished scan");
        expect(snapshot.outcomes[0]).toEqual(finished.outcomes[0]);
        expect(snapshot.outcomes[0]?.profile_evidence?.[0]?.source.access_path).toEqual(
            {
                transport: "browser",
                escalated: true,
                authenticated: true,
            },
        );
        expect(snapshot.outcomes[0]?.confidence?.reasons).toContainEqual({
            kind: "escalated_transport",
        });
        expect(snapshot.identity_clusters?.[0]?.members[0]?.evidence?.[0]?.kind).toBe(
            "external_link",
        );
        expect(snapshot.identity_clusters?.[0]?.members[0]?.evidence?.[1]?.source.origin).toBe(
            "signal",
        );
        expect(snapshot.identity_clusters?.[0]?.members[0]?.confidence.label).toBe(
            "high",
        );
    });

    it("preserves retry outcome evidence, confidence, and transport fields", async () => {
        const outcome = fullOutcome();
        fetchMock.mockResolvedValueOnce(okJson({ outcome }));

        const retry = await api.retrySite("scan_1", "GitHub");

        expect(retry.outcome).toEqual(outcome);
        expect(retry.outcome.profile_evidence?.[0]?.source.observed_at_ms).toBe(
            1781192451000,
        );
        expect(retry.outcome.confidence?.reasons).toContainEqual({
            kind: "browser_transport",
        });
        expect(retry.outcome.transport).toBe("browser");
        expect(retry.outcome.escalations).toBe(1);
    });
});

describe("adler-server SSE scan contract", () => {
    const instances: FakeEventSource[] = [];

    class FakeEventSource {
        url: string;
        closed = false;
        listeners = new Map<string, Array<(ev: MessageEvent) => void>>();

        constructor(url: string) {
            this.url = url;
            instances.push(this);
        }

        addEventListener(type: string, listener: (ev: MessageEvent) => void) {
            const existing = this.listeners.get(type) ?? [];
            this.listeners.set(type, [...existing, listener]);
        }

        emit(type: string, data: unknown) {
            const event = new MessageEvent(type, { data: JSON.stringify(data) });
            for (const listener of this.listeners.get(type) ?? []) listener(event);
        }

        close() {
            this.closed = true;
        }
    }

    beforeEach(() => {
        instances.length = 0;
        vi.stubGlobal("EventSource", FakeEventSource);
    });

    afterEach(() => {
        vi.unstubAllGlobals();
    });

    it("rejects unreadable terminal snapshots and ignores subsequent events", () => {
        const onError = vi.fn();
        const onDone = vi.fn();
        streamScan("scan_1", { onError, onDone, onOutcome: vi.fn() });
        const source = instances[0]!;
        source.emit("done", { outcomes: null });
        source.emit("done", finishedScan());
        source.emit("error", {});
        expect(source.closed).toBe(true);
        expect(onError).toHaveBeenCalledOnce();
        expect(onDone).not.toHaveBeenCalled();
    });

    it("rejects contradictory terminal counts and partial cancellation without rows", () => {
        for (const [event, payload] of [
            ["done", { ...finishedScan(), summary: { found: 0, uncertain: 0, not_found: 1 } }],
            ["cancelled", { execution: { cancelled: 1 } }],
        ] as const) {
            const onError = vi.fn();
            const onDone = vi.fn();
            const onCancelled = vi.fn();
            streamScan("fixture", { onError, onDone, onCancelled, onOutcome: vi.fn() });
            instances[instances.length - 1]!.emit(event, payload);
            expect(onError).toHaveBeenCalledOnce();
            expect(onDone).not.toHaveBeenCalled();
            expect(onCancelled).not.toHaveBeenCalled();
        }
    });

    it("closes cancelled streams without fabricating completion", () => {
        const onCancelled = vi.fn();
        const onDone = vi.fn();
        streamScan("scan_1", { onCancelled, onDone, onOutcome: vi.fn() });
        const source = instances[0]!;
        source.emit("cancelled", {});
        expect(onCancelled).toHaveBeenCalledOnce();
        expect(onDone).not.toHaveBeenCalled();
        expect(source.closed).toBe(true);
    });

    it("subscribes to /stream and maps start/outcome/done events", () => {
        const onStart = vi.fn();
        const onOutcome = vi.fn();
        const onDone = vi.fn();
        const close = streamScan("scan_1", { onStart, onOutcome, onDone });
        const source = instances[0]!;
        const outcome = fullOutcome();
        const finished = finishedScan();

        expect(source.url).toBe("/api/scan/scan_1/stream");
        source.emit("start", { username: "alice" });
        source.emit("outcome", outcome);
        source.emit("done", finished);

        expect(onStart).toHaveBeenCalledWith({ username: "alice" });
        expect(onOutcome).toHaveBeenCalledWith(outcome);
        expect(onDone).toHaveBeenCalledWith(finished);
        const done = onDone.mock.calls[0]?.[0];
        expect(
            done?.identity_clusters?.[0]?.members[0]?.evidence?.[0]?.source
                .access_path?.transport,
        ).toBe("browser");
        expect(source.closed).toBe(true);

        source.closed = false;
        close();
        expect(source.closed).toBe(true);
    });
});
