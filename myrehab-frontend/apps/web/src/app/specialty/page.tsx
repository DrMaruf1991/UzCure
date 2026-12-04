"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";

import { Stethoscope } from "lucide-react";

import { Doorway } from "@/components/uz/doorway";
import { SpecialtySelectionForm } from "@/components/specialty-selection-form";
import { useLanguage } from "@/lib/i18n";
import { sharedUiCopy } from "@/lib/shared-ui-copy";
import { useDocumentTitle } from "@/lib/use-document-title";

/**
 * Required specialty selection, right after sign-in and before any workspace
 * (ADD-SPEC-005).
 *
 * A sibling of /login and /password-change rather than a dashboard route, for
 * the same reason as /password-change: the dashboard layout's
 * DoctorSpecialtyGate sends a doctor without a specialty HERE, so the remedy
 * cannot live behind that gate. `?next=` carries the workspace path the doctor
 * was headed for. Only an in-app /dashboard/ path is honoured
 * (lib/doctor-specialty.ts safeReturnPath).
 *
 * It wears the Doorway frame (the workspace ground, one centred card), because
 * it is the doorway into the workspace, not a marketing page. The brand is not
 * a link: the step has no way around it except signing out (ADD-SPEC-009).
 */
function SpecialtyStep() {
  const params = useSearchParams();
  return <SpecialtySelectionForm next={params.get("next")} />;
}

export default function SpecialtyPage() {
  const { lang, ready } = useLanguage();
  const copy = sharedUiCopy[lang];
  const title = copy.specStepTitle;
  useDocumentTitle(title, ready);
  // NEVER gate this page's visibility on i18n readiness — see app/login/page.tsx
  // and scripts/check-no-visibility-gate.mjs.
  return (
    <Doorway
      titleId="specialty-step-title"
      icon={<Stethoscope />}
      eyebrow={copy.specStepEyebrow}
      title={title}
      description={copy.specStepIntro}
      brandLinksHome={false}
      wide
    >
      <Suspense fallback={<p className="text-paragraph-sm text-muted-foreground" role="status" aria-busy="true" />}>
        <SpecialtyStep />
      </Suspense>
    </Doorway>
  );
}
