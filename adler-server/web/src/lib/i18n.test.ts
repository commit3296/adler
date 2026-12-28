import { afterEach, describe, expect, it } from "vitest";
import { chooseLanguage, locale, messages, sites } from "./i18n";
import { fmtElapsed, scoreLabel } from "./format";

describe("interface language", () => {
    afterEach(() => chooseLanguage("en"));

    it("has translations for every label", () => {
        for (const pair of Object.values(messages)) {
            expect(pair).toHaveLength(2);
            expect(pair.every(text => text.trim().length > 0)).toBe(true);
        }
    });

    it("falls back to English without storage or a supported locale", () => {
        chooseLanguage("unknown");
        expect(locale()).toBe("en");
        expect(sites(1)).toBe("1 site");
        expect(sites(2)).toBe("2 sites");
        expect(fmtElapsed(1250)).toBe("1.3s");
    });

    it("formats Russian plurals, decimal fractions and legacy scores", () => {
        chooseLanguage("ru");
        expect([0, 1, 2, 5, 11, 21, 22].map(sites)).toEqual([
            "0 сайтов", "1 сайт", "2 сайта", "5 сайтов", "11 сайтов", "21 сайт", "22 сайта",
        ]);
        expect(fmtElapsed(1250)).toBe("1,3 с");
        expect(scoreLabel({ label: "verified", score: 90, reasons: [] })).toBe("старая 90 бал.");
    });
});
