"use client";

import Link from "next/link";
import { CorpusPage } from "@/components/corpus-page";
import { useLanguage } from "@/lib/i18n";
import { DoctorSessionBoundary } from "@/components/doctor-session-boundary";

function DoctorSessionBody() { const { t } = useLanguage(); return <div className="doctor-canvas"><a className="skip-link" href="#doctor-session">{t("doctorPreview.skipSession", "Skip to session status")}</a><header className="doctor-topbar"><Link prefetch={false} className="doctor-brand" href="/doctor-preview"><span className="doctor-brand-mark">UZ</span><span><strong>UzCure</strong><small>{t("doctorPreview.brandSub", "Clinical workspace")}</small></span></Link><Link prefetch={false} className="doctor-topbar-link" href="/login">{t("doctorPreview.signIn", "Open React sign in")} <span aria-hidden="true">-&gt;</span></Link></header><main id="doctor-session" className="doctor-main session-main" tabIndex={-1}><DoctorSessionBoundary /></main></div>; }

export default function DoctorSessionPage() {
  return (
    <CorpusPage>
      <DoctorSessionBody />
    </CorpusPage>
  );
}
