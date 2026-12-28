import { t, locale } from "./i18n";
// Small presentation helpers shared across components.

import { reasonTag, type ConfidenceScore, type ScanStorage, type UncertainReason } from "../types";

// Raw wire tags and historical payloads stay in exports. A future tag cannot
// accidentally select a different UI message or expose arbitrary detail text.
const reasonKeys: Readonly<Record<string, Parameters<typeof t>[0]>> = {
    inconclusive_evidence: "inconclusiveEvidence",
    invalid_input: "invalidInput",
    deadline: "deadlineReached",
    scheduler_closed: "workerStopped",
    username_not_allowed: "unsupportedName",
    unsupported_constraint: "unsupportedRule",
    plaintext_blocked: "insecureRequest",
    invalid_saved_outcome: "invalidSaved",
    unknown_historical: "unknownHistory",
    rate_limited: "rateLimited",
    cloudflare_challenge: "challenge",
    cloudfront_challenge: "challenge",
    client_challenge: "challenge",
    captcha: "challenge",
    robots_disallowed: "robotRules",
    session_required: "sessionRequired",
    geo_unavailable: "geoUnavailable",
    network: "networkError",
    body_read: "unreadable",
    browser_budget: "browserBudget",
    browser_failed: "browserFailed",
    other: "otherReason",
};

export function reasonLabel(reason: UncertainReason | undefined): string {
    const tag = reasonTag(reason);
    return tag && Object.prototype.hasOwnProperty.call(reasonKeys, tag) ? t(reasonKeys[tag]!) : t("unknownReason");
}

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
