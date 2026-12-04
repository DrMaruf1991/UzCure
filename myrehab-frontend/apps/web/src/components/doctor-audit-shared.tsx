"use client";

import { useEffect, useState } from "react";

import { useSession } from "@/components/uz/session";
import { workspaceGateState } from "@/components/uz/workspace-gate";
import { apiFetch } from "@/lib/api";
import { auditCopy } from "@/lib/audit-copy";
import { useLanguage } from "@/lib/i18n";
import { kitCopy } from "@/lib/kit-copy";
import { RiIcon } from "./uz/align";
import { useAuditState, useAuditUrl } from "./uz/audit/audit-state";
import { StatStripSkeleton, StateWidget, WidgetSkeleton } from "./uz/audit/widgets";
import { Absent, Button, LinkButton } from "./uz/primitives";

export type AuditLoad<T> =
  | { state: "loading" }
  | { state: "signed-out" }
  | { state: "forbidden" }
  | { state: "unavailable" }
  | { state: "invalid-range" }
  | { state: "error"; retry: () => void }
  | { state: "ready"; data: T };

/**
 * GET one doctor-audit endpoint.
 *
 * A changed `path` keeps the previous answer on screen until the new one lands,
 * so changing a date or a page does not blank the section and shove everything
 * below it; this route has already paid for that layout shift once (CLS 0.105,
 * measured on staging). Access is a fact and is said as such, never rendered
 * as an empty result.
 *
 * The shared session is resolved through workspaceGateState BEFORE the request,
 * and the effect re-runs on session.status: a session still loading, signed out
 * or failed must not be reported as "forbidden" (scripts/check-route-semantics.mjs
 * holds this file to that, as it held the gate this replaced).
 */
export function useAuditData<T>(path: string): AuditLoad<T> {
  const session = useSession();
  const [load, setLoad] = useState<AuditLoad<T>>({ state: "loading" });
  const [nonce, setNonce] = useState(0);
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const gate = workspaceGateState(session, "doctor");
        if (gate === "loading") return;
        if (gate === "signed-out" || gate === "forbidden") { if (active) setLoad({ state: gate }); return; }
        if (gate === "error") throw new Error("session");
        const response = await apiFetch(path);
        if (!active) return;
        if (response.status === 401) { setLoad({ state: "signed-out" }); return; }
        if (response.status === 403) { setLoad({ state: "unavailable" }); return; }
        // The server refused the dates themselves; asking again with the same dates cannot succeed.
        if (response.status === 422) { setLoad({ state: "invalid-range" }); return; }
        if (!response.ok) throw new Error(String(response.status));
        const data = (await response.json()) as T;
        if (active) setLoad({ state: "ready", data });
      } catch {
        if (active) setLoad({ state: "error", retry: () => { setLoad({ state: "loading" }); setNonce((n) => n + 1); } });
      }
    })();
    return () => { active = false; };
  }, [path, nonce, session, session.status]);
  return load;
}

/* ------------------------------------------------------------ the page's parts -- */

type NotReady = Exclude<AuditLoad<never>, { state: "ready" }>;

/**
 * Every state of an audit read that is not its data, in the data's place.
 * Loading is sketched in the shape of the tab's own widgets. Access is said as
 * a fact ("unavailable", "forbidden"); a range the server refused offers the
 * default range instead of a retry that would fail again; a failure says
 * nothing was substituted — none of them ever reads as an empty audit.
 */
export function AuditNotReady({ load, kind }: { load: NotReady; kind: "clinical" | "finance" }) {
  const { t, lang } = useLanguage();
  const copy = auditCopy[lang];
  const { update } = useAuditUrl();
  const { setCustomOpen } = useAuditState();
  if (load.state === "loading") {
    return (
      <div aria-busy="true" className="grid min-w-0 grid-cols-12 gap-section" role="status">
        <span className="sr-only">{t("adtLoading", "Loading the audit…")}</span>
        <div className="col-span-12">
          <StatStripSkeleton count={kind === "clinical" ? 5 : 6} layout={kind === "clinical" ? "five" : "six"} />
        </div>
        {kind === "clinical" ? (
          <>
            <WidgetSkeleton className="col-span-12 min-h-[28rem] min-[90rem]:col-span-8" rows={7} />
            <div className="col-span-12 grid content-start gap-section md:grid-cols-2 min-[90rem]:col-span-4 min-[90rem]:grid-cols-1">
              <WidgetSkeleton rows={3} />
              <WidgetSkeleton rows={4} />
            </div>
          </>
        ) : (
          <>
            <WidgetSkeleton chart className="col-span-12 min-h-80 xl:col-span-8" />
            <div className="col-span-12 grid content-start gap-section md:grid-cols-2 xl:col-span-4 xl:grid-cols-1">
              <WidgetSkeleton rows={3} />
              <WidgetSkeleton rows={2} />
            </div>
            <WidgetSkeleton className="col-span-12" rows={5} />
          </>
        )}
      </div>
    );
  }
  if (load.state === "signed-out") {
    return (
      <StateWidget
        action={
          <LinkButton href="/login" variant="primary">
            <RiIcon className="text-lg" name="login-box-line" />
            {t("sharedStateSignIn", "Sign in securely")}
          </LinkButton>
        }
        className="min-h-96"
        description={t("auditSignedOutBody", "Sign in before any decision log is requested.")}
        icon="lock-line"
        state="signed-out"
        title={t("auditSignedOutTitle", "Your audit trail stays protected.")}
        tone="primary"
      />
    );
  }
  if (load.state === "forbidden") {
    return (
      <StateWidget
        action={<LinkButton href="/dashboard" variant="secondary">{t("backToLogin", "Return to dashboard")}</LinkButton>}
        className="min-h-96"
        description={t("auditForbiddenBody", "Your current role cannot open doctor-scoped decision logs.")}
        icon="forbid-2-line"
        state="forbidden"
        title={t("auditForbiddenTitle", "This audit trail is for doctors.")}
      />
    );
  }
  if (load.state === "unavailable") {
    return (
      <StateWidget
        className="min-h-96"
        icon="shield-keyhole-line"
        role="status"
        state="unavailable"
        title={t("adtUnavailable", "The audit is shown to verified doctors with an active clinic membership.")}
        tone="primary"
      />
    );
  }
  if (load.state === "invalid-range") {
    return (
      <StateWidget
        action={
          <Button
            onClick={() => {
              setCustomOpen(false);
              update({ from: "", to: "" });
            }}
            variant="secondary"
          >
            <RiIcon className="text-lg" name="calendar-line" />
            {copy.resetRange}
          </Button>
        }
        className="min-h-96"
        icon="calendar-close-line"
        role="alert"
        state="invalid-range"
        title={t("adtRangeInvalid", "Choose a range of up to 366 days that starts before it ends.")}
        tone="warning"
      />
    );
  }
  return (
    <StateWidget
      action={
        <Button onClick={load.retry} variant="secondary">
          <RiIcon className="text-lg" name="refresh-line" />
          {t("sharedStateRetry", "Try again")}
        </Button>
      }
      className="min-h-96"
      icon="wifi-off-line"
      role="alert"
      state="error"
      title={t("adtLoadError", "The audit could not be loaded. Nothing was substituted.")}
      tone="danger"
    />
  );
}

/** A server decimal string and its currency, printed as sent; the code set smaller beside it. */
export function MoneyValue({ value, currency }: { value: string | null | undefined; currency: string | null | undefined }) {
  const { lang } = useLanguage();
  if (value === null || value === undefined || value === "") return <Absent label={kitCopy[lang].noFigure} />;
  return (
    <>
      <span>{value}</span>
      {currency ? (
        <>
          {" "}
          <span className="text-[0.6em] font-normal tracking-normal whitespace-nowrap text-soft-foreground">{currency}</span>
        </>
      ) : null}
    </>
  );
}
