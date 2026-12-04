"use client";

/**
 * Sends a session that must change its password to the screen that changes it.
 *
 * A user whose password was issued or reset by an administrator gets 403
 * PASSWORD_CHANGE_REQUIRED on every call outside /api/auth/ (backend note
 * 2026-09-11, section 3.2). Each gate reads a 403 as "your account does not
 * have access here" and renders the restricted panel — accurate for an
 * authorisation refusal, and completely wrong here: the account has access, it
 * has one unfinished step. Left alone, that reader sees the restricted panel on
 * every screen they open and is never told what to do about it.
 *
 * The decision is announced once by lib/api.ts, for the whole app, so this
 * listens rather than re-asking. It is mounted in the dashboard layout, where
 * SessionProvider is the shared session context and announces
 * must-change-password; the event also covers a 403 raised by any later call,
 * below every workspace route.
 */

import { useEffect } from "react";
import { usePathname, useRouter } from "next/navigation";

import { passwordChangeRequiredEvent } from "@/lib/api";

const PASSWORD_CHANGE_ROUTE = "/password-change";

export function PasswordChangeGuard() {
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    const send = () => {
      // Already there: re-navigating would restart the form the user is typing
      // into, and the change request itself can legitimately answer 403.
      if (window.location.pathname === PASSWORD_CHANGE_ROUTE) return;
      router.replace(PASSWORD_CHANGE_ROUTE);
    };
    window.addEventListener(passwordChangeRequiredEvent, send);
    return () => window.removeEventListener(passwordChangeRequiredEvent, send);
  }, [pathname, router]);

  return null;
}
