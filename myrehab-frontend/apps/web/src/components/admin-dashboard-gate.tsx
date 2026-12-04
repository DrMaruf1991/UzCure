"use client";

/**
 * The system administrator's Overview: the platform's figures, what they are
 * made of, and where each part of the platform is managed.
 *
 *   StatStrip       the six figures of GET /admin/dashboard
 *   work grid       main: "System overview" — doctors by verification and
 *                   accounts by role, each against its whole; side: the
 *                   administration sections, one row each, the pending
 *                   verification count on the doctors row. Both cards share
 *                   the row height.
 */
import { apiUrl, apiHeaders } from "@/lib/api";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { ChevronRight } from "lucide-react";

import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { adminPagesCopy } from "@/lib/admin-pages-copy";
import { useSession } from "@/components/uz/session";
import { OPERATIONS_ENDPOINTS } from "@/components/operations-endpoints";
import { OperationsOverviewCard, OperationsStatStrip } from "@/components/operations-route-gate";
import { AdminSkeleton, WorkGrid } from "@/components/admin-ui-parts";
import { Badge } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { WbBody, WbCard, WbHeader, WbList } from "@/components/uz/workbench";

type State = "loading" | "signed-out" | "forbidden" | "ready" | "empty" | "error";

/* The figures and their breakdowns are the "admin-dashboard" preset's own
   definitions (operations-endpoints.ts), read from the same payload, so
   Overview and the System dashboard can never disagree about the platform's
   numbers. */
const preset = OPERATIONS_ENDPOINTS["admin-dashboard"][0];

type Section = { href: string; titleKey: string; title: string; description: "navClinics" | "navUsers" | "navDoctors" | "navClinicAdmins" | "navAnalytics" | "navAudit" };

const SECTIONS: Section[] = [
  { href: "/dashboard/admin-clinics-network", titleKey: "adminClinicsNetworkTitle", title: "Clinics", description: "navClinics" },
  { href: "/dashboard/admin-users-mgmt", titleKey: "adminUsersMgmt", title: "Users", description: "navUsers" },
  { href: "/dashboard/admin-doctors", titleKey: "docTitle", title: "Doctors", description: "navDoctors" },
  { href: "/dashboard/admin-clinic-admins", titleKey: "adminClinicAdminsTitle", title: "Clinic admins", description: "navClinicAdmins" },
  { href: "/dashboard/admin-analytics", titleKey: "adminAnalytics", title: "Analytics", description: "navAnalytics" },
  { href: "/dashboard/admin-audit", titleKey: "adAuditTitle", title: "Audit log", description: "navAudit" },
];

export function AdminDashboardGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const words = adminPagesCopy[lang];
  const [state, setState] = useState<State>("loading");
  const [payload, setPayload] = useState<unknown>(null);
  const [loadedAt, setLoadedAt] = useState(0);
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      if (session.role !== "admin" && session.role !== "system_admin") { setState("forbidden"); return; }
      setState("loading");
      const dashboard = await fetch(apiUrl("/admin/dashboard"), { credentials: "include", headers: apiHeaders(), signal: controller.signal });
      if (dashboard.status === 401) { setState("signed-out"); return; }
      if (dashboard.status === 403) { setState("forbidden"); return; }
      if (!dashboard.ok) throw new Error("dashboard");
      const next: unknown = await dashboard.json();
      /* The payload used to be measured for emptiness and then discarded, so a
         200 carrying 83 users and 75 patients rendered a heading and nothing
         else. Keep the figures and show them. */
      setPayload(next);
      setLoadedAt(Date.now());
      setState(next && typeof next === "object" && Object.keys(next).length ? "ready" : "empty");
    };
    /* Only this effect's own cleanup is silent; any other abort is a failure. */
    load().catch(() => { if (controller.signal.aborted) return; setState("error"); });
    return () => controller.abort();
  }, [session.role, nonce]);

  const stats = useMemo(() => (preset.stats ? preset.stats(payload) : []), [payload]);
  const breakdowns = useMemo(() => (preset.breakdowns ? preset.breakdowns(payload) : []), [payload]);

  if (state === "loading") return <AdminSkeleton figures={6} label={t("adminLoading", "Loading…")} layout="grid" />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState />;
  if (state === "error") return <ErrorState onRetry={() => setNonce((value) => value + 1)} />;
  if (state === "empty") return <EmptyState title={t("adminNoData", "No data available")} description={t("adminNoMetricsDesc", "The workspace is connected, but the service returned no current metrics.")} />;

  const pending = stats.find((stat) => stat.labelKey === "docPendingTitle")?.value;
  /* The shell already shows the "System admin" line under this route's h1,
     so the overview card leads with its own heading rather than repeating it. */
  return (
    <div className="grid min-w-0 gap-section">
      <OperationsStatStrip stats={stats} label={t("adminDashTitle", "System overview")} />

      <WorkGrid>
        <OperationsOverviewCard
          meta={loadedAt ? <LoadedTime at={loadedAt} /> : undefined}
          breakdowns={breakdowns}
          description={t("adminDashDesc", "Platform health, user activity, and institutional metrics.")}
          title={t("adminDashTitle", "System overview")}
          titleId="admin-overview-title"
        />

        <WbCard aria-labelledby="admin-sections-title">
          <WbHeader description={words.adminNavDescription} title={words.adminNavTitle} titleId="admin-sections-title" />
          <WbBody flush>
            <WbList>
              {SECTIONS.map((section) => {
                const badge = section.href === "/dashboard/admin-doctors" && typeof pending === "number" && pending > 0 ? fill(words.pendingCount, { count: formatNumber(lang, pending) }) : null;
                return (
                  <li key={section.href}>
                    <Link
                      href={section.href}
                      prefetch={false}
                      className="group/link flex min-h-14 items-center gap-3 px-panel py-3 text-foreground no-underline transition-colors duration-200 hover:bg-weak"
                    >
                      <span className="grid min-w-0 flex-1 gap-0.5">
                        <span className="text-label-sm text-foreground">{t(section.titleKey, section.title)}</span>
                        <span className="text-paragraph-xs text-muted-foreground">{words[section.description]}</span>
                      </span>
                      {badge ? <Badge tone="warning">{badge}</Badge> : null}
                      <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-soft-foreground transition-transform duration-200 group-hover/link:translate-x-0.5" />
                    </Link>
                  </li>
                );
              })}
            </WbList>
          </WbBody>
        </WbCard>
      </WorkGrid>
    </div>
  );
}

/**
 * When this page read the figures (the kit's LoadedAt, as one inline line so
 * it sits on the overview card's title row instead of wrapping the header).
 */
function LoadedTime({ at }: { at: number }) {
  const { t, lang } = useLanguage();
  const date = new Date(at);
  const time = formatDateTime(lang, date, { dateStyle: "medium", timeStyle: "short" });
  return (
    <time data-state="loaded-at" dateTime={date.toISOString()}>
      {fill(t("sharedStateLoadedAt", "Loaded at {time}"), { time })}
    </time>
  );
}
