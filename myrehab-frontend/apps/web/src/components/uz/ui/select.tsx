"use client";

/**
 * Align UI Select on Base UI — the workspace's one "choose from a list"
 * control.
 *
 *   <Select>              Base UI Select: a 40px trigger, and a popup of
 *                         options with an optional icon, description, group
 *                         label and a check on the chosen one.
 *   <Select searchable>   the same trigger; the popup opens with a search field
 *                         (Base UI Combobox, input-inside-popup) — for long
 *                         lists: patients, doctors, clinics, specialties.
 *
 * DROP-IN FOR THE NATIVE <select> IT REPLACES. Existing call sites pass
 * `<option>` / `<optgroup>` children, `value` / `defaultValue`, `name`,
 * `required` and an `onChange(event)` that reads `event.target.value`; all of
 * that is accepted as it is, so a form keeps submitting the same field
 * (Base UI renders a real, visually hidden input carrying `name`, `required`
 * and the value) and a handler keeps reading the same string. New code
 * passes `options` and `onValueChange` instead.
 *
 * An uncontrolled select with no `defaultValue` starts on its first enabled
 * option, exactly as a native one does, so no form changes what it submits.
 *
 * Inside a modal the popup is portalled into that <dialog>: the kit's Modal is
 * a native dialog in the browser's top layer, and a popup portalled to <body>
 * would open underneath it, invisible.
 */
import { Children, Fragment, isValidElement, useMemo, useRef, useState, type ChangeEvent, type ReactNode } from "react";
import { Select as BaseSelect } from "@base-ui/react/select";
import { Combobox } from "@base-ui/react/combobox";
import { Check, ChevronDown, Search } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";
import { kitCopy } from "@/lib/kit-copy";

export type SelectOption = {
  value: string;
  label: ReactNode;
  /** A second, quieter line under the label. */
  description?: ReactNode;
  icon?: ReactNode;
  disabled?: boolean;
  /** Plain text for search and matching when `label` is not a string. */
  text?: string;
};

export type SelectGroup = { label: ReactNode; options: SelectOption[] };

type Entry = SelectOption | SelectGroup;

const isGroup = (entry: Entry): entry is SelectGroup => "options" in entry;

function textOf(node: ReactNode): string {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (isValidElement(node)) return textOf((node.props as { children?: ReactNode }).children);
  return "";
}

/** `<option>` / `<optgroup>` children → the kit's options, in document order. */
function fromChildren(children: ReactNode): Entry[] {
  const out: Entry[] = [];
  Children.forEach(children, (child) => {
    if (!isValidElement(child)) return;
    const props = child.props as { value?: string | number; children?: ReactNode; disabled?: boolean; label?: ReactNode };
    if (child.type === Fragment) {
      out.push(...fromChildren(props.children));
    } else if (child.type === "optgroup") {
      out.push({ label: props.label, options: fromChildren(props.children).filter((entry): entry is SelectOption => !isGroup(entry)) });
    } else if (child.type === "option") {
      const text = textOf(props.children);
      out.push({ value: props.value !== undefined ? String(props.value) : text, label: props.children, text, disabled: props.disabled });
    }
  });
  return out;
}

const flatten = (entries: Entry[]): SelectOption[] => entries.flatMap((entry) => (isGroup(entry) ? entry.options : [entry]));

type NativeLike = {
  id?: string;
  name?: string;
  form?: string;
  required?: boolean;
  disabled?: boolean;
  "aria-label"?: string;
  "aria-labelledby"?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean | "true" | "false";
};

export type SelectProps = NativeLike & {
  value?: string;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
  /** Native-compatible handler: receives `{ target: { value, name } }`. */
  onChange?: (event: ChangeEvent<HTMLSelectElement>) => void;
  options?: Entry[];
  /** `<option>` / `<optgroup>` elements, as for a native select. */
  children?: ReactNode;
  /** Shown when no option is chosen. */
  placeholder?: ReactNode;
  /** A search field at the top of the list. */
  searchable?: boolean;
  /** md 40px (default) · lg 44px. sm keeps the 40px target floor, in a smaller type. */
  size?: "sm" | "md" | "lg";
  /** A leading icon inside the trigger. */
  icon?: ReactNode;
  className?: string;
};

const triggerClass = (size: SelectProps["size"]) =>
  cn(
    "uz-select-trigger group/select relative flex w-full min-w-0 items-center gap-2 rounded-[10px] bg-surface-1 pr-2.5 pl-3 text-left text-foreground shadow-regular-xs ring-1 ring-line ring-inset transition duration-200 ease-out select-none",
    "hover:bg-weak hover:shadow-none hover:ring-transparent focus-visible:bg-surface-1 focus-visible:shadow-focus-neutral focus-visible:ring-strong data-popup-open:bg-surface-1 data-popup-open:shadow-none data-popup-open:ring-line-strong",
    "aria-invalid:ring-danger data-disabled:cursor-not-allowed data-disabled:bg-weak data-disabled:text-disabled data-disabled:shadow-none data-disabled:ring-transparent",
    size === "lg" ? "h-11 text-sm" : size === "sm" ? "h-10 text-[0.8125rem]" : "h-10 text-sm",
  );

const popupClass =
  "uz-popup flex max-h-[min(22rem,var(--available-height))] min-w-[max(var(--anchor-width),12rem)] max-w-[min(28rem,var(--available-width))] flex-col overflow-hidden rounded-xl bg-surface-1 text-foreground shadow-regular-md ring-1 ring-line ring-inset outline-none";

const itemClass =
  "group/item flex min-h-9 cursor-pointer items-center gap-2.5 rounded-sm px-2.5 py-1.5 text-paragraph-sm text-foreground outline-none select-none data-disabled:cursor-not-allowed data-disabled:text-disabled data-highlighted:bg-weak data-selected:font-medium";

const groupLabelClass = "px-2.5 pt-2 pb-1 text-subheading-xs text-soft-foreground uppercase";

/** `wrapLabel` lets the Select put its label inside Base UI's ItemText (what
 *  typeahead and the trigger read) without rendering the label twice. */
function OptionBody({ option, wrapLabel }: { option: SelectOption; wrapLabel?: (label: ReactNode) => ReactNode }) {
  return (
    <>
      {option.icon ? (
        <span aria-hidden="true" className="grid size-5 shrink-0 place-content-center text-soft-foreground group-data-highlighted/item:text-muted-foreground [&_svg]:size-5">
          {option.icon}
        </span>
      ) : null}
      <span className="grid min-w-0 flex-1">
        {wrapLabel ? wrapLabel(option.label) : <span className="break-words">{option.label}</span>}
        {option.description ? <span className="text-xs font-normal text-muted-foreground">{option.description}</span> : null}
      </span>
    </>
  );
}

export function Select({
  value,
  defaultValue,
  onValueChange,
  onChange,
  options,
  children,
  placeholder,
  searchable = false,
  size = "md",
  icon,
  className,
  id,
  name,
  form,
  required,
  disabled,
  ...aria
}: SelectProps) {
  const entries = useMemo(() => options ?? fromChildren(children), [options, children]);
  const flat = useMemo(() => flatten(entries), [entries]);
  const firstEnabled = flat.find((option) => !option.disabled)?.value ?? "";
  const [internal, setInternal] = useState<string>(defaultValue ?? firstEnabled);
  const controlled = value !== undefined;
  const current = controlled ? value : internal;
  const known = flat.some((option) => option.value === current);
  const selected = known ? current : null;
  const portalRef = useRef<HTMLElement | null>(null);
  const trackPortal = (node: HTMLElement | null) => {
    if (node) portalRef.current = node.closest("dialog") ?? document.body;
  };

  function commit(next: string) {
    if (!controlled) setInternal(next);
    onValueChange?.(next);
    if (onChange) {
      const target = { value: next, name: name ?? "" };
      onChange({ target, currentTarget: target } as unknown as ChangeEvent<HTMLSelectElement>);
    }
  }

  const selectedOption = flat.find((option) => option.value === selected) ?? null;
  // An empty value names no choice ("Any", "Choose…") and reads as a placeholder.
  const showsPlaceholder = !selectedOption || selectedOption.value === "";
  const aria_ = { ...aria, "aria-invalid": aria["aria-invalid"] === true || aria["aria-invalid"] === "true" ? true : undefined };

  const triggerContent = (valueNode: ReactNode) => (
    <>
      {icon ? (
        <span aria-hidden="true" className="grid shrink-0 place-content-center text-soft-foreground [&_svg]:size-5">
          {icon}
        </span>
      ) : selectedOption?.icon ? (
        <span aria-hidden="true" className="grid shrink-0 place-content-center text-soft-foreground [&_svg]:size-5">
          {selectedOption.icon}
        </span>
      ) : null}
      <span className={cn("min-w-0 flex-1 truncate", showsPlaceholder && "text-soft-foreground")}>{valueNode}</span>
      <ChevronDown aria-hidden="true" className="size-5 shrink-0 text-soft-foreground transition-transform duration-200 group-data-popup-open/select:rotate-180" />
    </>
  );

  if (searchable) {
    return (
      <SearchableSelect
        entries={entries}
        flat={flat}
        selected={selectedOption}
        onCommit={commit}
        placeholder={placeholder}
        name={name}
        form={form}
        required={required}
        disabled={disabled}
        id={id}
        aria={aria_}
        triggerClassName={cn(triggerClass(size), className)}
        triggerContent={triggerContent(selectedOption ? selectedOption.label : (placeholder ?? <SelectPlaceholder />))}
        portalRef={portalRef}
        trackPortal={trackPortal}
      />
    );
  }

  return (
    <BaseSelect.Root
      items={flat.map((option) => ({ value: option.value, label: option.label }))}
      value={selected}
      onValueChange={(next) => commit(typeof next === "string" ? next : "")}
      name={name}
      form={form}
      required={required}
      disabled={disabled}
    >
      {/* data-name: a stable hook for the field's submitted name — the name
          itself lives on Base UI's hidden input, not on the trigger. */}
      <BaseSelect.Trigger id={id} ref={trackPortal} data-name={name} className={cn(triggerClass(size), className)} {...aria_}>
        {/* The label is drawn here rather than by <Select.Value>, which reads an
            empty-string value ("Any", "Choose…") as no value at all. */}
        {triggerContent(selectedOption ? selectedOption.label : (placeholder ?? <SelectPlaceholder />))}
      </BaseSelect.Trigger>
      <BaseSelect.Portal container={portalRef}>
        <BaseSelect.Positioner sideOffset={6} alignItemWithTrigger={false} className="z-[var(--uz-z-menu)] outline-none">
          <BaseSelect.Popup className={popupClass}>
            <BaseSelect.List className="grid gap-px overflow-y-auto overscroll-contain p-1.5">
              {flat.length === 0 ? <EmptyOptions /> : null}
              {entries.map((entry, index) =>
                isGroup(entry) ? (
                  <BaseSelect.Group key={`group-${index}`} className="grid gap-0.5">
                    <BaseSelect.GroupLabel className={groupLabelClass}>{entry.label}</BaseSelect.GroupLabel>
                    {entry.options.map((option) => (
                      <SelectItem key={option.value} option={option} />
                    ))}
                  </BaseSelect.Group>
                ) : (
                  <SelectItem key={entry.value} option={entry} />
                ),
              )}
            </BaseSelect.List>
          </BaseSelect.Popup>
        </BaseSelect.Positioner>
      </BaseSelect.Portal>
    </BaseSelect.Root>
  );
}

function SelectPlaceholder() {
  const { lang } = useLanguage();
  return <>{kitCopy[lang].selectPlaceholder}</>;
}

function EmptyOptions({ searching = false }: { searching?: boolean }) {
  const { lang } = useLanguage();
  return <p className="px-2 py-6 text-center text-sm text-muted-foreground">{searching ? kitCopy[lang].noMatches : kitCopy[lang].noOptions}</p>;
}

function SelectItem({ option }: { option: SelectOption }) {
  return (
    <BaseSelect.Item value={option.value} disabled={option.disabled} className={itemClass} data-value={option.value}>
      <OptionBody option={option} wrapLabel={(label) => <BaseSelect.ItemText className="break-words">{label}</BaseSelect.ItemText>} />
      <BaseSelect.ItemIndicator className="shrink-0 text-primary">
        <Check aria-hidden="true" className="size-4.5" />
      </BaseSelect.ItemIndicator>
    </BaseSelect.Item>
  );
}

/* ----------------------------------------------------------- searchable -- */

type ComboItem = SelectOption & { searchText: string };

/** An option listed between groups travels in a label-less group of its own. */
const UNGROUPED = "\u0000option:";

function SearchableSelect({
  entries,
  flat,
  selected,
  onCommit,
  placeholder,
  name,
  form,
  required,
  disabled,
  id,
  aria,
  triggerClassName,
  triggerContent,
  portalRef,
  trackPortal,
}: {
  entries: Entry[];
  flat: SelectOption[];
  selected: SelectOption | null;
  onCommit: (value: string) => void;
  placeholder?: ReactNode;
  name?: string;
  form?: string;
  required?: boolean;
  disabled?: boolean;
  id?: string;
  aria: Record<string, unknown>;
  triggerClassName: string;
  triggerContent: ReactNode;
  portalRef: React.RefObject<HTMLElement | null>;
  trackPortal: (node: HTMLElement | null) => void;
}) {
  const { lang } = useLanguage();
  const copy = kitCopy[lang];
  const toItem = (option: SelectOption): ComboItem => ({ ...option, searchText: option.text ?? textOf(option.label) });
  const items = useMemo(
    () =>
      entries.some(isGroup)
        ? entries.map((entry) =>
            isGroup(entry) ? { value: textOf(entry.label), items: entry.options.map(toItem) } : { value: `${UNGROUPED}${entry.value}`, items: [toItem(entry)] },
          )
        : flat.map(toItem),
    [entries, flat],
  );
  const current = selected ? toItem(selected) : null;
  const grouped = entries.some(isGroup);

  return (
    <Combobox.Root
      items={items}
      value={current}
      onValueChange={(next) => onCommit(next && typeof next === "object" && "value" in next ? String((next as ComboItem).value) : "")}
      itemToStringLabel={(item: ComboItem) => item.searchText}
      itemToStringValue={(item: ComboItem) => item.value}
      isItemEqualToValue={(item: ComboItem, value: ComboItem) => item.value === value.value}
      name={name}
      form={form}
      required={required}
      disabled={disabled}
    >
      <Combobox.Trigger id={id} ref={trackPortal} data-name={name} className={triggerClassName} {...aria}>
        {triggerContent}
        <span className="sr-only">{placeholder ? textOf(placeholder) : ""}</span>
      </Combobox.Trigger>
      <Combobox.Portal container={portalRef}>
        <Combobox.Positioner sideOffset={6} align="start" className="z-[var(--uz-z-menu)] outline-none">
          <Combobox.Popup className={popupClass} aria-label={typeof aria["aria-label"] === "string" ? (aria["aria-label"] as string) : copy.searchPlaceholder}>
            <div className="border-b border-line p-1.5">
              <label className="relative block">
                <span className="sr-only">{copy.searchPlaceholder}</span>
                <Search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-5 -translate-y-1/2 text-soft-foreground" />
                <Combobox.Input placeholder={copy.searchPlaceholder} className="uz-select-search pl-10" />
              </label>
            </div>
            <Combobox.Empty>
              <EmptyOptions searching />
            </Combobox.Empty>
            <Combobox.List className="grid gap-px overflow-y-auto overscroll-contain p-1.5 empty:p-0">
              {grouped
                ? (group: { value: string; items: ComboItem[] }) => (
                    <Combobox.Group key={group.value} items={group.items} className="grid gap-0.5">
                      {group.value.startsWith(UNGROUPED) ? null : <Combobox.GroupLabel className={groupLabelClass}>{group.value}</Combobox.GroupLabel>}
                      <Combobox.Collection>{(item: ComboItem) => <ComboOption key={item.value} item={item} />}</Combobox.Collection>
                    </Combobox.Group>
                  )
                : (item: ComboItem) => <ComboOption key={item.value} item={item} />}
            </Combobox.List>
          </Combobox.Popup>
        </Combobox.Positioner>
      </Combobox.Portal>
    </Combobox.Root>
  );
}

function ComboOption({ item }: { item: ComboItem }) {
  return (
    <Combobox.Item value={item} disabled={item.disabled} className={itemClass} data-value={item.value}>
      <OptionBody option={item} />
      <Combobox.ItemIndicator className="shrink-0 text-primary">
        <Check aria-hidden="true" className="size-4.5" />
      </Combobox.ItemIndicator>
    </Combobox.Item>
  );
}
