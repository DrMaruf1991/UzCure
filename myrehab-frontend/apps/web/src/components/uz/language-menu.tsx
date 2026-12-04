"use client";

/**
 * The four-language selector, ported from the legacy topbar dropdown.
 *
 * The HTML app carried this as `#langSelectorCurrent` in the authenticated top
 * bar and `.login-langdd` on sign-in: a short locale code as the trigger, a
 * four-item list, and the active entry marked. That behaviour is preserved; the
 * flag swatches are not, because a flag is a country and not a language — a
 * Russian-speaking user in Uzbekistan is not served by a Russian flag, and the
 * two Uzbek scripts share one flag, which made the legacy list ambiguous. Each
 * language is named in its own script instead, which is how Epic, NHS and Apple
 * present locale choice.
 */
import { useEffect, useRef, useState } from "react";
import { Check, Languages } from "lucide-react";

import { cn } from "@/lib/utils";
import { LANGUAGES, useLanguage } from "@/lib/i18n";

export function LanguageMenu({ className }: { className?: string }) {
  const { lang, setLanguage, t } = useLanguage();
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  // The menu carried the right ARIA — role="menu", menuitemradio, aria-checked,
  // Escape — but focus never entered it and ArrowDown did nothing, so a
  // keyboard user could open the language list and not reach any option. These
  // hold the item buttons so focus can move between them.
  const trigger = useRef<HTMLButtonElement>(null);
  const items = useRef<Array<HTMLButtonElement | null>>([]);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        // Returning focus to the trigger is the half of Escape that was
        // missing: closing the menu used to leave focus nowhere in particular.
        trigger.current?.focus();
      }
    }
    // Focus the checked language, so the menu opens where the reader already is.
    const checked = LANGUAGES.findIndex((entry) => entry.code === lang);
    (items.current[checked >= 0 ? checked : 0] ?? items.current[0])?.focus();
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open, lang]);

  const active = LANGUAGES.find((entry) => entry.code === lang) ?? LANGUAGES[0];

  return (
    <div ref={root} className={cn("relative", className)}>
      <button
        ref={trigger}
        type="button"
        onClick={() => setOpen((value) => !value)}
        onKeyDown={(event) => {
          // ArrowDown/Up open the menu from the trigger, which is what a menu
          // button is expected to do and what a keyboard user reaches for first.
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            setOpen(true);
          }
        }}
        aria-expanded={open}
        aria-haspopup="menu"
        aria-label={`${t("langLabel", "Language")}: ${active.label}`}
        title={`${t("langLabel", "Language")}: ${active.label}`}
        data-shell-language=""
        className="grid size-10 place-content-center rounded-[10px] text-muted-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground aria-expanded:bg-weak aria-expanded:text-foreground"
      >
        {/* Icon only, like the bell and the theme switch beside it; the
            language is named in the label and checked in the list. */}
        <Languages aria-hidden="true" className="size-5" />
      </button>

      {open ? (
        <div
          role="menu"
          aria-label={t("langLabel", "Language")}
          onKeyDown={(event) => {
            const last = LANGUAGES.length - 1;
            const current = items.current.findIndex((node) => node === document.activeElement);
            let next: number | null = null;
            if (event.key === "ArrowDown") next = current >= last ? 0 : current + 1;
            else if (event.key === "ArrowUp") next = current <= 0 ? last : current - 1;
            else if (event.key === "Home") next = 0;
            else if (event.key === "End") next = last;
            else if (event.key === "Tab") { setOpen(false); return; }
            if (next === null) return;
            event.preventDefault();
            items.current[next]?.focus();
          }}
          className="absolute right-0 z-[var(--uz-z-menu)] mt-2 grid w-56 animate-uz-pop origin-top-right rounded-xl bg-surface-1 p-1.5 shadow-regular-md ring-1 ring-inset ring-line"
        >
          {LANGUAGES.map((entry, index) => {
            const selected = entry.code === lang;
            return (
              <button
                key={entry.code}
                ref={(node) => { items.current[index] = node; }}
                type="button"
                role="menuitemradio"
                aria-checked={selected}
                onClick={() => {
                  setLanguage(entry.code);
                  setOpen(false);
                  trigger.current?.focus();
                }}
                className={cn(
                  "flex h-9 w-full items-center justify-between gap-3 rounded-sm px-2.5 text-left text-paragraph-sm text-foreground transition-colors duration-200 hover:bg-weak focus-visible:bg-weak",
                  selected && "font-medium",
                )}
              >
                {/* Each language names itself in its own script, so a reader who
                    cannot read the current interface language can still find it. */}
                <span lang={entry.code}>{entry.label}</span>
                <span className="flex items-center gap-2">
                  <span className="text-xs text-soft-foreground">{entry.short}</span>
                  <Check aria-hidden="true" className={cn("size-4 text-primary", !selected && "invisible")} />
                </span>
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
