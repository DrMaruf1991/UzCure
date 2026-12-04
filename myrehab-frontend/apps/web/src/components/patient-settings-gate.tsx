"use client";

/**
 * A patient's Settings — on the shared /dashboard/settings route and on
 * /dashboard/patient-settings — in ordered tabs: Profile · Notifications ·
 * Appearance · Security. Profile is the patient's own record and care team
 * (uz/patient-profile.tsx). The notification preferences are
 * shown as the account holds them; a patient changes them in the mobile app,
 * so this page says "view only" rather than offering controls that would not
 * save.
 */
import { useState } from "react";
import { Bell, KeyRound, Palette, UserRound } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { settingsCopy } from "@/lib/settings-copy";
import { sharedUiCopy } from "@/lib/shared-ui-copy";
import { useRead } from "@/lib/use-read";
import { useSession } from "@/components/uz/session";
import { workspaceGateState } from "@/components/uz/workspace-gate";
import { workspaceLabel } from "@/components/uz/nav";
import { Badge } from "@/components/uz/primitives";
import { ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { SettingsLayout, SettingsPanel, SettingsRow, SettingsSection, SettingsSkeleton, useSettingsTab, type SettingsTab } from "@/components/uz/settings/settings-layout";
import { AppearanceSections, SecuritySections, type AccountProfile } from "@/components/uz/settings/settings-sections";
import { PatientProfile } from "@/components/uz/patient-profile";

type Preferences = { push_enabled: boolean; task_reminders: boolean; doctor_messages: boolean; push_token_linked: boolean; quiet_hours_start?: string | null; quiet_hours_end?: string | null };

type Tab = "profile" | "notifications" | "appearance" | "security";

const asProfile = (body: unknown) => body as AccountProfile;
const asPreferences = (body: unknown) => body as Preferences;

export function PatientSettingsGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = settingsCopy[lang];
  const shared = sharedUiCopy[lang];
  const gate = workspaceGateState(session, "patient");
  const [nonce, setNonce] = useState(0);
  const profileRead = useRead(`me:${nonce}`, gate === "ready", "/auth/me", asProfile);
  const prefsRead = useRead(`prefs:${nonce}`, gate === "ready", "/notifications/preferences", asPreferences);

  const tabs: ReadonlyArray<SettingsTab<Tab>> = [
    { value: "profile", label: copy.tabProfile, hint: copy.tabProfileHint, icon: <UserRound /> },
    { value: "notifications", label: copy.tabNotifications, hint: copy.tabNotificationsHint, icon: <Bell /> },
    { value: "appearance", label: copy.tabAppearance, hint: copy.tabAppearanceHint, icon: <Palette /> },
    { value: "security", label: copy.tabSecurity, hint: copy.tabSecurityHint, icon: <KeyRound /> },
  ];
  const [tab, setTab] = useSettingsTab(tabs);

  if (gate === "loading") return <SettingsSkeleton label={t("ptSetLoading", "Loading your preferences")} rows={4} withNav />;
  if (gate === "signed-out" || profileRead?.state === "unavailable") return <SignedOutState description={t("ptSetSignedOut", "Sign in securely to review your notification preferences.")} />;
  if (gate === "forbidden") return <ForbiddenState description={t("ptSetForbidden", "Your current role cannot open patient preferences.")} />;
  if (gate === "error") return <ErrorState onRetry={() => window.location.reload()} />;

  const profile = profileRead?.state === "ready" ? profileRead.value : null;
  const preferences = prefsRead?.state === "ready" ? prefsRead.value : null;
  const workspace = t(workspaceLabel.patient.i18nKey, workspaceLabel.patient.label);
  // This page told a patient "Read-only migration preview" and "Editing remains
  // protected until the authenticated save path is verified". A patient does not
  // know what an authenticated save path is, and "migration preview" describes
  // the project rather than their care. It now says the thing that is true for
  // them: these settings are shown, and cannot be changed here.
  const onOff = (value: boolean) => (
    <Badge dot tone={value ? "success" : "neutral"}>
      {value ? t("ptSetOn", "On") : t("ptSetOff", "Off")}
    </Badge>
  );
  const retry = () => setNonce((value) => value + 1);

  return (
    <SettingsLayout label={copy.sectionsLabel} tabs={tabs} value={tab} onValueChange={setTab} title={shared.accountTitle}>
      <SettingsPanel value="profile">
        {profileRead?.state === "failed" ? (
          <ErrorState heading={t("ptSetErrorTitle", "We could not load your settings.")} body={t("ptSetErrorBody", "Your preferences were not changed. Try again once the service responds.")} onRetry={retry} />
        ) : (
          /* The patient's own record and care team (GET /patients/me and
             /patients/me/doctors), with the account's verification facts. */
          <PatientProfile account={profile} workspace={workspace} />
        )}
      </SettingsPanel>

      <SettingsPanel value="notifications">
        {!prefsRead ? (
          <SettingsSkeleton label={t("ptSetLoading", "Loading your preferences")} rows={5} />
        ) : !preferences ? (
          <ErrorState heading={t("ptSetErrorTitle", "We could not load your settings.")} body={t("ptSetErrorBody", "Your preferences were not changed. Try again once the service responds.")} onRetry={retry} />
        ) : (
          <SettingsSection
            title={copy.tabNotifications}
            description={t("ptSetBody", "These preferences are shown from your account. They cannot be changed from this page.")}
            action={<Badge>{t("ptSetViewOnly", "View only")}</Badge>}
          >
            <SettingsRow label={t("ptSetPush", "Push notifications")}>{onOff(preferences.push_enabled)}</SettingsRow>
            <SettingsRow label={t("ptSetTasks", "Task reminders")}>{onOff(preferences.task_reminders)}</SettingsRow>
            <SettingsRow label={t("ptSetDoctorMessages", "Doctor messages")}>{onOff(preferences.doctor_messages)}</SettingsRow>
            <SettingsRow label={t("ptSetQuietHours", "Quiet hours")}>
              <span className="tabular-nums">
                {preferences.quiet_hours_start && preferences.quiet_hours_end
                  ? `${preferences.quiet_hours_start} ${t("ptSetTo", "to")} ${preferences.quiet_hours_end}`
                  : t("ptSetNotConfigured", "Not configured")}
              </span>
            </SettingsRow>
            <SettingsRow label={t("ptSetDeviceLink", "Device link")}>
              <Badge dot tone={preferences.push_token_linked ? "success" : "neutral"}>
                {preferences.push_token_linked ? t("ptFamilyLinked", "Linked") : t("ptSetNotConfigured", "Not configured")}
              </Badge>
            </SettingsRow>
          </SettingsSection>
        )}
      </SettingsPanel>

      <SettingsPanel value="appearance">
        <AppearanceSections />
      </SettingsPanel>

      <SettingsPanel value="security">
        <SecuritySections />
      </SettingsPanel>
    </SettingsLayout>
  );
}
