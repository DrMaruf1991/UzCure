"use client";

/**
 * What the generator produced, against what the clinician approved.
 *
 * A plan whose payload declares `ai_generated: true` and
 * `requires_clinician_review: true` invites editing — and until v1085 the edit
 * wrote straight over the result, so the model's draft ceased to exist and no
 * audit row recorded it either. Nothing could then answer the first question an
 * incident review asks: what did the model propose, and what did the clinician
 * change?
 *
 * The draft is now preserved on the first edit, and this is where a clinician
 * sees that it exists and reads it. Two rules govern what it shows:
 *
 * It is fetched only when opened. GET /plans/jobs/{id} is polled every two
 * seconds during generation and reports `has_original_result` as a boolean for
 * that reason; pulling a second full plan on every poll to render a badge would
 * be indefensible.
 *
 * It never invents a comparison. If the server has no draft on record it says
 * so, rather than diffing against the current plan and presenting an edited
 * document as the model's output — which is the exact misrepresentation the
 * preserved column exists to prevent.
 *
 * On the review screen it is one card in the document column: the edit count
 * as its meta, the draft behind one action.
 */
import { useCallback, useState } from "react";

import { Button } from "@/components/uz/primitives";
import { Alert } from "@/components/uz/ui/alert";
import { WbBody, WbCard, WbFacts, WbHeader } from "@/components/uz/workbench";
import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { counted } from "@/lib/i18n/counted";

type Dict = Record<string, unknown>;

function exerciseCount(plan: Dict | null): number | null {
  if (!plan) return null;
  const phases = Array.isArray(plan.phases) ? plan.phases : [];
  return phases.reduce((sum: number, phase) => {
    const list = phase && typeof phase === "object" ? (phase as Dict).exercises : null;
    return sum + (Array.isArray(list) ? list.length : 0);
  }, 0);
}

export function PlanEditProvenance({
  jobId,
  editCount,
  hasOriginal,
  currentExercises,
}: {
  jobId: string;
  editCount: number;
  hasOriginal: boolean;
  currentExercises: number;
}) {
  const { t, lang } = useLanguage();
  const [open, setOpen] = useState(false);
  const [original, setOriginal] = useState<Dict | null>(null);
  const [state, setState] = useState<"idle" | "loading" | "absent" | "failed">("idle");

  const load = useCallback(async () => {
    if (original || state === "loading") return;
    setState("loading");
    try {
      const response = await apiFetch(`/plans/jobs/${encodeURIComponent(jobId)}/original`, {}, 20000);
      if (response.status === 404) {
        setState("absent");
        return;
      }
      if (!response.ok) {
        setState("failed");
        return;
      }
      const body = (await response.json()) as { original_result?: Dict };
      setOriginal(body.original_result ?? null);
      setState(body.original_result ? "idle" : "absent");
    } catch {
      setState("failed");
    }
  }, [jobId, original, state]);

  // An unedited plan is still exactly what the generator produced, so there is
  // nothing to disclose and no control to offer.
  if (!editCount) return null;

  const originalExercises = exerciseCount(original);

  return (
    <WbCard aria-labelledby="plan-provenance-title">
      <WbHeader
        actions={
          hasOriginal ? (
            <Button
              aria-expanded={open}
              onClick={() => {
                setOpen((value) => !value);
                void load();
              }}
              size="sm"
              variant="secondary"
            >
              {t("planViewOriginal", "View the generated draft")}
            </Button>
          ) : null
        }
        className={open ? undefined : "border-b-0"}
        meta={counted(t, lang, "planEditedCount", editCount)}
        title={t("planEditedBadge", "Edited by clinician")}
        titleId="plan-provenance-title"
      />
      {open ? (
        <WbBody className="grid gap-4">
          {state === "loading" ? (
            <p className="text-paragraph-sm text-muted-foreground">{t("composer.gen.awaiting", "Awaiting…")}</p>
          ) : null}
          {state === "absent" ? (
            <p className="text-paragraph-sm text-muted-foreground">
              {t("planOriginalUnavailable", "The generated draft is not on record for this plan.")}
            </p>
          ) : null}
          {state === "failed" ? (
            <Alert status="error" size="small" role="alert">
              {t("shared.empty.retry", "Try again")}
            </Alert>
          ) : null}
          {original ? (
            <>
            <h3 className="text-label-sm text-foreground">{t("planOriginalTitle", "As generated, before your edits")}</h3>
            <WbFacts
              columns={2}
              items={[
                { key: "draft", label: t("planOriginalExercises", "Exercises in the generated draft"), value: <span className="tabular-nums">{originalExercises ?? "—"}</span> },
                { key: "now", label: t("planOriginalNow", "Exercises now"), value: <span className="tabular-nums">{currentExercises}</span> },
              ]}
            />
            </>
          ) : null}
        </WbBody>
      ) : null}
    </WbCard>
  );
}
