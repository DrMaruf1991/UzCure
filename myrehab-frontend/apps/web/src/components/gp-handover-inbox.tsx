"use client";

/**
 * Hospital-to-home handover packets received by a GP practice (PAGE-029, FLOW-006).
 *
 * Contract: be app/api/endpoints/care_transition_api.py
 *   GET  /care-transitions/inbox/{org_id}?include_acknowledged=true  (current org members only)
 *   GET  /care-transitions/{id}
 *   POST /care-transitions/{id}/acknowledge                           (receiver org members only)
 * The organisation ids come from the territorial assignments the server already authorised
 * for this user (GET /territory/*), never from an address or a typed id.
 *
 * What is deliberately NOT done here:
 *   - drafts are never requested or rendered; the inbox excludes them and only inbox rows open;
 *   - every section shows its DECLARED state — "none confirmed" and "unknown" are stated,
 *     never collapsed into an empty-looking section;
 *   - acknowledging does not claim the territorial queue moved: the API does not update the
 *     assignment (coord/requests/backend-o3-handover-draft-readable-and-territory-state.md B).
 *
 * Layout (workbench feed, APP-SPEC archetype E): one card; one row per packet (who,
 * what, when, how complete) with its two actions on the right, the packet's sections
 * opening in place under the row; the queue note as the card's footer.
 */
import { useCallback, useEffect, useState } from "react";
import { ChevronDown, CircleAlert, FileText, Inbox } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { codeText, fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { gpCopy } from "@/lib/gp-clinic-copy";
import { cn } from "@/lib/utils";
import { Absent, Avatar, Badge, Button } from "@/components/uz/primitives";
import { EmptyState, ErrorState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { WbBody, WbCard, WbFooter, WbHeader } from "@/components/uz/workbench";
import { RowsSkeleton } from "@/components/uz/gp/parts";
import { counted } from "@/lib/i18n/counted";

const SECTION_KEYS = [
  "treatment_reason", "problems", "procedures", "reconciled_medications", "rehab_phase_plan", "restrictions", "monitoring",
  "pending_investigations", "appointments", "red_flags", "functional_status", "local_contact", "responsible_team", "coordination_details",
] as const;

type Completeness = { is_complete: boolean; unknown_sections: string[]; safety_critical_unknown: string[]; declared_sections: number; total_sections: number };
export type HandoverPacket = {
  id: number;
  patient_id: number;
  transition_type: string;
  status: string;
  version: number;
  sent_at: string | null;
  acknowledged_at: string | null;
  section_states?: Record<string, string>;
  completeness?: Completeness;
  content?: Record<string, unknown> | null;
};

type InboxState = { state: "loading" } | { state: "forbidden" } | { state: "error" } | { state: "ready"; packets: HandoverPacket[] };

const statusTone = (status: string) => (status === "sent" ? "warning" : status === "acknowledged" ? "success" : "neutral");

export function GpHandoverInbox({ organizationIds, patientName }: { organizationIds: number[]; patientName: (patientId: number) => string }) {
  const { t, lang } = useLanguage();
  const copy = gpCopy[lang];
  const [inbox, setInbox] = useState<InboxState>({ state: "loading" });
  const [reloadKey, setReloadKey] = useState(0);
  const [openId, setOpenId] = useState<number | null>(null);
  const [detail, setDetail] = useState<{ id: number; state: "loading" | "ready" | "error" | "unavailable"; packet: HandoverPacket | null } | null>(null);
  const [acking, setAcking] = useState<number | null>(null);
  const [ackError, setAckError] = useState<{ id: number; message: string } | null>(null);
  const orgKey = organizationIds.join(",");

  useEffect(() => {
    let active = true;
    const ids = orgKey ? orgKey.split(",").map(Number) : [];
    (async () => {
      try {
        const responses = await Promise.all(ids.map((id) => apiFetch(`/care-transitions/inbox/${id}?include_acknowledged=true`)));
        if (responses.length && responses.every((response) => response.status === 403)) {
          if (active) setInbox({ state: "forbidden" });
          return;
        }
        const packets: HandoverPacket[] = [];
        for (const response of responses) {
          if (response.status === 403) continue;
          if (!response.ok) throw new Error(`inbox ${response.status}`);
          const body = (await response.json()) as { packets?: unknown };
          if (!Array.isArray(body.packets)) throw new Error("inbox shape");
          packets.push(...(body.packets as HandoverPacket[]).filter((packet) => packet.status !== "draft"));
        }
        packets.sort((a, b) => String(b.sent_at ?? "").localeCompare(String(a.sent_at ?? "")));
        if (active) setInbox({ state: "ready", packets });
      } catch {
        if (active) setInbox({ state: "error" });
      }
    })();
    return () => { active = false; };
  }, [orgKey, reloadKey]);

  const openPacket = useCallback(async (id: number) => {
    if (openId === id) { setOpenId(null); setDetail(null); return; }
    setOpenId(id);
    setDetail({ id, state: "loading", packet: null });
    try {
      const response = await apiFetch(`/care-transitions/${id}`);
      // Backend c6660a3c answers 404 for a packet not released to this practice (an unsent draft).
      // That is not a load failure and "Try again" would not change it.
      if (response.status === 404) { setDetail({ id, state: "unavailable", packet: null }); return; }
      if (!response.ok) throw new Error(`packet ${response.status}`);
      const packet = (await response.json()) as HandoverPacket;
      // A draft is not the receiver's to read, whatever the endpoint returns.
      if (packet.status === "draft") throw new Error("draft");
      setDetail({ id, state: "ready", packet });
    } catch {
      setDetail({ id, state: "error", packet: null });
    }
  }, [openId]);

  const acknowledge = async (id: number) => {
    if (acking !== null) return;
    setAcking(id);
    setAckError(null);
    try {
      const response = await apiFetch(`/care-transitions/${id}/acknowledge`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({}) });
      if (response.status === 403) { setAckError({ id, message: t("gpHandoverAckForbidden", "Only a current member of the receiving practice may acknowledge this handover.") }); return; }
      if (!response.ok) { setAckError({ id, message: t("gpHandoverAckFailed", "Receipt was not acknowledged. Try again.") }); return; }
      const packet = (await response.json()) as HandoverPacket;
      // Server state, not an optimistic flip: re-read the inbox and keep the returned packet open.
      if (openId === id) setDetail({ id, state: "ready", packet });
      setReloadKey((key) => key + 1);
    } catch {
      setAckError({ id, message: t("gpHandoverAckFailed", "Receipt was not acknowledged. Try again.") });
    } finally {
      setAcking(null);
    }
  };

  const when = (value: string | null) => (value ? formatDateTime(lang, value, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");
  const sectionName = (key: string) => codeText(t, "gpHandoverSection_", key);
  const awaiting = inbox.state === "ready" ? inbox.packets.filter((packet) => packet.status === "sent").length : 0;

  return (
    <WbCard aria-labelledby="gp-handover-inbox-title" data-testid="gp-handover-inbox">
      <WbHeader
        titleId="gp-handover-inbox-title"
        title={t("gpHandoverInboxTitle", "Handover packets received")}
        meta={inbox.state === "ready" ? inbox.packets.length : undefined}
        description={t("gpHandoverInboxDescription", "Packets a treating clinician has sent to your practice. Only sent packets appear; drafts are never shown.")}
        actions={awaiting ? <Badge tone="warning" dot className="tabular-nums">{fill(copy.packetsAwaiting, { count: awaiting })}</Badge> : undefined}
      />
      <WbBody flush>
        {inbox.state === "loading" ? <RowsSkeleton rows={3} /> : null}
        {inbox.state === "forbidden" ? (
          <div className="p-panel">
            <Alert status="warning" role="status">{t("gpHandoverInboxForbidden", "Your account is not a current member of this practice's handover inbox.")}</Alert>
          </div>
        ) : null}
        {inbox.state === "error" ? (
          <ErrorState inline heading={t("gpHandoverInboxError", "The handover inbox could not be loaded. No cached data is shown.")} body="" onRetry={() => { setInbox({ state: "loading" }); setReloadKey((key) => key + 1); }} />
        ) : null}
        {inbox.state === "ready" && !inbox.packets.length ? <EmptyState size="inline" icon={<Inbox />} title={t("gpHandoverInboxEmpty", "No handover packet has been sent to your practice.")} /> : null}
        {inbox.state === "ready" && inbox.packets.length ? (
          <ul className="m-0 grid list-none divide-y divide-line p-0">
            {inbox.packets.map((packet) => {
              const open = openId === packet.id;
              const safetyGap = packet.completeness?.safety_critical_unknown ?? [];
              const name = patientName(packet.patient_id);
              const completeness = packet.completeness;
              return (
                <li className="grid gap-3 px-panel py-4" data-packet-id={packet.id} key={packet.id}>
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-3">
                    <Avatar name={name} className="size-10 self-start" />
                    <div className="grid min-w-[min(100%,14rem)] flex-1 gap-1">
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <strong className="text-label-sm font-medium text-foreground" translate="no">{name}</strong>
                        <Badge dot tone={statusTone(packet.status)}>{codeText(t, "gpHandoverStatus_", packet.status)}</Badge>
                      </div>
                      <p className="m-0 text-paragraph-xs text-muted-foreground">
                        {codeText(t, "gpHandoverType_", packet.transition_type)} · {fill(t("gpHandoverVersion", "Version {n}"), { n: packet.version })} · {fill(t("gpHandoverSent", "Sent {when}"), { when: when(packet.sent_at) })}
                        {packet.acknowledged_at ? ` · ${fill(t("gpHandoverAcknowledgedAt", "Acknowledged {when}"), { when: when(packet.acknowledged_at) })}` : ""}
                      </p>
                      {completeness && completeness.total_sections > 0 ? (
                        <span className="flex items-center gap-2">
                          <span aria-hidden="true" className="block h-1.5 w-24 shrink-0 overflow-hidden rounded-full bg-weak">
                            <span
                              className={cn("block h-full rounded-full", completeness.declared_sections >= completeness.total_sections ? "bg-success" : "bg-warning")}
                              style={{ width: `${Math.max(0, Math.min(100, (completeness.declared_sections / completeness.total_sections) * 100))}%` }}
                            />
                          </span>
                          <span className="text-paragraph-xs text-muted-foreground tabular-nums">
                            {counted(t, lang, "gpHandoverCompleteness", completeness.total_sections, { declared: completeness.declared_sections })}
                          </span>
                        </span>
                      ) : null}
                    </div>
                    {/* Open stays the last control, so it sits in one column down the list. */}
                    <div className="flex flex-wrap items-center justify-end gap-2 max-sm:w-full max-sm:justify-start max-sm:pl-13">
                      {packet.status === "sent" ? (
                        <Button aria-busy={acking === packet.id} disabled={acking !== null} onClick={() => void acknowledge(packet.id)} size="sm" variant="outline">
                          {acking === packet.id ? t("gpHandoverAcknowledging", "Acknowledging…") : t("gpHandoverAcknowledge", "Acknowledge receipt")}
                        </Button>
                      ) : null}
                      <Button aria-expanded={open} onClick={() => void openPacket(packet.id)} size="sm" variant="secondary">
                        <FileText aria-hidden="true" className="size-4" />
                        {open ? t("gpHandoverClose", "Close handover") : t("gpHandoverOpen", "Open handover")}
                        <ChevronDown aria-hidden="true" className={cn("size-4 transition-transform duration-200 motion-reduce:transition-none", open && "rotate-180")} />
                      </Button>
                    </div>
                  </div>
                  {safetyGap.length ? (
                    <Alert status="error" role="note" className="sm:ml-13 sm:w-auto">
                      {fill(t("gpHandoverSafetyGap", "Safety-critical sections not known: {sections}"), { sections: safetyGap.map(sectionName).join(", ") })}
                    </Alert>
                  ) : null}
                  {ackError?.id === packet.id ? <Alert size="xsmall" status="error" role="alert" className="sm:ml-13 sm:w-auto">{ackError.message}</Alert> : null}
                  {open && detail?.id === packet.id ? (
                    <div className="sm:ml-13">
                      {detail.state === "loading" ? <p className="m-0 text-paragraph-sm text-muted-foreground" role="status">{t("gpHandoverLoading", "Opening the handover.")}</p>
                      : detail.state === "unavailable" ? <Alert status="information" role="status">{t("gpHandoverUnavailable", "This handover is not available to your practice. It may not have been sent yet.")}</Alert>
                      : detail.state === "error" || !detail.packet ? <Alert status="error" role="alert">{t("gpHandoverOpenError", "The handover could not be opened.")}</Alert>
                      : (
                        /* Every declared section, on a fixed grid. An unknown section says so in
                           danger text with its mark; the cell is never tinted. Values wrap between
                           words only (the community-care barrier refuses a mid-word licence). */
                        <dl className="m-0 grid gap-x-6 gap-y-4 border-t border-line pt-4 md:grid-cols-2 2xl:grid-cols-3">
                          {SECTION_KEYS.map((key) => {
                            const declared = detail.packet?.section_states?.[key] ?? "unknown";
                            const value = detail.packet?.content?.[key];
                            return (
                              <div className="grid min-w-0 content-start gap-1" data-section={key} key={key}>
                                <dt className="text-paragraph-xs text-muted-foreground">{sectionName(key)}</dt>
                                <dd data-section-value="" className={cn("m-0 text-paragraph-sm break-normal!", declared === "unknown" ? "flex items-start gap-2 text-danger" : declared === "none_confirmed" ? "text-muted-foreground" : "text-foreground")}>
                                  {declared === "present" ? (typeof value === "string" && value.trim() ? <span className="whitespace-pre-wrap">{value}</span> : <Absent label={t("gpNotRecorded", "not recorded")} />)
                                    : declared === "none_confirmed" ? t("gpHandoverStateNoneConfirmed", "None — confirmed by the sender")
                                    : (
                                      <>
                                        <CircleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
                                        <span>{t("gpHandoverStateUnknown", "Not known — the sender declared this section unknown")}</span>
                                      </>
                                    )}
                                </dd>
                              </div>
                            );
                          })}
                        </dl>
                      )}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        ) : null}
      </WbBody>
      <WbFooter>
        <p className="m-0 text-paragraph-xs text-muted-foreground">{t("gpHandoverQueueNote", "Acknowledging receipt does not change the territorial queue above; the assignment state is recorded separately.")}</p>
      </WbFooter>
    </WbCard>
  );
}
