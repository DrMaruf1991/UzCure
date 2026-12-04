"use client";

/**
 * Align UI Notification (alignui notification.tsx + toast-alert.tsx) on Base
 * UI's Toast: a white 16px-radius card with the stacked custom-md shadow,
 * the status icon, a label-sm title, a paragraph-sm body and a dismiss
 * button; bottom-right on a wide screen, top on a phone. Base UI supplies the
 * live region, F6 landmark navigation, swipe-to-dismiss, pause-on-hover and
 * the auto-dismiss timer.
 *
 * `notify()` is a module-level manager so any handler — including code
 * outside a component — can confirm an action without threading a hook.
 * <ToastProvider> is mounted once, in the dashboard layout.
 */
import type { ReactNode } from "react";
import { Toast } from "@base-ui/react/toast";
import { AlertCircle, AlertTriangle, CheckCircle2, Info, X } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";

type Status = "success" | "error" | "warning" | "information";

const manager = Toast.createToastManager();

/** Queue a notification. Errors stay until dismissed; everything else leaves after 5s. */
export function notify({ title, description, status = "success", timeout }: { title: string; description?: string; status?: Status; timeout?: number }) {
  return manager.add({ title, description, type: status, timeout: timeout ?? (status === "error" ? 0 : 5000), priority: status === "error" ? "high" : "low" });
}

const ICON: Record<Status, typeof Info> = { success: CheckCircle2, error: AlertCircle, warning: AlertTriangle, information: Info };
const ICON_TONE: Record<Status, string> = { success: "text-success", error: "text-danger", warning: "text-warning", information: "text-primary" };

function isStatus(value: unknown): value is Status {
  return value === "success" || value === "error" || value === "warning" || value === "information";
}

function ToastList() {
  const { toasts } = Toast.useToastManager();
  const { t } = useLanguage();
  const closeLabel = t("toastDismiss", "Dismiss notification");
  /* Base UI names the toast landmark "Notifications" in English unless told
     otherwise; every ru/uz/uz-Cyrl screen announced it in English (LIVE preview
     sweep, 2026-10-09). */
  const regionLabel = t("toastRegion", "Notifications");
  return (
    <Toast.Portal>
      {/* The viewport is an empty padded box whenever no toast is showing,
          and on a phone it sits over the header: without pointer-events-none
          it swallowed taps on the menu, search and bell buttons beneath it.
          Only the toasts themselves take the pointer. */}
      <Toast.Viewport aria-label={regionLabel} className="pointer-events-none fixed inset-x-0 top-0 z-[var(--uz-z-floating)] mx-auto flex w-full max-w-[26rem] flex-col gap-3 p-4 outline-none sm:inset-x-auto sm:top-auto sm:right-0 sm:bottom-0 sm:p-6">
        {toasts.map((item) => {
          const status: Status = isStatus(item.type) ? item.type : "information";
          const Icon = ICON[status];
          return (
            <Toast.Root
              key={item.id}
              toast={item}
              className="uz-toast pointer-events-auto relative grid grid-cols-[auto_minmax(0,1fr)_auto] items-start gap-3 rounded-2xl bg-surface-1 p-4 text-foreground shadow-custom-md"
            >
              <Icon aria-hidden="true" className={cn("mt-px size-5", ICON_TONE[status])} />
              <div className="min-w-0">
                {/* A <p>, not the default heading: the viewport is portalled to <body>,
                    outside .uz-app, where the legacy global h2 rule would
                    paint it as a display serif. */}
                <Toast.Title render={<p />} className="text-sm font-medium text-foreground" />
                <Toast.Description className="mt-1 text-sm text-muted-foreground" />
              </div>
              <Toast.Close
                aria-label={closeLabel}
                className="-m-2.5 grid size-10 place-content-center rounded-lg text-soft-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground"
              >
                <X aria-hidden="true" className="size-5" />
              </Toast.Close>
            </Toast.Root>
          );
        })}
      </Toast.Viewport>
    </Toast.Portal>
  );
}

export function ToastProvider({ children }: { children: ReactNode }) {
  return (
    <Toast.Provider toastManager={manager}>
      {children}
      <ToastList />
    </Toast.Provider>
  );
}
