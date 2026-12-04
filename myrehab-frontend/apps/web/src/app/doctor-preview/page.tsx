"use client";

import {
  Activity,
  ArrowUpRight,
  CalendarDays,
  ClipboardPlus,
  FileCheck2,
  HeartPulse,
  LockKeyhole,
  MessageSquareText,
  ShieldCheck,
  Stethoscope,
  UsersRound,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import Link from "next/link";
import { CorpusPage } from "@/components/corpus-page";
import { useLanguage } from "@/lib/i18n";

/* Every visible word is a locale key (doctorPreview.*): this page is reachable
   by URL in all four languages (FE-8). */
const workflows = [
  {
    name: ["doctorPreview.wfToday", "Today"] as const,
    description: ["doctorPreview.wfTodayBody", "Prioritized workload, monitoring alerts, and scheduled clinical work."] as const,
    href: "/dashboard/today",
    icon: CalendarDays,
  },
  {
    name: ["doctorPreview.wfPatients", "My patients"] as const,
    description: ["doctorPreview.wfPatientsBody", "Assigned patient roster and the entry point to each longitudinal record."] as const,
    href: "/dashboard/patients",
    icon: UsersRound,
  },
  {
    name: ["doctorPreview.wfComposer", "Plan composer"] as const,
    description: ["doctorPreview.wfComposerBody", "Evidence-aware rehabilitation plan drafting, review, and approval."] as const,
    href: "/dashboard/composer",
    icon: ClipboardPlus,
  },
];

const migrationSequence = [
  ["01", ["doctorPreview.step1", "Session contract"], ["doctorPreview.step1Body", "Preserve httpOnly auth, CSRF, clinic scope, logout, and recovery behavior."]],
  ["02", ["doctorPreview.step2", "Read-only workload"], ["doctorPreview.step2Body", "Connect server-ranked workload with verified empty, loading, and failure states."]],
  ["03", ["doctorPreview.step3", "Patient context"], ["doctorPreview.step3Body", "Migrate patient access checks and record navigation without widening permissions."]],
  ["04", ["doctorPreview.step4", "Clinical mutations"], ["doctorPreview.step4Body", "Move plan and monitoring actions only after audit and rollback gates pass."]],
] as const;

function DoctorPreviewBody() {
  const { t } = useLanguage();
  return (
    <div className="doctor-canvas">
      <a className="skip-link" data-skip-link="" href="#doctor-main">{t("doctorPreview.skip", "Skip to workspace")}</a>
      <header className="doctor-topbar">
        {/* The product is UzCure. This page carried the retired "NewMyRehab"
            name in its brand mark and its accessible link label, so a screen
            reader announced a brand that no longer exists. */}
        <Link prefetch={false} className="doctor-brand" href="/" aria-label={t("doctorPreview.brandLabel", "UzCure clinical workspace overview")}>
          <span className="doctor-brand-mark" aria-hidden="true"><HeartPulse /></span>
          <span><strong>UzCure</strong><small>{t("doctorPreview.brandSub", "Clinical workspace")}</small></span>
        </Link>
        <div className="flex items-center gap-3">
          <Link prefetch={false} className={buttonVariants({ variant: "secondary", size: "compact" })} href="/login">{t("doctorPreview.signIn", "Open React sign in")} <ArrowUpRight aria-hidden="true" className="size-3.5" /></Link>
        </div>
      </header>

      <div className="doctor-frame">
        <aside className="doctor-rail" aria-label={t("doctorPreview.railLabel", "Preview sections")}>
          <p className="rail-label">{t("doctorPreview.railTitle", "Workspace")}</p>
          <nav>
            <a className="rail-link is-active" href="#overview"><Activity aria-hidden="true" /> {t("doctorPreview.navOverview", "Overview")}</a>
            <a className="rail-link" href="#workflows"><Stethoscope aria-hidden="true" /> {t("doctorPreview.navWorkflows", "Workflows")}</a>
            <a className="rail-link" href="#migration"><FileCheck2 aria-hidden="true" /> {t("doctorPreview.navMigration", "Migration gate")}</a>
          </nav>
          <div className="rail-safety">
            <LockKeyhole aria-hidden="true" />
            <p><strong>{t("doctorPreview.privacyTitle", "Privacy boundary")}</strong>{t("doctorPreview.privacyBody", "This preview does not consume authentication, clinical APIs, or PHI.")}</p>
          </div>
        </aside>

        <main id="doctor-main" className="doctor-main" tabIndex={-1}>
          <section id="overview" className="doctor-intro" aria-labelledby="doctor-title">
            <div>
              <Badge className="mb-5"><span className="status-dot" aria-hidden="true" /> {t("doctorPreview.badge", "Design proof")}</Badge>
              <p className="eyebrow">{t("doctorPreview.eyebrow", "Doctor workspace candidate")}</p>
              <h1 id="doctor-title">{t("doctorPreview.titleLead", "Clinical clarity,")}<br />{t("doctorPreview.titleTail", "without the dashboard noise.")}</h1>
              <p>{t("doctorPreview.intro", "Purpose-built for rehabilitation teams: urgent work first, patient context intact, and every clinical action traceable. This route proves the new visual system without claiming workflow parity.")}</p>
            </div>
          <div className="boundary-card">
              <ShieldCheck aria-hidden="true" />
              {/* The second sentence used to read "The production HTML application
                  remains authoritative while session and API contracts are
                  migrated." That stopped being true: the React workspace IS the
                  product — it serves every role with real authentication and
                  real clinical APIs, which is exactly what this page does not
                  do. A live page asserting the opposite misdescribes the system
                  to anyone who reaches it by URL. The two sentences that remain
                  are true and are the ones e2e/foundation.spec.ts pins. */}
              <div><span>{t("doctorPreview.boundaryLabel", "Current boundary")}</span><strong>{t("doctorPreview.boundaryValue", "Zero PHI connected")}</strong><p>{t("doctorPreview.privacyBody", "This preview does not consume authentication, clinical APIs, or PHI.")}</p><p>{t("doctorPreview.boundaryProduct", "It is a visual design proof. The React workspace linked below is the product, and it is where authentication, clinical data and every workflow actually live.")}</p></div>
          </div>
          <Link prefetch={false} className="settings-preview-link" href="/doctor-preview/settings">{t("doctorPreview.openSettings", "Open device settings")} <ArrowUpRight aria-hidden="true" /></Link>
          <Link prefetch={false} className="settings-preview-link" href="/doctor-preview/session">{t("doctorPreview.openSession", "Check live session contract")} <ArrowUpRight aria-hidden="true" /></Link>
          </section>

          <section className="signal-strip" aria-label={t("doctorPreview.signalLabel", "Migration status")}>
            <div><span>{t("doctorPreview.signalFramework", "Framework")}</span><strong>Next.js 16</strong></div>
            <div><span>{t("doctorPreview.signalUi", "UI system")}</span><strong>{t("doctorPreview.signalUiValue", "Customized shadcn")}</strong></div>
            <div><span>{t("doctorPreview.signalApis", "Clinical APIs")}</span><strong>{t("doctorPreview.signalApisValue", "Not connected")}</strong></div>
            <div><span>{t("doctorPreview.signalLegacy", "Legacy removal")}</span><strong>{t("doctorPreview.signalLegacyValue", "Blocked by parity gate")}</strong></div>
          </section>

          <section id="workflows" className="doctor-section" aria-labelledby="workflow-title">
            <div className="doctor-section-head">
              <div><p className="eyebrow">{t("doctorPreview.workflowsEyebrow", "Real routes, safe handoff")}</p><h2 id="workflow-title">{t("doctorPreview.workflowsTitle", "Core doctor workflows")}</h2></div>
              <p>{t("doctorPreview.workflowsBody", "Each card opens the matching React route. Protected clinical data still waits for the backend session boundary before loading.")}</p>
            </div>
            <div className="workflow-grid">
              {workflows.map(({ name, description, href, icon: Icon }, index) => (
                <Card key={name[0]} className="workflow-card" data-workflow-card="">
                  <CardHeader className="workflow-card-head"><span>0{index + 1}</span><Icon aria-hidden="true" /></CardHeader>
                  <CardContent className="workflow-card-body">
                    <h3>{t(name[0], name[1])}</h3><p>{t(description[0], description[1])}</p>
                    <Link prefetch={false} href={href} aria-label={t("doctorPreview.wfOpenLabel", "Open {name} in React workspace").replace("{name}", t(name[0], name[1]))}>{t("doctorPreview.wfOpen", "Open React workflow")} <ArrowUpRight aria-hidden="true" /></Link>
                  </CardContent>
                </Card>
              ))}
            </div>
          </section>

          <section id="migration" className="migration-panel" aria-labelledby="migration-title">
            <div className="migration-copy">
              <p className="eyebrow">{t("doctorPreview.migrationEyebrow", "Root-to-root replacement")}</p>
              <h2 id="migration-title">{t("doctorPreview.migrationTitle", "The safe path from HTML to React.")}</h2>
              <p>{t("doctorPreview.migrationBody", "We replace contracts in dependency order, verify the same journeys in both systems, then shift traffic with rollback intact.")}</p>
              <div className="migration-note"><MessageSquareText aria-hidden="true" /><span><strong>{t("doctorPreview.migrationNoteLead", "No big-bang rewrite.")}</strong> {t("doctorPreview.migrationNoteBody", "Working production behavior stays available until the matching React route is proven.")}</span></div>
            </div>
            <ol className="migration-list">
              {migrationSequence.map(([number, title, detail]) => (
                <li key={number}><span>{number}</span><div><strong>{t(title[0], title[1])}</strong><p>{t(detail[0], detail[1])}</p></div></li>
              ))}
            </ol>
          </section>
        </main>
      </div>
    </div>
  );
}

export default function DoctorPreviewPage() {
  return (
    <CorpusPage>
      <DoctorPreviewBody />
    </CorpusPage>
  );
}
