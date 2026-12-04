"use client";

/**
 * The phases section's own edits, in the one grammar every section uses
 * (+ Add | Edit | Delete): add an exercise from the internal registry or a
 * whole new phase, edit the phases' names, lengths, goals and criteria, and
 * delete exercises or whole phases. Every change goes through the workspace's
 * one save path (POST /edit: whole-plan validation, revision check, attributed
 * history); nothing is shown as changed before the server has saved it, and a
 * refusal keeps the form open.
 *
 * Two server rules shape the forms. A phase must carry at least one exercise
 * (entities.py Phase.exercises min_length=1), so a new phase is created WITH
 * its first registry exercise. A plan must keep at least one phase, so the
 * last phase cannot be deleted. Both are said on the form, not discovered as a
 * refusal.
 *
 * Split in two, like the section editor: the `toolbar` sits in the section's
 * header row, the `body` (the open form) at the top of the section.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";

import { RiIcon } from "@/components/uz/align";
import { PlanSaveAsLanguage } from "@/components/uz/plan-save-as-language";
import { Button } from "@/components/uz/primitives";
import { SegmentedControl } from "@/components/uz/ui/choice";
import { apiFetch } from "@/lib/api";
import { fill, useLanguage } from "@/lib/i18n";
import { PLAN_TIMELINE_COPY, timelineDayLabel, timelineWeekLabel } from "@/lib/plan-timeline-copy";

type Row = Record<string, unknown>;
type CatalogueRow = { exercise_id: string; display_name: Record<string, string>; approval_status: string; has_video: boolean; video_status: string };
type Save = (mutate: (draft: Row) => void, selections?: Record<string, string>, sentenceLanguages?: Record<string, string>, context?: "panel", onWrongScript?: (info: NonNullable<WrongScript>) => void) => Promise<boolean>;
type WrongScript = { language: string; paths: string[] } | null;

/* "Save as <language>" for a refused wrong-script save of THIS form: the form submits itself again with its current
   values, and the one save carries the declaration. */
function useDeclaredSave(onSave: Save, busy: boolean) {
  const declared = useRef<Record<string, string> | undefined>(undefined);
  const [own, setOwn] = useState<WrongScript>(null);
  const save: Save = async (mutate, selections) => {
    const languages = declared.current;
    declared.current = undefined;
    const seen: { info: WrongScript } = { info: null };
    const ok = await onSave(mutate, selections, languages, undefined, (info) => { seen.info = info; });
    setOwn(ok ? null : seen.info); // THIS form's own refusal, handed back by its own save
    return ok;
  };
  const offer = own
    ? <PlanSaveAsLanguage disabled={busy} language={own.language} onChoose={(code, button) => {
      declared.current = Object.fromEntries(own.paths.map((path) => [path, code]));
      button.closest("form")?.requestSubmit();
      declared.current = undefined; // the form's handler has already read it (before any await) or stopped on a field check
    }} />
    : null;
  return { save, offer, reset: () => setOwn(null) };
}
const value = (v: unknown) => (typeof v === "string" || typeof v === "number" ? String(v) : "");
const fields = [
  ["phase_name", "planPhaseName", "Phase name"],
  ["goal", "planPhaseGoal", "Goal"],
  ["entry_criteria", "planPhaseEntry", "Entry criteria"],
  ["progression_criteria", "planPhaseProgress", "Progression criteria"],
  ["regression_criteria", "planPhaseRegress", "When to step back"],
] as const;

const FORM = "grid gap-4 rounded-[10px] bg-weak/60 p-3.5 ring-1 ring-line ring-inset";
const FIELD = "grid content-start gap-1.5 text-label-sm text-foreground";
const FOOTER = "flex flex-wrap justify-end gap-2";

export function usePlanPhaseActions({
  phases,
  busy,
  language,
  onSave,
  onEditingChange,
  enabled,
}: {
  phases: Row[];
  busy: boolean;
  language: string;
  onSave: Save;
  onEditingChange: (open: boolean) => void;
  enabled: boolean;
}): { toolbar: ReactNode; body: ReactNode } {
  const { t, lang } = useLanguage();
  const timelineCopy = PLAN_TIMELINE_COPY[lang];
  const [durationError, setDurationError] = useState("");
  const [mode, setMode] = useState<"add" | "edit" | "delete" | null>(null);
  const [basePhases, setBasePhases] = useState(phases);
  const [saveAtOpen, setSaveAtOpen] = useState<Save>(() => onSave);
  const edit = useDeclaredSave(saveAtOpen, busy);
  const region = useRef<HTMLDivElement>(null);
  const bar = useRef<HTMLDivElement>(null);
  const opened = useRef(false);
  useEffect(() => {
    onEditingChange(mode !== null);
    if (mode) {
      opened.current = true;
      region.current?.querySelector<HTMLElement>("input, textarea, select")?.focus();
    } else if (opened.current) bar.current?.querySelector<HTMLButtonElement>("button")?.focus();
    return () => onEditingChange(false);
  }, [mode, onEditingChange]);
  const close = () => { setMode(null); setDurationError(""); edit.reset(); };
  const start = (next: "add" | "edit" | "delete") => {
    setBasePhases(phases);
    setDurationError("");
    edit.reset();
    setSaveAtOpen(() => onSave);
    setMode(next);
  };
  useEffect(() => {
    if (!mode) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [mode]);
  if (!enabled) return { toolbar: null, body: null };

  const toolbar = (
    <div aria-label={t("planPhaseActions", "Manage phases and exercises")} className="flex flex-wrap items-center gap-2" data-phase-actions-toolbar="" ref={bar} role="toolbar">
      <Button aria-pressed={mode === "add"} data-edit-add="phases" disabled={busy || (mode !== null && mode !== "add")} onClick={() => (mode === "add" ? close() : start("add"))} size="sm" variant="secondary">
        <RiIcon className="text-base" name="add-line" />
        {t("planEditAdd", "Add")}
      </Button>
      <Button aria-pressed={mode === "edit"} data-edit-toggle="phases" disabled={busy || (mode !== null && mode !== "edit")} onClick={() => (mode === "edit" ? close() : start("edit"))} size="sm" variant="secondary">
        <RiIcon className="text-base" name="pencil-line" />
        {t("planEditEdit", "Edit")}
      </Button>
      <Button aria-pressed={mode === "delete"} className={mode === "delete" ? undefined : "text-danger hover:text-danger"} data-delete-toggle="phases" disabled={busy || (mode !== null && mode !== "delete")} onClick={() => (mode === "delete" ? close() : start("delete"))} size="sm" variant="secondary">
        <RiIcon className="text-base" name="delete-bin-line" />
        {t("planEditDelete", "Delete")}
      </Button>
    </div>
  );

  const body = mode ? (
    <div className="grid gap-2" data-phase-actions="" ref={region}>
      <p className="m-0 text-paragraph-xs text-muted-foreground">{t("planDoctorEdits", "Changes are saved to this draft and recorded in its history.")}</p>
      {mode === "add" ? <AddForm busy={busy} language={language} onCancel={close} onSave={saveAtOpen} phases={basePhases} /> : null}
      {mode === "edit" ? (
        <form
          className={FORM}
          data-phase-edit-form=""
          noValidate
          onSubmit={async (event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            const label = (weeks: number) => timelineWeekLabel(weeks, language);
            const multi = basePhases.length > 1;
            const unit = multi ? "days" : "weeks";
            const entered = basePhases.map((_, index) => String(form.get(`${index}:${unit}`) ?? "").trim());
            if (entered.some((raw) => raw !== "" && (!Number.isInteger(Number(raw)) || Number(raw) < 1 || Number(raw) > (multi ? 3650 : 52)))) {
              setDurationError(multi ? timelineCopy.invalidDays : timelineCopy.invalidWeeks);
              return;
            }
            setDurationError("");
            const ok = await edit.save((draft) => {
              (draft.phases as Row[]).forEach((phase, index) => {
                fields.forEach(([field]) => {
                  phase[field] = String(form.get(`${index}:${field}`) ?? "").trim();
                });
                /* A changed length rewrites the phase's own label as well, so it
                   never says one span while the schedule counts another. */
                const amount = Number(entered[index]);
                const days = multi ? amount : amount * 7;
                const before = basePhases[index] ? Number(basePhases[index].duration_days) : Number.NaN;
                if (entered[index] && days !== before) {
                  phase.duration_days = days;
                  phase.duration = multi ? timelineDayLabel(days, language) : label(amount);
                  if (!multi) {
                    const metadata = draft.plan_metadata && typeof draft.plan_metadata === "object" ? draft.plan_metadata as Row : {};
                    metadata.total_duration_weeks = amount;
                    draft.plan_metadata = metadata;
                  }
                }
              });
            });
            if (ok) close();
          }}
        >
          {basePhases.map((phase, index) => {
            const days = Number(phase.duration_days);
            return (
              <fieldset className="m-0 grid min-w-0 gap-3 border-0 p-0" disabled={busy} key={index}>
                <legend className="mb-1 text-label-sm text-foreground">{value(phase.phase_name)}</legend>
                <div className="grid gap-3 sm:grid-cols-2">
                  {fields.map(([field, key, fallback]) => (
                    <label className={FIELD} key={field}>
                      <span>{t(key, fallback)}</span>
                      <textarea defaultValue={value(phase[field])} lang={language} name={`${index}:${field}`} rows={field === "phase_name" ? 2 : 3} />
                    </label>
                  ))}
                  <label className={FIELD}>
                    <span>{basePhases.length > 1 ? timelineCopy.daysLabel : t("planPhaseWeeksLabel")}</span>
                    <input defaultValue={Number.isInteger(days) && days > 0 ? basePhases.length > 1 ? String(days) : days % 7 === 0 ? String(days / 7) : "" : ""} inputMode="numeric" max={basePhases.length > 1 ? 3650 : 52} min={1} name={`${index}:${basePhases.length > 1 ? "days" : "weeks"}`} step={1} type="number" />
                  </label>
                </div>
              </fieldset>
            );
          })}
          {durationError ? <p className="m-0 text-paragraph-sm text-danger" role="alert">{durationError}</p> : null}
          {edit.offer}
          <div className={FOOTER}>
            <Button disabled={busy} onClick={close} type="button" size="sm" variant="secondary">
              {t("planCancelEdit", "Cancel")}
            </Button>
            <Button disabled={busy} size="sm" type="submit" variant="primary">
              {t("planSaveChanges", "Save changes")}
            </Button>
          </div>
        </form>
      ) : null}
      {mode === "delete" ? <DeleteForm busy={busy} onCancel={close} onSave={saveAtOpen} phases={basePhases} /> : null}
    </div>
  ) : null;

  return { toolbar, body };
}

/* --------------------------------------------------------------- delete -- */

function DeleteForm({ phases, busy, onSave, onCancel }: { phases: Row[]; busy: boolean; onSave: Save; onCancel: () => void }) {
  const { t } = useLanguage();
  const [exercises, setExercises] = useState<string[]>([]);
  const [wholePhases, setWholePhases] = useState<number[]>([]);
  const lastPhaseKept = phases.length - wholePhases.length >= 1;
  /* A phase whose every exercise is ticked would be left empty, which the
     server refuses; it is deleted whole instead, and said so. */
  const emptied = phases.map((phase, pi) => !wholePhases.includes(pi) && (phase.exercises as Row[]).length > 0 && (phase.exercises as Row[]).every((_, ei) => exercises.includes(`${pi}:${ei}`)));
  const count = exercises.filter((id) => !wholePhases.includes(Number(id.split(":")[0]))).length + wholePhases.length;
  return (
    <form
      className={FORM}
      data-phase-delete-form=""
      noValidate
      onSubmit={async (event) => {
        event.preventDefault();
        if (!count || !lastPhaseKept || emptied.some(Boolean)) return;
        const ok = await onSave((draft) => {
          const rows = (draft.phases as Row[])
            .map((phase, pi) => ({ phase, pi }))
            .filter(({ pi }) => !wholePhases.includes(pi))
            .map(({ phase, pi }) => {
              phase.exercises = (phase.exercises as Row[]).filter((_, ei) => !exercises.includes(`${pi}:${ei}`));
              return phase;
            });
          rows.forEach((phase, index) => {
            phase.phase_number = index + 1;
          });
          draft.phases = rows;
        });
        if (ok) onCancel();
      }}
    >
      <p className="m-0 text-paragraph-sm text-muted-foreground">{t("planDeleteSelectionNote", "Choose the exercises or whole phases to delete from this draft. The original plan remains in its history.")}</p>
      {phases.map((phase, pi) => (
        <fieldset className="m-0 grid min-w-0 gap-1 border-0 p-0" disabled={busy} key={pi}>
          <legend className="mb-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-label-sm text-foreground">
            <span>{value(phase.phase_name) || fill(t("planPhaseN", "Phase {n}"), { n: pi + 1 })}</span>
            <label className="inline-flex min-h-8 cursor-pointer items-center gap-2 text-paragraph-sm text-danger">
              <input
                checked={wholePhases.includes(pi)}
                data-delete-phase={pi}
                onChange={(event) => setWholePhases((current) => (event.target.checked ? [...current, pi] : current.filter((x) => x !== pi)))}
                type="checkbox"
              />
              {t("planDeleteWholePhase", "Delete the whole phase")}
            </label>
          </legend>
          {(phase.exercises as Row[]).map((exercise, ei) => {
            const id = `${pi}:${ei}`;
            return (
              <label className="flex min-h-9 cursor-pointer items-center gap-2 pl-4 text-paragraph-sm text-foreground" key={id}>
                <input checked={wholePhases.includes(pi) || exercises.includes(id)} disabled={wholePhases.includes(pi)} onChange={(event) => setExercises((current) => (event.target.checked ? [...current, id] : current.filter((x) => x !== id)))} type="checkbox" />
                {value(exercise.name)}
              </label>
            );
          })}
          {emptied[pi] ? (
            <p className="m-0 pl-4 text-paragraph-sm text-danger" role="alert">
              {t("planDeleteWouldEmptyPhase", "Every exercise of this phase is selected; a phase cannot be left empty. Tick “Delete the whole phase” instead.")}
            </p>
          ) : null}
        </fieldset>
      ))}
      {!lastPhaseKept ? (
        <p className="m-0 text-paragraph-sm text-danger" role="alert">
          {t("planDeleteLastPhase", "The plan must keep at least one phase.")}
        </p>
      ) : null}
      <div className={FOOTER}>
        <Button disabled={busy} onClick={onCancel} size="sm" type="button" variant="secondary">
          {t("planCancelEdit", "Cancel")}
        </Button>
        <Button data-delete-confirm="phases" disabled={busy || !count || !lastPhaseKept || emptied.some(Boolean)} size="sm" type="submit" variant="danger">
          {t("planDeleteSelected", "Delete selected")} ({count})
        </Button>
      </div>
    </form>
  );
}

/* ------------------------------------------------------------------ add -- */

/** The internal registry, searched and paged; one row selected. */
function RegistryPicker({ language, busy, selected, onSelect }: { language: string; busy: boolean; selected: CatalogueRow | null; onSelect: (row: CatalogueRow) => void }) {
  const { t } = useLanguage();
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const [rows, setRows] = useState<CatalogueRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const key = language === "uz" ? "uz-Latn" : language;
  const name = (row: CatalogueRow) => row.display_name?.[key] || "";
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      setLoading(true);
      setError("");
      try {
        const params = new URLSearchParams({ limit: "20", offset: String(offset), ...(query.trim().length >= 2 ? { q: query.trim() } : {}) });
        const response = await apiFetch(`/exercises/library?${params}`, { signal: controller.signal });
        if (!response.ok) throw new Error("registry");
        const body = (await response.json()) as { exercises: CatalogueRow[]; total: number };
        if (!controller.signal.aborted) {
          setRows(body.exercises.filter((row) => row.approval_status === "approved"));
          setTotal(body.total);
        }
      } catch {
        if (!controller.signal.aborted) setError(t("planRegistryLoadFailed", "The exercise library could not be loaded. Change the search to try again."));
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }, 300);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query, offset, t]);
  return (
    <div className="grid gap-3" data-registry-picker="">
      <label className={FIELD}>
        <span className="inline-flex items-center gap-1.5">
          <RiIcon className="text-base text-soft-foreground" name="search-line" />
          {t("planSearchRegistry", "Search the internal exercise registry")}
        </span>
        <span className="flex flex-wrap items-center gap-2">
          <input
            className="min-w-0 flex-1"
            lang={language}
            onChange={(event) => {
              setQuery(event.target.value);
              setOffset(0);
            }}
            value={query}
          />
          {query ? (
            <Button
              onClick={() => {
                setQuery("");
                setOffset(0);
              }}
              size="sm"
              type="button"
              variant="ghost"
            >
              {t("planClearSearch", "Clear search")}
            </Button>
          ) : null}
        </span>
      </label>
      {error ? (
        <p className="m-0 text-paragraph-sm text-danger" role="alert">
          {error}
        </p>
      ) : null}
      <div aria-busy={loading} className="grid max-h-72 gap-1 overflow-y-auto rounded-[10px] bg-surface-1 p-1.5 ring-1 ring-line ring-inset">
        {loading ? (
          <p className="m-0 px-2 py-2 text-paragraph-sm text-muted-foreground" role="status">
            {t("planLibraryLoading", "Loading exercises…")}
          </p>
        ) : rows.length ? (
          rows.map((row) => (
            <label className="flex min-h-10 cursor-pointer items-start gap-2.5 rounded-[10px] px-2 py-2 hover:bg-weak has-checked:bg-weak" data-registry-candidate={row.exercise_id} key={row.exercise_id}>
              <input checked={selected?.exercise_id === row.exercise_id} className="mt-0.5" disabled={!name(row) || busy} name="registry" onChange={() => onSelect(row)} type="radio" />
              <span className="grid min-w-0 gap-0.5">
                <b className="text-label-sm text-foreground">{name(row) || t("planRegistryTranslationMissing", "Translation unavailable")}</b>
                <small className="text-paragraph-xs text-muted-foreground" data-candidate-media={row.has_video ? "ready" : row.video_status === "not_required" ? "not_required" : "unavailable"}>
                  {row.exercise_id} ·{" "}
                  {row.has_video
                    ? t("planRegistryVideoReady", "Internal video available")
                    : row.video_status === "not_required"
                      ? t("planMediaStateNotRequired", "Video not required")
                      : t("planNoInternalVideo", "No internal video available")}
                </small>
              </span>
            </label>
          ))
        ) : (
          <p className="m-0 px-2 py-2 text-paragraph-sm text-muted-foreground">{t("planRegistryNoResults", "No matching internal exercises.")}</p>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-2 text-paragraph-xs text-muted-foreground">
        <Button disabled={loading || offset === 0} onClick={() => setOffset((x) => Math.max(0, x - 20))} size="sm" type="button" variant="ghost">
          {t("planPreviousResults", "Previous")}
        </Button>
        <span className="tabular-nums">
          {total ? offset + 1 : 0}–{Math.min(offset + 20, total)} / {total}
        </span>
        <Button disabled={loading || offset + 20 >= total} onClick={() => setOffset((x) => x + 20)} size="sm" type="button" variant="ghost">
          {t("planNextResults", "Next")}
        </Button>
      </div>
      {selected ? (
        <p className="m-0 text-paragraph-sm text-foreground">
          <b className="font-medium">{t("planSelectedExercise", "Selected exercise")}: </b>
          {name(selected)}
        </p>
      ) : null}
    </div>
  );
}

const DOSE_FIELDS = [
  ["sets", "planDoseSetsLabel", "Sets"],
  ["reps", "planDoseRepsLabel", "Repetitions"],
  ["duration_minutes", "planDoseMinutesLabel", "Minutes"],
  ["days_per_week", "planDoseDaysPerWeek", "Days per week"],
] as const;

/** Add an exercise to a phase, or a new phase carrying its first exercise. */
function AddForm({ phases, language, busy, onSave: onSaveRaw, onCancel }: { phases: Row[]; language: string; busy: boolean; onSave: Save; onCancel: () => void }) {
  const { t } = useLanguage();
  const { save: onSave, offer } = useDeclaredSave(onSaveRaw, busy);
  const [what, setWhat] = useState<"exercise" | "phase">(phases.length ? "exercise" : "phase");
  const [selected, setSelected] = useState<CatalogueRow | null>(null);
  const [error, setError] = useState("");
  const key = language === "uz" ? "uz-Latn" : language;
  const name = (row: CatalogueRow) => row.display_name?.[key] || "";
  const weeksLabel = (weeks: number) => timelineWeekLabel(weeks, language);
  return (
    <form
      className={FORM}
      data-phase-add-form={what}
      noValidate
      onSubmit={async (event) => {
        event.preventDefault();
        if (!selected || busy) return;
        const form = new FormData(event.currentTarget);
        const exercise: Row = { name: name(selected), frequency: String(form.get("frequency") || "").trim(), instructions: String(form.get("instructions") || "").trim(), notes: "", video_url: "", has_video: false };
        for (const [field] of DOSE_FIELDS) {
          const raw = String(form.get(field) || "");
          const n = raw ? Number(raw) : null;
          if (n !== null && (!Number.isInteger(n) || n < 1 || (field === "days_per_week" && n > 7))) {
            setError(t("planDoseInvalid", "Whole numbers only, within the allowed ranges."));
            event.currentTarget.querySelector<HTMLInputElement>(`[name="${field}"]`)?.focus();
            return;
          }
          exercise[field] = n;
        }
        if (what === "exercise") {
          const phaseValue = String(form.get("phase") ?? "").trim();
          const phaseIndex = Number(phaseValue);
          if (!/^\d+$/.test(phaseValue) || !Number.isSafeInteger(phaseIndex) || !Array.isArray(phases[phaseIndex]?.exercises)) {
            setError(t("planEditRequired").replace("{field}", t("planTargetPhase")));
            event.currentTarget.querySelector<HTMLSelectElement>('[name="phase"]')?.focus();
            return;
          }
          setError("");
          const index = (phases[phaseIndex].exercises as Row[]).length;
          const ok = await onSave(
            (draft) => {
              ((draft.phases as Row[])[phaseIndex].exercises as Row[]).push(exercise);
            },
            { [`phases.${phaseIndex}.exercises.${index}`]: selected.exercise_id },
          );
          if (ok) onCancel();
          return;
        }
        const phaseName = String(form.get("phase_name") || "").trim();
        const weeks = Number(String(form.get("weeks") || "").trim());
        if (!phaseName) {
          setError(t("planEditRequired", "{field} is required.").replace("{field}", t("planPhaseName", "Phase name")));
          event.currentTarget.querySelector<HTMLInputElement>('[name="phase_name"]')?.focus();
          return;
        }
        if (!Number.isInteger(weeks) || weeks < 1 || weeks > 104) {
          setError(t("planTimelineWeeksInvalid", "Enter whole weeks from 1 to 104."));
          event.currentTarget.querySelector<HTMLInputElement>('[name="weeks"]')?.focus();
          return;
        }
        setError("");
        const phaseIndex = phases.length;
        const ok = await onSave(
          (draft) => {
            (draft.phases as Row[]).push({
              phase_number: phaseIndex + 1,
              phase_name: phaseName,
              duration: weeksLabel(weeks),
              duration_days: weeks * 7,
              goal: String(form.get("goal") || "").trim(),
              entry_criteria: String(form.get("entry_criteria") || "").trim(),
              progression_criteria: String(form.get("progression_criteria") || "").trim(),
              regression_criteria: String(form.get("regression_criteria") || "").trim(),
              exercises: [exercise],
            });
          },
          { [`phases.${phaseIndex}.exercises.0`]: selected.exercise_id },
        );
        if (ok) onCancel();
      }}
    >
      <SegmentedControl
        label={t("planAddWhat", "What to add")}
        name="plan-add-what"
        onChange={(next) => setWhat(next)}
        options={[
          ...(phases.length ? [{ value: "exercise" as const, label: t("planAddChoiceExercise") }] : []),
          { value: "phase", label: t("planAddChoicePhase", "New phase") },
        ]}
        size="sm"
        value={what}
      />
      {what === "phase" ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className={FIELD}>
            <span>
              {t("planPhaseName", "Phase name")} <span aria-hidden="true">*</span>
            </span>
            <input disabled={busy} lang={language} maxLength={200} name="phase_name" required />
          </label>
          <label className={FIELD}>
            <span>
              {t("planPhaseWeeksLabel", "Length, weeks")} <span aria-hidden="true">*</span>
            </span>
            <input disabled={busy} inputMode="numeric" max={104} min={1} name="weeks" required step={1} type="number" />
          </label>
          {fields.slice(1).map(([field, fieldKey, fallback]) => (
            <label className={`${FIELD} sm:col-span-2`} key={field}>
              <span>{t(fieldKey, fallback)}</span>
              <textarea disabled={busy} lang={language} name={field} rows={2} />
            </label>
          ))}
          <p className="m-0 text-paragraph-sm text-muted-foreground sm:col-span-2">{t("planPhaseFirstExercise", "A phase needs at least one exercise: choose its first one from the registry below.")}</p>
        </div>
      ) : null}
      <RegistryPicker busy={busy} language={language} onSelect={setSelected} selected={selected} />
      {error ? (
        <p className="m-0 text-paragraph-sm text-danger" role="alert">
          {error}
        </p>
      ) : null}
      {offer}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {what === "exercise" ? (
          <label className={FIELD}>
            <span>{t("planTargetPhase", "Add to phase")}</span>
            <select disabled={busy} name="phase">
              {phases.map((phase, index) => (
                <option key={index} value={index}>
                  {value(phase.phase_name) || fill(t("planPhaseN", "Phase {n}"), { n: index + 1 })}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {DOSE_FIELDS.map(([field, label, fallback]) => (
          <label className={FIELD} key={field}>
            <span>{t(label, fallback)}</span>
            <input disabled={busy} max={field === "days_per_week" ? 7 : undefined} min={1} name={field} step={1} type="number" />
          </label>
        ))}
        <label className={FIELD}>
          <span>{t("planColFrequency", "Frequency")}</span>
          <input disabled={busy} lang={language} name="frequency" />
        </label>
        <label className={`${FIELD} sm:col-span-2 lg:col-span-3`}>
          <span>{t("planEditFieldInstructions", "How to perform it")}</span>
          <textarea disabled={busy} lang={language} name="instructions" rows={3} />
        </label>
      </div>
      <div className={FOOTER}>
        <Button disabled={busy} onClick={onCancel} size="sm" type="button" variant="secondary">
          {t("planCancelEdit", "Cancel")}
        </Button>
        <Button data-add-confirm={what} disabled={busy || !selected} size="sm" type="submit" variant="primary">
          {what === "phase" ? t("planAddPhase", "Add phase") : t("planAddExercise", "Add exercise")}
        </Button>
      </div>
    </form>
  );
}
