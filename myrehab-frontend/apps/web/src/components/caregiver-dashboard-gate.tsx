"use client";

/**
 * The caregiver's overview, designed from what a caregiver does (mandate §7):
 * the people who granted access, what each of them shared, the way into their
 * exercises and progress, and — beside it — what to do with an alert. The
 * figures above count the same links the list renders.
 *
 * Layout (APP-SPEC archetype A): the figures, then the work grid — the people
 * list | the what-to-do card — split by the grid's own width, so beside an
 * open sidebar at 1024px the list is not squeezed next to the card.
 */
import { ArrowRight, HeartHandshake, LineChart, ShieldAlert } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { communityCareCopy } from "@/lib/community-care-copy";
import { caregiverUiCopy } from "@/lib/caregiver-ui-copy";
import { caregiverRelationshipLabel } from "@/components/caregiver-relationship";
import { CaregiverSkeleton, PermissionFacts, loadCaregiverLinks, useCaregiverLoad } from "@/components/caregiver-today-gate";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Absent, Avatar, LinkButton } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { WbBody, WbCard, WbFooter, WbHeader, WbList } from "@/components/uz/workbench";

export function CaregiverDashboardGate() {
  const { lang, t } = useLanguage();
  const copy = communityCareCopy[lang];
  const ui = caregiverUiCopy[lang];
  const { state, value: patients, retry } = useCaregiverLoad("caregivers/dashboard", loadCaregiverLinks);

  if (state === "loading") return <CaregiverSkeleton label={t("cgLoading", "Loading…")} rows={2} />;
  if (state === "signed-out") return <SignedOutState description={t("cgSignInBody", "Sign in before any care-circle information is requested.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("cgForbiddenBody", "This workspace is for assigned caregivers. No patient data was displayed.")} />;
  if (state === "error" || !patients) return <ErrorState onRetry={retry} />;
  if (!patients.length) {
    return <EmptyState icon={<HeartHandshake />} title={t("cgNoPatientsTitle", "No linked patients yet")} description={t("cgNoPatientsBody", "When a patient links you as their caregiver, their plan and tasks appear here.")} />;
  }

  const exercises = patients.filter((patient) => patient.permissions?.can_view_exercises === true).length;
  const progress = patients.filter((patient) => patient.permissions?.can_view_progress === true).length;

  return (
    <div className="grid min-w-0 gap-section">
      <StatStrip className="sm:grid-cols-3">
        <StatCard label={copy.peopleInCare} hint={ui.peopleHint} value={patients.length} source="caregivers/dashboard.patients.length" href="/dashboard/caregiver-today" />
        <StatCard label={copy.exerciseAccess} hint={ui.exerciseHint} value={exercises} source="caregivers/dashboard.patients[].permissions.can_view_exercises" href="/dashboard/caregiver-plan" />
        <StatCard label={copy.progressAccess} hint={ui.progressHint} value={progress} source="caregivers/dashboard.patients[].permissions.can_view_progress" href="/dashboard/caregiver-progress" />
      </StatStrip>

      <div className="@container min-w-0">
        <div className="grid min-w-0 gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]">
          <WbCard aria-labelledby="caregiver-overview-title" className="@container/people">
            <WbHeader
              titleId="caregiver-overview-title"
              title={copy.peopleInCare}
              meta={patients.length}
              description={t("cgAccessGrantedByPatient", "Each person decides what you can see; access shown here was granted by the patient.")}
            />
            <WbBody flush>
              <WbList>
                {patients.map((patient) => {
                  const name = patient.patient_name || `${t("cgSelectPatient", "Patient")} ${patient.patient_id}`;
                  const relationship = caregiverRelationshipLabel(patient.relationship, t);
                  return (
                    <li
                      className="grid min-w-0 gap-x-6 gap-y-4 px-panel py-4 @2xl/people:grid-cols-[minmax(0,1fr)_auto] @2xl/people:items-center"
                      data-caregiver-patient={patient.patient_id}
                      key={patient.patient_id}
                    >
                      <div className="flex min-w-0 items-start gap-3">
                        <Avatar className="size-10" name={name} />
                        <div className="grid min-w-0 gap-2">
                          <div className="grid min-w-0 gap-0.5">
                            <h3 className="text-foreground" translate="no">
                              {name}
                            </h3>
                            {/* A bare dash is the convention to the eye and silence to a screen reader. `Absent` is both. */}
                            <p className="m-0 text-paragraph-xs text-muted-foreground" data-relationship="">
                              {relationship ?? <Absent label={t("cgRelationshipNotRecorded", "Relationship not recorded")} />}
                            </p>
                          </div>
                          <PermissionFacts inline permissions={patient.permissions} />
                        </div>
                      </div>
                      <div className="flex flex-wrap gap-2 *:flex-1 @2xl/people:justify-end @2xl/people:*:flex-none">
                        {patient.permissions?.can_view_exercises ? (
                          <LinkButton href={`/dashboard/caregiver-plan?patient=${patient.patient_id}`} size="sm" variant="outline">
                            {t("cgLogToday", "Log today's exercises")}
                            <ArrowRight aria-hidden="true" className="size-4" />
                          </LinkButton>
                        ) : null}
                        {patient.permissions?.can_view_progress ? (
                          <LinkButton href="/dashboard/caregiver-progress" size="sm" variant="secondary">
                            <LineChart aria-hidden="true" className="size-4" />
                            {t("menuProgress", "Progress")}
                          </LinkButton>
                        ) : null}
                      </div>
                    </li>
                  );
                })}
              </WbList>
            </WbBody>
          </WbCard>

          <WhatToDoCard />
        </div>
      </div>
    </div>
  );
}

/** What to do with an alert — on the overview, whatever the day holds. The
    emergency call button and "call an ambulance" sentence were removed (owner
    decision 2026-10-08): emergency instructions are clinical safety content
    UzCure does not hardcode. */
function WhatToDoCard() {
  const { lang, t } = useLanguage();
  const copy = communityCareCopy[lang];
  return (
    <WbCard aria-labelledby="caregiver-what-to-do-title" as="aside">
      <WbHeader title={copy.whatToDoTitle} titleId="caregiver-what-to-do-title" />
      <WbBody className="grid content-start gap-3">
        <p className="m-0 text-paragraph-sm text-foreground">{copy.whatToDoBody}</p>
      </WbBody>
      <WbFooter className="grid gap-2">
        <LinkButton className="w-full" href="/dashboard/caregiver-red-flags" size="sm" variant="secondary">
          <ShieldAlert aria-hidden="true" className="size-4" />
          {t("menuRedFlags", "Red flags")}
        </LinkButton>
      </WbFooter>
    </WbCard>
  );
}
