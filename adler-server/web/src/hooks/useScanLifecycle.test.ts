import { createRoot } from "solid-js";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { FinishedScan, StartScanBody } from "../types";

const mocks = vi.hoisted(() => ({
    scan: vi.fn(),
    scanDiff: vi.fn(),
    startScan: vi.fn(),
    refilterScan: vi.fn(),
    streamScan: vi.fn(),
}));

vi.mock("../api", async () => {
    const actual = await vi.importActual<typeof import("../api")>("../api");
    return {
        ...actual,
        api: {
            scan: mocks.scan,
            scanDiff: mocks.scanDiff,
            startScan: mocks.startScan,
            refilterScan: mocks.refilterScan,
        },
        streamScan: mocks.streamScan,
    };
});

import { api, ApiClientError, type SseHandlers } from "../api";
import { useResultExport } from "./useResultExport";
import { actions, store } from "../store";
import { useScanLifecycle } from "./useScanLifecycle";

describe("useScanLifecycle", () => {
    beforeEach(() => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-06-08T12:00:00Z"));
        vi.stubGlobal("history", { replaceState: vi.fn() });
        vi.stubGlobal("window", {
            clearInterval: vi.fn(),
            setInterval: vi.fn(() => 1),
        });
        actions.clearBatch();
        actions.clearScan();
        actions.setLoading(false);
        mocks.startScan.mockReset();
        actions.setToast(null);
        mocks.refilterScan.mockReset();
        mocks.scan.mockReset();
        mocks.scanDiff.mockReset();
        mocks.streamScan.mockReset();
    });

    afterEach(() => {
        vi.unstubAllGlobals();
        vi.useRealTimers();
        vi.restoreAllMocks();
    });

    it("starts a scan, binds the route, and finishes from SSE", async () => {
        const finished: FinishedScan = {
            summary: { found: 1, not_found: 0, uncertain: 0 },
            outcomes: [
                {
                    site: "GitHub",
                    url: "https://github.com/alice",
                    kind: "found",
                    elapsed_ms: 12,
                },
            ],
            elapsed_ms: 42,
            identity_clusters: [
                {
                    id: "identity-0001",
                    confidence: 90,
                    uncertain: false,
                    reasons: [
                        {
                            kind: "shared_external_link",
                            value: "https://alice.dev",
                        },
                    ],
                    members: [
                        {
                            site: "GitHub",
                            username: "alice",
                            url: "https://github.com/alice",
                            confidence: {
                                score: 85,
                                label: "high",
                                reasons: [],
                            },
                        },
                        {
                            site: "GitLab",
                            username: "alice",
                            url: "https://gitlab.com/alice",
                            confidence: {
                                score: 85,
                                label: "high",
                                reasons: [],
                            },
                        },
                    ],
                },
            ],
        };
        mocks.startScan.mockResolvedValue({
            scan_id: "scan1",
            username: "alice",
            site_count: 1,
        });
        mocks.streamScan.mockImplementation((_id, handlers) => {
            queueMicrotask(() => handlers.onDone(finished));
            return vi.fn();
        });
        const refreshHistory = vi.fn(() => Promise.resolve());

        await createRoot(async (dispose) => {
            const lifecycle = useScanLifecycle(refreshHistory);
            const id = await lifecycle.startScan("alice");
            dispose();
            return id;
        });

        expect(api.startScan).toHaveBeenCalledWith(
            expect.objectContaining<Partial<StartScanBody>>({
                username: "alice",
            }),
        );
        expect(history.replaceState).toHaveBeenCalledWith(null, "", "#/scan/scan1");
        expect(mocks.streamScan).toHaveBeenCalledWith(
            "scan1",
            expect.objectContaining({ onDone: expect.any(Function) }),
        );
        expect(store.scan?.status).toBe("finished");
        expect(store.scan?.summary).toEqual(finished.summary);
        expect(store.scan?.identityClusters).toEqual(finished.identity_clusters);
        expect(refreshHistory).toHaveBeenCalled();
    });

    it("loads server scan diff into diff state", async () => {
        mocks.scanDiff.mockResolvedValue({
            from_scan_id: "old",
            to_scan_id: "new",
            added_found: [
                {
                    site: "Mastodon",
                    url: "https://mastodon.example/@alice",
                    kind: "found",
                    elapsed_ms: 10,
                },
            ],
            removed_found: [],
            verdict_changes: [
                { site: "Mastodon", before: "not_found", after: "found" },
            ],
            evidence_changes: [],
        });
        mocks.scan
            .mockResolvedValueOnce({
                status: "finished",
                username: "alice",
                site_count: 1,
                summary: { found: 0, not_found: 1, uncertain: 0 },
                outcomes: [],
                elapsed_ms: 20,
            })
            .mockResolvedValueOnce({
                status: "finished",
                username: "alice",
                site_count: 1,
                summary: { found: 1, not_found: 0, uncertain: 0 },
                outcomes: [
                    {
                        site: "Mastodon",
                        url: "https://mastodon.example/@alice",
                        kind: "found",
                        elapsed_ms: 10,
                    },
                ],
                elapsed_ms: 25,
            });

        await createRoot(async (dispose) => {
            const lifecycle = useScanLifecycle(vi.fn());
            await lifecycle.startDiff("old", "new", { fromUrl: true });
            dispose();
        });

        expect(mocks.scanDiff).toHaveBeenCalledWith("old", "new");
        expect(mocks.scan).toHaveBeenCalledWith("old");
        expect(mocks.scan).toHaveBeenCalledWith("new");
        expect(store.diff?.scanDiff?.added_found?.[0]?.site).toBe("Mastodon");
        expect(store.diff?.scanDiff?.verdict_changes?.[0]?.after).toBe("found");
    });

    const snapshot = {
        username: "B", site_count: 0, status: "finished" as const,
        summary: { found: 0, not_found: 0, uncertain: 0 },
        outcomes: [], elapsed_ms: 4,
        revision: "v2", storage_status: "write_failed" as const,
    };

    function setup() {
        const streams: SseHandlers[] = [];
        const close = vi.fn();
        mocks.startScan.mockImplementation(async ({ username }) =>
            ({ username, scan_id: username, site_count: 1 }));
        mocks.streamScan.mockImplementation((_id, handlers) => {
            streams.push(handlers);
            return close;
        });
        const lifecycle = createRoot((dispose) =>
            ({ ...useScanLifecycle(vi.fn()), dispose }));
        return { lifecycle, streams, close };
    }

    it("discards a delayed frame and late completion, including in exported JSON", async () => {
        const frames: FrameRequestCallback[] = [];
        vi.stubGlobal("requestAnimationFrame", (fn: FrameRequestCallback) => frames.push(fn));
        vi.stubGlobal("cancelAnimationFrame", vi.fn());
        const { lifecycle, streams } = setup();
        const first = lifecycle.startScan("A");
        await Promise.resolve();
        streams[0]!.onOutcome({ site: "onlyA", url: "", elapsed_ms: 1, kind: "found" });
        const second = lifecycle.startScan("B");
        await Promise.resolve();
        streams[1]!.onDone(snapshot);
        frames[0]!(0);
        expect(store.scan?.outcomes).toEqual([]);
        streams[0]!.onDone({ ...snapshot, revision: "obsolete" });
        expect(await first).toBeNull();
        expect(await second).toBe("B");
        expect(store.scan?.outcomes).toEqual([]);
        expect(Object.values(store.scan!.bucketsByCategory).flat()).toEqual([]);
        expect(store.scan?.storage_status).toBe("write_failed");
        const create = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:test");
        vi.stubGlobal("document", {
            body: { appendChild: vi.fn() },
            createElement: () => ({ click: vi.fn(), remove: vi.fn() }),
        });
        useResultExport()("json");
        const exported = JSON.parse(await (create.mock.calls[0]![0] as Blob).text());
        expect(exported).toMatchObject({ scan_id: "B", revision: "v2", outcomes: [] });
        lifecycle.dispose();
    });

    it("keeps a saved scan when history is unavailable and clears the warning on the next scan", async () => {
        const { lifecycle, streams } = setup();
        const first = lifecycle.startScan("A");
        await Promise.resolve();
        streams[0]!.onDone({ ...snapshot, storage_status: "saved", history_unavailable: true });
        expect(await first).toBe("A");
        expect(store.scan).toMatchObject({ status: "finished", storage_status: "saved", history_unavailable: true });
        const second = lifecycle.startScan("B");
        await Promise.resolve();
        expect(store.scan?.history_unavailable).toBeUndefined();
        streams[1]!.onDone(snapshot);
        expect(await second).toBe("B");
        expect(store.scan?.history_unavailable).toBeUndefined();
        lifecycle.dispose();
    });

    it("reconciles duplicate replay, stale terminal events and cancellation after reconnect", async () => {
        const frames: FrameRequestCallback[] = [];
        vi.stubGlobal("requestAnimationFrame", (fn: FrameRequestCallback) => frames.push(fn));
        vi.stubGlobal("cancelAnimationFrame", vi.fn());
        const { lifecycle, streams } = setup();
        const item = lifecycle.startScan("A");
        await Promise.resolve();
        const row = { site: "Fixture", url: "https://example.invalid", kind: "uncertain" as const,
            reason: "deadline" as const, elapsed_ms: 3 };
        streams[0]!.onOutcome(row);
        streams[0]!.onError?.();
        expect(store.scan?.outcomes).toEqual([row]);
        lifecycle.continueScan();
        streams[1]!.onOutcome(row);
        streams[1]!.onOutcome(row);
        frames[1]!(1);
        streams[0]!.onDone(snapshot);
        expect(store.scan?.outcomes).toEqual([row]);
        const execution = { selected: 2, excluded: 4, completed: 0, unresolved: 1, cancelled: 1,
            unreturned: 0, status: "interrupted" as const };
        const finalRow = { ...row, reason: "scheduler_closed" as const };
        streams[1]!.onCancelled?.({ execution, partial: [finalRow] });
        streams[1]!.onDone(snapshot);
        expect(await item).toBeNull();
        expect(store.scan?.execution).toEqual(execution);
        expect(store.scan?.summary).toBeNull();
        expect(store.scan?.outcomes).toEqual([finalRow]);
        expect(Object.values(store.scan!.bucketsByCategory).flat()).toEqual([finalRow]);
        lifecycle.leaveView();
        mocks.scan.mockResolvedValue({ status: "cancelled", username: "A", site_count: 2,
            execution, partial: [finalRow], elapsed_ms: 4 });
        await lifecycle.loadScan("A");
        expect(store.scan).toMatchObject({ status: "cancelled", execution, outcomes: [finalRow] });
        lifecycle.dispose();
    });

    it("cleans up a cancelled stream and ignores duplicate terminal events", async () => {
        const { lifecycle, streams } = setup();
        const run = lifecycle.startScan("A");
        await Promise.resolve();
        streams[0]!.onCancelled?.();
        expect(await run).toBeNull();
        expect(lifecycle.isStreaming()).toBe(false);
        streams[0]!.onDone(snapshot);
        lifecycle.stopScan();
        expect(store.scan?.status).toBe("cancelled");
        expect(window.clearInterval).toHaveBeenCalledOnce();
        lifecycle.dispose();
    });

    it("keeps B selected when A loads later", async () => {
        const { lifecycle } = setup();
        let finish!: () => void;
        mocks.scan.mockReturnValueOnce(new Promise((resolve) => {
            finish = () => resolve({ ...snapshot, username: "A" });
        })).mockResolvedValue(snapshot);
        const delayed = lifecycle.loadScan("A");
        await lifecycle.loadScan("B");
        finish();
        await delayed;
        expect(store.scan?.id).toBe("B");
        expect(store.scan?.username).toBe("B");
        lifecycle.dispose();
    });

    it.each(["success", "failure"])("ignores a late history %s across A → B → A", async (mode) => {
        const { lifecycle } = setup();
        let finish!: () => void;
        mocks.scan.mockReturnValueOnce(new Promise((resolve, reject) => {
            finish = () => mode === "success"
                ? resolve({ ...snapshot, revision: "v1" })
                : reject(new ApiClientError("scan_not_found", "gone"));
        })).mockResolvedValue(snapshot);
        const delayed = lifecycle.loadScan("A");
        await lifecycle.loadScan("B");
        await lifecycle.loadScan("A");
        finish();
        await delayed;
        expect(store.scan?.id).toBe("A");
        expect(store.scan?.revision).toBe("v2");
        expect(store.notFound).toBeNull();
        expect(store.loading).toBe(false);
        expect(store.ui.toast).toBeNull();
        lifecycle.dispose();
    });

    it.each(["pause", "disconnect", "refilter", "rejection"])(
        "settles a batch item exactly once after %s", async (mode) => {
            const { lifecycle, streams, close } = setup();
            const batch = lifecycle.runBatch(["A", "B"]);
            await Promise.resolve();
            if (mode === "pause" || mode === "disconnect") {
                if (mode === "pause") lifecycle.stopScan();
                else streams[0]!.onError?.();
                expect(lifecycle.isStreaming()).toBe(false);
                expect(store.scan?.status).toBe("stopped");
                lifecycle.continueScan();
                if (mode === "disconnect") lifecycle.continueScan();
            } else {
                if (mode === "refilter") {
                    mocks.refilterScan.mockResolvedValue({ scan_id: "C", carried_outcomes: 0, site_count: 2 });
                } else {
                    mocks.refilterScan.mockRejectedValue(new ApiClientError("busy", "HTTP 429"));
                }
                const request = lifecycle.refilterRunningScan();
                streams[0]!.onCancelled?.();
                await request;
            }
            expect(close).toHaveBeenCalledOnce();
            expect(streams).toHaveLength(2);
            if (mode !== "pause") streams[0]!.onCancelled?.();
            streams[1]!.onDone(snapshot);
            streams[1]!.onDone(snapshot);
            await vi.advanceTimersByTimeAsync(0);
            expect(store.batch?.entries[0]).toMatchObject({
                status: "done", scanId: mode === "refilter" ? "C" : "A",
                storage_status: "write_failed",
            });
            expect(store.scan?.id).toBe("B");
            expect(mocks.startScan).toHaveBeenCalledTimes(2);
            streams[2]!.onCancelled?.();
            await batch;
            expect(store.batch?.running).toBe(false);
            expect(store.batch?.entries[1]?.status).toBe("error");
            expect(store.scan?.status).toBe("cancelled");
            expect(lifecycle.isStreaming()).toBe(false);
            expect(window.clearInterval).toHaveBeenCalledTimes(3);
            lifecycle.dispose();
        },
    );

    it("disposes a paused batch without starting another item or accepting old events", async () => {
        const { lifecycle, streams } = setup();
        const batch = lifecycle.runBatch(["A", "B"]);
        await Promise.resolve();
        lifecycle.stopScan();
        lifecycle.dispose();
        streams[0]!.onDone(snapshot);
        await batch;
        expect(mocks.startScan).toHaveBeenCalledOnce();
        expect(lifecycle.isStreaming()).toBe(false);
        expect(store.scan?.status).toBe("stopped");
    });
});
