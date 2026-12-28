import { createUniqueId, For, type Component } from "solid-js";

export interface TabsOption<T extends string> {
    value: T;
    label: string;
}

export interface TabsProps<T extends string> {
    options: TabsOption<T>[];
    value: T;
    onChange: (v: T) => void;
    class?: string;
    /** Accessible label for the segmented control as a whole. */
    label?: string;
}

/// A segmented radio group. Native inputs own arrow keys and tab order.
export function Tabs<T extends string>(p: TabsProps<T>): ReturnType<Component> {
    const name = createUniqueId();
    return (
        <div class={["ui-tabs", p.class].filter(Boolean).join(" ")}
             role="radiogroup" aria-label={p.label}>
            <For each={p.options}>
                {(opt) => (
                    <label class="ui-tab">
                        <input type="radio" name={name} value={opt.value}
                            checked={p.value === opt.value}
                            onChange={() => p.onChange(opt.value)} />
                        {opt.label}
                    </label>
                )}
            </For>
        </div>
    );
}
