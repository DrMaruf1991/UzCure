"use client";

import { useState } from "react";
import { KeyRound, Palette, UserRound } from "lucide-react";

import { DoctorSettingsGate } from "@/components/doctor-settings-gate";
import { PatientSettingsGate } from "@/components/patient-settings-gate";
import { workspaceLabel } from "@/components/uz/nav";
import { workspaceForSessionRole, type WorkspaceRole } from "@/lib/role-route";
import { useSession } from "@/components/uz/session";
import { Badge } from "@/components/uz/primitives";
import { ErrorState } from "@/components/uz/states";
import { useLanguage } from "@/lib/i18n";
import { settingsCopy } from "@/lib/settings-copy";
import { useRead } from "@/lib/use-read";
import { SettingsLayout, SettingsPanel, useSettingsTab, type SettingsTab } from "@/components/uz/settings/settings-layout";
import { AppearanceSections, PersonalDetails, ProfileIdentity, SecuritySections, type AccountProfile } from "@/components/uz/settings/settings-sections";

/**
 * `/dashboard/settings` is deliberately shared by every workspace. The shell
 * already proves the session; this gate must therefore choose its content from
 * that same verified role instead of silently falling back to doctor-only data.
 *
 * Role aliases resolve through workspaceForSessionRole in lib/role-route — the
 * one resolver the navigation shell uses — so `physician` reaches doctor settings and
 * `system_admin` reaches the administrator's, instead of this file keeping a
 * second, shorter alias list that could drift from the shell's (NAV-105).
 */
export function resolveSettingsSurface(sessionRole: string | null | undefined): "doctor" | "patient" | "workspace" | "unknown" {
  const workspace = workspaceForSessionRole(sessionRole);
  if (workspace === "doctor") return "doctor";
  if (workspace === "patient") return "patient";
  return workspace ? "workspace" : "unknown";
}

export function RoleSettingsGate() {
  const session = useSession();
  const surface = resolveSettingsSurface(session.role);
  if (surface === "doctor") return <DoctorSettingsGate />;
  if (surface === "patient") return <PatientSettingsGate />;
  return <WorkspaceAccountSettings workspaceRole={workspaceForSessionRole(session.role)} />;
}

type Tab = "profile" | "appearance" | "security";

const asProfile = (body: unknown) => body as AccountProfile;

/**
 * Settings for every workspace without a role-specific settings screen:
 * system admin, clinic admin, patronage nurse, GP and caregiver — Profile,
 * Appearance and Security tabs. The account facts and session controls come
 * from role-agnostic, owner-scoped endpoints (GET /auth/me, /auth/sessions);
 * nothing doctor-shaped — clinical notification tiers, MyHub digests — is
 * shown here.
 */
function WorkspaceAccountSettings({ workspaceRole }: { workspaceRole: WorkspaceRole | null }) {
  const { lang, t } = useLanguage();
  const copy = settingsCopy[lang];
  const [nonce, setNonce] = useState(0);
  const read = useRead(`me:${nonce}`, true, "/auth/me", asProfile);
  const profile = read?.state === "ready" ? read.value : null;

  const tabs: ReadonlyArray<SettingsTab<Tab>> = [
    { value: "profile", label: copy.tabProfile, hint: copy.tabProfileHint, icon: <UserRound /> },
    { value: "appearance", label: copy.tabAppearance, hint: copy.tabAppearanceHint, icon: <Palette /> },
    { value: "security", label: copy.tabSecurity, hint: copy.tabSecurityHint, icon: <KeyRound /> },
  ];
  const [tab, setTab] = useSettingsTab(tabs);

  /* Session roles are API identifiers, not user-facing labels. Using `role`
     here rendered English identifiers such as "nurse" inside fully localized
     Russian and Uzbek headings. Normalize aliases first, then resolve the
     one shared workspace label registry used by the navigation shell. */
  const workspace = workspaceRole
    ? t(workspaceLabel[workspaceRole].i18nKey, workspaceLabel[workspaceRole].label)
    : t("roleSetUnknownWorkspace", "your workspace");
  const notProvided = t("commonNotProvided", "Not provided");

  return (
    <section aria-labelledby="workspace-settings-title">
      <SettingsLayout
        label={copy.sectionsLabel}
        tabs={tabs}
        value={tab}
        onValueChange={setTab}
        /* "Role-specific clinical preferences remain protected until their
           authenticated write path is verified" described the implementation,
           not the reader's situation. What is true for them is simpler: their
           care organisation manages those settings. The heading keeps its id:
           e2e/shared-settings-role-resolution reads the localized workspace
           name from #workspace-settings-title. */
        title={t("roleSetTitle", "Preferences for {workspace}").replace("{workspace}", workspace)}
        titleId="workspace-settings-title"
        description={t("roleSetDeviceScope", "Language, appearance, and reading preferences apply only on this device. Role-specific clinical preferences are managed by your care organisation.")}
      >
        <SettingsPanel value="profile">
          {read?.state === "failed" || read?.state === "unavailable" ? (
            <ErrorState
              heading={t("roleSetProfileError", "Your account details could not be loaded.")}
              body={t("sharedStateLoadErrorDescription", "The information is unavailable right now. Please try again.")}
              onRetry={() => setNonce((value) => value + 1)}
            />
          ) : (
            /* The profile name is the first h3 on this page:
               e2e/shared-settings-localization.spec.ts reads it by `main h3`. */
            <>
              <ProfileIdentity
                profile={profile}
                loading={!read}
                workspace={workspace}
                detail={profile ? `${t("mdtClinic", "Clinic")}: ${profile.current_clinic_name || notProvided}` : null}
                badges={
                  profile ? (
                    <Badge dot tone={profile.has_clinic_access ? "success" : "neutral"}>
                      {profile.has_clinic_access ? t("docSetAccessActive", "Access active") : t("docSetAccessNone", "No active access")}
                    </Badge>
                  ) : null
                }
              />
              <PersonalDetails profile={profile} workspace={workspace} />
            </>
          )}
        </SettingsPanel>
        <SettingsPanel value="appearance">
          <AppearanceSections />
        </SettingsPanel>
        <SettingsPanel value="security">
          <SecuritySections />
        </SettingsPanel>
      </SettingsLayout>
    </section>
  );
}
