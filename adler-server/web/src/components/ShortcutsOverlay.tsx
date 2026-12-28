import { t } from "../lib/i18n";
import type { Component } from "solid-js";
import { actions, store } from "../store";
import { Kbd, Modal } from "../ui";

export const ShortcutsOverlay: Component = () => (
    <Modal
        open={store.ui.shortcutsOpen}
        onClose={() => actions.setShortcuts(false)}
        title={t("shortcuts")}
        maxWidth="28rem"
    >
        <div class="shortcuts-grid">
            <dl>
                <dt>
                    <Kbd>/</Kbd>
                </dt>
                <dd>{t("focusSearch")}</dd>
                <dt>
                    <Kbd>Enter</Kbd>
                </dt>
                <dd>{t("startScan")}</dd>
                <dt>
                    <Kbd>Esc</Kbd>
                </dt>
                <dd>{t("escape")}</dd>
                <dt>
                    <Kbd>j</Kbd>
                    <Kbd>k</Kbd>
                </dt>
                <dd>{t("move")}</dd>
                <dt>
                    <Kbd>o</Kbd>
                </dt>
                <dd>{t("openURL")}</dd>
                <dt>
                    <Kbd>c</Kbd>
                </dt>
                <dd>{t("copyURL")}</dd>
                <dt>
                    <Kbd>h</Kbd>
                </dt>
                <dd>{t("toggleHistory")}</dd>
                <dt>
                    <Kbd>f</Kbd>
                </dt>
                <dd>{t("openFilters")}</dd>
                <dt>
                    <Kbd>n</Kbd>
                </dt>
                <dd>{t("toggleNegative")}</dd>
                <dt>
                    <Kbd>?</Kbd>
                </dt>
                <dd>{t("thisDialog")}</dd>
            </dl>
        </div>
    </Modal>
);
