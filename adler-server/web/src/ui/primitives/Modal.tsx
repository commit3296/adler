import { t } from "../../lib/i18n";
import { Show, createUniqueId, onCleanup, onMount, type Component, type JSX } from "solid-js";
import { Icon } from "./Icon";

export interface ModalProps {
    /** Controls visibility. Returns `null` when closed — no DOM cost. */
    open: boolean;
    /** Called on backdrop click, close button or native cancel. */
    onClose: () => void;
    /** Title rendered in the header. Accepts JSX for badges / counts. */
    title: JSX.Element;
    /** Modal body. Caller owns layout — primitive doesn't impose
     *  padding beyond the standard `--space-5`. */
    children: JSX.Element;
    /** Optional content rendered in the footer (typically buttons). */
    footer?: JSX.Element;
    /** Optional content rendered immediately under the header
     *  (e.g. a search input). Sits inside its own border-bottom strip. */
    headerSlot?: JSX.Element;
    /** Override max-width on the inner panel. Defaults to `36rem`. */
    maxWidth?: string;
    /** Override the close-button `aria-label` / title. */
    closeLabel?: string;
    class?: string;
}

/// Centred dialog with backdrop. The `<X>` close button is always
/// rendered in the header; backdrop click also closes.
///
/// ```tsx
/// <Modal open={open()} onClose={() => setOpen(false)} title="Filters">
///   …body…
///   <ModalFooter>...buttons...</ModalFooter>
/// </Modal>
/// ```
export const Modal: Component<ModalProps> = (p) => {
    const titleId = createUniqueId();

    return (
        <Show when={p.open}>
            <dialog
                class="ui-modal-backdrop"
                aria-labelledby={titleId}
                ref={(dialog) => {
                    onMount(() => dialog.showModal());
                    onCleanup(() => dialog.close());
                }}
                onCancel={(e) => {
                    e.preventDefault();
                    p.onClose();
                }}
                onKeyDown={(e) => {
                    if (e.key === "Escape") e.stopPropagation();
                }}
                onClick={(e) => {
                    if (e.target === e.currentTarget) p.onClose();
                }}
            >
                <div
                    class={["ui-modal", p.class ?? ""].filter(Boolean).join(" ")}
                    style={p.maxWidth ? { "max-width": p.maxWidth } : undefined}
                >
                    <header class="ui-modal__header">
                        <h2 id={titleId} class="ui-modal__title">
                            {p.title}
                        </h2>
                        <button
                            class="ui-modal__close"
                            title={p.closeLabel ?? `${t("close")} (Esc)`}
                            aria-label={p.closeLabel ?? t("close")}
                            onClick={() => p.onClose()}
                        >
                            <Icon
                                name="close"
                                style={{ width: "14px", height: "14px" }}
                            />
                        </button>
                    </header>
                    <Show when={p.headerSlot}>{p.headerSlot}</Show>
                    <div class="ui-modal__body">{p.children}</div>
                    <Show when={p.footer}>
                        <footer class="ui-modal__footer">{p.footer}</footer>
                    </Show>
                </div>
            </dialog>
        </Show>
    );
};
