"use client";

/**
 * One confirmation for every consequential clinical action.
 *
 * Resolving an alert, activating a plan on the day, approving a proposal into
 * a new plan version, revoking a session: each of these acted on the first
 * click (board final round, defect 5). A confirmation names the subject, says
 * what changes, and offers to go back; Escape and the backdrop cancel. It is
 * the same dialog everywhere, so the pattern is learned once.
 */
import { useId, type ReactNode } from "react";
import { AlertTriangle, CircleCheck } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { Button } from "./primitives";
import { Modal } from "./ui/modal";

export function ConfirmDialog({
  open,
  title,
  body,
  confirmLabel,
  tone = "primary",
  busy = false,
  confirmDisabled = false,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  body: ReactNode;
  confirmLabel: string;
  tone?: "primary" | "danger";
  busy?: boolean;
  confirmDisabled?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useLanguage();
  const id = useId();
  return (
    <Modal
      open={open}
      onClose={onCancel}
      title={title}
      titleId={`${id}-title`}
      describedBy={`${id}-body`}
      icon={tone === "danger" ? <AlertTriangle className="text-danger" /> : <CircleCheck className="text-primary" />}
      hideClose
      footer={
        <>
          <Button variant="secondary" onClick={onCancel} disabled={busy} data-autofocus="" className="flex-1 sm:flex-none">
            {t("confirmGoBack", "Go back")}
          </Button>
          <Button variant={tone === "danger" ? "danger" : "primary"} onClick={onConfirm} disabled={busy || confirmDisabled} data-dialog-confirm="" className="flex-1 sm:flex-none">
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div id={`${id}-body`} className="text-sm leading-relaxed text-muted-foreground">
        {body}
      </div>
    </Modal>
  );
}
