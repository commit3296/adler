import { t, locale, count } from "../lib/i18n";
import { For, Show, createSignal, createUniqueId, type Component } from "solid-js";
import { actions, store } from "../store";
import type { CheckOutcome } from "../types";
import { reasonTag } from "../types";
import { displayUrl, scoreContext, scoreLabel } from "../lib/format";
import { Icon } from "../ui";

interface Props {
    outcome: CheckOutcome;
}

export const ResultRow: Component<Props> = (props) => {
    const [expanded, setExpanded] = createSignal(false);
    const drawerId = createUniqueId();
    const toggle = () => setExpanded((open) => !open);
    const tags = (): string[] => store.tagsBySite[props.outcome.site] ?? [];
    const cleaned = (): string => displayUrl(props.outcome.url);
    const isRetrying = (): boolean => !!store.ui.retrying[props.outcome.site];
    const canRetry = (): boolean =>
        !!store.scan &&
        store.scan.status === "finished" && !store.scan.undated && !store.scan.integrity &&
        (props.outcome.kind === "uncertain" || props.outcome.kind === "not_found");

    function metaText(): string {
        const outcome = props.outcome;
        const parts = [`${count(outcome.elapsed_ms)}${locale() === "ru" ? " мс" : "ms"}`];
        if (outcome.kind !== "found") parts.unshift(t(outcome.kind === "not_found" ? "negative" : "uncertain"));
        const reason = reasonTag(props.outcome.reason);
        if (reason) parts.push(reason);
        else if (outcome.kind === "uncertain") parts.push(t("unknownReason"));
        return parts.join(" · ");
    }

    /// Show a small chip next to the verdict when the probe used
    /// anything other than the default HTTP transport — the operator
    /// can immediately see "this Found came from the browser, not
    /// HTTP" without expanding the row. We deliberately don't show a
    /// chip for the common Http+0 case to keep the row uncluttered.
    function transportChip(): string | null {
        const t = props.outcome.transport;
        const esc = props.outcome.escalations ?? 0;
        if (!t || (t === "http" && esc === 0)) return null;
        if (esc > 0) return `${t}*`;
        return t;
    }
    function transportTitle(): string | undefined {
        const t = props.outcome.transport;
        const esc = props.outcome.escalations ?? 0;
        if (!t) return undefined;
        if (esc > 0) {
            return `Escalated to ${t} (the cheap transport's Uncertain reason was worth retrying).`;
        }
        return `Probe ran via ${t} transport.`;
    }
    function confidenceChip(): string | null {
        const confidence = props.outcome.confidence;
        if (!confidence) return null;
        if (confidence.score === 0 && (!confidence.reasons || confidence.reasons.length === 0)) {
            return null;
        }
        return scoreLabel(confidence);
    }
    function confidenceTitle(): string | undefined {
        const confidence = props.outcome.confidence;
        if (!confidence) return undefined;
        return `${scoreLabel(confidence)} · ${t("heuristic")} · ${scoreContext(confidence)}`;
    }
    function confidenceReasons(): string[] {
        return (props.outcome.confidence?.reasons ?? []).map((reason) => {
            if (locale() === "ru") {
                const text = {
                    found_by_signal: "Есть признак присутствия",
                    not_found_by_signal: "Есть признак отсутствия",
                    profile_metadata_extracted: "Получено полей профиля",
                    profile_metadata_rich: "Дополнительные поля профиля",
                    signal_evidence: "Строк в обосновании",
                    exact_username_match: "Точных совпадений имени",
                    historical_consistency: "Похожих записей в истории",
                    authenticated_access: "Доступ с авторизацией",
                    browser_transport: "Через браузер",
                    impersonate_transport: "Режим impersonate",
                    escalated_transport: "Смена транспорта",
                    weak_status_only: "Недостаточно данных кроме статуса",
                    uncertain_outcome: "Нет однозначного ответа",
                    session_required: "Нужен сеанс",
                    transport_blocked: "Ошибка доступа",
                }[reason.kind];
                return "count" in reason ? `${text} · ${count(reason.count)}` : text;
            }
            switch (reason.kind) {
                case "found_by_signal":
                    return "found by detection signal";
                case "not_found_by_signal":
                    return "not found by detection signal";
                case "profile_metadata_extracted":
                    return `${reason.count} profile metadata field${
                        reason.count === 1 ? "" : "s"
                    } extracted`;
                case "profile_metadata_rich":
                    return `${reason.count} rich profile metadata field${
                        reason.count === 1 ? "" : "s"
                    } extracted`;
                case "signal_evidence":
                    return `${reason.count} signal evidence line${
                        reason.count === 1 ? "" : "s"
                    } recorded`;
                case "exact_username_match":
                    return `${reason.count} exact username match${
                        reason.count === 1 ? "" : "es"
                    }`;
                case "historical_consistency":
                    return `${reason.count} stable historical observation${
                        reason.count === 1 ? "" : "s"
                    }`;
                case "authenticated_access":
                    return "authenticated access";
                case "browser_transport":
                    return "browser transport";
                case "impersonate_transport":
                    return "impersonate transport";
                case "escalated_transport":
                    return "escalated transport";
                case "weak_status_only":
                    return "weak status-only signal";
                case "uncertain_outcome":
                    return "uncertain outcome";
                case "session_required":
                    return "operator session required";
                case "transport_blocked":
                    return "transport/access blocked reliable probing";
            }
        });
    }
    function profileEvidenceLines(): string[] {
        return (props.outcome.profile_evidence ?? []).map((ev) => {
            const field = ev.field ? ` (${ev.field})` : "";
            return `${ev.kind}${field}: ${ev.value}`;
        });
    }

    return (
        <div
            class={`result-row ${props.outcome.kind === "found" ? "found" : ""} ${
                props.outcome.kind === "uncertain" ? "uncertain" : ""
            } ${expanded() ? "expanded" : ""}`}
            data-site={props.outcome.site}
            data-selected={store.view.selectedSite === props.outcome.site || undefined}
            onFocusIn={() => actions.selectSite(props.outcome.site)}
            onClick={(e) => {
                if ((e.target as HTMLElement).closest("a, button, .evidence")) return;
                toggle();
            }}
        >
            <div class="dot" />
            <div class="site">
                <button
                    type="button"
                    class="site-name"
                    aria-label={`${t("details")} ${props.outcome.site}`}
                    aria-expanded={expanded()}
                    aria-controls={expanded() ? drawerId : undefined}
                    onClick={toggle}
                >
                    {props.outcome.site}
                </button>
                <For each={tags().slice(0, 2)}>
                    {(tag) => (
                        <button
                            type="button"
                            class="tag-pill"
                            aria-label={locale() === "ru" ? `Добавить фильтр ${tag}` : `Add ${tag} filter`}
                            aria-disabled={store.filter.tag.includes(tag)}
                            onClick={() => {
                                if (store.filter.tag.includes(tag)) return;
                                actions.toggleTag(tag);
                                actions.toast(`${t("filterAdded")} · ${tag}`, "success");
                            }}
                        >
                            {tag}
                        </button>
                    )}
                </For>
            </div>
            <div class="url-cell">
                <a href={cleaned()} target="_blank" rel="noopener">
                    {cleaned()}
                </a>
                <CopyButton url={cleaned()} />
                <Show when={canRetry()}>
                    <button
                        type="button"
                        class={`retry-btn ${isRetrying() ? "spinning" : ""}`}
                        title={t("retrySite")}
                        aria-label={t("retrySite")}
                        disabled={isRetrying()}
                        onClick={(e) => {
                            e.stopPropagation();
                            actions.retrySite(props.outcome.site);
                        }}
                    >
                        <Icon name="refresh" />
                    </button>
                </Show>
            </div>
            <div class="meta-cell">
                <Show when={confidenceChip()}>
                    <span
                        class={`confidence-chip confidence-${props.outcome.confidence?.label === "verified" ? "legacy" : props.outcome.confidence?.label}`}
                        data-testid="confidence-chip"
                        title={confidenceTitle()}
                    >
                        {confidenceChip()}
                    </span>
                </Show>
                <Show when={transportChip()}>
                    <span
                        class={`transport-chip transport-${props.outcome.transport}`}
                        data-testid="transport-chip"
                        title={transportTitle()}
                    >
                        {transportChip()}
                    </span>
                </Show>
                <span>{metaText()}</span>
                <span
                    class="row-chevron"
                    title={expanded() ? t("collapse") : t("expand")}
                    aria-hidden="true"
                >
                    <Icon name="chevron-down" />
                </span>
            </div>
            <Show when={expanded()}>
                <div id={drawerId} class="evidence" data-testid="evidence-drawer">
                    <Show when={confidenceChip()}>
                        <div class="evidence-dim">
                            {scoreContext(props.outcome.confidence!)}
                        </div>
                        <div>
                            <span class="evidence-label">{t("confidence")}</span>{" "}
                            <span class="evidence-dim">{confidenceChip()}</span>
                            <Show when={confidenceReasons().length > 0}>
                                <span class="evidence-dim">
                                    {" "}
                                    · {confidenceReasons().join(" · ")}
                                </span>
                            </Show>
                        </div>
                    </Show>
                    <Show
                        when={
                            props.outcome.evidence && props.outcome.evidence.length > 0
                        }
                        fallback={
                            <Show
                                when={reasonTag(props.outcome.reason)}
                                fallback={
                                    <span class="evidence-dim">{t("noDetails")}</span>
                                }
                            >
                                <span class="evidence-label">{t("reason")}</span>{" "}
                                <span class="evidence-dim">
                                    {reasonTag(props.outcome.reason)}
                                </span>
                            </Show>
                        }
                    >
                        <span class="evidence-label">{t("evidence")}</span>{" "}
                        <span class="evidence-dim">
                            {props.outcome.evidence!.map((e) => `· ${e}`).join("   ")}
                        </span>
                    </Show>
                    <Show when={profileEvidenceLines().length > 0}>
                        <div>
                            <span class="evidence-label">{t("profile")}</span>{" "}
                            <span class="evidence-dim">
                                {profileEvidenceLines().map((e) => `· ${e}`).join("   ")}
                            </span>
                        </div>
                    </Show>
                </div>
            </Show>
        </div>
    );
};

const CopyButton: Component<{ url: string }> = (p) => {
    const [copied, setCopied] = createSignal(false);
    return (
        <button
            class={`copy-btn ${copied() ? "copied" : ""}`}
            type="button"
            onClick={async (e) => {
                e.stopPropagation();
                try {
                    await navigator.clipboard.writeText(p.url);
                    setCopied(true);
                    setTimeout(() => setCopied(false), 1100);
                } catch {
                    actions.toast(t("copyError"), "error");
                }
            }}
        >
            {copied() ? t("copied") : t("copy")}
        </button>
    );
};
