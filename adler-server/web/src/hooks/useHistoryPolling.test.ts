import { createRoot } from "solid-js";
import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api";
import { store } from "../store";
import type { ScanListEntry } from "../types";
import { useHistoryPolling } from "./useHistoryPolling";

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

it("rejects a late history refresh and preserves the last good list on failure", async () => {
    vi.stubGlobal("window", { setInterval: vi.fn(), clearInterval: vi.fn() });
    const scans = vi.spyOn(api, "scans").mockResolvedValue([]);
    const { refresh, dispose } = createRoot((dispose) => ({
        refresh: useHistoryPolling(), dispose,
    }));
    try {
        let respond!: (h: ScanListEntry[]) => void;
        const entry: ScanListEntry = {
            scan_id: "current", username: "fixture", site_count: 0,
            started_at_ms: 1, elapsed_ms: 1, status: "finished",
        };
        scans
            .mockReturnValueOnce(new Promise((resolve) => { respond = resolve; }))
            .mockResolvedValueOnce([entry])
            .mockRejectedValueOnce(new Error("offline"))
            .mockResolvedValueOnce([]);
        const first = refresh();
        await refresh();
        respond([{ ...entry, scan_id: "obsolete" }]);
        await first;
        await refresh();
        expect(store.history).toEqual([entry]);
        expect(store.historyStale).toBe(true);
        await refresh();
        expect(store.history).toEqual([]);
        expect(store.historyStale).toBe(false);
    } finally {
        dispose();
    }
});
