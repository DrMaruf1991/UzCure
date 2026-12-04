"use client";

import { useSession } from "@/components/uz/session";
import { routeForRole } from "@/lib/role-route";
import { useLanguage } from "@/lib/i18n";
import { LoaderCircle, Lock, WifiOff } from "lucide-react";
import { Button, LinkButton } from "@/components/uz/primitives";
import { WbFacts } from "@/components/uz/workbench";

import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

/**
 * The /dashboard dispatcher's body, inside the Doorway card: each state is a
 * short statement (a 16px mark in the state's tone, one line of title, one of
 * explanation) and its one next action — never a second card inside the card.
 */
function StateBlock({ icon, title, body, action, role, tone }: { icon: ReactNode; title: string; body: string; action?: ReactNode; role?: "status" | "alert"; tone: "brand" | "danger" }) {
  return (
    <div className="grid gap-4" role={role}>
      <div className="grid gap-1">
        <h2 className="flex items-center gap-2 text-foreground">
          <span aria-hidden="true" className={tone === "danger" ? "grid shrink-0 text-danger [&_svg]:size-4" : "grid shrink-0 text-primary [&_svg]:size-4"}>
            {icon}
          </span>
          {title}
        </h2>
        <p className="text-paragraph-sm text-muted-foreground">{body}</p>
      </div>
      {action}
    </div>
  );
}

export function DashboardGate() {
  const { t, ui, lang } = useLanguage();
  const router = useRouter();
  const { status, role, mustChangePassword } = useSession();
  /* A session that must change its password gets no role route: PasswordChangeGuard is already sending it away. */
  const roleRoute = status === "ready" && !mustChangePassword ? routeForRole(role) : null;
  /* SessionProvider (dashboard layout) owns the session read and the
     must-change-password redirect; this page only reacts to its result. */
  useEffect(() => {
    if (!roleRoute) return;
    router.replace(roleRoute);
    const redirectFallback = window.setTimeout(() => { if (window.location.pathname === "/dashboard") window.location.replace(roleRoute); }, 1500);
    return () => window.clearTimeout(redirectFallback);
  }, [roleRoute, router]);
  const redirectRoute = status === "ready" && mustChangePassword ? "/password-change" : roleRoute;
  const state = status === "loading" ? "loading" : status === "signed-out" ? "signed-out" : status === "error" ? "error" : redirectRoute ? "redirecting" : "ready";

  if (state === "loading") {
    return (
      <div aria-busy="true" aria-live="polite" className="grid gap-3" role="status">
        <span className="sr-only">{t("dashLoading", "Checking your secure workspace")}</span>
        <span className="uz-shimmer h-4 w-48 max-w-full rounded-sm bg-weak" />
        <span className="uz-shimmer h-3 w-full rounded-sm bg-weak" />
        <span className="uz-shimmer h-3 w-3/4 rounded-sm bg-weak" />
      </div>
    );
  }
  // "The backend confirmed your role" spoke to the reader in implementation
  // vocabulary. The product already holds this line elsewhere:
  // doctor-patient-dashboard-localization.spec.ts asserts the doctor Today page
  // does not contain /clinical service|backend/i. Rewritten in clinical
  // language, then translated.
  if (state === "redirecting") {
    return (
      <StateBlock
        action={<LinkButton className="w-full" href={redirectRoute ?? "/dashboard"} variant="primary">{t("dashContinue", "Continue to workspace")}</LinkButton>}
        body={t("dashRedirectBody", "Your role is confirmed. If this page does not open on its own, continue to your workspace.")}
        icon={<LoaderCircle className="animate-spin motion-reduce:animate-none" />}
        role="status"
        title={t("dashRedirectTitle", "Opening your workspace.")}
        tone="brand"
      />
    );
  }
  if (state === "signed-out") {
    return (
      <StateBlock
        action={<LinkButton className="w-full" href="/login" variant="primary">{ui("sharedStateSignIn", "Sign in securely")}</LinkButton>}
        body={t("dashSignedOut", "Sign in to continue to your clinical workspace. No patient data is loaded until your session is confirmed.")}
        icon={<Lock />}
        title={ui("sharedStateSignedOutTitle", "Sign in to continue.")}
        tone="brand"
      />
    );
  }
  if (state === "error") {
    return (
      <StateBlock
        action={<Button className="w-full" onClick={() => window.location.reload()} variant="primary">{ui("sharedStateRetry", "Try again")}</Button>}
        body={t("dashErrorBody", "Nothing clinical was opened. Check your connection and try again.")}
        icon={<WifiOff />}
        role="alert"
        title={t("dashErrorTitle", "We could not verify this session.")}
        tone="danger"
      />
    );
  }
  return (
    <div className="grid gap-4">
      <div className="grid gap-1">
        <h2 className="text-foreground">{t("dashWelcome", "Welcome back.")}</h2>
        <p className="text-paragraph-sm text-muted-foreground">
          {t("dashReadyBody", "You are signed in. Your workspace opens according to the access your care organisation has granted you.")}
        </p>
      </div>
      <WbFacts
        items={[
          { key: "role", label: t("roleLabel", "Role"), value: role ?? t("dashRoleAssigned", "Assigned by care team") },
          { key: "language", label: t("langLabel", "Language"), value: lang },
        ]}
      />
    </div>
  );
}
