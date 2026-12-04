import type { Json, JsonObject } from "../../fixtures";
import { useI18n } from "../../i18n";
import { mediaStateOf, type MediaState } from "../../lib/media";
import { Badge, Field, List, Rest, Section, Tree, V, fieldLabel } from "../primitives";
import { AddVideo } from "./AddVideo";
import { EditableList } from "./EditableList";
import { planLang } from "./SectionsClinical";
import { asArray, asObject, asText, usePlan } from "./context";

const DOSE_SHORT = ["sets", "reps", "duration_minutes", "hold_seconds", "rest_seconds", "days_per_week", "stop_if_pain_exceeds"] as const;
const DOSE_TEXT = ["frequency", "intensity", "progression", "regression"] as const;
const DOSE_FIELDS = [...DOSE_SHORT, ...DOSE_TEXT] as const;
const NUMERIC_EXERCISE_KEYS = ["sets", "reps", "duration_minutes", "hold_seconds", "rest_seconds", "days_per_week", "stop_if_pain_exceeds"];
const TEXT_FIELDS = ["instructions", "notes", "monitoring", "contraindications", "precautions"] as const;
const DETAIL_FIELDS = ["laterality", "assistance_level", "weight_bearing", "evidence_source", "evidence_level", "has_video", "video_url", "media_state", "origin"] as const;

const MEDIA_TONE: Record<MediaState, "ok" | "neutral" | "warn" | "local" | "danger"> = {
  INTERNAL_VIDEO_AVAILABLE: "ok",
  VIDEO_NOT_REQUIRED: "neutral",
  USEFUL_VIDEO_UNAVAILABLE: "warn",
  DOCTOR_LINKED_VIDEO: "local",
  UNKNOWN: "danger",
};

export function MediaBadge({ state }: { state: MediaState }) {
  const { t } = useI18n();
  return (
    <Badge tone={MEDIA_TONE[state]} title={state}>
      {t(`media.state.${state}`)}
    </Badge>
  );
}

function provenanceFor(plan: JsonObject, phaseNumber: Json | undefined, index: number): { entry: JsonObject; at: number } | null {
  const rows = asArray(asObject(plan.__meta).exercise_provenance);
  const at = rows.findIndex((row) => asObject(row).phase_number === phaseNumber && asObject(row).index === index);
  return at < 0 ? null : { entry: asObject(rows[at]), at };
}

function ExerciseCard({ item, p, phase, index }: { item: Json; p: string; phase: JsonObject; index: number }) {
  const { t, has } = useI18n();
  const { plan, videos } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const exercise = asObject(item);
  const applicability = asObject(exercise.dose_applicability);
  const media = mediaStateOf(exercise.media_state, Boolean(videos[p]));
  const provenance = provenanceFor(plan, phase.phase_number, index);
  const origin = asText(exercise.origin);
  const textKeys: readonly string[] = DOSE_TEXT;
  const doseKeys = [...new Set([...DOSE_SHORT, ...Object.keys(applicability).filter((key) => !textKeys.includes(key))])];
  const applicabilityOf = (key: string) => {
    const state = asObject(applicability[key]);
    return key in applicability ? (
      <div className="dose-state">
        <V p={`${p}.dose_applicability.${key}.state`} v={state.state} />
        {"reason" in state ? (
          <>
            {" · "}
            <V p={`${p}.dose_applicability.${key}.reason`} v={state.reason} />
          </>
        ) : null}
        <Rest p={`${p}.dose_applicability.${key}`} v={state} shown={["state", "reason"]} />
      </div>
    ) : null;
  };
  return (
    <article className="exercise" lang={lang} aria-label={asText(exercise.name)}>
      <header className="exercise-head">
        <h4>
          <V p={`${p}.name`} v={exercise.name} />
        </h4>
        <div className="chips">
          <Badge tone={origin === "registry" ? "info" : "warn"}>{t(origin === "registry" ? "exercise.originRegistry" : "exercise.originAuthored")}</Badge>
          <MediaBadge state={media} />
        </div>
      </header>
      <div className="dose-grid">
        {doseKeys.map((key) => (
          <div className="dose" key={key}>
            <div className="dose-label">{fieldLabel(t, has, key)}</div>
            <div className="dose-value">{key in exercise ? <V p={`${p}.${key}`} v={exercise[key]} /> : <span className="muted">—</span>}</div>
            {applicabilityOf(key)}
          </div>
        ))}
      </div>
      <dl className="dose-text">
        {DOSE_TEXT.map((key) => (
          <div key={key}>
            <dt>{fieldLabel(t, has, key)}</dt>
            <dd>
              {key in exercise ? <V p={`${p}.${key}`} v={exercise[key]} /> : <span className="muted">—</span>}
              {applicabilityOf(key)}
            </dd>
          </div>
        ))}
      </dl>
      <div className="field-grid">
        {TEXT_FIELDS.map((key) => (
          <Field key={key} label={t(`field.${key}`)} wide>
            <V p={`${p}.${key}`} v={exercise[key]} />
          </Field>
        ))}
        {DETAIL_FIELDS.map((key) => (
          <Field key={key} label={t(`field.${key}`)}>
            <V p={`${p}.${key}`} v={exercise[key]} />
          </Field>
        ))}
        <Field label={t("field.evidence_pmids")}>
          <List p={`${p}.evidence_pmids`} v={exercise.evidence_pmids} />
        </Field>
      </div>
      {provenance ? (
        <div className="provenance">
          <div className="field-label">{t("exercise.provenance")}</div>
          <Tree p={`__meta.exercise_provenance.${provenance.at}`} v={provenance.entry} />
        </div>
      ) : null}
      <Rest p={p} v={exercise} shown={[...DOSE_FIELDS, ...TEXT_FIELDS, ...DETAIL_FIELDS, "name", "dose_applicability", "evidence_pmids"]} />
      {media === "USEFUL_VIDEO_UNAVAILABLE" || media === "DOCTOR_LINKED_VIDEO" ? <AddVideo exercisePath={p} exerciseName={asText(exercise.name)} /> : null}
    </article>
  );
}

export function ExercisesSection() {
  const { t } = useI18n();
  const { plan } = usePlan();
  const phases = asArray(plan.phases);
  const count = phases.reduce<number>((n, phase) => n + asArray(asObject(phase).exercises).length, 0);
  const provenance = asArray(asObject(plan.__meta).exercise_provenance);
  const unmatched = provenance
    .map((row, at) => ({ row: asObject(row), at }))
    .filter(({ row }) => {
      const phase = phases.find((ph) => asObject(ph).phase_number === row.phase_number);
      const index = typeof row.index === "number" ? row.index : -1;
      return !phase || index < 0 || index >= asArray(asObject(phase).exercises).length;
    });
  return (
    <Section id="exercises" title={t("section.exercises")} count={count} intro={t("exercise.intro")}>
      {phases.map((phase, pi) => {
        const ph = asObject(phase);
        return (
          <div className="phase-exercises" key={pi}>
            <h3 className="sub">{t("exercise.phaseHeading", { n: asText(ph.phase_number) || String(pi + 1), name: asText(ph.phase_name) })}</h3>
            <EditableList
              arrayPath={`phases.${pi}.exercises`}
              itemNoun={t("noun.exercise")}
              numericKeys={NUMERIC_EXERCISE_KEYS}
              longKeys={["instructions", "notes", "monitoring", "contraindications", "precautions", "progression", "regression"]}
              render={(item, p, index) => <ExerciseCard item={item} p={p} phase={ph} index={index} />}
            />
          </div>
        );
      })}
      {unmatched.length > 0 ? (
        <details className="rest">
          <summary>{t("exercise.unmatchedProvenance", { n: unmatched.length })}</summary>
          {unmatched.map(({ row, at }) => (
            <Tree key={at} p={`__meta.exercise_provenance.${at}`} v={row} />
          ))}
        </details>
      ) : null}
    </Section>
  );
}

// ── Monitoring ──────────────────────────────────────────────────────────────────────────────────

export function MonitoringSection() {
  const { t } = useI18n();
  const { plan } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const perExercise = asArray(plan.phases).flatMap((phase) =>
    asArray(asObject(phase).exercises).map((exercise) => ({ name: asText(asObject(exercise).name), monitoring: asText(asObject(exercise).monitoring) })),
  );
  return (
    <Section id="monitoring" title={t("section.monitoring")} count={asArray(plan.reassessment).length} intro={t("monitoring.intro")}>
      <div lang={lang}>
        <EditableList arrayPath="reassessment" itemNoun={t("noun.reassessment")} strings render={(item, p) => <V p={p} v={item} />} />
      </div>
      <h3 className="sub">{t("monitoring.perExercise")}</h3>
      <ul className="plain" lang={lang}>
        {perExercise.map((row, index) => (
          <li key={index}>
            <strong>{row.name}</strong>: {row.monitoring || <span className="muted">{t("value.emptyText")}</span>}
          </li>
        ))}
      </ul>
    </Section>
  );
}

// ── Medication considerations ───────────────────────────────────────────────────────────────────

export function MedicationSection() {
  const { t } = useI18n();
  const { plan, fixture } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const shownToPatient = fixture.patient_preview.medications_shown_to_patient;
  return (
    <Section id="medication" title={t("section.medication")} count={asArray(plan.medication_schedule).length} intro={shownToPatient === false ? t("medication.notShownToPatient") : undefined}>
      <h3 className="sub">{t("medication.schedule")}</h3>
      <EditableList
        arrayPath="medication_schedule"
        itemNoun={t("noun.medication")}
        longKeys={["notes", "instructions"]}
        templateKeys={["medication", "dose", "frequency", "time", "duration", "instructions", "notes", "dose_times", "evidence_pmids"]}
        render={(item, p) => {
          const med = asObject(item);
          return (
            <div lang={lang}>
              <div className="item-title">
                <V p={`${p}.medication`} v={med.medication} />
              </div>
              <div className="field-grid">
                {(["dose", "frequency", "time", "duration"] as const).map((key) => (
                  <Field key={key} label={t(`field.${key}`)}>
                    <V p={`${p}.${key}`} v={med[key]} />
                  </Field>
                ))}
                <Field label={t("field.dose_times")}>
                  <List p={`${p}.dose_times`} v={med.dose_times} />
                </Field>
                <Field label={t("field.instructions")} wide>
                  <V p={`${p}.instructions`} v={med.instructions} />
                </Field>
                <Field label={t("field.notes")} wide>
                  <V p={`${p}.notes`} v={med.notes} />
                </Field>
                <Field label={t("field.evidence_pmids")}>
                  <List p={`${p}.evidence_pmids`} v={med.evidence_pmids} />
                </Field>
              </div>
              <Rest p={p} v={med} shown={["medication", "dose", "frequency", "time", "duration", "dose_times", "instructions", "notes", "evidence_pmids"]} />
            </div>
          );
        }}
      />
      <h3 className="sub">{t("medication.interactions")}</h3>
      <EditableList
        arrayPath="drug_interactions"
        itemNoun={t("noun.interaction")}
        longKeys={["description"]}
        templateKeys={["title", "description", "severity"]}
        render={(item, p) => (
          <div lang={lang}>
            <Tree p={p} v={item} />
          </div>
        )}
      />
    </Section>
  );
}

// ── Safety ──────────────────────────────────────────────────────────────────────────────────────

export function SafetySection() {
  const { t } = useI18n();
  const { plan } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const review = asObject(asObject(asObject(plan.__meta).artifact).safety_review);
  const p = "__meta.artifact.safety_review";
  return (
    <Section id="safety" title={t("section.safety")} count={asArray(plan.safety_alerts).length}>
      <div className={`notice ${review.activation_review_required === true ? "notice-danger" : "notice-info"}`}>
        <div className="field-grid">
          <Field label={t("safety.reviewState")}>
            <V p={`${p}.state`} v={review.state} />
          </Field>
          <Field label={t("safety.acuteStatus")}>
            <V p={`${p}.current_acute_status`} v={review.current_acute_status} />
          </Field>
          <Field label={t("safety.activationReview")}>
            <V p={`${p}.activation_review_required`} v={review.activation_review_required} />
          </Field>
          <Field label={t("safety.reason")} wide>
            <span lang={lang}>
              <V p={`${p}.reason`} v={review.reason} />
            </span>
          </Field>
        </div>
        <Rest p={p} v={review} shown={["state", "current_acute_status", "activation_review_required", "reason"]} />
      </div>
      <h3 className="sub">{t("safety.alerts")}</h3>
      <EditableList
        arrayPath="safety_alerts"
        itemNoun={t("noun.safetyAlert")}
        longKeys={["detail"]}
        templateKeys={["alert", "detail"]}
        render={(item, ip) => {
          const alert = asObject(item);
          return (
            <div lang={lang}>
              <div className="item-title">
                <V p={`${ip}.alert`} v={alert.alert} />
              </div>
              <p>
                <V p={`${ip}.detail`} v={alert.detail} />
              </p>
              <Rest p={ip} v={alert} shown={["alert", "detail"]} />
            </div>
          );
        }}
      />
    </Section>
  );
}

// ── Diet / nutrition: only when the plan carries any ────────────────────────────────────────────

export function dietPresent(plan: JsonObject): boolean {
  return Object.values(asObject(plan.diet_plan)).some((value) => (Array.isArray(value) ? value.length > 0 : Boolean(value)));
}

export function DietSection() {
  const { t } = useI18n();
  const { plan } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const diet = asObject(plan.diet_plan);
  return (
    <Section id="diet" title={t("section.diet")}>
      {Object.keys(diet).map((key) => (
        <div key={key} lang={lang}>
          <h3 className="sub">{t(`diet.${key}`)}</h3>
          {Array.isArray(diet[key]) ? (
            <EditableList arrayPath={`diet_plan.${key}`} itemNoun={t("noun.dietItem")} strings render={(item, p) => <V p={p} v={item} />} />
          ) : (
            <Tree p={`diet_plan.${key}`} v={diet[key]} />
          )}
        </div>
      ))}
    </Section>
  );
}
