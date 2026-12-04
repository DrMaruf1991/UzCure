"use client";

/**
 * A doctor's Settings, in ordered tabs: Profile · Clinic · Notifications ·
 * Appearance · Security. Each tab reads only what it shows, independently,
 * so a slow preferences endpoint never blanks the profile (it used to: one
 * Promise.all of three requests held the whole page on a loading card).
 */
import { useCallback, useState } from "react";
import { Bell, Building2, KeyRound, Palette, ShieldCheck, UserRound } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { settingsCopy } from "@/lib/settings-copy";
import { useRead } from "@/lib/use-read";
import { useSession } from "@/components/uz/session";
import { workspaceGateState } from "@/components/uz/workspace-gate";
import { workspaceLabel } from "@/components/uz/nav";
import { DoctorClinicMembershipsCard } from "@/components/doctor-clinic-memberships-card";
import { Badge } from "@/components/uz/primitives";
import { ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { TimePicker } from "@/components/uz/ui/field";
import { SettingsLayout, SettingsPanel, SettingsRow, SettingsSection, SettingsSkeleton, useSettingsTab, type SettingsTab } from "@/components/uz/settings/settings-layout";
import {
  AppearanceSections,
  PersonalDetails,
  ProfileIdentity,
  SecuritySections,
  SwitchRow,
  type AccountProfile,
} from "@/components/uz/settings/settings-sections";

type Profile = AccountProfile & { id?: number; role?: string; current_clinic_slug?: string | null; membership_status?: string | null };

type Preferences = {
  push_enabled: boolean;
  task_reminders: boolean;
  doctor_messages: boolean;
  push_token_linked: boolean;
  push_platform?: string | null;
  tier1_enabled: boolean;
  tier2_enabled: boolean;
  tier3_enabled: boolean;
  tier4_enabled: boolean;
  digest_morning_time?: string | null;
  digest_evening_time?: string | null;
  mute_news: boolean;
  mute_clinical_cases: boolean;
  mute_eb_digest: boolean;
  mute_documentation: boolean;
  mute_expiration: boolean;
  quiet_hours_start?: string | null;
  quiet_hours_end?: string | null;
  push_web?: boolean;
  push_mobile?: boolean;
  bundle_per_patient?: boolean;
  daily_push_cap?: number | null;
};

type Tab = "profile" | "clinic" | "notifications" | "appearance" | "security";

// These returned fixed Uzbek from inside expressions, so no text-node scan could
// reach them and check-hardcoded-copy.mjs reported this file clean. The live
// Chrome pass found them because it reads what the page actually renders:
// /dashboard/settings showed "Shifokor tasdiqlangan / Ha" and "TINCH VAQT /
// Belgilanmagan" to English and Russian doctors. They now take the translator.
type Translate = (key: string, fallback: string) => string;

function yesNo(t: Translate, value?: boolean | null) {
  return value ? t("commonYes", "Yes") : t("commonNo", "No");
}

const asProfile = (body: unknown) => body as Profile;
const asPreferences = (body: unknown) => body as Preferences;

export function DoctorSettingsGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = settingsCopy[lang];
  const gate = workspaceGateState(session, "doctor");
  const [nonce, setNonce] = useState(0);
  const profileRead = useRead(`me:${nonce}`, gate === "ready", "/auth/me", asProfile);

  const tabs: ReadonlyArray<SettingsTab<Tab>> = [
    { value: "profile", label: copy.tabProfile, hint: copy.tabProfileHint, icon: <UserRound /> },
    { value: "clinic", label: copy.tabClinic, hint: copy.tabClinicHint, icon: <Building2 /> },
    { value: "notifications", label: copy.tabNotifications, hint: copy.tabNotificationsHint, icon: <Bell /> },
    { value: "appearance", label: copy.tabAppearance, hint: copy.tabAppearanceHint, icon: <Palette /> },
    { value: "security", label: copy.tabSecurity, hint: copy.tabSecurityHint, icon: <KeyRound /> },
  ];
  const [tab, setTab] = useSettingsTab(tabs);

  if (gate === "loading") return <SettingsSkeleton label={t("docSetLoading", "Loading protected account settings")} rows={4} withNav />;
  if (gate === "signed-out" || profileRead?.state === "unavailable")
    return <SignedOutState description={t("docSetSignedOut", "Sign in before account profile, notification preferences, or session records are requested.")} />;
  if (gate === "forbidden") return <ForbiddenState description={t("docSetForbidden", "Your current role cannot open doctor-scoped profile and preference settings.")} />;
  if (gate === "error") return <ErrorState onRetry={() => window.location.reload()} />;

  const profile = profileRead?.state === "ready" ? profileRead.value : null;
  const workspace = t(workspaceLabel.doctor.i18nKey, workspaceLabel.doctor.label);
  const notProvided = t("commonNotProvided", "Not provided");

  return (
    <SettingsLayout
      label={copy.sectionsLabel}
      tabs={tabs}
      value={tab}
      onValueChange={setTab}
      /* "Doctor settings" is the text e2e/shared-settings-role-resolution
         reads to know the doctor surface rendered. */
      title={t("docSetEyebrow", "Doctor settings")}
      description={t("docSetReadyBody", "Your profile, clinic access status, and personal notification choices.")}
    >
      <SettingsPanel value="profile">
        {profileRead?.state === "failed" ? (
          <ErrorState
            heading={t("docSetErrorTitle", "We could not load account settings.")}
            body={t("docSetErrorBody", "No cached, demo, or substitute settings were used. Try again when the account service is available.")}
            onRetry={() => setNonce((value) => value + 1)}
          />
        ) : (
          <>
            <ProfileIdentity
              profile={profile}
              loading={!profileRead}
              workspace={workspace}
              detail={profile?.current_clinic_name}
              badges={
                profile ? (
                  <Badge dot tone={profile.is_doctor_verified ? "success" : "warning"}>
                    {t("docSetVerified", "Doctor verified")}: {yesNo(t, profile.is_doctor_verified)}
                  </Badge>
                ) : null
              }
            />
            <PersonalDetails profile={profile} workspace={workspace} />
            <SettingsSection title={copy.verificationTitle} description={copy.verificationDescription}>
              <SettingsRow label={t("docSetVerified", "Doctor verified")}>
                {profile ? (
                  <Badge dot tone={profile.is_doctor_verified ? "success" : "warning"}>
                    <ShieldCheck aria-hidden="true" className="size-3.5" />
                    {yesNo(t, profile.is_doctor_verified)}
                  </Badge>
                ) : (
                  "—"
                )}
              </SettingsRow>
              <SettingsRow label={t("docSetClinicAccess", "Clinic access")}>
                {profile ? <Badge dot tone={profile.has_clinic_access ? "success" : "warning"}>{yesNo(t, profile.has_clinic_access)}</Badge> : "—"}
              </SettingsRow>
            </SettingsSection>
          </>
        )}
      </SettingsPanel>

      <SettingsPanel value="clinic">
        <SettingsSection title={copy.currentClinicTitle} description={copy.currentClinicDescription}>
          <SettingsRow label={t("mdtClinic", "Clinic")}>{profile ? profile.current_clinic_name || notProvided : "—"}</SettingsRow>
          <SettingsRow label={t("docSetClinicNumber", "Clinic number")}>
            <span className="tabular-nums">{profile ? (profile.current_clinic_id ?? notProvided) : "—"}</span>
          </SettingsRow>
          <SettingsRow label={t("docSetClinicAccess", "Clinic access")}>
            {profile ? (
              <Badge dot tone={profile.has_clinic_access ? "success" : "neutral"}>
                {profile.has_clinic_access ? t("docSetAccessActive", "Access active") : t("docSetAccessNone", "No active access")}
              </Badge>
            ) : (
              "—"
            )}
          </SettingsRow>
        </SettingsSection>
        <DoctorClinicMembershipsCard onMembershipChanged={() => setNonce((value) => value + 1)} />
      </SettingsPanel>

      <SettingsPanel value="notifications">
        <DoctorNotificationSections enabled={gate === "ready"} />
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

/**
 * The page displayed every one of these preferences and offered no way to
 * change any of them — measured live as 0 editable controls, while stating
 * "Quiet hours: Not set", which a clinician could therefore never set. The
 * write path already existed: PUT /api/notifications/preferences accepts
 * exactly these fields. Nothing new is needed on the server.
 */
function DoctorNotificationSections({ enabled }: { enabled: boolean }) {
  const { lang, t } = useLanguage();
  const copy = settingsCopy[lang];
  const [nonce, setNonce] = useState(0);
  const read = useRead(`prefs:${nonce}`, enabled, "/notifications/preferences", asPreferences);
  // Local edits over the server's answer: optimistic, then confirmed.
  const [overrides, setOverrides] = useState<Partial<Preferences>>({});
  const [savingField, setSavingField] = useState<string | null>(null);
  const [saveMessage, setSaveMessage] = useState<{ tone: "success" | "error"; text: string } | null>(null);

  const server = read?.state === "ready" ? read.value : null;
  const preferences = server ? ({ ...server, ...overrides } as Preferences) : null;

  const savePreference = useCallback(
    async (field: string, patch: Partial<Preferences>) => {
      setSavingField(field);
      setSaveMessage(null);
      // The control moves at once, and reverts if the server refuses, so the
      // screen never claims a setting that did not save. Only the fields this
      // request carried are reverted: another field's save that succeeded in
      // the meantime must stay saved on screen (board final round, 14).
      const before = Object.fromEntries(Object.keys(patch).map((key) => [key, (overrides as Record<string, unknown>)[key]]));
      setOverrides((current) => ({ ...current, ...patch }));
      try {
        const response = await apiFetch("/notifications/preferences", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(patch),
        });
        if (!response.ok) throw new Error(String(response.status));
        setSaveMessage({ tone: "success", text: t("ptPrefSaved", "Preference saved.") });
      } catch {
        setOverrides((current) => {
          const next = { ...current } as Record<string, unknown>;
          for (const [key, value] of Object.entries(before)) {
            if (value === undefined) delete next[key];
            else next[key] = value;
          }
          return next as Partial<Preferences>;
        });
        setSaveMessage({ tone: "error", text: t("ptPrefSaveFailed", "Could not save. Please try again.") });
      } finally {
        setSavingField(null);
      }
    },
    [overrides, t],
  );

  if (!read) return <SettingsSkeleton label={t("docSetLoading", "Loading protected account settings")} rows={3} />;
  if (read.state !== "ready" || !preferences)
    return (
      <ErrorState
        heading={t("docSetErrorTitle", "We could not load account settings.")}
        body={t("docSetErrorBody", "No cached, demo, or substitute settings were used. Try again when the account service is available.")}
        onRetry={() => {
          setOverrides({});
          setNonce((value) => value + 1);
        }}
      />
    );

  /** Time columns come back as HH:MM:SS; the time picker takes HH:MM. */
  const asTimeValue = (v: string | null | undefined) => (v ? String(v).slice(0, 5) : "");
  const notificationToggles = [
    ["push_enabled", t("ptNotifTitle", "Notifications")],
    ["doctor_messages", t("ptSetDoctorMessages", "Doctor messages")],
    ["task_reminders", t("docSetTasks", "Tasks")],
  ] as const;
  const timeFields = [
    ["quiet_hours_start", t("ptSetQuietHours", "Quiet hours") + " — " + t("settingsQuietStart", "Start")],
    ["quiet_hours_end", t("ptSetQuietHours", "Quiet hours") + " — " + t("settingsQuietEnd", "End")],
    ["digest_morning_time", t("docSetMorningDigest", "Morning digest")],
    ["digest_evening_time", t("docSetEveningDigest", "Evening digest")],
  ] as const;
  const learningMutes = [
    ["mute_news", t("docSetLearningNews", "News")],
    ["mute_clinical_cases", t("docSetLearningCases", "Clinical cases")],
    ["mute_eb_digest", t("docSetLearningEvidence", "Evidence updates")],
  ] as const;

  return (
    <>
      {saveMessage ? (
        <Alert role="status" status={saveMessage.tone} size="small" onDismiss={() => setSaveMessage(null)}>
          {saveMessage.text}
        </Alert>
      ) : null}
      <SettingsSection
        title={t("docSetClinicalMessages", "Clinical messages and reminders")}
        description={copy.channelsDescription}
      >
        {notificationToggles.map(([field, label]) => (
          <SwitchRow
            key={field}
            label={label}
            checked={Boolean(preferences[field])}
            disabled={savingField === field}
            onChange={(checked) => void savePreference(field, { [field]: checked })}
          />
        ))}
        <SettingsRow label={t("docSetDailyCap", "Daily limit")}>
          <span className="tabular-nums">{preferences.daily_push_cap ?? t("commonNotSet", "Not set")}</span>
        </SettingsRow>
      </SettingsSection>

      <SettingsSection title={copy.scheduleTitle} description={copy.scheduleDescription}>
        {timeFields.map(([field, label]) => (
          <SettingsRow key={field} className="grid-cols-[minmax(0,1fr)_auto] items-center" label={<label htmlFor={`docset-${field}`}>{label}</label>}>
            <TimePicker
              id={`docset-${field}`}
              className="w-36"
              disabled={savingField === field}
              onChange={(event) => void savePreference(field, { [field]: event.target.value || null })}
              value={asTimeValue(preferences[field])}
            />
          </SettingsRow>
        ))}
      </SettingsSection>

      <SettingsSection
        aria-labelledby="docset-learning-title"
        eyebrow="MyHub"
        title={t("docSetLearningTitle", "Learning in your digest")}
        titleId="docset-learning-title"
        description={t("docSetLearningBody", "News, clinical cases and evidence updates are collected into your morning and evening digests. They never arrive as clinical alerts, and these switches do not change clinical alerts.")}
      >
        <SwitchRow
          label={t("docSetLearningAll", "Learning content in digests")}
          checked={Boolean(preferences.tier4_enabled)}
          disabled={savingField === "tier4_enabled"}
          onChange={(checked) => void savePreference("tier4_enabled", { tier4_enabled: checked })}
        />
        {learningMutes.map(([field, label]) => (
          <SwitchRow
            key={field}
            label={label}
            checked={!preferences[field]}
            disabled={savingField === field || !preferences.tier4_enabled}
            onChange={(checked) => void savePreference(field, { [field]: !checked })}
          />
        ))}
      </SettingsSection>
    </>
  );
}
