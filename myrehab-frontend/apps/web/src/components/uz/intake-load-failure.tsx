"use client";

/**
 * The screen failed to LOAD. That is not a plan request that failed.
 *
 * doctor-plans-gate.tsx rendered `copy.failed` — "The plan could not be
 * requested. Nothing was saved." — for the LoadState set when the initial
 * roster+jobs GET threw. "Nothing was saved" is a claim about durable server
 * state after a submission; the browser had made no submission, so the screen
 * was reporting the outcome of a POST that never left it. The same component
 * uses that sentence correctly one branch away, for a genuinely refused
 * submit, which is exactly why the reuse looked harmless.
 *
 * Two consequences beyond the wording:
 *
 *   The retry is a RE-FETCH, not `location.reload()`. A reload is a different
 *   promise to the doctor — it discards every character of case history they
 *   have typed. This one re-runs the request inside the live page, and
 *   e2e/rehab-input-load-failure.spec.ts proves it by planting a window value
 *   a reload would destroy.
 *
 *   The label is translated. "Try again" was a bare English literal, below the
 *   three-word threshold check-hardcoded-copy enforces, so it rendered
 *   identically to Russian and both Uzbek readers with nothing failing.
 */
import { WifiOff } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { Button } from "./primitives";
import { StateCard } from "./states";

export function IntakeLoadFailure({ onRetry }: { onRetry: () => void }) {
  const { t } = useLanguage();
  /* StateCard, not ErrorState: the retry here is a re-fetch with its own
     label, not the shared "Try again". */
  return (
    <StateCard
      icon={<WifiOff className="size-5" />}
      tone="danger"
      title={t("intakeLoadFailedTitle", "Your patient list did not load")}
      description={t(
        "intakeLoadFailedBody",
        "This screen could not reach your patient list, so there is nobody to generate for. Nothing was submitted and no generation was started.",
      )}
      action={
        <Button variant="primary" onClick={onRetry}>
          {t("intakeLoadRetry", "Load the patient list again")}
        </Button>
      }
    />
  );
}
