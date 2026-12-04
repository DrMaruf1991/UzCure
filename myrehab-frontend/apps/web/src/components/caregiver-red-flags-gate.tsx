"use client";

/**
 * Red flags raised for the people a caregiver is linked to.
 *
 * The severity line used to be `<p class="eyebrow">{alert.severity}</p>` — the
 * backend enum, uppercased by the eyebrow rule, above a red flag about a
 * relative. In Russian and in both Uzbek scripts it read "CRITICAL". An enum
 * that never reaches the dictionary cannot be translated by a locale file, so
 * it goes through the shared community-care severity vocabulary.
 *
 * Caregiver density (mandate §11): the clinical boundary stated in words, no
 * route from here into clinical detail a caregiver was not granted. Beside the
 * live alerts, the safety-guidance card states that no clinician-recorded
 * guidance is available here: the static emergency and red-flag lists it used
 * to show were hardcoded clinical content (owner decision 2026-10-08).
 */
import { ShieldCheck } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { collectionFrom, countFrom, readObject } from "@/lib/payload";
import { communityCareCopy } from "@/lib/community-care-copy";
import { CaregiverSkeleton, useCaregiverLoad, type CaregiverOutcome } from "@/components/caregiver-today-gate";
import { ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { CareAlertFeed, NoClinicianSafetyGuidance } from "@/components/uz/care-alert-list";
import { severityLabel, severityTone } from "@/components/uz/care-severity";

type Alert = { id: number; patient_id: number; alert_type: string; severity: string; title: string; message: string; created_at: string; read_at?: string | null };
type Payload = { alerts: Alert[]; unread_count?: number };

async function loadRedFlags(signal: AbortSignal): Promise<CaregiverOutcome<Payload>> {
  const response = await apiFetch("/caregivers/my/alerts?limit=100&alert_type=red_flag", { signal });
  if (response.status === 401) return { state: "signed-out" };
  if (response.status === 403) return { state: "forbidden" };
  if (!response.ok) throw new Error("caregiver-alerts");
  const body = await readObject<Record<string, unknown>>(response, "caregiver red flags");
  return { state: "ready", value: { alerts: collectionFrom<Alert>(body, "caregiver red flags", "alerts"), unread_count: countFrom(body.unread_count) } };
}

export function CaregiverRedFlagsGate() {
  const { lang, t } = useLanguage();
  const care = communityCareCopy[lang];
  const text = care.redFlags;
  const { state, value: payload, retry } = useCaregiverLoad("caregivers/my/alerts?alert_type=red_flag", loadRedFlags);
  if (state === "loading") return <CaregiverSkeleton label={text.loading} figures={2} rows={3} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState />;
  if (state === "error" || !payload) return <ErrorState onRetry={retry} />;
  const alerts = payload.alerts.filter((alert) => alert.alert_type.trim().toLowerCase() === "red_flag");

  return (
    <CareAlertFeed
      aside={<NoClinicianSafetyGuidance />}
      description={text.body}
      empty={text.empty}
      emptyIcon={<ShieldCheck />}
      emptyTone="success"
      figures={[
        { label: text.total, hint: care.flaggedHint, value: alerts.length, source: "caregivers/my/alerts.alerts.length" },
        { label: text.unread, value: alerts.filter((alert) => !alert.read_at).length, source: "caregivers/my/alerts.alerts[].read_at" },
      ]}
      rows={alerts.map((alert) => ({
        id: alert.id,
        kind: alert.alert_type,
        title: alert.title,
        message: alert.message.trim() || text.noMessage,
        whenIso: alert.created_at,
        state: alert.read_at ? text.read : text.attention,
        unread: !alert.read_at,
        severity: severityLabel(t, alert.severity) ?? text.noSeverity,
        tone: severityTone(alert.severity),
      }))}
      title={text.title}
      titleId="caregiver-red-flags-title"
    />
  );
}
