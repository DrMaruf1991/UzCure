"use client";

/**
 * Today's care: the people who linked this caregiver (GET /caregivers/dashboard),
 * one card each, with what that person shared and the way into today's
 * exercises when exercise access was granted.
 *
 * Also the caregiver pages' shared parts, so the six screens load, wait and
 * say "shared with you" the same way:
 *
 *   useCaregiverLoad   one protected read, resolved through the shared
 *                      workspace gate first (a session still loading is
 *                      "loading", never a false "forbidden"), aborted on
 *                      unmount; 401 / 403 are their own states
 *   CaregiverSkeleton  the loading state in the geometry it waits for
 *   PermissionFacts    the two permissions a patient grants, in words
 *
 * The empty card is a live region (role="status") because it holds no action;
 * e2e/shared-state-cards.spec.ts holds that contract for this hub.
 */
import { useCallback, useEffect, useState } from "react";
import { ArrowRight, Check, CircleHelp, HeartHandshake, Lock, X } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { communityCareCopy } from "@/lib/community-care-copy";
import { caregiverUiCopy } from "@/lib/caregiver-ui-copy";
import { caregiverRelationshipLabel } from "@/components/caregiver-relationship";
import { useSession } from "@/components/uz/session";
import { workspaceGateState } from "@/components/uz/workspace-gate";
import { ErrorState, ForbiddenState, SignedOutState, StateCard } from "@/components/uz/states";
import { Avatar, LinkButton } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { WbBody, WbCard, WbFooter, WbHeader } from "@/components/uz/workbench";

/* ------------------------------------------------------------ the read -- */

export type CaregiverLoadState = "loading" | "signed-out" | "forbidden" | "error" | "ready";
export type CaregiverOutcome<T> = { state: "ready"; value: T } | { state: "signed-out" } | { state: "forbidden" };
type Settled<T> = { key: string; state: Exclude<CaregiverLoadState, "loading">; value: T | null };

const settle = <T,>(key: string, outcome: CaregiverOutcome<T>): Settled<T> => ({ key, state: outcome.state, value: outcome.state === "ready" ? outcome.value : null });

/**
 * One protected read for a caregiver page. `load` must be stable (useCallback);
 * `request` names what is being read, so a change of it (a language) reloads.
 * `retry` shows the skeleton again; `refresh` re-reads in place (after a log).
 */
export function useCaregiverLoad<T>(request: string, load: (signal: AbortSignal) => Promise<CaregiverOutcome<T>>) {
  const session = useSession();
  const gate = workspaceGateState(session, "caregiver");
  const [nonce, setNonce] = useState(0);
  const [result, setResult] = useState<Settled<T> | null>(null);
  const key = `${request}#${nonce}`;

  useEffect(() => {
    if (gate !== "ready") return;
    const controller = new AbortController();
    load(controller.signal)
      .then((outcome) => setResult(settle(key, outcome)))
      .catch(() => {
        if (controller.signal.aborted) return;
        setResult({ key, state: "error", value: null });
      });
    return () => controller.abort();
  }, [gate, key, load]);

  const refresh = useCallback(async () => {
    try {
      setResult(settle(key, await load(new AbortController().signal)));
    } catch {
      setResult({ key, state: "error", value: null });
    }
  }, [key, load]);

  const { reload } = session;
  const retry = useCallback(() => (gate === "error" ? reload() : setNonce((n) => n + 1)), [gate, reload]);
  const state: CaregiverLoadState = gate !== "ready" ? gate : result && result.key === key ? result.state : "loading";
  return { state, value: state === "ready" && result ? result.value : null, retry, refresh };
}

/** GET /caregivers/dashboard, the links every caregiver overview reads. */
export type CaregiverLink = {
  patient_id: number;
  patient_name?: string | null;
  relationship?: string | null;
  permissions?: { can_view_progress?: boolean; can_view_exercises?: boolean; can_view_pain_reports?: boolean; can_message_doctor?: boolean } | null;
};

export async function loadCaregiverLinks(signal: AbortSignal): Promise<CaregiverOutcome<CaregiverLink[]>> {
  const response = await apiFetch("/caregivers/dashboard", { signal });
  if (response.status === 401) return { state: "signed-out" };
  if (response.status === 403) return { state: "forbidden" };
  if (!response.ok) throw new Error("caregiver-dashboard");
  const payload = (await response.json()) as { patients?: CaregiverLink[] | null };
  return { state: "ready", value: Array.isArray(payload.patients) ? payload.patients : [] };
}

/* ---------------------------------------------------------- the parts -- */

const FIGURE_COLUMNS = { 0: "", 2: "sm:grid-cols-2", 3: "sm:grid-cols-3", 4: "grid-cols-2 xl:grid-cols-4" } as const;

/** Loading, in the geometry of a caregiver page: the figures, then one card
    with its header and a few rows. */
export function CaregiverSkeleton({ label, figures = 3, rows = 3 }: { label: string; figures?: keyof typeof FIGURE_COLUMNS; rows?: number }) {
  const bone = "uz-shimmer rounded-sm bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      {figures ? (
        <div className={cn("grid gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line", FIGURE_COLUMNS[figures])}>
          {Array.from({ length: figures }, (_, index) => (
            <div className="flex h-28 flex-col justify-between bg-surface-1 p-panel" key={index}>
              <span className={cn(bone, "h-3 w-32 max-w-full")} />
              <span className={cn(bone, "h-7 w-12")} />
            </div>
          ))}
        </div>
      ) : null}
      <WbCard as="div">
        <div className="flex min-h-14 items-center gap-3 border-b border-line px-panel py-3">
          <span className={cn(bone, "h-4 w-48 max-w-[60%]")} />
          <span className={cn(bone, "h-3 w-8")} />
        </div>
        {Array.from({ length: rows }, (_, index) => (
          <div className="flex min-h-16 items-center gap-3 border-b border-line px-panel py-3 last:border-b-0" key={index}>
            <span className={cn(bone, "size-10 shrink-0 rounded-full")} />
            <span className="grid flex-1 gap-2">
              <span className={cn(bone, "h-3.5 w-56 max-w-full")} />
              <span className={cn(bone, "h-3 w-32 max-w-full")} />
            </span>
          </div>
        ))}
      </WbCard>
    </div>
  );
}

/** One permission the patient granted (or did not), in words beside its mark.
 *  `undefined` is a permission the service did not state: "Unknown", never "Not granted". */
function PermissionFact({ label, granted, inline }: { label: string; granted: boolean | undefined; inline: boolean }) {
  const { t } = useLanguage();
  return (
    <div className={inline ? "flex min-w-0 items-center gap-1.5" : "grid min-w-0 content-start gap-1"}>
      <dt className={cn("text-paragraph-xs text-muted-foreground", inline && "after:content-[':']")}>{label}</dt>
      <dd className={cn("m-0 inline-flex items-center gap-1", inline ? "text-label-xs" : "text-label-sm", granted ? "text-success" : "text-muted-foreground")}>
        {granted ? <Check aria-hidden="true" className="size-4 shrink-0" /> : granted === false ? <X aria-hidden="true" className="size-4 shrink-0" /> : <CircleHelp aria-hidden="true" className="size-4 shrink-0" />}
        {granted ? t("cgGranted", "Granted") : granted === false ? t("cgNotGranted", "Not granted") : t("cgAccessUnknown", "Unknown")}
      </dd>
    </div>
  );
}

/** View-PERMISSIONS this caregiver holds on the patient's record, not the
    patient's own task status: "Granted / Not granted" names what they are.
    `inline` sets them as one quiet line under a name; `all` adds the two
    permissions Today's care declares (pain reports, messaging the doctor). */
export function PermissionFacts({
  permissions,
  inline = false,
  all = false,
  className,
}: {
  permissions: CaregiverLink["permissions"];
  inline?: boolean;
  all?: boolean;
  className?: string;
}) {
  const { lang, t } = useLanguage();
  return (
    <dl aria-label={communityCareCopy[lang].sharedWithYou} className={cn("m-0", inline ? "flex flex-wrap gap-x-4 gap-y-1" : "grid grid-cols-2 gap-x-6 gap-y-4", className)}>
      <PermissionFact inline={inline} label={t("cgPermProgress", "Progress")} granted={permissions?.can_view_progress} />
      <PermissionFact inline={inline} label={t("cgPermExercises", "Exercises")} granted={permissions?.can_view_exercises} />
      {all ? <PermissionFact inline={inline} label={t("cgPermPain", "Pain reports")} granted={permissions?.can_view_pain_reports} /> : null}
      {all ? <PermissionFact inline={inline} label={t("cgPermMessage", "Message doctor")} granted={permissions?.can_message_doctor} /> : null}
    </dl>
  );
}

/* ----------------------------------------------------------- the page -- */

export function CaregiverTodayGate() {
  const { lang, t } = useLanguage();
  const copy = communityCareCopy[lang];
  const ui = caregiverUiCopy[lang];
  const { state, value: patients, retry } = useCaregiverLoad("caregivers/dashboard", loadCaregiverLinks);

  if (state === "loading") return <CaregiverSkeleton label={t("cgLoading", "Loading…")} rows={2} />;

  if (state === "signed-out") {
    return <SignedOutState description={t("sharedStateSignedOutDescription", "This information is protected. No clinical data was requested for this session.")} />;
  }

  if (state === "forbidden") {
    return <ForbiddenState description={t("sharedStateForbiddenDescription", "Your account does not have access here. No clinical data was displayed.")} />;
  }

  if (state === "error" || !patients) {
    return (
      <ErrorState
        heading={t("sharedStateLoadErrorTitle", "We could not load this information.")}
        body={t("sharedStateLoadErrorDescription", "The information is unavailable right now. Please try again.")}
        onRetry={retry}
      />
    );
  }

  if (!patients.length) {
    /* EmptyState takes no role; the text-only empty card of this hub is a
       status region, so the kit's StateCard draws the same "empty" card with it. */
    return (
      <StateCard
        state="empty"
        role="status"
        icon={<HeartHandshake />}
        title={t("cgNoPatientsTitle", "No linked patients yet")}
        description={t("cgNoPatientsBody", "When a patient links you as their caregiver, their plan and tasks appear here.")}
      />
    );
  }

  const exercises = patients.filter((patient) => patient.permissions?.can_view_exercises === true).length;
  const progress = patients.filter((patient) => patient.permissions?.can_view_progress === true).length;

  return (
    <div className="grid min-w-0 gap-section">
      <StatStrip aria-label={t("cgStatPatients", "Patients")} className="sm:grid-cols-3">
        <StatCard label={copy.peopleInCare} hint={ui.peopleHint} value={patients.length} source="caregivers/dashboard.patients.length" />
        <StatCard label={copy.exerciseAccess} hint={ui.exerciseHint} value={exercises} source="caregivers/dashboard.patients[].permissions.can_view_exercises" />
        <StatCard label={copy.progressAccess} hint={ui.progressHint} value={progress} source="caregivers/dashboard.patients[].permissions.can_view_progress" />
      </StatStrip>

      <section aria-labelledby="caregiver-today-title" className="grid min-w-0 gap-4">
        <div className="grid gap-1">
          <h2 className="text-foreground" id="caregiver-today-title">
            {t("cgTodayTitle", "Assisted exercises — select patient")}
          </h2>
          <p className="m-0 text-paragraph-sm text-muted-foreground">{t("cgTodayDesc", "Log completion on patient behalf with correct assistance level. Read-only plan access.")}</p>
        </div>
        {/* auto-fit: two people share the width in two equal cards rather
            than leaving a third column empty. */}
        <div className="grid auto-rows-fr grid-cols-[repeat(auto-fit,minmax(min(100%,20rem),1fr))] gap-section">
          {patients.map((patient) => {
            const name = patient.patient_name || `${t("cgSelectPatient", "Patient")} ${patient.patient_id}`;
            const titleId = `caregiver-today-${patient.patient_id}`;
            return (
              <WbCard aria-labelledby={titleId} as="article" data-caregiver-patient={patient.patient_id} key={patient.patient_id}>
                <WbHeader
                  level={3}
                  leading={<Avatar className="size-10" name={name} />}
                  title={<span translate="no">{name}</span>}
                  titleId={titleId}
                  /* Free-text relation_type, rendered once for every caregiver surface
                     (caregiver-relationship.ts). A missing one says "not recorded" in words. */
                  description={<span data-relationship="">{caregiverRelationshipLabel(patient.relationship, t) ?? t("cgRelationshipNotRecorded", "Relationship not recorded")}</span>}
                />
                <WbBody className="grid content-start gap-3">
                  <p aria-hidden="true" className="m-0 text-label-xs text-muted-foreground">
                    {copy.sharedWithYou}
                  </p>
                  <PermissionFacts all permissions={patient.permissions} />
                </WbBody>
                <WbFooter>
                  {patient.permissions?.can_view_exercises ? (
                    <LinkButton className="w-full" href={`/dashboard/caregiver-plan?patient=${patient.patient_id}`} size="sm" variant="outline">
                      {t("cgLogToday", "Log today's exercises")}
                      <ArrowRight aria-hidden="true" className="size-4" />
                    </LinkButton>
                  ) : (
                    <p className="m-0 flex items-start gap-2 text-paragraph-xs text-muted-foreground">
                      <Lock aria-hidden="true" className="size-4 shrink-0" />
                      {t("cgLogTodayDenied", "You don't have permission to log this patient's exercises.")}
                    </p>
                  )}
                </WbFooter>
              </WbCard>
            );
          })}
        </div>
      </section>
    </div>
  );
}
