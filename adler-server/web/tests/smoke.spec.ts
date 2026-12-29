import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
    await page.route("/api/health", (route) =>
        route.fulfill({ json: { ok: true, version: "test" } }),
    );
    await page.route("/api/sites", (route) =>
        route.fulfill({
            json: [
                {
                    name: "GitHub",
                    url: "https://github.com/{username}",
                    tags: ["dev"],
                    popularity: 1,
                },
                {
                    name: "Example Social",
                    url: "https://social.example/{username}",
                    tags: ["social"],
                    popularity: 2,
                },
            ],
        }),
    );
    await page.route("/api/access", (route) =>
        route.fulfill({ json: { egress: [], sessions: [] } }),
    );
    await page.route("/api/scans", (route) => route.fulfill({ json: [] }));
    await page.route("/api/scans/old/diff/new", (route) =>
        route.fulfill({
            json: {
                from_scan_id: "old",
                to_scan_id: "new",
                added_found: [
                    {
                        site: "Example Social",
                        url: "https://social.example/alice",
                        kind: "found",
                        elapsed_ms: 31,
                    },
                ],
                removed_found: [],
                verdict_changes: [
                    {
                        site: "Example Social",
                        before: "not_found",
                        after: "found",
                    },
                ],
                evidence_changes: [],
            },
        }),
    );
    await page.route("/api/scan/old", (route) =>
        route.fulfill({
            json: {
                status: "finished",
                username: "alice",
                site_count: 2,
                summary: { found: 1, not_found: 1, uncertain: 0 },
                elapsed_ms: 50,
                outcomes: [
                    {
                        site: "GitHub",
                        url: "https://github.com/alice",
                        kind: "found",
                        elapsed_ms: 12,
                    },
                ],
            },
        }),
    );
    await page.route("/api/scan/new", (route) =>
        route.fulfill({
            json: {
                status: "finished",
                username: "alice",
                site_count: 2,
                summary: { found: 2, not_found: 0, uncertain: 0 },
                elapsed_ms: 63,
                outcomes: [
                    {
                        site: "GitHub",
                        url: "https://github.com/alice",
                        kind: "found",
                        elapsed_ms: 12,
                    },
                    {
                        site: "Example Social",
                        url: "https://social.example/alice",
                        kind: "found",
                        elapsed_ms: 31,
                    },
                ],
            },
        }),
    );
    await page.route("/api/scan/finished123", (route) =>
        route.fulfill({
            json: {
                status: "finished",
                username: "alice",
                site_count: 4,
                summary: { found: 2, not_found: 1, uncertain: 1 },
                elapsed_ms: 64,
                outcomes: [
                    {
                        site: "GitHub",
                        url: "https://github.com/alice",
                        kind: "found",
                        elapsed_ms: 12,
                        evidence: [
                            "HTTP 200 (status_found)",
                            "body matched profile marker",
                        ],
                        profile_evidence: [
                            {
                                kind: "external_link",
                                field: "website",
                                value: "https://alice.dev",
                                source: {
                                    site: "GitHub",
                                    url: "https://github.com/alice",
                                    origin: "extractor",
                                    observed_at_ms: 1781192451000,
                                    access_path: {
                                        transport: "browser",
                                        escalated: true,
                                        authenticated: true,
                                    },
                                },
                            },
                            {
                                kind: "display_name",
                                field: "name",
                                value: "Alice Example",
                                source: {
                                    site: "GitHub",
                                    url: "https://github.com/alice",
                                    origin: "extractor",
                                    observed_at_ms: 1781192451000,
                                    access_path: {
                                        transport: "browser",
                                        escalated: true,
                                        authenticated: true,
                                    },
                                },
                            },
                        ],
                        confidence: {
                            score: 85,
                            label: "high",
                            reasons: [
                                { kind: "found_by_signal" },
                                { kind: "signal_evidence", count: 2 },
                                { kind: "profile_metadata_extracted", count: 2 },
                                { kind: "authenticated_access" },
                                { kind: "browser_transport" },
                                { kind: "escalated_transport" },
                            ],
                        },
                        transport: "browser",
                        escalations: 1,
                    },
                    {
                        site: "Example Social",
                        url: "https://social.example/alice",
                        kind: "found",
                        elapsed_ms: 31,
                        evidence: ["HTTP 200 (status_found)"],
                        profile_evidence: [
                            {
                                kind: "external_link",
                                field: "website",
                                value: "https://alice.dev",
                                source: {
                                    site: "Example Social",
                                    url: "https://social.example/alice",
                                    origin: "extractor",
                                    observed_at_ms: 1781192452000,
                                },
                            },
                        ],
                        confidence: {
                            score: 65,
                            label: "medium",
                            reasons: [
                                { kind: "found_by_signal" },
                                { kind: "signal_evidence", count: 1 },
                            ],
                        },
                        transport: "http",
                    },
                    {
                        site: "Example Forum",
                        url: "https://forum.example/alice",
                        kind: "uncertain",
                        elapsed_ms: 44,
                        reason: "rate_limited",
                        confidence: {
                            score: 15,
                            label: "low",
                            reasons: [
                                { kind: "uncertain_outcome" },
                                { kind: "transport_blocked" },
                            ],
                        },
                        transport: "http",
                    },
                    {
                        site: "Example Archive",
                        url: "https://archive.example/alice",
                        kind: "not_found",
                        elapsed_ms: 52,
                        reason: "username_not_allowed",
                        transport: "http",
                    },
                ],
                identity_clusters: [
                    {
                        id: "identity-0001",
                        confidence: 90,
                        uncertain: true,
                        reasons: [
                            {
                                kind: "shared_external_link",
                                value: "https://alice.dev",
                            },
                        ],
                        members: [
                            {
                                site: "GitHub",
                                username: "alice",
                                url: "https://github.com/alice",
                                evidence: [
                                    {
                                        kind: "external_link",
                                        field: "website",
                                        value: "https://alice.dev",
                                        source: {
                                            site: "GitHub",
                                            url: "https://github.com/alice",
                                            origin: "extractor",
                                            observed_at_ms: 1781192451000,
                                        },
                                    },
                                ],
                                confidence: {
                                    score: 85,
                                    label: "high",
                                    reasons: [{ kind: "found_by_signal" }],
                                },
                                observed_at_ms: 1781192451000,
                            },
                            {
                                site: "Example Social",
                                username: "alice",
                                url: "https://social.example/alice",
                                evidence: [
                                    {
                                        kind: "external_link",
                                        field: "website",
                                        value: "https://alice.dev",
                                        source: {
                                            site: "Example Social",
                                            url: "https://social.example/alice",
                                            origin: "extractor",
                                            observed_at_ms: 1781192452000,
                                        },
                                    },
                                ],
                                confidence: {
                                    score: 65,
                                    label: "medium",
                                    reasons: [{ kind: "found_by_signal" }],
                                },
                                observed_at_ms: 1781192452000,
                            },
                        ],
                    },
                ],
            },
        }),
    );
});

test("home view loads catalogue and opens filters", async ({ page }) => {
    await page.goto("/");

    await expect(page.getByRole("link", { name: "ADLER" })).toBeVisible();
    await expect(page.getByPlaceholder("username")).toBeVisible();
    await expect(page.getByText("2 sites")).toBeVisible();

    await page.getByRole("button", { name: "Advanced filters" }).click();
    await expect(page.getByRole("dialog", { name: "Advanced filters" })).toBeVisible();
    await expect(page.getByRole("checkbox", { name: "dev 1" })).toBeVisible();
    await expect(page.getByRole("checkbox", { name: "social 1" })).toBeVisible();
});

for (const language of ["en", "ru"]) {
    test(`coverage is opt-in and follows filter changes in ${language}`, async ({ page }) => {
        const ru = language === "ru";
        await page.setViewportSize({ width: 320, height: 800 });
        const bodies: unknown[] = [];
        await page.route("/api/coverage", route => {
            bodies.push(route.request().postDataJSON());
            return route.fulfill({ json: {
                schema_version: 1, catalog: "custom", lineage: "unknown",
                listed: 2, policy_blocked: 1, eligible_ceiling: 1,
                plaintext_blocked: 1, unsupported_constraints: 1, overlap: 1,
                unknown_upstream: 2, without_non_source_tag: 0, unknown_validation: 2,
            } });
        });
        await page.goto("/");
        await page.getByPlaceholder("username").fill("private");
        await page.getByRole("combobox").selectOption(language);
        await page.getByRole("button", { name: ru ? "Настроить фильтры" : "Advanced filters" }).click();
        await page.locator("#top-n").fill("25");
        const preview = page.locator(".coverage-preview");
        const button = preview.getByRole("button", { name: ru ? "Оценить охват" : "Preview coverage" });
        await expect(button).toBeVisible();
        expect(bodies).toHaveLength(0);
        await button.click();
        await expect(preview.locator("dd")).toHaveText(["2", "1", "1", "1", "1", "1", "2", "0", "2"]);
        await expect(preview).toContainText(ru ? "Происхождение неизвестно" : "Unknown origin");
        await expect(preview).toContainText(ru ? "учтён один раз" : "counts once");
        expect(bodies[0]).toMatchObject({ top: 25 });
        expect(bodies[0]).not.toHaveProperty("username");
        expect(await preview.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
        await page.locator("#top-n").fill("35");
        await expect(preview.locator("dl")).toHaveCount(0);
        expect(bodies).toHaveLength(1);

        // The legacy response above lacks rank context. A schema 2 reply
        // distinguishes sites cut by rank from those blocked by policy.
        await page.route("/api/coverage", route => route.fulfill({ json: {
            schema_version: 2, catalog: "custom", lineage: "unknown",
            top: 35, state: "all_blocked", ranked: 2, unranked: 1, above_top: 0,
            listed: 2, policy_blocked: 2, eligible_ceiling: 0,
            plaintext_blocked: 1, unsupported_constraints: 1, overlap: 0,
            unknown_upstream: 2, without_non_source_tag: 0, unknown_validation: 2,
        } }));
        await button.click();
        await expect(preview).toContainText(ru ? "Все подходящие сайты заблокированы" : "block every matching site");
        await expect(preview).toContainText(ru ? "Повышение порога" : "Raising the limit");
        await expect(preview.locator("dl").first().locator("dd")).toHaveText(["2", "1", "35", "0"]);
        expect(await preview.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    });
}

test("routed finished scan renders snapshot results", async ({ page }) => {
    await page.goto("/#/scan/finished123");

    await expect(page.locator(".scan-username").getByText("alice")).toBeVisible();
    await expect(
        page.locator(".result-row", { hasText: "GitHub" }).getByText("GitHub", {
            exact: true,
        }),
    ).toBeVisible();
    await expect(
        page
            .locator(".result-row", { hasText: "GitHub" })
            .getByRole("link", { name: "https://github.com/alice" }),
    ).toBeVisible();
    await expect(page.getByText("1 not_found hidden")).toBeVisible();
    const exports = page.getByTestId("report-export-panel");
    await expect(exports).toBeVisible();
    await expect(exports.getByRole("link", { name: /JSON/ })).toHaveAttribute(
        "href",
        "/api/scan/finished123/report?format=json",
    );
    await expect(exports.getByRole("link", { name: /Markdown/ })).toHaveAttribute(
        "href",
        "/api/scan/finished123/report?format=markdown",
    );
    await expect(exports.getByRole("link", { name: /HTML/ })).toHaveAttribute(
        "href",
        "/api/scan/finished123/report?format=html",
    );
});

test("routed finished scan renders confidence, evidence, and clusters", async ({
    page,
}) => {
    await page.goto("/#/scan/finished123");

    const high = page.getByTestId("confidence-chip").filter({ hasText: "high 85 pts" });
    const medium = page
        .getByTestId("confidence-chip")
        .filter({ hasText: "medium 65 pts" });
    const low = page.getByTestId("confidence-chip").filter({ hasText: "low 15 pts" });

    await expect(high).toBeVisible();
    await expect(high).toHaveClass(/confidence-high/);
    await expect(medium).toBeVisible();
    await expect(medium).toHaveClass(/confidence-medium/);
    await expect(low).toBeVisible();
    await expect(low).toHaveClass(/confidence-low/);

    await expect(page.getByTestId("transport-chip").filter({ hasText: "browser*" }))
        .toBeVisible();

    const githubRow = page.locator(".result-row", { hasText: "GitHub" });
    await githubRow.getByText("GitHub", { exact: true }).click();
    const drawer = githubRow.getByTestId("evidence-drawer");
    await expect(drawer).toBeVisible();
    await expect(drawer).toContainText("found by detection signal");
    await expect(drawer).toContainText("2 signal evidence lines recorded");
    await expect(drawer).toContainText("HTTP 200 (status_found)");
    await expect(drawer).toContainText("external_link (website): https://alice.dev");
    await expect(drawer).toContainText("display_name (name): Alice Example");

    const panel = page.getByTestId("identity-cluster-panel");
    await expect(panel).toBeVisible();
    const card = panel.getByTestId("identity-cluster-card");
    await expect(card).toContainText("identity-0001");
    await expect(card).toContainText("90 pts");
    await expect(card).toContainText("uncertain");
    await expect(card).toContainText("external link: https://alice.dev");
    await expect(card.getByRole("link", { name: /GitHub/ })).toHaveAttribute(
        "href",
        "https://github.com/alice",
    );
    await expect(
        card.getByRole("link", { name: /Example Social/ }),
    ).toHaveAttribute("href", "https://social.example/alice");
});

test("diff separates gaps from explicit negatives", async ({ page }) => {
    const row = (site: string, kind: string) => ({
        site, kind, url: "https://example.invalid/fixture", elapsed_ms: 1,
    });
    const old = ["Skipped", "Deadline", "Negative"].map((site) => row(site, "found"));
    const current = [row("Deadline", "uncertain"), row("Negative", "not_found")];
    for (const [id, outcomes] of [["old", old], ["new", current]] as const) {
        await page.route(`/api/scan/${id}`, (route) => route.fulfill({ json: {
            status: "finished", username: "fixture", site_count: outcomes.length,
            elapsed_ms: 5, outcomes,
        } }));
    }
    await page.route("/api/scans/old/diff/new", (route) => route.fulfill({
        json: { from_scan_id: "old", to_scan_id: "new", removed_found: old },
    }));
    await page.goto("/#/diff/old/new");
    await expect(page.getByText("Previously found · 1 uncertain · 1 not checked")).toBeVisible();
    await expect(page.locator(".result-row")).toHaveCount(1);
    await expect(page.locator(".result-row")).toContainText("Negative");
});

test("routed diff renders server scan diff details", async ({ page }) => {
    await page.goto("/#/diff/old/new");

    await expect(page.locator(".diff-summary").getByText("old")).toBeVisible();
    await expect(page.locator(".diff-summary").getByText("new")).toBeVisible();
    await expect(page.getByText("+ NEW")).toBeVisible();
    await expect(page.getByText("VERDICT CHANGED")).toBeVisible();
    await expect(
        page.getByRole("main").getByText("Example Social", { exact: true }).first(),
    ).toBeVisible();
    await expect(page.getByText("not_found")).toBeVisible();
    await expect(page.getByText("found").first()).toBeVisible();
});

test("history keeps focus inside and restores the opener on Escape", async ({ page }) => {
    await page.goto("/");
    const opener = page.getByRole("button", { name: "History", exact: true });
    await opener.click();
    const dialog = page.getByRole("dialog", { name: /History/ });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByRole("textbox")).toBeFocused();
    await page.keyboard.press("Shift+Tab");
    await expect(dialog.getByRole("button", { name: "Close" })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(opener).toBeFocused();
});

test("keyboard toggles details and adds a tag independently", async ({ page }) => {
    await page.goto("/#/scan/finished123");
    const row = page.locator('.result-row[data-site="GitHub"]');
    const details = row.getByRole("button", { name: "Details for GitHub" });
    const tag = row.getByRole("button", { name: "Add dev filter" });
    const drawer = row.getByTestId("evidence-drawer");
    await expect(details).toHaveAttribute("aria-expanded", "false");
    await details.focus();
    await page.keyboard.press("Enter");
    await expect(details).toHaveAttribute("aria-expanded", "true");
    await expect(drawer).toBeVisible();
    await expect(drawer).toHaveAttribute("id", (await details.getAttribute("aria-controls"))!);
    await page.keyboard.press("Space");
    await expect(drawer).toHaveCount(0);
    await expect(tag).toBeEnabled();
    await page.keyboard.press("Tab");
    await expect(tag).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(tag).toBeDisabled();
    await expect(details).toHaveAttribute("aria-expanded", "false");
    await page.keyboard.press("Tab");
    await expect(row.getByRole("link")).toBeFocused();
});

test("long translated labels fit a narrow result row", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const site = "Экспериментальное сообщество разработчиков программного обеспечения";
    const tag = "ПрограммноеОбеспечениеСОткрытымИсходнымКодом";
    await page.route("/api/sites", route => route.fulfill({ json: [
        { name: site, url: "https://example.invalid/{username}", tags: [tag], popularity: 1 },
    ] }));
    await page.route("/api/scan/narrow", route => route.fulfill({ json: {
        status: "finished", username: "fixture", site_count: 1, elapsed_ms: 1,
        summary: { found: 1, not_found: 0, uncertain: 0 },
        outcomes: [{ site, url: "https://example.invalid/fixture", kind: "found",
            elapsed_ms: 1, evidence: [tag.repeat(3)] }],
    } }));
    await page.goto("/#/scan/narrow");
    const row = page.locator(".result-row");
    await row.getByRole("button", { name: `Details for ${site}` }).press("Space");
    await expect(row.getByTestId("evidence-drawer")).toBeVisible();
    await expect(row.getByRole("button", { name: `Add ${tag} filter` })).toBeVisible();
    expect(await row.evaluate(el => el.scrollWidth <= el.clientWidth &&
        el.getBoundingClientRect().right <= window.innerWidth)).toBe(true);
});

test("shows storage failures, unknown dates and legacy scores without implying verification", async ({ page }) => {
    await page.route("/api/scan/legacy", (route) => route.fulfill({ json: {
        status: "finished", username: "fixture", site_count: 1,
        revision: "rev1", storage_status: "write_failed", undated: true, summary_mismatch: true,
        summary: { found: 1, uncertain: 0, not_found: 0 }, elapsed_ms: 10,
        outcomes: [{
            site: "Example", kind: "found", url: "https://example.invalid/fixture",
            elapsed_ms: 10, confidence: { label: "verified", score: 90 },
        }],
    } }));
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/#/scan/legacy");
    const status = page.locator(".scan-header [role=status]");
    await expect(status).toContainText("Save failed");
    await expect(status).toContainText("Date unknown");
    await expect(status).toContainText("Stored totals differed");
    const chip = page.getByTestId("confidence-chip");
    await expect(chip).toHaveText("legacy 90 pts");
    await expect(chip).toHaveAttribute("title", /Verification unknown/);
    expect(await status.evaluate(el => el.getBoundingClientRect().right <= window.innerWidth)).toBe(true);
    await expect(chip).not.toHaveAttribute("title", /verified|%/i);
});

for (const [width, language] of [[320, "ru"], [375, "en"], [768, "ru"], [1280, "en"]] as const) {
    test(`keyboard history, sorting and reports at ${width}px in ${language}`, async ({ page }) => {
        await page.setViewportSize({ width, height: 844 });
        await page.emulateMedia({ reducedMotion: "reduce" });
        const ru = language === "ru";
        await page.route("/api/scans", route => route.fulfill({ json: [{
            scan_id: "finished123", username: "alice", status: "finished",
            started_at_ms: 0, site_count: 4, revision: "longrevision12345",
            storage_status: "saved", summary: { found: 2, uncertain: 1, not_found: 1 },
        }] }));
        await page.goto("/");
        await page.getByRole("combobox").selectOption(language);
        await expect(page.locator("html")).toHaveAttribute("lang", language);
        await page.getByRole("button", { name: ru ? "История" : "History", exact: true }).press("Enter");
        const dialog = page.getByRole("dialog");
        await expect(dialog).toContainText("longrevisi");
        await expect(dialog.getByRole("textbox")).toBeFocused();
        await page.keyboard.press("Tab");
        await expect(dialog.getByRole("button", {name: ru ? "Открыть" : "Open"})).toBeFocused();
        await page.keyboard.press("Enter");
        await expect(page).toHaveURL(/#\/scan\/finished123/);
        await expect(page.locator(".result-row")).toHaveCount(3);
        await expect(page).not.toHaveTitle(/alice/);
        await page.keyboard.press("j");
        const selected = page.locator(".result-row[data-selected]");
        const site = await selected.getAttribute("data-site");
        await expect(selected.locator(".site-name")).toBeFocused();
        const radios = page.getByRole("radiogroup").first().getByRole("radio");
        await radios.first().press("ArrowRight");
        await expect(radios.nth(1)).toBeChecked();
        await expect(selected).toHaveAttribute("data-site", site!);
        const grouping = page.getByRole("radiogroup").last().getByRole("radio");
        await grouping.first().press("ArrowRight");
        await expect(grouping.last()).toBeChecked();
        await expect(selected).toHaveAttribute("data-site", site!);
        const show = page.locator(".nf-footer button");
        await show.press("Enter");
        await expect(show).toBeFocused();
        await expect(page.locator(".result-row")).toHaveCount(4);
        await page.keyboard.press("Space");
        await expect(page.locator(".result-row")).toHaveCount(3);
        const panel = page.getByTestId("report-export-panel");
        await panel.getByRole("checkbox").press("Space");
        const link = panel.getByRole("link", { name: "JSON" });
        await expect(link).toHaveAttribute("href", "/api/scan/finished123/report?format=json&redacted=true");
        await expect(link).toHaveAttribute("download", "adler-summary.json");
        const trigger = page.getByRole("button", { name: ru ? "Экспорт" : "Export", exact: true });
        await trigger.press("Enter");
        await expect(trigger).toHaveAttribute("aria-expanded", "true");
        await page.keyboard.press("Tab");
        await expect(page.locator(".menu-item").first()).toBeFocused();
        await page.keyboard.press("Escape");
        await expect(trigger).toBeFocused();
        await expect(trigger).toHaveAttribute("aria-expanded", "false");
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
        for (const button of [trigger, show, link]) {
            expect(await button.evaluate(el => el.getBoundingClientRect().right <= window.innerWidth)).toBe(true);
        }
        await page.reload();
        await expect(page.locator("html")).toHaveAttribute("lang", language);
    });
}

test("locale switch keeps filters and exports complete, unchanged JSON without persisting case data", async ({page}) => {
    await page.goto("/#/scan/finished123");
    const search = page.locator(".results-toolbar input:not([type=radio])");
    await search.fill("GitHub");
    await expect(page.locator(".result-row")).toHaveCount(1);
    await page.locator(".result-row .site-name").press("Enter");
    const downloads: string[] = [];
    for (const language of ["en", "ru"]) {
        await page.getByRole("combobox").selectOption(language);
        await expect(page.getByTestId("evidence-drawer")).toContainText("HTTP 200 (status_found)");
        await expect(search).toHaveValue("GitHub");
        await expect(page).toHaveURL(/#\/scan\/finished123/);
        await page.locator(".export-disclosure > button").press("Enter");
        const download = page.waitForEvent("download");
        await page.locator(".menu-item").filter({ hasText: "JSON" }).press("Enter");
        const stream = await (await download).createReadStream();
        let text = "";
        for await (const chunk of stream) text += chunk.toString();
        downloads.push(text);
        expect(JSON.parse(text).outcomes).toHaveLength(4);
    }
    expect(downloads[0]).toEqual(downloads[1]);
    expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage])))
        .not.toMatch(/alice|finished123|GitHub|status_found/i);
    await search.fill("hidden");
    await expect(page.locator(".selection-message")).toContainText("скрыта фильтром");
});

test("missing evidence and omitted checks remain distinct from negative verdicts", async ({ page }) => {
    await page.route("/api/scan/missing", route => route.fulfill({ json: {
        status: "finished", username: "test", site_count: 3, revision: "revision-1234567890",
        summary: { found: 0, uncertain: 1, not_found: 1 }, elapsed_ms: 10,
        outcomes: [
            { site: "Timeout", url: "https://example.invalid", kind: "uncertain", elapsed_ms: 10 },
            { site: "Negative", url: "https://example.invalid", kind: "not_found", elapsed_ms: 5 },
        ],
    }}));
    await page.goto("/#/scan/missing");
    await expect(page.locator(".status-row")).toContainText("1 not checked");
    await expect(page.locator(".status-row")).toContainText("1 not found");
    await expect(page.locator(".result-row")).toContainText("Reason unknown");
    await page.locator(".revision summary").press("Enter");
    await expect(page.locator(".revision code")).toHaveText("revision-1234567890");
});

test("critical views have no serious or critical axe violations", async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
    const check = async (view: string) => {
        await page.addScriptTag({ path: "node_modules/axe-core/axe.min.js" });
        const failures = await page.evaluate(async () => {
            const axe = (window as unknown as { axe: typeof import("axe-core") }).axe;
            const { violations } = await axe.run(document);
            return violations.filter(v => v.impact === "critical" || v.impact === "serious")
                .map(v => [v.id, ...v.nodes.map(node => [node.target, node.failureSummary])]);
        });
        expect.soft(failures, view).toEqual([]);
    };
    await page.goto("/");
    await expect(page.getByPlaceholder("username")).toBeVisible();
    await check("home");
    await page.getByRole("button", {name: "History", exact: true}).click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await check("history");
    await page.keyboard.press("Escape");
    await page.goto("/#/scan/finished123");
    await expect(page.getByTestId("report-export-panel")).toBeVisible();
    await check("saved results");
    await page.locator(".export-disclosure > button").click();
    await check("export");
    await page.goto("/#/diff/old/new");
    await expect(page.locator(".diff-summary")).toBeVisible();
    await check("diff");
    await page.goto("/#/invalid");
    await expect(page.getByRole("heading", {name: "Page not found"})).toBeVisible();
    await check("error");
});

for (const [width, language] of [[320, "ru"], [375, "en"]] as const) {
    test(`uncertainty and execution disclosure at ${width}px in ${language}`, async ({ page }) => {
        const ru = language === "ru";
        await page.setViewportSize({ width, height: 844 });
        await page.emulateMedia({ reducedMotion: "reduce" });
        const outcomes = [
            { site: "Inconclusive", reason: "inconclusive_evidence" },
            { site: "Legacy", reason: { unknown_historical: { future_reason: "privateMarker" } } },
            { site: "Interrupted", reason: "scheduler_closed" },
        ].map(row => ({ ...row, url: "https://fixture.invalid", elapsed_ms: 2, kind: "uncertain" }));
        await page.route("/api/scan/partial", route => route.fulfill({ json: {
            status: "finished", username: "fixture", site_count: 4, elapsed_ms: 10, outcomes,
            summary: { found: 0, not_found: 0, uncertain: 3 },
            execution: { selected: 4, completed: 0, excluded: null, unresolved: 3, unreturned: 1,
                cancelled: 0, status: "incomplete" },
        } }));
        await page.goto("/#/scan/partial");
        await page.getByRole("combobox").selectOption(language);
        await expect(page.locator(".status-row")).toContainText(ru ? "Неполные результаты" : "Incomplete results");
        const toggle = page.locator(".execution summary");
        await toggle.focus();
        await page.keyboard.press("Enter");
        await expect(toggle).toBeFocused();
        await expect(toggle).toContainText(ru ? "Нет результата 1" : "Missing results 1");
        const counts = page.locator(".execution dl");
        await expect(counts.locator("dd")).toHaveText(["3", "4", ru ? "Неизвестно" : "Unknown", "0", "3", "0", "1"]);
        await expect(page.locator(".execution p")).toContainText(ru ? "явный отрицательный" : "explicit negative");
        await page.keyboard.press("Space");
        await expect(counts).toBeHidden();
        const panel = page.getByTestId("report-export-panel");
        await expect(panel).toContainText(ru ? "Исходные строки 3 · Выбрано сайтов 4" : "Source rows 3 · Sites selected 4");
        await expect(panel.locator(".report-scope-warning")).toContainText(ru ? "не сходятся" : "do not reconcile");
        await panel.getByRole("checkbox").check();
        await expect(panel).toContainText(ru ? "Размер выборки" : "selection size");
        const rows = page.locator(".result-row");
        await expect(rows).toHaveCount(3);
        await expect(rows.filter({ hasText: "Inconclusive" })).toContainText(ru ? "Недостаточно данных" : "Insufficient evidence");
        await expect(rows.filter({ hasText: "Interrupted" })).toContainText(ru ? "Проверка прервана" : "Check interrupted");
        const legacy = rows.filter({ hasText: "Legacy" });
        await legacy.locator(".site-name").press("Enter");
        await expect(legacy.getByTestId("evidence-drawer")).toContainText(ru ? "Неизвестная причина" : "Unknown historical reason");
        await expect(page.locator("body")).not.toContainText(/privateMarker|unknown_historical|scheduler_closed|inconclusive_evidence/);
        expect(await rows.evaluateAll(items => items.every(el => el.scrollWidth <= el.clientWidth &&
            el.getBoundingClientRect().right <= window.innerWidth))).toBe(true);
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    });
}

test("a conclusive row does not hide an incomplete or interrupted selection", async ({ page }) => {
    for (const status of ["finished", "incomplete", "interrupted"] as const) {
        const selected = status === "finished" ? 1 : 100;
        await page.route(`/api/scan/${status}`, route => route.fulfill({ json: {
            status: "finished", username: "fixture", site_count: selected, elapsed_ms: 10,
            summary: { found: 0, not_found: 1, uncertain: 0 },
            outcomes: [{ site: "Local", url: "https://fixture.invalid", kind: "not_found", elapsed_ms: 10 }],
            execution: { selected, completed: 1, excluded: null, unresolved: 0,
                unreturned: status === "incomplete" ? 99 : 0,
                cancelled: status === "interrupted" ? 99 : 0, status },
        } }));
        await page.goto(`/#/scan/${status}`);
        const panel = page.getByTestId("report-export-panel");
        await expect(panel).toContainText(`Source rows 1 · Sites selected ${selected}`);
        const warning = panel.locator(".report-scope-warning");
        if (status === "finished") {
            await expect(warning).toHaveCount(0);
        } else {
            await expect(warning).toContainText(status === "interrupted" ? "stopped early" : "do not reconcile");
            await expect(page.locator(".state-pill")).toHaveText("Incomplete results");
            await expect(page.getByText(/No accounts found/)).toHaveCount(0);
        }
    }
});

test("saved SSE results warn when history could not be applied", async ({ page }) => {
    await page.route("/api/scan/warning", route => route.fulfill({ json: {
        status: "running", username: "fixture", site_count: 1, elapsed_ms: 0, partial: [],
    } }));
    const done = {
        storage_status: "saved", history_unavailable: true, elapsed_ms: 10,
        summary: { found: 1, uncertain: 0, not_found: 0 },
        outcomes: [{ site: "Fixture", url: "https://fixture.invalid", elapsed_ms: 10, kind: "found" }],
    };
    await page.route("/api/scan/warning/stream", route => route.fulfill({
        contentType: "text/event-stream", body: `event: done\ndata: ${JSON.stringify(done)}\n\n`,
    }));
    await page.setViewportSize({ width: 320, height: 720 });
    await page.goto("/#/scan/warning");
    const status = page.locator(".scan-header [role=status]");
    await expect(status).toContainText("History unavailable. Scores exclude previous scans.");
    await expect(page.locator(".result-row")).toHaveCount(1);
    await page.getByRole("combobox").selectOption("ru");
    await expect(status).toContainText("История недоступна. Оценки не учитывают прошлые проверки.");
    expect(await status.evaluate(el => el.getBoundingClientRect().right <= window.innerWidth)).toBe(true);
});
