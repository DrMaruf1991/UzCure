"use client";

/**
 * Calendar — the kit's month grid, used on its own and inside DatePicker /
 * DateTimePicker (./date-picker.tsx).
 *
 *   <Calendar value="2026-09-26" onValueChange={…} />           one day
 *   <Calendar mode="range" value={{ start, end }} onValueChange={…} />
 *
 * Values are ISO calendar dates (`YYYY-MM-DD`). Internally every date is a UTC
 * midnight, so a day is a day whatever the browser's time zone; "today" is the
 * reader's local date.
 *
 * Weeks start on Monday (the product's four locales all do). Month and weekday
 * names come from `formatDateTime`, which substitutes the Uzbek Latin names
 * Chrome does not ship.
 *
 * Keyboard (WAI-ARIA date grid): arrows move a day / a week, Home / End go to
 * the week's first / last day, PageUp / PageDown a month (with Shift a year),
 * Enter or Space chooses. The month and year buttons in the header switch to a
 * month or a year grid, where arrows move and Enter chooses.
 */
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { pickerCopy } from "@/lib/picker-copy";

/* ------------------------------------------------------------ date math -- */

export const pad = (value: number, width = 2) => String(value).padStart(width, "0");

/** A UTC midnight; out-of-range parts roll over, as Date.UTC does. */
function utc(year: number, month: number, day: number): Date {
  const date = new Date(0);
  // setUTCFullYear, not Date.UTC: the latter reads years 0–99 as 1900–1999.
  date.setUTCFullYear(year, month, day);
  return date;
}

/** The date, or null when the parts name no real day (31 February). */
export function makeDate(year: number, month: number, day: number): Date | null {
  const date = utc(year, month, day);
  return date.getUTCFullYear() === year && date.getUTCMonth() === month && date.getUTCDate() === day ? date : null;
}

export function toIsoDate(date: Date): string {
  return `${pad(date.getUTCFullYear(), 4)}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())}`;
}

export function fromIsoDate(value: string | null | undefined): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value ?? "");
  return match ? makeDate(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : null;
}

/** The reader's local date. */
export function todayIso(): string {
  const now = new Date();
  return `${pad(now.getFullYear(), 4)}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

const validIso = (value: string | null | undefined) => (fromIsoDate(value) ? (value as string) : null);

function addDays(iso: string, days: number): string {
  const date = fromIsoDate(iso) as Date;
  return toIsoDate(utc(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate() + days));
}

/** The same day `months` later, clamped to the target month's length. */
function addMonths(iso: string, months: number): string {
  const date = fromIsoDate(iso) as Date;
  const first = utc(date.getUTCFullYear(), date.getUTCMonth() + months, 1);
  const last = utc(first.getUTCFullYear(), first.getUTCMonth() + 1, 0).getUTCDate();
  return toIsoDate(utc(first.getUTCFullYear(), first.getUTCMonth(), Math.min(date.getUTCDate(), last)));
}

/** 0 = Monday … 6 = Sunday. */
const weekdayOf = (iso: string) => ((fromIsoDate(iso) as Date).getUTCDay() + 6) % 7;
const yearOf = (iso: string) => Number(iso.slice(0, 4));
const monthOf = (iso: string) => Number(iso.slice(5, 7)) - 1;

/** Month and weekday names in the reader's language, for a UTC date. */
function name(lang: LanguageCode, iso: string, options: Intl.DateTimeFormatOptions): string {
  return formatDateTime(lang, fromIsoDate(iso), { ...options, timeZone: "UTC" });
}

const capitalise = (text: string) => text.charAt(0).toLocaleUpperCase() + text.slice(1);

/** A date the reader can read out: "Saturday, 26 September 2026". */
export function longDateLabel(lang: LanguageCode, iso: string): string {
  return name(lang, iso, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
}

/* ------------------------------------------------------------- calendar -- */

export type CalendarRange = { start: string | null; end: string | null };

type CalendarCommon = {
  /** Earliest day that can be chosen (`YYYY-MM-DD`). */
  min?: string;
  /** Latest day that can be chosen (`YYYY-MM-DD`). */
  max?: string;
  /** Days that cannot be chosen besides those outside min/max. */
  isDisabled?: (iso: string) => boolean;
  /** A day in the month shown first, when there is no value. Defaults to today. */
  defaultMonth?: string;
  className?: string;
  "aria-label"?: string;
};

export type CalendarProps = CalendarCommon &
  (
    | { mode?: "single"; value?: string | null; onValueChange?: (value: string) => void }
    | { mode: "range"; value?: CalendarRange | null; onValueChange?: (value: CalendarRange) => void }
  );

type View = "days" | "months" | "years";

/** Years shown on one page of the year grid. */
const YEAR_PAGE = 12;

const navButton =
  "grid size-10 shrink-0 place-content-center rounded-[10px] text-muted-foreground outline-none transition-colors duration-150 hover:bg-weak hover:text-foreground focus-visible:shadow-focus-neutral disabled:cursor-not-allowed disabled:text-disabled disabled:hover:bg-transparent [&_svg]:size-5";

const headerButton =
  "inline-flex h-10 min-w-0 items-center gap-1 rounded-[10px] px-2 text-label-sm text-foreground outline-none transition-colors duration-150 hover:bg-weak focus-visible:shadow-focus-neutral aria-pressed:bg-weak";

const pickButton =
  "h-10 rounded-[10px] px-2 text-paragraph-sm text-foreground tabular-nums outline-none transition-colors duration-150 hover:bg-weak focus-visible:shadow-focus-primary aria-disabled:cursor-not-allowed aria-disabled:text-disabled aria-disabled:hover:bg-transparent aria-pressed:bg-brand-solid aria-pressed:font-medium aria-pressed:text-on-brand";

export function Calendar(props: CalendarProps) {
  const { isDisabled, defaultMonth, className } = props;
  const { lang } = useLanguage();
  const copy = pickerCopy[lang];
  const labelId = useId();
  const min = validIso(props.min) ?? undefined;
  const max = validIso(props.max) ?? undefined;
  const range = props.mode === "range";
  const start = validIso(props.mode === "range" ? props.value?.start : props.value);
  const end = props.mode === "range" ? validIso(props.value?.end) : null;
  const [today] = useState(todayIso);

  const clamp = (iso: string) => (min && iso < min ? min : max && iso > max ? max : iso);
  const off = (iso: string) => Boolean((min && iso < min) || (max && iso > max) || isDisabled?.(iso));

  // The focused day also decides the month on screen, so the two never disagree.
  const [focus, setFocus] = useState(() => clamp(start ?? validIso(defaultMonth) ?? today));
  const [view, setView] = useState<View>("days");
  const [yearPage, setYearPage] = useState(() => yearOf(focus) - 6);
  const [hover, setHover] = useState<string | null>(null);
  const gridRef = useRef<HTMLDivElement>(null);
  // Set by keyboard moves and view switches; the effect below then moves DOM focus.
  const moveFocus = useRef(false);

  // A value that changes from outside (typed into a DatePicker) brings its month into view.
  const [seen, setSeen] = useState(start);
  if (seen !== start) {
    setSeen(start);
    if (start) setFocus(clamp(start));
  }

  useEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    gridRef.current?.querySelector<HTMLElement>('[data-cal-item][tabindex="0"]')?.focus();
  }, [focus, view, yearPage]);

  const monthNames = useMemo(
    () => Array.from({ length: 12 }, (_, month) => capitalise(name(lang, `2024-${pad(month + 1)}-01`, { month: "long" }))),
    [lang],
  );
  // 2024-01-01 was a Monday.
  const weekdays = useMemo(
    () =>
      Array.from({ length: 7 }, (_, day) => {
        const iso = `2024-01-${pad(day + 1)}`;
        return { short: capitalise(name(lang, iso, { weekday: "short" }).replace(/\.$/, "")), long: name(lang, iso, { weekday: "long" }) };
      }),
    [lang],
  );

  const year = yearOf(focus);
  const month = monthOf(focus);
  const monthStart = `${focus.slice(0, 8)}01`;
  const minYear = min ? yearOf(min) : -Infinity;
  const maxYear = max ? yearOf(max) : Infinity;

  function go(next: string, keyboard = false) {
    const target = clamp(next);
    if (view === "years" && (yearOf(target) < yearPage || yearOf(target) >= yearPage + YEAR_PAGE)) {
      setYearPage(yearOf(target) - (yearOf(target) < yearPage ? YEAR_PAGE - 1 : 0));
    }
    moveFocus.current = keyboard;
    setFocus(target);
  }

  function switchView(next: View) {
    const target = view === next ? "days" : next;
    if (target === "years") setYearPage(year - 6);
    moveFocus.current = true;
    setView(target);
  }

  function pick(iso: string) {
    if (off(iso)) return;
    setFocus(iso);
    if (props.mode === "range") {
      if (!start || end) props.onValueChange?.({ start: iso, end: null });
      else if (iso < start) props.onValueChange?.({ start: iso, end: start });
      else props.onValueChange?.({ start, end: iso });
      setHover(null);
    } else {
      props.onValueChange?.(iso);
    }
  }

  /* Header arrows: a month, a year, or a page of years. */
  const step = view === "days" ? 1 : 12;
  const prevDisabled =
    view === "years" ? yearPage - 1 < minYear : view === "months" ? year - 1 < minYear : Boolean(min && addMonths(monthStart, -1).slice(0, 7) < min.slice(0, 7));
  const nextDisabled =
    view === "years" ? yearPage + YEAR_PAGE > maxYear : view === "months" ? year + 1 > maxYear : Boolean(max && addMonths(monthStart, 1).slice(0, 7) > max.slice(0, 7));
  const shift = (direction: -1 | 1) => {
    if (view === "years") setYearPage((page) => page + direction * YEAR_PAGE);
    else go(addMonths(focus, direction * step));
  };
  const prevLabel = view === "years" ? copy.previousYears : view === "months" ? copy.previousYear : copy.previousMonth;
  const nextLabel = view === "years" ? copy.nextYears : view === "months" ? copy.nextYear : copy.nextMonth;

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const moves: Record<string, () => string> =
      view === "days"
        ? {
            ArrowLeft: () => addDays(focus, -1),
            ArrowRight: () => addDays(focus, 1),
            ArrowUp: () => addDays(focus, -7),
            ArrowDown: () => addDays(focus, 7),
            Home: () => addDays(focus, -weekdayOf(focus)),
            End: () => addDays(focus, 6 - weekdayOf(focus)),
            PageUp: () => addMonths(focus, event.shiftKey ? -12 : -1),
            PageDown: () => addMonths(focus, event.shiftKey ? 12 : 1),
          }
        : {
            // Months and years share a 3-column grid; a year is 12 months.
            ArrowLeft: () => addMonths(focus, view === "months" ? -1 : -12),
            ArrowRight: () => addMonths(focus, view === "months" ? 1 : 12),
            ArrowUp: () => addMonths(focus, view === "months" ? -3 : -36),
            ArrowDown: () => addMonths(focus, view === "months" ? 3 : 36),
            PageUp: () => addMonths(focus, -12 * (view === "months" ? 1 : YEAR_PAGE)),
            PageDown: () => addMonths(focus, 12 * (view === "months" ? 1 : YEAR_PAGE)),
          };
    const move = moves[event.key];
    if (!move) return;
    event.preventDefault();
    go(move(), true);
  }

  /* Range band: the chosen span, or the span the pointer would choose. */
  const rangeEnd = range ? (end ?? (start && hover ? hover : null)) : null;
  const lo = start && rangeEnd ? (rangeEnd < start ? rangeEnd : start) : start;
  const hi = start && rangeEnd ? (rangeEnd < start ? start : rangeEnd) : start;

  const gridStart = addDays(monthStart, -weekdayOf(monthStart));
  const weeks = Array.from({ length: 6 }, (_, week) => Array.from({ length: 7 }, (_, day) => addDays(gridStart, week * 7 + day)));
  const heading = view === "years" ? `${yearPage} – ${yearPage + YEAR_PAGE - 1}` : `${monthNames[month]} ${year}`;

  let body: ReactNode;
  if (view === "days") {
    body = (
      <table role="grid" aria-labelledby={labelId} className="w-full table-fixed border-separate border-spacing-x-0 border-spacing-y-0.5" onMouseLeave={() => setHover(null)}>
        <thead>
          <tr>
            {weekdays.map((weekday) => (
              <th key={weekday.long} scope="col" abbr={weekday.long} className="h-8 p-0 text-center text-label-xs font-medium text-soft-foreground">
                {weekday.short}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {weeks.map((days) => (
            <tr key={days[0]}>
              {days.map((iso, column) => {
                const disabled = off(iso);
                const outside = monthOf(iso) !== month;
                const endpoint = iso === start || (range && iso === rangeEnd);
                const inBand = Boolean(range && lo && hi && lo !== hi && iso >= lo && iso <= hi);
                return (
                  <td
                    key={iso}
                    role="gridcell"
                    aria-selected={endpoint || inBand}
                    className={cn(
                      "p-0 text-center",
                      inBand && "bg-primary-soft",
                      inBand && (iso === lo || column === 0) && "rounded-l-[10px]",
                      inBand && (iso === hi || column === 6) && "rounded-r-[10px]",
                    )}
                  >
                    <button
                      type="button"
                      data-cal-item=""
                      data-iso={iso}
                      tabIndex={iso === focus ? 0 : -1}
                      aria-label={longDateLabel(lang, iso)}
                      aria-current={iso === today ? "date" : undefined}
                      aria-disabled={disabled || undefined}
                      onClick={() => pick(iso)}
                      onMouseEnter={range && start && !end ? () => setHover(iso) : undefined}
                      className={cn(
                        "relative mx-auto grid size-10 place-content-center rounded-[10px] text-paragraph-sm tabular-nums outline-none transition-colors duration-150 focus-visible:shadow-focus-primary",
                        endpoint
                          ? "bg-brand-solid font-medium text-on-brand"
                          : disabled
                            ? "cursor-not-allowed text-disabled"
                            : inBand
                              ? "text-primary-soft-foreground hover:bg-surface-1/60"
                              : outside
                                ? "text-soft-foreground hover:bg-weak"
                                : "text-foreground hover:bg-weak",
                        iso === today && "font-semibold",
                        iso === today &&
                          "after:absolute after:bottom-1 after:left-1/2 after:size-1 after:-translate-x-1/2 after:rounded-full",
                        iso === today && (endpoint ? "after:bg-on-brand" : "after:bg-primary"),
                      )}
                    >
                      {Number(iso.slice(8))}
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    );
  } else if (view === "months") {
    body = (
      <div role="group" aria-labelledby={labelId} className="grid grid-cols-3 content-around gap-1">
        {monthNames.map((label, index) => {
          const first = `${pad(year, 4)}-${pad(index + 1)}-01`;
          const last = addDays(addMonths(first, 1), -1);
          const disabled = Boolean((min && last < min) || (max && first > max));
          return (
            <button
              key={label}
              type="button"
              data-cal-item=""
              tabIndex={index === month ? 0 : -1}
              aria-pressed={index === month}
              aria-disabled={disabled || undefined}
              onClick={() => {
                if (disabled) return;
                go(addMonths(focus, index - month), true);
                setView("days");
              }}
              className={cn(pickButton, "truncate")}
            >
              {label}
            </button>
          );
        })}
      </div>
    );
  } else {
    body = (
      <div role="group" aria-labelledby={labelId} className="grid grid-cols-3 content-around gap-1">
        {Array.from({ length: YEAR_PAGE }, (_, index) => yearPage + index).map((value) => {
          const disabled = value < minYear || value > maxYear;
          // Paged away from the focused year: the page's first year takes the tab stop.
          const tabStop = year >= yearPage && year < yearPage + YEAR_PAGE ? year : yearPage;
          return (
            <button
              key={value}
              type="button"
              data-cal-item=""
              tabIndex={value === tabStop ? 0 : -1}
              aria-pressed={value === year}
              aria-disabled={disabled || undefined}
              onClick={() => {
                if (disabled) return;
                go(addMonths(focus, (value - year) * 12), true);
                setView("days");
              }}
              className={pickButton}
            >
              {value}
            </button>
          );
        })}
      </div>
    );
  }

  return (
    <div role="group" aria-label={props["aria-label"] ?? copy.calendar} className={cn("grid w-70 max-w-full content-start gap-2", className)}>
      <div className="flex items-center justify-between gap-1">
        <button type="button" className={navButton} aria-label={prevLabel} disabled={prevDisabled} onClick={() => shift(-1)}>
          <ChevronLeft aria-hidden="true" />
        </button>
        <div className="flex min-w-0 items-center">
          {view === "years" ? (
            <button type="button" className={headerButton} aria-pressed onClick={() => switchView("years")}>
              <span className="tabular-nums">{heading}</span>
              <ChevronDown aria-hidden="true" className="size-4 shrink-0 rotate-180 text-soft-foreground" />
            </button>
          ) : (
            <>
              <button type="button" className={headerButton} aria-pressed={view === "months"} aria-label={`${copy.chooseMonth}: ${monthNames[month]}`} onClick={() => switchView("months")}>
                <span className="truncate">{monthNames[month]}</span>
                <ChevronDown aria-hidden="true" className={cn("size-4 shrink-0 text-soft-foreground transition-transform duration-200", view === "months" && "rotate-180")} />
              </button>
              <button type="button" className={headerButton} aria-label={`${copy.chooseYear}: ${year}`} onClick={() => switchView("years")}>
                <span className="tabular-nums">{year}</span>
                <ChevronDown aria-hidden="true" className="size-4 shrink-0 text-soft-foreground" />
              </button>
            </>
          )}
        </div>
        <button type="button" className={navButton} aria-label={nextLabel} disabled={nextDisabled} onClick={() => shift(1)}>
          <ChevronRight aria-hidden="true" />
        </button>
      </div>
      <span id={labelId} className="sr-only" aria-live="polite">
        {heading}
      </span>
      {/* As tall as the day grid, so the popup keeps its size between views. */}
      <div ref={gridRef} onKeyDown={onKeyDown} className="grid min-h-72">
        {body}
      </div>
    </div>
  );
}
