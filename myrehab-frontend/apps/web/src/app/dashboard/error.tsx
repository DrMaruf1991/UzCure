"use client";

/**
 * Last-resort boundary for the clinical workspace.
 *
 * Every gate narrows its payloads at the parse now (src/lib/payload.ts), so a
 * shape mismatch lands in that gate's own error state and the rest of the screen
 * survives. This boundary exists for what that cannot catch: a genuine defect in
 * render. Without it, Next replaces the entire document with a bare
 * "This page couldn't load" — no heading, no landmark, no way back — which is
 * the worst possible outcome on a clinical route and the exact failure that
 * blanked /dashboard/inbox, /mdt, /monitoring, /news, /nurse-alerts,
 * /caregiver-plan, /caregiver-progress and /patient-notifications.
 *
 * It states plainly that nothing was loaded and nothing was changed, rather than
 * showing an empty screen a clinician could read as "no items".
 *
 * The boundary replaces the route's own WorkspaceShell, so it wears the
 * Doorway frame, which mounts `uz-app` itself.
 */
import { AlertTriangle, RotateCcw } from "lucide-react";

import { Button, LinkButton } from "@/components/uz/primitives";
import { Doorway } from "@/components/uz/doorway";
import { useLanguage } from "@/lib/i18n";
import { systemCopy } from "@/lib/system-copy";

export default function DashboardError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  const { lang, t } = useLanguage();
  const copy = systemCopy[lang];

  return (
    <Doorway
      titleId="uz-route-error-title"
      tone="danger"
      icon={<AlertTriangle />}
      eyebrow={copy.errorEyebrow}
      title={t("errBoundaryTitle", "This page could not be displayed.")}
      description={copy.errorBody}
    >
      <div className="grid gap-2">
        <Button variant="primary" onClick={reset} className="w-full">
          <RotateCcw aria-hidden="true" className="size-5" />
          {t("sharedStateRetry", "Try again")}
        </Button>
        <LinkButton href="/dashboard" variant="ghost" className="w-full">
          {t("errBoundaryReturn", "Return to workspace")}
        </LinkButton>
      </div>
    </Doorway>
  );
}
