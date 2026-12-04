"use client";

/**
 * Patient Messages — the patient's conversations with each assigned doctor,
 * in the messenger the doctor's Inbox uses (uz/messenger.tsx).
 *
 *   GET  /messages/my/doctors           the doctors this patient may message
 *   GET  /messages/my?doctor_id=        one conversation (the server marks the
 *                                       doctor's messages read on this GET)
 *   POST /messages/my/send?doctor_id=   send; returns the stored message
 *
 * Before: a read-only list from GET /messages/my without a doctor, printing the
 * raw `sender_role` enum next to each message, with no way to write. The page
 * could not do the one thing its title promises.
 *
 * The selected doctor lives in `?doctor_id=` so a notification deep link, Back
 * and refresh reopen the same conversation. The server re-authorises the id on
 * every request, and an id that is not in the patient's own list is ignored:
 * the conversation opens on the primary doctor, else the first.
 *
 * Unlike the doctor's inbox a conversation is always open (a patient usually
 * has one doctor), so on a phone the thread shows first and its back button
 * brings up the list.
 */
import { useCallback, useEffect, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Clock, MessagesSquare } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { useLanguage } from "@/lib/i18n";
import { roleLabel } from "@/lib/i18n/enum";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState, StateCard } from "@/components/uz/states";
import { ConversationThread, type ConversationMessage } from "@/components/uz/care-conversation";
import { ChatHeader, ChatIconButton, ConversationList, ConversationListSkeleton, MessengerFrame, ThreadSkeleton } from "@/components/uz/messenger";

type CareDoctor = {
  doctor_id: number;
  doctor_name: string;
  relation_role?: string | null;
  is_primary?: boolean;
  last_message_at?: string | null;
  last_message_preview?: string | null;
  unread_count?: number;
};

type ListState = "loading" | "signed-out" | "forbidden" | "error" | "ready";
type ThreadState = { doctorId: number; nonce: number; status: "loading" | "error" | "ready"; messages: ConversationMessage[] };

export function PatientMessagesGate() {
  const session = useSession();
  const { t } = useLanguage();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [listState, setListState] = useState<ListState>("loading");
  const [listNonce, setListNonce] = useState(0);
  const [doctors, setDoctors] = useState<CareDoctor[]>([]);
  const [threadNonce, setThreadNonce] = useState(0);
  const [thread, setThread] = useState<ThreadState | null>(null);
  // Below lg the frame shows one pane; the list is asked for with Back.
  const [listOpen, setListOpen] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      if (session.role !== "patient") return setListState("forbidden");
      const response = await apiFetch("/messages/my/doctors", { signal: controller.signal });
      if (response.status === 401) return setListState("signed-out");
      if (response.status === 403) return setListState("forbidden");
      if (!response.ok) throw new Error(`messages/my/doctors ${response.status}`);
      setDoctors((await response.json()) as CareDoctor[]);
      setListState("ready");
    })().catch(() => {
      if (controller.signal.aborted) return;
      setListState("error");
    });
    return () => controller.abort();
  }, [session.role, listNonce]);

  const requested = Number(params.get("doctor_id"));
  const selected =
    doctors.find((doctor) => doctor.doctor_id === requested) ??
    doctors.find((doctor) => doctor.is_primary) ??
    doctors[0] ??
    null;
  const selectedId = selected?.doctor_id ?? null;

  useEffect(() => {
    if (selectedId === null) return;
    const controller = new AbortController();
    const nonce = threadNonce;
    (async () => {
      const response = await apiFetch(`/messages/my?doctor_id=${selectedId}&limit=50`, { signal: controller.signal });
      if (!response.ok) throw new Error(`messages/my ${response.status}`);
      const messages = (await response.json()) as ConversationMessage[];
      setThread({ doctorId: selectedId, nonce, status: "ready", messages });
    })().catch(() => {
      if (controller.signal.aborted) return;
      setThread({ doctorId: selectedId, nonce, status: "error", messages: [] });
    });
    return () => controller.abort();
  }, [selectedId, threadNonce]);

  const choose = useCallback(
    (doctorId: number) => {
      setListOpen(false);
      const next = new URLSearchParams(params.toString());
      next.set("doctor_id", String(doctorId));
      router.push(`${pathname}?${next.toString()}`, { scroll: false });
    },
    [params, pathname, router],
  );

  const send = useCallback(
    async (content: string) => {
      if (selectedId === null) throw new Error("no doctor selected");
      const response = await apiFetch(`/messages/my/send?doctor_id=${selectedId}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content, message_type: "text" }),
      });
      if (!response.ok) throw new Error(`messages/my/send ${response.status}`);
      return (await response.json()) as ConversationMessage;
    },
    [selectedId],
  );

  if (listState === "signed-out") return <SignedOutState description={t("ptMsgSignedOut", "Sign in before messages are requested.")} />;
  if (listState === "forbidden") return <ForbiddenState description={t("ptMsgForbidden", "The current account does not have patient access. No conversation data was displayed.")} />;
  if (listState === "error") {
    return (
      <ErrorState
        heading={t("ptMsgErrorTitle", "We could not load your care conversations.")}
        body={t("ptMsgErrorBody", "No cached or substitute messages were used. Try again once the service responds.")}
        onRetry={() => {
          setListState("loading");
          setListNonce((n) => n + 1);
        }}
      />
    );
  }
  if (listState === "ready" && !selected) {
    return (
      <EmptyState
        icon={<MessagesSquare />}
        title={t("convoNoCareTeamTitle", "There is no one to message yet.")}
        description={t("convoNoCareTeamBody", "Messages open once a doctor is assigned to your care. Your care team can arrange this.")}
      />
    );
  }

  const loadingLabel = t("ptMsgLoading", "Preparing secure messages");
  const title = t("ptTeleYourTeam", "Your care team");
  // A thread belongs to one doctor and one load; anything else is still loading.
  const current = selected && thread && thread.doctorId === selected.doctor_id && thread.nonce === threadNonce ? thread : null;
  const checkNew = () => setThreadNonce((n) => n + 1);

  const listPane =
    listState === "loading" ? (
      <ConversationListSkeleton title={title} label={loadingLabel} rows={3} />
    ) : (
      <ConversationList
        title={title}
        items={doctors.map((doctor) => ({
          id: doctor.doctor_id,
          name: doctor.doctor_name,
          subtitle: doctor.relation_role ? roleLabel(doctor.relation_role, t) : null,
          preview: doctor.last_message_preview,
          at: doctor.last_message_at,
          unread: doctor.unread_count,
        }))}
        selectedId={selectedId}
        onSelect={choose}
        empty={<StateCard size="compact" icon={<MessagesSquare />} title={t("convoNoCareTeamTitle", "There is no one to message yet.")} />}
        footer={
          <p className="flex shrink-0 items-start gap-2 border-t border-line px-4 py-3 text-paragraph-xs text-muted-foreground">
            <Clock aria-hidden="true" className="size-4 shrink-0 text-soft-foreground" />
            <span>{t("convoPatientResponseExpectation", "Replies are not immediate. Your doctor answers when they read your message.")}</span>
          </p>
        }
      />
    );

  const threadPane = selected ? (
    <section className="flex min-h-0 flex-1 flex-col" aria-label={selected.doctor_name}>
      <ChatHeader
        name={selected.doctor_name}
        subtitle={selected.relation_role ? <span className="inline-block first-letter:uppercase">{roleLabel(selected.relation_role, t)}</span> : undefined}
        onBack={() => setListOpen(true)}
        actions={<ChatIconButton label={t("convoCheckNew", "Check for new messages")} onClick={checkNew} spinning={current === null} />}
      />
      {!current ? (
        <ThreadSkeleton label={loadingLabel} />
      ) : current.status === "error" ? (
        <div className="grid flex-1 place-content-center bg-surface-2 p-6">
          <ErrorState inline heading={t("ptMsgErrorTitle", "We could not load your care conversations.")} onRetry={checkNew} />
        </div>
      ) : (
        <ConversationThread
          key={`${selected.doctor_id}:${threadNonce}`}
          className="flex-1"
          messages={current.messages}
          counterpartName={selected.doctor_name}
          onSend={send}
          readOnly={session.readOnly}
          emergencyNotice={t("convoNotForEmergencies", "Messages are not an emergency service.")}
        />
      )}
    </section>
  ) : (
    <ThreadSkeleton label={loadingLabel} />
  );

  /* relative: the thread's sr-only labels are absolutely positioned; without a
     positioned frame they escaped its clip and lengthened the whole page. */
  return <MessengerFrame className="relative" list={listPane} thread={threadPane} threadOpen={!listOpen} />;
}
