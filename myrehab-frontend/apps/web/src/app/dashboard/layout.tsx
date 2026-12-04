import type { ReactNode } from "react";

import { DoctorSpecialtyGate } from "@/components/doctor-specialty-gate";
import { PasswordChangeGuard } from "@/components/password-change-guard";
import { SessionProvider } from "@/components/uz/session";
import { ToastProvider } from "@/components/uz/ui/toast";
import { WorkspaceLoader } from "@/components/uz/workspace-loader";

export default function DashboardLayout({ children }: { children: ReactNode }) {
  // Every authorised dashboard route owns exactly one WorkspaceShell. Keeping
  // navigation controls here mounted a second, hidden shell beneath all seven
  // role workspaces and duplicated authority/navigation logic. `/dashboard`
  // itself is only the role dispatcher and intentionally renders no clinical
  // navigation before its session decision completes.
  //
  // SessionProvider IS mounted here, and this is the one shared piece of
  // state chrome deliberately lives above every route. `next/navigation`
  // keeps a layout's component instance alive across a same-document
  // navigation to a sibling route, so one session fetch now serves every
  // dashboard page a viewer visits in a tab, instead of each WorkspaceShell
  // re-fetching /auth/session-context (and briefly rendering zero nav links,
  // then shifting the header once the sign-out control arrives) on every
  // single navigation. WorkspaceShell's own SessionProvider becomes a no-op
  // passthrough under this one (see session.tsx) — it stays there only for
  // the landing preview, which mounts outside /dashboard.
  //
  // The guard below is not chrome either: it renders nothing. A forced
  // password change refuses every workspace route at once, so the remedy has
  // to be reachable from all of them, and each route's own WorkspaceShell is
  // too deep to be that place.
  //
  // DoctorSpecialtyGate is the same kind of decision for doctors: a doctor with
  // no recorded specialty is sent to /specialty before any workspace renders,
  // from whichever route they arrived at (ADD-SPEC-005). It passes every other
  // role and every read-only session straight through.
  //
  // ToastProvider is the one notification viewport for every workspace
  // route (components/uz/ui/toast.tsx): mounted here so a confirmation
  // survives the same-document navigation that often follows the action.
  //
  // WorkspaceLoader is the landing page's loader over a fresh load of the
  // workspace. Here, rather than in a route, because this layout outlives
  // same-document navigations: it covers the first paint and the session
  // decision, and a menu click never brings it back.
  return (
    <SessionProvider>
      <ToastProvider>
        <WorkspaceLoader />
        <PasswordChangeGuard />
        <DoctorSpecialtyGate>{children}</DoctorSpecialtyGate>
      </ToastProvider>
    </SessionProvider>
  );
}
