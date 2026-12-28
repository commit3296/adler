import { t, count, category } from "../lib/i18n";
import { Show, createMemo, type Component } from "solid-js";
import { PRESETS } from "../constants";
import { actions, store } from "../store";
import { fmtElapsed, storageLabel } from "../lib/format";
import { Button } from "../ui";

interface Props {
    onRescan: () => void;
    onStop: () => void;
    onContinue: () => void;
    onRestart: () => void;
    onExitDiff: () => void;
    onCompareWithPrevious: () => void;
}

export const ScanHeader: Component<Props> = (p) => {
    /// Whether the current scan's username has at least one *other*
    /// finished scan we could diff against. Drives the visibility of
    /// the "Compare with previous" affordance.
    const hasPrevious = createMemo<boolean>(() => {
        const cur = store.scan;
        if (!cur || cur.undated || cur.status !== "finished") return false;
        return store.history.some(
            (h) =>
                !h.undated && h.username === cur.username &&
                h.scan_id !== cur.id &&
                h.status === "finished",
        );
    });

    function statePillClass(): string {
        if (store.diff) return "state-pill done";
        if (!store.scan) return "state-pill idle";
        if (store.scan.status === "running") return "state-pill scanning";
        if (store.scan.status === "stopped" || store.scan.status === "cancelled") return "state-pill stopped";
        return "state-pill done";
    }

    function stateText(): string {
        if (store.diff) return t("diff");
        if (!store.scan) return t("idle");
        if (store.scan.status === "running") return t("scanning");
        if (store.scan.status === "cancelled") return t("cancelled");
        if (store.scan.status === "stopped") return t("paused");
        return t("done");
    }

    return (
        <div class="scan-header">
            <div class="left">
                {/* Diff mode: back-arrow lives on the LEFT (back/prev
                    convention), title shows the comparison. */}
                <Show when={store.diff}>
                    <div class="diff-titlebar">
                        <Button variant="ghost" size="sm" onClick={p.onExitDiff}>
                            ← {t("back")}
                        </Button>
                        <div class="diff-title">
                            <span class="diff-title-label">{t("diff")}</span>
                            <span class="diff-title-users">
                                <span class="diff-prev">@{store.diff!.a.username}</span>
                                <span class="diff-arrow">→</span>
                                <span class="diff-cur">@{store.diff!.b.username}</span>
                            </span>
                        </div>
                    </div>
                </Show>
                <Show when={!store.diff}>
                    <div class="scan-username">
                        <span class="at">@</span>
                        <span>{store.scan?.username ?? ""}</span>
                    </div>
                    <Show when={store.scan?.revision}>
                        {(revision) => <details class="revision">
                            <summary>{t("revision")} · {revision().slice(0, 10)}</summary>
                            <code>{revision()}</code>
                        </details>}
                    </Show>
                    <div class="scan-scope">
                        <Show when={store.scan}>
                            <button type="button"
                                class="scope-chip clickable"
                                title={t("openFilters")}
                                onClick={() => actions.setFilters(true)}
                            >
                                {category(store.filter.presetId
                                    ? PRESETS.find((p) => p.id === store.filter.presetId)
                                          ?.label ?? "Custom"
                                    : "Custom")}
                                <span
                                    style={{
                                        color: "var(--color-fg-faint)",
                                        "font-size": "0.7rem",
                                    }}
                                >
                                    {count(store.scan!.siteCount)}
                                </span>
                            </button>
                            <span
                                style={{
                                    color: "var(--color-fg-faint)",
                                    "font-size": "0.72rem",
                                }}
                            >
                                {t("of")} {count(store.catalog.length)}
                            </span>
                        </Show>
                    </div>
                </Show>
            </div>
            <div class="right">
                <div class="status-row">
                    <span aria-live="polite" class={statePillClass()}>{stateText()}</span>
                    <Show when={store.scan?.status === "finished"}>
                        <span
                            role="status"
                            class="storage-status"
                            classList={{ failed: store.scan?.storage_status === "write_failed" }}
                        >
                            {storageLabel(store.scan?.storage_status)}
                            {store.scan?.undated ? ` · ${t("undated")}` : ""}
                            {store.scan?.integrity ? ` · ${t("definiteSites")} ${store.scan.integrity.definite_sites} / ${store.scan.integrity.source_rows}` : ""}
                            {store.scan?.summary_mismatch ? ` · ${t("mismatch")}` : ""}
                        </span>
                    </Show>
                    <Show when={store.scan && store.scan.summary && store.scan.summary.found > 0}>
                        <span class="dot-counter found">
                            <strong>{count(store.scan!.summary!.found)}</strong> {t("found")}
                        </span>
                    </Show>
                    <Show
                        when={
                            store.scan && store.scan.summary && store.scan.summary.uncertain > 0
                        }
                    >
                        <span class="dot-counter uncertain">
                            <strong>{count(store.scan!.summary!.uncertain)}</strong> {t("uncertain")}
                        </span>
                    </Show>
                    <Show when={store.scan?.status === "stopped"}>
                        <span class="storage-status">{t("detached")}</span>
                    </Show>
                    <Show when={store.scan?.summary?.not_found}>
                        <span class="dot-counter">{count(store.scan!.summary!.not_found)} {t("negative")}</span>
                    </Show>
                    <Show when={store.scan?.status === "finished" && store.scan.siteCount > store.scan.outcomes.length}>
                        <span class="dot-counter">{count(store.scan!.siteCount - store.scan!.outcomes.length)} {t("omitted")}</span>
                    </Show>
                    <Show when={store.scan && store.scan.status === "running"}>
                        <span class="dot-counter">
                            <strong>{store.scan!.outcomes.length}</strong>/
                            {store.scan!.siteCount}
                        </span>
                    </Show>
                    <Show when={store.scan}>
                        <span class="elapsed-cell">{fmtElapsed(store.scan!.elapsedMs)}</span>
                    </Show>
                </div>
                <Show when={store.scan}>
                    <div class="scan-actions">
                        <Show when={store.scan!.status === "running"}>
                            <Button variant="ghost" size="sm" danger onClick={p.onStop}>
                                {t("pause")}
                            </Button>
                        </Show>
                        <Show when={store.scan!.status === "stopped"}>
                            <Button variant="secondary" size="sm" onClick={p.onContinue}>
                                {t("resume")}
                            </Button>
                            <Button variant="ghost" size="sm" onClick={p.onRestart}>
                                {t("restart")}
                            </Button>
                        </Show>
                        <Show when={store.scan!.status === "finished"}>
                            <Show when={hasPrevious()}>
                                <Button
                                    variant="ghost"
                                    size="sm"
                                    onClick={p.onCompareWithPrevious}
                                >
                                    {t("comparePrevious")}
                                </Button>
                            </Show>
                            <Button variant="ghost" size="sm" onClick={p.onRescan}>
                                {t("rescan")}
                            </Button>
                        </Show>
                    </div>
                </Show>
                {/* Exit moved to the LEFT of the header (see above) — the
                    right column shows only diff stats. */}
            </div>
        </div>
    );
};
