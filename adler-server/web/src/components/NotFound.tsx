import { t } from "../lib/i18n";
import { Show, type Component } from "solid-js";
import type { NotFoundState } from "../store";

interface Props {
    nf: NotFoundState;
    onHome: () => void;
}

/// Full-view "this doesn't exist" state. Replaces the previous
/// behaviour where a bad `#/scan/:id` left an empty scan-view shell
/// behind a transient error toast.
export const NotFound: Component<Props> = (p) => {
    const heading = () => {
        switch (p.nf.kind) {
            case "scan":
                return t("scanMissing");
            case "diff":
                return t("diffMissing");
            default:
                return t("pageMissing");
        }
    };
    const detail = () => {
        switch (p.nf.kind) {
            case "scan":
                return t("scanMissingHint");
            case "diff":
                return t("diffMissingHint");
            default:
                return t("pageMissingHint");
        }
    };
    return (
        <section class="not-found">
            <div class="nf-inner">
                <div class="nf-code">404</div>
                <h1 class="nf-heading">{heading()}</h1>
                <p class="nf-detail">{detail()}</p>
                <Show when={p.nf.detail}>
                    <code class="nf-ref">{p.nf.detail}</code>
                </Show>
                <button class="primary-btn" onClick={() => p.onHome()}>
                    {t("home")}
                </button>
            </div>
        </section>
    );
};
