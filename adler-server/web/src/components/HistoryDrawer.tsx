import { t, count, locale, sites } from "../lib/i18n";
import { For, Show, createMemo, createSignal, type Component } from "solid-js";
import { actions, store } from "../store";
import { storageLabel } from "../lib/format";
import { partialExecution, type ScanListEntry } from "../types";
import { Modal, SearchInput } from "../ui";

interface Props {
    onRefresh: () => void;
    onOpenScan: (id: string) => void;
    onStartDiff: (aId: string, bId: string) => void;
}

/// History modal: list of past scans with an in-modal search.
/// The component name kept (`HistoryDrawer`) for back-compat with App.tsx.
export const HistoryDrawer: Component<Props> = (p) => {
    const [query, setQuery] = createSignal("");

    const filtered = createMemo<ScanListEntry[]>(() => {
        const q = query().trim().toLowerCase();
        if (!q) return store.history;
        return store.history.filter(
            (h) =>
                h.username.toLowerCase().includes(q) || h.scan_id.toLowerCase().includes(q),
        );
    });

    function summaryText(h: ScanListEntry) {
        if (h.status === "cancelled") return <span>{t("cancelled")}</span>;
        if (!h.summary) return <span class="a">{t("scanning")}…</span>;
        const total = h.summary.found + h.summary.uncertain + h.summary.not_found;
        return (
            <>
                <span class="g">{count(h.summary.found)} {t("found")}</span>
                <Show when={h.summary.uncertain > 0}>
                    <span class="sep">·</span>
                    <span class="a">{count(h.summary.uncertain)} {t("uncertain")}</span>
                </Show>
                <span class="sep">·</span>
                <span class="nf">{h.integrity || partialExecution(h.execution) || (h.execution &&
                    h.execution.completed + h.execution.unresolved !== total)
                    ? `${t("sourceRows")} ${count(total)}`
                    : `${t("of")} ${sites(total)}`}</span>
                <Show when={partialExecution(h.execution)}>
                    <span class="a">{t("partialResults")} · {t("selectedChecks")} {count(h.execution!.selected)}</span>
                </Show>
                <Show when={h.storage_status}>
                    <span class="sep">·</span>
                    <span>{storageLabel(h.storage_status)}</span>
                </Show>
            </>
        );
    }

    function handleCompare(id: string) {
        if (store.ui.compareArmed === id) {
            actions.armCompare(null);
            actions.toast(t("compareCancelled"), "info");
        } else if (store.ui.compareArmed) {
            p.onStartDiff(store.ui.compareArmed, id);
            actions.armCompare(null);
            actions.setDrawer(false);
        } else {
            actions.armCompare(id);
            actions.toast(t("pickAnother"), "info");
        }
    }
    function compareLabel(id: string): string {
        if (store.ui.compareArmed === id) return t("cancel");
        if (store.ui.compareArmed) return t("pick");
        return t("compare");
    }

    return (
        <Modal
            open={store.ui.drawerOpen}
            onClose={() => actions.setDrawer(false)}
            maxWidth="34rem"
            title={
                <>
                    {t("history")} <span class="modal-count">{count(store.history.length)}</span>
                </>
            }
            headerSlot={
                <div class="modal-search-area">
                    <SearchInput
                        placeholder={t("searchHistory")}
                        value={query()}
                        onInput={setQuery}
                        autofocus
                    />
                </div>
            }
        >
            <Show when={store.historyStale}>
                <p role="status">
                    {t("historyError")}{" "}
                    <button type="button" onClick={p.onRefresh}>{t("retry")}</button>
                </p>
            </Show>
            <Show
                when={filtered().length > 0}
                fallback={
                    <div class="history-empty">
                        <Show
                            when={query().length > 0 || store.historyStale}
                            fallback={
                                <>
                                    {t("noScans")}
                                    <span class="hint">{t("noScansHint")}</span>
                                </>
                            }
                        >
                            {store.historyStale ? t("noCache") : `${t("noMatches")} "${query()}"`}
                        </Show>
                    </div>
                }
            >
                <For each={filtered()}>
                    {(h) => (
                        <div
                            class={`history-row ${
                                store.scan?.id === h.scan_id ? "active" : ""
                            } ${store.ui.compareArmed === h.scan_id ? "armed" : ""}`}
                            onClick={() => p.onOpenScan(h.scan_id)}
                        >
                            <div class="h-top">
                                <span class="h-user">@{h.username}</span>
                                <span class="h-time">{h.undated ? t("undated") :
                                    new Date(h.started_at_ms).toLocaleString(locale(), { dateStyle: "medium", timeStyle: "short" })}</span>
                            </div>
                            <div class="h-summary">
                                {summaryText(h)}
                                <Show when={h.revision}>
                                    <div>{t("revision")} · {h.revision?.slice(0, 10)}</div>
                                </Show>
                            </div>
                            <div class="h-actions">
                                <button
                                    onClick={(e) => {
                                        e.stopPropagation();
                                        p.onOpenScan(h.scan_id);
                                    }}
                                >
                                    {t("open")}
                                </button>
                                <button
                                    disabled={h.status !== "finished"}
                                    onClick={(e) => {
                                        e.stopPropagation();
                                        handleCompare(h.scan_id);
                                    }}
                                >
                                    {compareLabel(h.scan_id)}
                                </button>
                            </div>
                        </div>
                    )}
                </For>
            </Show>
        </Modal>
    );
};
