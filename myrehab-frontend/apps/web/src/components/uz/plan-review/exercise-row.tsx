"use client";

/**
 * ONE EXERCISE, ONE COMPACT ROW (UI-R3, roots ledger 2026-10-11; the owner's
 * reference table, outputs/reference-plan-ui).
 *
 *   Exercise (expand for guidance) | Prescription | Frequency | Supervision | Media | actions
 *
 * Staging's row gave every state its own boxed block: an unbound-media panel
 * with three buttons, a "not stated / State" item per field, a registry
 * "not recorded" card and a guidance bar, 51-57% of each 386-479 px row
 * boilerplate and 12-13 controls per row. Here the closed row carries only
 * the prescription and at most: the expand control, the media control, the
 * actions menu, and an empty input for each dose field the server says is
 * still missing (UI-R2). Guidance, evidence and setup open under the row,
 * mounted only when opened. A media question and a registry gap are plan-level
 * statements, drawn once (Evidence & review, Monitoring & safety).
 *
 * The row's identity is its claim path (phases.{i}.exercises.{j}); every edit
 * goes through the workspace's one save path (POST /plans/jobs/{id}/edit).
 */
import { Fragment, memo, useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import { DOSE_INPUT_BOUNDS, parseDoseInput, type NumericDoseField } from "./dose-input";
import { planItemAnchor } from "@/lib/plan-finding-target";

import { RiIcon, StatusBadge, Tag } from "@/components/uz/align";
import { Button } from "@/components/uz/primitives";
import { DropdownItem, DropdownMenu } from "@/components/uz/ui/menu";
import { ExerciseVideo, type ExerciseMediaScope } from "@/components/uz/exercise-video";
import { Clin, DocLangContext, heldSentenceMarker } from "@/components/uz/plan-doc-lang";
import { doctorMediaState } from "@/lib/exercise-media-state";
import type { MediaConfirmed } from "@/lib/job-contract";
import type { ReviewExercise } from "@/lib/plan-review-contract";
import { fill, useLanguage } from "@/lib/i18n";
import { countedText } from "@/lib/i18n/counted";
import { PLAN_SCREEN_COPY } from "@/lib/plan-screen-copy";
import { PLAN_WORKSTATION_COPY } from "@/lib/plan-workstation-copy";
import { PLAN_REVIEW_TASKS_COPY } from "@/lib/plan-review-tasks-copy";
import { cn } from "@/lib/utils";

import { AttrValue, CellLabel, Cite } from "./atoms";
import { InlineDoseInput } from "./inline-dose-input";
import { reviewDoseFields, reviewDosePlaceholder, reviewPrescriptionValue } from "./exercise-review";
import { ATTRIBUTES, ATTR_BORDER, SETUP_FIELDS, attributeValueLabel, clampSentence, fittOf, fittPlaceholder, isDict, list, text, type Dict, type ExerciseContinuation } from "./model";

/** The prescription line's columns, shared with the table head so both align. */
/* A QUIET NOTE AT ITS PLACE (UI-R9): an editable field the server raised is
   marked where it is, named in full for every reader; approving confirms it.
   The note's own words (its headline and the server's detail) open from the
   mark, so the field is never only a tooltip (web r9, review-tab field loss). */
/** A review requirement keeps its server source identity even when translations coincide. */
export type ExerciseReviewContext = { text: string; identity: string; heldPath?: string };

export type FieldNote = { headline: string; subjects: ReadonlyArray<{ text: string; lang?: string }>; details: ReadonlyArray<{ text: string; lang?: string }>; findingIds: readonly string[] };

/** The notes' words, as lines: inside a mark's opened body or a section's own disclosure. */
export function FieldNoteList({ notes, hidden = false, id }: { notes: readonly FieldNote[]; hidden?: boolean; id?: string }) {
  return (
    <span className="mt-1 grid gap-1 rounded-md bg-weak px-2 py-1.5 text-paragraph-xs text-foreground" data-field-note-body="" data-finding-ids={notes.flatMap((note) => note.findingIds).join(" ")} hidden={hidden} id={id}>
      {notes.map((note) => (
        <span className="grid gap-0.5" data-field-note="" key={note.headline}>
          <span>{note.headline}</span>
          {note.subjects.length ? <span className="text-muted-foreground [overflow-wrap:anywhere]">{note.subjects.map((subject, index) => <Fragment key={`${subject.lang}:${subject.text}`}>{index ? "; " : null}<q lang={subject.lang}>{subject.text}</q></Fragment>)}</span> : null}
          {note.details.map((detail) => <span className="text-muted-foreground [overflow-wrap:anywhere]" key={detail.text} lang={detail.lang}>{detail.text}</span>)}
        </span>
      ))}
    </span>
  );
}

export function FieldNoteMarker({ notes }: { notes: readonly FieldNote[] }) {
  const { lang } = useLanguage();
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const named = `${PLAN_REVIEW_TASKS_COPY[lang].noteMarker}: ${notes.map((note) => note.headline).join("; ")}`;
  return (
    <span className="inline-grid" data-field-notes={notes.length} data-plan-field-marker="note">
      <button aria-controls={bodyId} aria-expanded={open} aria-label={named} data-field-note-toggle="" className="ml-1 inline-flex size-6 items-center justify-center rounded-md align-[-2px] text-warning-soft-foreground hover:bg-weak focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring" onClick={() => setOpen(!open)} title={named} type="button">
        <RiIcon className="text-sm" name="sticky-note-line" />
      </button>
      <FieldNoteList hidden={!open} id={bodyId} notes={notes} />
    </span>
  );
}

export type { ExerciseContinuation };

export const PRESCRIPTION_GRID = "@2xl:grid-cols-[minmax(0,1.5fr)_minmax(7rem,0.9fr)_minmax(8rem,1.2fr)_minmax(5.5rem,0.7fr)_minmax(8rem,0.9fr)_2.5rem] @2xl:items-start";

/** What the pipeline recorded about a draft exercise, and whether the doctor has confirmed it. */
export type ExerciseDraft = { registryId: string; verdict: string; reason: string; reasonDetail?: string; withheldFields: string[]; confirmed: boolean };

/* The dose cell's numeric fields, in reading order, with the short unit the
   empty input shows. Text fields (intensity, progression, regression) are
   stated under the row, with the guidance. */
type DoseCellField = "sets" | "reps" | "hold_seconds" | "duration_minutes" | "rest_seconds";
const DOSE_CELL: ReadonlyArray<[DoseCellField, string, string]> = [
  ["sets", "planDoseSetsLabel", "Sets"],
  ["reps", "planDoseRepsLabel", "Reps"],
  ["hold_seconds", "planDoseHoldLabel", "Hold (s)"],
  ["duration_minutes", "planDoseMinutesLabel", "Minutes"],
  ["rest_seconds", "planDoseRestLabel", "Rest (s)"],
];
const TEXT_DOSE: ReadonlyArray<[string, string, string]> = [
  ["intensity", "planChipIntensity", "Intensity"],
  ["progression", "planChipProgression", "Progress when"],
  ["regression", "planChipRegression", "Ease off when"],
];

function ExerciseRowView({
  exercise,
  review,
  onDelete,
  onMove,
  path,
  mediaScope,
  onVideoConfirmed,
  busy,
  adjustments,
  onEditDose,
  onEditingChange,
  hidden = false,
  number,
  draft,
  evidenceUnverified = false,
  evidenceReviewContext,
  videoReviewCandidate,
  onRemoveVideo,
  approved = false,
  mediaRequest = 0,
  registryNotRecorded,
  notes,
  continuation,
  printing = false,
  heldFields,
}: {
  exercise: Dict;
  /** Matched by path from the validated, revision-bound review contract. */
  review?: ReviewExercise;
  /** The pipeline's draft record for this exercise, when it is one (decided in its review task). */
  draft?: ExerciseDraft;
  /** A retained proposal at this delivered exercise path (or a child field)
      was not verified; citations alone must not present it as supported. */
  evidenceUnverified?: boolean;
  /** Exact authored constraints already expressed in the plan's language. */
  evidenceReviewContext?: ReadonlyArray<string | ExerciseReviewContext>;
  videoReviewCandidate?: string;
  /** Present while the plan can be edited: detach the demonstration. */
  onRemoveVideo?: () => void;
  /** Filtered out of view by the doctor's own filter. */
  hidden?: boolean;
  /** The exercise's position in its phase, as the plan orders it. */
  number?: number;
  /** Tells the workspace while an editor or a typed dose is open, so approval
      and printing wait for Save or Cancel. */
  onEditingChange?: (key: string, open: boolean) => void;
  onDelete?: () => void;
  /** Present while the plan can be edited: move this exercise within its phase. */
  onMove?: { up?: () => void; down?: () => void };
  /** The row's identity: its claim path, phases.{i}.exercises.{j}. */
  path: string;
  /** Present while the plan can be edited: what a demonstration is previewed and confirmed against (C8). */
  mediaScope?: ExerciseMediaScope;
  onVideoConfirmed?: (confirmed: MediaConfirmed) => void;
  /** Present while the plan can be edited: the doctor's prescription, sent through the whole-plan edit endpoint. */
  onEditDose?: (patch: Record<string, unknown>) => Promise<boolean>;
  /** Only for a media task that blocks approval; otherwise answered once for the plan. */
  busy?: boolean;
  /** What the safety check changed on this exercise, if anything. */
  adjustments?: string[];
  /** The plan was approved: its bound media went to the patient with it. */
  approved?: boolean;
  /** Bumped by the workspace when a review task asks to add this row's video. */
  mediaRequest?: number;
  /** Registry safety metadata the library never recorded for this row: unknown, never "none" (P6). */
  registryNotRecorded?: readonly string[];
  /** The server's editable-field notes on this exercise (UI-R9): marked here, never a review row. */
  notes?: readonly FieldNote[];
  /** The same exercise in other phases (engine root 4.4): one exercise progressing. */
  continuation?: ExerciseContinuation;
  /** The plan is being printed: the printout is the home programme, so every
      row's guidance (how to perform, restrictions) is mounted, open or not. */
  printing?: boolean;
  /** Exact held leaf paths reported for this presented plan. */
  heldFields?: ReadonlySet<string>;
}) {
  const { t, lang } = useLanguage();
  const c = PLAN_SCREEN_COPY[lang];
  const heldLabel = t("planHeldSentenceLabel", "Not verified — confirm or edit");
  const heldAt = (field: string) => heldSentenceMarker(`${path}.${field}`, heldFields, heldLabel);
  const rowCopy = PLAN_REVIEW_TASKS_COPY[lang];
  const [open, setOpen] = useState(false);
  const [mediaOpen, setMediaOpen] = useState(false);
  const [mediaEntryMode, setMediaEntryMode] = useState<"add" | "manage">("manage");
  const [editingDose, setEditingDose] = useState(false);
  const [doseError, setDoseError] = useState("");
  const [invalidDoseFields, setInvalidDoseFields] = useState<string[]>([]);
  const doseFormId = useId();
  const detailsId = useId();
  const inputRange = (field: NumericDoseField) => fill(t("planDoseSoftwareRange", "Entry range: {min}–{max}, whole numbers. Leave blank if unstated."), { min: String(DOSE_INPUT_BOUNDS[field][0]), max: String(DOSE_INPUT_BOUNDS[field][1]) });
  /* The server's per-field applicability, in the editor's field order. */
  const fitt = useMemo(() => review ? reviewDoseFields(exercise, review, t) : fittOf(exercise, t), [exercise, review, t]);
  const dosePlaceholder = (field: string) => review ? reviewDosePlaceholder(fitt, field, t, lang) : fittPlaceholder(fitt, field, t);
  const stateOf = (field: string) => fitt.find((item) => item.field === field)?.state;
  const docLang = useContext(DocLangContext);
  useEffect(() => {
    onEditingChange?.(path, editingDose);
    return () => onEditingChange?.(path, false);
  }, [editingDose, onEditingChange, path]);
  /* A review task asked to add this exercise's video: open it under the row. */
  const lastMediaRequest = useRef(mediaRequest);
  useEffect(() => {
    if (mediaRequest === lastMediaRequest.current) return;
    lastMediaRequest.current = mediaRequest;
    setOpen(true);
    setMediaOpen(true);
  }, [mediaRequest]);
  /* FOCUS FOLLOWS THE EDIT (WCAG 2.4.3): the editor's first field on open, the
     control that opened it on close, never <body>. */
  const expandButton = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (editingDose) {
      wasEditing.current = true;
      document.querySelector<HTMLElement>(`[data-dose-form][data-exercise-form="${path}"] :is(input, select, textarea)`)?.focus();
    } else if (wasEditing.current) {
      wasEditing.current = false;
      expandButton.current?.focus();
    }
  }, [editingDose, path]);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const attrs = ATTRIBUTES.map((attr) => ({ ...attr, value: attr.tone === "danger" ? text(exercise[attr.field]) : reviewPrescriptionValue(exercise, review, attr.field) })).filter((attr) => attr.value.length > 0);
  const critical = attrs.filter((attr) => attr.tone === "danger");
  const setup = attrs.filter((attr) => SETUP_FIELDS.has(attr.field) && attr.field !== "assistance_level");
  const guidance = attrs.filter((attr) => !SETUP_FIELDS.has(attr.field) && attr.tone !== "danger" && attr.field !== "instructions" && !TEXT_DOSE.some(([field]) => field === attr.field));
  const notApplicable = fitt.filter((field) => field.state === "not_applicable");
  const missing = fitt.filter((field) => field.state === "missing");
  const missingText = TEXT_DOSE.filter(([field]) => stateOf(field) === "missing");
  const statedText = TEXT_DOSE.map(([field, key, fallback]) => ({ field, label: t(key, fallback), value: reviewPrescriptionValue(exercise, review, field) })).filter((item) => item.value);
  // Catalogue provenance is separate from patient-specific evidence. Older
  // documents used flat fields; an explicit current value (including empty)
  // must take precedence rather than resurrecting a historical label.
  const provenance = isDict(exercise.registry_provenance) ? exercise.registry_provenance : {};
  const catalogueValue = (field: string, legacy: string) => text(Object.hasOwn(provenance, field) ? provenance[field] : exercise[legacy]);
  const grade = catalogueValue("catalogue_evidence_level", "evidence_level");
  const video = text(exercise.video_url);
  const media = doctorMediaState({ media: review?.media, exercise, approved });
  const invented = text(exercise.origin) === "ai_suggested";
  const unverified = evidenceUnverified || Boolean(draft && !draft.confirmed);
  const source = catalogueValue("catalogue_evidence_source", "evidence_source");
  const name = text(exercise.name);
  const pmids = list(exercise.evidence_pmids).map((value) => text(value)).filter((value) => /^\d{5,9}$/.test(value));
  const guidanceCount = guidance.length + (text(exercise.instructions) ? 1 : 0) + statedText.length;
  const assistance = text(exercise.assistance_level);
  const daysPerWeek = reviewPrescriptionValue(exercise, review, "days_per_week");
  const cell = "block min-w-0 py-0.5 align-top";
  const saveField = (field: string) => (value: number | string) => onEditDose ? onEditDose({ [field]: value }) : Promise.resolve(false);

  /* THE PRESCRIPTION, stated values only (a missing one is its own input). */
  const value = (field: string) => reviewPrescriptionValue(exercise, review, field);
  const doseLine = [
    value("sets") && value("reps") ? `${value("sets")} × ${value("reps")}` : value("reps") ? countedText(lang, rowCopy.repsN, value("reps")) : value("sets") ? countedText(lang, rowCopy.setsN, value("sets")) : "",
    value("hold_seconds") ? fill(rowCopy.holdN, { n: value("hold_seconds") }) : "",
    value("duration_minutes") ? fill(rowCopy.minutesN, { n: value("duration_minutes") }) : "",
    value("rest_seconds") ? fill(rowCopy.restN, { n: value("rest_seconds") }) : "",
  ].filter(Boolean);
  const missingNumeric = DOSE_CELL.filter(([field]) => stateOf(field) === "missing");
  const doseForm = (
    <form
      className="grid gap-3 rounded-[10px] bg-weak/60 p-3.5 sm:grid-cols-2 xl:grid-cols-4"
      noValidate
      data-dose-form=""
      data-exercise-form={path}
      onSubmit={async (event) => {
        event.preventDefault();
        if (busy || !onEditDose) return;
        const form = new FormData(event.currentTarget);
        const int = (name: NumericDoseField) => parseDoseInput(name, form.get(name));
        const patch: Record<string, unknown> = {
          name: String(form.get("name") ?? "").trim(),
          notes: String(form.get("notes") ?? "").trim(),
          sets: int("sets"),
          reps: int("reps"),
          duration_minutes: int("duration_minutes"),
          hold_seconds: int("hold_seconds"),
          rest_seconds: int("rest_seconds"),
          days_per_week: int("days_per_week"),
          stop_if_pain_exceeds: int("stop_if_pain_exceeds"),
          frequency: String(form.get("frequency") ?? "").trim(),
          intensity: String(form.get("intensity") ?? "").trim(),
          progression: String(form.get("progression") ?? "").trim(),
          regression: String(form.get("regression") ?? "").trim(),
          laterality: String(form.get("laterality") ?? "").trim(),
          assistance_level: String(form.get("assistance_level") ?? "").trim(),
          weight_bearing: String(form.get("weight_bearing") ?? "").trim(),
          instructions: String(form.get("instructions") ?? "").trim(),
          monitoring: String(form.get("monitoring") ?? "").trim(),
          contraindications: String(form.get("contraindications") ?? "").trim(),
          precautions: String(form.get("precautions") ?? "").trim(),
        };
        const invalid = Object.entries(patch).filter(([, v]) => v === undefined).map(([k]) => k);
        if (invalid.length) {
          setInvalidDoseFields(invalid);
          setDoseError(t("planDoseInvalidFields", "Check the highlighted entries. Each field shows its permitted entry range."));
          // Each invalid field has its own linked explanation; focus the first.
          const formEl = event.currentTarget;
          const first = formEl.querySelector<HTMLInputElement>(`input[name="${invalid[0]}"]`);
          first?.focus();
          return;
        }
        if (!patch.name) {
          setInvalidDoseFields(["name"]);
          setDoseError(PLAN_WORKSTATION_COPY[lang].nameRequired);
          event.currentTarget.querySelector<HTMLInputElement>('input[name="name"]')?.focus();
          return;
        }
        setDoseError("");
        setInvalidDoseFields([]);
        try {
          if (await onEditDose(patch)) setEditingDose(false);
        } catch {
          setDoseError(t("shared.empty.retry", "Try again"));
        }
      }}
    >
      <fieldset className="contents" disabled={busy}>
      <label className="grid content-start gap-1.5 text-label-sm text-foreground sm:col-span-2 xl:col-span-4">
        <span>{t("planColExercise", "Exercise")}</span>
        <input name="name" defaultValue={text(exercise.name)} lang={docLang ?? undefined} required aria-invalid={invalidDoseFields.includes("name") || undefined} aria-describedby={invalidDoseFields.includes("name") ? `${doseFormId}-error` : undefined} onChange={(event) => { if (event.target.value.trim()) { setInvalidDoseFields(fields => fields.filter(field => field !== "name")); setDoseError(""); } }} />
      </label>
      <p id={`${doseFormId}-bounds`} className="m-0 text-paragraph-sm text-muted-foreground sm:col-span-2 xl:col-span-4">{t("planDoseSoftwareBoundsNotice", "These are software entry limits, not recommended or safe clinical doses.")}</p>
      {(
        [
          ["sets", "planDoseSetsLabel", "Sets", exercise.sets],
          ["reps", "planDoseRepsLabel", "Reps", exercise.reps],
          ["duration_minutes", "planDoseMinutesLabel", "Minutes", exercise.duration_minutes],
          ["hold_seconds", "planDoseHoldLabel", "Hold (s)", exercise.hold_seconds],
          ["rest_seconds", "planDoseRestLabel", "Rest (s)", exercise.rest_seconds],
          ["days_per_week", "planDoseDaysLabel", "Days a week", exercise.days_per_week],
          ["stop_if_pain_exceeds", "planDosePainLabel", "Stop if pain exceeds (0-10)", exercise.stop_if_pain_exceeds],
        ] as const
      ).map(([name, key, fallback, value]) => (
        <label className="grid content-start gap-1.5 text-label-sm text-foreground" key={name}>
          <span>{t(key, fallback)}</span>
          <input
            data-exercise={path}
            defaultValue={review?.dose[name]?.state === "stated" ? reviewPrescriptionValue(exercise, review, name) : text(value)}
            aria-describedby={`${doseFormId}-bounds ${doseFormId}-${name}-range${invalidDoseFields.includes(name) ? ` ${doseFormId}-${name}-error` : ""}`}
            aria-invalid={invalidDoseFields.includes(name) || undefined}
            onChange={(event) => {
              if (parseDoseInput(name, event.currentTarget.value) !== undefined) setInvalidDoseFields(current => current.filter(field => field !== name));
              setDoseError("");
            }}
            inputMode="numeric"
            name={name}
            pattern="[0-9]*"
            placeholder={dosePlaceholder(name)}
            title={dosePlaceholder(name)}
          />
          <span id={`${doseFormId}-${name}-range`} className="text-paragraph-xs text-muted-foreground">{inputRange(name)}</span>
          {invalidDoseFields.includes(name) ? <span id={`${doseFormId}-${name}-error`} className="text-paragraph-xs text-danger">{fill(t("planDoseFieldInvalid", "{field}: enter a whole number from {min} to {max}, or leave blank."), { field: t(key, fallback), min: String(DOSE_INPUT_BOUNDS[name][0]), max: String(DOSE_INPUT_BOUNDS[name][1]) })}</span> : null}
        </label>
      ))}
      <label className="grid content-start gap-1.5 text-label-sm text-foreground">
        <span>{t("planDoseFrequencyLabel", "Frequency")}</span>
        <input defaultValue={text(exercise.frequency)} lang={docLang ?? undefined} name="frequency" />
      </label>
      {(
        [
          ["intensity", "planChipIntensity", "Intensity"],
          ["progression", "planChipProgression", "Progress when"],
          ["regression", "planChipRegression", "Ease off when"],
        ] as const
      ).map(([name, key, fallback]) => (
        <label className="grid content-start gap-1.5 text-label-sm text-foreground sm:col-span-2" key={name}>
          <span>{t(key, fallback)}</span>
          <input
            data-exercise={path}
            defaultValue={text(exercise[name])}
            lang={docLang ?? undefined}
            maxLength={500}
            name={name}
            placeholder={dosePlaceholder(name)}
            title={dosePlaceholder(name)}
          />
        </label>
      ))}
      {/* Setup: the vocabularies the entity documents; "" is "not applicable". */}
      {(
        [
          ["laterality", "planExLaterality", "Side", [["", "planNotApplicable", "Not applicable"], ["left", "planSideLeft", "Left"], ["right", "planSideRight", "Right"], ["bilateral", "planSideBilateral", "Both sides"]]],
          ["assistance_level", "planExAssistance", "Assistance", [["", "planNotApplicable", "Not applicable"], ["independent", "planAssistIndependent", "Independent"], ["supervised", "planAssistSupervised", "Supervised"], ["assisted", "planAssistAssisted", "Assisted"], ["dependent", "planAssistDependent", "Dependent"]]],
          ["weight_bearing", "planExWeightBear", "Weight bearing", [["", "planNotApplicable", "Not applicable"], ["NWB", "planWbNWB", "Non-weight-bearing (NWB)"], ["PWB", "planWbPWB", "Partial weight-bearing (PWB)"], ["WBAT", "planWbWBAT", "Weight-bearing as tolerated (WBAT)"], ["FWB", "planWbFWB", "Full weight-bearing (FWB)"]]],
        ] as const
      ).map(([name, key, fallback, options]) => {
        const current = text(exercise[name]);
        const known = options.some(([value]) => value === current);
        return (
          <label className="grid content-start gap-1.5 text-label-sm text-foreground" key={name}>
            <span>{t(key, fallback)}</span>
            <select defaultValue={current} name={name}>
              {options.map(([value, optionKey, optionFallback]) => (
                <option key={value} value={value}>
                  {t(optionKey, optionFallback)}
                </option>
              ))}
              {/* a value the model wrote outside the vocabulary stays selectable, never silently dropped */}
              {!known && current ? <option value={current}>{current}</option> : null}
            </select>
          </label>
        );
      })}
      {(
        [
          ["instructions", "planExInstructions", "How to perform"],
          ["monitoring", "planChipMonitor", "Monitor"],
          ["contraindications", "planChipContra", "Do not do if"],
          ["precautions", "planChipPrecaution", "Precautions"],
          /* The exercise's notes field carries one label (plan-evidence, withheld-reason-label);
             "planNotes" existed in no locale (Astra C28 F8). */
          ["notes", "planExNotes", "Notes"],
        ] as const
      ).map(([name, key, fallback]) => (
        <label className="grid content-start gap-1.5 text-label-sm text-foreground sm:col-span-2" key={name}>
          <span>{t(key, fallback)}</span>
          <textarea defaultValue={text(exercise[name])} lang={docLang ?? undefined} maxLength={2000} name={name} rows={2} />
        </label>
      ))}
      {doseError ? (
        <p className="m-0 text-paragraph-sm text-danger sm:col-span-2 xl:col-span-4" id={`${doseFormId}-error`} role="alert">
          {doseError}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2 sm:col-span-2 xl:col-span-4">
        <Button disabled={busy} size="sm" type="submit" variant="primary">
          {t("planSaveExercise", "Save exercise")}
        </Button>
        <Button disabled={busy} onClick={() => setEditingDose(false)} size="sm" type="button" variant="secondary">
          {t("planCancelEdit", "Cancel")}
        </Button>
      </div>
      </fieldset>
    </form>
  );


  const mediaStatus: Partial<Record<string, string>> = {
    doctor_url_confirmed_awaiting_approval: rowCopy.mediaAwaitingApproval,
    delivered: rowCopy.mediaDelivered,
  };
  const mediaCell = (() => {
    if (video && (media.state === "library_bound" || media.state === "delivered" || media.state === "doctor_url_confirmed_awaiting_approval")) {
      return (
        <span className="contents" data-media-state={media.state}>
        <ExerciseVideo
          busy={busy}
          exerciseName={name}
          mediaState="available"
          review={review?.media}
          scope={mediaScope}
          source={video}
          statusLabel={mediaStatus[media.state]}
          variant="cell"
          videoSource={text(exercise.video_source)}
        />
        </span>
      );
    }
    /* A reviewed library video exists but its delivery is not enabled
       (ExerciseMedia.delivery_reason, afa8373c): never "no video". */
    if (review?.media.delivery_reason && media.state === "none") {
      return (
        <span className="grid min-w-0 justify-items-start gap-0.5" data-exercise-media="" data-media-delivery-reason={review.media.delivery_reason} data-media-state={media.state}>
          <span className="inline-flex items-start gap-1 text-paragraph-xs text-warning-soft-foreground" title={t("planVideoApprovedNotDelivered", "An approved library video exists for this exercise, but its delivery is not enabled yet")}><RiIcon className="mt-px text-sm" name="video-line" />{t("planVideoApprovedNotDeliveredShort", "Library video · delivery not enabled")}</span>
        </span>
      );
    }
    if (media.state === "not_required") return <span className="inline-flex items-center gap-1 text-paragraph-sm text-muted-foreground" data-media-state="not_required"><RiIcon className="text-base text-success" name="checkbox-circle-line" />{rowCopy.notRequired}</span>;
    if (media.state === "doctor_url_pending_validation") return <span className="text-paragraph-sm text-muted-foreground" data-media-state={media.state} role="status">{rowCopy.mediaChecking}</span>;
    const quarantined = media.state === "doctor_url_quarantined";
    const canManage = Boolean(mediaScope);
    const label = media.state === "doctor_url_previewable" ? rowCopy.mediaReview : rowCopy.addVideo;
    return (
      <span className="grid min-w-0 justify-items-start gap-0.5" data-exercise-media="" data-media-state={media.state}>
        {quarantined ? <span className="inline-flex items-center gap-1 text-paragraph-xs text-danger" data-media-quarantined={media.reason ?? ""} title={media.reason ? codeLabel(media.reason) : undefined}><RiIcon className="text-sm" name="forbid-line" />{rowCopy.mediaQuarantined}</span> : null}
        {canManage ? (
          <Button aria-expanded={mediaOpen} aria-label={`${label}: ${name}`} className="-ml-2 h-auto min-h-9 max-w-full justify-start px-2 py-1 text-left whitespace-normal" data-media-add="" disabled={busy} onClick={() => { setOpen(true); setMediaEntryMode(media.state === "doctor_url_previewable" ? "manage" : "add"); setMediaOpen(true); }} size="sm" variant="ghost">
            <RiIcon className="text-base" name={label === rowCopy.addVideo ? "video-add-line" : "play-circle-line"} />
            {label}
          </Button>
        ) : quarantined ? null : (
          <span className="inline-flex items-center gap-1 text-paragraph-sm text-muted-foreground"><RiIcon aria-hidden="true" className="text-base" name="video-off-line" />{rowCopy.noVideo}</span>
        )}
      </span>
    );
  })();
  /* A server reason code, worded by its own key when the locale has one; an
     unknown code is said generically, never shown raw to the doctor. */
  function codeLabel(code: string) {
    return t(`planMediaQuarantine_${code}`, "") || rowCopy.mediaQuarantinedGeneric;
  }

  return (
    <tr
      className={cn("grid grid-cols-1 gap-x-4 gap-y-1 rounded-[10px] px-3.5 py-1.5 ring-1 ring-line ring-inset @xl:grid-cols-2", PRESCRIPTION_GRID)}
      data-exercise-path={path}
      id={planItemAnchor(path) ?? undefined}
      data-plan-item-path={path}
      data-exercise-row=""
      data-exercise-open={open ? "true" : undefined}
      hidden={hidden}
    >
      {/* EXERCISE: the name opens the guidance under the row; one summary line. */}
      <td className={cn(cell, "@xl:col-span-2 @2xl:col-span-1")} data-exercise-name-cell="">
        {printing ? (
          <span className="text-label-sm text-foreground [overflow-wrap:anywhere]" data-exercise-name="" data-exercise-print-name="">
            <Clin held={heldAt("name")}>{name}</Clin>
          </span>
        ) : (
        <button
          aria-controls={detailsId}
          aria-expanded={open}
          className="-ml-1.5 flex min-h-6 max-w-full items-start gap-1.5 rounded-md px-1.5 text-left outline-none hover:bg-weak focus-visible:shadow-focus-primary"
          data-exercise-expand=""
          data-guide-toggle=""
          onClick={() => { setOpen(!open); if (open) { setMediaOpen(false); setEditingDose(false); } }}
          ref={expandButton}
          type="button"
        >
          <RiIcon aria-hidden="true" className={cn("mt-0.5 shrink-0 text-base text-soft-foreground transition-transform duration-200 motion-reduce:transition-none", open && "rotate-90")} name="arrow-right-s-line" />
          {number ? <span aria-hidden="true" className="mt-px text-label-xs text-muted-foreground tabular-nums before:content-[attr(data-n)]" data-n={number} /> : null}
          <span className="line-clamp-2 min-w-0 text-label-sm text-foreground [overflow-wrap:anywhere]" data-exercise-name="" title={name}>
            <Clin held={heldAt("name")}>{name}</Clin>
          </span>
        </button>
        )}
        <p className="m-0 flex flex-wrap items-center gap-x-2 gap-y-0.5 pl-6 text-paragraph-xs text-muted-foreground" data-exercise-summary="">
          {guidanceCount ? <span data-guide-count="guidance">{fill(rowCopy.guidanceN, { n: guidanceCount })}</span> : null}
          {missing.length ? <span className="font-medium text-warning-soft-foreground" data-dose-to-state={missing.length}>{fill(rowCopy.toState, { n: missing.length })}</span> : null}
          {critical.length ? (
            <span aria-label={countedText(lang, c.contra, critical.length)} className="inline-flex items-center gap-0.5 text-danger" data-guide-count="contraindications" role="img" title={countedText(lang, c.contra, critical.length)}>
              <RiIcon className="text-sm" name="forbid-line" />
              <span aria-hidden="true">{critical.length}</span>
            </span>
          ) : null}
          {registryNotRecorded?.length ? (
            /* What the library never recorded for this row (unknown, never
               "none"): one mark on the summary line, named in full for every
               reader; the row's review task holds the decision. */
            (() => {
              const named = `${registryNotRecorded.map((field) => t(field === "contraindications" ? "planContra" : "planChipPrecaution")).join(", ")}: ${t("planRegistryNotRecorded")}`;
              return (
                <span aria-label={named} className="inline-flex items-center gap-0.5 text-warning-soft-foreground" data-registry-safety-row-line="" role="img" title={named}>
                  <RiIcon className="text-sm" name="database-2-line" />
                  <span aria-hidden="true" className="tabular-nums">{registryNotRecorded.length}</span>
                  {registryNotRecorded.map((field) => <span aria-hidden="true" data-recording-state="not_recorded" data-registry-safety-row={field} hidden key={field} />)}
                </span>
              );
            })()
          ) : null}
          {notes?.length ? <FieldNoteMarker notes={notes} /> : null}
          {draft && !draft.confirmed ? <span className="text-warning-soft-foreground" data-exercise-draft={draft.verdict || "draft"}>{rowCopy.draft}</span> : null}
          {adjustments?.length ? <span aria-label={rowCopy.adjusted} className="inline-flex items-center text-warning-soft-foreground" data-exercise-adjusted-mark="" role="img" title={rowCopy.adjusted}><RiIcon className="text-sm" name="equalizer-line" /></span> : null}
        </p>
        {continuation && (continuation.from || continuation.later.length) ? (
          /* ONE EXERCISE ACROSS PHASES (engine root 4.4, UI-R8): a row that
             continues an earlier phase says which one and what changes, in the
             plan's words; the first row names the phases that continue it. */
          <p className="m-0 grid gap-0.5 pl-6 text-paragraph-xs text-muted-foreground" data-exercise-chain={continuation.chain} data-exercise-continuation={continuation.from ? "continues" : "first"}>
            {continuation.from ? (
              <>
                <span className="inline-flex items-center gap-1"><RiIcon aria-hidden="true" className="text-sm" name="arrow-go-forward-line" />{fill(t("planExContinuesFrom", "Continues from an earlier phase: {phase}"), { phase: continuation.from.phase })}</span>
                {continuation.from.change ? (
                  <span className="text-foreground [overflow-wrap:anywhere]" data-exercise-change="">
                    <span className="text-muted-foreground">{t("planExChangeFromPrevious", "What changes")}: </span>
                    <Clin held={heldAt("change_from_previous_phase")}>{continuation.from.change}</Clin>
                  </span>
                ) : (
                  <span className="text-warning-soft-foreground" data-exercise-change="none">{t("planExNoChangeStated", "No change from the earlier phase is stated.")}</span>
                )}
              </>
            ) : null}
            {continuation.later.length ? <span data-exercise-continued-in="">{fill(t("planExContinuesIn", "Continues in a later phase: {phases}"), { phases: continuation.later.join(", ") })}</span> : null}
          </p>
        ) : null}
      </td>

      {/* PRESCRIPTION: the stated dose; a missing numeric field is an empty input here. */}
      <td className={cell} data-exercise-dose="">
        <CellLabel>{t("planColDosage", "Dosage")}</CellLabel>
        <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-paragraph-sm text-foreground tabular-nums">
          {doseLine.length ? <span className="font-medium" data-dose-summary="">{doseLine.join(" · ")}</span> : null}
          {missingNumeric.map(([field, key, fallback]) => (
            <InlineDoseInput busy={busy || !onEditDose} field={field} key={field} label={t(key, fallback)} onDirtyChange={onEditingChange} onSave={saveField(field)} path={path} unitLabel={rowCopy.units[field]} />
          ))}
          {/* an absent dose draws nothing (owner rule 2026-10-17; Astra OR-4) */}
        </span>
        {setup.length ? (
          <span className={cn("mt-0.5 text-paragraph-xs text-muted-foreground", !printing && "line-clamp-1")} data-exercise-setup="" title={setup.map((attr) => attributeValueLabel(t, attr.field, attr.value)).join(" · ")}>
            {setup.map((attr) => `${printing ? `${t(attr.key, attr.fallback)}: ` : ""}${attributeValueLabel(t, attr.field, attr.value)}`).join(" · ")}
          </span>
        ) : null}
      </td>

      {/* FREQUENCY: the plan's words and the days a week a schedule is built from. */}
      <td className={cell} data-exercise-frequency="">
        <CellLabel>{t("planColFrequency", "Frequency")}</CellLabel>
        {/* The plan's words and the days a week on one clamped line pair; the
            whole statement is the cell's title. */}
        {text(exercise.frequency) || daysPerWeek ? (
          <span className={cn("block text-paragraph-sm text-foreground", !printing && "line-clamp-2")} title={[text(exercise.frequency), daysPerWeek ? countedText(lang, rowCopy.daysN, daysPerWeek) : ""].filter(Boolean).join(" · ")}>
            {text(exercise.frequency) ? <Clin held={heldAt("frequency")}>{text(exercise.frequency)}</Clin> : null}
            {daysPerWeek ? <span className="text-paragraph-xs text-muted-foreground tabular-nums" data-exercise-days="">{text(exercise.frequency) ? " · " : ""}{countedText(lang, rowCopy.daysN, daysPerWeek)}</span> : null}
          </span>
        ) : null}
        {daysPerWeek ? null : stateOf("days_per_week") === "missing" ? (
          <InlineDoseInput busy={busy || !onEditDose} className="mt-0.5" field="days_per_week" label={t("planDoseDaysLabel", "Days a week")} onDirtyChange={onEditingChange} onSave={saveField("days_per_week")} path={path} unitLabel={rowCopy.units.days_per_week} />
        ) : null}
      </td>

      {/* SUPERVISION: the assistance level, in the interface's own words. */}
      <td className={cell} data-exercise-supervision="">
        <CellLabel>{t("planExAssistance", "Assistance")}</CellLabel>
        {assistance ? <span className="text-paragraph-sm text-foreground"><AttrValue field="assistance_level" t={t} value={assistance} held={heldAt("assistance_level")} /></span> : null}
      </td>

      {/* MEDIA: compact; the large viewer and the add flow open on demand. */}
      {/* The cell carries the server's contract state for EVERY branch below
          (bound / awaiting_confirmation / unavailable / not_required); each
          branch carries the doctor-facing lifecycle status as data-media-state.
          Both are measurable on the closed row (CLAUDE.md: zero silent field loss). */}
      <td className={cell} data-exercise-video="" data-media-contract-state={review?.media.state}>
        <CellLabel>{t("planColVideo", "Video")}</CellLabel>
        {mediaCell}
      </td>

      {/* ACTIONS: one menu (edit, move, remove). */}
      <td className={cn(cell, "flex justify-end @2xl:block")} data-exercise-actions="">
        {onEditDose || onMove || onDelete ? (
          <DropdownMenu
            trigger={
              <Button aria-label={`${rowCopy.actions}: ${name}`} className="size-9" data-exercise-menu="" disabled={busy} size="icon" variant="ghost">
                <RiIcon className="text-lg" name="more-2-fill" />
              </Button>
            }
          >
            {onEditDose ? <DropdownItem icon={<RiIcon name="pencil-line" />} onClick={() => { setOpen(true); setEditingDose(true); }}>{t("planEditExercise", "Edit exercise")}</DropdownItem> : null}
            {mediaScope ? <DropdownItem icon={<RiIcon name="video-line" />} onClick={() => { setOpen(true); setMediaEntryMode(review ? review.media.state === "bound" || review.media.state === "awaiting_confirmation" ? "manage" : "add" : video ? "manage" : "add"); setMediaOpen(true); }}>{video ? t("planVideoReplace", "Preview or replace video") : rowCopy.addVideo}</DropdownItem> : null}
            {onMove?.up ? <DropdownItem icon={<RiIcon name="arrow-up-line" />} onClick={onMove.up}>{t("planMoveUp", "Move up")}</DropdownItem> : null}
            {onMove?.down ? <DropdownItem icon={<RiIcon name="arrow-down-line" />} onClick={onMove.down}>{t("planMoveDown", "Move down")}</DropdownItem> : null}
            {onDelete ? <DropdownItem icon={<RiIcon name="delete-bin-line" />} onClick={() => { setOpen(true); setConfirmingDelete(true); }} tone="danger">{t("planRemoveExercise", "Remove")}</DropdownItem> : null}
          </DropdownMenu>
        ) : null}
      </td>

      {/* UNDER THE ROW, ON DEMAND: guidance, the text fields of the dose, evidence,
          the full editor and the media manager. Not mounted while closed. */}
      {open || printing ? (
        <td className="col-span-full block min-w-0 border-t border-line pt-2.5 pb-1" data-exercise-guidance="" id={detailsId}>
          {confirmingDelete && onDelete ? (
            <span aria-label={t("planRemoveConfirm", "Remove this exercise?")} className="mb-2 flex flex-wrap items-center gap-2" role="group">
              <span className="text-paragraph-sm text-foreground">{t("planRemoveConfirm", "Remove this exercise?")}</span>
              <Button disabled={busy} onClick={() => { setConfirmingDelete(false); onDelete(); }} size="sm" variant="danger">{t("planRemoveConfirmYes", "Remove")}</Button>
              <Button disabled={busy} onClick={() => setConfirmingDelete(false)} size="sm" variant="ghost">{t("planRemoveConfirmNo", "Keep")}</Button>
            </span>
          ) : null}
          {editingDose ? doseForm : (
            <div className="grid gap-3 @3xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
              <div className="grid min-w-0 content-start gap-2">
                {text(exercise.instructions) ? (
                  <div className="grid gap-0.5 text-paragraph-sm" data-guide-field="instructions">
                    <span className="text-label-xs text-muted-foreground">{t("planExInstructions", "How to perform")}</span>
                    <p className="m-0 whitespace-pre-line break-words text-foreground"><Clin held={heldAt("instructions")}>{text(exercise.instructions)}</Clin></p>
                  </div>
                ) : null}
                {critical.map((attr) => (
                  <div className="grid gap-0.5 border-l-2 border-danger pl-2.5 text-paragraph-sm" data-exercise-critical="" key={attr.field}>
                    <span className="text-label-xs text-danger">{t(attr.key, attr.fallback)}</span>
                    <span className="text-foreground"><AttrValue field={attr.field} t={t} value={attr.value} held={heldAt(attr.field)} /></span>
                  </div>
                ))}
                <dl className="m-0 grid gap-2" data-guide="">
                  {[...guidance, ...statedText.map((item) => ({ ...item, key: "", fallback: item.label, tone: "neutral" as const }))].map((attr) => (
                    <div className={cn("grid gap-0.5 border-l-2 pl-2.5 text-paragraph-sm", ATTR_BORDER[attr.tone])} data-guide-field={attr.field} key={attr.field}>
                      <dt className="text-label-xs text-muted-foreground">{attr.key ? t(attr.key, attr.fallback) : attr.fallback}</dt>
                      <dd className="m-0 text-foreground"><AttrValue field={attr.field} t={t} value={attr.value} held={heldAt(attr.field)} /></dd>
                    </div>
                  ))}
                </dl>
                {missingText.length ? (
                  <div className="grid gap-2" data-dose-text-missing="">
                    {missingText.map(([field, key, fallback]) => (
                      <label className="grid gap-1 text-label-xs text-warning-soft-foreground" key={field}>
                        <span>{t(key, fallback)} · {t("planFittMissing", "not stated")}</span>
                        <InlineDoseInput busy={busy || !onEditDose} field={field} label={t(key, fallback)} onDirtyChange={onEditingChange} onSave={saveField(field)} path={path} text unitLabel={t(key, fallback)} />
                      </label>
                    ))}
                  </div>
                ) : null}
              </div>
              <div className="grid min-w-0 content-start gap-2 text-paragraph-xs">
                {adjustments?.length ? (
                  <span className="grid gap-0.5 rounded-[10px] border-l-[3px] border-warning bg-weak/60 px-2.5 py-1.5 text-paragraph-sm" data-exercise-adjusted="">
                    <span className="font-medium text-warning-soft-foreground" data-exercise-adjusted-label="">{t("planClampNote", "Adjustment recorded at generation")}</span>
                    {adjustments.map((change) => <span className="text-foreground" key={change}>{clampSentence(t, change)}</span>)}
                  </span>
                ) : null}
                {notApplicable.length ? (
                  <ul className="m-0 grid list-none gap-1 p-0" data-exercise-na-list="">
                    {notApplicable.map((f) => (
                      <li className="flex flex-wrap gap-x-1.5" data-field={f.field} data-state={f.state} key={f.field}>
                        <span className="text-muted-foreground">{f.label}</span>
                        <span className="text-foreground">{dosePlaceholder(f.field)}</span>
                      </li>
                    ))}
                  </ul>
                ) : null}
                <div className="grid justify-items-start gap-1.5" data-exercise-evidence="">
                  {text(exercise.origin) === "registry" ? <span data-recorded-field={`${path}.origin`} data-recorded-state="recorded"><Tag icon="database-2-line">{t("planExInternalRegistry", "Internal exercise registry")}</Tag></span> : null}
                  {unverified ? (
                    <StatusBadge data-exercise-evidence-state="unverified" icon="error-warning-fill" status="warning">{t("planProposalTitle", "Proposed — not verified")}</StatusBadge>
                  ) : invented ? (
                    pmids.length ? <Tag icon="article-line">{t("planExProposedGrounded", "Proposed for this case · grounded in retrieved literature")}</Tag> : <StatusBadge icon="error-warning-fill" status="warning">{t("planExGenerated", "Generated — no evidence source")}</StatusBadge>
                  ) : null}
                  {grade || source ? (
                    <Tag className="whitespace-normal" data-catalog-grade="">
                      {grade ? t("planCatalogGrade", "Catalogue grade") + " " + grade + (source ? " ·" : "") : t("planCatalogSource", "Catalog source") + ":"}
                      {source ? <> <Cite>{source}</Cite></> : null}
                    </Tag>
                  ) : null}
                  {grade || source ? <p className="m-0 text-muted-foreground" data-catalog-evidence-note="">{t("planCatalogEvidenceNote", "Recorded catalogue metadata. It does not establish support or suitability for this patient.")}</p> : null}
                  {unverified && evidenceReviewContext?.length ? (
                    <ul className="m-0 grid list-disc gap-1 pl-4 text-paragraph-sm text-foreground" data-exercise-review-context="">
                      {evidenceReviewContext.map((entry, index) => {
                        const line = typeof entry === "string" ? { text: entry, identity: `legacy.${index}`, heldPath: undefined } : entry;
                        return <li data-review-context-source={line.identity} key={line.identity}><Clin held={line.heldPath ? heldSentenceMarker(line.heldPath, heldFields, heldLabel) : undefined}>{line.text}</Clin></li>;
                      })}
                    </ul>
                  ) : null}
                  {pmids.length ? (
                    <span className="flex flex-wrap gap-x-3 gap-y-1">
                      {pmids.map((pmid) => <a className="text-label-xs text-primary tabular-nums underline-offset-4 hover:underline" href={`https://pubmed.ncbi.nlm.nih.gov/${pmid}/`} key={pmid} rel="noreferrer noopener" target="_blank" title={t("planExOpenPubMed", "Open this study on PubMed")}>{pmid}</a>)}
                    </span>
                  ) : <span className="text-muted-foreground" data-recorded-field={`${path}.evidence_pmids`} data-recorded-state="unavailable">{t("planNoPubMedIds", "No PubMed identifiers recorded")}</span>}
                </div>
              </div>
            </div>
          )}
          {mediaOpen ? (
            <div className="mt-3 grid gap-2 border-t border-line pt-3" data-exercise-media-manager="">
              <ExerciseVideo
                busy={busy}
                exerciseName={name}
                mediaState={video ? "available" : text(exercise.media_state) || "unavailable"}
                onConfirmed={onVideoConfirmed}
                onRemove={onRemoveVideo}
                review={review?.media}
                reviewCandidate={videoReviewCandidate}
                scope={mediaScope}
                source={video}
                startEditing={mediaEntryMode === "add"}
                statusLabel={mediaStatus[media.state]}
                variant="manager"
                videoSource={text(exercise.video_source)}
              />
            </div>
          ) : null}
        </td>
      ) : null}
    </tr>
  );
}

export const ExerciseRow = memo(ExerciseRowView);
