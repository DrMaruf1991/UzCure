"use client";

import Link from "next/link";
import { CorpusPage } from "@/components/corpus-page";
import { useLanguage } from "@/lib/i18n";
import { DoctorSettings } from "@/components/doctor-settings";

function DoctorSettingsBody() { const { t } = useLanguage(); return <div className="doctor-canvas"><a className="skip-link" data-skip-link="" href="#doctor-settings">{t("doctorPreview.skipSettings", "Skip to settings")}</a><header className="doctor-topbar"><Link prefetch={false} className="doctor-brand" href="/doctor-preview"><span className="doctor-brand-mark">UZ</span><span><strong>UzCure</strong><small>{t("doctorPreview.brandSub", "Clinical workspace")}</small></span></Link><Link prefetch={false} className="doctor-topbar-link" href="/login">{t("doctorPreview.signIn", "Open React sign in")} <span aria-hidden="true">-&gt;</span></Link></header><main id="doctor-settings" className="doctor-main settings-main" tabIndex={-1}><DoctorSettings /></main></div>; }

export default function DoctorSettingsPage() {
  return (
    <CorpusPage>
      <DoctorSettingsBody />
    </CorpusPage>
  );
}
