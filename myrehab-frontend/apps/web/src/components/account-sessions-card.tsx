"use client";

/**
 * The signed-in sessions of the current account, with a way to end them.
 *
 * WHY THIS IS ITS OWN COMPONENT. It lived inside DoctorSettingsGate, so the
 * shared /dashboard/settings route gave every other workspace — system admin,
 * clinic admin, nurse, GP, caregiver — no way to see or end a session, although
 * GET /auth/sessions, DELETE /auth/sessions/{id} and POST
 * /auth/sessions/revoke-others are owner-scoped and role-agnostic on the server
 * (auth.py). Account security is not a doctor preference; one card now serves
 * every role that reaches Settings.
 *
 * TWO DEFECTS FIXED WHILE MOVING IT. The label printed the backend's sign-in
 * method identifier verbatim ("password · Current") in every language, and a
 * successful sign-out reported "Preference saved." — the copy of a different
 * action. Both are now the sentence for what actually happened.
 */

import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { ConfirmDialog } from "@/components/uz/confirm-dialog";
import { Monitor } from "lucide-react";

import { Badge, Button } from "@/components/uz/primitives";
import { SettingsCard } from "@/components/uz/settings/settings-layout";
import { Alert } from "@/components/uz/ui/alert";
import { WbFooter, WbList, WbListRow } from "@/components/uz/workbench";
import { counted } from "@/lib/i18n/counted";

export { SettingsCard };

export type AccountSession = {
  id?: number;
  is_current?: boolean;
  is_active?: boolean;
  device_info?: string | null;
  ip_address?: string | null;
  created_at?: string | null;
  last_seen_at?: string | null;
  expires_at?: string | null;
};

export type AccountSessionsPayload = { sessions?: AccountSession[]; active_count?: number };

type Translate = (key: string, fallback: string) => string;

const roleKeys: Record<string, [string, string]> = {
  doctor: ["roleDoctor", "Doctor"],
  nurse: ["roleNurse", "Patronage nurse"],
  caregiver: ["roleCaregiver", "Caregiver"],
  patient: ["rolePatient", "Patient"],
  clinic_admin: ["roleClinicAdmin", "Clinic admin"],
  admin: ["roleAdmin", "System admin"],
  gp: ["umRoleGp", "Family doctor"],
};

/** A browser family from the user agent — enough to tell two devices apart. */
function clientFamily(userAgent: string): string | null {
  if (/Edg\//.test(userAgent)) return "Edge";
  if (/Firefox\//.test(userAgent)) return "Firefox";
  if (/Chrome\//.test(userAgent)) return "Chrome";
  if (/Safari\//.test(userAgent)) return "Safari";
  return null;
}

/**
 * device_info is "<how the session began> | <user agent>" (auth.py:406). The
 * first part is one of three backend identifiers: `password`, `register`, or
 * `workspace:<role>`. Each resolves through the corpus; an identifier this
 * build does not know is shown de-snaked rather than invented.
 */
export function sessionDeviceLabel(session: AccountSession, t: Translate): string {
  const [rawKind = "", ...rest] = String(session.device_info || "").split("|");
  const kind = rawKind.trim();
  const client = clientFamily(rest.join("|"));
  let label: string;
  const workspace = /^workspace:([a-z_]+)(?::[a-z-]+)?$/i.exec(kind);
  if (workspace) {
    const entry = roleKeys[workspace[1].toLowerCase()];
    label = `${t("wsLabel", "Workspace")} · ${entry ? t(entry[0], entry[1]) : workspace[1].replaceAll("_", " ")}`;
  } else if (kind === "password") {
    label = t("settingsSessionPassword", "Password sign-in");
  } else if (kind === "register") {
    label = t("settingsSessionRegister", "Sign-in after registration");
  } else if (kind) {
    label = kind.replaceAll("_", " ");
  } else {
    label = String(session.ip_address || "").split(":")[0] || t("commonNotProvided", "Not provided");
  }
  return client ? `${label} · ${client}` : label;
}

export function AccountSessionsCard({ initial, description }: { initial?: AccountSessionsPayload | null; description?: string }) {
  const { t, lang } = useLanguage();
  const [payload, setPayload] = useState<AccountSessionsPayload | null>(initial ?? null);
  const [failed, setFailed] = useState(false);
  const [revoking, setRevoking] = useState<number | "others" | null>(null);
  const [confirm, setConfirm] = useState<number | "others" | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const [version, setVersion] = useState(initial === undefined ? 1 : 0);
  const refresh = useCallback(() => setVersion((value) => value + 1), []);

  /* Version 0 means the parent already supplied this account's sessions. */
  useEffect(() => {
    if (version === 0) return;
    let active = true;
    (async () => {
      try {
        const response = await apiFetch("/auth/sessions?limit=10");
        if (!response.ok) throw new Error(String(response.status));
        const next = (await response.json()) as AccountSessionsPayload;
        if (active) { setPayload(next); setFailed(false); }
      } catch {
        if (active) setFailed(true);
      }
    })();
    return () => { active = false; };
  }, [version]);

  async function revoke(target: number | "others") {
    setRevoking(target);
    setMessage(null);
    try {
      const response = target === "others"
        ? await apiFetch("/auth/sessions/revoke-others", { method: "POST" })
        : await apiFetch(`/auth/sessions/${target}`, { method: "DELETE" });
      if (!response.ok) throw new Error(String(response.status));
      refresh();
      setMessage(target === "others"
        ? t("settingsSessionsOthersEnded", "Every other session was signed out.")
        : t("settingsSessionEnded", "That session was signed out."));
    } catch {
      setMessage(t("settingsSessionEndFailed", "The session could not be signed out. Try again."));
    } finally {
      setRevoking(null);
    }
  }

  const active = (payload?.sessions ?? []).filter((session) => session.is_active);
  const others = active.filter((session) => !session.is_current);
  const total = payload?.active_count ?? active.length;
  const failedMessage = t("settingsSessionEndFailed", "The session could not be signed out. Try again.");

  return <SettingsCard
    aria-labelledby="account-sessions-title"
    bodyClassName="gap-0 p-0"
    description={description}
    eyebrow={payload ? <span className="tabular-nums">{total}</span> : null}
    title={t("docSetActiveSessions", "Active sessions")}
    titleId="account-sessions-title"
  >
    <ConfirmDialog
      body={confirm === "others"
        ? t("settingsSessionsConfirmOthersBody", "Every device except this one is signed out immediately and must sign in again.")
        : t("docSetConfirmRevokeBody", "That device is signed out immediately and must sign in again. Your current session is not affected.")}
      confirmLabel={confirm === "others" ? t("settingsSessionsRevokeOthers", "Log out everywhere else") : t("logout", "Log out")}
      onCancel={() => setConfirm(null)}
      onConfirm={() => { const target = confirm; setConfirm(null); if (target !== null) void revoke(target); }}
      open={confirm !== null}
      title={confirm === "others" ? t("settingsSessionsConfirmOthersTitle", "Sign out every other session?") : t("docSetConfirmRevokeTitle", "Sign this session out?")}
      tone="danger"
    />
    {/* The one status region of this card: e2e/shared-settings-role-resolution
        reads the sentence of what just happened from it. */}
    {message ? (
      <div className="px-panel pt-4">
        <Alert role="status" status={message === failedMessage ? "error" : "success"}>{message}</Alert>
      </div>
    ) : null}
    {failed ? <div className="p-panel"><Alert role="alert" status="error">{t("settingsSessionsLoadFailed", "Sessions could not be loaded. Nothing was signed out.")}</Alert></div> : null}
    {!payload && !failed ? (
      <div aria-busy="true" className="grid divide-y divide-line">
        {[0, 1].map((row) => (
          <div className="flex min-h-14 items-center gap-3 px-panel py-3" key={row}>
            <span className="uz-shimmer size-4 shrink-0 rounded-sm bg-weak" />
            <span className="grid flex-1 gap-2">
              <span className="uz-shimmer h-3 w-48 max-w-full rounded-sm bg-weak" />
              <span className="uz-shimmer h-3 w-32 max-w-full rounded-sm bg-weak" />
            </span>
          </div>
        ))}
      </div>
    ) : null}
    {active.length ? (
      <WbList>
        {active.map((session) => (
          /* `data-session-row` is the hook e2e/shared-settings-role-resolution.spec.ts
             finds a session's own Log out button by. */
          <WbListRow className="settings-session-row min-h-14 flex-wrap" data-session-row="" key={session.id ?? `${session.device_info}-${session.created_at}`}>
            <Monitor aria-hidden="true" className="size-4 shrink-0 text-soft-foreground" />
            <div className="grid min-w-0 flex-1 basis-48 gap-1">
              <span className="flex flex-wrap items-center gap-2 text-label-sm text-foreground">
                {sessionDeviceLabel(session, t)}
                {session.is_current ? <Badge dot tone="success">{t("current", "Current")}</Badge> : null}
              </span>
              <span className="text-paragraph-xs text-muted-foreground">{t("settingsSessionLastActive", "Last active")}: {seenAt(session.last_seen_at, lang, t)}</span>
            </div>
            {session.is_current || typeof session.id !== "number" ? null : (
              <Button disabled={revoking !== null} onClick={() => setConfirm(session.id as number)} size="sm" variant="secondary">{t("logout", "Log out")}</Button>
            )}
          </WbListRow>
        ))}
      </WbList>
    ) : null}
    {total > active.length || others.length ? (
      <WbFooter className="justify-between">
        {total > active.length ? <p className="text-paragraph-xs text-muted-foreground">{counted(t, lang, "settingsSessionsShowingRecent", total, { shown: active.length })}</p> : <span />}
        {others.length ? (
          <Button disabled={revoking !== null} onClick={() => setConfirm("others")} size="sm" variant="danger-outline">{t("settingsSessionsRevokeOthers", "Log out everywhere else")}</Button>
        ) : null}
      </WbFooter>
    ) : null}
  </SettingsCard>;
}

function seenAt(value: string | null | undefined, lang: LanguageCode, t: Translate): string {
  return formatDateTime(lang, value, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })
    || t("commonNotSet", "Not set");
}
