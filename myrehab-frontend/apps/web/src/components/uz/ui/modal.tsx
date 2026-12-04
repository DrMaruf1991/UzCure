"use client";

/**
 * Align UI Modal and Drawer on the native <dialog>.
 *
 * The platform element is kept deliberately: showModal() puts the surface in
 * the top layer, makes the rest of the page inert, traps focus and restores
 * it on close, and gives Escape — all without a portal, so the dialog stays
 * inside `.uz-app` and inherits its tokens. Align UI supplies the anatomy:
 *
 *   Modal   12px radius, md shadow, a header with an optional inline icon,
 *           title (label-sm) and description (paragraph-xs) over a hairline,
 *           a padded body, a hairline footer with right-aligned actions.
 *           Sizes sm 400 · md 520 · lg 680 · xl 880 px; never taller than the
 *           viewport — the body scrolls between a pinned header and footer.
 *   Drawer  the same parts as a full-height sheet from the right edge
 *           (bottom sheet under 640px).
 *
 * Entry motion (fade + 96% zoom for the modal, a slide for the drawer, a
 * blurred scrim) lives in uzcure-theme.css under `.uz-modal` / `.uz-drawer`
 * and is dropped under prefers-reduced-motion.
 */
import { useEffect, useId, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";

type SurfaceProps = {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  /** Icon shown in the header disc (Align UI modal header). */
  icon?: ReactNode;
  footer?: ReactNode;
  children?: ReactNode;
  className?: string;
  /** Explicit ids, for callers whose tests or aria wiring already name them. */
  titleId?: string;
  descriptionId?: string;
  /** Closing by the scrim is on by default; a form with unsaved input turns it off. */
  dismissOnBackdrop?: boolean;
  hideClose?: boolean;
  /** aria-describedby for content that lives in the body rather than the header. */
  describedBy?: string;
  /** Drawer only: the edge it opens from. */
  side?: "left" | "right";
  /** Modal only: width step (default sm, the confirmation size). */
  size?: "sm" | "md" | "lg" | "xl";
  /** "alertdialog" for a destructive confirmation the reader must answer. */
  role?: "dialog" | "alertdialog";
  bodyClassName?: string;
};

const FOCUSABLE = "input:not([type='hidden']):not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled]), a[href], [tabindex]:not([tabindex='-1'])";

/**
 * showModal() focuses the dialog's first focusable element — the header's
 * Close button — and React's autoFocus never reaches a dialog opened after
 * mount. So initial focus is placed here: an element marked
 * `data-autofocus` wins; otherwise the first control in the body (a form's
 * first field); otherwise the first footer action (a confirmation's Cancel).
 */
function useDialog(open: boolean) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (open && !el.open) {
      el.showModal();
      const target =
        el.querySelector<HTMLElement>("[data-autofocus]") ??
        el.querySelector<HTMLElement>(`[data-dialog-body] :is(${FOCUSABLE})`) ??
        el.querySelector<HTMLElement>(`[data-dialog-footer] :is(${FOCUSABLE})`);
      target?.focus();
    }
    if (!open && el.open) el.close();
  }, [open]);
  return ref;
}

function Header({
  title,
  description,
  icon,
  titleId,
  descriptionId,
  onClose,
  hideClose,
}: Pick<SurfaceProps, "title" | "description" | "icon" | "onClose" | "hideClose"> & { titleId: string; descriptionId: string }) {
  const { t } = useLanguage();
  const closeLabel = t("modalClose", "Close");
  return (
    <div className="relative flex shrink-0 items-start gap-3.5 border-b border-line py-4 pr-14 pl-5">
      {icon ? (
        <span
          aria-hidden="true"
          className="mt-0.5 grid shrink-0 place-content-center text-muted-foreground [&_svg]:size-5"
        >
          {icon}
        </span>
      ) : null}
      <div className="min-w-0 flex-1 space-y-1">
        <h2 id={titleId} className="text-sm font-medium text-foreground">
          {title}
        </h2>
        {description ? (
          <div id={descriptionId} className="text-xs text-muted-foreground">
            {description}
          </div>
        ) : null}
      </div>
      {hideClose ? null : (
        <button
          type="button"
          onClick={onClose}
          aria-label={closeLabel}
          title={closeLabel}
          className="absolute top-2 right-2 grid size-10 place-content-center rounded-lg text-soft-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground"
        >
          <X aria-hidden="true" className="size-5" />
        </button>
      )}
    </div>
  );
}

const MODAL_WIDTH: Record<NonNullable<SurfaceProps["size"]>, string> = {
  sm: "w-[min(25rem,calc(100%-2rem))]",
  md: "w-[min(32.5rem,calc(100%-2rem))]",
  lg: "w-[min(42.5rem,calc(100%-2rem))]",
  xl: "w-[min(55rem,calc(100%-2rem))]",
};

function Surface({ kind, open, onClose, title, description, icon, footer, children, className, titleId, descriptionId, dismissOnBackdrop = true, hideClose, describedBy, side = "right", bodyClassName, size = "sm", role }: SurfaceProps & { kind: "modal" | "drawer" }) {
  const ref = useDialog(open);
  const autoId = useId();
  const resolvedTitleId = titleId ?? `${autoId}-title`;
  const resolvedDescriptionId = descriptionId ?? `${autoId}-description`;
  return (
    <dialog
      ref={ref}
      role={role === "alertdialog" ? "alertdialog" : undefined}
      /* The names exist only while the surface is open (it mounts nothing
         closed, UI-R4): a closed <dialog> never points at ids that are absent. */
      aria-labelledby={open ? resolvedTitleId : undefined}
      aria-describedby={open ? describedBy ?? (description ? resolvedDescriptionId : undefined) : undefined}
      className={cn(
        "border-0 bg-surface-1 p-0 text-foreground",
        kind === "modal"
          ? cn("uz-modal m-auto max-h-[calc(100dvh-2rem)] flex-col overflow-hidden rounded-xl shadow-regular-md open:flex", MODAL_WIDTH[size])
          : cn("uz-drawer flex-col shadow-custom-lg", side === "left" && "uz-drawer-left"),
        className,
      )}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
      onClick={(event) => {
        if (dismissOnBackdrop && event.target === event.currentTarget) onClose();
      }}
    >
      {/* A CLOSED SURFACE MOUNTS NOTHING (UI-R4, 2026-10-11): its controls were
          counted among the page's hidden-but-mounted ones on every screen that
          keeps a confirmation ready. The <dialog> stays for showModal/close. */}
      {open ? <>
      <Header
        title={title}
        description={description}
        icon={icon}
        titleId={resolvedTitleId}
        descriptionId={resolvedDescriptionId}
        onClose={onClose}
        hideClose={hideClose}
      />
      {children ? (
        <div data-dialog-body="" className={cn("min-h-0 flex-1 overflow-y-auto overscroll-contain p-5", bodyClassName)}>
          {children}
        </div>
      ) : null}
      {footer ? (
        <div data-dialog-footer="" className="flex shrink-0 flex-wrap items-center justify-end gap-3 border-t border-line px-5 py-4">
          {footer}
        </div>
      ) : null}
      </> : null}
    </dialog>
  );
}

export function Modal(props: SurfaceProps) {
  return <Surface kind="modal" {...props} />;
}

export function Drawer(props: SurfaceProps) {
  return <Surface kind="drawer" {...props} />;
}
