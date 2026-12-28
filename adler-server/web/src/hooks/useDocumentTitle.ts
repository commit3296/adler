import { locale } from "../lib/i18n";
import { createEffect } from "solid-js";

export function useDocumentTitle(title: () => string): void {
    createEffect(() => {
        document.documentElement.lang = locale();
        document.title = title();
    });
}
