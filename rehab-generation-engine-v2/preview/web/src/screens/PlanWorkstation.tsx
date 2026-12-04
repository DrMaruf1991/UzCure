import { useCallback, useMemo, useReducer, useState } from "react";
import type { Fixture, Json, JsonObject } from "../fixtures";
import { useI18n } from "../i18n";
import { attentionItems } from "../lib/attention";
import { appendAt, getAt, removeAt, setAt } from "../lib/fields";
import { canEdit, initialReview, reviewReducer } from "../lib/review";
import { PlanEditContext, type PlanEdit } from "../components/plan/context";
import {
  AttentionSection,
  ClinicalSection,
  ContextSection,
  GlanceSection,
  GoalsSection,
  TimelineSection,
} from "../components/plan/SectionsClinical";
import {
  DietSection,
  ExercisesSection,
  MedicationSection,
  MonitoringSection,
  SafetySection,
  dietPresent,
} from "../components/plan/SectionsPlan";
import {
  EvidenceSection,
  MediaSection,
  OtherFieldsSection,
  PatientPreviewSection,
  ReviewSection,
} from "../components/plan/SectionsRecord";
import { Tree } from "../components/primitives";

/** The generated plan workstation: every section from the fixture's `poll.result`, edits on local state. */
export function PlanWorkstation({ fixture }: { fixture: Fixture }) {
  const { t } = useI18n();
  const [plan, setPlan] = useState<JsonObject>(() => fixture.poll.result);
  const [review, dispatchReview] = useReducer(reviewReducer, undefined, initialReview);
  const [videos, setVideos] = useState<Record<string, string>>({});
  const editable = canEdit(review);

  const update = useCallback(
    (path: string, value: Json, detail: string) => {
      if (!editable) return;
      setPlan((current) => setAt(current, path, value) as JsonObject);
      dispatchReview({ type: "edit", detail });
    },
    [editable],
  );
  const remove = useCallback(
    (path: string, detail: string) => {
      if (!editable || getAt(plan, path) === undefined) return;
      setPlan((current) => removeAt(current, path) as JsonObject);
      setVideos((current) => Object.fromEntries(Object.entries(current).filter(([key]) => key !== path && !key.startsWith(`${path}.`))));
      dispatchReview({ type: "edit", detail });
    },
    [editable, plan],
  );
  const append = useCallback(
    (arrayPath: string, item: Json, detail: string) => {
      if (!editable) return;
      setPlan((current) => appendAt(current, arrayPath, item) as JsonObject);
      dispatchReview({ type: "edit", detail });
    },
    [editable],
  );
  const setVideo = useCallback(
    (exercisePath: string, url: string | null) => {
      setVideos((current) => {
        const next = { ...current };
        if (url) next[exercisePath] = url;
        else delete next[exercisePath];
        return next;
      });
      dispatchReview({ type: "edit", detail: t(url ? "history.videoLinked" : "history.videoRemoved", { path: exercisePath }) });
    },
    [t],
  );

  const value: PlanEdit = useMemo(
    () => ({ fixture, plan, editable, review, dispatchReview, update, remove, append, videos, setVideo }),
    [fixture, plan, editable, review, update, remove, append, videos, setVideo],
  );

  const showDiet = dietPresent(plan);
  const nav: [string, string, number | null][] = [
    ["context", t("section.context"), null],
    ["glance", t("section.glance"), null],
    ["attention", t("section.attention"), attentionItems(plan).length],
    ["clinical", t("section.clinical"), null],
    ["goals", t("section.goals"), null],
    ["timeline", t("section.timeline"), null],
    ["exercises", t("section.exercises"), null],
    ["monitoring", t("section.monitoring"), null],
    ["medication", t("section.medication"), null],
    ["safety", t("section.safety"), null],
    ...(showDiet ? ([["diet", t("section.diet"), null]] as [string, string, null][]) : []),
    ["evidence", t("section.evidence"), null],
    ["media", t("section.media"), null],
    ["patient-preview", t("section.patientPreview"), null],
    ["review", t("section.review"), null],
    ["other", t("section.other"), null],
  ];

  return (
    <PlanEditContext.Provider value={value}>
      <div className="workstation" data-plan-language={fixture.language} data-review-status={review.status}>
        <nav className="section-nav" aria-label={t("plan.sectionsNav")}>
          <ol>
            {nav.map(([id, label, count]) => (
              <li key={id}>
                <a href={`#${id}`}>
                  {label}
                  {count ? <span className="nav-count">{count}</span> : null}
                </a>
              </li>
            ))}
          </ol>
        </nav>
        <div className="sections" data-testid="plan-sections">
          <ContextSection />
          <GlanceSection />
          <AttentionSection />
          <ClinicalSection />
          <GoalsSection />
          <TimelineSection />
          <ExercisesSection />
          <MonitoringSection />
          <MedicationSection />
          <SafetySection />
          {showDiet ? <DietSection /> : null}
          <EvidenceSection />
          <MediaSection />
          <PatientPreviewSection />
          <ReviewSection />
          <OtherFieldsSection result={plan} />
          <details className="rest job-record">
            <summary>{t("plan.jobRecord")}</summary>
            <Tree p="@poll" v={Object.fromEntries(Object.entries(fixture.poll).filter(([key]) => key !== "result")) as Json} />
          </details>
        </div>
      </div>
    </PlanEditContext.Provider>
  );
}
