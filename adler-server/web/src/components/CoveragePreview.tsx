import { Show, createMemo, createSignal, type Component } from "solid-js";
import { api } from "../api";
import { coverageStatus, rankExplanation, validCoverage } from "../lib/coverage";
import { count, t } from "../lib/i18n";
import { filterSnapshot, refilterRequestBody } from "../lib/scanRequest";
import { store, type ScanFilterSnapshot } from "../store";
import type { CatalogCoverage } from "../types";
import { Button } from "../ui";

export const CoveragePreview: Component = () => {
    // A filter edit invalidates both displayed and in-flight counts. Only a
    // button press requests a new preview, including after a failed request.
    const filters = createMemo(() => filterSnapshot(store.filter));
    const [preview, setPreview] = createSignal<{
        filters: ScanFilterSnapshot;
        value: CatalogCoverage | "pending" | "failed";
    }>();
    const current = () => preview()?.filters === filters() ? preview()?.value : undefined;
    const report = () => {
        const value = current();
        return typeof value === "object" ? value : undefined;
    };
    const ranking = () => {
        const value = report();
        return value?.schema_version === 2 ? value : undefined;
    };

    async function load() {
        const selected = filters();
        setPreview({ filters: selected, value: "pending" });
        try {
            const result = await api.coverage(refilterRequestBody(store.filter));
            if (!validCoverage(result, selected.top)) {
                throw new Error("Inconsistent coverage");
            }
            if (selected === filters()) setPreview({ filters: selected, value: result });
        } catch {
            if (selected === filters()) setPreview({ filters: selected, value: "failed" });
        }
    }

    return (
        <div class="execution coverage-preview">
            <Button size="sm" variant="secondary" onClick={load} disabled={current() === "pending"}>
                {current() === "pending" ? t("loading") : t("previewCoverage")}
            </Button>
            <div aria-live="polite">
                <Show when={current() === "failed"}>{t("coverageUnavailable")}</Show>
                <Show when={report()}>
                    {(data) => (
                        <>
                            <p>
                                {data().catalog === "custom" ? t("customCatalog") :
                                    data().catalog === "base" ? t("baseCatalog") : t("combinedCatalog")}
                                <Show when={data().lineage === "unknown"}> · {t("unknownLineage")}</Show>
                            </p>
                            <p><strong>{coverageStatus(data())}</strong></p>
                            <Show when={ranking()}>
                                {(rank) => (
                                    <>
                                        <Show when={rank().top !== null}><p>{t("rankBefore")}</p></Show>
                                        <dl>
                                            <div><dt>{t("rankedMatches")}</dt><dd>{count(rank().ranked)}</dd></div>
                                            <div><dt>{t("unrankedMatches")}</dt><dd>{count(rank().unranked)}</dd></div>
                                            <Show when={rank().top !== null}>
                                                <div><dt>{t("rankCutoff")}</dt><dd>{count(rank().top!)}</dd></div>
                                                <div><dt>{t("aboveCutoff")}</dt><dd>{count(rank().above_top)}</dd></div>
                                            </Show>
                                        </dl>
                                        <Show when={rankExplanation(rank())}>{hint => <p>{hint()}</p>}</Show>
                                    </>
                                )}
                            </Show>
                            <dl>
                                <div><dt>{t("listedSites")}</dt><dd>{count(data().listed)}</dd></div>
                                <div><dt>{t("blockedSites")}</dt><dd>{count(data().policy_blocked)}</dd></div>
                                <div><dt>{t("eligibleCeiling")}</dt><dd>{count(data().eligible_ceiling)}</dd></div>
                                <div><dt>{t("plaintextBlock")}</dt><dd>{count(data().plaintext_blocked)}</dd></div>
                                <div><dt>{t("unsupportedRule")}</dt><dd>{count(data().unsupported_constraints)}</dd></div>
                                <div><dt>{t("bothBlocks")}</dt><dd>{count(data().overlap)}</dd></div>
                                <div><dt>{t("unknownSource")}</dt><dd>{count(data().unknown_upstream)}</dd></div>
                                <div><dt>{t("missingTags")}</dt><dd>{count(data().without_non_source_tag)}</dd></div>
                                <div><dt>{t("unknownValidation")}</dt><dd>{count(data().unknown_validation)}</dd></div>
                            </dl>
                            <p>{t("coverageHint")} {t("previewOnly")}</p>
                        </>
                    )}
                </Show>
            </div>
        </div>
    );
};
