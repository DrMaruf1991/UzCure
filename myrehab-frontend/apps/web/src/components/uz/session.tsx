"use client";

/**
 * One session fetch per workspace mount, shared by the shell and every panel.
 *
 * Before this, each route re-implemented the same sequence: call
 * /auth/session-context, branch on 401/403, then fetch its own data. That put
 * the authorisation decision in twenty places, so a route could disagree with
 * the shell about whether the user was signed in. The decision lives here now;
 * panels consume the result and own only their own data.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { announcePasswordChangeRequired, apiFetch, rememberCsrfToken, sessionEndingEvent } from "@/lib/api";
import { adoptAccountLanguage } from "@/lib/i18n";
import { responseRetryAfterMs } from "@/lib/use-job-poll";

export type SessionStatus = "loading" | "signed-out" | "ready" | "error";

/** sessionStorage flag: the last session ended mid-use (a 401 the refresh could not recover). */
export const SESSION_ENDED_KEY = "uz.session-ended";
/** sessionStorage prefix of an unsaved plan editor draft kept across an expired
    session, for the account that wrote it (plan-section-editor.tsx); removed on
    sign-out (lib/clinical-drafts.ts). */
export { PLAN_DRAFT_PREFIX } from "@/lib/clinical-drafts";

export type SessionContextValue = {
  status: SessionStatus;
  role: string | null;
  userId: number | null;
  displayName: string | null;
  clinicSlug: string | null;
  readOnly: boolean;
  /** Session opened from the public "explore a workspace" buttons, with no credentials. */
  isWorkspaceDemo: boolean;
  /**
   * /auth/session-context `specialty_required` (ADD-SPEC-009) — the server's
   * own decision whether this doctor is held for a specialty choice. null when
   * the API did not send the field, so the specialty gate falls back to the
   * profession read only then.
   */
  specialtyRequired: boolean | null;
  /** The session may do nothing but change its password; PasswordChangeGuard is sending it there. */
  mustChangePassword: boolean;
  /**
   * /auth/me `is_doctor_verified`, from the one profile read this provider
   * already makes: `undefined` while that read is in flight, `null` once it
   * answered without the field or failed. Doctor panels gated on
   * verification read it here instead of requesting /auth/me again.
   */
  doctorVerified: boolean | null | undefined;
  reload: () => void;
};

/* /auth/session-context is deliberately profile-free (backend
   AuthSessionContextResponse: "contains no profile or PHI fields"), so it never
   carries a name. The shell used to read display_name/full_name/name from it
   and therefore ALWAYS got null: every workspace header showed no user
   identity at all (reproduced in Chrome on the local stack and on staging, all
   seven roles). The signed-in user's own name comes from /auth/me, the
   authoritative profile read the doctor panels already use. */
type SessionPayload = {
  role?: string | null;
  user_id?: number | null;
  current_clinic_slug?: string | null;
  workspace_read_only?: boolean | null;
  workspace_session?: boolean | null;
  csrf_token?: string | null;
  /** Set while the user still holds a password an administrator issued. */
  must_change_password?: boolean | null;
  specialty_required?: boolean | null;
  preferred_language?: string | null;
};

export const SessionContext = createContext<SessionContextValue | null>(null);

/** The session when one is mounted, else null: for code that also renders
    outside a workspace (a plan preview) and must not throw there. */
export function useOptionalSession(): SessionContextValue | null {
  return useContext(SessionContext);
}

/**
 * `SessionProvider` is mounted once at `app/dashboard/layout.tsx`, which
 * `next/navigation` keeps alive across every same-document navigation between
 * dashboard routes (5c23365-era history: a full document reload per rail
 * click remounted this provider on every click, so the session — and the
 * nav derived from it — was refetched and briefly empty on every page).
 * `WorkspaceShell` also wraps its content in a `SessionProvider` for the
 * embedded landing preview, which renders outside `/dashboard` and has no
 * ancestor to inherit from. Rather than have two call sites decide which one
 * "wins", a `SessionProvider` under an existing session context is a no-op:
 * it reuses the ancestor's value instead of mounting a second fetcher.
 */
/* The session read waits out a rate limit (429) or a brief unavailability (503):
   at most this many reads, each after the server's Retry-After (1-15 s). */
const SESSION_READ_ATTEMPTS = 4;
const SESSION_RETRY_FLOOR_MS = 1000;
const SESSION_RETRY_CAP_MS = 15_000;

export function SessionProvider({ children }: { children: ReactNode }) {
  const inherited = useContext(SessionContext);
  if (inherited) return <>{children}</>;
  return <SessionProviderRoot>{children}</SessionProviderRoot>;
}

function SessionProviderRoot({ children }: { children: ReactNode }) {
  const [nonce, setNonce] = useState(0);
  // The resolved session is stored together with the request that produced it,
  // so "loading" is derived from a mismatch rather than assigned synchronously
  // inside the effect (which would cascade an extra render on every mount).
  const [resolved, setResolved] = useState<{
    nonce: number;
    status: Exclude<SessionStatus, "loading">;
    role: string | null;
    userId: number | null;
    clinicSlug: string | null;
    readOnly: boolean;
  /** Session opened from the public "explore a workspace" buttons, with no credentials. */
  isWorkspaceDemo: boolean;
    specialtyRequired: boolean | null;
    mustChangePassword?: boolean;
  }>({ nonce: -1, status: "error", role: null, userId: null, clinicSlug: null, readOnly: false, isWorkspaceDemo: false, specialtyRequired: null });

  const reload = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    const endSession = () => {
      /* Remembered for the signed-out state: this is a session that ended
         while the workspace was in use, not a visitor who never signed in.
         Cleared the next time a session resolves ready. */
      try { sessionStorage.setItem(SESSION_ENDED_KEY, "1"); } catch { /* storage unavailable */ }
      setResolved({
        nonce,
        status: "signed-out",
        role: null,
        userId: null,
        clinicSlug: null,
        readOnly: false,
        isWorkspaceDemo: false,
        specialtyRequired: null,
      });
    };
    window.addEventListener(sessionEndingEvent, endSession);
    return () => window.removeEventListener(sessionEndingEvent, endSession);
  }, [nonce]);

  useEffect(() => {
    let active = true;
    const request = nonce;

    (async () => {
      try {
        /* A 429 or 503 IS "ASK AGAIN LATER", NOT A FAILED SESSION. This read is
           the one whose failure blanks every panel of the workspace: found live
           on staging (2026-10-01), a single 429 turned a succeeded plan into
           "We could not load this information." for good. The server's
           Retry-After is obeyed as the job poll obeys it, a bounded number of
           times; a session that stays refused still ends in the load error. */
        let response = await apiFetch("/auth/session-context");
        for (let attempt = 1; attempt < SESSION_READ_ATTEMPTS && (response.status === 429 || response.status === 503); attempt += 1) {
          const wait = Math.min(Math.max((await responseRetryAfterMs(response)) ?? SESSION_RETRY_FLOOR_MS, SESSION_RETRY_FLOOR_MS), SESSION_RETRY_CAP_MS);
          await new Promise((resolve) => window.setTimeout(resolve, wait));
          if (!active) return;
          response = await apiFetch("/auth/session-context");
        }
        if (!active) return;
        if (response.status === 401 || response.status === 403) {
          setResolved({ nonce: request, status: "signed-out", role: null, userId: null, clinicSlug: null, readOnly: false, isWorkspaceDemo: false, specialtyRequired: null });
          return;
        }
        if (!response.ok) throw new Error(`session-context ${response.status}`);
        const payload = (await response.json()) as SessionPayload;
        if (!active) return;
        rememberCsrfToken(payload.csrf_token);
        adoptAccountLanguage(payload.preferred_language);
        /* /auth/session-context is itself under /api/auth/, so it answers
           normally for a user who must still change their password — it is the
           only workspace request that does. Announcing here sends them to the
           change-password screen before the route's own panels fetch and are
           refused, so they never see a dashboard full of "restricted". */
        if (payload.must_change_password === true) announcePasswordChangeRequired();
        try { sessionStorage.removeItem(SESSION_ENDED_KEY); } catch { /* storage unavailable */ }
        setResolved({
          nonce: request,
          status: "ready",
          role: payload.role ?? null,
          userId: payload.user_id ?? null,
          clinicSlug: payload.current_clinic_slug ?? null,
          readOnly: payload.workspace_read_only === true,
          isWorkspaceDemo: payload.workspace_session === true,
          specialtyRequired: typeof payload.specialty_required === "boolean" ? payload.specialty_required : null,
          mustChangePassword: payload.must_change_password === true,
        });
      } catch {
        if (active) setResolved({ nonce: request, status: "error", role: null, userId: null, clinicSlug: null, readOnly: false, isWorkspaceDemo: false, specialtyRequired: null });
      }
    })();

    return () => {
      active = false;
    };
  }, [nonce]);

  /* The user's own display name, read once per resolved session. It is keyed
     by the user id it belongs to, so a late answer for a previous account can
     never label the next one; a failed read leaves the name absent (never a
     placeholder) and does not affect authorisation. */
  const readyUserId = resolved.nonce === nonce && resolved.status === "ready" ? resolved.userId : null;
  const [profile, setProfile] = useState<{ userId: number; displayName: string | null; doctorVerified: boolean | null } | null>(null);
  useEffect(() => {
    if (readyUserId === null) return;
    const controller = new AbortController();
    (async () => {
      try {
        const response = await apiFetch("/auth/me", { signal: controller.signal });
        if (!response.ok) {
          if (!controller.signal.aborted) setProfile({ userId: readyUserId, displayName: null, doctorVerified: null });
          return;
        }
        const me = (await response.json()) as { id?: number | null; full_name?: string | null; is_doctor_verified?: boolean | null };
        if (controller.signal.aborted || me.id !== readyUserId) return;
        const name = typeof me.full_name === "string" ? me.full_name.trim() : "";
        setProfile({ userId: readyUserId, displayName: name || null, doctorVerified: typeof me.is_doctor_verified === "boolean" ? me.is_doctor_verified : null });
      } catch {
        /* name stays absent; verification is stated unknown, not pending */
        if (!controller.signal.aborted) setProfile({ userId: readyUserId, displayName: null, doctorVerified: null });
      }
    })();
    return () => controller.abort();
  }, [readyUserId, nonce]);

  const settled = resolved.nonce === nonce;
  const status: SessionStatus = settled ? resolved.status : "loading";
  const role = settled ? resolved.role : null;
  const userId = settled ? resolved.userId : null;
  const displayName = settled && status === "ready" && profile && profile.userId === resolved.userId ? profile.displayName : null;
  const clinicSlug = settled ? resolved.clinicSlug : null;
  const readOnly = settled ? resolved.readOnly : false;
  const isWorkspaceDemo = settled ? resolved.isWorkspaceDemo : false;
  const specialtyRequired = settled ? resolved.specialtyRequired : null;
  const mustChangePassword = settled && resolved.mustChangePassword === true;
  const doctorVerified = settled && status === "ready" && profile && profile.userId === resolved.userId ? profile.doctorVerified : settled && status === "ready" ? undefined : null;

  const value = useMemo<SessionContextValue>(
    () => ({ status, role, userId, displayName, clinicSlug, readOnly, isWorkspaceDemo, specialtyRequired, mustChangePassword, doctorVerified, reload }),
    [status, role, userId, displayName, clinicSlug, readOnly, isWorkspaceDemo, specialtyRequired, mustChangePassword, doctorVerified, reload],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionContextValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession must be used inside a SessionProvider");
  return value;
}
