"use client";

/**
 * Holds every doctor workspace route while the server holds the session for a
 * specialty choice (ADD-SPEC-005 / ADD-SPEC-009).
 *
 * Sign-in already sends such a doctor to the selection step
 * (lib/doctor-specialty.ts `routeAfterSignIn`). This gate covers every other
 * way in: a reload, a restored session, a bookmark, a notification deep link,
 * a second tab, or MyHub opened directly. It is mounted once in
 * app/dashboard/layout.tsx, beside PasswordChangeGuard and for the same reason:
 * it has to sit above every route, and each route's WorkspaceShell is too deep.
 *
 * Two signals, one outcome:
 *   - on mount, the doctor's profession (`specialty: null` means held; one read
 *     per layout mount, and the layout survives same-document navigation);
 *   - at any time, the API's 428 SPECIALTY_REQUIRED, announced once by
 *     lib/api.ts, for a hold that begins while a workspace is open.
 * Both replace the current entry with /specialty?next=<where the doctor was
 * going>, so the destination is preserved and Back does not land on a held
 * workspace. Read-only demonstration sessions are never held
 * (specialty_required is false for them).
 */
import { useEffect, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { LoaderCircle } from "lucide-react";

import { useSession } from "@/components/uz/session";
import { WbCard } from "@/components/uz/workbench";
import { specialtyRequiredEvent } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { needsSpecialtyStep, readDoctorProfession, specialtyStepHref } from "@/lib/doctor-specialty";

function currentPath(): string {
  return `${window.location.pathname}${window.location.search}`;
}

export function DoctorSpecialtyGate({ children }: { children: ReactNode }) {
  const session = useSession();
  const router = useRouter();
  const { t } = useLanguage();
  const [cleared, setCleared] = useState<number | null>(null);

  const applies = session.status === "ready" && session.role === "doctor" && !session.readOnly && session.userId !== null;
  /* The server already decided in /auth/session-context (`specialty_required`,
     ADD-SPEC-009), which SessionProvider read before anything here mounted.
     When it sent the field, that answer is used as it stands: holding every
     doctor page behind a second round trip (/eb-feed/profession) cost one
     full request latency on each fresh load of the workspace. The profession
     read is kept only for an API that does not send the field yet. */
  const decided = session.specialtyRequired;
  const held = applies && decided !== false && cleared !== session.userId;

  useEffect(() => {
    const send = () => router.replace(specialtyStepHref(currentPath()));
    window.addEventListener(specialtyRequiredEvent, send);
    return () => window.removeEventListener(specialtyRequiredEvent, send);
  }, [router]);

  useEffect(() => {
    if (!held || decided !== true) return;
    router.replace(specialtyStepHref(currentPath()));
  }, [held, decided, router]);

  useEffect(() => {
    if (!held || decided !== null || session.userId === null) return;
    const userId = session.userId;
    const controller = new AbortController();
    // The profession, not a second /auth/session-context read: SessionProvider
    // already made the one session decision for this mount (workspace-auth
    // "one shared session decision per full mount"), and the profession is
    // one of the endpoints the API leaves open while it holds the doctor.
    void readDoctorProfession(controller.signal).then((profession) => {
      if (controller.signal.aborted) return;
      if (needsSpecialtyStep(profession)) {
        router.replace(specialtyStepHref(currentPath()));
        return;
      }
      setCleared(userId);
    });
    return () => controller.abort();
  }, [held, decided, session.userId, router]);

  /* The hold renders no workspace (no shell, no route): one quiet status card
     in the middle of the viewport, in the workbench's own surface, until the
     specialty step takes over or the doctor is cleared. */
  if (held)
    return (
      <div aria-busy="true" aria-live="polite" className="grid min-h-dvh place-content-center bg-background p-gutter" role="status">
        <WbCard as="div" className="min-h-14 flex-row items-center gap-3 px-panel py-3">
          <LoaderCircle aria-hidden="true" className="size-4 shrink-0 animate-spin text-soft-foreground motion-reduce:animate-none" />
          <p className="text-paragraph-sm text-foreground">{t("specStepChecking", "Checking your workspace setup")}</p>
        </WbCard>
      </div>
    );
  return <>{children}</>;
}
