"use client";

/**
 * ONE WAY TO ADD, EDIT AND DELETE IN EVERY PLAN SECTION (2026-09-26, 09-29).
 *
 * The review screen could remove and reorder exercises and edit a dose; every
 * other section (goals, medications, monitoring, nutrition, safety, notes) was
 * read-only, so correcting one stop criterion meant regenerating the plan.
 *
 * This is the section's editing surface. It never changes what is shown on
 * its own: every Add, Edit and Delete is a mutation of the STRUCTURED plan
 * handed to `commit`, which the screen sends to POST /plans/jobs/{id}/edit
 * (the one save path: whole-plan validation, revision check, and the server's
 * attributed edit history). Nothing is shown as saved before the server
 * accepts it; a refusal keeps the draft open with the server's reason.
 *
 * Interaction, one pattern everywhere (the owner's reference, 2026-09-29):
 *   section header  [+ Add] [Edit] [Delete]
 *   Add / Edit      an inline form of the section's own fields; Save / Cancel
 *   Edit            reveals per-item Edit (and Delete) until Done
 *   Delete          reveals per-item Delete until Done; each asks first
 */
import { PlanSaveAsLanguage } from "@/components/uz/plan-save-as-language";
import { useCallback, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";

import { RiIcon } from "@/components/uz/align";
import { ConfirmDialog } from "@/components/uz/confirm-dialog";
import { Button } from "@/components/uz/primitives";
import { useOptionalSession } from "@/components/uz/session";
import { PLAN_DRAFT_PREFIX, draftScope } from "@/lib/clinical-drafts";
import { useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { PLAN_EDIT_RECOVERY_COPY } from "@/lib/plan-edit-recovery-copy";
import { planItemAnchor } from "@/lib/plan-finding-target";
import { clockListProblem, splitClockList } from "@/lib/medication-timing";
import { counted } from "@/lib/i18n/counted";

/* THE OPEN DRAFT OUTLIVES THE SESSION. A 401 the refresh cannot recover
   unmounts the whole workspace (app-shell renders the signed-out state), and
   an editor's typed text went with it. The draft is mirrored to sessionStorage
   under the page and the editor's id while it is open, and restored on mount;
   it is removed the moment the editor closes (Save, Cancel, Escape). */
/* BOUND TO THE ACCOUNT THAT TYPED IT (N4): the key carries the session's
   `${userId}:${clinicSlug}`, so another account opening the same page never
   receives it, and no draft is kept when no account is known. Sign-out
   removes every one (lib/clinical-drafts.ts). */
function draftKey(id: string, scope: string): string {
  return `${PLAN_DRAFT_PREFIX}${scope}:${typeof window === "undefined" ? "" : window.location.pathname + window.location.search}:${id}`;
}
function readDraft(id: string, scope: string): Draft | null {
  if (!scope) return null;
  try {
    const raw = sessionStorage.getItem(draftKey(id, scope));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Draft;
    return parsed && typeof parsed === "object"
      && (parsed.index === null || (Number.isInteger(parsed.index) && parsed.index >= 0))
      && parsed.values && typeof parsed.values === "object" && !Array.isArray(parsed.values)
      && Object.values(parsed.values).every((value) => typeof value === "string")
      && (parsed.reconciled === undefined || typeof parsed.reconciled === "boolean") ? parsed : null;
  } catch {
    return null;
  }
}
function writeDraft(id: string, scope: string, draft: Draft | null): void {
  if (!scope) return;
  try {
    if (draft) sessionStorage.setItem(draftKey(id, scope), JSON.stringify(draft));
    else sessionStorage.removeItem(draftKey(id, scope));
  } catch {
    /* storage unavailable: the draft lives in memory only */
  }
}

export type EditorField = {
  key: string;
  label: string;
  /** `clocks`: a list of 24-hour HH:MM times, typed comma-separated and saved
      as an array of strings (e.g. a medicine's dose_times).
      `boolean`: a choice saved as true/false (options name "true" and "false").
      `weekdays`: ISO weekday numbers (Monday 1 ... Sunday 7), chosen by box
      (options name "1" ... "7"), saved as a sorted array of numbers. */
  kind: "text" | "textarea" | "number" | "select" | "clocks" | "boolean" | "weekdays";
  options?: ReadonlyArray<{ value: string; label: string }>;
  required?: boolean;
  maxLength?: number;
  /** `number` only: a whole number within [min, max]; empty is saved as null (not stated). */
  integer?: { min: number; max: number };
  /** Clinical text is written in the plan's language, and tagged as such. */
  clinical?: boolean;
  hint?: string;
};

/** A section whose items carry a value in two forms the doctor must keep in
    agreement (a medicine's wording and its structured schedule). When any of
    `keys` changes, or the item is new, the form asks for an explicit
    confirmation before saving, and the save says so (`SaveChange.reconciled`). */
export type EditorReconciliation = {
  keys: ReadonlyArray<string>;
  /** The confirmation the doctor ticks. */
  label: string;
  /** The sentence shown when Save is pressed without it. */
  required: string;
};

/** What one save of the form changed: the item's index in the saved list and
    whether the doctor confirmed the reconciliation it required. */
export type SaveChange = { index: number; reconciled: boolean };

type Item = Record<string, unknown>;

export type SectionEditorProps = {
  /** Stable id for tests and aria: `planedit-<id>`. */
  id: string;
  /** The section's name, used in every control's accessible name. */
  sectionName: string;
  /** Items as stored. A string section is edited through one field, `value`. */
  items: ReadonlyArray<unknown>;
  scalar?: boolean;
  fields: ReadonlyArray<EditorField>;
  blank: () => Item;
  /** What an item is called in a confirmation ("Chest pain"). */
  itemName: (item: unknown, index: number) => string;
  renderItem: (item: unknown, index: number) => ReactNode;
  canEdit: boolean;
  busy: boolean;
  /** Replace the section's items; resolves true once the server saved them.
      `change` is given for a form save (Add or Edit), never for a deletion. */
  save: (next: unknown[], change?: SaveChange, sentenceLanguages?: Record<string, string>, onWrongScript?: (info: { language: string; paths: string[] }) => void) => Promise<boolean>;
  /** Ask the doctor to confirm that two forms of the item agree (see EditorReconciliation). */
  reconcile?: EditorReconciliation;
  planLang?: string | null;
  maxItems?: number;
  emptyText: string;
  addLabel?: string;
  /** Whether a delete needs a confirmation (true for clinical content). */
  confirmDelete?: boolean;
  /** Called when Add or Edit starts, so a collapsed section can open. */
  onActivate?: () => void;
  /** Display order as indices into `items` (e.g. worst interaction first).
      Edit and Delete always act on the item's own index. */
  displayOrder?: (items: ReadonlyArray<unknown>) => number[];
  /** The list's own layout (a card grid, a tag row, a bulleted list). */
  listClassName?: string;
  /** Each item's frame; a function when the frame depends on the item. */
  itemClassName?: string | ((item: unknown, index: number) => string);
  /** What an empty section shows (the EmptySection primitive); the default is a plain line. */
  renderEmpty?: (add: ReactNode) => ReactNode;
  /** The server's reason the last save was refused, shown inside the open form's own alert. */
  saveError?: ReactNode;
  /** Authoritative plan edit_count. Never infer a revision from array position. */
  revision?: number;
  /** Authoritative array path, used by finding links; display order never changes identity. */
  itemPath?: string;
  /** Includes restored drafts and pending removal confirmations. */
  onEditingChange?: (id: string, open: boolean) => void;
  /** Checks the item exactly as it would be saved; a refusal names the field
      to correct and the sentence to show. Nothing is sent while it refuses.
      `base` is the item as stored before this form (null for a new item). */
  validate?: (item: Item, base: Item | null) => { key: string; message: string } | null;
};

type Draft = { index: number | null; values: Record<string, string>; revision?: number; sourceItems?: string; reconciled?: boolean };
type Mode = null | "edit" | "delete";
/** The confirmation box's own key in the form (never a plan field). */
export const RECONCILED_KEY = "__reconciled";

function weekdayList(raw: string): number[] {
  return [...new Set(raw.split(/[\s,;]+/).filter(Boolean).map(Number))].filter((day) => Number.isInteger(day) && day >= 1 && day <= 7).sort((a, b) => a - b);
}

export function asValues(item: unknown, fields: ReadonlyArray<EditorField>, scalar: boolean): Record<string, string> {
  if (scalar) return { value: typeof item === "string" ? item : "" };
  const row = item && typeof item === "object" ? (item as Item) : {};
  return Object.fromEntries(fields.map((f) => {
    const value = row[f.key];
    if (f.kind === "clocks") return [f.key, Array.isArray(value) ? value.filter((v) => typeof v === "string").join(", ") : ""];
    if (f.kind === "weekdays") return [f.key, Array.isArray(value) ? value.filter((v) => typeof v === "number").join(",") : ""];
    if (f.kind === "boolean") return [f.key, value === true ? "true" : value === false ? "false" : ""];
    return [f.key, value === null || value === undefined ? "" : String(value)];
  }));
}

/* WHAT THE DOCTOR DID NOT TOUCH IS SAVED EXACTLY AS IT WAS (ASTRA-R4-01).
   The form holds every field as text, so an absent value, null and an empty
   list all read as "". Writing every field back turned a legacy medicine's
   absent dose_times into [] on an unrelated note edit, which the engine reads
   as "no clock" instead of "read the `time` clock" - a schedule change nobody
   made. A field whose text is unchanged keeps the stored value (or its
   absence); only a field the doctor changed is converted from the form. */
export function fromValues(values: Record<string, string>, fields: ReadonlyArray<EditorField>, base: Item, scalar: boolean): unknown {
  if (scalar) return values.value.trim();
  const out: Item = { ...base };
  const initial = asValues(base, fields, false);
  for (const f of fields) {
    const typed = values[f.key] ?? "";
    if (typed === initial[f.key]) continue;
    const raw = typed.trim();
    if (f.kind === "number") out[f.key] = raw === "" ? null : Number(raw.replace(",", "."));
    /* What the doctor typed is what is saved: the list replaces the old one. */
    else if (f.kind === "clocks") out[f.key] = splitClockList(raw);
    else if (f.kind === "weekdays") out[f.key] = weekdayList(raw);
    else if (f.kind === "boolean") out[f.key] = raw === "true";
    else out[f.key] = raw;
  }
  return out;
}

/** Whether the form must ask for the reconciliation before saving: a new item,
    or any of its keys changed from the stored item. */
export function reconciliationNeeded(values: Record<string, string>, base: unknown, fields: ReadonlyArray<EditorField>, keys: ReadonlyArray<string>, isNew: boolean): boolean {
  if (isNew) return true;
  const initial = asValues(base, fields, false);
  return keys.some((key) => Object.hasOwn(initial, key) && (values[key] ?? "") !== initial[key]);
}

/** A typed whole number outside its field's bounds (or not whole), or null. */
export function integerProblem(field: EditorField, typed: string): { min: number; max: number } | null {
  if (field.kind !== "number" || !field.integer) return null;
  const raw = typed.trim();
  if (raw === "") return null;
  const value = Number(raw.replace(",", "."));
  return Number.isInteger(value) && value >= field.integer.min && value <= field.integer.max ? null : field.integer;
}

/* The editor as two parts: the compact toolbar (+ Add, Edit, Delete), which a
   section places in its own header, and the body (items, forms, confirmation). */
export function useSectionEditor(props: SectionEditorProps): { toolbar: ReactNode; body: ReactNode; addButton: ReactNode; startAdd: () => void; startEdit: (index: number) => void; drafting: boolean } {
  const { id, sectionName, items, scalar = false, fields, blank, itemName, renderItem, canEdit, busy, save, planLang, maxItems, emptyText, addLabel, confirmDelete = true, onActivate, displayOrder, listClassName, itemClassName, renderEmpty, saveError, revision, itemPath, onEditingChange, validate, reconcile } = props;
  const { t, lang } = useLanguage();
  const recoveryCopy = PLAN_EDIT_RECOVERY_COPY[lang];
  const [mode, setMode] = useState<Mode>(null);
  const session = useOptionalSession();
  const scope = draftScope(session?.userId, session?.clinicSlug);
  const [draft, setDraft] = useState<Draft | null>(() => readDraft(id, scope));
  useEffect(() => writeDraft(id, scope, draft), [id, scope, draft]);
  const [pendingDelete, setPendingDelete] = useState<{ index: number; revision?: number; sourceItems: string; name: string } | null>(null);
  const sourceItems = JSON.stringify(items);
  const staleDeletion = pendingDelete !== null && (pendingDelete.revision !== revision || pendingDelete.sourceItems !== sourceItems);
  const staleDraft = draft !== null && (
    draft.revision !== revision ||
    (draft.sourceItems !== undefined ? draft.sourceItems !== sourceItems : revision !== undefined) ||
    (draft.index !== null && draft.index >= items.length)
  );
  const editing = draft !== null || pendingDelete !== null;
  const draftOpen = draft !== null;
  useEffect(() => { onEditingChange?.(id, editing); }, [id, editing, onEditingChange]);
  useEffect(() => () => { onEditingChange?.(id, false); }, [id, onEditingChange]);
  const [error, setError] = useState("");
  const [ownWrongScript, setOwnWrongScript] = useState<{ language: string; paths: string[] } | null>(null);
  const errorRef = useRef<HTMLDivElement | null>(null);
  const saveOperation = useRef(0);
  const refusedFocus = useRef<{ scope: string; operation: number } | null>(null);
  const focusScope = JSON.stringify([draftKey(id, scope), revision, sourceItems, draft]);
  useEffect(() => () => { saveOperation.current++; refusedFocus.current = null; }, []);
  useEffect(() => {
    // Disabling Save during its request can drop focus to the document body.
    // A refused save keeps the draft; focus its explanation only when focus
    // was lost, never when the reader deliberately moved to another control.
    const receipt = refusedFocus.current;
    if (!receipt || busy || error !== recoveryCopy.notSaved) return;
    refusedFocus.current = null;
    if (receipt.scope === focusScope && receipt.operation === saveOperation.current && document.activeElement === document.body) errorRef.current?.focus();
  }, [error, busy, focusScope, recoveryCopy.notSaved]);
  const [invalidKey, setInvalidKey] = useState<string | null>(null);
  const formId = useId();
  /* FOCUS FOLLOWS THE EDIT (WCAG 2.4.3). The control that opened a form is
     remembered; opening focuses the form's first field; closing (Cancel, Save,
     Escape) or deleting returns focus to that control if it is still on the
     page, else to the toolbar's first control, else to the section's own
     heading. Nothing here ever lets focus fall to <body>. */
  const invoker = useRef<HTMLElement | null>(null);
  const toolbarRef = useRef<HTMLDivElement>(null);
  const wasOpen = useRef(false);
  const restoreFocus = useCallback(() => {
    const back = invoker.current;
    invoker.current = null;
    const target =
      back && back.isConnected ? back : toolbarRef.current?.querySelector<HTMLElement>("button") ?? document.getElementById(`${id}-title`);
    if (target && !target.hasAttribute("tabindex") && !(target instanceof HTMLButtonElement)) target.setAttribute("tabindex", "-1");
    target?.focus();
  }, [id]);
  useEffect(() => {
    if (draftOpen) {
      wasOpen.current = true;
      window.setTimeout(() => document.getElementById(formId)?.querySelector<HTMLElement>("input, textarea, select")?.focus(), 0);
    } else if (wasOpen.current) {
      wasOpen.current = false;
      restoreFocus();
    }
  }, [draftOpen, formId, restoreFocus]);
  const effectiveFields = useMemo<ReadonlyArray<EditorField>>(
    () => (scalar ? [{ key: "value", label: fields[0]?.label ?? sectionName, kind: fields[0]?.kind ?? "textarea", required: true, maxLength: fields[0]?.maxLength, clinical: true }] : fields),
    [scalar, fields, sectionName],
  );
  const full = typeof maxItems === "number" && items.length >= maxItems;
  /* A stale draft remains recoverable, but never substitutes for a current row
     or writes its positional index into a changed section. */

  const open = useCallback(
    (index: number | null) => {
      invoker.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      onActivate?.();
      setError("");
      setInvalidKey(null);
      setDraft({ index, revision, sourceItems, values: asValues(index === null ? (scalar ? "" : blank()) : items[index], effectiveFields, scalar) });
    },
    [items, blank, effectiveFields, scalar, onActivate, revision, sourceItems, setError],
  );

  const submit = useCallback(async (sentenceLanguages?: Record<string, string>) => {
    if (!draft || staleDraft || busy || !canEdit) return;
    const focusField = (key: string) => window.setTimeout(() => document.getElementById(`${formId}-${key}`)?.focus(), 0);
    const missing = effectiveFields.find((f) => f.required && !(draft.values[f.key] ?? "").trim());
    if (missing) {
      setInvalidKey(missing.key);
      setError(t("planEditRequired", "{field} is required.").replace("{field}", missing.label));
      focusField(missing.key);
      return;
    }
    const invalidNumber = effectiveFields.find((f) => f.kind === "number" && (draft.values[f.key] ?? "").trim() !== "" && !Number.isFinite(Number((draft.values[f.key] ?? "").replace(",", "."))));
    if (invalidNumber) {
      setInvalidKey(invalidNumber.key);
      setError(t("planEditNumber", "{field} must be a number.").replace("{field}", invalidNumber.label));
      focusField(invalidNumber.key);
      return;
    }
    const outOfRange = effectiveFields.find((f) => integerProblem(f, draft.values[f.key] ?? "") !== null);
    if (outOfRange?.integer) {
      setInvalidKey(outOfRange.key);
      setError(t("planEditInteger", "{field} must be a whole number from {min} to {max}, or empty when not stated.").replace("{field}", outOfRange.label).replace("{min}", String(outOfRange.integer.min)).replace("{max}", String(outOfRange.integer.max)));
      focusField(outOfRange.key);
      return;
    }
    for (const f of effectiveFields) {
      if (f.kind !== "clocks") continue;
      const problem = clockListProblem(splitClockList(draft.values[f.key] ?? ""));
      if (!problem) continue;
      setInvalidKey(f.key);
      setError(
        problem.code === "format"
          ? t("planEditClockFormat", "{field}: enter each time as a 24-hour HH:MM clock, for example 08:00 or 20:30.").replace("{field}", f.label)
          : problem.code === "too_many"
            ? counted(t, lang, "planEditClockTooMany", problem.max, { field: f.label })
            : t("planEditClockRepeated", "{field}: {time} is entered more than once.").replace("{field}", f.label).replace("{time}", problem.value),
      );
      focusField(f.key);
      return;
    }
    const base = draft.index === null ? blank() : ((items[draft.index] as Item) ?? {});
    const value = fromValues(draft.values, effectiveFields, base, scalar);
    const refused = !scalar && validate ? validate(value as Item, draft.index === null ? null : base) : null;
    if (refused) {
      setInvalidKey(refused.key);
      setError(refused.message);
      focusField(refused.key);
      return;
    }
    /* A DELIBERATE RECONCILIATION, NEVER AN INFERRED ONE. The doctor states that
       the item's two forms agree; nothing here reads one to fill the other. */
    const mustReconcile = !scalar && reconcile !== undefined && reconciliationNeeded(draft.values, base, effectiveFields, reconcile.keys, draft.index === null);
    if (mustReconcile && !draft.reconciled) {
      setInvalidKey(RECONCILED_KEY);
      setError(reconcile.required);
      focusField(RECONCILED_KEY);
      return;
    }
    setInvalidKey(null);
    const next = [...items];
    if (draft.index === null) next.push(value);
    else next[draft.index] = value;
    const operation = ++saveOperation.current;
    refusedFocus.current = null;
    /* THIS form's own wrong-script refusal, handed back by its own save: kept while the doctor retypes, gone on success, cancel or close */
    const own: { info: { language: string; paths: string[] } | null } = { info: null };
    const ok = await save(next, { index: draft.index === null ? next.length - 1 : draft.index, reconciled: mustReconcile }, sentenceLanguages, (info) => { own.info = info; });
    setOwnWrongScript(ok ? null : own.info);
    /* THE SERVER ACCEPTED THE DRAFT: its stored mirror goes now, not from the
       effect. An accepted edit starts the revision readback, which can remount
       the workspace before this editor renders again; the effect then never
       ran, the accepted text came back as a "stale draft" of an earlier
       revision and held approval closed as an open editor. */
    if (ok) { writeDraft(id, scope, null); setDraft(null); }
    else {
      if (operation === saveOperation.current) refusedFocus.current = { scope: focusScope, operation };
      setError(recoveryCopy.notSaved);
    }
  }, [draft, staleDraft, busy, canEdit, effectiveFields, blank, items, scalar, save, t, lang, formId, recoveryCopy, validate, reconcile, focusScope, setError, setOwnWrongScript, id, scope]);

  const remove = useCallback(async () => {
    if (pendingDelete === null || staleDeletion || busy || !canEdit) return;
    const next = items.filter((_, index) => index !== pendingDelete.index);
    const ok = await save(next);
    if (ok) {
      setPendingDelete(null);
      /* The deleted item's own Delete control is gone with it. */
      invoker.current = null;
      window.setTimeout(restoreFocus, 0);
    }
  }, [pendingDelete, staleDeletion, busy, canEdit, items, save, restoreFocus]);

  const form = draft ? (
    <form
      aria-label={(draft.index === null ? t("planEditAddTo", "Add to {section}") : t("planEditEditIn", "Edit in {section}")).replace("{section}", sectionName)}
      className="grid gap-3 rounded-[10px] bg-weak/60 p-3.5 ring-1 ring-line ring-inset sm:grid-cols-2"
      data-section-form={id}
      id={formId}
      /* The app validates in the interface language; the browser's own
         messages would arrive in the browser's language. */
      noValidate
      onKeyDown={(event) => {
        if (event.key === "Escape" && !busy) {
          event.preventDefault();
          setDraft(null);
        }
      }}
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      {staleDraft ? <p className="text-paragraph-sm text-warning sm:col-span-2" role="alert" data-draft-stale="">{recoveryCopy.stale}</p> : null}
      {effectiveFields.map((f) => {
        const fid = `${formId}-${f.key}`;
        const common = {
          id: fid,
          name: f.key,
          value: draft.values[f.key] ?? "",
          "aria-required": f.required || undefined,
          "aria-invalid": invalidKey === f.key || undefined,
          maxLength: f.maxLength,
          readOnly: staleDraft || busy || !canEdit,
          lang: f.clinical ? planLang ?? undefined : undefined,
          onChange: (event: { target: { value: string } }) => setDraft((d) => (d ? {
            ...d,
            values: { ...d.values, [f.key]: event.target.value },
            /* A confirmation covers the values it was given for, not later ones. */
            reconciled: reconcile?.keys.includes(f.key) ? false : d.reconciled,
          } : d)),
        };
        if (f.kind === "weekdays") {
          const chosen = new Set(weekdayList(draft.values[f.key] ?? ""));
          return (
            <fieldset className="grid content-start gap-1.5 text-label-sm text-foreground sm:col-span-2" key={f.key} id={fid} aria-invalid={invalidKey === f.key || undefined}>
              <legend>{f.label}</legend>
              <div className="flex flex-wrap gap-3">
                {(f.options ?? []).map((o) => (
                  <label className="inline-flex items-center gap-1.5" key={o.value}>
                    <input
                      checked={chosen.has(Number(o.value))}
                      disabled={staleDraft || busy || !canEdit}
                      name={f.key}
                      type="checkbox"
                      value={o.value}
                      onChange={(event) => {
                        const next = new Set(chosen);
                        if (event.target.checked) next.add(Number(o.value));
                        else next.delete(Number(o.value));
                        common.onChange({ target: { value: [...next].sort((a, b) => a - b).join(",") } });
                      }}
                    />
                    {o.label}
                  </label>
                ))}
              </div>
              {f.hint ? <small className="text-paragraph-xs text-muted-foreground">{f.hint}</small> : null}
            </fieldset>
          );
        }
        return (
          <label className={cn("grid content-start gap-1.5 text-label-sm text-foreground", f.kind === "textarea" && "sm:col-span-2")} htmlFor={fid} key={f.key}>
            <span>
              {f.label}
              {f.required ? <span aria-hidden="true"> *</span> : null}
            </span>
            {f.kind === "textarea" ? (
              <textarea rows={3} {...common} />
            ) : f.kind === "select" || f.kind === "boolean" ? (
              <select {...common} disabled={staleDraft || busy || !canEdit}>
                {(f.options ?? []).map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
            ) : (
              <input inputMode={f.kind === "number" ? "decimal" : undefined} type="text" {...common} />
            )}
            {f.hint ? <small className="text-paragraph-xs text-muted-foreground">{f.hint}</small> : null}
          </label>
        );
      })}
      {!scalar && reconcile && reconciliationNeeded(draft.values, draft.index === null ? blank() : items[draft.index], effectiveFields, reconcile.keys, draft.index === null) ? (
        <label className="flex items-start gap-2 text-paragraph-sm text-foreground sm:col-span-2" data-section-reconcile={id} htmlFor={`${formId}-${RECONCILED_KEY}`}>
          <input
            aria-invalid={invalidKey === RECONCILED_KEY || undefined}
            checked={Boolean(draft.reconciled)}
            disabled={staleDraft || busy || !canEdit}
            id={`${formId}-${RECONCILED_KEY}`}
            name={RECONCILED_KEY}
            type="checkbox"
            onChange={(event) => setDraft((d) => (d ? { ...d, reconciled: event.target.checked } : d))}
          />
          <span>{reconcile.label}</span>
        </label>
      ) : null}
      {error ? (
        <div className="m-0 text-paragraph-sm text-danger sm:col-span-2" data-section-form-error="" ref={errorRef} role="alert" tabIndex={-1}>
          {error}
          {saveError ? <div className="text-muted-foreground">{saveError}</div> : null}
          {/* only this form's own refused save: one click saves its CURRENT draft again, declared */}
          {ownWrongScript && error === recoveryCopy.notSaved ? <PlanSaveAsLanguage disabled={busy || !canEdit} language={ownWrongScript.language} onChoose={(code) => void submit(Object.fromEntries(ownWrongScript.paths.map((path) => [path, code])))} /> : null}
        </div>
      ) : null}
      <div className="flex flex-wrap justify-end gap-2 sm:col-span-2">
        <Button disabled={busy} size="sm" type="button" variant="secondary" onClick={() => setDraft(null)}>
          {staleDraft ? recoveryCopy.discard : t("planEditCancel", "Cancel")}
        </Button>
        {!staleDraft ? <Button disabled={busy || !canEdit} size="sm" type="submit" variant="primary">
          {busy ? t("planEditSaving", "Saving…") : t("planEditSave", "Save")}
        </Button> : null}
      </div>
    </form>
  ) : null;

  const addButton = canEdit && !full ? (
    <Button
      aria-label={`${addLabel ?? t("planEditAdd", "Add")} — ${sectionName}`}
      data-edit-add={id}
      disabled={busy || draft !== null}
      size="sm"
      variant="secondary"
      onClick={() => open(null)}
    >
      <RiIcon className="text-base" name="add-line" />
      {addLabel ?? t("planEditAdd", "Add")}
    </Button>
  ) : null;

  const modeButton = (which: Exclude<Mode, null>, icon: string, label: string, testAttr: "data-edit-toggle" | "data-delete-toggle") => (
    <Button
      aria-label={`${mode === which ? t("planEditDone", "Done") : label} — ${sectionName}`}
      aria-pressed={mode === which}
      className={which === "delete" && mode !== which ? "text-danger hover:text-danger" : undefined}
      disabled={busy || draft !== null}
      size="sm"
      variant="secondary"
      onClick={() => {
        if (mode !== which) onActivate?.();
        setMode((current) => (current === which ? null : which));
        invoker.current = null;
        setDraft(null);
      }}
      {...{ [testAttr]: id }}
    >
      <RiIcon className="text-base" name={mode === which ? "check-line" : icon} />
      {mode === which ? t("planEditDone", "Done") : label}
    </Button>
  );

  const toolbar = canEdit ? (
    <div className="flex flex-wrap items-center gap-2" ref={toolbarRef} role="toolbar" aria-label={t("planEditToolbar", "{section}: editing").replace("{section}", sectionName)}>
      {addButton}
      {items.length ? modeButton("edit", "pencil-line", t("planEditEdit", "Edit"), "data-edit-toggle") : null}
      {items.length ? modeButton("delete", "delete-bin-line", t("planEditDelete", "Delete"), "data-delete-toggle") : null}
    </div>
  ) : null;

  const body = (
    <div className="grid min-w-0 gap-3" data-editing={mode ?? undefined} data-section-editor={id}>
      {draft && (draft.index === null || staleDraft) ? form : null}
      {items.length ? (
        <ul className={cn("m-0 grid list-none gap-2 p-0", listClassName)} data-section-items={id}>
          {(displayOrder ? displayOrder(items) : items.map((_, index) => index)).map((index) => ({ item: items[index], index })).map(({ item, index }) => (
            <li className={cn("min-w-0", draft && draft.index === index ? "" : typeof itemClassName === "function" ? itemClassName(item, index) : itemClassName, canEdit && mode && "grid content-start gap-2")} data-section-item={id} key={index} id={itemPath ? planItemAnchor(`${itemPath}.${index}`) ?? undefined : undefined} data-plan-item-path={itemPath ? `${itemPath}.${index}` : undefined}>
              {draft && !staleDraft && draft.index === index ? (
                form
              ) : (
                <>
                  <div className="min-w-0">{renderItem(item, index)}</div>
                  {canEdit && mode ? (
                    <div className="flex flex-wrap items-center gap-2 border-t border-line pt-2">
                      {mode === "edit" ? (
                        <Button
                          aria-label={`${t("planEditEdit", "Edit")}: ${itemName(item, index)}`}
                          data-edit-item={id}
                          disabled={busy || draft !== null}
                          size="sm"
                          variant="secondary"
                          onClick={() => open(index)}
                        >
                          <RiIcon className="text-base" name="pencil-line" />
                          {t("planEditEdit", "Edit")}
                        </Button>
                      ) : null}
                      <Button
                        aria-label={`${t("planEditDelete", "Delete")}: ${itemName(item, index)}`}
                        data-delete-item={id}
                        disabled={busy || draft !== null}
                        size="sm"
                        variant="ghost"
                        className="text-danger hover:text-danger"
                        onClick={() => {
                          invoker.current = null;
                          if (confirmDelete) setPendingDelete({ index, revision, sourceItems, name: itemName(item, index) });
                          else void save(items.filter((_, i) => i !== index)).then((ok) => ok && window.setTimeout(restoreFocus, 0));
                        }}
                      >
                        <RiIcon className="text-base" name="delete-bin-line" />
                        {t("planEditDelete", "Delete")}
                      </Button>
                    </div>
                  ) : null}
                </>
              )}
            </li>
          ))}
        </ul>
      ) : !draft ? (
        renderEmpty ? (
          renderEmpty(addButton)
        ) : (
          <p className="m-0 text-paragraph-sm text-muted-foreground" data-section-empty={id}>
            {emptyText}
          </p>
        )
      ) : null}
      <ConfirmDialog
        body={staleDeletion ? recoveryCopy.changedDeletion : t("planEditDeleteBody", "“{item}” will be removed from this draft. The change is recorded in the plan's history.").replace("{item}", pendingDelete?.name ?? "")}
        busy={busy}
        confirmDisabled={staleDeletion || !canEdit}
        confirmLabel={t("planEditDelete", "Delete")}
        open={pendingDelete !== null}
        title={t("planEditDeleteTitle", "Delete from {section}?").replace("{section}", sectionName)}
        tone="danger"
        onCancel={() => setPendingDelete(null)}
        onConfirm={() => void remove()}
      />
    </div>
  );
  return { toolbar, body, addButton, startAdd: () => open(null), startEdit: (index) => { if (Number.isInteger(index) && index >= 0 && index < items.length) open(index); }, drafting: draft !== null };
}

/* A list inside a larger section: its own sub-heading carries the same
   compact toolbar the section headers do. */
export function SectionEditor({
  heading,
  headingClassName,
  headRuleClassName,
  compactEmpty = false,
  ...props
}: SectionEditorProps & { heading?: ReactNode; headingClassName?: string; /** The rule under the heading row (a coloured top rule for a food column). */ headRuleClassName?: string; compactEmpty?: boolean }) {
  const { toolbar, body, startAdd, drafting } = useSectionEditor(props);
  const { t } = useLanguage();
  /* AN EMPTY LIST IS ONE BUTTON, NOT A SECTION. "Nothing recorded yet" under
     four headings read as four empty sections (nutrition, staging job
     bc8a5e4d); an empty list the doctor may fill is offered as "+ heading". */
  if (compactEmpty && !props.items.length && !drafting) {
    return props.canEdit ? (
      <Button
        aria-label={`${t("planEditAdd", "Add")} — ${props.sectionName}`}
        className="justify-self-start"
        data-edit-add={props.id}
        disabled={props.busy}
        size="sm"
        variant="ghost"
        onClick={startAdd}
      >
        <RiIcon className="text-base" name="add-line" />
        {heading ?? props.sectionName}
      </Button>
    ) : null;
  }
  return (
    <div className="grid min-w-0 content-start gap-2.5" data-sub-editor={props.id}>
      {heading || toolbar ? (
        <div className={cn("flex min-h-10 flex-wrap items-center justify-between gap-2", headRuleClassName)}>
          {heading ? <h3 className={cn("m-0", headingClassName ?? "text-label-sm text-foreground")}>{heading}</h3> : <span />}
          {toolbar}
        </div>
      ) : null}
      {body}
    </div>
  );
}
