"use client";

import { KeyRound } from "lucide-react";

import { PasswordChangeForm } from "@/components/password-change-form";
import { Doorway } from "@/components/uz/doorway";
import { authUiCopy } from "@/lib/auth-ui-copy";
import { useLanguage } from "@/lib/i18n";
import { useDocumentTitle } from "@/lib/use-document-title";

/**
 * Set a new password after an administrator issued one.
 *
 * It is a sibling of /login rather than a dashboard route, deliberately. The
 * user holding a temporary password cannot reach any workspace page — the API
 * refuses every call outside /api/auth/ with 403 PASSWORD_CHANGE_REQUIRED — so
 * putting the remedy inside the workspace would put it behind the very wall it
 * removes. It also keeps the root layout's `noindex`, which /login opts out of:
 * this page is for a user who was sent here, not one who searches for it.
 *
 * It wears the Doorway frame (the workspace ground, one centred card): the
 * reader is on their way into the workspace, not on a marketing page.
 */
export default function PasswordChangePage() {
  const { lang, ready } = useLanguage();
  const copy = authUiCopy[lang];
  useDocumentTitle(copy.pwPageTitle, ready);
  // NEVER gate this page's visibility on i18n readiness — see the note on
  // app/login/page.tsx and scripts/check-no-visibility-gate.mjs.
  return (
    <Doorway titleId="password-change-title" icon={<KeyRound />} eyebrow={copy.pwEyebrow} title={copy.pwTitle} description={copy.pwIntro}>
      <PasswordChangeForm />
    </Doorway>
  );
}
