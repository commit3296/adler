import { chooseLanguage, locale, t } from "../lib/i18n";
import { Show, type Component } from "solid-js";
import { actions, store } from "../store";
import { Icon, IconButton } from "../ui";

export const TopBar: Component<{ onHome: () => void }> = (props) => {
    return (
        <header class="top-bar">
            <a
                class="logo-link"
                href="#/"
                onClick={(e) => {
                    e.preventDefault();
                    props.onHome();
                }}
            >
                ADLER
            </a>
            <div class="top-actions">
                <select class="language-picker" aria-label={t("language")} title={t("language")}
                    value={locale()} onChange={(e) => chooseLanguage(e.currentTarget.value)}>
                    <option value="en" lang="en">EN</option>
                    <option value="ru" lang="ru">RU</option>
                </select>
                <IconButton
                    title={t("history") + " (h)"}
                    label={t("history")}
                    active={store.ui.drawerOpen}
                    onClick={() => actions.setDrawer(!store.ui.drawerOpen)}
                >
                    <Icon name="clock" />
                    <Show when={store.history.length > 0}>
                        <span class="topbar-badge">{store.history.length}</span>
                    </Show>
                </IconButton>
                <IconButton
                    title={t("filters") + " (f)"}
                    label={t("filters")}
                    active={store.ui.filtersOpen}
                    onClick={() => actions.setFilters(!store.ui.filtersOpen)}
                >
                    <Icon name="filter" />
                </IconButton>
                <IconButton
                    title={t("shortcuts") + " (?)"}
                    active={store.ui.shortcutsOpen}
                    onClick={() => actions.setShortcuts(!store.ui.shortcutsOpen)}
                >
                    <Icon name="help" />
                </IconButton>
                <IconButton
                    title={t("access")}
                    label={t("access")}
                    active={store.ui.accessOpen}
                    onClick={() => actions.setAccess(!store.ui.accessOpen)}
                >
                    <Icon name="shield" />
                </IconButton>
                <IconButton
                    title={t("about")}
                    active={store.ui.aboutOpen}
                    onClick={() => actions.setAbout(!store.ui.aboutOpen)}
                >
                    <Icon name="info" />
                </IconButton>
            </div>
        </header>
    );
};
