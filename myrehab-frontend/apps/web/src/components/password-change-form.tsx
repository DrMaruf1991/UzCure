"use client";

/**
 * The screen a user must pass through when an administrator issued their
 * password.
 *
 * WHY IT EXISTS. The backend now creates clinic administrators and doctors with
 * a one-time temporary password (backend note 2026-09-11, section 3). Until the
 * user replaces it, every call outside /api/auth/ answers 403
 * PASSWORD_CHANGE_REQUIRED. Neither this app nor the mobile app read
 * `must_change_password`, so an account created or reset after that release and
 * opened here met the "restricted" panel on every screen, with no remedy
 * offered anywhere in the product. That is the defect this closes.
 *
 * WHAT THE BACKEND DOES ON SUCCESS. POST /api/auth/password/change signs out
 * EVERY session of that user, including this one. So there is no route back
 * into the workspace from here: the honest ending is to say the password
 * changed, say the sessions were closed, and send the user to sign in again.
 * Redirecting straight to a dashboard would land on a 401 and read as a
 * failure.
 */

import { FormEvent, useState, useSyncExternalStore } from "react";

import { apiErrorCode, apiHeaders, apiUrl } from "@/lib/api";
import { authUiCopy } from "@/lib/auth-ui-copy";
import { useLanguage } from "@/lib/i18n";
import { Button, LinkButton } from "@/components/uz/primitives";
import { Alert } from "@/components/uz/ui/alert";
import { Field, Input } from "@/components/uz/ui/field";

const MINIMUM_LENGTH = 8;

export function PasswordChangeForm() {
  const { lang } = useLanguage();
  const copy = authUiCopy[lang];
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [state, setState] = useState<"idle" | "loading" | "error" | "done">("idle");
  const [message, setMessage] = useState("");
  const [invalidFields, setInvalidFields] = useState<string[]>([]);
  // Matches the sign-in form: the button says "preparing" until hydration, so a
  // submit cannot be attempted before the handler is attached.
  const hydrated = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  );

  const clearInvalid = (field: string) =>
    setInvalidFields((current) => current.filter((item) => item !== field));

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const submittedCurrent = String(data.get("old_password") ?? "");
    const submittedNew = String(data.get("new_password") ?? "");
    const submittedConfirmation = String(data.get("new_password_confirmation") ?? "");

    const invalid = [
      ...(submittedCurrent ? [] : ["old_password"]),
      ...(submittedNew.length >= MINIMUM_LENGTH ? [] : ["new_password"]),
    ];
    if (invalid.length) {
      setInvalidFields(invalid);
      setState("error");
      setMessage(copy.pwValidation);
      // The field is marked aria-invalid and the message is announced, but focus
      // would otherwise stay on the submit button — the reader is told what is
      // wrong and left where they cannot fix it.
      const first = form.elements.namedItem(invalid[0]);
      if (first instanceof HTMLElement) first.focus();
      return;
    }
    if (submittedNew !== submittedConfirmation) {
      setInvalidFields(["new_password_confirmation"]);
      setState("error");
      setMessage(copy.pwMismatch);
      const confirmField = form.elements.namedItem("new_password_confirmation");
      if (confirmField instanceof HTMLElement) confirmField.focus();
      return;
    }

    setInvalidFields([]);
    setState("loading");
    setMessage("");
    try {
      /* Deliberately `fetch`, not `apiFetch`: apiFetch broadcasts the app-wide
         "session ending" and "password change required" decisions, and this
         request is the one place where a 401 or 403 is a local form answer
         about the credential just typed. */
      const response = await fetch(apiUrl("/auth/password/change"), {
        method: "POST",
        credentials: "include",
        headers: apiHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ old_password: submittedCurrent, new_password: submittedNew }),
      });
      if (!response.ok) {
        // Branch on error.code — it is the stable part of the envelope.
        // error.message is localised prose and must not be parsed.
        const code = await apiErrorCode(response);
        if (code === "TEMP_PASSWORD_EXPIRED") throw new Error(copy.pwExpired);
        if (response.status === 401 || response.status === 403) throw new Error(copy.pwRejected);
        throw new Error(copy.pwFailed);
      }
      setState("done");
      setMessage(copy.pwDone);
      setCurrentPassword("");
      setNewPassword("");
      setConfirmation("");
    } catch (error) {
      setState("error");
      setMessage(error instanceof Error && error.message ? error.message : copy.pwFailed);
    }
  }

  const busy = !hydrated || state === "loading";

  if (state === "done") {
    return (
      <div className="grid gap-4">
        <Alert aria-live="polite" role="status" status="success">{message}</Alert>
        <LinkButton className="w-full" href="/login" variant="primary">{copy.pwSignIn}</LinkButton>
      </div>
    );
  }

  return (
    <form className="grid gap-4" onSubmit={submit}>
      <Field label={copy.pwCurrent}>
        {(control) => (
          <Input
            {...control}
            aria-describedby="password-change-message"
            aria-invalid={invalidFields.includes("old_password")}
            autoComplete="current-password"
            name="old_password"
            onChange={(event) => { setCurrentPassword(event.target.value); clearInvalid("old_password"); }}
            placeholder={copy.pwCurrentPlaceholder}
            required
            type="password"
            value={currentPassword}
          />
        )}
      </Field>
      <Field label={copy.pwNew}>
        {(control) => (
          <Input
            {...control}
            aria-describedby="password-change-message"
            aria-invalid={invalidFields.includes("new_password")}
            autoComplete="new-password"
            minLength={MINIMUM_LENGTH}
            name="new_password"
            onChange={(event) => { setNewPassword(event.target.value); clearInvalid("new_password"); }}
            placeholder={copy.newPasswordPlaceholder}
            required
            type="password"
            value={newPassword}
          />
        )}
      </Field>
      <Field label={copy.pwConfirm}>
        {(control) => (
          <Input
            {...control}
            aria-describedby="password-change-message"
            aria-invalid={invalidFields.includes("new_password_confirmation")}
            autoComplete="new-password"
            minLength={MINIMUM_LENGTH}
            name="new_password_confirmation"
            onChange={(event) => { setConfirmation(event.target.value); clearInvalid("new_password_confirmation"); }}
            placeholder={copy.newPasswordPlaceholder}
            required
            type="password"
            value={confirmation}
          />
        )}
      </Field>
      <div className="grid gap-2 pt-2">
        <Button className="w-full" disabled={busy} formNoValidate type="submit" variant="primary">
          {!hydrated ? copy.preparing : state === "loading" ? copy.pwWorking : copy.pwSubmit}
        </Button>
        <LinkButton className="w-full" href="/login" variant="ghost">{copy.pwSignIn}</LinkButton>
      </div>
      {/* The live region is always in the tree, so a message that arrives is
          announced; it is only drawn once it has something to say. */}
      {/* The wrapper, not the Alert, is visually hidden while empty: `sr-only`
          on the Alert itself lost to its own `w-full` and pushed a 375px-wide
          absolute box past the right edge of a phone screen. */}
      <div className={message ? undefined : "sr-only"}>
        <Alert
          aria-live="polite"
          id="password-change-message"
          role={state === "error" ? "alert" : "status"}
          size="xsmall"
          status="error"
        >
          {message}
        </Alert>
      </div>
    </form>
  );
}
