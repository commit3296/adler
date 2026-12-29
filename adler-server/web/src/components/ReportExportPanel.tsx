import { count, t } from "../lib/i18n";
import { For, Show, createMemo, createSignal, type Component } from "solid-js";

import { api, type ReportFormat } from "../api";
import { store } from "../store";
import { partialExecution } from "../types";
import { Icon } from "../ui";

const FORMATS: Array<{
    format: ReportFormat;
    label: string;
    ext: string;
}> = [
    { format: "json", label: "JSON", ext: "json" },
    { format: "markdown", label: "Markdown", ext: "md" },
    { format: "html", label: "HTML", ext: "html" },
];

export const ReportExportPanel: Component = () => {
    const [redacted, setRedacted] = createSignal(false);
    const scan = createMemo(() =>
        store.scan?.status === "finished" ? store.scan : null,
    );

    function filename(format: (typeof FORMATS)[number]): string {
        if (redacted()) return `adler-summary.${format.ext}`;
        const current = scan();
        if (!current) return `adler-report.${format.ext}`;
        const base = `${current.username}-${current.id}`.replace(
            /[^A-Za-z0-9._-]+/g,
            "_",
        );
        return `adler-${base}-report.${format.ext}`;
    }

    return (
        <Show when={scan()}>
            {(current) => (
                <section
                    class="report-export-panel"
                    data-testid="report-export-panel"
                    aria-label={t("reports")}
                >
                    <div class="report-export-info">
                        <span class="report-export-title">{t("case")}</span>
                        <Show when={current().execution}>
                            {(execution) => (
                                <>
                                    <div>{t("sourceRows")} {count(current().outcomes.length)} · {t("selectedChecks")} {count(execution().selected)}</div>
                                    <Show when={partialExecution(execution())}>
                                        <div class="report-scope-warning">
                                            <Show when={execution().status === "incomplete"}>{t("scopeMismatch")}</Show>
                                            <Show when={execution().status === "interrupted" || execution().source_interrupted}>
                                                {" "}{t("interruptedReport")}
                                            </Show>
                                        </div>
                                    </Show>
                                </>
                            )}
                        </Show>
                        <Show when={redacted()}>
                            <div>{t("redactedRows")}</div>
                        </Show>
                    </div>
                    <label class="redact-report">
                        <input type="checkbox" checked={redacted()} onChange={(e) => setRedacted(e.currentTarget.checked)} />
                        {t("redacted")}
                    </label>
                    <div class="report-export-actions">
                        <For each={FORMATS}>
                            {(format) => (
                                <a
                                    class="report-export-link"
                                    href={api.reportUrl(current().id, format.format, redacted())}
                                    download={filename(format)}
                                >
                                    <Icon name="download" />
                                    <span>{format.label}</span>
                                </a>
                            )}
                        </For>
                    </div>
                </section>
            )}
        </Show>
    );
};
