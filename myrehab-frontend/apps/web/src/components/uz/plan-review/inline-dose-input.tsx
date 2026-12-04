"use client";

/**
 * A DOSE FIELD THE PRESCRIPTION STILL NEEDS, STATED WHERE IT IS READ (UI-R2,
 * roots ledger 2026-10-11).
 *
 * Staging drew every "missing" field as its own list item with a "State"
 * button that opened the whole exercise editor (12-25 prompts per plan). A
 * field the server marks `missing` is now an empty input in its own dose
 * cell. Enter (or leaving the field with a value) saves it through the one
 * edit path the server offers — POST /plans/jobs/{id}/edit, the whole plan
 * revalidated, a new revision numbered (PlanWorkspace.editExercise); Escape
 * puts it back. Nothing is shown as saved until the server has saved it.
 * Entry bounds are software limits (dose-input.ts), never clinical advice.
 */
import { useEffect, useId, useRef, useState } from "react";

import { fill, useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { DOSE_INPUT_BOUNDS, parseDoseInput, type NumericDoseField } from "./dose-input";

export function InlineDoseInput({
  path,
  field,
  label,
  unitLabel,
  text = false,
  busy,
  onSave,
  onDirtyChange,
  className,
}: {
  /** The exercise's claim path (phases.{i}.exercises.{j}). */
  path: string;
  field: string;
  /** The field's name, for the accessible label ("Days a week"). */
  label: string;
  /** What is typed, shown as the empty field's hint ("days/wk"). */
  unitLabel: string;
  /** A worded field (intensity, progression): free text, not a number. */
  text?: boolean;
  busy?: boolean;
  onSave: (value: number | string) => Promise<boolean>;
  /** While typed and unsaved, approval waits (the workspace's open editors). */
  onDirtyChange?: (key: string, dirty: boolean) => void;
  className?: string;
}) {
  const { t } = useLanguage();
  const id = useId();
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const key = `${path}.${field}`;
  const dirty = value.trim() !== "";
  const lastDirty = useRef(false);
  useEffect(() => {
    if (lastDirty.current === dirty) return;
    lastDirty.current = dirty;
    onDirtyChange?.(key, dirty);
  }, [dirty, key, onDirtyChange]);
  useEffect(() => () => onDirtyChange?.(key, false), [key, onDirtyChange]);
  const bounds = !text && field in DOSE_INPUT_BOUNDS ? DOSE_INPUT_BOUNDS[field as NumericDoseField] : null;
  const save = async () => {
    if (saving || busy || !dirty) return;
    let parsed: number | string | null | undefined;
    if (text) parsed = value.trim().slice(0, 500);
    else parsed = parseDoseInput(field as NumericDoseField, value);
    if (parsed === undefined || parsed === null || (bounds && typeof parsed !== "number")) {
      setError(bounds ? fill(t("planDoseFieldInvalid", "{field}: enter a whole number from {min} to {max}, or leave blank."), { field: label, min: String(bounds[0]), max: String(bounds[1]) }) : t("planDoseInvalidFields"));
      return;
    }
    setError("");
    setSaving(true);
    try {
      if (await onSave(parsed)) setValue("");
    } finally {
      setSaving(false);
    }
  };
  return (
    <span className={cn("inline-grid min-w-0 gap-0.5", className)} data-dose-input={field} data-dose-state="missing">
      <label className="sr-only" htmlFor={id}>{label}</label>
      <input
        aria-describedby={error ? `${id}-error` : undefined}
        aria-invalid={error ? true : undefined}
        autoComplete="off"
        className={cn("h-8 min-h-8! min-w-0 rounded-md border border-dashed bg-surface-1 px-2 text-paragraph-sm tabular-nums placeholder:text-warning-soft-foreground focus-visible:border-solid", text ? "w-full" : "w-[5.5rem]", error ? "border-danger" : "border-warning")}
        data-exercise={path}
        disabled={busy || saving}
        id={id}
        inputMode={text ? undefined : "numeric"}
        maxLength={text ? 500 : 4}
        name={field}
        onBlur={() => void save()}
        onChange={(event) => { setValue(event.target.value); setError(""); }}
        onKeyDown={(event) => {
          if (event.key === "Enter") { event.preventDefault(); void save(); }
          if (event.key === "Escape") { setValue(""); setError(""); }
        }}
        placeholder={unitLabel}
        title={bounds ? fill(t("planDoseSoftwareRange", "Entry range: {min}–{max}, whole numbers. Leave blank if unstated."), { min: String(bounds[0]), max: String(bounds[1]) }) : label}
        value={value}
      />
      {error ? <span className="text-paragraph-xs text-danger" id={`${id}-error`} role="alert">{error}</span> : null}
    </span>
  );
}
