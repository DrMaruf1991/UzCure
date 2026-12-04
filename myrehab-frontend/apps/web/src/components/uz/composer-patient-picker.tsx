"use client";

/**
 * The composer's patient field: one real text input, and the doctor's roster
 * listed under it as they type.
 *
 * THE INPUT STAYS THE SOURCE OF TRUTH. Every keystroke still goes through the
 * composer's own `onQuery` (updatePatientQuery), with its exact-match and
 * three-character rules, and choosing a row sends that row's canonical label
 * through the same function — so a chosen row and a typed exact label bind the
 * patient the same way, and what the field shows is what the server receives.
 *
 * A hand-rolled ARIA 1.2 combobox rather than the kit's searchable Select:
 * the Select owns its value and resets its text on blur, and this field's text
 * IS the value the binding rules read. The popup is drawn with the kit's popup
 * surface and rows, so it reads as the same family.
 *
 * AT REST, A BOUND FIELD SHOWS WHO, NOT THE WHOLE LABEL. The value stays the
 * canonical "name · diagnosis · ID" label (it is what the binding rules and
 * assistive technology read), but drawn in a half-width field it ended in an
 * ellipsis somewhere inside the diagnosis — "Dilnoza Ra…" in the rejected
 * round. While the field is not focused its text is transparent and the name
 * and ID are drawn over it; the diagnosis is already on the card's meta line.
 * Focus shows the real text again, so editing is exactly what it was.
 */
import { useEffect, useId, useMemo, useState, type KeyboardEvent, type ReactNode } from "react";
import { Check, ChevronDown, Search, X } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { composerCopy } from "@/lib/composer-copy";
import { cn } from "@/lib/utils";
import { Avatar } from "./primitives";
import { Input } from "./ui/field";

export type PickerPatient = { patient_id: number; name?: string | null; diagnosis?: string | null };

export function ComposerPatientPicker({
  id,
  patients,
  value,
  query,
  selected,
  labelOf,
  onQuery,
  placeholder,
  disabled,
}: {
  id: string;
  patients: PickerPatient[];
  /** What the field shows: the typed text, or the bound patient's label. */
  value: string;
  /** What the doctor typed ('' while the field shows the bound label); it filters the list. */
  query: string;
  selected: PickerPatient | null;
  labelOf: (patient: PickerPatient) => string;
  onQuery: (value: string) => void;
  placeholder: string;
  disabled?: boolean;
}) {
  const { lang } = useLanguage();
  const copy = composerCopy[lang];
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const [focused, setFocused] = useState(false);

  /* The bound patient's own label is not a search: opening the list on a bound
     field shows the whole roster, with the bound row marked. */
  const needle = query.trim().toLocaleLowerCase();
  const filtered = useMemo(() => {
    if (!needle || (selected && needle === labelOf(selected).toLocaleLowerCase())) return patients;
    return patients.filter((patient) =>
      [String(patient.patient_id), patient.name ?? "", patient.diagnosis ?? "", labelOf(patient)].some((text) =>
        text.toLocaleLowerCase().includes(needle),
      ),
    );
  }, [needle, patients, selected, labelOf]);

  const shown = open && !disabled;
  const activeRow = shown && active >= 0 && active < filtered.length ? filtered[active] : null;
  const optionId = (patient: PickerPatient) => `${listId}-option-${patient.patient_id}`;

  useEffect(() => {
    if (!activeRow) return;
    document.getElementById(optionId(activeRow))?.scrollIntoView({ block: "nearest" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRow]);

  const openAt = (index: number) => {
    setOpen(true);
    setActive(index);
  };
  const close = () => {
    setOpen(false);
    setActive(-1);
  };
  const choose = (patient: PickerPatient) => {
    onQuery(labelOf(patient));
    close();
  };

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (disabled) return;
    const last = filtered.length - 1;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (!shown) openAt(Math.max(0, filtered.findIndex((patient) => patient.patient_id === selected?.patient_id)));
      else setActive((current) => (current >= last ? 0 : current + 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (!shown) openAt(last);
      else setActive((current) => (current <= 0 ? last : current - 1));
    } else if (event.key === "Enter" && activeRow) {
      // Choosing a row, not submitting the form the field belongs to.
      event.preventDefault();
      choose(activeRow);
    } else if (event.key === "Escape" && shown) {
      event.preventDefault();
      close();
    } else if (event.key === "Tab") {
      close();
    }
  }

  const leading: ReactNode = selected ? (
    <Avatar name={selected.name || String(selected.patient_id)} className="size-6" />
  ) : (
    <Search />
  );
  const resting = Boolean(selected && value && !focused);

  return (
    <div className="relative min-w-0">
      <Input
        id={id}
        type="text"
        inputMode="search"
        autoComplete="off"
        spellCheck={false}
        role="combobox"
        aria-autocomplete="list"
        aria-expanded={shown}
        aria-controls={shown && filtered.length ? listId : undefined}
        aria-activedescendant={activeRow ? optionId(activeRow) : undefined}
        disabled={disabled}
        placeholder={placeholder}
        value={value}
        icon={leading}
        className={cn("pr-18 text-ellipsis", selected && "font-medium", resting && "text-transparent!")}
        trailing={
          <span className="flex items-center">
            {value && !disabled ? (
              <button
                type="button"
                aria-label={copy.clearPatient}
                title={copy.clearPatient}
                // Keep the caret in the field: a blur would close the list.
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => {
                  onQuery("");
                  openAt(-1);
                  document.getElementById(id)?.focus();
                }}
                className="grid size-10 place-content-center rounded-lg text-soft-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground"
              >
                <X aria-hidden="true" className="size-4" />
              </button>
            ) : null}
            <ChevronDown
              aria-hidden="true"
              className={cn("pointer-events-none mr-1 size-5 text-soft-foreground transition-transform duration-200", shown && "rotate-180")}
            />
          </span>
        }
        onFocus={() => {
          setFocused(true);
          openAt(-1);
        }}
        onClick={() => {
          if (!shown) openAt(-1);
        }}
        onBlur={() => {
          setFocused(false);
          close();
        }}
        onKeyDown={onKeyDown}
        onChange={(event) => {
          const next = event.target.value;
          onQuery(next);
          // A typed search highlights its first match, so Enter takes it.
          openAt(next.trim() ? 0 : -1);
        }}
      />

      {resting && selected ? (
        <span
          aria-hidden="true"
          className={cn(
            "pointer-events-none absolute inset-y-0 right-18 left-10 flex min-w-0 items-center gap-2 text-sm",
            disabled ? "text-disabled" : "text-foreground",
          )}
        >
          <span className="truncate font-medium">{selected.name || `ID ${selected.patient_id}`}</span>
          {selected.name ? <span className="shrink-0 text-xs text-muted-foreground tabular-nums">ID {selected.patient_id}</span> : null}
        </span>
      ) : null}

      {shown ? (
        <div
          // A press anywhere in the popup (its scrollbar included) keeps the caret in the field.
          onMouseDown={(event) => event.preventDefault()}
          className="uz-popup absolute inset-x-0 top-full z-[var(--uz-z-menu)] mt-1.5 overflow-hidden rounded-xl bg-surface-1 text-foreground shadow-regular-md ring-1 ring-line ring-inset">
          {filtered.length ? (
            <div
              id={listId}
              role="listbox"
              aria-label={copy.patientList}
              className="grid max-h-[min(20rem,50svh)] gap-px overflow-y-auto overscroll-contain p-1.5"
            >
              {filtered.map((patient, index) => {
                const isSelected = patient.patient_id === selected?.patient_id;
                return (
                  <div
                    key={patient.patient_id}
                    id={optionId(patient)}
                    role="option"
                    aria-selected={isSelected}
                    data-active={index === active ? "true" : undefined}
                    onMouseDown={(event) => event.preventDefault()}
                    onMouseMove={() => {
                      if (index !== active) setActive(index);
                    }}
                    onClick={() => choose(patient)}
                    className="flex min-h-12 cursor-pointer items-center gap-3 rounded-sm px-2.5 py-1.5 select-none data-[active=true]:bg-weak"
                  >
                    <Avatar name={patient.name || String(patient.patient_id)} className="size-8" />
                    <span className="grid min-w-0 flex-1">
                      <span className="truncate text-label-sm text-foreground">{patient.name || `ID ${patient.patient_id}`}</span>
                      {patient.diagnosis ? <span className="truncate text-paragraph-xs text-muted-foreground">{patient.diagnosis}</span> : null}
                    </span>
                    <span className="shrink-0 text-paragraph-xs text-muted-foreground tabular-nums">ID {patient.patient_id}</span>
                    <Check aria-hidden="true" className={cn("size-4 shrink-0 text-primary", !isSelected && "invisible")} />
                  </div>
                );
              })}
            </div>
          ) : (
            <p role="status" className="flex items-center gap-2 px-4 py-5 text-paragraph-sm text-muted-foreground">
              <Search aria-hidden="true" className="size-4 shrink-0 text-soft-foreground" />
              {copy.noPatientMatch}
            </p>
          )}
          <p aria-hidden="true" className="hidden border-t border-line bg-surface-2 px-3.5 py-2 text-paragraph-xs text-muted-foreground sm:block">
            {copy.keyboardHint}
          </p>
        </div>
      ) : null}
    </div>
  );
}
