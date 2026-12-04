"use client";

/**
 * The one screen a temporary password ever appears on.
 *
 * The backend keeps only a hash, so a password it issues cannot be shown a
 * second time (backend note 2026-09-11, §3.1). Everything here follows from
 * that single fact: the warning is stated before the password is read rather
 * than after, the dialog has to be dismissed deliberately instead of on a
 * stray click, and there is a copy button because the realistic alternative is
 * an administrator transcribing fourteen characters by eye.
 *
 * It is shared by the two screens that issue credentials — a clinic
 * administrator enrolling a doctor, and the system administrator creating a
 * clinic administrator — so the promise made to the reader is the same in both
 * places and cannot drift apart.
 *
 * Layout: the warning, then the password on its own line in a mono field the
 * reader can select whole, then the login and the expiry as two facts.
 */

import { useState } from "react";

import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { Button } from "@/components/uz/primitives";
import { Alert } from "@/components/uz/ui/alert";
import { Modal } from "@/components/uz/ui/modal";
import { WbFacts } from "@/components/uz/workbench";

export type IssuedCredentials = {
  full_name?: string | null;
  login?: string | null;
  temporary_password?: string | null;
  password_expires_at?: string | null;
  sms_dispatched?: boolean | null;
};

const dash = "—";

function expiry(value: unknown, lang: LanguageCode): string {
  if (typeof value !== "string") return dash;
  return formatDateTime(lang, value, {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  }) || dash;
}

export function IssuedCredentialsDialog({
  credentials,
  onDismiss,
  title,
}: {
  credentials: IssuedCredentials | null;
  onDismiss: () => void;
  /** Who the details belong to. The two callers name different roles. */
  title: string;
}) {
  const { t, lang } = useLanguage();
  /* "Copied" belongs to the credentials it was pressed for: a new issue
     starts back at "Copy password" without an effect resetting it. */
  const [copiedFor, setCopiedFor] = useState<IssuedCredentials | null>(null);
  const copied = credentials !== null && copiedFor === credentials;

  /* No close button and no dismissal by the scrim: the details leave the
     screen only through "I have written it down" (or Escape, as before). */
  return (
    <Modal
      open={credentials !== null}
      onClose={onDismiss}
      title={title}
      titleId="issued-credentials-title"
      description={credentials?.full_name}
      hideClose
      dismissOnBackdrop={false}
      size="md"
      footer={
        <>
          <Button
            onClick={() => {
              const value = credentials?.temporary_password;
              if (!value) return;
              void navigator.clipboard?.writeText(value).then(() => setCopiedFor(credentials)).catch(() => setCopiedFor(null));
            }}
            variant="secondary"
          >{copied ? t("cdCredsCopied", "Copied") : t("cdCredsCopy", "Copy password")}</Button>
          <Button data-autofocus="" onClick={onDismiss} variant="primary">
            {t("cdCredsDone", "I have written it down")}
          </Button>
        </>
      }
    >
      <div className="grid gap-4">
        {/* Stated before the password is read, not under it. */}
        <Alert role="alert" status="warning">{t("cdCredsWarn", "Write this password down now. It is stored only as a hash and cannot be shown again — if it is lost, reset it.")}</Alert>
        <dl className="m-0 grid gap-1">
          <dt className="text-paragraph-xs text-muted-foreground">{t("cdCredsPassword", "Temporary password")}</dt>
          <dd className="m-0">
            <code
              className="block rounded-lg border border-line bg-surface-2 px-4 py-3 font-mono text-label-lg tracking-wide break-all text-foreground select-all"
              data-credential="password"
            >
              {credentials?.temporary_password ?? dash}
            </code>
          </dd>
        </dl>
        <WbFacts
          columns={2}
          items={[
            { key: "login", label: t("cdCredsLogin", "Login"), value: <span className="tabular-nums">{credentials?.login ?? dash}</span> },
            { key: "expires", label: t("cdCredsExpires", "Valid until"), value: <span className="tabular-nums">{expiry(credentials?.password_expires_at, lang)}</span> },
          ]}
        />
        <p className="text-paragraph-sm text-muted-foreground">{t("cdCredsFirstLogin", "The doctor signs in with these details and is asked to set their own password straight away.")}</p>
        {credentials?.sms_dispatched ? <p className="text-paragraph-sm text-muted-foreground">{t("cdCredsSms", "An SMS setup link was sent to the same number. Either one works.")}</p> : null}
      </div>
    </Modal>
  );
}
