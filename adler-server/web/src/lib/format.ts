import { t, locale } from "./i18n";
// Small presentation helpers shared across components.

import type { ConfidenceScore, ScanStorage } from "../types";

/// Human-friendly "X ago" string for a Unix epoch millisecond timestamp.
export function fmtAgo(ms: number): string {
    const s = Math.max(0, Math.floor((Date.now() - ms) / 1000));
    if (s < 5) return t("now");
    const rel = new Intl.RelativeTimeFormat(locale(), { style: "short" });
    if (s < 60) return rel.format(-s, "second");
    if (s < 3600) return rel.format(-Math.floor(s / 60), "minute");
    if (s < 86400) return rel.format(-Math.floor(s / 3600), "hour");
    return rel.format(-Math.floor(s / 86400), "day");
}

/// Strip a "detection endpoint" wrapper around a profile URL — e.g.
/// Pinterest's oembed.json?url=<profile> — so the user sees the page
/// they can actually visit.
export function displayUrl(raw: string): string {
    try {
        const u = new URL(raw);
        const inner = u.searchParams.get("url");
        if (inner && /^https?:\/\//.test(inner)) return inner;
    } catch {
        /* not a parseable URL — pass through */
    }
    return raw;
}

export function fmtElapsed(ms: number): string {
    return locale() === "ru" ? `${(ms / 1000).toFixed(1).replace(".", ",")} с` : `${(ms / 1000).toFixed(1)}s`;
}

export function storageLabel(status: ScanStorage["storage_status"]): string {
    switch (status) {
        case "saved": return t("saved");
        case "write_failed": return t("failure");
        case "ephemeral": return t("ephemeral");
        default: return t("unknownStorage");
    }
}

export function scoreLabel(confidence: ConfidenceScore): string {
    const label = confidence.label === "verified" ? "legacy" : confidence.label;
    return `${t(label)} ${confidence.score} ${t("points")}`;
}

export function scoreContext(score: ConfidenceScore): string {
    const origin = score.origin === "fresh" ? t("fresh") :
        score.origin === "reused" ? t("reused") : t("unknownOrigin");
    const model = score.model_version ? `${t("model")} v${score.model_version}` : t("legacyModel");
    const old = score.legacy_score === undefined ? "" : ` · ${t("legacyScore")} ${score.legacy_score} ${t("points")}`;
    const version = score.legacy_model_version;
    const source = version ? ` · ${t(version > (score.model_version ?? 3) ? "unsupportedSourceModel" : "sourceModel")} v${version}` : "";
    return `${model} · ${origin} · ${t("unknownVerification")}${old}${source}`;
}
