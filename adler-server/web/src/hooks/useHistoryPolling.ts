import { onCleanup, onMount } from "solid-js";

import { api } from "../api";
import { actions } from "../store";

export function useHistoryPolling(intervalMs = 8000): () => Promise<void> {
    let timer: number | null = null;

    let generation = 0;
    async function refreshHistory() {
        const token = ++generation;
        try {
            const h = await api.scans();
            if (token === generation) actions.setHistory(h);
        } catch {
            if (token === generation) actions.markHistoryStale();
        }
    }

    onMount(() => {
        refreshHistory();
        timer = window.setInterval(refreshHistory, intervalMs);
    });

    onCleanup(() => {
        ++generation;
        if (timer !== null) window.clearInterval(timer);
    });

    return refreshHistory;
}
