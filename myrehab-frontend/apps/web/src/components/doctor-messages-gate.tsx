"use client";

/**
 * Doctor Inbox → Conversations: the doctor's messenger.
 *
 * One frame, three panes on a wide screen: the channel's conversation list,
 * the open conversation (grouped bubbles, file cards, the composer) and the
 * patient it is about. Two panes from lg, one at a time below it; the patient
 * pane then opens as a drawer from the conversation header.
 *
 * The backend exposes two message surfaces for a doctor, and no others yet:
 *   GET  /messages/conversations        one row per assigned patient, unread count
 *   GET  /messages/patient/{id}         the conversation (the server marks the
 *                                       patient's messages read on this GET)
 *   POST /messages/send?patient_id=     reply; returns the stored message
 *   GET  /mdt/teams/my, /mdt/teams/{id}/chat/unread-count, …/chat/messages
 *                                       MDT case discussion, read here
 * There is no backend surface for doctor-to-doctor "Care Team" messages, a
 * GP / patronage nurse channel or an archive. Per the mandate ("as far as data
 * allows" / never fabricate server state), those channels say so plainly
 * instead of showing empty-looking fake threads.
 *
 * `?patient_id=` selects the patient conversation, so Patient 360, a
 * notification deep link, Back and refresh land on the same patient. The id is
 * only a selector: the server authorises it on every request.
 *
 * While the page is visible the patient list and the open conversation are
 * re-read every 30 seconds, quietly: what is on screen stays until the new
 * answer lands, so a refresh never blanks the conversation being read.
 */
import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  ClipboardPlus,
  FileText,
  Info,
  MessagesSquare,
  MoreHorizontal,
  PanelRightClose,
  PanelRightOpen,
  ShieldOff,
  UsersRound,
} from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import {
  ForbiddenState,
  SignedOutState,
  StateCard,
  ErrorState,
} from "@/components/uz/states";
import { useLanguage, fill, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { collectionFrom, countFrom, readObject } from "@/lib/payload";
import { messengerCopy } from "@/lib/messenger-copy";
import { inboxCopy, type InboxCopy } from "@/lib/inbox-copy";
import { cn } from "@/lib/utils";
import { Badge, Button, LinkButton } from "@/components/uz/primitives";
import { Tabs } from "@/components/uz/ui/tabs";
import { Drawer } from "@/components/uz/ui/modal";
import { DropdownLinkItem, DropdownMenu } from "@/components/uz/ui/menu";
import {
  ConversationThread,
  PersonAvatar,
  THREAD_GROUND,
  dayLabel,
  type ConversationMessage,
} from "@/components/uz/care-conversation";
import {
  ChatHeader,
  ChatIconButton,
  ConversationList,
  ConversationListSkeleton,
  MessengerFrame,
  ThreadPlaceholder,
  ThreadSkeleton,
} from "@/components/uz/messenger";
import {
  fetchPatientRecord,
  summariseRecord,
  type RecordState,
} from "@/components/uz/intake-patient-record";
import { counter } from "@/lib/i18n/counted";

type Tab = "patients" | "care_team" | "gp_nurse" | "mdt" | "archived";

type PatientThread = {
  patient_id: number;
  patient_name: string;
  last_message: string | null;
  last_message_at: string | null;
  unread_count: number;
  patient_last_seen_at?: string | null;
};

type MdtThread = {
  id: number;
  patient_id: number;
  team_name: string | null;
  unread_count: number;
};

type MdtChatMessage = {
  id: number;
  sender_name: string | null;
  content: string;
  created_at: string;
  is_mine: boolean;
  is_read: boolean;
};

type ListState<T> = {
  status: "loading" | "ready" | "error" | "forbidden";
  items: T[];
  nonce: number;
};
type ThreadState<T> = {
  key: number;
  status: "ready" | "error";
  items: T[];
  nonce: number;
};

const POLL_MS = 30_000;
/** Three panes need this much viewport; below it the patient pane is a drawer. */
const WIDE_QUERY = "(min-width: 1400px)";
/** Above the frame: the Inbox's view tabs (48px + hairline) and the section gap. */
const ABOVE_FRAME = "calc(3.0625rem + var(--uz-section-gap))";

const copy = {
  en: {
    eyebrow: "Messages",
    title: "Direct communication",
    body: "Threads with patients and clinical colleagues, kept apart from automated notifications below.",
    tabPatients: "Patients",
    tabCareTeam: "Care Team",
    tabGpNurse: "GP / Patronage Nurse",
    tabMdt: "MDT",
    tabArchived: "Archived",
    noThreads: "No conversations here yet.",
    notAvailableCareTeam:
      "Direct clinician-to-clinician messaging is not available in this workspace yet. Use MDT case chat for team discussion.",
    notAvailableGp:
      "A dedicated GP / patronage nurse channel is not available in this workspace yet.",
    notAvailableArchived:
      "Archived conversations are not retrievable from the server yet.",
    unread: counter("en", { one: "{n} unread", other: "{n} unread" }),
    openThread: "Open conversation",
    back: "Back to conversations",
    openPatient: "Open patient",
    openMdtCase: "Open MDT case",
    noMessages: "No messages yet.",
    loadError: "This conversation could not be loaded.",
    lastSeen: "Last seen {when}",
    you: "You",
    deleted: "Message deleted.",
  },
  uz: {
    eyebrow: "Xabarlar",
    title: "Toʻgʻridan-toʻgʻri muloqot",
    body: "Bemorlar va klinik hamkasblar bilan yozishmalar — quyidagi avtomatik bildirishnomalardan alohida koʻrsatiladi.",
    tabPatients: "Bemorlar",
    tabCareTeam: "Davolash guruhi",
    tabGpNurse: "OTM / Patronaj hamshira",
    tabMdt: "MDT",
    tabArchived: "Arxiv",
    noThreads: "Hozircha suhbatlar yoʻq.",
    notAvailableCareTeam:
      "Shifokorlar oʻrtasida toʻgʻridan-toʻgʻri yozishma bu ish joyida hali mavjud emas. Jamoaviy muhokama uchun MDT chatidan foydalaning.",
    notAvailableGp:
      "Alohida OTM / patronaj hamshira kanali bu ish joyida hali mavjud emas.",
    notAvailableArchived:
      "Arxivlangan suhbatlarni serverdan hali olib boʻlmaydi.",
    unread: counter("uz", { one: "{n} oʻqilmagan", other: "{n} oʻqilmagan" }),
    openThread: "Suhbatni ochish",
    back: "Suhbatlarga qaytish",
    openPatient: "Bemorni ochish",
    openMdtCase: "MDT holatini ochish",
    noMessages: "Hozircha xabarlar yoʻq.",
    loadError: "Bu suhbatni yuklab boʻlmadi.",
    lastSeen: "Oxirgi faollik: {when}",
    you: "Siz",
    deleted: "Xabar oʻchirilgan.",
  },
  ru: {
    eyebrow: "Сообщения",
    title: "Прямое общение",
    body: "Переписка с пациентами и коллегами — отдельно от автоматических уведомлений ниже.",
    tabPatients: "Пациенты",
    tabCareTeam: "Лечащая команда",
    tabGpNurse: "ВОП / патронажная медсестра",
    tabMdt: "MDT",
    tabArchived: "Архив",
    noThreads: "Пока нет переписок.",
    notAvailableCareTeam:
      "Прямые сообщения между врачами пока недоступны в этом рабочем пространстве. Для командного обсуждения используйте чат MDT по делу.",
    notAvailableGp:
      "Отдельный канал для ВОП / патронажной медсестры пока недоступен в этом рабочем пространстве.",
    notAvailableArchived: "Архивные переписки пока нельзя получить с сервера.",
    unread: counter("ru", { one: "непрочитано: {n}", few: "непрочитано: {n}", many: "непрочитано: {n}", other: "непрочитано: {n}" }),
    openThread: "Открыть переписку",
    back: "Назад к перепискам",
    openPatient: "Открыть пациента",
    openMdtCase: "Открыть дело MDT",
    noMessages: "Сообщений пока нет.",
    loadError: "Не удалось загрузить эту переписку.",
    lastSeen: "Был(а) в сети {when}",
    you: "Вы",
    deleted: "Сообщение удалено.",
  },
  "uz-Cyrl": {
    eyebrow: "Хабарлар",
    title: "Тўғридан-тўғри мулоқот",
    body: "Беморлар ва клиник ҳамкасблар билан ёзишмалар — қуйидаги автоматик билдиришномалардан алоҳида кўрсатилади.",
    tabPatients: "Беморлар",
    tabCareTeam: "Даволаш гуруҳи",
    tabGpNurse: "ОТМ / Патронаж ҳамшира",
    tabMdt: "MDT",
    tabArchived: "Архив",
    noThreads: "Ҳозирча суҳбатлар йўқ.",
    notAvailableCareTeam:
      "Шифокорлар ўртасида тўғридан-тўғри ёзишма бу иш жойида ҳали мавжуд эмас. Жамоавий муҳокама учун MDT чатидан фойдаланинг.",
    notAvailableGp:
      "Алоҳида ОТМ / патронаж ҳамшира канали бу иш жойида ҳали мавжуд эмас.",
    notAvailableArchived:
      "Архивланган суҳбатларни сервердан ҳали олиб бўлмайди.",
    unread: counter("uz-Cyrl", { one: "{n} ўқилмаган", other: "{n} ўқилмаган" }),
    openThread: "Суҳбатни очиш",
    back: "Суҳбатларга қайтиш",
    openPatient: "Беморни очиш",
    openMdtCase: "MDT ҳолатини очиш",
    noMessages: "Ҳозирча хабарлар йўқ.",
    loadError: "Бу суҳбатни юклаб бўлмади.",
    lastSeen: "Охирги фаоллик: {when}",
    you: "Сиз",
    deleted: "Хабар ўчирилган.",
  },
} as const;

type Copy = (typeof copy)[keyof typeof copy];

function useMediaQuery(query: string): boolean {
  const subscribe = useCallback(
    (onChange: () => void) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    [query],
  );
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia(query).matches,
    () => false,
  );
}

/** Channel label with its unread count; the count is visual, each row reads its own out. */
function ChannelLabel({ label, count }: { label: string; count?: number }) {
  return (
    <>
      {label}
      {count ? (
        <span
          aria-hidden="true"
          className="tabular grid h-5 min-w-5 place-content-center rounded-full bg-primary-soft px-1.5 text-xs text-primary-soft-foreground"
        >
          {count}
        </span>
      ) : null}
    </>
  );
}

export function DoctorMessagesGate({
  onUnreadChange,
}: { onUnreadChange?: (count: number | null) => void } = {}) {
  const session = useSession();
  const { lang, t } = useLanguage();
  const c = copy[lang];
  const m = messengerCopy[lang];
  const ic = inboxCopy[lang];
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const wide = useMediaQuery(WIDE_QUERY);
  const isDoctor = session.status === "ready" && session.role === "doctor";

  const requested = Number(params.get("patient_id"));
  const [activeTab, setActiveTab] = useState<Tab>("patients");
  const [contextOpen, setContextOpen] = useState(true);
  const [drawerOpen, setDrawerOpen] = useState(false);

  /* ---------------------------------------------------- patient threads -- */
  const [listNonce, setListNonce] = useState(0);
  const [patients, setPatients] = useState<ListState<PatientThread>>({
    status: "loading",
    items: [],
    nonce: -1,
  });

  useEffect(() => {
    if (!isDoctor) return;
    const controller = new AbortController();
    const nonce = listNonce;
    (async () => {
      const response = await apiFetch("/messages/conversations", {
        signal: controller.signal,
      });
      // 401 is announced to the whole workspace by apiFetch; 403 (an unverified
      // doctor) is this channel's own restricted state.
      if (response.status === 403)
        return setPatients({ status: "forbidden", items: [], nonce });
      if (!response.ok) throw new Error(`conversations ${response.status}`);
      const items = collectionFrom<PatientThread>(
        await response.json(),
        "message conversations",
      );
      setPatients({ status: "ready", items, nonce });
    })().catch(() => {
      if (controller.signal.aborted) return;
      // A failed background refresh keeps the list already on screen.
      setPatients((current) =>
        current.status === "ready"
          ? { ...current, nonce }
          : { status: "error", items: [], nonce },
      );
    });
    return () => controller.abort();
  }, [isDoctor, listNonce]);

  /* -------------------------------------------------------- MDT threads -- */
  const [mdtNonce, setMdtNonce] = useState(0);
  const [mdt, setMdt] = useState<ListState<MdtThread>>({
    status: "loading",
    items: [],
    nonce: -1,
  });

  useEffect(() => {
    if (!isDoctor) return;
    let active = true;
    const nonce = mdtNonce;
    (async () => {
      const response = await apiFetch("/mdt/teams/my");
      if (!response.ok) throw new Error(`mdt teams ${response.status}`);
      const teams = collectionFrom<{
        id: number;
        patient_id: number;
        team_name: string | null;
      }>(await response.json(), "mdt teams");
      const withUnread = await Promise.all(
        teams.map(async (team) => {
          let unread = 0;
          try {
            const unreadResponse = await apiFetch(
              `/mdt/teams/${team.id}/chat/unread-count`,
            );
            if (unreadResponse.ok) {
              const body = await readObject<Record<string, unknown>>(
                unreadResponse,
                "mdt chat unread count",
              );
              unread = countFrom(body.unread_count);
            }
          } catch {
            unread = 0;
          }
          return {
            id: team.id,
            patient_id: team.patient_id,
            team_name: team.team_name,
            unread_count: unread,
          };
        }),
      );
      if (active) setMdt({ status: "ready", items: withUnread, nonce });
    })().catch(() => {
      if (active) setMdt({ status: "error", items: [], nonce });
    });
    return () => {
      active = false;
    };
  }, [isDoctor, mdtNonce]);

  /* ------------------------------------------------ open patient thread -- */
  const selected =
    patients.items.find((row) => row.patient_id === requested) ?? null;
  const selectedId = selected?.patient_id ?? null;
  const [threadNonce, setThreadNonce] = useState(0);
  const [thread, setThread] = useState<ThreadState<ConversationMessage> | null>(
    null,
  );

  useEffect(() => {
    if (selectedId === null) return;
    const controller = new AbortController();
    const nonce = threadNonce;
    (async () => {
      const response = await apiFetch(`/messages/patient/${selectedId}`, {
        signal: controller.signal,
      });
      if (!response.ok) throw new Error(`patient thread ${response.status}`);
      const items = collectionFrom<ConversationMessage>(
        await response.json(),
        "patient messages",
      );
      setThread({ key: selectedId, status: "ready", items, nonce });
      // Reading marks these read server-side; reflect that in the list so the
      // row's badge does not lag until the next read of the list.
      setPatients((current) => ({
        ...current,
        items: current.items.map((item) =>
          item.patient_id === selectedId ? { ...item, unread_count: 0 } : item,
        ),
      }));
    })().catch(() => {
      if (controller.signal.aborted) return;
      // A failed background refresh keeps the conversation already on screen.
      setThread((current) =>
        current?.key === selectedId && current.status === "ready"
          ? { ...current, nonce }
          : { key: selectedId, status: "error", items: [], nonce },
      );
    });
    return () => controller.abort();
  }, [selectedId, threadNonce]);

  // Quiet re-reads while the page is in front of the doctor.
  useEffect(() => {
    if (!isDoctor) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      setListNonce((n) => n + 1);
      setThreadNonce((n) => n + 1);
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [isDoctor]);

  const selectPatient = useCallback(
    (patientId: number | null) => {
      const next = new URLSearchParams(params.toString());
      if (patientId === null) next.delete("patient_id");
      else next.set("patient_id", String(patientId));
      const query = next.toString();
      router.push(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
    [params, pathname, router],
  );

  const send = async (content: string) => {
    if (selectedId === null) throw new Error("no patient selected");
    const response = await apiFetch(`/messages/send?patient_id=${selectedId}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content, message_type: "text" }),
    });
    if (!response.ok) throw new Error(`messages/send ${response.status}`);
    const stored = (await response.json()) as ConversationMessage;
    // The server's stored message, into this view's copy of the thread and
    // the list row's preview; nothing is shown before the server has it.
    setThread((current) =>
      current?.key === selectedId
        ? {
            ...current,
            items: [
              ...current.items.filter((item) => item.id !== stored.id),
              stored,
            ],
          }
        : current,
    );
    setPatients((current) => ({
      ...current,
      items: current.items.map((item) =>
        item.patient_id === selectedId
          ? {
              ...item,
              last_message: stored.content || item.last_message,
              last_message_at: stored.created_at || item.last_message_at,
            }
          : item,
      ),
    }));
    return stored;
  };

  /* ---------------------------------------------------- open MDT thread -- */
  const [selectedMdtId, setSelectedMdtId] = useState<number | null>(null);
  const selectedMdt =
    mdt.items.find((team) => team.id === selectedMdtId) ?? null;
  const [mdtThreadNonce, setMdtThreadNonce] = useState(0);
  const [mdtThread, setMdtThread] =
    useState<ThreadState<MdtChatMessage> | null>(null);

  useEffect(() => {
    if (selectedMdtId === null) return;
    let active = true;
    const nonce = mdtThreadNonce;
    (async () => {
      const response = await apiFetch(
        `/mdt/teams/${selectedMdtId}/chat/messages`,
      );
      if (!response.ok) throw new Error(`mdt thread ${response.status}`);
      const items = collectionFrom<MdtChatMessage>(
        await response.json(),
        "mdt chat messages",
      );
      if (active)
        setMdtThread({ key: selectedMdtId, status: "ready", items, nonce });
    })().catch(() => {
      if (active)
        setMdtThread({ key: selectedMdtId, status: "error", items: [], nonce });
    });
    return () => {
      active = false;
    };
  }, [selectedMdtId, mdtThreadNonce]);

  /* ------------------------------------------------- the patient record -- */
  const subject =
    activeTab === "patients" && selected
      ? { patientId: selected.patient_id }
      : activeTab === "mdt" && selectedMdt
        ? { patientId: selectedMdt.patient_id }
        : null;
  const contextShown = subject !== null && (wide ? contextOpen : drawerOpen);
  const subjectId = contextShown && subject ? subject.patientId : null;
  const [recordNonce, setRecordNonce] = useState(0);
  const [record, setRecord] = useState<{
    patientId: number;
    state: RecordState;
  } | null>(null);

  useEffect(() => {
    if (subjectId === null) return;
    const controller = new AbortController();
    (async () => {
      setRecord({ patientId: subjectId, state: { status: "loading" } });
      try {
        const state = await fetchPatientRecord(
          subjectId,
          lang,
          controller.signal,
        );
        setRecord({ patientId: subjectId, state });
      } catch (error) {
        if (!(error instanceof DOMException && error.name === "AbortError"))
          setRecord({ patientId: subjectId, state: { status: "error" } });
      }
    })();
    return () => controller.abort();
  }, [subjectId, lang, recordNonce]);

  /* ---------------------------------------------------- unread, upward -- */
  const unreadPatients = patients.items.reduce(
    (sum, item) => sum + (item.unread_count ?? 0),
    0,
  );
  const unreadMdt = mdt.items.reduce(
    (sum, item) => sum + (item.unread_count ?? 0),
    0,
  );
  const unreadKnown = patients.status === "ready" || mdt.status === "ready";
  useEffect(() => {
    onUnreadChange?.(unreadKnown ? unreadPatients + unreadMdt : null);
  }, [onUnreadChange, unreadKnown, unreadPatients, unreadMdt]);

  const dt = useCallback(
    (value?: string | null) =>
      formatDateTime(lang, value, {
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      }),
    [lang],
  );

  // Unread first, then most recent; a patient with no messages yet sorts last.
  const ordered = useMemo(
    () =>
      [...patients.items].sort(
        (a, b) =>
          (b.unread_count ?? 0) - (a.unread_count ?? 0) ||
          (b.last_message_at ?? "").localeCompare(a.last_message_at ?? ""),
      ),
    [patients.items],
  );

  if (session.status === "signed-out") return <SignedOutState />;
  if (session.status === "error")
    return (
      <ErrorState
        title={t("inboxErrorTitle", "We could not load your clinical inbox.")}
        onRetry={() => session.reload()}
      />
    );
  if (session.status === "ready" && session.role !== "doctor")
    return (
      <ForbiddenState
        description={t(
          "inboxForbiddenBody",
          "Your current role cannot open doctor alert and notification feeds.",
        )}
      />
    );

  const mdtLabel = t("inboxTabMdt", c.tabMdt);
  const channels = (
    <div className="shrink-0 border-b border-line px-2 sm:px-4">
      <Tabs
        className="[&_[role=tablist]]:border-b-0"
        label={c.title}
        value={activeTab}
        onValueChange={(next) => setActiveTab(next)}
        items={[
          {
            value: "patients",
            label: (
              <ChannelLabel label={c.tabPatients} count={unreadPatients} />
            ),
            icon: <MessagesSquare aria-hidden="true" />,
          },
          { value: "care_team", label: c.tabCareTeam },
          { value: "gp_nurse", label: c.tabGpNurse },
          {
            value: "mdt",
            label: <ChannelLabel label={mdtLabel} count={unreadMdt} />,
            icon: <UsersRound aria-hidden="true" />,
          },
          { value: "archived", label: c.tabArchived },
        ]}
      />
    </div>
  );

  if (
    !isDoctor ||
    (patients.status === "loading" &&
      patients.nonce === -1 &&
      activeTab === "patients")
  ) {
    const loadingLabel = t(
      "convoDoctorLoading",
      "Loading patient conversations",
    );
    return (
      <MessengerFrame
        above={ABOVE_FRAME}
        top={channels}
        list={
          <ConversationListSkeleton
            title={t("convoDoctorTitle", "Patient messages")}
            label={loadingLabel}
          />
        }
        thread={<ThreadSkeleton label={loadingLabel} />}
        threadOpen={false}
      />
    );
  }

  /* Channels the backend has no surface for: one honest state across the frame. */
  if (
    activeTab === "care_team" ||
    activeTab === "gp_nurse" ||
    activeTab === "archived"
  ) {
    const note =
      activeTab === "care_team"
        ? c.notAvailableCareTeam
        : activeTab === "gp_nurse"
          ? c.notAvailableGp
          : c.notAvailableArchived;
    const title =
      activeTab === "care_team"
        ? c.tabCareTeam
        : activeTab === "gp_nurse"
          ? c.tabGpNurse
          : c.tabArchived;
    return (
      <MessengerFrame
        above={ABOVE_FRAME}
        top={channels}
        list={null}
        thread={null}
        threadOpen={false}
        body={
          <div
            className={cn(
              "grid flex-1 place-content-center p-panel",
              THREAD_GROUND,
            )}
          >
            <StateCard
              size="inline"
              state="not-reported"
              icon={<Info />}
              title={title}
              description={note}
              action={
                activeTab === "care_team" ? (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => setActiveTab("mdt")}
                  >
                    <UsersRound aria-hidden="true" className="size-4" />
                    {ic.goToMdt}
                  </Button>
                ) : undefined
              }
            />
          </div>
        }
      />
    );
  }

  const recordState: RecordState =
    record && subject && record.patientId === subject.patientId
      ? record.state
      : { status: "loading" };

  /* --------------------------------------------------------- MDT channel -- */
  if (activeTab === "mdt") {
    const listPane =
      mdt.status === "loading" ? (
        <ConversationListSkeleton title={mdtLabel} label={mdtLabel} />
      ) : mdt.status === "error" ? (
        <div className="grid flex-1 place-content-center">
          <ErrorState
            inline
            heading={c.loadError}
            onRetry={() => setMdtNonce((n) => n + 1)}
          />
        </div>
      ) : (
        <ConversationList
          title={mdtLabel}
          items={mdt.items.map((team) => ({
            id: team.id,
            name: team.team_name || `#${team.id}`,
            subtitle: m.patientId.replace("{id}", String(team.patient_id)),
            unread: team.unread_count,
          }))}
          selectedId={selectedMdtId}
          onSelect={(id) => setSelectedMdtId(id)}
          onRefresh={() => setMdtNonce((n) => n + 1)}
          refreshing={mdt.nonce !== mdtNonce}
          rowActionLabel={c.openThread}
          unreadText={(count) => c.unread(count)}
          empty={
            <StateCard
              size="compact"
              icon={<UsersRound />}
              title={c.noThreads}
            />
          }
        />
      );
    const current =
      selectedMdt && mdtThread?.key === selectedMdt.id ? mdtThread : null;
    const patientHref = selectedMdt
      ? `/dashboard/patient-chart?patient_id=${selectedMdt.patient_id}`
      : "";
    const contextToggle = (
      <ContextToggle
        wide={wide}
        open={wide ? contextOpen : drawerOpen}
        copy={ic}
        onToggle={() =>
          wide ? setContextOpen((v) => !v) : setDrawerOpen(true)
        }
      />
    );
    const threadPane = selectedMdt ? (
      <section
        className="flex min-h-0 flex-1 flex-col"
        aria-label={selectedMdt.team_name || `#${selectedMdt.id}`}
      >
        <ChatHeader
          name={selectedMdt.team_name || `#${selectedMdt.id}`}
          subtitle={m.patientId.replace("{id}", String(selectedMdt.patient_id))}
          onBack={() => setSelectedMdtId(null)}
          actions={
            <>
              <ChatIconButton
                label={m.refresh}
                onClick={() => setMdtThreadNonce((n) => n + 1)}
                spinning={current !== null && current.nonce !== mdtThreadNonce}
              />
              <LinkButton
                href={patientHref}
                size="sm"
                variant="secondary"
                className="hidden sm:inline-flex lg:hidden xl:inline-flex"
              >
                <FileText aria-hidden="true" className="size-4" />
                {c.openPatient}
              </LinkButton>
              {contextToggle}
            </>
          }
        />
        {!current ? (
          <ThreadSkeleton label={mdtLabel} />
        ) : current.status === "error" ? (
          <div
            className={cn(
              "grid flex-1 place-content-center p-6",
              THREAD_GROUND,
            )}
          >
            <ErrorState
              inline
              heading={c.loadError}
              onRetry={() => setMdtThreadNonce((n) => n + 1)}
            />
          </div>
        ) : (
          <MdtDiscussion
            messages={current.items}
            lang={lang}
            copy={c}
            emptyTitle={c.noMessages}
          />
        )}
        <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-t border-line bg-surface-1 px-4 py-3 sm:px-5">
          <p className="m-0 flex min-w-0 flex-1 items-center gap-2 text-paragraph-xs text-muted-foreground">
            <Info
              aria-hidden="true"
              className="size-4 shrink-0 text-soft-foreground"
            />
            <span className="min-w-[12rem] flex-1">{ic.mdtReadOnly}</span>
          </p>
          <LinkButton href="/dashboard/mdt" size="sm" variant="secondary">
            {c.openMdtCase}
          </LinkButton>
        </div>
      </section>
    ) : (
      <ThreadPlaceholder
        title={m.selectTitle}
        description={mdt.items.length ? undefined : c.noThreads}
      />
    );
    const details = selectedMdt ? (
      <PatientDetails
        copy={ic}
        lang={lang}
        name={
          patients.items.find(
            (row) => row.patient_id === selectedMdt.patient_id,
          )?.patient_name ||
          selectedMdt.team_name ||
          `#${selectedMdt.id}`
        }
        idLine={fill(ic.patientIdShort, { id: selectedMdt.patient_id })}
        record={recordState}
        onRetry={() => setRecordNonce((n) => n + 1)}
        facts={[
          {
            key: "team",
            label: ic.mdtTeam,
            value: selectedMdt.team_name || `#${selectedMdt.id}`,
          },
        ]}
        actions={
          <LinkButton
            href="/dashboard/mdt"
            size="sm"
            variant="secondary"
            className="w-full"
          >
            <UsersRound aria-hidden="true" className="size-4" />
            {c.openMdtCase}
          </LinkButton>
        }
      />
    ) : null;
    return (
      <>
        <MessengerFrame
          above={ABOVE_FRAME}
          top={channels}
          list={listPane}
          thread={threadPane}
          threadOpen={selectedMdt !== null}
          aside={
            wide && contextOpen && details ? (
              <AsidePane copy={ic} onClose={() => setContextOpen(false)}>
                {details}
              </AsidePane>
            ) : undefined
          }
        />
        {!wide && details ? (
          <Drawer
            open={drawerOpen}
            onClose={() => setDrawerOpen(false)}
            title={ic.contextTitle}
          >
            {details}
          </Drawer>
        ) : null}
      </>
    );
  }

  /* ----------------------------------------------------- patient channel -- */
  const title = t("convoDoctorTitle", "Patient messages");
  const loadingLabel = t("convoDoctorLoading", "Loading patient conversations");
  const firstUnread =
    ordered.find((row) => (row.unread_count ?? 0) > 0) ?? null;

  const listPane =
    patients.status === "loading" && patients.nonce === -1 ? (
      <ConversationListSkeleton title={title} label={loadingLabel} />
    ) : patients.status === "forbidden" ? (
      <div className="grid flex-1 place-content-center">
        <StateCard
          size="compact"
          tone="warning"
          icon={<ShieldOff />}
          title={t(
            "inboxForbiddenBody",
            "Your current role cannot open doctor alert and notification feeds.",
          )}
        />
      </div>
    ) : patients.status === "error" ? (
      <div className="grid flex-1 place-content-center">
        <ErrorState
          inline
          heading={t(
            "convoDoctorError",
            "Patient conversations could not be loaded.",
          )}
          onRetry={() => setListNonce((n) => n + 1)}
        />
      </div>
    ) : (
      <ConversationList
        title={title}
        items={ordered.map((row) => ({
          id: row.patient_id,
          name: row.patient_name,
          preview: row.last_message,
          at: row.last_message_at,
          unread: row.unread_count,
        }))}
        selectedId={selectedId}
        onSelect={(id) => selectPatient(id)}
        onRefresh={() => {
          setListNonce((n) => n + 1);
          setThreadNonce((n) => n + 1);
        }}
        refreshing={patients.nonce !== listNonce}
        rowActionLabel={c.openThread}
        unreadText={(count) => c.unread(count)}
        empty={
          <StateCard
            size="compact"
            icon={<MessagesSquare />}
            title={t("convoDoctorNone", "No assigned patient conversations.")}
          />
        }
      />
    );

  const current =
    selected && thread && thread.key === selected.patient_id ? thread : null;
  const chartHref = selected
    ? `/dashboard/patient-chart?patient_id=${selected.patient_id}`
    : "";
  const planHref = selected
    ? `/dashboard/composer?patient_id=${selected.patient_id}`
    : "";

  const threadPane = selected ? (
    <section
      className="flex min-h-0 flex-1 flex-col"
      aria-label={selected.patient_name}
    >
      <ChatHeader
        name={selected.patient_name}
        subtitle={
          selected.patient_last_seen_at
            ? fill(c.lastSeen, { when: dt(selected.patient_last_seen_at) })
            : m.patientId.replace("{id}", String(selected.patient_id))
        }
        onBack={() => selectPatient(null)}
        actions={
          <>
            <ChatIconButton
              label={m.refresh}
              onClick={() => setThreadNonce((n) => n + 1)}
              spinning={current !== null && current.nonce !== threadNonce}
            />
            <LinkButton
              href={chartHref}
              size="sm"
              variant="secondary"
              className="hidden sm:inline-flex lg:hidden xl:inline-flex"
            >
              <FileText aria-hidden="true" className="size-4" />
              {c.openPatient}
            </LinkButton>
            <ContextToggle
              wide={wide}
              open={wide ? contextOpen : drawerOpen}
              copy={ic}
              onToggle={() =>
                wide ? setContextOpen((v) => !v) : setDrawerOpen(true)
              }
            />
            <DropdownMenu
              trigger={
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label={m.moreActions}
                  className="size-10 text-soft-foreground"
                >
                  <MoreHorizontal aria-hidden="true" className="size-5" />
                </Button>
              }
            >
              <DropdownLinkItem
                href={planHref}
                icon={<ClipboardPlus aria-hidden="true" />}
              >
                {m.createPlan}
              </DropdownLinkItem>
              <DropdownLinkItem
                href={chartHref}
                icon={<FileText aria-hidden="true" />}
              >
                {t("openChart", "Open chart")}
              </DropdownLinkItem>
            </DropdownMenu>
          </>
        }
      />
      {!current ? (
        <ThreadSkeleton label={loadingLabel} />
      ) : current.status === "error" ? (
        <div
          className={cn("grid flex-1 place-content-center p-6", THREAD_GROUND)}
        >
          <ErrorState
            inline
            heading={c.loadError}
            onRetry={() => setThreadNonce((n) => n + 1)}
          />
        </div>
      ) : (
        <ConversationThread
          key={selected.patient_id}
          className="flex-1"
          messages={current.items}
          counterpartName={selected.patient_name}
          onSend={send}
          readOnly={session.readOnly}
        />
      )}
    </section>
  ) : patients.status !== "ready" ? (
    <ThreadPlaceholder title={m.selectTitle} />
  ) : patients.items.length === 0 ? (
    <ThreadPlaceholder
      title={m.inboxEmptyTitle}
      description={m.inboxEmptyDescription}
    />
  ) : (
    <ThreadPlaceholder
      title={m.selectTitle}
      description={t(
        "convoDoctorSelect",
        "Select a patient to read and reply.",
      )}
      action={
        firstUnread ? (
          <Button
            variant="secondary"
            size="sm"
            onClick={() => selectPatient(firstUnread.patient_id)}
          >
            <MessagesSquare aria-hidden="true" className="size-4" />
            {m.openFirstUnread}
          </Button>
        ) : undefined
      }
    />
  );

  const messages = current?.status === "ready" ? current.items : null;
  const firstAt = messages?.length
    ? [...messages].map((item) => item.created_at).sort()[0]
    : null;
  const details = selected ? (
    <PatientDetails
      copy={ic}
      lang={lang}
      name={selected.patient_name}
      idLine={fill(ic.patientIdShort, { id: selected.patient_id })}
      record={recordState}
      onRetry={() => setRecordNonce((n) => n + 1)}
      facts={[
        {
          key: "seen",
          label: ic.lastSeen,
          value: selected.patient_last_seen_at
            ? dt(selected.patient_last_seen_at)
            : ic.notSeen,
        },
        {
          key: "count",
          label: ic.messageCount,
          value: messages ? String(messages.length) : "—",
        },
        { key: "since", label: ic.since, value: firstAt ? dt(firstAt) : "—" },
      ]}
      actions={
        <LinkButton
          href={planHref}
          size="sm"
          variant="secondary"
          className="w-full"
        >
          <ClipboardPlus aria-hidden="true" className="size-4" />
          {m.createPlan}
        </LinkButton>
      }
    />
  ) : null;

  return (
    <>
      <MessengerFrame
        above={ABOVE_FRAME}
        top={channels}
        list={listPane}
        thread={threadPane}
        threadOpen={selected !== null}
        body={
          patients.status === "error" || patients.status === "forbidden" ? (
            <div className={cn("grid flex-1 place-content-center p-panel", THREAD_GROUND)}>{listPane}</div>
          ) : undefined
        }
        aside={
          wide && contextOpen && details ? (
            <AsidePane copy={ic} onClose={() => setContextOpen(false)}>
              {details}
            </AsidePane>
          ) : undefined
        }
      />
      {!wide && details ? (
        <Drawer
          open={drawerOpen}
          onClose={() => setDrawerOpen(false)}
          title={ic.contextTitle}
        >
          {details}
        </Drawer>
      ) : null}
    </>
  );
}

/* ------------------------------------------------------ patient pane -- */

function ContextToggle({
  wide,
  open,
  copy,
  onToggle,
}: {
  wide: boolean;
  open: boolean;
  copy: InboxCopy;
  onToggle: () => void;
}) {
  const label = wide && open ? copy.hideContext : copy.showContext;
  return (
    <ChatIconButton
      label={label}
      onClick={onToggle}
      icon={
        wide && open ? (
          <PanelRightClose aria-hidden="true" className="size-[1.125rem]" />
        ) : (
          <PanelRightOpen aria-hidden="true" className="size-[1.125rem]" />
        )
      }
    />
  );
}

/** The third pane: its 64px title band (aligned with the chat header), then the details. */
function AsidePane({
  copy,
  onClose,
  children,
}: {
  copy: InboxCopy;
  onClose: () => void;
  children: ReactNode;
}) {
  return (
    <section
      className="flex min-h-0 flex-1 flex-col"
      aria-labelledby="inbox-context-title"
    >
      <div className="flex h-16 shrink-0 items-center gap-2 border-b border-line pr-2 pl-5">
        <h2
          id="inbox-context-title"
          className="min-w-0 flex-1 truncate text-label-md text-foreground"
        >
          {copy.contextTitle}
        </h2>
        <ChatIconButton
          label={copy.hideContext}
          onClick={onClose}
          icon={
            <PanelRightClose aria-hidden="true" className="size-[1.125rem]" />
          }
        />
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-5 py-5">
        {children}
      </div>
    </section>
  );
}

type DetailFact = {
  key: string;
  label: string;
  value: ReactNode;
  tone?: "danger";
};

function FactList({ items }: { items: DetailFact[] }) {
  return (
    <dl className="m-0 grid gap-3">
      {items.map((item) => (
        <div key={item.key} className="grid min-w-0 gap-0.5">
          <dt className="text-paragraph-xs text-muted-foreground">
            {item.label}
          </dt>
          <dd
            className={cn(
              "m-0 text-paragraph-sm break-words",
              item.tone === "danger" ? "text-danger" : "text-foreground",
            )}
          >
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * Who the conversation is about, and what their record says: read from the
 * same chart endpoint the intake screen reads, never inferred here. A record
 * that cannot be read says so; it is never shown as an empty record.
 */
function PatientDetails({
  copy,
  lang,
  name,
  idLine,
  record,
  onRetry,
  facts,
  actions,
}: {
  copy: InboxCopy;
  lang: LanguageCode;
  name: string;
  idLine: string;
  record: RecordState;
  onRetry: () => void;
  facts: DetailFact[];
  actions: ReactNode;
}) {
  const { t } = useLanguage();
  const date = (value?: string | null) =>
    formatDateTime(lang, value, { day: "numeric", month: "short" });

  let recordBody: ReactNode;
  if (record.status === "ready") {
    const summary = summariseRecord(record.record);
    const diagnosis = record.record.clinicalContext.find(
      (entry) => entry.field === "diagnosis",
    );
    const meds = record.record.medications
      .filter((item) => item.is_active !== false)
      .map((item) => (item.drug_name ?? "").trim())
      .filter(Boolean);
    const pain = summary.lastSymptom;
    const site = (pain?.pain_location ?? "").trim();
    const rows: DetailFact[] = [
      {
        key: "dx",
        label: copy.factDiagnosis,
        value: diagnosis ? String(diagnosis.value) : copy.noneRecorded,
      },
      {
        key: "meds",
        label: copy.factMedications,
        value: meds.length
          ? meds.join(", ")
          : summary.activeMedications
            ? String(summary.activeMedications)
            : copy.noneRecorded,
      },
      {
        key: "pain",
        label: copy.factLastPain,
        value:
          pain && typeof pain.pain_score === "number"
            ? site
              ? fill(copy.painValue, {
                  score: pain.pain_score,
                  site,
                  date: date(pain.log_date),
                })
              : fill(copy.painScoreOnly, {
                  score: pain.pain_score,
                  date: date(pain.log_date),
                })
            : copy.noneRecorded,
      },
      {
        key: "alerts",
        label: copy.factAlerts,
        value: summary.alerts ? (
          <Badge
            tone={summary.acuteAlerts ? "danger" : "neutral"}
            className="tabular"
          >
            {summary.alerts}
          </Badge>
        ) : (
          "0"
        ),
      },
      {
        key: "flags",
        label: copy.factFlags,
        value: String(summary.redFlags),
        tone: summary.redFlags ? "danger" : undefined,
      },
    ];
    if (record.record.mdtOwner?.name)
      rows.push({
        key: "mdt",
        label: copy.factMdt,
        value: record.record.mdtOwner.name,
      });
    recordBody = <FactList items={rows} />;
  } else if (record.status === "forbidden") {
    recordBody = (
      <p className="m-0 text-paragraph-sm text-muted-foreground" role="status">
        {copy.recordForbidden}
      </p>
    );
  } else if (record.status === "error") {
    recordBody = (
      <div className="grid gap-3" role="status">
        <p className="m-0 text-paragraph-sm text-muted-foreground">
          {copy.recordUnavailable}
        </p>
        <Button
          variant="secondary"
          size="sm"
          className="justify-self-start"
          onClick={onRetry}
        >
          {copy.recordRetry}
        </Button>
      </div>
    );
  } else {
    recordBody = (
      <div role="status" aria-busy="true" className="grid gap-3">
        <span className="sr-only">{copy.recordLoading}</span>
        {["w-3/4", "w-1/2", "w-2/3", "w-1/3"].map((width) => (
          <span key={width} aria-hidden="true" className="grid gap-1.5">
            <span className="uz-shimmer h-2.5 w-20 rounded-full bg-weak" />
            <span
              className={cn("uz-shimmer h-3 rounded-full bg-weak", width)}
            />
          </span>
        ))}
      </div>
    );
  }

  return (
    <div className="grid gap-6">
      <div className="flex min-w-0 items-center gap-3">
        <PersonAvatar name={name} size="lg" />
        <div className="grid min-w-0 gap-0.5">
          <p
            className="m-0 text-label-lg break-words text-foreground"
            translate="no"
          >
            {name}
          </p>
          <p className="tabular m-0 text-paragraph-xs text-muted-foreground">
            {idLine}
          </p>
        </div>
      </div>
      {actions}
      <section
        className="grid gap-3 border-t border-line pt-5"
        aria-label={t("intakeRecordTitle", "From the patient record")}
      >
        <h3 className="text-label-sm text-foreground">
          {t("intakeRecordTitle", "From the patient record")}
        </h3>
        {recordBody}
      </section>
      <section
        className="grid gap-3 border-t border-line pt-5"
        aria-label={copy.conversation}
      >
        <h3 className="text-label-sm text-foreground">{copy.conversation}</h3>
        <FactList items={facts} />
      </section>
    </div>
  );
}

/* ------------------------------------------------------ MDT discussion -- */

/**
 * The MDT case discussion, read-only here: a group chat, so each run of
 * someone else's messages is headed by their name. Grouped by day like the
 * patient conversation, on the same ground.
 */
function MdtDiscussion({
  messages,
  lang,
  copy: c,
  emptyTitle,
}: {
  messages: MdtChatMessage[];
  lang: LanguageCode;
  copy: Copy;
  emptyTitle: string;
}) {
  const ordered = [...messages].sort(
    (a, b) =>
      (Date.parse(a.created_at) || 0) - (Date.parse(b.created_at) || 0) ||
      a.id - b.id,
  );
  const day = (iso: string) => dayLabel(iso, lang);
  if (!ordered.length)
    return (
      <div
        className={cn(
          "grid min-h-0 flex-1 place-content-center p-panel",
          THREAD_GROUND,
        )}
      >
        <p className="m-0 text-paragraph-sm text-muted-foreground">
          {emptyTitle}
        </p>
      </div>
    );
  return (
    <div
      className={cn(
        "flex min-h-0 flex-1 flex-col overflow-y-auto overscroll-contain px-3 py-5 sm:px-6",
        THREAD_GROUND,
      )}
    >
      <ol className="mt-auto grid" data-message-thread="">
        {ordered.map((message, index) => {
          const previous = ordered[index - 1];
          const next = ordered[index + 1];
          const newDay =
            !previous || day(previous.created_at) !== day(message.created_at);
          const author = message.is_mine ? c.you : message.sender_name || "—";
          const sameAuthor = (a?: MdtChatMessage) =>
            Boolean(a) &&
            a!.is_mine === message.is_mine &&
            (a!.sender_name ?? "") === (message.sender_name ?? "");
          const firstOfRun = newDay || !sameAuthor(previous);
          const lastOfRun =
            !next ||
            !sameAuthor(next) ||
            day(next.created_at) !== day(message.created_at);
          return (
            <li
              key={message.id}
              className={cn(
                newDay ? "mt-2 first:mt-0" : firstOfRun ? "mt-4" : "mt-1",
              )}
            >
              {newDay ? (
                <div className="mb-3 flex justify-center" aria-hidden="true">
                  <span className="rounded-full bg-surface-1 px-3 py-1 text-label-xs text-muted-foreground shadow-regular-xs ring-1 ring-line ring-inset">
                    {day(message.created_at)}
                  </span>
                </div>
              ) : null}
              <div
                className={cn(
                  "flex items-end gap-2",
                  message.is_mine && "justify-end",
                )}
              >
                {message.is_mine ? null : lastOfRun ? (
                  <PersonAvatar name={author} size="sm" />
                ) : (
                  <span aria-hidden="true" className="w-7 shrink-0" />
                )}
                <div
                  className={cn(
                    "grid max-w-[85%] min-w-0 gap-0.5 rounded-xl px-3 py-2 sm:max-w-[min(40rem,70%)]",
                    message.is_mine
                      ? "bg-brand-solid text-on-brand"
                      : "bg-surface-1 text-foreground shadow-regular-xs ring-1 ring-line ring-inset",
                    lastOfRun &&
                      (message.is_mine ? "rounded-br-xs" : "rounded-bl-xs"),
                  )}
                >
                  {firstOfRun ? (
                    <span
                      className={cn(
                        "text-label-xs",
                        message.is_mine ? "sr-only" : "text-primary",
                      )}
                    >
                      {author}
                    </span>
                  ) : (
                    <span className="sr-only">{author}</span>
                  )}
                  <p className="m-0 text-paragraph-sm break-words whitespace-pre-wrap">
                    {message.content}
                  </p>
                  <time
                    dateTime={message.created_at}
                    className={cn(
                      "tabular justify-self-end text-[0.6875rem] leading-4",
                      message.is_mine
                        ? "text-on-brand/70"
                        : "text-soft-foreground",
                    )}
                  >
                    {formatDateTime(lang, message.created_at, {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </time>
                </div>
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}
