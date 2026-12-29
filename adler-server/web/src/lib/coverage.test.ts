import { afterEach, describe, expect, it } from "vitest";
import type { CatalogCoverage, RankedCoverage } from "../types";
import { chooseLanguage } from "./i18n";
import { coverageStatus, rankExplanation, validCoverage } from "./coverage";

const empty: RankedCoverage = {
    schema_version: 2, catalog: "combined", lineage: "bundled", state: "empty",
    ranked: 0, unranked: 0, above_top: 0, top: null,
    listed: 0, plaintext_blocked: 0, unsupported_constraints: 0, overlap: 0,
    policy_blocked: 0, eligible_ceiling: 0, unknown_upstream: 0, unknown_validation: 0,
    without_non_source_tag: 0,
};
const rankEmpty: RankedCoverage = { ...empty, state: "rank_empty", top: 2, ranked: 1, above_top: 1 };
const blocked: RankedCoverage = {
    ...empty, state: "all_blocked", listed: 1, unranked: 1,
    policy_blocked: 1, unsupported_constraints: 1, plaintext_blocked: 1, overlap: 1,
};
const plateau: RankedCoverage = {
    ...empty, state: "partial", top: 50, listed: 40, ranked: 40, unranked: 2165,
    eligible_ceiling: 39, policy_blocked: 1, unsupported_constraints: 1,
};
const unblocked: RankedCoverage = {
    ...empty, state: "unblocked", listed: 1, unranked: 1, eligible_ceiling: 1,
};

describe("catalog preview", () => {
    afterEach(() => chooseLanguage("en"));

    it("checks both partitions and binds the returned cutoff to the request", () => {
        for (const c of [empty, rankEmpty, blocked, plateau, unblocked]) {
            expect(validCoverage(c, c.top)).toBe(true);
            expect(validCoverage(c, 99)).toBe(false);
        }
        for (const change of [
            { schema_version: 3 }, { ranked: 41 }, { above_top: 1 }, { state: "unblocked" },
            { unranked: -1 }, { unranked: 1.5 }, { overlap: 1, unsupported_constraints: 2 },
            { unknown_upstream: 41 }, { eligible_ceiling: 40 }, { catalog: "custom" },
        ]) {
            expect(validCoverage({ ...plateau, ...change } as CatalogCoverage, 50)).toBe(false);
        }
        expect(validCoverage({ ...unblocked, above_top: 1 }, null)).toBe(false);
        expect(validCoverage({ ...empty, state: "rank_empty", top: 2 }, 2)).toBe(false);
    });

    it("keeps legacy counts without guessing a rank exclusion", () => {
        const legacy: CatalogCoverage = {
            schema_version: 1, catalog: "custom", lineage: "unknown", listed: 0,
            policy_blocked: 0, eligible_ceiling: 0, plaintext_blocked: 0, unsupported_constraints: 0,
            overlap: 0, unknown_upstream: 0, unknown_validation: 0, without_non_source_tag: 0,
        };
        expect(validCoverage(legacy, 50)).toBe(true);
        expect(coverageStatus(legacy)).toBe(coverageStatus(empty));
    });

    for (const lang of ["en", "ru"]) {
        it(`explains empty, blocked and rank-limited filters in ${lang}`, () => {
            chooseLanguage(lang);
            const states = [empty, rankEmpty, blocked, plateau, unblocked].map(coverageStatus);
            expect(new Set(states).size).toBe(5);
            expect(states[1]).toContain(lang === "en" ? "rank limit" : "рейтингу");
            expect(states[2]).toContain(lang === "en" ? "block every" : "заблокированы");
            expect(rankExplanation(empty)).toBe("");
            expect(rankExplanation({ ...rankEmpty, ranked: 0, unranked: 2, above_top: 0 }))
                .toContain(lang === "en" ? "Clear" : "Снимите");
            for (const top of [50, 100, 500]) {
                expect(rankExplanation({ ...plateau, top }))
                    .toContain(lang === "en" ? "unchanged" : "не изменит");
            }
        });
    }
});
