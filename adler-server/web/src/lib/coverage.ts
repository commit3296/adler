import type { CatalogCoverage, RankedCoverage } from "../types";
import { t } from "./i18n";

function validCount(value: number) {
    return Number.isSafeInteger(value) && value >= 0;
}

// A legacy response cannot distinguish a rank cutoff from an empty filter.
// Keep its totals, but never infer which filter excluded the last site.
export function validCoverage(c: CatalogCoverage, requestedTop: number | null): boolean {
    if (!["base", "combined", "custom"].includes(c.catalog) ||
        !["bundled", "unknown"].includes(c.lineage) ||
        (c.catalog === "custom" && c.lineage !== "unknown")) return false;
    const counts = [c.listed, c.policy_blocked, c.eligible_ceiling, c.plaintext_blocked,
        c.unsupported_constraints, c.overlap, c.unknown_upstream, c.without_non_source_tag,
        c.unknown_validation];
    if (!counts.every(n => validCount(n) && n <= c.listed) ||
        c.overlap > Math.min(c.plaintext_blocked, c.unsupported_constraints) ||
        c.listed !== c.policy_blocked + c.eligible_ceiling ||
        c.policy_blocked !== c.plaintext_blocked - c.overlap + c.unsupported_constraints) return false;
    if (c.schema_version === 1) return true;
    if (c.schema_version !== 2 || c.top !== requestedTop ||
        ![c.ranked, c.unranked, c.above_top, c.ranked + c.unranked].every(validCount)) return false;
    if (c.top === null) {
        if (c.above_top !== 0 || c.listed !== c.ranked + c.unranked) return false;
    } else if (!validCount(c.top) || c.listed !== c.ranked - c.above_top) return false;
    if (c.ranked + c.unranked === 0) return c.state === "empty";
    if (c.listed === 0) return c.state === "rank_empty";
    if (c.eligible_ceiling === 0) return c.state === "all_blocked";
    return c.state === (c.policy_blocked ? "partial" : "unblocked");
}

export function coverageStatus(c: CatalogCoverage): string {
    if (c.listed === 0) {
        return t(c.schema_version === 2 && c.state === "rank_empty" ? "coverageRankEmpty" : "coverageEmpty");
    }
    if (c.eligible_ceiling === 0) return t("coverageBlocked");
    return t(c.policy_blocked ? "coveragePartial" : "coverageUnblocked");
}

export function rankExplanation(c: RankedCoverage): string {
    if (c.top === null || c.state === "empty") return "";
    if (c.ranked === 0) return t("rankUnavailable");
    return c.above_top === 0 ? t("rankHint") + " " + t("rankPlateau") : t("rankHint");
}
