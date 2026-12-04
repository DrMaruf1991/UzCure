"use client";

/**
 * The Settings sections every workspace shares: who the account is
 * (Profile), how the workspace looks on this device (Appearance), and how
 * the account is protected (Security). Role-specific sections — a doctor's
 * clinic and notification choices — are composed next to these by the
 * role's own settings gate.
 */
import { useId, type ReactNode } from "react";
import { KeyRound } from "lucide-react";

import { useLanguage, LANGUAGES } from "@/lib/i18n";
import { settingsCopy } from "@/lib/settings-copy";
import { setTextSize, setThemePreference, useTextSize, useThemePreference, type TextSize } from "@/lib/device-preferences";
import { AccountSessionsCard, type AccountSessionsPayload } from "@/components/account-sessions-card";
import { Badge, LinkButton } from "@/components/uz/primitives";
import { ChoiceCards, SegmentedControl, Switch } from "@/components/uz/ui/choice";
import { WbIdentity } from "@/components/uz/workbench";
import { cn } from "@/lib/utils";
import { SettingsRow, SettingsSection } from "./settings-layout";

export type AccountProfile = {
  full_name?: string | null;
  phone?: string | null;
  phone_verified?: boolean;
  onboarding_completed?: boolean;
  current_clinic_id?: number | null;
  current_clinic_name?: string | null;
  has_clinic_access?: boolean;
  is_doctor_verified?: boolean | null;
};

/**
 * The account's face, as the workbench identity bar: avatar, the name (the
 * page's first h3 — e2e/shared-settings-localization.spec.ts reads it by
 * `main h3`), one meta line (workspace · clinic) and up to two badges.
 */
export function ProfileIdentity({
  profile,
  loading,
  workspace,
  detail,
  badges,
}: {
  profile: AccountProfile | null;
  loading?: boolean;
  workspace: string;
  /** A second fact for the meta line (the clinic the account works in). */
  detail?: string | null;
  badges?: ReactNode;
}) {
  const { t } = useLanguage();
  const name = profile ? profile.full_name || t("commonNotProvided", "Not provided") : "—";
  return (
    <WbIdentity
      aria-busy={loading || undefined}
      badges={badges}
      level={3}
      meta={[workspace, detail].filter(Boolean).join(" · ")}
      name={name}
    />
  );
}

/** Name, phone and profile state, as the account records them. */
export function PersonalDetails({ profile, workspace }: { profile: AccountProfile | null; workspace: string }) {
  const { lang, t } = useLanguage();
  const copy = settingsCopy[lang];
  const notProvided = t("commonNotProvided", "Not provided");
  const value = (text: string | null | undefined) => (profile ? text || notProvided : "—");
  return (
    <SettingsSection title={copy.personalTitle} description={copy.personalDescription}>
      <SettingsRow label={copy.fullName}>
        <span translate="no">{value(profile?.full_name)}</span>
      </SettingsRow>
      <SettingsRow label={copy.phone}>
        <span className="flex flex-wrap items-center gap-2">
          <span className="tabular-nums" translate="no">
            {value(profile?.phone)}
          </span>
          {profile && typeof profile.phone_verified === "boolean" ? (
            <Badge dot tone={profile.phone_verified ? "success" : "warning"}>
              {t("docSetPhoneVerified", "Phone verified")}: {profile.phone_verified ? t("commonYes", "Yes") : t("commonNo", "No")}
            </Badge>
          ) : null}
        </span>
      </SettingsRow>
      <SettingsRow label={copy.role}>{workspace}</SettingsRow>
      {profile && typeof profile.onboarding_completed === "boolean" ? (
        <SettingsRow label={copy.profileStatus}>
          <Badge dot tone={profile.onboarding_completed ? "success" : "warning"}>
            {profile.onboarding_completed ? t("docSetProfileReady", "Ready") : t("docSetProfileIncomplete", "Incomplete")}
          </Badge>
        </SettingsRow>
      ) : null}
    </SettingsSection>
  );
}

/** Language, theme and text size — this device only, applied at once. */
export function AppearanceSections() {
  const { lang, setLanguage } = useLanguage();
  const copy = settingsCopy[lang];
  const theme = useThemePreference();
  const textSize = useTextSize();
  return (
    <SettingsSection title={copy.tabAppearance} description={copy.deviceOnly}>
      <SettingsRow label={copy.languageTitle} description={copy.languageDescription} className="@xl:items-start">
        <ChoiceCards
          label={copy.languageTitle}
          value={lang}
          onChange={(next) => setLanguage(next)}
          className="sm:grid-cols-2 xl:grid-cols-2"
          options={LANGUAGES.map((entry) => ({ value: entry.code, label: entry.label, lang: entry.code, description: entry.short }))}
        />
      </SettingsRow>
      <SettingsRow label={copy.themeTitle} description={copy.themeDescription} className="@xl:items-start">
        <ChoiceCards
          label={copy.themeTitle}
          value={theme}
          onChange={(next) => setThemePreference(next)}
          className="sm:grid-cols-3 xl:grid-cols-3"
          options={[
            { value: "light", label: copy.themeLight, preview: <ThemePreview mode="light" /> },
            { value: "dark", label: copy.themeDark, preview: <ThemePreview mode="dark" /> },
            { value: "system", label: copy.themeSystem, preview: <ThemePreview mode="system" /> },
          ]}
        />
      </SettingsRow>
      <SettingsRow label={copy.textSizeTitle} description={copy.textSizeDescription}>
        <SegmentedControl<"normal" | "large" | "xlarge">
          label={copy.textSizeTitle}
          value={textSize === "large" ? "large" : textSize === "xlarge" ? "xlarge" : "normal"}
          onChange={(next) => setTextSize((next === "normal" ? "" : next) as TextSize)}
          className="max-w-md"
          options={[
            { value: "normal", label: copy.textNormal },
            { value: "large", label: copy.textLarge },
            { value: "xlarge", label: copy.textXLarge },
          ]}
        />
      </SettingsRow>
    </SettingsSection>
  );
}

/* A miniature workspace in each theme's own surfaces. The dark one is drawn
   with the dark palette whatever the page's theme, so the choice is visible
   before it is made; "system" shows both halves. */
function ThemePreview({ mode }: { mode: "light" | "dark" | "system" }) {
  const pane = (dark: boolean, className?: string) => (
    <span data-theme={dark ? "dark" : "light"} className={cn("uz-theme-swatch grid grid-cols-[1.75rem_1fr] gap-2 bg-background p-2", className)}>
      <span className="grid content-start gap-1 rounded-sm bg-surface-1 p-1 ring-1 ring-line ring-inset">
        <span className="h-1.5 rounded-full bg-primary" />
        <span className="h-1 rounded-full bg-line-strong" />
        <span className="h-1 rounded-full bg-line-strong" />
      </span>
      <span className="grid content-start gap-2">
        <span className="h-2 w-3/5 rounded-full bg-foreground/80" />
        <span className="grid grid-cols-3 gap-1">
          {[0, 1, 2].map((i) => (
            <span key={i} className="h-5 rounded-sm bg-surface-1 ring-1 ring-line ring-inset" />
          ))}
        </span>
        <span className="h-6 rounded-sm bg-surface-1 ring-1 ring-line ring-inset" />
      </span>
    </span>
  );
  return (
    <span aria-hidden="true" className="grid h-24 overflow-hidden rounded-md ring-1 ring-line ring-inset">
      {mode === "system" ? (
        <span className="grid grid-cols-2">
          {pane(false)}
          {pane(true)}
        </span>
      ) : (
        pane(mode === "dark")
      )}
    </span>
  );
}

/** Password and the signed-in devices. */
export function SecuritySections({ initialSessions }: { initialSessions?: AccountSessionsPayload | null }) {
  const { lang } = useLanguage();
  const copy = settingsCopy[lang];
  return (
    <>
      <SettingsSection
        title={copy.passwordTitle}
        description={copy.passwordDescription}
        action={
          <LinkButton href="/password-change" variant="secondary" size="sm">
            <KeyRound aria-hidden="true" className="size-4" />
            {copy.passwordAction}
          </LinkButton>
        }
      />
      <AccountSessionsCard initial={initialSessions} description={copy.sessionsDescription} />
    </>
  );
}

/**
 * A switch as a settings row: its name (the switch's label) and help on the
 * left, the switch in the control column. The name is a real <label>, so a
 * click on it toggles the switch and it is the switch's accessible name.
 */
export function SwitchRow({
  label,
  description,
  checked,
  disabled,
  onChange,
}: {
  label: string;
  description?: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
}) {
  const id = useId();
  return (
    /* Below the two-column width the switch stays on its label's line, at the
       end, instead of dropping under it. */
    <SettingsRow className="grid-cols-[minmax(0,1fr)_auto] items-center" label={<label htmlFor={id} className="cursor-pointer">{label}</label>} description={description}>
      <span className="flex min-h-10 items-center">
        <Switch id={id} checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      </span>
    </SettingsRow>
  );
}
