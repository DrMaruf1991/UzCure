"use client";

/**
 * Register a patient from the composer, when reception has not.
 *
 * The patient select was populated from /doctor-patient/my and nothing else. A
 * doctor seeing a patient who had never been through reception could not
 * generate a plan at all — the screen offered no way forward, and the real one
 * (leave, open patients, register, come back, retype the case history) loses
 * the case history that was already typed.
 *
 * POST /api/patients takes full_name and an optional phone. It creates the user
 * when the phone is absent or unknown, reuses it when it is known, refuses
 * a phone already bound to a non-patient account with 409, and assigns the new
 * patient to the requesting doctor in the current clinic. This is that call.
 *
 * It creates a real patient record. So it is deliberately behind a dialog
 * rather than sitting open next to the patient field, the dialog states what it
 * will do before it does it, and the server's own conflict message is shown
 * rather than a generic failure — a 409 here usually means the patient already
 * exists under another account, which is something the doctor must read, not
 * retry past.
 */
import { useId, useState } from "react";
import { UserPlus } from "lucide-react";

import { apiErrorCode, apiFetch } from "@/lib/api";
import { composerCopy } from "@/lib/composer-copy";
import { useLanguage } from "@/lib/i18n";
import { Button } from "./primitives";
import { Alert } from "./ui/alert";
import { Input, Label } from "./ui/field";
import { Modal } from "./ui/modal";

export type RegisteredPatient = { patient_id: number; name?: string | null };

export function ComposerRegisterPatient({
  disabled,
  onRegistered,
  trigger = "inline",
}: {
  disabled?: boolean;
  onRegistered: (patient: RegisteredPatient) => void;
  /** inline: a quiet "not in the list?" line · header: the patient card's own action · button: the one primary action of an empty roster. */
  trigger?: "inline" | "header" | "button";
}) {
  const { lang, t } = useLanguage();
  const formId = useId();
  const [open, setOpen] = useState(false);
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit() {
    setError("");
    if (fullName.trim().length < 2) {
      setError(t("composerRegNameRequired", "Enter the patient's full name."));
      return;
    }
    if (phone.trim() && phone.trim().length < 9) {
      setError(t("composerRegPhoneRequired", "Enter a valid phone number."));
      return;
    }
    setBusy(true);
    try {
      const response = await apiFetch("/patients", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          full_name: fullName.trim(),
          ...(phone.trim() ? { phone: phone.trim() } : {}),
        }),
      });
      if (!response.ok) {
        /* A doctor a clinic admin created now starts UNVERIFIED, and creating a
           patient for an unverified doctor is refused outright — 422
           CANNOT_ASSIGN_UNVERIFIED, with no patient created (backend note
           2026-09-11, sections 5 and 6.4). Before this, that answer fell
           through to the branch below and the doctor was shown the bare string
           "422": a refusal they can act on, rendered as a number they cannot.
           Branch on error.code; error.message is prose and must not be parsed. */
        const code = await apiErrorCode(response);
        if (code === "PATIENT_ALREADY_REGISTERED") {
          throw new Error(
            t(
              "composerRegAlreadyRegistered",
              "A patient with this phone number is already registered in this clinic. Find them in the patient list.",
            ),
          );
        }
        if (code === "CANNOT_ASSIGN_UNVERIFIED") {
          throw new Error(
            t(
              "composerRefusedUnverifiedDoctor",
              "Your account has not been verified yet, so a patient cannot be assigned to you. Ask your clinic administrator to verify your licence, then register the patient again.",
            ),
          );
        }
        // 409 means the contact is already bound to another account. That is
        // information the doctor has to act on, not a transient failure.
        let detail = "";
        try {
          detail = String(((await response.json()) as { detail?: unknown }).detail ?? "");
        } catch {
          detail = "";
        }
        throw new Error(detail || String(response.status));
      }
      const result = (await response.json()) as { patient_id: number };
      onRegistered({ patient_id: result.patient_id, name: fullName.trim() });
      setOpen(false);
      setFullName("");
      setPhone("");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : t("shared.empty.retry", "Try again"));
    } finally {
      setBusy(false);
    }
  }

  const close = () => {
    if (busy) return;
    setOpen(false);
    setError("");
  };
  const label = t("composerRegisterPatient", "Register new patient");

  return (
    <>
      {trigger === "button" ? (
        <Button disabled={disabled} onClick={() => setOpen(true)} variant="primary">
          <UserPlus aria-hidden="true" className="size-5" />
          {label}
        </Button>
      ) : trigger === "header" ? (
        <Button disabled={disabled} onClick={() => setOpen(true)} size="sm" variant="secondary">
          <UserPlus aria-hidden="true" className="size-4" />
          {label}
        </Button>
      ) : (
        <div className="flex flex-wrap items-center gap-x-1 text-paragraph-sm text-muted-foreground">
          <span>{t("composerPatientNotFound", "Patient not in the list?")}</span>
          <Button disabled={disabled} onClick={() => setOpen(true)} size="sm" variant="ghost" className="px-2 text-primary hover:text-primary">
            <UserPlus aria-hidden="true" className="size-4" />
            {label}
          </Button>
        </div>
      )}

      {/* The dialog is its own form, outside the composer's: Enter in a field
          here registers the patient and never submits a generation. */}
      <Modal
        open={open}
        onClose={close}
        size="md"
        icon={<UserPlus />}
        title={label}
        description={composerCopy[lang].registerBody}
        dismissOnBackdrop={false}
        footer={
          <>
            <Button disabled={busy} onClick={close} size="sm" variant="secondary">
              {t("composerRegCancel", "Cancel")}
            </Button>
            <Button disabled={busy} form={formId} size="sm" type="submit" variant="primary">
              {t("composerRegSubmit", "Register and assign")}
            </Button>
          </>
        }
      >
        <form
          id={formId}
          noValidate
          className="grid gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <div className="grid gap-4 sm:grid-cols-2">
            {/* Label + Input by hand, not Field: the two ids are the hooks the
                specs and the CSRF contract address. */}
            <div className="grid min-w-0 content-start gap-1.5">
              <Label htmlFor="composer-reg-name" required>
                {t("composerRegFullName", "Full name")}
              </Label>
              <Input
                autoComplete="off"
                id="composer-reg-name"
                maxLength={100}
                minLength={2}
                onChange={(event) => setFullName(event.target.value)}
                type="text"
                value={fullName}
              />
            </div>
            <div className="grid min-w-0 content-start gap-1.5">
              <Label htmlFor="composer-reg-phone">{t("composerRegPhone", "Phone")}</Label>
              <Input
                autoComplete="off"
                id="composer-reg-phone"
                inputMode="tel"
                maxLength={20}
                minLength={9}
                onChange={(event) => setPhone(event.target.value)}
                placeholder="+998 90 123 45 67"
                type="tel"
                value={phone}
              />
            </div>
          </div>
          {error ? (
            <Alert status="error" size="small" role="alert" className="[overflow-wrap:anywhere]">
              {error}
            </Alert>
          ) : null}
        </form>
      </Modal>
    </>
  );
}
