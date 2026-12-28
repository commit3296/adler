import { actions } from "../store";
import type { CheckOutcome } from "../types";

// Keep a frame local to one attachment. Cancelling the frame alone cannot
// prevent a callback already dequeued by the browser from running.
export function createOutcomeBuffer(current: () => boolean) {
    let pending: CheckOutcome[] = [];
    let frame: number | undefined;

    function flush() {
        frame = undefined;
        const rows = pending;
        pending = [];
        if (current()) actions.appendOutcomes(rows);
    }

    return {
        push(row: CheckOutcome) {
            if (!current()) return;
            pending.push(row);
            frame ??= requestAnimationFrame(flush);
        },
        close(keepPartial: boolean) {
            if (frame !== undefined) cancelAnimationFrame(frame);
            if (keepPartial) flush();
            pending = [];
        },
    };
}
