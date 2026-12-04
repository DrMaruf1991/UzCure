import type { Json, JsonObject } from "../../fixtures";
import { FRONTEND, useI18n } from "../../i18n";
import { attentionItems } from "../../lib/attention";
import { Badge, Field, List, Rest, Section, Tree, V } from "../primitives";
import { EditableList } from "./EditableList";
import { asArray, asObject, asText, usePlan } from "./context";

/** The plan's language as an HTML lang value, so clinical text is announced in its own language. */
export function planLang(language: string): string {
  return language === "uz-cyrl" ? "uz-Cyrl" : language === "uz" ? "uz-Latn" : language;
}

export function VerdictBadge({ verdict }: { verdict: string }) {
  const { t } = useI18n();
  const copy = FRONTEND.verdict[verdict];
  const tone = verdict === "proceed" ? "ok" : verdict === "contraindicated" ? "danger" : "warn";
  return <Badge tone={tone}>{copy ? t(copy[0]) : verdict}</Badge>;
}

// ── Patient / plan context ──────────────────────────────────────────────────────────────────────

export function ContextSection() {
  const { t } = useI18n();
  const { plan, fixture } = usePlan();
  const meta = asObject(plan.plan_metadata);
  const lang = planLang(asText(plan.output_language));
  const shown = ["diagnosis_short", "patient_name", "patient_id", "start_date", "total_duration_weeks", "total_duration_days", "reward_day", "post_discharge_cap_weeks", "post_discharge_note"];
  return (
    <Section id="context" title={t("section.context")}>
      <div className="context-hero">
        <div>
          <div className="eyebrow">{t("context.diagnosis")}</div>
          <p className="hero-title" lang={lang}>
            <V p="plan_metadata.diagnosis_short" v={meta.diagnosis_short} />
          </p>
        </div>
        <div className="hero-badges">
          <VerdictBadge verdict={asText(plan.verdict)} />
          <Badge tone="info">{t(`language.plan.${fixture.language}`)}</Badge>
        </div>
      </div>
      <div className="field-grid">
        <Field label={t("context.patient")}>
          <span className="muted">{t("context.identityWithheld")}</span>{" "}
          <span className="sr-detail">
            <V p="plan_metadata.patient_name" v={meta.patient_name} /> · <V p="plan_metadata.patient_id" v={meta.patient_id} />
          </span>
        </Field>
        <Field label={t("context.planLanguage")}>
          <V p="output_language" v={plan.output_language} />
        </Field>
        <Field label={t("context.verdict")}>
          <V p="verdict" v={plan.verdict} />
        </Field>
        <Field label={t("context.decision")}>
          <V p="decision" v={plan.decision} />
        </Field>
        <Field label={t("context.durationWeeks")}>
          <V p="plan_metadata.total_duration_weeks" v={meta.total_duration_weeks} />
        </Field>
        <Field label={t("context.durationDays")}>
          <V p="plan_metadata.total_duration_days" v={meta.total_duration_days} />
        </Field>
        <Field label={t("context.startDate")}>
          <V p="plan_metadata.start_date" v={meta.start_date} />
        </Field>
        <Field label={t("context.rewardDay")}>
          <V p="plan_metadata.reward_day" v={meta.reward_day} />
        </Field>
        <Field label={t("context.postDischargeCap")}>
          <V p="plan_metadata.post_discharge_cap_weeks" v={meta.post_discharge_cap_weeks} />
        </Field>
        <Field label={t("context.postDischargeNote")} wide>
          <span lang={lang}>
            <V p="plan_metadata.post_discharge_note" v={meta.post_discharge_note} />
          </span>
        </Field>
        <Field label={t("context.abstention")} wide>
          <V p="abstention_reason" v={plan.abstention_reason} />
        </Field>
      </div>
      <Rest p="plan_metadata" v={meta} shown={shown} />
    </Section>
  );
}

// ── Plan at a glance (counts computed from the plan; no values of their own) ───────────────────

export function GlanceSection() {
  const { t } = useI18n();
  const { plan, fixture, videos } = usePlan();
  const phases = asArray(plan.phases);
  const exercises = phases.flatMap((phase, pi) => asArray(asObject(phase).exercises).map((exercise, ei) => ({ exercise: asObject(exercise), path: `phases.${pi}.exercises.${ei}` })));
  const unavailable = exercises.filter(({ exercise, path }) => exercise.media_state === "unavailable" && !videos[path]).length;
  const meta = asObject(plan.plan_metadata);
  const tiles: [string, string | number][] = [
    [t("glance.duration"), t("glance.weeks", { n: asText(meta.total_duration_weeks) || "—" })],
    [t("glance.phases"), phases.length],
    [t("glance.exercises"), exercises.length],
    [t("glance.goals"), asArray(plan.goals).length],
    [t("glance.attention"), attentionItems(plan).length],
    [t("glance.safetyAlerts"), asArray(plan.safety_alerts).length],
    [t("glance.medications"), asArray(plan.medication_schedule).length],
    [t("glance.citedEvidence"), fixture.evidence_pack.cited_pmids.length],
    [t("glance.videosMissing"), unavailable],
  ];
  return (
    <Section id="glance" title={t("section.glance")}>
      <div className="tiles">
        {tiles.map(([label, value]) => (
          <div className="tile" key={label}>
            <div className="tile-value">{value}</div>
            <div className="tile-label">{label}</div>
          </div>
        ))}
      </div>
    </Section>
  );
}

// ── Doctor attention ────────────────────────────────────────────────────────────────────────────

function Acknowledge({ id }: { id: string }) {
  const { t } = useI18n();
  const { review, dispatchReview, editable } = usePlan();
  const checked = review.acknowledged.includes(id);
  return (
    <label className={`ack${checked ? " ack-on" : ""}`}>
      <input type="checkbox" checked={checked} disabled={!editable} onChange={(event) => dispatchReview({ type: "acknowledge", id, value: event.target.checked })} />
      {t("attention.acknowledge")}
    </label>
  );
}

export function AttentionSection() {
  const { t, has } = useI18n();
  const { plan } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const items = attentionItems(plan);
  const findings = asArray(plan.findings);
  const reasons = asArray(plan.escalation_reasons);
  const artifact = asObject(asObject(plan.__meta).artifact);
  const timeline = asObject(artifact.timeline);
  const review = asObject(artifact.safety_review);
  return (
    <Section
      id="attention"
      title={t("section.attention")}
      count={items.length}
      intro={t("attention.intro")}
    >
      <div className="field-grid">
        <Field label={t("attention.escalationLevel")}>
          <Badge tone={plan.escalation_level === "routine" ? "neutral" : "danger"}>
            <V p="escalation_level" v={plan.escalation_level} />
          </Badge>
        </Field>
        <Field label={t("attention.requiresDoctorReview")}>
          <V p="requires_doctor_review" v={plan.requires_doctor_review} />
        </Field>
        <Field label={t("attention.isActionable")}>
          <V p="is_actionable" v={plan.is_actionable} />
        </Field>
        <Field label={t("attention.verificationFindingsReview")}>
          <V p="__meta.artifact.requires_verification_findings_review" v={artifact.requires_verification_findings_review} />
        </Field>
      </div>

      <h3 className="sub">{t("attention.escalationReasons")}</h3>
      {reasons.length === 0 ? (
        <p className="muted">
          <V p="escalation_reasons" v={[]} />
        </p>
      ) : (
        <ul className="cards">
          {reasons.map((reason, index) => {
            const code = asText(asObject(reason).code);
            const copy = FRONTEND.escalation[code];
            const id = items.find((item) => item.path === `escalation_reasons.${index}`)?.id ?? "";
            return (
              <li className="card card-danger" key={index}>
                <div className="card-head">
                  <strong>{copy ? t(copy[0], { n: asText(asObject(reason).count), verdict: asText(asObject(reason).verdict) }) : code}</strong>
                  <Acknowledge id={id} />
                </div>
                <Tree p={`escalation_reasons.${index}`} v={reason} />
              </li>
            );
          })}
        </ul>
      )}

      <h3 className="sub">{t("attention.findings")}</h3>
      {findings.length === 0 ? (
        <p className="muted">
          <V p="findings" v={[]} />
        </p>
      ) : (
        <ul className="cards">
          {findings.map((finding, index) => {
            const row = asObject(finding);
            const key = asText(row.message_key) || `finding.${asText(row.code)}`;
            const id = items.find((item) => item.path === `findings.${index}`)?.id ?? "";
            const p = `findings.${index}`;
            return (
              <li className="card card-attention" key={index}>
                <div className="card-head">
                  <strong>{has(key) ? t(key) : t("finding.generic")}</strong>
                  <Acknowledge id={id} />
                </div>
                <div className="field-grid">
                  <Field label={t("findingField.detail")} wide>
                    <span lang={planLang(asText(row.detail_language) || asText(plan.output_language))}>
                      <V p={`${p}.detail`} v={row.detail} />
                    </span>
                  </Field>
                  <Field label={t("findingField.subject")}>
                    <span lang={lang}>
                      <V p={`${p}.subject`} v={row.subject} />
                    </span>{" "}
                    <Badge>
                      <V p={`${p}.subject_source`} v={row.subject_source} />
                    </Badge>
                  </Field>
                  <Field label={t("findingField.code")}>
                    <code>
                      <V p={`${p}.code`} v={row.code} />
                    </code>
                  </Field>
                  <Field label={t("findingField.path")}>
                    <code>
                      <V p={`${p}.claim_path`} v={row.claim_path} />
                    </code>
                  </Field>
                  <Field label={t("findingField.messageKey")}>
                    <code>
                      <V p={`${p}.message_key`} v={row.message_key} />
                    </code>
                  </Field>
                  <Field label={t("findingField.id")}>
                    <code>
                      <V p={`${p}.finding_id`} v={row.finding_id} />
                    </code>
                  </Field>
                  {"detail_language" in row ? (
                    <Field label={t("findingField.detailLanguage")}>
                      <V p={`${p}.detail_language`} v={row.detail_language} />
                    </Field>
                  ) : null}
                </div>
                <Rest p={p} v={row} shown={["finding_id", "code", "claim_path", "message_key", "detail", "subject", "subject_source", "detail_language"]} />
              </li>
            );
          })}
        </ul>
      )}

      {timeline.state === "AWAITING_DOCTOR" ? (
        <div className="card card-attention">
          <div className="card-head">
            <strong>{t("attention.timelineAwaiting")}</strong>
            <Acknowledge id="timeline" />
          </div>
          <p className="muted">{t("attention.timelineSeeTimeline")}</p>
        </div>
      ) : null}
      {review.activation_review_required === true ? (
        <div className="card card-danger">
          <div className="card-head">
            <strong>{t("attention.acuteReview")}</strong>
            <Acknowledge id="acute_review" />
          </div>
          <p className="muted">{t("attention.acuteSeeSafety")}</p>
        </div>
      ) : null}
      {(["safety_awaiting_doctor", "doctor_review_proposals", "exercise_drafts"] as const).map((key) => {
        const records = asObject(artifact[key]);
        const kind = key === "safety_awaiting_doctor" ? "safety_awaiting" : key === "doctor_review_proposals" ? "proposal" : "exercise_draft";
        return (
          <div key={key} className="review-records">
            <h3 className="sub">{t(`attention.records.${key}`)}</h3>
            {Object.keys(records).length === 0 ? (
              <p className="muted">
                <V p={`__meta.artifact.${key}`} v={{}} />
              </p>
            ) : (
              Object.keys(records).map((path) => (
                <div className="card card-attention" key={path}>
                  <div className="card-head">
                    <code>{path}</code>
                    <Acknowledge id={`${kind}:${path}`} />
                  </div>
                  <Tree p={`__meta.artifact.${key}.${path}`} v={records[path]} />
                </div>
              ))
            )}
          </div>
        );
      })}
    </Section>
  );
}

// ── Clinical context ────────────────────────────────────────────────────────────────────────────

function factCode(fact: JsonObject): string {
  const category = asText(fact.category);
  return category === "source_excerpt" ? asText(asObject(fact.assessment_annotations).category) : category;
}

export function ClinicalSection() {
  const { t } = useI18n();
  const { plan } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const facts = asArray(plan.case_facts).map((fact, index) => ({ fact: asObject(fact), index }));
  // `identifier` facts never reach the plan (engine rule); never rendered here either.
  const visible = facts.filter(({ fact }) => factCode(fact) !== "identifier");
  const order = Object.keys(FRONTEND.factCategory);
  const groups = [...new Set(visible.map(({ fact }) => factCode(fact)))].sort((a, b) => {
    const ia = order.indexOf(a);
    const ib = order.indexOf(b);
    return (ia < 0 ? 999 : ia) - (ib < 0 ? 999 : ib);
  });
  const safety = asObject(asObject(plan.__meta).safety);
  const artifact = asObject(asObject(plan.__meta).artifact);
  return (
    <Section id="clinical" title={t("section.clinical")} count={visible.length} intro={t("clinical.intro")}>
      {groups.length === 0 ? (
        <p className="muted">
          <V p="case_facts" v={[]} />
        </p>
      ) : null}
      <div className="fact-groups">
        {groups.map((code) => {
          const label = FRONTEND.factCategory[code];
          return (
            <div className="fact-group" key={code}>
              <h3 className="sub">
                {label ? t(label[0]) : t(FRONTEND.otherFacts[0])} <Badge tone="info">{t("clinical.ipsCode", { code: code || "—" })}</Badge>
              </h3>
              <ul className="facts">
                {visible
                  .filter(({ fact }) => factCode(fact) === code)
                  .map(({ fact, index }) => {
                    const p = `case_facts.${index}`;
                    const ann = asObject(fact.assessment_annotations);
                    return (
                      <li className="fact" key={index}>
                        <blockquote lang={lang}>
                          <V p={`${p}.source_quote`} v={fact.source_quote} />
                        </blockquote>
                        <div className="fact-meta">
                          <Badge tone="neutral" title={t("clinical.authority")}>
                            <V p={`${p}.annotation_authority`} v={fact.annotation_authority} />
                          </Badge>
                          <span className="meta-pair">
                            {t("clinical.category")}: <V p={`${p}.category`} v={fact.category} />
                          </span>
                          {(["presence", "temporality", "certainty", "laterality"] as const).map((key) => (
                            <span className="meta-pair" key={key}>
                              {t(`clinical.${key}`)}: <V p={`${p}.${key}`} v={fact[key]} />
                              {key in ann ? (
                                <>
                                  {" "}
                                  <span className="muted">({t("clinical.assessmentReading")}: <V p={`${p}.assessment_annotations.${key}`} v={ann[key]} />)</span>
                                </>
                              ) : null}
                            </span>
                          ))}
                          <span className="meta-pair">
                            {t("clinical.assessedCategory")}: <V p={`${p}.assessment_annotations.category`} v={ann.category} />
                          </span>
                        </div>
                        <Rest p={`${p}.assessment_annotations`} v={ann} shown={["category", "presence", "temporality", "certainty", "laterality"]} />
                        <Rest p={p} v={fact} shown={["category", "source_quote", "presence", "temporality", "certainty", "laterality", "annotation_authority", "assessment_annotations"]} />
                      </li>
                    );
                  })}
              </ul>
            </div>
          );
        })}
      </div>

      <h3 className="sub">{t("clinical.uncertainty")}</h3>
      <div lang={lang}>
        <List p="uncertainty" v={plan.uncertainty} />
      </div>
      <h3 className="sub">{t("clinical.disclosedAbsences")}</h3>
      <div lang={lang}>
        <List p="__meta.safety.disclosed_absences" v={safety.disclosed_absences} />
      </div>
      <h3 className="sub">{t("clinical.omittedSections")}</h3>
      {asArray(plan.omitted_sections).length === 0 ? (
        <V p="omitted_sections" v={[]} />
      ) : (
        <ul className="cards">
          {asArray(plan.omitted_sections).map((row, index) => {
            const item = asObject(row);
            const p = `omitted_sections.${index}`;
            return (
              <li className="card" key={index} lang={lang}>
                <strong>
                  <V p={`${p}.section`} v={item.section} />
                </strong>
                <p>
                  <V p={`${p}.reason`} v={item.reason} />
                </p>
                <div className="chips">
                  <List p={`${p}.section_keys`} v={item.section_keys} />
                </div>
                <Rest p={p} v={item} shown={["section", "reason", "section_keys"]} />
              </li>
            );
          })}
        </ul>
      )}
      <h3 className="sub">{t("clinical.untranslatedTerms")}</h3>
      <Tree p="untranslated_terms" v={plan.untranslated_terms} />
      <h3 className="sub">{t("clinical.gapDisclosures")}</h3>
      <Tree p="__meta.safety.clinical_gap_disclosures" v={safety.clinical_gap_disclosures} />
      <details className="rest">
        <summary>{t("clinical.disclosureProvenance", { n: asArray(safety.disclosure_provenance).length })}</summary>
        <div lang={lang}>
          <Tree p="__meta.safety.disclosure_provenance" v={safety.disclosure_provenance} />
        </div>
      </details>
      <details className="rest">
        <summary>{t("clinical.artifactDisclosureProvenance", { n: asArray(artifact.disclosure_provenance).length })}</summary>
        <div lang={lang}>
          <Tree p="__meta.artifact.disclosure_provenance" v={artifact.disclosure_provenance} />
        </div>
      </details>
    </Section>
  );
}

// ── Goals ───────────────────────────────────────────────────────────────────────────────────────

export function GoalsSection() {
  const { t } = useI18n();
  const { plan } = usePlan();
  const lang = planLang(asText(plan.output_language));
  return (
    <Section id="goals" title={t("section.goals")} count={asArray(plan.goals).length}>
      <EditableList
        arrayPath="goals"
        itemNoun={t("noun.goal")}
        numericKeys={["phase_number"]}
        longKeys={["text", "measure"]}
        templateKeys={["text", "kind", "measure", "phase_number"]}
        render={(item, p) => {
          const goal = asObject(item);
          return (
            <div lang={lang}>
              <div className="item-title">
                <Badge tone="info">
                  <V p={`${p}.kind`} v={goal.kind} />
                </Badge>{" "}
                <V p={`${p}.text`} v={goal.text} />
              </div>
              <div className="field-grid">
                <Field label={t("goal.measure")} wide>
                  <V p={`${p}.measure`} v={goal.measure} />
                </Field>
                <Field label={t("goal.phase")}>
                  <V p={`${p}.phase_number`} v={goal.phase_number} />
                </Field>
              </div>
              <Rest p={p} v={goal} shown={["kind", "text", "measure", "phase_number"]} />
            </div>
          );
        }}
      />
    </Section>
  );
}

// ── Phase timeline ──────────────────────────────────────────────────────────────────────────────

const PHASE_FIELDS = ["phase_number", "phase_name", "duration", "duration_days", "goal", "entry_criteria", "progression_criteria", "regression_criteria"] as const;

export function TimelineSection() {
  const { t } = useI18n();
  const { plan } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const timeline = asObject(asObject(asObject(plan.__meta).artifact).timeline);
  return (
    <Section id="timeline" title={t("section.timeline")} count={asArray(plan.phases).length}>
      {timeline.state === "AWAITING_DOCTOR" ? (
        <div className="notice notice-attention">
          <strong>{t("timeline.awaitingDoctor")}</strong> {t("timeline.awaitingDoctorDetail")}
        </div>
      ) : null}
      <EditableList
        arrayPath="phases"
        itemNoun={t("noun.phase")}
        numericKeys={["phase_number", "duration_days"]}
        longKeys={["goal", "entry_criteria", "progression_criteria", "regression_criteria"]}
        ordered
        render={(item, p) => {
          const phase = asObject(item);
          return (
            <div className="phase" lang={lang}>
              <div className="item-title">
                <span className="phase-no">
                  <V p={`${p}.phase_number`} v={phase.phase_number} />
                </span>
                <V p={`${p}.phase_name`} v={phase.phase_name} />
              </div>
              <div className="field-grid">
                <Field label={t("phase.duration")}>
                  <V p={`${p}.duration`} v={phase.duration} />
                </Field>
                <Field label={t("phase.durationDays")}>
                  <V p={`${p}.duration_days`} v={phase.duration_days} />
                </Field>
                <Field label={t("phase.exerciseCount")}>{asArray(phase.exercises).length}</Field>
                <Field label={t("phase.goal")} wide>
                  <V p={`${p}.goal`} v={phase.goal} />
                </Field>
                <Field label={t("phase.entry")} wide>
                  <V p={`${p}.entry_criteria`} v={phase.entry_criteria} />
                </Field>
                <Field label={t("phase.progression")} wide>
                  <V p={`${p}.progression_criteria`} v={phase.progression_criteria} />
                </Field>
                <Field label={t("phase.regression")} wide>
                  <V p={`${p}.regression_criteria`} v={phase.regression_criteria} />
                </Field>
              </div>
              <Rest p={p} v={phase} shown={[...PHASE_FIELDS, "exercises"]} />
            </div>
          );
        }}
      />
      <details className="rest" open={timeline.state === "AWAITING_DOCTOR"}>
        <summary>{t("timeline.derivation")}</summary>
        <Tree p="__meta.artifact.timeline" v={timeline as Json} />
      </details>
    </Section>
  );
}
