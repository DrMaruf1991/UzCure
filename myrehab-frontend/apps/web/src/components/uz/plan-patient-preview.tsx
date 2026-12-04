"use client";

/**
 * WHAT THE PATIENT WILL RECEIVE (2026-09-26).
 *
 * Before approving, the doctor sees the patient's side of this draft without
 * opening the patient's account. The server builds it with the same mapping
 * approval writes the patient's rows with (GET /plans/jobs/{id}/patient-preview,
 * backend application/patient_projection.py), so this shows what would be
 * delivered, not a second rendering of the draft.
 */
import { Eye, PlayCircle, X } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { Clin } from "@/components/uz/plan-doc-lang";
import { Button } from "@/components/uz/primitives";
import { apiFetch } from "@/lib/api";
import { fill, useLanguage } from "@/lib/i18n";
import { prescriptionOf, type PrescriptionLike } from "@/lib/prescription";
import { counted } from "@/lib/i18n/counted";
import { readRefusal, RefusalText, type Refusal } from "@/lib/refusal";
import { patientPreviewFailure, type PatientPreviewFailure } from "@/lib/patient-preview-state";

type Dict = Record<string, unknown>;
const text = (value: unknown): string => (typeof value === "string" ? value.trim() : typeof value === "number" ? String(value) : "");
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const isDict = (value: unknown): value is Dict => !!value && typeof value === "object" && !Array.isArray(value);

type Preview = {
  phase: Dict | null;
  later_phases: number;
  exercises: Dict[];
  short_term_goals: string[];
  long_term_goals: string[];
  red_flags?: string[];
  diet: Dict;
  medications: Dict[];
};

export function PatientPreviewButton({ jobId, patientName }: { jobId: string; patientName: string }) {
  const { t, lang } = useLanguage();
  const titleId = useId();
  const ref = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [state, setState] = useState<"idle" | "loading" | PatientPreviewFailure>("idle");
  const [heldRefusal, setHeldRefusal] = useState<Refusal | null>(null);

  const load = useCallback(async () => {
    setState("loading"); setHeldRefusal(null);
    try {
      const response = await apiFetch(`/plans/jobs/${encodeURIComponent(jobId)}/patient-preview`);
      if (!response.ok) {
        const refusal = await readRefusal(response);
        const failure = patientPreviewFailure(response.status, refusal);
        if (failure === "held") setHeldRefusal({ ...refusal, reason: "PRESENTATION_TEXT_HELD" });
        setState(failure);
        return;
      }
      setPreview((await response.json()) as Preview);
      setState("idle");
    } catch {
      setState("error");
    }
  }, [jobId]);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (open && !el.open) el.showModal();
    if (!open && el.open) el.close();
  }, [open]);

  return (
    <>
      <Button
        data-patient-preview-open=""
        onClick={() => {
          setOpen(true);
          void load();
        }}
        size="sm"
        variant="secondary"
      >
        <Eye aria-hidden="true" />
        {t("planPatientPreview", "Patient view")}
      </Button>
      <dialog
        aria-labelledby={open ? titleId : undefined}
        className="prw-preview"
        data-patient-preview=""
        onCancel={(event) => {
          event.preventDefault();
          setOpen(false);
        }}
        onClick={(event) => {
          if (event.target === event.currentTarget) setOpen(false);
        }}
        ref={ref}
      >
        {/* Nothing is mounted while the view is closed (UI-R4). */}
        {open ? <>
        <header className="prw-preview-head">
          <div>
            <p className="prw-preview-eyebrow">{t("planPatientPreviewEyebrow", "What the patient will receive")}</p>
            <h2 id={titleId}>{fill(t("planPatientPreviewTitle", "{name}'s plan after approval"), { name: patientName })}</h2>
          </div>
          <Button aria-label={t("planPatientPreviewClose", "Close the patient view")} onClick={() => setOpen(false)} size="icon" variant="ghost">
            <X aria-hidden="true" />
          </Button>
        </header>
        <div className="prw-preview-body" aria-busy={state === "loading"}>
          {state === "loading" ? <p className="prw-empty" role="status">{t("planPatientPreviewLoading", "Building the patient's view…")}</p> : null}
          {state === "not_ready" ? <p className="prw-empty" role="status" data-patient-preview-not-ready="">{t("planPatientPreviewNotReady", "No patient view yet: the patient receives the plan in its own language, and that version is not ready.")}</p> : null}
          {state === "held" && heldRefusal ? <div className="prw-empty" role="status" data-patient-preview-held=""><RefusalText refusal={heldRefusal} showDiagnostics={false} /></div> : null}
          {state === "error" ? (
            <div role="alert">
              <p className="plan-edit-error">{t("planPatientPreviewFailed", "The patient's view could not be built. Try again.")}</p>
              <Button onClick={() => void load()} size="sm" variant="secondary">{t("ui.retry", "Try again")}</Button>
            </div>
          ) : null}
          {preview && state === "idle" ? (
            <>
              <p className="prw-lead">{t("planPatientPreviewLead", "Built with the same rules approval uses to write the patient's plan. The patient sees one phase at a time.")}</p>
              {preview.phase ? (
                <section className="prw-preview-sec" data-preview="phase">
                  <h3>
                    <Clin>{text(preview.phase.phase_name)}</Clin>
                  </h3>
                  {text(preview.phase.goal) ? (
                    <p>
                      <Clin>{text(preview.phase.goal)}</Clin>
                    </p>
                  ) : null}
                  {preview.later_phases ? (
                    <p className="prw-muted">{counted(t, lang, "planPatientPreviewLater", preview.later_phases)}</p>
                  ) : null}
                </section>
              ) : null}
              <section className="prw-preview-sec" data-preview="exercises">
                <h3>{t("planPatientPreviewExercises", "Exercises")}</h3>
                <ol className="prw-preview-cards">
                  {preview.exercises.map((row, index) => {
                    const rx = prescriptionOf({ ...row, instructions: text(row.exercise_description) || text(row.instructions) } as PrescriptionLike, t, lang);
                    return (
                    <li className="prw-preview-card" data-preview-card="" key={index}>
                      <p className="prw-preview-card-t">
                        <Clin>{text(row.exercise_name)}</Clin>
                      </p>
                      {rx.dose ? <p className="prw-preview-dose" data-preview-dose=""><Clin>{rx.dose}</Clin></p> : null}
                      {[...rx.setup, ...rx.safety, ...rx.guidance].length ? <dl className="grid gap-2">
                        {[...rx.setup, ...rx.safety, ...rx.guidance].map(fact => <div key={fact.field} data-preview-field={fact.field}>
                          {fact.field !== "stop_if_pain_exceeds" ? <dt className="text-label-sm text-muted-foreground">{fact.label}</dt> : null}
                          <dd className="m-0 text-paragraph-sm"><Clin>{fact.value}</Clin></dd>
                        </div>)}
                      </dl> : null}
                      <p className={text(row.video_url) ? "prw-preview-video is-on" : "prw-preview-video"} data-preview-video={text(row.video_url) ? "on" : "off"}>
                        <PlayCircle aria-hidden="true" />
                        {text(row.video_url) ? t("planPatientPreviewVideo", "Demonstration video") : t("planPatientPreviewNoVideo", "No video: the patient follows the written instruction")}
                      </p>
                      {rx.instruction ? <p><Clin>{rx.instruction}</Clin></p> : null}
                    </li>
                  );})}
                </ol>
              </section>
              {preview.long_term_goals.length || preview.short_term_goals.length ? (
                <section className="prw-preview-sec" data-preview="goals">
                  <h3>{t("planSecGoals", "Rehabilitation goals")}</h3>
                  <ul>
                    {[...preview.long_term_goals, ...preview.short_term_goals].map((goal, index) => (
                      <li key={index}>
                        <Clin>{goal}</Clin>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {list(preview.red_flags).length ? (
                <section className="prw-preview-sec" data-preview="red-flags">
                  <h3>{t("patientRedFlagsTitle", "When to stop and contact your care team")}</h3>
                  <ul>
                    {list(preview.red_flags).map((flag, index) => (
                      <li key={index}>
                        <Clin>{text(flag)}</Clin>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {list(preview.diet.additional_recommendations).length || list(preview.diet.recommended_foods).length ? (
                <section className="prw-preview-sec" data-preview="diet">
                  <h3>{t("planEyebrowDiet", "Nutrition")}</h3>
                  <ul>
                    {list(preview.diet.recommended_foods)
                      .filter(isDict)
                      .map((food, index) => (
                        <li key={`f${index}`}>
                          <Clin>{[text(food.category), text(food.examples)].filter(Boolean).join(" — ")}</Clin>
                        </li>
                      ))}
                    {list(preview.diet.additional_recommendations).map((item, index) => (
                      <li key={`a${index}`}>
                        <Clin>{text(item)}</Clin>
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
              {preview.medications.length ? (
                <section className="prw-preview-sec is-doctor" data-preview="medications">
                  <h3>{t("planPatientPreviewMedsTitle", "Medicines — not on the patient's plan")}</h3>
                  <p className="prw-muted">{t("planPatientPreviewMedsLead", "On approval they are proposed to the patient's medication record for your reconciliation. No reminder is sent until you reconcile them.")}</p>
                  <ul>
                    {preview.medications.map((row, index) => (
                      <li data-med-state={text(row.state)} key={index}>
                        <Clin>{[text(row.medication), text(row.dose)].filter(Boolean).join(" ")}</Clin>
                        {" — "}
                        {text(row.state) === "already_in_record"
                          ? t("planPatientPreviewMedKnown", "already in the patient's record")
                          : t("planPatientPreviewMedPending", "proposed, pending your reconciliation")}
                      </li>
                    ))}
                  </ul>
                </section>
              ) : null}
            </>
          ) : null}
        </div>
        </> : null}
      </dialog>
    </>
  );
}
