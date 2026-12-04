"use client";

import { apiUrl, apiHeaders } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";

import { useEffect, useState } from "react";
import { CheckCircle2, CircleAlert, LoaderCircle, LockKeyhole } from "lucide-react";

type SessionState = "loading" | "signed-out" | "available" | "error";

export function DoctorSessionBoundary() {
  const { t } = useLanguage();
  const [state, setState] = useState<SessionState>("loading");
  useEffect(() => {
    const controller = new AbortController();
    fetch(apiUrl("/auth/session-context"), { credentials: "include", headers: apiHeaders(), signal: controller.signal })
      .then(response => { if (response.status === 401) { setState("signed-out"); return null; } if (!response.ok) throw new Error(`Session contract returned ${response.status}`); return response.json(); })
      .then(payload => { if (payload) setState("available"); })
      .catch(error => { if (error.name !== "AbortError") setState("error"); });
    return () => controller.abort();
  }, []);
  const copy = { loading: [t("doctorSession.loadingTitle", "Checking secure session"), t("doctorSession.loadingBody", "Contacting the live clinical backend without exposing identity data.")], "signed-out": [t("doctorSession.signedOutTitle", "No active session"), t("doctorSession.signedOutBody", "The backend rejected this request as unauthenticated. Sign in through the React login flow before clinical routes can open.")], available: [t("doctorSession.availableTitle", "Session contract available"), t("doctorSession.availableBody", "The backend accepted the session context request. Clinical permissions still remain server-authoritative.")], error: [t("doctorSession.errorTitle", "Session check unavailable"), t("doctorSession.errorBody", "The live backend did not return a usable session response. No clinical action is enabled.")] }[state];
  const Icon = state === "loading" ? LoaderCircle : state === "error" ? CircleAlert : state === "available" ? CheckCircle2 : LockKeyhole;
  return <section className={`session-boundary session-${state}`} aria-labelledby="session-boundary-title"><Icon aria-hidden="true" className={state === "loading" ? "is-spinning" : ""} /><div><p className="eyebrow">{t("doctorSession.eyebrow", "Live backend contract")}</p><h1 id="session-boundary-title">{copy[0]}</h1><p>{copy[1]}</p></div></section>;
}
