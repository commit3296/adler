import { t } from "../lib/i18n";
import { For, Show, type Component } from "solid-js";
import { store, type BatchEntry } from "../store";

interface Props {
    onOpen: (scanId: string) => void;
}

function titleFor(e: BatchEntry): string {
    switch (e.status) {
        case "queued":
            return t("queued");
        case "running":
            return t("scanning");
        case "done":
            return e.storage_status === "write_failed" ? t("saveFailed") : `${e.found} ${t("found")}`;
        case "error":
            return t("scanFailed");
    }
}

/// Progress overview for a multi-username batch: one chip per username
/// showing queued / scanning / done(+found) / error. Chips become
/// clickable once the whole batch finishes — navigating to a result
/// mid-run would close the live SSE of the in-flight scan and stall
/// the queue.
export const BatchStrip: Component<Props> = (p) => {
    const total = () => store.batch?.entries.length ?? 0;
    const done = () =>
        store.batch?.entries.filter(
            (e) => e.status === "done" || e.status === "error",
        ).length ?? 0;
    const navigable = () => !!store.batch && !store.batch.running;

    return (
        <Show when={store.batch}>
            <div class="batch-strip" role="group" aria-label={t("batch")}>
                <span class="batch-strip-label">
                    {t("batch")}{" "}
                    <span class="bs-count">
                        {done()}/{total()}
                    </span>
                </span>
                <div class="batch-chips">
                    <For each={store.batch!.entries}>
                        {(e) => (
                            <button
                                type="button"
                                class={`batch-chip ${e.status} ${
                                    e.scanId && store.scan?.id === e.scanId
                                        ? "active"
                                        : ""
                                }`}
                                disabled={!navigable() || !e.scanId}
                                title={titleFor(e)}
                                onClick={() => e.scanId && p.onOpen(e.scanId)}
                            >
                                <span class="bc-user">@{e.username}</span>
                                <Show when={e.status === "done"}>
                                    <span class="bc-found">{e.found}</span>
                                    <Show when={e.storage_status === "write_failed"}>
                                        <span role="alert">{t("saveFailed")}</span>
                                    </Show>
                                </Show>
                                <Show when={e.status === "running"}>
                                    <span class="bc-spin" aria-hidden="true" />
                                </Show>
                                <Show when={e.status === "error"}>
                                    <span class="bc-err" aria-hidden="true">
                                        !
                                    </span>
                                </Show>
                            </button>
                        )}
                    </For>
                </div>
            </div>
        </Show>
    );
};
