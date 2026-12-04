"use client";

/**
 * DatePicker · TimePicker · DateTimePicker — the kit's replacements for
 * <input type="date" | "time" | "datetime-local">.
 *
 * Each is a REAL text input (40px, the workspace field look) plus a trailing
 * button that opens a popover: a Calendar, hour and minute columns, or both.
 * The input stays typeable — "26.09.2026", "2026-09-26", "26092026"; "09:30",
 * "0930"; "2026-09-26T09:30" — and it keeps the id, the label and the aria
 * wiring a Field hands it, so `getByLabel(…).fill("2026-09-26")` works as it did
 * on the native control. It shows DD.MM.YYYY / HH:MM once it loses focus.
 *
 * VALUES are the native control's strings, so no caller and no payload
 * changes: `YYYY-MM-DD`, `HH:MM` (24h), `YYYY-MM-DDTHH:MM` — "" when empty.
 * `onValueChange(value)` or, as a drop-in, `onChange(event)` reading
 * `event.target.value`. A `name` is submitted by a hidden input carrying that
 * value. `required`, `min` / `max` and an unreadable entry block the form
 * through the text input's validity, as the native control's badInput /
 * rangeUnderflow did; a half-typed entry reports nothing until it is complete.
 *
 * THE POPUP opens below the field and flips above it when the room is there
 * and not below; it starts at the field's left edge and shifts or flips to the
 * right edge near the viewport's side. `side` / `align` choose the preferred
 * direction. Below 640px a calendar popup is a bottom sheet over a scrim (a
 * month grid with its time columns is taller than the room on either side of
 * a field on a phone); the time popup stays anchored. Inside a kit Modal it is
 * portalled into that <dialog> (the top layer), as the Select's is.
 */
import { useCallback, useEffect, useId, useLayoutEffect, useRef, useState, type ChangeEvent, type KeyboardEvent, type ReactNode } from "react";
import { Popover } from "@base-ui/react/popover";
import { CalendarDays, Clock, X } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";
import { pickerCopy, type PickerCopy } from "@/lib/picker-copy";

import { Calendar, fromIsoDate, makeDate, pad, todayIso, toIsoDate } from "./calendar";

export { Calendar, type CalendarProps, type CalendarRange } from "./calendar";

/* -------------------------------------------------------------- parsing -- */

const isoOf = (year: number, month: number, day: number) => {
  const date = makeDate(year, month - 1, day);
  return date ? toIsoDate(date) : null;
};

/** `YYYY-MM-DD`, `DD.MM.YYYY` (or / -), `DDMMYYYY` → ISO date, else null. */
export function parseDateText(text: string): string | null {
  const value = text.trim();
  let match = /^(\d{4})[-/.](\d{2})[-/.](\d{2})$/.exec(value);
  if (match) return isoOf(Number(match[1]), Number(match[2]), Number(match[3]));
  match = /^(\d{1,2})[./-](\d{1,2})[./-](\d{4})$/.exec(value) ?? /^(\d{2})(\d{2})(\d{4})$/.exec(value);
  if (match) return isoOf(Number(match[3]), Number(match[2]), Number(match[1]));
  return null;
}

/** `HH:MM` (or `H.MM`, `HHMM`, trailing seconds dropped) → `HH:MM`, else null. */
export function parseTimeText(text: string): string | null {
  const value = text.trim();
  const match = /^(\d{1,2})[:.](\d{2})(?::\d{2}(?:\.\d+)?)?$/.exec(value) ?? /^(\d{2})(\d{2})$/.exec(value);
  if (!match) return null;
  const hours = Number(match[1]);
  const minutes = Number(match[2]);
  return hours < 24 && minutes < 60 ? `${pad(hours)}:${pad(minutes)}` : null;
}

/** A date and a time separated by `T` or spaces → `YYYY-MM-DDTHH:MM`, else null. */
export function parseDateTimeText(text: string): string | null {
  const match = /^(\S+)(?:T|\s+)(\S+)$/.exec(text.trim());
  if (!match) return null;
  const date = parseDateText(match[1]);
  const time = parseTimeText(match[2]);
  return date && time ? `${date}T${time}` : null;
}

const showDate = (iso: string) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(0, 4)}` : "");
const showDateTime = (value: string) => (value ? `${showDate(value.slice(0, 10))} ${value.slice(11, 16)}` : "");
const showTime = (value: string) => value;

const fill = (template: string, date: string) => template.replace("{date}", date);

function nowParts(step: number) {
  const now = new Date();
  return { hours: now.getHours(), minutes: Math.floor(now.getMinutes() / step) * step };
}

/* ---------------------------------------------------------------- props -- */

export type PickerSide = "bottom" | "top" | "left" | "right";
export type PickerAlign = "start" | "center" | "end";

type NativeLike = {
  id?: string;
  name?: string;
  form?: string;
  required?: boolean;
  disabled?: boolean;
  placeholder?: string;
  autoFocus?: boolean;
  "aria-label"?: string;
  "aria-labelledby"?: string;
  "aria-describedby"?: string;
  "aria-invalid"?: boolean | "true" | "false";
};

type PickerBase = NativeLike & {
  value?: string | null;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
  /** Native-compatible handler: receives `{ target: { value, name } }`. */
  onChange?: (event: ChangeEvent<HTMLInputElement>) => void;
  /** Where the popup opens first; it flips when that side has no room. Default bottom. */
  side?: PickerSide;
  /** Which edge of the field the popup lines up with. Default start. */
  align?: PickerAlign;
  /** On the wrapper (width, grid placement). */
  className?: string;
  inputClassName?: string;
};

export type DatePickerProps = PickerBase & {
  /** Earliest day (`YYYY-MM-DD`). */
  min?: string;
  /** Latest day (`YYYY-MM-DD`). */
  max?: string;
  isDisabled?: (iso: string) => boolean;
};

export type TimePickerProps = PickerBase & {
  /** Minutes between the listed minutes. Default 5; any minute can be typed. */
  step?: number;
};

export type DateTimePickerProps = PickerBase & {
  /** Earliest moment (`YYYY-MM-DDTHH:MM`, or a date). */
  min?: string;
  /** Latest moment (`YYYY-MM-DDTHH:MM`, or a date). */
  max?: string;
  step?: number;
};

type Kind = "date" | "time" | "datetime";

/* ---------------------------------------------------------------- state -- */

/**
 * The value (controlled or not), the text in the field, and one commit path
 * that reports a change exactly once, as the native control's change event did.
 */
function usePickerValue(props: PickerBase, parse: (text: string) => string | null, show: (value: string) => string) {
  const { value, defaultValue, onValueChange, onChange, name } = props;
  const [internal, setInternal] = useState(() => parse(defaultValue ?? "") ?? "");
  const controlled = value !== undefined;
  const current = controlled ? (parse(value ?? "") ?? "") : internal;
  const [draft, setDraft] = useState(() => show(current));
  const [touched, setTouched] = useState(false);

  // A new value from outside (or from the popup) rewrites the text — unless
  // the text already says it, or is a half-typed entry that parses to nothing.
  const [seen, setSeen] = useState(current);
  if (seen !== current) {
    setSeen(current);
    if ((parse(draft) ?? "") !== current) setDraft(show(current));
  }

  function commit(next: string) {
    if (next === current) return;
    if (!controlled) setInternal(next);
    onValueChange?.(next);
    if (onChange) {
      const target = { value: next, name: name ?? "" };
      onChange({ target, currentTarget: target } as unknown as ChangeEvent<HTMLInputElement>);
    }
  }

  return { current, draft, setDraft, touched, setTouched, commit };
}

/* ---------------------------------------------------------------- shell -- */

const trailingButton =
  "grid size-10 shrink-0 place-content-center rounded-[10px] text-soft-foreground outline-none transition-colors duration-150 hover:text-foreground focus-visible:shadow-focus-neutral disabled:cursor-not-allowed disabled:text-disabled data-popup-open:text-primary [&_svg]:size-5";

const popupClass =
  "uz-popup max-h-[var(--available-height)] max-w-[var(--available-width)] overflow-y-auto overscroll-contain rounded-xl bg-surface-1 p-3 text-foreground shadow-regular-md ring-1 ring-line ring-inset outline-none";

/** The phone bottom sheet: full width, square foot, clear of the home indicator. */
const sheetClass =
  "max-sm:w-full max-sm:max-w-none max-sm:max-h-[85dvh] max-sm:rounded-b-none max-sm:pb-[max(0.75rem,env(safe-area-inset-bottom))]";

const footerButton =
  "inline-flex h-10 items-center justify-center rounded-[10px] px-3 text-label-sm outline-none transition-colors duration-150 hover:bg-weak focus-visible:shadow-focus-neutral disabled:cursor-not-allowed disabled:text-disabled disabled:hover:bg-transparent";

/** What the shell puts on the field — never the value props, which usePickerValue reads. */
function fieldOf(props: PickerBase) {
  const { id, name, form, required, disabled, placeholder, autoFocus, side, align, className, inputClassName } = props;
  return {
    id,
    name,
    form,
    required,
    disabled,
    placeholder,
    autoFocus,
    side,
    align,
    className,
    inputClassName,
    "aria-label": props["aria-label"],
    "aria-labelledby": props["aria-labelledby"],
    "aria-describedby": props["aria-describedby"],
    "aria-invalid": props["aria-invalid"],
  };
}

type ShellProps = ReturnType<typeof fieldOf> & {
  kind: Kind;
  icon: ReactNode;
  triggerLabel: string;
  placeholderText: string;
  state: ReturnType<typeof usePickerValue>;
  parse: (text: string) => string | null;
  show: (value: string) => string;
  /** Why the typed value cannot be taken, or null. */
  problem: string | null;
  /** Below 640px, a bottom sheet instead of an anchored popup. */
  sheet?: boolean;
  open: boolean;
  onOpenChange: (open: boolean, reason: string) => void;
  children: ReactNode;
};

function PickerShell({
  kind,
  icon,
  triggerLabel,
  placeholderText,
  state,
  parse,
  show,
  problem,
  sheet = false,
  open,
  onOpenChange,
  children,
  side = "bottom",
  align = "start",
  className,
  inputClassName,
  id,
  name,
  form,
  required,
  disabled,
  placeholder,
  autoFocus,
  "aria-invalid": ariaInvalid,
  ...aria
}: ShellProps) {
  const { lang } = useLanguage();
  const copy = pickerCopy[lang];
  const popupId = useId();
  const anchorRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const popupRef = useRef<HTMLDivElement | null>(null);
  const portalRef = useRef<HTMLElement | null>(null);
  const { current, draft, setDraft, touched, setTouched, commit } = state;

  // The browser blocks the form with this message, as it did for the native
  // control's bad or out-of-range entry.
  useEffect(() => {
    inputRef.current?.setCustomValidity(problem ?? "");
  }, [problem]);

  // A choice made in the popup closes it from here, not through Base UI's
  // dismissal, so focus is handed back to the field by hand.
  const wasOpen = useRef(false);
  useEffect(() => {
    if (wasOpen.current && !open) {
      const active = document.activeElement;
      if (!active || active === document.body || popupRef.current?.contains(active)) inputRef.current?.focus();
    }
    wasOpen.current = open;
  }, [open]);

  function onInput(event: ChangeEvent<HTMLInputElement>) {
    const text = event.target.value;
    setDraft(text);
    if (!text.trim()) commit("");
    else {
      const parsed = parse(text);
      if (parsed) commit(parsed);
    }
  }

  function onBlur() {
    setTouched(true);
    const parsed = parse(draft);
    if (parsed) setDraft(show(parsed));
    // An entry that is not a date is no value, as on the native control.
    else if (draft.trim()) commit("");
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown" && !open) {
      event.preventDefault();
      onOpenChange(true, "keyboard");
    } else if (event.key === "Enter") {
      const parsed = parse(draft);
      if (parsed) setDraft(show(parsed));
    }
  }

  const invalid = ariaInvalid === true || ariaInvalid === "true" || (touched && problem !== null);
  const clearable = !disabled && draft !== "";

  return (
    <Popover.Root open={open} onOpenChange={(next, details) => onOpenChange(next, details.reason)}>
      <div
        ref={(node) => {
          anchorRef.current = node;
          if (node) portalRef.current = node.closest("dialog") ?? document.body;
        }}
        className={cn("group/picker relative w-full min-w-0", className)}
      >
        <input
          ref={inputRef}
          id={id}
          type="text"
          role="combobox"
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-controls={open ? popupId : undefined}
          aria-autocomplete="none"
          aria-invalid={invalid || undefined}
          data-picker={kind}
          form={form}
          autoComplete="off"
          autoFocus={autoFocus}
          spellCheck={false}
          inputMode={kind === "datetime" ? "text" : "numeric"}
          placeholder={placeholder ?? placeholderText}
          value={draft}
          required={required}
          disabled={disabled}
          onChange={onInput}
          onBlur={onBlur}
          onKeyDown={onKeyDown}
          className={cn("h-10 w-full pl-3 tabular-nums", clearable ? "pr-20" : "pr-10", inputClassName)}
          {...aria}
        />
        {name ? <input type="hidden" name={name} value={current} form={form} disabled={disabled} /> : null}
        <span className="absolute inset-y-0 right-0 flex items-center">
          {clearable ? (
            <button
              type="button"
              tabIndex={-1}
              aria-label={copy.clear}
              className={trailingButton}
              onClick={() => {
                setDraft("");
                commit("");
                inputRef.current?.focus();
              }}
            >
              <X aria-hidden="true" className="size-4.5!" />
            </button>
          ) : null}
          <Popover.Trigger disabled={disabled} aria-label={triggerLabel} className={trailingButton}>
            {icon}
          </Popover.Trigger>
        </span>
      </div>
      <Popover.Portal container={portalRef}>
        {sheet ? <Popover.Backdrop className="fixed inset-0 z-[var(--uz-z-menu)] bg-[hsl(var(--uz-shadow-gray)/0.24)] sm:hidden" /> : null}
        <Popover.Positioner
          anchor={anchorRef}
          // Fixed, so a <dialog>'s overflow neither clips the popup nor bounds its collisions.
          positionMethod="fixed"
          side={side}
          align={align}
          sideOffset={6}
          collisionPadding={12}
          // The sheet overrides the positioner's inline placement, hence the !.
          className={cn("z-[var(--uz-z-menu)] outline-none", sheet && "max-sm:fixed! max-sm:inset-x-0! max-sm:top-auto! max-sm:bottom-0! max-sm:transform-none!")}
        >
          <Popover.Popup
            ref={popupRef}
            id={popupId}
            aria-label={triggerLabel}
            initialFocus={() => popupRef.current?.querySelector<HTMLElement>('[data-cal-item][tabindex="0"], [data-time-item][tabindex="0"]') ?? true}
            finalFocus={inputRef}
            className={cn(popupClass, sheet && sheetClass)}
          >
            {children}
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}

function PopupFooter({ children }: { children: ReactNode }) {
  return <div className="mt-2 flex items-center gap-1 border-t border-line pt-2">{children}</div>;
}

/* ----------------------------------------------------------- date picker -- */

export function DatePicker(props: DatePickerProps) {
  const { min: minProp, max: maxProp, isDisabled } = props;
  const { lang } = useLanguage();
  const copy = pickerCopy[lang];
  const state = usePickerValue(props, parseDateText, showDate);
  const [open, setOpen] = useState(false);
  const min = fromIsoDate(minProp) ? minProp : undefined;
  const max = fromIsoDate(maxProp) ? maxProp : undefined;
  const today = todayIso();
  const todayOff = Boolean((min && today < min) || (max && today > max) || isDisabled?.(today));

  const parsed = parseDateText(state.draft);
  const problem = !state.draft.trim()
    ? null
    : !parsed
      ? copy.invalidDate
      : min && parsed < min
        ? fill(copy.beforeMin, showDate(min))
        : max && parsed > max
          ? fill(copy.afterMax, showDate(max))
          : isDisabled?.(parsed)
            ? copy.unavailable
            : null;

  const choose = (iso: string) => {
    state.commit(iso);
    state.setDraft(showDate(iso));
    setOpen(false);
  };

  return (
    <PickerShell
      {...fieldOf(props)}
      kind="date"
      icon={<CalendarDays aria-hidden="true" />}
      triggerLabel={copy.chooseDate}
      placeholderText={copy.datePlaceholder}
      state={state}
      parse={parseDateText}
      show={showDate}
      problem={problem}
      sheet
      open={open}
      onOpenChange={(next) => setOpen(next)}
    >
      <Calendar className="max-sm:w-full" value={state.current || null} onValueChange={choose} min={min} max={max} isDisabled={isDisabled} />
      <PopupFooter>
        <button type="button" className={cn(footerButton, "text-primary")} disabled={todayOff} onClick={() => choose(today)}>
          {copy.today}
        </button>
        <button type="button" className={cn(footerButton, "ml-auto text-muted-foreground")} disabled={!state.current && !state.draft} onClick={() => choose("")}>
          {copy.clear}
        </button>
      </PopupFooter>
    </PickerShell>
  );
}

/* ---------------------------------------------------------- time columns -- */

function TimeColumn({
  label,
  values,
  selected,
  near,
  onPick,
  columnRef,
  className,
}: {
  label: string;
  values: number[];
  selected: number | null;
  /** With nothing chosen, the value the column opens on (the current hour). */
  near?: number;
  onPick: (value: number) => void;
  columnRef?: React.RefObject<HTMLDivElement | null>;
  className?: string;
}) {
  const labelId = useId();
  const selectedIndex = selected === null ? -1 : values.indexOf(selected);
  const [active, setActive] = useState(Math.max(0, selectedIndex >= 0 ? selectedIndex : near === undefined ? 0 : values.indexOf(near)));
  const listRef = useRef<HTMLDivElement | null>(null);

  // Opens scrolled to the chosen value, centred in the column.
  useLayoutEffect(() => {
    const node = listRef.current;
    if (columnRef) columnRef.current = node;
    const item = node?.querySelector<HTMLElement>('[tabindex="0"]');
    if (node && item) node.scrollTop = item.offsetTop - node.clientHeight / 2 + item.offsetHeight / 2;
  }, [columnRef]);

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const last = values.length - 1;
    const moves: Record<string, number> = {
      ArrowUp: active - 1,
      ArrowDown: active + 1,
      PageUp: active - 6,
      PageDown: active + 6,
      Home: 0,
      End: last,
    };
    if (!(event.key in moves)) return;
    event.preventDefault();
    const next = Math.min(last, Math.max(0, moves[event.key]));
    listRef.current?.querySelectorAll<HTMLElement>("[data-time-item]")[next]?.focus();
  }

  return (
    <div className={cn("grid min-w-18 content-start gap-1", className)}>
      <p id={labelId} className="px-2 text-center text-label-xs text-soft-foreground">
        {label}
      </p>
      <div
        ref={listRef}
        role="listbox"
        aria-labelledby={labelId}
        onKeyDown={onKeyDown}
        className="relative grid max-h-40 gap-0.5 overflow-y-auto overscroll-contain [scrollbar-width:thin] sm:max-h-72"
      >
        {values.map((value, index) => (
          <button
            key={value}
            type="button"
            role="option"
            data-time-item=""
            aria-selected={value === selected}
            tabIndex={index === active ? 0 : -1}
            onFocus={() => setActive(index)}
            onClick={() => onPick(value)}
            className="h-10 shrink-0 rounded-[10px] px-3 text-paragraph-sm text-foreground tabular-nums outline-none transition-colors duration-150 hover:bg-weak focus-visible:shadow-focus-primary aria-selected:bg-brand-solid aria-selected:font-medium aria-selected:text-on-brand"
          >
            {pad(value)}
          </button>
        ))}
      </div>
    </div>
  );
}

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

function minuteList(step: number, include: number | null) {
  const safe = Number.isFinite(step) && step >= 1 && step <= 30 ? Math.floor(step) : 5;
  const list = Array.from({ length: Math.ceil(60 / safe) }, (_, index) => index * safe);
  if (include !== null && !list.includes(include)) list.push(include);
  return list.sort((a, b) => a - b);
}

/** Moves focus into the minute column once an hour is chosen. */
function focusColumn(column: HTMLDivElement | null) {
  column?.querySelector<HTMLElement>('[aria-selected="true"], [tabindex="0"]')?.focus();
}

type Staged = { date: string | null; hours: number | null; minutes: number | null };

/**
 * Open state plus a synchronous "is it open now". A choice closes the popup
 * from here; Base UI may then report the same close, and the staged-value
 * flush must not run a second time with what was staged before the choice.
 */
function usePopupOpen() {
  const [open, setState] = useState(false);
  const now = useRef(false);
  const setOpen = useCallback((next: boolean) => {
    now.current = next;
    setState(next);
  }, []);
  const isOpen = useCallback(() => now.current, []);
  return { open, setOpen, isOpen };
}

const splitTime = (value: string) => (value ? { hours: Number(value.slice(0, 2)), minutes: Number(value.slice(3, 5)) } : { hours: null, minutes: null });

/* ----------------------------------------------------------- time picker -- */

export function TimePicker(props: TimePickerProps) {
  const { step = 5 } = props;
  const { lang } = useLanguage();
  const copy = pickerCopy[lang];
  const state = usePickerValue(props, parseTimeText, showTime);
  const { open, setOpen, isOpen } = usePopupOpen();
  const [staged, setStaged] = useState<Staged>({ date: null, hours: null, minutes: null });
  const minutesRef = useRef<HTMLDivElement | null>(null);

  const problem = state.draft.trim() && !parseTimeText(state.draft) ? copy.invalidTime : null;
  const toValue = (hours: number, minutes: number) => `${pad(hours)}:${pad(minutes)}`;

  // Choosing an hour only stages it; the minute (or closing the popup) commits,
  // so a caller that saves on every change saves once. Escape discards.
  function openChange(next: boolean, reason: string) {
    if (!next && !isOpen()) return;
    if (next) setStaged({ date: null, ...splitTime(state.current) });
    else if (reason !== "escape-key" && staged.hours !== null) state.commit(toValue(staged.hours, staged.minutes ?? 0));
    setOpen(next);
  }

  function finish(value: string) {
    state.commit(value);
    state.setDraft(value);
    setOpen(false);
  }

  const now = () => {
    const date = new Date();
    finish(toValue(date.getHours(), date.getMinutes()));
  };

  return (
    <PickerShell
      {...fieldOf(props)}
      kind="time"
      icon={<Clock aria-hidden="true" />}
      triggerLabel={copy.chooseTime}
      placeholderText={copy.timePlaceholder}
      state={state}
      parse={parseTimeText}
      show={showTime}
      problem={problem}
      open={open}
      onOpenChange={openChange}
    >
      <div className="flex gap-2">
        <TimeColumn
          label={copy.hours}
          values={HOURS}
          selected={staged.hours}
          near={new Date().getHours()}
          onPick={(hours) => {
            setStaged((prev) => ({ ...prev, hours }));
            focusColumn(minutesRef.current);
          }}
          className="flex-1"
        />
        <TimeColumn
          label={copy.minutes}
          values={minuteList(step, staged.minutes)}
          selected={staged.minutes}
          columnRef={minutesRef}
          onPick={(minutes) => finish(toValue(staged.hours ?? nowParts(step).hours, minutes))}
          className="flex-1"
        />
      </div>
      <PopupFooter>
        <button type="button" className={cn(footerButton, "text-primary")} onClick={now}>
          {copy.now}
        </button>
        <button type="button" className={cn(footerButton, "ml-auto text-muted-foreground")} disabled={!state.current && !state.draft} onClick={() => finish("")}>
          {copy.clear}
        </button>
      </PopupFooter>
    </PickerShell>
  );
}

/* ------------------------------------------------------- date-time picker -- */

export function DateTimePicker(props: DateTimePickerProps) {
  const { min: minProp, max: maxProp, step = 5 } = props;
  const { lang } = useLanguage();
  const copy: PickerCopy = pickerCopy[lang];
  const state = usePickerValue(props, parseDateTimeText, showDateTime);
  const { open, setOpen, isOpen } = usePopupOpen();
  const [staged, setStaged] = useState<Staged>({ date: null, hours: null, minutes: null });
  const minutesRef = useRef<HTMLDivElement | null>(null);

  // min / max may be a moment or a bare date; the calendar bounds days by the date part.
  const bound = (value: string | undefined, edge: string) =>
    value ? (parseDateTimeText(value) ?? (parseDateText(value) ? `${parseDateText(value)}T${edge}` : undefined)) : undefined;
  const min = bound(minProp, "00:00");
  const max = bound(maxProp, "23:59");

  const parsed = parseDateTimeText(state.draft);
  const problem = !state.draft.trim()
    ? null
    : !parsed
      ? copy.invalidDateTime
      : min && parsed < min
        ? fill(copy.beforeMin, showDateTime(min))
        : max && parsed > max
          ? fill(copy.afterMax, showDateTime(max))
          : null;

  const toValue = (s: Staged) => (s.date ? `${s.date}T${pad(s.hours ?? 0)}:${pad(s.minutes ?? 0)}` : "");

  function openChange(next: boolean, reason: string) {
    if (!next && !isOpen()) return;
    if (next) setStaged(state.current ? { date: state.current.slice(0, 10), ...splitTime(state.current.slice(11, 16)) } : { date: null, hours: null, minutes: null });
    else if (reason !== "escape-key" && staged.date) state.commit(toValue(staged));
    setOpen(next);
  }

  function finish(value: string) {
    state.commit(value);
    state.setDraft(showDateTime(value));
    setOpen(false);
  }

  function now() {
    const date = new Date();
    finish(`${todayIso()}T${pad(date.getHours())}:${pad(date.getMinutes())}`);
  }

  return (
    <PickerShell
      {...fieldOf(props)}
      kind="datetime"
      icon={<CalendarDays aria-hidden="true" />}
      triggerLabel={copy.chooseDateTime}
      placeholderText={`${copy.datePlaceholder} ${copy.timePlaceholder}`}
      state={state}
      parse={parseDateTimeText}
      show={showDateTime}
      problem={problem}
      sheet
      open={open}
      onOpenChange={openChange}
    >
      <div className="flex flex-col gap-3 sm:flex-row">
        <Calendar
          className="max-sm:w-full"
          value={staged.date}
          min={min?.slice(0, 10)}
          max={max?.slice(0, 10)}
          onValueChange={(date) =>
            // A day chosen before any time takes the current time, visibly, in the columns.
            setStaged((prev) => (prev.hours === null ? { date, ...nowParts(step) } : { ...prev, date }))
          }
        />
        <div className="flex gap-2 border-line max-sm:border-t max-sm:pt-3 sm:border-l sm:pl-3">
          <TimeColumn
            label={copy.hours}
            values={HOURS}
            selected={staged.hours}
            near={new Date().getHours()}
            onPick={(hours) => {
              setStaged((prev) => ({ ...prev, hours, minutes: prev.minutes ?? 0 }));
              focusColumn(minutesRef.current);
            }}
            className="max-sm:flex-1"
          />
          <TimeColumn
            label={copy.minutes}
            values={minuteList(step, staged.minutes)}
            selected={staged.minutes}
            columnRef={minutesRef}
            onPick={(minutes) => {
              const next = { ...staged, minutes, hours: staged.hours ?? nowParts(step).hours };
              if (next.date) finish(toValue(next));
              else setStaged(next);
            }}
            className="max-sm:flex-1"
          />
        </div>
      </div>
      <PopupFooter>
        <button type="button" className={cn(footerButton, "text-primary")} onClick={now}>
          {copy.now}
        </button>
        <button type="button" className={cn(footerButton, "text-muted-foreground")} disabled={!state.current && !state.draft} onClick={() => finish("")}>
          {copy.clear}
        </button>
        <button
          type="button"
          className={cn(footerButton, "ml-auto bg-brand-solid text-on-brand hover:bg-brand-solid/90 disabled:bg-weak")}
          disabled={!staged.date}
          onClick={() => finish(toValue(staged))}
        >
          {copy.done}
        </button>
      </PopupFooter>
    </PickerShell>
  );
}
