import { describe, expect, it, vi } from "vitest";

import type { CheckOutcome } from "../types";
import { createTestStore } from "../store/testHelpers";
import { createUiActions } from "../store/uiActions";
import { createKeyboardHandler } from "./useKeyboardShortcuts";

function keyEvent(key: string, target: { tagName?: string } = {}): KeyboardEvent {
    return {
        key,
        target,
        preventDefault: vi.fn(),
    } as unknown as KeyboardEvent;
}

function row(site: string) {
    return {
        dataset: { site },
        scrollIntoView: vi.fn(),
        querySelector: vi.fn(),
    } as unknown as HTMLElement;
}

const github: CheckOutcome = {
    site: "GitHub",
    url: "https://github.com/alice",
    kind: "found",
    elapsed_ms: 12,
};

describe("createKeyboardHandler", () => {
    it.each([
        "shortcutsOpen", "aboutOpen", "filtersOpen", "drawerOpen",
        "accessOpen", "comparePickerOpen",
    ] as const)("Escape closes %s before stopping a scan", (overlay) => {
        const [store, set] = createTestStore({ ui: { [overlay]: true } });
        const actions = {
            ...createUiActions({ set, store }),
            selectSite: vi.fn(),
            toggleShowNotFound: vi.fn(),
        };
        const lifecycle = {
            exitDiff: vi.fn(),
            isStreaming: vi.fn(() => true),
            stopScan: vi.fn(),
        };
        const handler = createKeyboardHandler({
            actions,
            clipboard: { writeText: vi.fn() },
            getInput: () => null,
            getRows: () => [],
            lifecycle,
            openWindow: vi.fn(),
            store,
        });

        handler(keyEvent("n"));
        expect(actions.toggleShowNotFound).not.toHaveBeenCalled();
        handler(keyEvent("Escape"));
        handler(Object.assign(keyEvent("Escape"), { repeat: true }));

        expect(store.ui[overlay]).toBe(false);
        expect(lifecycle.stopScan).not.toHaveBeenCalled();
        expect(lifecycle.exitDiff).not.toHaveBeenCalled();

        for (const flags of [{ ctrlKey: true }, { metaKey: true }, { altKey: true }, { isComposing: true }]) {
            const event = keyEvent("f");
            Object.assign(event, flags);
            handler(event);
            expect(event.preventDefault).not.toHaveBeenCalled();
        }
        expect(store.ui.filtersOpen).toBe(false);

        handler(keyEvent("Escape"));
        expect(lifecycle.stopScan).toHaveBeenCalledTimes(1);
    });

    it("moves result selection with keyboard navigation", () => {
        const [store, set] = createTestStore();
        const rows = [row("GitHub"), row("GitLab")];
        const actions = {
            ...createUiActions({ set, store }),
            selectSite: vi.fn((site: string | null) => {
                set("view", "selectedSite", site);
            }),
            toggleShowNotFound: vi.fn(),
        };
        const handler = createKeyboardHandler({
            actions,
            clipboard: { writeText: vi.fn() },
            getInput: () => null,
            getRows: () => rows,
            lifecycle: {
                exitDiff: vi.fn(),
                isStreaming: vi.fn(() => false),
                stopScan: vi.fn(),
            },
            openWindow: vi.fn(),
            store,
        });

        handler(keyEvent("j"));
        handler(keyEvent("j"));

        expect(actions.selectSite).toHaveBeenLastCalledWith("GitLab");
        expect(rows[1]!.querySelector).toHaveBeenCalledWith(".site-name");
    });

    it("opens and copies the selected outcome URL", async () => {
        const [store, set] = createTestStore({
            scan: {
                id: "scan-1",
                username: "alice",
                filterAtStart: {
                    tag: [],
                    excludeTag: [],
                    top: null,
                    nsfw: false,
                    egressNames: [],
                },
                outcomes: [github],
                outcomeSites: { GitHub: true },
                bucketsByCategory: { dev: [github] },
                identityClusters: [],
                status: "finished",
                summary: { found: 1, not_found: 0, uncertain: 0 },
                siteCount: 1,
                startedAtMs: 0,
                elapsedMs: 12,
            },
            view: { selectedSite: "GitHub" },
        });
        const clipboard = { writeText: vi.fn(() => Promise.resolve()) };
        const openWindow = vi.fn();
        const toast = vi.fn();
        const handler = createKeyboardHandler({
            actions: {
                ...createUiActions({ set, store }),
                selectSite: vi.fn(),
                toast,
                toggleShowNotFound: vi.fn(),
            },
            clipboard,
            getInput: () => null,
            getRows: () => [row("GitHub")],
            lifecycle: {
                exitDiff: vi.fn(),
                isStreaming: vi.fn(() => false),
                stopScan: vi.fn(),
            },
            openWindow,
            store,
        });

        handler(keyEvent("o"));
        handler(keyEvent("c"));
        await Promise.resolve();

        expect(openWindow).toHaveBeenCalledWith(
            "https://github.com/alice",
            "_blank",
            "noopener",
        );
        expect(clipboard.writeText).toHaveBeenCalledWith("https://github.com/alice");
        expect(toast).toHaveBeenCalledWith("URL copied", "success");
    });
});
