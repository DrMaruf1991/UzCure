"use client";

/* B2 (Fable audit 5; Astra A-01): a language whose few sentences the independent check did not confirm was
   closed for good - the generated plan is never translated again, and regenerating can fail the same way.
   The doctor now writes those sentences in that language, from their English source; ONE independent check
   (no translation, the English master unchanged) decides. Nothing the doctor writes is treated as confirmed
   until that check confirms it: the server re-derives the language and the screen re-reads it. */
import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { readRefusal, RefusalText, type Refusal } from "@/lib/refusal";
import { Button } from "@/components/uz/primitives";
import { readPresentationRefresh } from "@/components/uz/plan-presentation-refresh";

export type RefusedSentence = { path: string; en: string | null; text: string | null; problem: string | null };
/* The engine's record of the last check of this language (Fable audit 7 F10): each sentence the doctor wrote
   and whether the independent check confirmed it. */
export type LastAttestation = { outcome?: string; sentences?: Record<string, { text?: string; verified?: boolean }> } | null;

type Operation = NonNullable<ReturnType<typeof readPresentationRefresh>>;

export function PlanSentenceAttestation({ jobId, revision, language, languageName, sentences, enabled, lastAttestation = null }: {
  jobId: string; revision: string; language: string; languageName: string;
  sentences: RefusedSentence[]; enabled: boolean; lastAttestation?: LastAttestation;
}) {
  const { t } = useLanguage();
  const [texts, setTexts] = useState<Record<string, string>>(() =>
    Object.fromEntries(sentences.map((row) => [row.path, lastAttestation?.sentences?.[row.path]?.text ?? row.text ?? ""])));
  const lastNotConfirmed = lastAttestation?.outcome === "not_confirmed";
  const [operation, setOperation] = useState<Operation | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const [unreadable, setUnreadable] = useState(false);
  const [readAttempt, setReadAttempt] = useState(0);
  const key = useRef<string | null>(null);
  const refreshPath = `/plans/jobs/${encodeURIComponent(jobId)}/presentations/refresh`;

  useEffect(() => {
    if ((!operation && readAttempt === 0) || (operation && operation.status !== "queued" && operation.status !== "running")) return;
    let stopped = false;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const response = await apiFetch(`${refreshPath}?master_revision=${encodeURIComponent(revision)}`, { signal: controller.signal });
        if (stopped) return;
        if (!response.ok) throw new Error("attestation_read_failed");
        const body = await response.json();
        if (body === null) { setOperation(null); setUnreadable(false); setReadAttempt(0); return; }
        const record = readPresentationRefresh(body, jobId, revision);
        if (!record) throw new Error("attestation_identity_mismatch");
        if (record.status === "succeeded") { window.location.reload(); return; } // the server's re-derived language
        setOperation(record); setUnreadable(false);
      } catch { if (!stopped) setUnreadable(true); }
    }, operation ? 2000 : 0);
    return () => { stopped = true; controller.abort(); clearTimeout(timer); };
  }, [operation, refreshPath, revision, jobId, readAttempt]);

  const complete = sentences.every((row) => (texts[row.path] ?? "").trim().length > 0);
  const active = operation?.status === "queued" || operation?.status === "running";

  const submit = useCallback(async () => {
    if (!enabled || !complete || submitting || active || unreadable) return;
    setSubmitting(true); setRefusal(null); setUnreadable(false);
    key.current = crypto.randomUUID(); // a new attempt is a new set of sentences: the server re-arms only for new text
    try {
      const response = await apiFetch(`/plans/jobs/${encodeURIComponent(jobId)}/presentations/${encodeURIComponent(language)}/attestation`, {
        method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": key.current },
        body: JSON.stringify({ expected_master_revision: revision,
          texts: Object.fromEntries(sentences.map((row) => [row.path, (texts[row.path] ?? "").trim()])) }),
      }, 30000);
      if (!response.ok) { setRefusal(await readRefusal(response)); return; }
      const record = readPresentationRefresh(await response.json(), jobId, revision);
      if (!record) throw new Error("attestation_identity_mismatch");
      setOperation(record);
    } catch { setUnreadable(true); } // unknown outcome: read, never repeat the POST automatically
    finally { setSubmitting(false); }
  }, [enabled, complete, submitting, active, unreadable, jobId, language, revision, sentences, texts]);

  if (!sentences.length) return null;
  return (
    <section aria-labelledby="plan-attestation-title" className="grid min-w-0 gap-3" data-plan-attestation={language}>
      <h3 className="m-0 text-label-md" id="plan-attestation-title">{t("planAttestTitle", "Write the sentences that were not confirmed")}</h3>
      <p className="m-0 text-paragraph-sm text-muted-foreground">
        {t("planAttestBody", "The independent check did not confirm these sentences in this language. Confirm or rewrite each one using its English source; one independent check must confirm your text before approval and delivery. The English plan does not change.")}
      </p>
      <ol className="m-0 grid list-none gap-3 p-0">
        {sentences.map((row, index) => (
          <li className="grid min-w-0 gap-1.5 rounded-lg border border-line p-3" data-plan-attestation-sentence={row.path} data-plan-attestation-last={lastAttestation?.sentences?.[row.path] ? (lastAttestation.sentences[row.path].verified ? "confirmed" : "not-confirmed") : undefined} key={row.path}>
            <span className="text-label-xs text-muted-foreground">{t("planAttestSource", "English source")}</span>
            <p className="m-0 text-paragraph-sm [overflow-wrap:anywhere]"><span data-clinical-text="" lang="en">{row.en ?? ""}</span></p>
            <label className="grid gap-1 text-label-xs text-muted-foreground" htmlFor={`attest-${index}`}>
              {languageName}
              <textarea className="min-h-16 w-full rounded-md border border-line bg-bg p-2 text-paragraph-sm text-foreground"
                data-plan-attestation-input={row.path} disabled={!enabled || submitting || active} id={`attest-${index}`}
                lang={language === "uz-cyrl" ? "uz-Cyrl" : language} maxLength={2000}
                onChange={(event) => setTexts((value) => ({ ...value, [row.path]: event.target.value }))}
                value={texts[row.path] ?? ""} />
            </label>
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap items-center gap-3" aria-live="polite">
        <Button data-plan-attestation-submit="" disabled={!enabled || !complete || submitting || active || unreadable} onClick={() => void submit()}>
          {t("planAttestSubmit", "Check my sentences")}
        </Button>
        {active ? <span className="text-paragraph-sm" data-plan-attestation-state="checking">{t("planAttestChecking", "Checking your sentences…")}</span> : null}
        {(lastNotConfirmed && !operation) || (operation && operation.status !== "queued" && operation.status !== "running" && operation.status !== "succeeded")
          ? <span className="text-paragraph-sm text-warning-soft-foreground" data-plan-attestation-state={operation?.status ?? "not_confirmed"}>{t("planAttestNotConfirmed", "The independent check did not confirm every sentence. Correct them and check again.")}</span>
          : null}
        {unreadable ? <span className="text-paragraph-sm" data-plan-attestation-state="unreadable">
          {t("planRefreshReadFailed", "The operation could not be read. Check its status before starting anything again.")}
          <Button data-plan-attestation-check-status="" onClick={() => setReadAttempt(value => value + 1)} size="sm" variant="ghost">{t("planRefreshCheck", "Check translation status")}</Button>
        </span> : null}
      </div>
      {refusal ? <RefusalText refusal={refusal} showDiagnostics={false} /> : null}
    </section>
  );
}
