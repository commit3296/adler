import { t } from "../lib/i18n";
import { createSignal, onCleanup } from "solid-js";

import { ApiClientError, api, streamScan } from "../api";
import { filterSnapshot, refilterRequestBody, scanRequestBody } from "../lib/scanRequest";
import { actions, store } from "../store";
import { createOutcomeBuffer } from "./useOutcomeBuffer";

type RefreshHistory = () => Promise<void>;

export function useScanLifecycle(refreshHistory: RefreshHistory) {
    // One logical item may span several subscriptions (pause, refilter,
    // disconnect). Only the current attachment may settle the item.
    let generation = 0;
    let batchGeneration = 0;
    let detach: ((keepPartial: boolean) => void) | null = null;
    let resolveItem: ((id: string | null) => void) | null = null;
    const [lastUsername, setLastUsername] = createSignal<string>("");

    function settle(id: string | null) {
        const resolve = resolveItem;
        resolveItem = null;
        resolve?.(id);
    }

    function disconnect(keepPartial = false) {
        detach?.(keepPartial);
        detach = null;
        return ++generation;
    }

    function leaveView() {
        ++batchGeneration;
        disconnect();
        settle(null);
        if (store.batch?.running) actions.clearBatch();
        actions.clearScan();
    }

    function confirmLeaveBatch() {
        return !store.batch?.running ||
            window.confirm(t("leave"));
    }

    function attach(id: string) {
        const token = disconnect();
        const current = () => generation === token && store.scan?.id === id;
        const buffer = createOutcomeBuffer(current);
        const timer = window.setInterval(() => {
            if (current()) actions.tickElapsed();
        }, 100);
        let close: (() => void) | undefined;
        detach = (keepPartial) => {
            buffer.close(keepPartial);
            window.clearInterval(timer);
            close?.();
        };

        function onError() {
            if (!current()) return;
            disconnect(true);
            actions.pauseScan();
            actions.toast(t("interrupted"), "error");
        }

        try {
            close = streamScan(id, {
                onOutcome: buffer.push,
                onCancelled: (data) => {
                    if (!current()) return;
                    // Old servers sent {}. In that case keep the buffered rows.
                    disconnect(!data?.partial);
                    actions.markCancelled(id, data?.elapsed_ms, data);
                    settle(null);
                    void refreshHistory();
                },
                onDone: (f) => {
                    if (!current()) return;
                    disconnect();
                    actions.finishScan(f.summary, f.outcomes, f.elapsed_ms, f.identity_clusters, f);
                    settle(id);
                    void refreshHistory();
                },
                onError,
            });
            if (!current()) close();
        } catch {
            onError();
        }
    }

    async function startItem(username: string): Promise<string | null> {
        const token = disconnect();
        actions.clearScan();
        setLastUsername(username);
        actions.setLoading(true);
        try {
            const filterAtStart = filterSnapshot(store.filter);
            const r = await api.startScan(scanRequestBody(username, store.filter));
            if (generation !== token) return null;
            actions.beginScan(r.scan_id, r.username, r.site_count, filterAtStart);
            history.replaceState(null, "", `#/scan/${r.scan_id}`);
            return new Promise<string | null>((resolve) => {
                resolveItem = resolve;
                attach(r.scan_id);
                void refreshHistory();
            });
        } catch (err) {
            if (generation !== token) return null;
            actions.toast(`${t("scanFailed")}: ${apiErrorMessage(err)}`, "error");
            actions.setLoading(false);
            return null;
        }
    }

    async function startScan(username: string) {
        if (!confirmLeaveBatch()) return null;
        leaveView();
        actions.clearBatch();
        return startItem(username);
    }

    async function runBatch(usernames: string[]) {
        const uniq = [...new Set(usernames.map((u) => u.trim()).filter(Boolean))];
        if (uniq.length === 0) return;
        if (uniq.length === 1) {
            await startScan(uniq[0]!);
            return;
        }
        if (!confirmLeaveBatch()) return;
        leaveView();
        const token = batchGeneration;
        actions.startBatch(uniq);
        for (const [index, username] of uniq.entries()) {
            actions.updateBatchEntry(index, { status: "running" });
            const id = await startItem(username);
            if (batchGeneration !== token || !store.batch) return;
            if (id) {
                actions.updateBatchEntry(index, {
                    status: "done", scanId: id, found: store.scan?.summary?.found ?? 0,
                    storage_status: store.scan?.storage_status,
                });
            } else {
                actions.updateBatchEntry(index, { status: "error" });
            }
        }
        actions.finishBatch();
    }

    async function rescan() {
        if (store.scan) await startScan(store.scan.username);
        else if (lastUsername()) await startScan(lastUsername());
    }

    async function refilterRunningScan() {
        const cur = store.scan;
        if (!cur || cur.status !== "running" || !detach) return;
        // The old server stream may emit cancellation before the POST
        // returns. Its terminal event must not end this logical batch item.
        const id = cur.id;
        const token = disconnect(true);
        const current = () => token === generation && store.scan?.id === id;
        try {
            const filterAtStart = filterSnapshot(store.filter);
            const r = await api.refilterScan(id, refilterRequestBody(store.filter));
            if (!current()) return;
            actions.rebindScanAfterRefilter(r.scan_id, r.site_count, filterAtStart);
            history.replaceState(null, "", `#/scan/${r.scan_id}`);
            attach(r.scan_id);
            actions.toast(`${t("carried")} · ${r.carried_outcomes}`, "success");
            void refreshHistory();
        } catch (err) {
            if (!current()) return;
            actions.toast(`${t("filterFailed")}: ${apiErrorMessage(err)}`, "error");
            attach(id);
        }
    }

    function stopScan() {
        if (!detach || store.scan?.status !== "running") return;
        disconnect(true);
        actions.pauseScan();
        actions.toast(t("serverContinues"), "info");
    }

    function continueScan() {
        if (store.scan?.status !== "stopped") return;
        actions.resumeScan();
        attach(store.scan.id);
    }

    async function loadScan(id: string) {
        if (store.scan?.id === id && !store.diff) return;
        leaveView();
        const token = generation;
        actions.setLoading(true);
        try {
            const data = await api.scan(id);
            if (token !== generation) return;
            setLastUsername(data.username);
            actions.beginScan(id, data.username, data.site_count, filterSnapshot(store.filter));
            if (data.status === "finished") {
                actions.finishScan(data.summary, data.outcomes, data.elapsed_ms, data.identity_clusters, data);
            } else {
                if (data.status === "cancelled") {
                    actions.markCancelled(id, data.elapsed_ms, data);
                } else {
                    actions.appendOutcomes(data.partial);
                    attach(id);
                }
            }
        } catch (err) {
            if (token !== generation) return;
            if (err instanceof ApiClientError && err.code === "scan_not_found") {
                actions.setNotFound({ kind: "scan", detail: id });
            } else {
                actions.toast(`${t("loadFailed")}: ${apiErrorMessage(err)}`, "error");
                actions.setLoading(false);
                location.hash = "#/";
            }
        }
    }

    async function startDiff(
        aId: string,
        bId: string,
        opts: { fromUrl?: boolean } = {},
    ) {
        if (!opts.fromUrl && !confirmLeaveBatch()) return;
        leaveView();
        const token = generation;
        actions.setLoading(true);
        try {
            const [scanDiff, a, b] = await Promise.all([
                api.scanDiff(aId, bId),
                api.scan(aId),
                api.scan(bId),
            ]);
            if (token !== generation) return;
            const outA = a.status === "finished" ? a.outcomes : a.partial;
            const outB = b.status === "finished" ? b.outcomes : b.partial;
            actions.setDiff({
                a: { id: aId, username: a.username, outcomes: outA },
                b: { id: bId, username: b.username, outcomes: outB },
                scanDiff,
            });
            actions.setDrawer(false);
            if (!opts.fromUrl) location.hash = `#/diff/${aId}/${bId}`;
        } catch (err) {
            if (token !== generation) return;
            if (err instanceof ApiClientError && err.code === "scan_not_found") {
                actions.setNotFound({ kind: "diff", detail: `${aId} / ${bId}` });
            } else {
                actions.toast(`${t("diffFailed")}: ${apiErrorMessage(err)}`, "error");
                actions.setLoading(false);
                location.hash = "#/";
            }
        }
    }

    function exitDiff() {
        const d = store.diff;
        if (window.history.length > 1) {
            window.history.back();
            return;
        }
        location.hash = d ? `#/scan/${d.b.id}` : "#/";
    }

    function goHome() {
        if (!confirmLeaveBatch()) return;
        leaveView();
        actions.clearBatch();
        location.hash = "#/";
    }

    function openHistoryScan(id: string) {
        if (store.ui.compareArmed) {
            startDiff(store.ui.compareArmed, id);
            actions.armCompare(null);
        } else {
            actions.setDrawer(false);
            location.hash = `#/scan/${id}`;
        }
    }

    onCleanup(() => {
        ++batchGeneration;
        disconnect();
        settle(null);
        actions.resetRetries();
    });

    return {
        confirmLeaveBatch,
        leaveView,
        continueScan,
        exitDiff,
        goHome,
        loadScan,
        openHistoryScan,
        refilterRunningScan,
        rescan,
        runBatch,
        startDiff,
        startScan,
        stopScan,
        isStreaming: () => detach !== null,
    };
}

function apiErrorMessage(err: unknown): string {
    if (!(err instanceof ApiClientError)) return String(err);
    if (err.disabledMatches.length === 0) return err.message;
    const first = err.disabledMatches[0]!;
    const suffix =
        err.disabledMatches.length > 1
            ? ` and ${err.disabledMatches.length - 1} more`
            : "";
    return `${err.message}: ${first.name} is parked (${first.disabled_reason})${suffix}`;
}
