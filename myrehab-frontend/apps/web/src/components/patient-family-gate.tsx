"use client";

/**
 * Patient Family access — who can see which part of the patient's record, and
 * the patient's control over it (PAGE-043).
 *
 *   GET    /patient/family-access         members {id,name,relation,status,added_at,permissions} + permission_keys
 *   PATCH  /patient/family-access/{id}    { permissions: {key: bool} } → the whole screen as stored
 *   DELETE /patient/family-access/{id}    revoke (is_active=false) → the whole screen as stored
 *
 * Before: the page read /caregivers/my/caregivers, counted every link as an
 * "Active supporter" (the seeded caregiver showed "Active 1" beside an
 * "Invitation pending" card), printed the raw relation enum, and gave the
 * patient no way to see or change what a supporter may view, nor to remove
 * them.
 *
 * Every change re-renders from the server's returned screen, never from a local
 * guess. The status shown is the server's own `status`. Where that status and
 * the caregiver's real access disagree (a "pending" link that already reads
 * records), that is a backend rule conflict filed as
 * coord/requests/backend-o1-caregiver-pending-but-authorized.md.
 *
 * Inviting someone is not offered on the web: the invite answer is a
 * `/caregiver/accept?token=` path that no web route serves, so a shared link
 * would be dead.
 *
 * LAYOUT (round 4). The two counts, the section's title row, then one card
 * per supporter in an equal-height peer set: who they are and their status,
 * what they may see and do (one checkbox row per permission), and the
 * protected-contact note with "Remove access" at the foot.
 */
import { useCallback, useEffect, useState } from "react";
import { Lock, UsersRound } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { patientUiCopy } from "@/lib/patient-ui-copy";
import { cn } from "@/lib/utils";
import { Avatar, Badge, Button } from "@/components/uz/primitives";
import { ConfirmDialog } from "@/components/uz/confirm-dialog";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { Checkbox } from "@/components/uz/ui/choice";
import { WbBody, WbCard, WbFooter, WbHeader } from "@/components/uz/workbench";

type Member = {
  id: number;
  name: string;
  relation?: string | null;
  status: "active" | "pending";
  added_at?: string | null;
  permissions: Record<string, boolean>;
};

type Screen = { members: Member[]; permission_keys: string[] };

/** The screen as stored; a body without its lists is read as holding none. */
const asScreen = (body: unknown): Screen => {
  const value = (body && typeof body === "object" ? body : {}) as Partial<Screen>;
  return { members: Array.isArray(value.members) ? value.members : [], permission_keys: Array.isArray(value.permission_keys) ? value.permission_keys : [] };
};

const PERMISSION_FALLBACK: Record<string, string> = {
  progress: "Progress",
  exercises: "Exercises",
  pain_reports: "Pain reports",
  observations: "Observations",
  alerts: "Safety alerts",
  log_exercises: "Record exercises for me",
  message_doctor: "Message my doctor",
  labs: "Laboratory results",
};

export function PatientFamilyGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const ui = patientUiCopy[lang].family;
  const [state, setState] = useState<"loading" | "signed-out" | "forbidden" | "error" | "ready">("loading");
  const [screen, setScreen] = useState<Screen | null>(null);
  const [nonce, setNonce] = useState(0);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<Member | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      if (session.role !== "patient") return setState("forbidden");
      const response = await apiFetch("/patient/family-access", { signal: controller.signal });
      if (response.status === 401) return setState("signed-out");
      if (response.status === 403) return setState("forbidden");
      if (!response.ok) throw new Error(`patient/family-access ${response.status}`);
      setScreen(asScreen(await response.json()));
      setState("ready");
    })().catch(() => {
      if (controller.signal.aborted) return;
      setState("error");
    });
    return () => controller.abort();
  }, [session.role, nonce]);

  const permissionLabel = useCallback(
    (key: string) => t(`ptFamilyPerm_${key}`, PERMISSION_FALLBACK[key] ?? key.replaceAll("_", " ")),
    [t],
  );
  const relationLabel = useCallback(
    (value: string | null | undefined) =>
      value ? t(`ptFamilyRelation_${value.toLowerCase()}`, value) : t("ptFamilyHelper", "Supporter"),
    [t],
  );

  async function change(member: Member, request: () => Promise<Response>) {
    setBusyId(member.id);
    setActionError(null);
    try {
      const response = await request();
      if (!response.ok) throw new Error(String(response.status));
      setScreen(asScreen(await response.json()));
      return true;
    } catch {
      setActionError(t("ptFamilyChangeFailed", "The change was not saved. What you see is what is still in effect."));
      return false;
    } finally {
      setBusyId(null);
    }
  }

  if (state === "loading") return <FamilySkeleton label={t("ptFamilyLoading", "Loading your care circle")} />;
  if (state === "signed-out") return <SignedOutState description={t("ptFamilySignedOut", "Sign in securely to view the people you have authorized to support your recovery.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("ptFamilyForbidden", "Your current role cannot open patient family permissions.")} />;
  if (state === "error" || !screen) return <ErrorState heading={t("ptFamilyErrorTitle", "We could not load your care circle.")} body={t("ptFamilyErrorBody", "Your permissions were not changed. Try again once the service responds.")} onRetry={() => { setState("loading"); setNonce((n) => n + 1); }} />;

  const active = screen.members.filter((member) => member.status === "active");
  const pending = screen.members.filter((member) => member.status === "pending");

  if (screen.members.length === 0) {
    return <EmptyState icon={<UsersRound />} title={t("ptFamilyTitle", "The people supporting your recovery.")} description={t("ptFamilyNoneYet", "No supporter is linked to your account yet.")} />;
  }

  const figures = [
    { key: "active", label: t("ptFamilyActive", "Active"), value: active.length },
    { key: "pending", label: t("ptFamilyPending", "Pending"), value: pending.length },
  ];

  return (
    <div className="grid min-w-0 gap-section">
      {/* The figure strip in StatStrip's geometry, as a <dl>: the kit strip is
          a list of paragraphs, and patient-family-access.spec.ts reads the two
          counts as `[data-family-counts] [data-uz-metric-value]`, active first. */}
      <dl className="m-0 grid grid-cols-2 gap-px overflow-hidden rounded-xl bg-line shadow-regular-xs ring-1 ring-line" data-family-counts="">
        {figures.map((item) => (
          <div key={item.key} className="uz-kpi flex min-w-0 flex-col gap-4 bg-surface-1 p-panel">
            <dt className="text-label-sm text-foreground">{item.label}</dt>
            <dd className="uz-kpi-value m-0 text-[1.75rem] leading-none font-medium tracking-tight text-foreground tabular-nums" data-uz-metric-value="">
              {item.value}
            </dd>
          </div>
        ))}
      </dl>

      <section aria-labelledby="patient-family-members-title" className="grid min-w-0 gap-section">
        {/* The section's title row, in a card's header geometry, over the
            peer set of supporters. */}
        <WbCard as="div">
          <WbHeader
            title={t("ptFamilyTitle", "The people supporting your recovery.")}
            titleId="patient-family-members-title"
            meta={ui.memberCount(screen.members.length)}
            description={t("ptFamilyScopeBody", "Each person sees only what is switched on below. You can change this or remove someone at any time.")}
            className="border-b-0"
          />
        </WbCard>
        {actionError ? <Alert status="error" role="alert">{actionError}</Alert> : null}
        <div className="@container min-w-0">
          <div className="grid min-w-0 auto-rows-fr gap-section @3xl:grid-cols-2 @7xl:grid-cols-3">
            {screen.members.map((member) => {
              const busy = busyId === member.id;
              const linked = member.status === "active";
              const titleId = `patient-family-member-${member.id}`;
              return (
                <WbCard key={member.id} aria-labelledby={titleId} data-member-id={member.id}>
                  <WbHeader
                    level={3}
                    leading={<Avatar name={member.name} className="size-10" />}
                    title={<span translate="no">{member.name}</span>}
                    titleId={titleId}
                    description={[relationLabel(member.relation), member.added_at ? fill(ui.addedOn, { date: formatDateTime(lang, member.added_at) }) : null].filter(Boolean).join(" · ")}
                    actions={
                      <Badge tone={linked ? "success" : "warning"} dot>
                        {linked ? t("ptFamilyLinked", "Linked") : t("ptFamilyPending", "Invitation pending")}
                      </Badge>
                    }
                  />
                  <WbBody>
                    <fieldset className="m-0 grid min-w-0 gap-2 border-0 p-0" disabled={busy || session.readOnly}>
                      <legend className="mb-2 p-0 text-paragraph-xs text-muted-foreground">{t("ptFamilyCanSee", "Can see and do")}</legend>
                      <ul className="m-0 grid list-none gap-x-4 p-0 sm:grid-cols-2">
                        {screen.permission_keys.map((key) => (
                          <li key={key} className="min-w-0">
                            {/* The kit row: the whole label is the 40px target, and the
                                box follows the server's answer, not the click. */}
                            <Checkbox
                              label={permissionLabel(key)}
                              checked={member.permissions?.[key] === true}
                              onChange={(event) => {
                                const value = event.target.checked;
                                void change(member, () =>
                                  apiFetch(`/patient/family-access/${member.id}`, {
                                    method: "PATCH",
                                    headers: { "Content-Type": "application/json" },
                                    body: JSON.stringify({ permissions: { [key]: value } }),
                                  }),
                                );
                              }}
                            />
                          </li>
                        ))}
                      </ul>
                    </fieldset>
                  </WbBody>
                  <WbFooter className="justify-between">
                    <p className="flex items-center gap-2 text-paragraph-xs text-muted-foreground">
                      <Lock aria-hidden="true" className="size-4 shrink-0" />
                      {t("ptFamilyContactProtected", "Contact details are protected")}
                    </p>
                    <Button variant="danger-outline" size="sm" disabled={busy || session.readOnly} onClick={() => setRevoking(member)}>
                      {t("ptFamilyRevoke", "Remove access")}
                    </Button>
                  </WbFooter>
                </WbCard>
              );
            })}
          </div>
        </div>
      </section>

      <ConfirmDialog
        open={revoking !== null}
        title={t("ptFamilyRevokeTitle", "Remove {name}'s access?").replace("{name}", revoking?.name ?? "")}
        body={t("ptFamilyRevokeBody", "They will immediately stop seeing your plan, progress and alerts. Records they already received are kept. You can invite them again later through your care team.")}
        confirmLabel={t("ptFamilyRevoke", "Remove access")}
        tone="danger"
        busy={revoking !== null && busyId === revoking.id}
        onCancel={() => setRevoking(null)}
        onConfirm={() => {
          const member = revoking;
          if (!member) return;
          void change(member, () => apiFetch(`/patient/family-access/${member.id}`, { method: "DELETE" })).then(() => setRevoking(null));
        }}
      />
    </div>
  );
}

/** The page's shape while the care circle loads: the two counts and a pair
 *  of supporter cards. */
function FamilySkeleton({ label }: { label: string }) {
  const bone = "uz-shimmer rounded-full bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="grid grid-cols-2 gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line">
        {[0, 1].map((cell) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={cell}>
            <span className={cn(bone, "h-3 w-20")} />
            <span className="uz-shimmer h-7 w-8 rounded-md bg-weak" />
          </div>
        ))}
      </div>
      <div aria-hidden="true" className="@container min-w-0">
        <div className="grid gap-section @3xl:grid-cols-2">
          {[0, 1].map((card) => (
            <WbCard as="div" className="min-h-72" key={card}>
              <div className="flex min-h-16 items-center gap-3 border-b border-line px-panel py-3">
                <span className={cn(bone, "size-10 shrink-0")} />
                <span className="grid flex-1 gap-2">
                  <span className={cn(bone, "h-3.5 w-40")} />
                  <span className={cn(bone, "h-3 w-28")} />
                </span>
              </div>
              <div className="grid grid-cols-2 gap-4 p-panel">
                {[0, 1, 2, 3, 4, 5].map((row) => (
                  <span className={cn(bone, "h-3 w-3/4")} key={row} />
                ))}
              </div>
            </WbCard>
          ))}
        </div>
      </div>
    </div>
  );
}
