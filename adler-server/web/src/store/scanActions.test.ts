import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, ApiClientError } from "../api";
import type { CheckOutcome, IdentityCluster } from "../types";
import { createScanActions } from "./scanActions";
import { createTestStore } from "./testHelpers";

const filterAtStart = {
    tag: ["dev"],
    excludeTag: ["bot-protected"],
    top: 10,
    nsfw: false,
    egressNames: ["corp-de"],
};

const github: CheckOutcome = {
    site: "GitHub",
    url: "https://github.com/alice",
    kind: "found",
    elapsed_ms: 12,
};

const gitlab: CheckOutcome = {
    site: "GitLab",
    url: "https://gitlab.com/alice",
    kind: "not_found",
    elapsed_ms: 20,
};

const identityCluster: IdentityCluster = {
    id: "identity-0001",
    confidence: 90,
    uncertain: false,
    reasons: [{ kind: "shared_external_link", value: "https://alice.dev" }],
    members: [
        {
            site: "GitHub",
            username: "alice",
            url: "https://github.com/alice",
            confidence: { score: 85, label: "high", reasons: [] },
        },
        {
            site: "GitLab",
            username: "alice",
            url: "https://gitlab.com/alice",
            confidence: { score: 85, label: "high", reasons: [] },
        },
    ],
};

function createActions() {
    const [store, set] = createTestStore({
        categoryBySite: {
            GitHub: "dev",
            GitLab: "dev",
            Mastodon: "social",
        },
    });
    const toast = vi.fn();
    const actions = createScanActions({
        set,
        store,
        emptyBuckets: () => ({ dev: [], social: [], other: [] }),
        bucketsFrom: (outcomes, categoryBySite) => {
            const buckets: Record<string, CheckOutcome[]> = {
                dev: [],
                social: [],
                other: [],
            };
            for (const outcome of outcomes) {
                const bucket = categoryBySite[outcome.site] ?? "other";
                buckets[bucket]!.push(outcome);
            }
            return buckets;
        },
        toast,
    });
    return { actions, store, toast };
}

describe("scanActions", () => {
    beforeEach(() => {
        vi.useFakeTimers();
        vi.setSystemTime(new Date("2026-06-08T12:00:00Z"));
    });

    afterEach(() => {
        vi.useRealTimers();
        vi.restoreAllMocks();
    });

    it("keeps cancelled rows partial and ignores stale predecessor events", () => {
        const { actions, store } = createActions();
        actions.beginScan("scan-1", "alice", 2, filterAtStart);
        actions.appendOutcome(github);
        actions.markCancelled("scan-1", 35);
        actions.resumeScan();
        expect(store.scan?.elapsedMs).toBe(35);
        expect(store.scan?.status).toBe("cancelled");
        expect(store.scan?.summary).toBeNull();
        expect(store.scan?.outcomes).toEqual([github]);
        actions.rebindScanAfterRefilter("scan-2", 1, filterAtStart);
        actions.markCancelled("scan-1");
        expect(store.scan?.status).toBe("running");
    });

    it("starts a scan and deduplicates streamed outcomes into buckets", () => {
        const { actions, store } = createActions();

        actions.beginScan("scan-1", "alice", 2, filterAtStart);
        actions.appendOutcome(github);
        actions.appendOutcome(github);
        actions.appendOutcomes([gitlab, github]);

        expect(store.scan?.status).toBe("running");
        expect(store.scan?.username).toBe("alice");
        expect(store.scan?.outcomes.map((o) => o.site)).toEqual([
            "GitHub",
            "GitLab",
        ]);
        expect(Object.keys(store.scan?.outcomeSites ?? {})).toEqual([
            "GitHub",
            "GitLab",
        ]);
        expect(store.scan?.bucketsByCategory.dev.map((o) => o.site)).toEqual([
            "GitHub",
            "GitLab",
        ]);
    });

    it("rebinding after refilter keeps identity fresh and clears buffers", () => {
        const { actions, store } = createActions();

        actions.beginScan("scan-1", "alice", 2, filterAtStart);
        actions.appendOutcome(github);
        actions.rebindScanAfterRefilter("scan-2", 1, {
            ...filterAtStart,
            tag: ["social"],
        });

        expect(store.scan?.id).toBe("scan-2");
        expect(store.scan?.siteCount).toBe(1);
        expect(store.scan?.outcomes).toEqual([]);
        expect(store.scan?.outcomeSites).toEqual({});
        expect(store.scan?.summary).toBeNull();
        expect(store.scan?.filterAtStart.tag).toEqual(["social"]);
    });

    it("finishes and loads scans with derived lookup state", () => {
        const { actions, store } = createActions();

        actions.beginScan("scan-1", "alice", 2, filterAtStart);
        actions.finishScan(
            { found: 1, not_found: 1, uncertain: 0 },
            [github, gitlab],
            64,
            [identityCluster],
        );

        expect(store.scan?.status).toBe("finished");
        expect(store.scan?.summary).toEqual({
            found: 1,
            not_found: 1,
            uncertain: 0,
        });
        expect(store.scan?.elapsedMs).toBe(64);
        expect(store.scan?.bucketsByCategory.dev).toHaveLength(2);
        expect(store.scan?.identityClusters).toEqual([identityCluster]);

        actions.loadScan({
            id: "old-scan",
            username: "bob",
            filterAtStart,
            outcomes: [github],
            outcomeSites: {},
            bucketsByCategory: {},
            status: "finished",
            summary: { found: 1, not_found: 0, uncertain: 0 },
            siteCount: 1,
            startedAtMs: Date.now() - 10,
            elapsedMs: 10,
        });

        expect(store.scan?.id).toBe("old-scan");
        expect(store.scan?.outcomeSites).toEqual({ GitHub: true });
        expect(store.scan?.identityClusters).toEqual([]);
        expect(store.scan?.bucketsByCategory.dev.map((o) => o.site)).toEqual([
            "GitHub",
        ]);
    });

    it("ignores a late retry after loading a newer view with the same ID", async () => {
        const { actions, store, toast } = createActions();
        const retry = vi.spyOn(api, "retrySite").mockResolvedValue({
            outcome: { ...gitlab, kind: "found" },
            revision: "old",
        });
        actions.beginScan("a", "alice", 1, filterAtStart);
        actions.finishScan({ found: 0, not_found: 1, uncertain: 0 }, [gitlab], 10, [], {
            revision: "base", storage_status: "saved",
        });
        const pending = actions.retrySite("GitLab");
        expect(retry).toHaveBeenCalledWith("a", "GitLab", "base");
        actions.beginScan("b", "bob", 1, filterAtStart);
        actions.beginScan("a", "alice", 1, filterAtStart);
        await pending;
        expect(store.ui.retrying).toEqual({});
        expect(store.scan?.outcomes).toEqual([]);
        expect(store.scan?.revision).toBeUndefined();
        expect(store.scan?.storage_status).toBeUndefined();
        expect(toast).not.toHaveBeenCalled();
    });

    it("preserves the revision and totals when a retry conflicts", async () => {
        const { actions, store, toast } = createActions();
        actions.beginScan("a", "fixture", 1, filterAtStart);
        const execution = { selected: 1, excluded: null, completed: 1, unresolved: 0,
            cancelled: 0, unreturned: 0, status: "finished" as const };
        actions.finishScan({ found: 0, not_found: 1, uncertain: 0 }, [gitlab], 5, [],
            { revision: "r1", execution });
        vi.spyOn(api, "retrySite").mockRejectedValue(new ApiClientError("revision_conflict", "privateMarker"));
        await actions.retrySite(gitlab.site);
        expect(api.retrySite).toHaveBeenCalledWith("a", gitlab.site, "r1");
        expect(store.scan).toMatchObject({ execution, revision: "r1", outcomes: [gitlab] });
        expect(toast).toHaveBeenCalledWith("This scan changed. Reload before retrying.", "error");
        actions.rebindScanAfterRefilter("b", 1, filterAtStart);
        expect(store.scan?.execution).toBeUndefined();
    });

    it("retries a site, updates summary, and clears retrying state", async () => {
        const { actions, store, toast } = createActions();
        vi.spyOn(api, "retrySite").mockResolvedValue({
            outcome: { ...gitlab, kind: "found" },
        });

        actions.beginScan("scan-1", "alice", 2, filterAtStart);
        actions.finishScan({ found: 1, not_found: 1, uncertain: 0 }, [github, gitlab], 20);
        await actions.retrySite("GitLab");

        expect(api.retrySite).toHaveBeenCalledWith("scan-1", "GitLab", undefined);
        expect(store.ui.retrying).toEqual({});
        expect(store.scan?.outcomes.find((o) => o.site === "GitLab")?.kind).toBe(
            "found",
        );
        expect(store.scan?.summary).toEqual({
            found: 2,
            not_found: 0,
            uncertain: 0,
        });
        expect(toast).toHaveBeenCalledWith("GitLab: found", "success");
    });
});
