import { afterEach, describe, expect, it } from "vitest";
import { chooseLanguage, locale, messages, sites } from "./i18n";
import { reasonLabel, fmtElapsed, scoreContext, scoreLabel } from "./format";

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

    it("localizes reason tags without exposing private details or changing the wire value", () => {
        const raw = { unknown_historical: { future: "privateMarker" } };
        expect(reasonLabel(raw)).toBe("Unknown historical reason");
        expect(reasonLabel({ network: "privateMarker" })).toBe("Network unavailable");
        expect(reasonLabel("invalid_input")).toBe("Invalid input");
        expect(reasonLabel("username_not_allowed")).toBe("Username not allowed");
        expect(reasonLabel(undefined)).toBe("Reason unknown");
        chooseLanguage("ru");
        expect(reasonLabel("deadline")).toBe("Истекло время проверки");
        expect(reasonLabel(raw)).toBe("Неизвестная причина в истории");
        expect(raw.unknown_historical.future).toBe("privateMarker");
    });

    it("distinguishes unsupported source models from the current score", () => {
        const score = { label: "medium" as const, score: 70, model_version: 3, legacy_score: 99, legacy_model_version: 500 };
        chooseLanguage("en");
        expect(scoreContext(score)).toContain("Unsupported source model v500");
        expect(scoreContext({ ...score, legacy_model_version: 2 })).toContain("Source model v2");
        chooseLanguage("ru");
        expect(scoreContext(score)).toContain("Неподдерживаемая исходная модель v500");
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
