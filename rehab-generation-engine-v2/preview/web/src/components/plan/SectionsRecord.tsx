import { useState } from "react";
import type { EvidenceArticle, Json, JsonObject } from "../../fixtures";
import { useI18n } from "../../i18n";
import { attentionItems } from "../../lib/attention";
import { ARTIFACT_KEYS_SHOWN_ELSEWHERE, SAFETY_KEYS_SHOWN_ELSEWHERE, otherLeaves } from "../../lib/coverage";
import { mediaStateOf, MEDIA_STATE } from "../../lib/media";
import { canApprove, canEdit, missingAcknowledgements } from "../../lib/review";
import { Badge, Field, List, Rest, Section, Tree, V } from "../primitives";
import { planLang } from "./SectionsClinical";
import { MediaBadge } from "./SectionsPlan";
import { asArray, asObject, asText, usePlan } from "./context";

// ── Evidence ────────────────────────────────────────────────────────────────────────────────────

function Pmid({ pmid, articles }: { pmid: string; articles: Map<string, EvidenceArticle> }) {
  const { t } = useI18n();
  const article = articles.get(pmid);
  return (
    <span className="pmid">
      <code>{t("evidence.pmid", { id: pmid })}</code>
      {article?.title ? <span className="pmid-title"> — {article.title}</span> : <span className="muted"> — {t("evidence.noTitle")}</span>}
    </span>
  );
}

export function EvidenceSection() {
  const { t } = useI18n();
  const { plan, fixture } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const articles = new Map(fixture.evidence_pack.articles.map((article) => [article.pmid, article]));
  const claims = asArray(plan.claim_provenance);
  const safety = asObject(asObject(plan.__meta).safety);
  const counters = [
    "evidence_retrievals",
    "evidence_ncbi_http_requests",
    "evidence_ncbi_http_retries",
    "evidence_ncbi_http_429s",
    "evidence_ncbi_http_accounting_complete",
    "evidence_ncbi_http_accounting_scope",
  ];
  return (
    <Section id="evidence" title={t("section.evidence")} count={fixture.evidence_pack.cited_pmids.length} intro={t("evidence.intro")}>
      <h3 className="sub">{t("evidence.articles")}</h3>
      <ul className="articles">
        {fixture.evidence_pack.articles.map((article) => (
          <li key={article.pmid} className={article.cited_by_plan ? "article cited" : "article"}>
            <div className="article-title">{article.title}</div>
            <div className="article-meta">
              <a href={article.url ?? undefined} target="_blank" rel="noreferrer noopener">
                {t("evidence.pmid", { id: article.pmid })}
              </a>
              {article.year ? <span>· {article.year}</span> : null}
              {article.cited_by_plan ? <Badge tone="ok">{t("evidence.cited")}</Badge> : <Badge>{t("evidence.retrievedNotCited")}</Badge>}
              {article.is_guideline ? <Badge tone="info">{t("evidence.guideline")}</Badge> : null}
              {article.is_systematic_review ? <Badge tone="info">{t("evidence.systematicReview")}</Badge> : null}
              {article.is_meta_analysis ? <Badge tone="info">{t("evidence.metaAnalysis")}</Badge> : null}
              {article.is_rct ? <Badge tone="info">{t("evidence.rct")}</Badge> : null}
              {article.retraction_status ? <span className="muted">· {t("evidence.retraction")}: {article.retraction_status}</span> : null}
            </div>
          </li>
        ))}
      </ul>
      <h3 className="sub">{t("evidence.claims")}</h3>
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>
              <th scope="col">{t("evidence.col.claim")}</th>
              <th scope="col">{t("evidence.col.grounding")}</th>
              <th scope="col">{t("evidence.col.sources")}</th>
              <th scope="col">{t("evidence.col.status")}</th>
            </tr>
          </thead>
          <tbody>
            {claims.length === 0 ? (
              <tr>
                <td colSpan={4}>
                  <V p="claim_provenance" v={[]} />
                </td>
              </tr>
            ) : (
              claims.map((row, index) => {
                const claim = asObject(row);
                const p = `claim_provenance.${index}`;
                const pmids = asArray(claim.evidence_pmids).map(String);
                return (
                  <tr key={index}>
                    <td lang={lang}>
                      <code className="path">
                        <V p={`${p}.claim_path`} v={claim.claim_path} />
                      </code>
                      <div className="claim-text">
                        <V p={`${p}.claim_text`} v={claim.claim_text} />
                      </div>
                    </td>
                    <td>
                      <V p={`${p}.grounding_source`} v={claim.grounding_source} />
                    </td>
                    <td>
                      <List p={`${p}.evidence_pmids`} v={claim.evidence_pmids} />
                      {pmids.map((pmid) => (
                        <div key={pmid}>
                          <Pmid pmid={pmid} articles={articles} />
                        </div>
                      ))}
                    </td>
                    <td>
                      <div>
                        {t("evidence.applicability")}: <V p={`${p}.applicability`} v={claim.applicability} />
                      </div>
                      <div>
                        {t("evidence.conflict")}: <V p={`${p}.conflict_status`} v={claim.conflict_status} />
                      </div>
                      <div>
                        {t("evidence.freshness")}: <V p={`${p}.freshness_status`} v={claim.freshness_status} />
                      </div>
                      <Rest p={p} v={claim} shown={["claim_path", "claim_text", "grounding_source", "evidence_pmids", "applicability", "conflict_status", "freshness_status"]} />
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
      <h3 className="sub">{t("evidence.needs")}</h3>
      <div lang={lang}>
        <Tree p="__meta.safety.evidence_need_routing" v={safety.evidence_need_routing} />
      </div>
      <div className="field-grid">
        {counters.map((key) => (
          <Field key={key} label={t(`evidence.counter.${key}`)}>
            <V p={`__meta.safety.${key}`} v={safety[key]} />
          </Field>
        ))}
      </div>
      <details className="rest">
        <summary>{t("evidence.queryAudit", { n: asArray(safety.evidence_query_audit).length })}</summary>
        <Tree p="__meta.safety.evidence_query_audit" v={safety.evidence_query_audit} />
      </details>
    </Section>
  );
}

// ── Media ───────────────────────────────────────────────────────────────────────────────────────

export function MediaSection() {
  const { t } = useI18n();
  const { plan, videos } = usePlan();
  const bindings = asArray(asObject(asObject(plan.__meta).safety).media_bindings);
  const nameAt = (path: string) => {
    const [, pi, , ei] = path.split(".");
    return asText(asObject(asArray(asObject(asArray(plan.phases)[Number(pi)]).exercises)[Number(ei)]).name);
  };
  return (
    <Section id="media" title={t("section.media")} count={bindings.length} intro={t("media.intro")}>
      <ul className="cards">
        {bindings.length === 0 ? <V p="__meta.safety.media_bindings" v={[]} /> : null}
        {bindings.map((row, index) => {
          const binding = asObject(row);
          const p = `__meta.safety.media_bindings.${index}`;
          const path = asText(binding.claim_path);
          const exercise = asObject(asArray(asObject(asArray(plan.phases)[Number(path.split(".")[1])]).exercises)[Number(path.split(".")[3])]);
          const state = mediaStateOf(exercise.media_state, Boolean(videos[path]));
          return (
            <li className="card" key={index}>
              <div className="card-head">
                <strong lang={planLang(asText(plan.output_language))}>{nameAt(path)}</strong>
                <MediaBadge state={state} />
              </div>
              <div className="field-grid">
                <Field label={t("media.claimPath")}>
                  <code>
                    <V p={`${p}.claim_path`} v={binding.claim_path} />
                  </code>
                </Field>
                <Field label={t("media.registryId")}>
                  <code>
                    <V p={`${p}.registry_id`} v={binding.registry_id} />
                  </code>
                </Field>
                <Field label={t("media.registryVersion")}>
                  <V p={`${p}.registry_version`} v={binding.registry_version} />
                </Field>
                <Field label={t("media.ledgerState")}>
                  <code>
                    <V p={`${p}.media_state`} v={binding.media_state} />
                  </code>
                </Field>
                <Field label={t("media.reason")} wide>
                  <V p={`${p}.reason`} v={binding.reason} />
                </Field>
                {"reason_code" in binding ? (
                  <Field label={t("media.reasonCode")}>
                    <code>
                      <V p={`${p}.reason_code`} v={binding.reason_code} />
                    </code>
                  </Field>
                ) : null}
                <Field label={t("media.video")}>
                  <V p={`${p}.video`} v={binding.video} />
                </Field>
                {"preview_candidate_url" in binding ? (
                  <Field label={t("media.candidate")} wide>
                    <code className="url">
                      <V p={`${p}.preview_candidate_url`} v={binding.preview_candidate_url} />
                    </code>
                    <div className="hint">{t("media.candidateNotLoaded")}</div>
                  </Field>
                ) : null}
                <Field label={t("media.contentHash")} wide>
                  <code className="hash">
                    <V p={`${p}.registry_content_sha256`} v={binding.registry_content_sha256} />
                  </code>
                </Field>
                {videos[path] ? (
                  <Field label={t("media.doctorLinked")} wide>
                    <code className="url">{videos[path]}</code>
                  </Field>
                ) : null}
              </div>
              <Rest p={p} v={binding} shown={["claim_path", "registry_id", "registry_version", "media_state", "reason", "reason_code", "video", "preview_candidate_url", "registry_content_sha256"]} />
            </li>
          );
        })}
      </ul>
      <p className="hint">{t("media.vocabulary", { states: Object.values(MEDIA_STATE).join(" · ") })}</p>
    </Section>
  );
}

// ── Patient preview: the engine's own projection (GET /jobs/{id}/patient-preview) ──────────────

export function PatientPreviewSection() {
  const { t } = useI18n();
  const { fixture, plan } = usePlan();
  const lang = planLang(asText(plan.output_language));
  const preview = fixture.patient_preview;
  const phase = asObject(preview.phase);
  const exercises = asArray(preview.exercises);
  const goals = [...asArray(preview.short_term_goals), ...asArray(preview.long_term_goals)];
  const diet = asObject(preview.diet);
  const dietItems = Object.entries(diet).filter(([, value]) => Array.isArray(value) && value.length > 0);
  return (
    <Section id="patient-preview" title={t("section.patientPreview")} intro={t("patient.intro")}>
      <div className="phone" lang={lang}>
        <div className="phone-head">
          <div className="eyebrow">{t("patient.currentPhase")}</div>
          <div className="phone-title">{asText(phase.phase_name)}</div>
          <div className="muted">{t("patient.days", { n: asText(phase.expected_duration_days) || "—" })}</div>
        </div>
        <p className="phone-goal">{asText(phase.goal)}</p>
        {goals.length ? (
          <div className="phone-block">
            <div className="eyebrow">{t("patient.goals")}</div>
            <ul className="plain">
              {goals.map((goal, index) => (
                <li key={index}>{typeof goal === "string" ? goal : asText(asObject(goal).text) || JSON.stringify(goal)}</li>
              ))}
            </ul>
          </div>
        ) : null}
        <div className="eyebrow">{t("patient.exercises", { n: exercises.length })}</div>
        {exercises.map((row, index) => {
          const exercise = asObject(row);
          const dose = [
            exercise.sets != null ? t("patient.sets", { n: asText(exercise.sets) }) : "",
            exercise.reps != null ? t("patient.reps", { n: asText(exercise.reps) }) : "",
            exercise.duration_minutes != null ? t("patient.minutes", { n: asText(exercise.duration_minutes) }) : "",
            exercise.hold_seconds != null ? t("patient.hold", { n: asText(exercise.hold_seconds) }) : "",
          ].filter(Boolean);
          return (
            <div className="phone-card" key={index}>
              <div className="phone-card-title">{asText(exercise.exercise_name)}</div>
              <div className="phone-dose">
                {dose.join(" · ")}
                {exercise.frequency ? ` · ${asText(exercise.frequency)}` : ""}
              </div>
              <p>{asText(exercise.exercise_description)}</p>
              {exercise.precautions ? <p className="phone-caution">{asText(exercise.precautions)}</p> : null}
              <div className="phone-video">{exercise.video_url ? t("patient.videoAvailable") : t("patient.noVideo")}</div>
            </div>
          );
        })}
        {preview.later_phases ? <p className="muted">{t("patient.laterPhases", { n: asText(preview.later_phases) })}</p> : null}
        {dietItems.length ? (
          <div className="phone-block">
            <div className="eyebrow">{t("section.diet")}</div>
            {dietItems.map(([key, value]) => (
              <ul className="plain" key={key}>
                {asArray(value).map((item, index) => (
                  <li key={index}>{asText(item)}</li>
                ))}
              </ul>
            ))}
          </div>
        ) : null}
        <p className="hint">{preview.medications_shown_to_patient === false ? t("patient.medicinesNotShown", { n: asArray(preview.medications).length }) : null}</p>
      </div>
    </Section>
  );
}

// ── Version / review / approval ─────────────────────────────────────────────────────────────────

export function ReviewSection() {
  const { t } = useI18n();
  const { plan, review, dispatchReview } = usePlan();
  const [reason, setReason] = useState("");
  const required = attentionItems(plan).map((item) => item.id);
  const missing = missingAcknowledgements(review, required);
  const meta = asObject(plan.__meta);
  const safety = asObject(meta.safety);
  const artifact = asObject(meta.artifact);
  const metaShown = ["safety", "artifact", "exercise_provenance"];
  const lang = planLang(asText(plan.output_language));
  return (
    <Section id="review" title={t("section.review")}>
      <div className="review-status">
        <div>
          <div className="eyebrow">{t("review.status")}</div>
          <Badge tone={review.status === "approved" ? "ok" : review.status === "rejected" ? "danger" : "info"}>{t(`review.state.${review.status}`)}</Badge>
        </div>
        <div>
          <div className="eyebrow">{t("review.version")}</div>
          <strong data-testid="plan-version">{t("review.versionN", { n: review.version })}</strong>
        </div>
        <div>
          <div className="eyebrow">{t("review.acknowledged")}</div>
          <strong>
            {required.length - missing.length} / {required.length}
          </strong>
        </div>
        <div className="local-note">{t("review.localOnly")}</div>
      </div>
      <div className="review-actions">
        <button type="button" className="btn btn-primary" disabled={!canApprove(review, required)} onClick={() => dispatchReview({ type: "approve", required })}>
          {t("review.approve")}
        </button>
        {canEdit(review) && missing.length ? <span className="hint">{t("review.approveBlocked", { n: missing.length })}</span> : null}
        {review.status === "rejected" ? (
          <button type="button" className="btn" onClick={() => dispatchReview({ type: "reopen" })}>
            {t("review.reopen")}
          </button>
        ) : null}
      </div>
      {canEdit(review) ? (
        <form
          className="reject"
          onSubmit={(event) => {
            event.preventDefault();
            dispatchReview({ type: "reject", reason });
            setReason("");
          }}
        >
          <label htmlFor="reject-reason">{t("review.rejectReason")}</label>
          <textarea id="reject-reason" rows={2} value={reason} onChange={(event) => setReason(event.target.value)} />
          <button type="submit" className="btn btn-danger" disabled={!reason.trim()}>
            {t("review.reject")}
          </button>
        </form>
      ) : null}
      {review.status === "rejected" ? <p className="notice notice-danger">{t("review.rejectedWith", { reason: review.rejectReason })}</p> : null}

      <h3 className="sub">{t("review.history")}</h3>
      <ol className="history">
        {review.history.map((entry) => (
          <li key={entry.seq}>
            <span className="history-version">{t("review.versionN", { n: entry.version })}</span> {t(`review.event.${entry.kind}`)}
            {entry.detail ? <span className="muted"> — {entry.detail}</span> : null}
          </li>
        ))}
      </ol>

      <h3 className="sub">{t("review.engineActions")}</h3>
      <div className="field-grid" lang={lang}>
        {Object.keys(asObject(plan.actions)).map((key) => (
          <Field key={key} label={t(`review.action.${key}`)}>
            <V p={`actions.${key}`} v={asObject(plan.actions)[key]} />
          </Field>
        ))}
      </div>
      <h3 className="sub">{t("review.aiDisclosure")}</h3>
      <Tree p="ai_disclosure" v={plan.ai_disclosure} />
      <h3 className="sub">{t("review.languageCheck")}</h3>
      <Tree p="__meta.language" v={meta.language} />
      <details className="rest">
        <summary>{t("review.engineRecord")}</summary>
        <Tree p="__meta" v={meta as Json} skip={[...metaShown, "language"]} />
        <h4>{t("review.generationRecord")}</h4>
        <Tree p="__meta.safety" v={safety as Json} skip={SAFETY_KEYS_SHOWN_ELSEWHERE} />
        <h4>{t("review.artifactRecord")}</h4>
        <Tree p="__meta.artifact" v={artifact as Json} skip={ARTIFACT_KEYS_SHOWN_ELSEWHERE} />
      </details>
    </Section>
  );
}

// ── Other recorded fields: every leaf no section lays out ───────────────────────────────────────

export function OtherFieldsSection({ result }: { result: JsonObject }) {
  const { t } = useI18n();
  const leaves = otherLeaves(result);
  return (
    <Section id="other" title={t("section.other")} count={leaves.length} intro={t("other.intro")}>
      {leaves.length === 0 ? (
        <p className="muted">{t("other.none")}</p>
      ) : (
        <dl className="tree">
          {leaves.map((leaf) => (
            <div className="tree-row" key={leaf.path}>
              <dt>
                <code>{leaf.path}</code>
              </dt>
              <dd>
                <V p={leaf.path} v={leaf.value} />
              </dd>
            </div>
          ))}
        </dl>
      )}
    </Section>
  );
}
