import { createEffect, createSignal, onCleanup, Show, type Component } from "solid-js";
import { t } from "../lib/i18n";
import { actions, store, type GroupBy, type Sort } from "../store";
import { Icon, IconButton, SearchInput, Tabs } from "../ui";

interface Props {
    onExport: (kind: "json" | "csv" | "urls") => void;
}

export const ResultsToolbar: Component<Props> = (p) => {
    const [open, setOpen] = createSignal(false);
    let wrapper!: HTMLDivElement;
    let trigger!: HTMLButtonElement;

    function close() {
        setOpen(false);
        trigger.focus();
    }
    function download(kind: Parameters<Props["onExport"]>[0]) {
        close();
        p.onExport(kind);
    }
    createEffect(() => {
        // A new view must never inherit an open export menu.
        void store.scan?.id;
        void store.scan?.status;
        setOpen(false);
    });
    createEffect(() => {
        if (!open()) return;
        const outside = (e: Event) => {
            if (!wrapper.contains(e.target as Node)) setOpen(false);
        };
        function escape(e: KeyboardEvent) {
            if (e.key !== "Escape") return;
            e.preventDefault();
            close();
        }
        document.addEventListener("keydown", escape);
        document.addEventListener("pointerdown", outside);
        document.addEventListener("focusin", outside);
        onCleanup(() => {
            document.removeEventListener("keydown", escape);
            document.removeEventListener("pointerdown", outside);
            document.removeEventListener("focusin", outside);
        });
    });

    return (
        <div class="results-toolbar">
            <Tabs<Sort>
                label={t("sortBy")}
                value={store.view.sort}
                onChange={actions.setSort}
                options={[
                    { value: "status", label: t("status") },
                    { value: "name", label: t("name") },
                    { value: "time", label: t("time") },
                ]}
            />
            <Tabs<GroupBy>
                label={t("groupBy")}
                value={store.view.groupBy}
                onChange={actions.setGroupBy}
                options={[
                    { value: "category", label: t("group") },
                    { value: "none", label: t("flat") },
                ]}
            />
            <SearchInput
                placeholder={t("search")}
                value={store.view.resultsFilter}
                onInput={actions.setResultsFilter}
            />
            <div class="export-disclosure" ref={wrapper}>
                <IconButton
                    ref={trigger}
                    title={t("export")}
                    label={t("export")}
                    aria-expanded={open()}
                    aria-controls={open() ? "export-options" : undefined}
                    onClick={() => setOpen(!open())}
                    disabled={store.scan?.status !== "finished"}
                >
                    <Icon name="download" />
                </IconButton>
                <Show when={open()}>
                    <div id="export-options" class="menu">
                        <p id="export-scope">{t("exportScope")}</p>
                        <button aria-describedby="export-scope" class="menu-item" onClick={() => download("urls")}>{t("urls")}</button>
                        <button aria-describedby="export-scope" class="menu-item" onClick={() => download("json")}>{t("download")} JSON</button>
                        <button aria-describedby="export-scope" class="menu-item" onClick={() => download("csv")}>{t("download")} CSV</button>
                    </div>
                </Show>
            </div>
        </div>
    );
};
