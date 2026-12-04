"use client";

/**
 * Patient Settings → Profile: who the patient is and who looks after them.
 *
 * Two endpoints, both previously fetched and discarded:
 *   GET /api/patients/me          PatientResponse: name, phone, diagnosis,
 *                                 doctor_name, primary_language
 *   GET /api/patients/me/doctors  PatientAssignedDoctorsResponse: the active
 *                                 assignments with specialty, role and
 *                                 verification state
 *
 * The care team is the answer to "who is looking after me", so a failure to
 * load it is reported rather than silently rendering an empty team.
 *
 * Rendered inside the Settings Profile tab (patient-settings-gate.tsx). Each
 * doctor is an <article> and nothing else on this tab is one:
 * e2e/patient-care-team-specialty.spec.ts counts `main article` as the team.
 */
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { BadgeCheck, Stethoscope, UsersRound } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { Avatar, Badge } from "./primitives";
import { EmptyState, ErrorState } from "./states";
import { Alert } from "./ui/alert";
import { WbCard, WbHeader, WbIdentity } from "./workbench";
import { SettingsRow, SettingsSkeleton } from "./settings/settings-layout";
import type { AccountProfile } from "./settings/settings-sections";
import { useLanguage } from "@/lib/i18n";
import { roleLabel } from "@/lib/i18n/enum";
import { useSpecialtyNames } from "@/lib/specialties";
import { settingsCopy } from "@/lib/settings-copy";
import { patientPagesCopy } from "@/lib/patient-pages-copy";

type PatientProfileData = {
  id?: number;
  name?: string | null;
  phone?: string | null;
  diagnosis?: string | null;
  doctor_name?: string | null;
  primary_language?: string | null;
};

type AssignedDoctor = {
  doctor_user_id: number;
  full_name?: string | null;
  specialty?: string | null;
  assignment_role?: string | null;
  assigned_at?: string | null;
  is_verified?: boolean;
};

type DoctorsResponse = { patient_id?: number; doctors?: AssignedDoctor[] | null };

const LANGUAGE_NAMES: Record<string, string> = {
  en: "English",
  ru: "Русский",
  uz: "O'zbekcha",
  "uz-Cyrl": "Ўзбекча",
};

/** The settings card (SettingsCard) on a <section>: an <article> here would
 *  be counted as a member of the care team. */
function ProfileCard({ title, description, meta, children, flush = false }: { title: ReactNode; description?: ReactNode; meta?: ReactNode; children: ReactNode; flush?: boolean }) {
  return (
    <WbCard>
      <WbHeader title={title} description={description} meta={meta} />
      <div className={flush ? "min-w-0 flex-1" : "@container grid min-w-0 flex-1 content-start gap-6 p-panel"}>{children}</div>
    </WbCard>
  );
}

export function PatientProfile({ account, workspace }: { /** GET /auth/me, when it has answered. */ account?: AccountProfile | null; workspace: string }) {
  const specialties = useSpecialtyNames();
  const { lang, t } = useLanguage();
  const copy = settingsCopy[lang];
  const own = patientPagesCopy[lang];
  const [nonce, setNonce] = useState(0);
  const [result, setResult] = useState<{
    nonce: number;
    profile: PatientProfileData | null;
    doctors: AssignedDoctor[] | null;
    doctorsFailed: boolean;
    failed: boolean;
  }>({ nonce: -1, profile: null, doctors: null, doctorsFailed: false, failed: false });
  const retry = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    let active = true;
    const request = nonce;
    (async () => {
      try {
        const [meResponse, doctorsResponse] = await Promise.all([
          apiFetch("/patients/me"),
          apiFetch("/patients/me/doctors").catch(() => null),
        ]);
        if (!meResponse.ok) throw new Error(`patients/me ${meResponse.status}`);
        const profile = (await meResponse.json()) as PatientProfileData;
        let doctors: AssignedDoctor[] | null = null;
        let doctorsFailed = true;
        if (doctorsResponse && doctorsResponse.ok) {
          const payload = (await doctorsResponse.json()) as DoctorsResponse;
          doctors = payload.doctors ?? [];
          doctorsFailed = false;
        }
        if (active) setResult({ nonce: request, profile, doctors, doctorsFailed, failed: false });
      } catch {
        if (active) setResult({ nonce: request, profile: null, doctors: null, doctorsFailed: true, failed: true });
      }
    })();
    return () => {
      active = false;
    };
  }, [nonce]);

  const settled = result.nonce === nonce;
  if (!settled) return <SettingsSkeleton label={t("ptProfileLoadingOwn", "Loading your profile")} rows={4} />;
  if (result.failed || !result.profile) return <ErrorState onRetry={retry} />;

  const profile = result.profile;
  const notProvided = t("commonNotProvided", "Not provided");
  const name = profile.name || account?.full_name || "";
  const doctors = result.doctors ?? [];
  // These labels rendered as fixed Uzbek to every reader. The live Chrome pass
  // saw "ISM / Test Patient / TELEFON" and "TIL / uz-cyrl" on a Russian
  // patient's own profile.
  const hasDetails = Boolean(profile.name || profile.phone || profile.diagnosis || profile.primary_language);

  return (
    <>
      {/* The account's face: who this is, which workspace, what is treated. */}
      <WbIdentity
        badges={
          account && typeof account.phone_verified === "boolean" ? (
            <Badge dot tone={account.phone_verified ? "success" : "warning"}>
              {t("docSetPhoneVerified", "Phone verified")}: {account.phone_verified ? t("commonYes", "Yes") : t("commonNo", "No")}
            </Badge>
          ) : null
        }
        level={3}
        meta={profile.diagnosis ? `${workspace} · ${profile.diagnosis}` : workspace}
        name={name || notProvided}
      />

      <ProfileCard title={t("ptProfileYourDetails", "Your details")} description={t("ptProfileReportWrong", "If anything is incorrect, tell your care team.")}>
        {hasDetails ? (
          <>
            {profile.name ? (
              <SettingsRow label={t("adminColName", "Name")}>
                <span translate="no">{profile.name}</span>
              </SettingsRow>
            ) : null}
            {profile.phone ? (
              <SettingsRow label={t("adminColPhone", "Phone")}>
                <span className="tabular-nums" translate="no">{profile.phone}</span>
              </SettingsRow>
            ) : null}
            {profile.diagnosis ? <SettingsRow label={t("planDiagnosis", "Diagnosis")}>{profile.diagnosis}</SettingsRow> : null}
            {profile.primary_language ? (
              <SettingsRow label={t("langLabel", "Language")}>{LANGUAGE_NAMES[profile.primary_language] ?? profile.primary_language}</SettingsRow>
            ) : null}
            <SettingsRow label={copy.role}>{workspace}</SettingsRow>
            {account && typeof account.onboarding_completed === "boolean" ? (
              <SettingsRow label={copy.profileStatus}>
                <Badge dot tone={account.onboarding_completed ? "success" : "warning"}>
                  {account.onboarding_completed ? t("docSetProfileReady", "Ready") : t("docSetProfileIncomplete", "Incomplete")}
                </Badge>
              </SettingsRow>
            ) : null}
          </>
        ) : (
          <EmptyState size="compact" icon={<UsersRound />} title={t("ptProfileNotFound", "No profile information was found for your account.")} />
        )}
      </ProfileCard>

      <ProfileCard
        flush
        title={t("ptTeleYourTeam", "Your care team")}
        description={own.careTeamDescription}
        meta={!result.doctorsFailed && doctors.length ? String(doctors.length) : undefined}
      >
        {result.doctorsFailed ? (
          <div className="p-panel">
            <Alert role="status" status="warning">{t("ptProfileTeamFailed", "Your care team could not be loaded right now. Please try again later.")}</Alert>
          </div>
        ) : doctors.length === 0 ? (
          <EmptyState
            size="inline"
            icon={<Stethoscope />}
            title={
              profile.doctor_name
                ? t("ptProfileDoctorNoLink", "Your records name {doctor}, but no active assignment was found.").replace("{doctor}", profile.doctor_name)
                : t("ptProfileNoDoctor", "No doctor is assigned to you yet.")
            }
          />
        ) : (
          <div className="grid divide-y divide-line">
            {doctors.map((doctor) => {
              /* The API sends the stored key, including the "unspecified"
                 sentinel of a doctor who never declared a specialty. Printed
                 raw, a patient read "unspecified" under their doctor's name in
                 every language. specialties.label() translates a key and
                 returns null for a sentinel. */
              const specialty = specialties.label(doctor.specialty);
              return (
                <article key={doctor.doctor_user_id} className="flex min-h-16 flex-wrap items-center gap-3 px-panel py-3" data-care-team-doctor={doctor.doctor_user_id}>
                  <Avatar name={doctor.full_name ?? t("roleDoctor", "Doctor")} className="size-10" />
                  <div className="grid min-w-0 flex-1 basis-48 gap-1">
                    <p className="flex flex-wrap items-center gap-2 text-label-sm break-words text-foreground">
                      <span translate="no">{doctor.full_name ?? t("ptProfileAssignedDoctor", "Assigned doctor")}</span>
                      {doctor.is_verified ? (
                        <Badge tone="success">
                          <BadgeCheck aria-hidden="true" className="size-3.5" />
                          {t("ptProfileVerified", "Verified")}
                        </Badge>
                      ) : null}
                    </p>
                    {specialty ? <p className="text-paragraph-xs text-muted-foreground">{specialty}</p> : null}
                  </div>
                  {doctor.assignment_role ? (
                    <Badge tone={doctor.assignment_role === "primary" ? "brand" : "neutral"}>
                      <span className="inline-block first-letter:uppercase">{roleLabel(doctor.assignment_role, t)}</span>
                    </Badge>
                  ) : null}
                </article>
              );
            })}
          </div>
        )}
      </ProfileCard>
    </>
  );
}
