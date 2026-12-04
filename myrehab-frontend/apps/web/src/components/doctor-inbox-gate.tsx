'use client';

import { isPlanVerdict, type PlanVerdict } from '@/lib/plan-verdicts';
import { useCallback, useEffect, useRef, useState } from 'react';
import { ConfirmDialog } from '@/components/uz/confirm-dialog';
import { apiFetch } from '@/lib/api';
import { useSession } from '@/components/uz/session';
import { AlertCircle, AlertOctagon, AlertTriangle, Bell, BellRing, Check, CheckCheck, ChevronLeft, ChevronRight, ClipboardCheck, Info, MessagesSquare, UserRound } from 'lucide-react';
import { Badge, Button, LinkButton } from '@/components/uz/primitives';
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from '@/components/uz/states';
import { Alert } from '@/components/uz/ui/alert';
import { Tooltip } from '@/components/uz/ui/tooltip';
import { Table, Td, Th, Tr } from '@/components/uz/ui/table';
import { WbBody, WbCard, WbFooter, WbHeader } from '@/components/uz/workbench';
import { WB_TH, WbRowsSkeleton } from '@/components/uz/doctor-wb';
import { useInboxUnread } from '@/components/uz/shell/inbox-unread';
import { inboxCopy as inboxViewCopy } from '@/lib/inbox-copy';
import { cn } from '@/lib/utils';
import { fill, useLanguage, type LanguageCode } from '@/lib/i18n';
import { collectionFrom, countFrom, expectObject, readObject } from '@/lib/payload';
import { formatDateTime } from '@/lib/i18n/datetime';
import { clinicianFacingInboxText } from '@/lib/inbox-text';
import { jobLifecycleKey } from '@/lib/job-outcome';
import {
  INBOX_CATEGORY_UNKNOWN,
  INBOX_CATEGORY_VOCAB,
  INBOX_SOURCE_UNKNOWN,
  INBOX_SOURCE_VOCAB,
  inboxHandlingLabel,
  severityLabel,
  vocabularyLabel,
} from '@/lib/i18n/enum';

type InboxItem = {
  item_id: string;
  source: 'alert' | 'notification';
  raw_id: number;
  title: string;
  body: string;
  type: string;
  severity: string;
  category: string;
  is_read: boolean;
  is_resolved: boolean;
  created_at?: string | null;
  patient_id?: number | null;
  reference_type?: string | null;
  reference_id?: number | null;
  template_key?: string | null;
  template_params?: Record<string, unknown>;
};
/**
 * One severity's share of THIS feed — the number the filter chip states.
 *
 * THE DEFECT THIS CLOSES (mandate §3 defect 11). The severity strip used to be
 * built from `unread.by_severity`, the unread census on /inbox/unread-count,
 * while the list it filters is fetched with `status_filter=all` and ordered
 * severity-first. Measured on the live local API: the strip offered one chip,
 * "Routine · 8 unread", above sixteen cards badged "High" that it could
 * neither name nor select; and in an earlier state of the same inbox a chip
 * reading "High · 10 unread" returned 16 rows. A filter that states a count is
 * stating a fact about what it selects, and that fact was not one the server
 * had given about that population.
 *
 * `severity_totals` is the census of the feed itself, from the same query that
 * produced `total` (backend app/api/endpoints/inbox.py), so `total` here is
 * exactly the row count the chip's own request returns.
 */
type SeverityTotal = { severity: string; total: number; unread: number };
type Feed = {
  total: number;
  unread_count: number;
  unresolved_count: number;
  page: number;
  limit: number;
  has_more: boolean;
  severity_totals: SeverityTotal[];
  items: InboxItem[];
};

const INBOX_PAGE_SIZE = 24;
const PLAN_JOBS_PAGE_SIZE = 24;

/*
 * Backend severity/source/category values, resolved through the audited
 * corpus via the SHARED enum primitive (src/lib/i18n/enum.ts). These were
 * local copies until this unit (SR-I18N-FE) — Audit had grown its own
 * `statusLabel` for a different enum the same way, so the first raw value
 * missed here or there had no single place to fix. severityLabel and
 * vocabularyLabel are that place now; SEVERITY/SOURCE/CATEGORY are still
 * Inbox-specific data (this screen's own vocabularies), just no longer
 * paired with a private copy of the lookup mechanism.
 */

/** Locale-aware date; an unparseable value renders nothing rather than "Invalid Date". */
function formatJobDate(value: string | null | undefined, lang: LanguageCode): string {
  return formatDateTime(lang, value);
}
type Summary = {
  alerts: number;
  notifications: number;
  total: number;
  scope: { role: string; clinic_id: number };
};
/*
 * The unread totals the metrics row states.
 *
 * `by_severity` USED TO BE READ HERE and is deliberately gone: it is the
 * unread census, and labelling the severity FILTER with it — while the filter
 * selects from `status_filter=all` — is defect 11. The feed's own
 * `severity_totals` is the census of the population the filter selects, and it
 * is now the only one this screen reads. Two censuses for one control is what
 * let the strip and the list disagree; there is one left.
 */
type Unread = {
  unread_count: number;
  unresolved_alert_count: number;
};
type State = 'loading' | 'signed-out' | 'forbidden' | 'ready' | 'empty' | 'error';
type PlanJob = {
  job_id: string;
  patient_id?: number | null;
  status: string;
  // The endpoint returns this and the card never read it, which is why the
  // queue showed no date. Verified against the live payload.
  created_at?: string | null;
  verdict?: string | null;
  escalation_level?: string | null;
  /** Persisted terminal outcome (S2): a technical stop is no plan to review as one. */
  outcome?: string | null;
};
/**
 * The doctor's review queue said "insufficient_information · escalated".
 *
 * verdict and escalation_level are backend enum values; joining them with a
 * separator does not make them language. This is the vocabulary the plan
 * review screen already renders, applied to the queue that leads to it, so a
 * clinician reads the same words in both places.
 */
const QUEUE_VERDICT: Record<PlanVerdict, [string, string]> = {
  proceed: ['planVerdictProceed', 'Proceed'],
  caution: ['epTagCaution', 'Caution'],
  contraindicated: ['planVerdictContra', 'Contraindicated'],
  insufficient_information: ['planVerdictInsufficient', 'Insufficient information'],
  evidence_unavailable: ['planAbstainEvidence', 'Required evidence is unavailable'],
  technical_interruption: ['planVerdictTechnical', 'Stopped for a technical reason']
};

const QUEUE_ESCALATION: Record<string, [string, string]> = {
  routine: ['inboxEscalationRoutine', 'Routine priority'],
  review: ['wl2NeedsReview', 'Requires review'],
  escalated: ['planEscalated', 'Escalated'],
  blocked: ['planEscBlocked', 'Blocked']
};

type PlanJobsPage = {
  items: PlanJob[];
  total: number;
  limit: number;
  hasNext: boolean;
  nextCursor: string | null;
};
type PlanJobsState = 'loading' | 'ready' | 'error';
type AlertAction = 'acknowledge' | 'resolve';
type BusyAlertAction = { itemId: string; action: AlertAction } | null;

const inboxCopy = {
  en: {
    eyebrow: 'Clinical inbox',
    title: 'Alerts and plans requiring review',
    body: 'Assigned-patient notifications and governed plan decisions.',
    total: 'Matching items',
    unread: 'Unread',
    unresolved: 'Unresolved alerts',
    severity: 'Severity',
    severityHint: 'Choose a severity to show its items. The first number is how many that filter shows; a second number counts the unread ones.',
    unreadShort: 'unread',
    reviewQueue: 'Plans awaiting physician review',
    patient: 'Patient',
    review: 'Review generated plan',
    queuePosition: 'Queue item {current} of {total}',
    jobsShowing: 'Showing plans {first}–{last} of {total}.',
    jobsPrevious: 'Previous plans',
    jobsNext: 'Next plans',
    jobsLoading: 'Loading plans…',
    jobsError: 'Plans awaiting review could not be loaded.',
    jobsRetry: 'Try loading plans again',
    jobsPageChanged: 'Showing plan review page {page}.',
    emptyPlans: 'No generated plans currently require review.',
    acknowledge: 'Acknowledge alert',
    acknowledging: 'Acknowledging…',
    resolve: 'Resolve alert',
    resolving: 'Resolving…',
    acknowledged: 'Alert acknowledged.',
    resolvedAlert: 'Alert resolved.',
    actionFailed: 'The alert was not changed. Try again.',
    loadingMore: 'Loading more notifications…',
    loadMoreFailed: 'More notifications could not be loaded. Try again.',
    readOnlyAction: 'Alert actions are unavailable in demonstration workspaces.',
    noBody: 'No message body recorded.',
    signedOutTitle: 'Your inbox stays protected.',
    signedOutBody: 'Sign in before any alert or notification data is requested.',
    signIn: 'Sign in securely'
  },
  uz: {
    eyebrow: 'Klinik xabarlar',
    title: 'Koʻrib chiqilishi kerak boʻlgan ogohlantirishlar va rejalar',
    body: 'Tayinlangan bemorlar xabarlari va boshqariladigan reja qarorlari.',
    total: 'Mos xabarlar',
    unread: 'Oʻqilmagan',
    unresolved: 'Koʻrilmagan ogohlantirishlar',
    severity: 'Jiddiylik',
    severityHint: 'Xabarlarni koʻrish uchun jiddiylikni tanlang. Birinchi raqam — filtr nechta xabar koʻrsatishi, ikkinchisi — nechtasi oʻqilmagani.',
    unreadShort: 'oʻqilmagan',
    reviewQueue: 'Shifokor koʻrigini kutayotgan rejalar',
    patient: 'Bemor',
    review: 'Yaratilgan rejani koʻrish',
    queuePosition: 'Navbatdagi element: {current} / {total}',
    jobsShowing: '{total} ta rejadan {first}–{last} tasi koʻrsatilmoqda.',
    jobsPrevious: 'Oldingi rejalar',
    jobsNext: 'Keyingi rejalar',
    jobsLoading: 'Rejalar yuklanmoqda…',
    jobsError: 'Koʻrib chiqilishi kerak boʻlgan rejalarni yuklab boʻlmadi.',
    jobsRetry: 'Rejalarni qayta yuklash',
    jobsPageChanged: 'Rejalarni koʻrib chiqish navbatining {page}-sahifasi koʻrsatilmoqda.',
    emptyPlans: 'Hozir koʻrib chiqilishi kerak boʻlgan yaratilgan rejalar yoʻq.',
    acknowledge: 'Ogohlantirishni qabul qilish',
    acknowledging: 'Qabul qilinmoqda…',
    resolve: 'Ogohlantirishni hal qilish',
    resolving: 'Hal qilinmoqda…',
    acknowledged: 'Ogohlantirish qabul qilindi.',
    resolvedAlert: 'Ogohlantirish hal qilindi.',
    actionFailed: 'Ogohlantirish oʻzgartirilmadi. Qayta urinib koʻring.',
    loadingMore: 'Yana bildirishnomalar yuklanmoqda…',
    loadMoreFailed: 'Yana bildirishnomalarni yuklab boʻlmadi. Qayta urinib koʻring.',
    readOnlyAction: 'Namoyish ish joyida ogohlantirish amallari mavjud emas.',
    noBody: 'Xabar matni kiritilmagan.',
    signedOutTitle: 'Xabarlar qutingiz himoyalangan.',
    signedOutBody: 'Ogohlantirish yoki bildirishnoma maʼlumotlari soʻralishidan oldin tizimga kiring.',
    signIn: 'Xavfsiz kirish'
  },
  ru: {
    eyebrow: 'Клинические сообщения',
    title: 'Оповещения и планы, требующие проверки',
    body: 'Назначенные пациенты: уведомления и подконтрольные решения по планам.',
    total: 'Подходящих сообщений',
    unread: 'Непрочитанные',
    unresolved: 'Нерешённые оповещения',
    severity: 'Серьёзность',
    severityHint: 'Выберите уровень, чтобы показать его сообщения. Первое число — сколько покажет этот фильтр, второе — сколько из них непрочитано.',
    unreadShort: 'непрочитано',
    reviewQueue: 'Планы, ожидающие проверки врача',
    patient: 'Пациент',
    review: 'Проверить созданный план',
    queuePosition: 'Элемент очереди {current} из {total}',
    jobsShowing: 'Показаны планы {first}–{last} из {total}.',
    jobsPrevious: 'Предыдущие планы',
    jobsNext: 'Следующие планы',
    jobsLoading: 'Планы загружаются…',
    jobsError: 'Не удалось загрузить планы, ожидающие проверки.',
    jobsRetry: 'Повторить загрузку планов',
    jobsPageChanged: 'Показана страница {page} очереди проверки планов.',
    emptyPlans: 'Сейчас нет созданных планов, требующих проверки.',
    acknowledge: 'Подтвердить оповещение',
    acknowledging: 'Подтверждение…',
    resolve: 'Закрыть оповещение',
    resolving: 'Закрытие…',
    acknowledged: 'Оповещение подтверждено.',
    resolvedAlert: 'Оповещение закрыто.',
    actionFailed: 'Оповещение не изменено. Повторите попытку.',
    loadingMore: 'Загружаются дополнительные уведомления…',
    loadMoreFailed: 'Не удалось загрузить дополнительные уведомления. Повторите попытку.',
    readOnlyAction: 'Действия с оповещениями недоступны в демонстрационном режиме.',
    noBody: 'Текст сообщения не указан.',
    signedOutTitle: 'Ваши входящие защищены.',
    signedOutBody: 'Войдите, прежде чем запрашивать данные оповещений или уведомлений.',
    signIn: 'Безопасный вход'
  },
  'uz-Cyrl': {
    eyebrow: 'Клиник хабарлар',
    title: 'Кўриб чиқилиши керак бўлган огоҳлантиришлар ва режалар',
    body: 'Тайинланган беморлар хабарлари ва бошқариладиган режа қарорлари.',
    total: 'Мос хабарлар',
    unread: 'Ўқилмаган',
    unresolved: 'Кўрилмаган огоҳлантиришлар',
    severity: 'Жиддийлик',
    severityHint: 'Хабарларни кўриш учун жиддийликни танланг. Биринчи рақам — филтр нечта хабар кўрсатиши, иккинчиси — нечтаси ўқилмагани.',
    unreadShort: 'ўқилмаган',
    reviewQueue: 'Шифокор кўригини кутаётган режалар',
    patient: 'Бемор',
    review: 'Яратилган режани кўриш',
    queuePosition: 'Навбатдаги элемент: {current} / {total}',
    jobsShowing: '{total} та режадан {first}–{last} таси кўрсатилмоқда.',
    jobsPrevious: 'Олдинги режалар',
    jobsNext: 'Кейинги режалар',
    jobsLoading: 'Режалар юкланмоқда…',
    jobsError: 'Кўриб чиқилиши керак бўлган режаларни юклаб бўлмади.',
    jobsRetry: 'Режаларни қайта юклаш',
    jobsPageChanged: 'Режаларни кўриб чиқиш навбатининг {page}-саҳифаси кўрсатилмоқда.',
    emptyPlans: 'Ҳозир кўриб чиқилиши керак бўлган яратилган режалар йўқ.',
    acknowledge: 'Огоҳлантиришни қабул қилиш',
    acknowledging: 'Қабул қилинмоқда…',
    resolve: 'Огоҳлантиришни ҳал қилиш',
    resolving: 'Ҳал қилинмоқда…',
    acknowledged: 'Огоҳлантириш қабул қилинди.',
    resolvedAlert: 'Огоҳлантириш ҳал қилинди.',
    actionFailed: 'Огоҳлантириш ўзгартирилмади. Қайта уриниб кўринг.',
    loadingMore: 'Яна билдиришномалар юкланмоқда…',
    loadMoreFailed: 'Яна билдиришномаларни юклаб бўлмади. Қайта уриниб кўринг.',
    readOnlyAction: 'Намойиш иш жойида огоҳлантириш амаллари мавжуд эмас.',
    noBody: 'Хабар матни киритилмаган.',
    signedOutTitle: 'Хабарлар қутингиз ҳимояланган.',
    signedOutBody: 'Огоҳлантириш ёки билдиришнома маълумотлари сўралишидан олдин тизимга киринг.',
    signIn: 'Хавфсиз кириш'
  }
} as const;

export function DoctorInboxGate() {
  const session = useSession();
  const { lang, t } = useLanguage();

  // Reads the two enums as one sentence. An unknown code is de-snaked
  // rather than dropped: a verdict the queue cannot name must still be
  // visible, because it is why the plan is waiting.
  const describeJob = (verdict?: string | null, escalation?: string | null) => {
    const words: string[] = [];
    const v = isPlanVerdict(verdict) ? QUEUE_VERDICT[verdict] : undefined;
    if (v) words.push(t(v[0], v[1]));
    else if (verdict) words.push(String(verdict).replaceAll('_', ' '));
    const e = QUEUE_ESCALATION[String(escalation ?? '')];
    if (e) words.push(t(e[0], e[1]));
    else if (escalation && escalation !== 'none') words.push(String(escalation).replaceAll('_', ' '));
    return words.join(' · ');
  };
  const copy = inboxCopy[lang];
  const ic = inboxViewCopy[lang];
  const shellUnread = useInboxUnread();
  const [state, setState] = useState<State>('loading');
  const [feed, setFeed] = useState<Feed | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [unread, setUnread] = useState<Unread | null>(null);
  // 413 items were served by one control — "show 24 more" — with no way to
  // reach the 150 critical ones except by scrolling 8,212px. GET /api/inbox/
  // already accepts `severity` and already sorts by it; the screen simply never
  // asked. The severity readout below was a set of static pills, so it becomes
  // the filter rather than a new control competing with it.
  const [severityFilter, setSeverityFilter] = useState<string | null>(null);
  const severityFilterRef = useRef<string | null>(null);
  const [feedBusy, setFeedBusy] = useState(false);
  const [loadMoreError, setLoadMoreError] = useState(false);
  const feedGeneration = useRef(0);
  const loadMoreInFlight = useRef(false);
  const [planJobsPage, setPlanJobsPage] = useState<PlanJobsPage>({
    items: [],
    total: 0,
    limit: PLAN_JOBS_PAGE_SIZE,
    hasNext: false,
    nextCursor: null
  });
  const [planJobsState, setPlanJobsState] = useState<PlanJobsState>('loading');
  const [planJobsPageIndex, setPlanJobsPageIndex] = useState(0);
  const [planJobsCursors, setPlanJobsCursors] = useState<Array<string | null>>([null]);
  const [planJobsAnnouncement, setPlanJobsAnnouncement] = useState('');
  const planJobsGeneration = useRef(0);
  const planJobsInFlight = useRef(false);
  const planJobsRetryTarget = useRef<{ index: number; cursor: string | null }>({
    index: 0,
    cursor: null
  });
  const planJobsHeadingRef = useRef<HTMLHeadingElement>(null);
  const [confirmResolve, setConfirmResolve] = useState<InboxItem | null>(null);
  const [busyAlertAction, setBusyAlertAction] = useState<BusyAlertAction>(null);
  const [alertActionError, setAlertActionError] = useState<string | null>(null);
  const [alertActionAnnouncement, setAlertActionAnnouncement] = useState('');

  const feedPath = useCallback((page: number, severity: string | null): string => {
    const params = new URLSearchParams({
      status_filter: 'all',
      // Sent as itself; the API and the template registry both handle uz-Cyrl now.
      lang,
      page: String(page),
      limit: String(INBOX_PAGE_SIZE)
    });
    if (severity) params.set('severity', severity);
    return `/inbox/?${params.toString()}`;
  }, [lang]);

  const planJobsPath = useCallback((cursor: string | null): string => {
    const params = new URLSearchParams({
      status: 'succeeded',
      limit: String(PLAN_JOBS_PAGE_SIZE)
    });
    if (cursor) params.set('cursor', cursor);
    return `/plans/jobs?${params.toString()}`;
  }, []);

  async function readPlanJobsPage(response: Response): Promise<PlanJobsPage> {
    const body = await readObject<Record<string, unknown>>(response, 'plan review jobs');
    const rawItems = collectionFrom<PlanJob>(body, 'plan review jobs', 'items');
    const seen = new Set<string>();
    const items = rawItems.filter((job) => {
      if (!job || typeof job.job_id !== 'string' || typeof job.status !== 'string') {
        throw new Error('invalid plan review job');
      }
      if (seen.has(job.job_id)) return false;
      seen.add(job.job_id);
      return true;
    });
    const total = countFrom(body.total, items.length);
    const limit = countFrom(body.limit, PLAN_JOBS_PAGE_SIZE);
    const hasNext = body.has_next === true;
    const nextCursor = typeof body.next_cursor === 'string' && body.next_cursor ? body.next_cursor : null;
    if (
      total < 0 ||
      !Number.isInteger(total) ||
      limit < 1 ||
      limit > 100 ||
      !Number.isInteger(limit) ||
      items.length > limit ||
      (hasNext && !nextCursor) ||
      (!hasNext && nextCursor)
    ) {
      throw new Error('invalid plan review jobs pagination');
    }
    return { items, total, limit, hasNext, nextCursor };
  }

  async function loadPlanJobs(targetIndex: number, cursor: string | null, announce = true) {
    if (planJobsInFlight.current) return;
    planJobsRetryTarget.current = { index: targetIndex, cursor };
    const generation = ++planJobsGeneration.current;
    planJobsInFlight.current = true;
    setPlanJobsState('loading');
    try {
      const response = await apiFetch(planJobsPath(cursor));
      if (!response.ok) throw new Error(`plan review jobs ${response.status}`);
      const nextPage = await readPlanJobsPage(response);
      if (generation !== planJobsGeneration.current) return;
      setPlanJobsPage(nextPage);
      setPlanJobsPageIndex(targetIndex);
      setPlanJobsCursors((current) => {
        const next = current.slice(0, targetIndex + 1);
        next[targetIndex] = cursor;
        if (nextPage.hasNext && nextPage.nextCursor) next[targetIndex + 1] = nextPage.nextCursor;
        return next;
      });
      setPlanJobsState('ready');
      planJobsRetryTarget.current = { index: targetIndex, cursor };
      if (announce) {
        setPlanJobsAnnouncement(fill(copy.jobsPageChanged, { page: targetIndex + 1 }));
        requestAnimationFrame(() => planJobsHeadingRef.current?.focus());
      }
    } catch {
      if (generation === planJobsGeneration.current) setPlanJobsState('error');
    } finally {
      if (generation === planJobsGeneration.current) planJobsInFlight.current = false;
    }
  }

  async function readFeed(response: Response): Promise<Feed> {
    const body = await readObject<Record<string, unknown>>(response, 'inbox feed');
    const items = collectionFrom<InboxItem>(body, 'inbox feed items', 'items');
    // A severity total the server did not send is NOT defaulted to a number.
    // An entry that fails to parse is dropped, so the strip can be short, but
    // it can never carry a count the response did not contain.
    const severityTotals = Array.isArray(body.severity_totals)
      ? (body.severity_totals as unknown[]).flatMap((entry) => {
          if (!entry || typeof entry !== 'object') return [];
          const row = entry as Record<string, unknown>;
          if (typeof row.severity !== 'string' || typeof row.total !== 'number') return [];
          return [
            {
              severity: row.severity,
              total: row.total,
              unread: typeof row.unread === 'number' ? row.unread : 0
            } satisfies SeverityTotal
          ];
        })
      : [];
    return {
      total: countFrom(body.total, items.length),
      unread_count: countFrom(body.unread_count),
      unresolved_count: countFrom(body.unresolved_count),
      page: countFrom(body.page, 1),
      limit: countFrom(body.limit, INBOX_PAGE_SIZE),
      has_more: body.has_more === true,
      severity_totals: severityTotals,
      items
    };
  }

  async function selectSeverity(nextSeverity: string | null) {
    const generation = ++feedGeneration.current;
    loadMoreInFlight.current = false;
    severityFilterRef.current = nextSeverity;
    setSeverityFilter(nextSeverity);
    if (typeof window !== 'undefined') {
      const url = new URL(window.location.href);
      if (nextSeverity) url.searchParams.set('severity', nextSeverity);
      else url.searchParams.delete('severity');
      // The feed is the Inbox's alerts view (doctor-inbox-views.tsx): the URL
      // keeps saying so when the last filter is cleared, or a reload, Back or
      // a copied link would open the messenger instead.
      url.searchParams.set('view', 'alerts');
      window.history.replaceState(window.history.state, '', url);
    }
    setFeedBusy(true);
    setLoadMoreError(false);
    try {
      const response = await apiFetch(feedPath(1, nextSeverity));
      if (!response.ok) throw new Error(`inbox page 1 ${response.status}`);
      const nextFeed = await readFeed(response);
      if (generation !== feedGeneration.current) return;
      setFeed(nextFeed);
      setState(
        nextSeverity !== null ||
          nextFeed.items.length ||
          planJobsPage.total ||
          (summary?.total ?? 0) > 0
          ? 'ready'
          : 'empty'
      );
    } catch {
      if (generation === feedGeneration.current) setState('error');
    } finally {
      if (generation === feedGeneration.current) setFeedBusy(false);
    }
  }

  async function loadMore() {
    if (!feed?.has_more || loadMoreInFlight.current) return;
    const generation = feedGeneration.current;
    const nextPage = feed.page + 1;
    loadMoreInFlight.current = true;
    setFeedBusy(true);
    setLoadMoreError(false);
    try {
      const response = await apiFetch(feedPath(nextPage, severityFilter));
      if (!response.ok) throw new Error(`inbox page ${nextPage} ${response.status}`);
      const nextFeed = await readFeed(response);
      if (generation !== feedGeneration.current) return;
      setFeed((current) => {
        if (!current || current.page >= nextFeed.page) return current;
        const seen = new Set(current.items.map((item) => item.item_id));
        const uniqueItems = nextFeed.items.filter((item) => !seen.has(item.item_id));
        return {
          ...current,
          total: nextFeed.total,
          page: nextFeed.page,
          limit: nextFeed.limit,
          has_more: nextFeed.has_more,
          // The census describes the whole scope, not the page, so a later
          // page refreshes it rather than narrowing it -- and an older census
          // is kept rather than blanking the strip mid-pagination.
          severity_totals: nextFeed.severity_totals.length
            ? nextFeed.severity_totals
            : current.severity_totals,
          items: [...current.items, ...uniqueItems]
        };
      });
    } catch {
      if (generation === feedGeneration.current) setLoadMoreError(true);
    } finally {
      if (generation === feedGeneration.current) setFeedBusy(false);
      loadMoreInFlight.current = false;
    }
  }

  async function changeAlert(item: InboxItem, action: AlertAction) {
    if (busyAlertAction || session.readOnly || item.source !== 'alert' || item.is_resolved)
      return;
    if (action === 'acknowledge' && item.is_read) return;

    setBusyAlertAction({ itemId: item.item_id, action });
    setAlertActionError(null);
    setAlertActionAnnouncement('');
    try {
      const response = await apiFetch(`/alerts/${item.raw_id}/${action}`, { method: 'PUT' });
      if (!response.ok) throw new Error(`alert ${action} ${response.status}`);

      const wasUnread = !item.is_read;
      setFeed((current) =>
        current
          ? {
              ...current,
              unread_count: wasUnread ? Math.max(0, current.unread_count - 1) : current.unread_count,
              unresolved_count:
                action === 'resolve'
                  ? Math.max(0, current.unresolved_count - 1)
                  : current.unresolved_count,
              items: current.items.map((candidate) =>
                candidate.item_id === item.item_id
                  ? {
                      ...candidate,
                      is_read: true,
                      is_resolved: action === 'resolve' ? true : candidate.is_resolved
                    }
                  : candidate
              ),
              /* The strip reads this, so acknowledging a row has to move the
                 SAME number the card moved. `total` is untouched: the item is
                 still in the feed, it has only been read. */
              severity_totals: wasUnread
                ? current.severity_totals.map((row) =>
                    row.severity === item.severity && row.unread > 0
                      ? { ...row, unread: row.unread - 1 }
                      : row
                  )
                : current.severity_totals
            }
          : current
      );
      setUnread((current) => {
        if (!current) return current;
        return {
          ...current,
          unread_count: wasUnread ? Math.max(0, current.unread_count - 1) : current.unread_count,
          unresolved_alert_count:
            action === 'resolve'
              ? Math.max(0, current.unresolved_alert_count - 1)
              : current.unresolved_alert_count
        };
      });
      setAlertActionAnnouncement(action === 'resolve' ? copy.resolvedAlert : copy.acknowledged);
      // The shell's Inbox badge and bell count the same unread census.
      shellUnread.refresh();
    } catch {
      setAlertActionError(item.item_id);
    } finally {
      setBusyAlertAction(null);
    }
  }

  useEffect(() => {
    let active = true;
    const generation = ++feedGeneration.current;
    ++planJobsGeneration.current;
    planJobsInFlight.current = false;
    loadMoreInFlight.current = false;
    async function load() {
      try {
        if (session.role !== 'doctor') return active && setState('forbidden');
        // The severity filter travels in the URL so refresh, Back and a copied
        // link open the same view (board final round, defect 15).
        if (typeof window !== 'undefined') {
          const fromUrl = new URLSearchParams(window.location.search).get('severity');
          if (fromUrl && /^[a-z_]+$/.test(fromUrl)) {
            severityFilterRef.current = fromUrl;
            setSeverityFilter(fromUrl);
          }
        }

        const [summaryResponse, unreadResponse, feedResponse, jobsResponse] = await Promise.all([
          apiFetch('/inbox/summary'),
          apiFetch('/inbox/unread-count'),
          apiFetch(feedPath(1, severityFilterRef.current)),
          apiFetch(planJobsPath(null))
        ]);
        const responses = [summaryResponse, unreadResponse, feedResponse];
        if (responses.some((response) => response.status === 401))
          return active && setState('signed-out');
        if (responses.some((response) => response.status === 403))
          return active && setState('forbidden');
        if (responses.some((response) => !response.ok)) throw new Error('inbox');

        // Narrowed here, at the parse, rather than cast and dereferenced during
        // render: a shape mismatch must land in the catch below and show this
        // gate's own "unavailable" panel, not blank the whole route.
        const nextFeed = await readFeed(feedResponse);
        const summaryBody = await readObject<Record<string, unknown>>(
          summaryResponse,
          'inbox summary'
        );
        const scope = expectObject<{ role: string; clinic_id: number }>(
          summaryBody.scope ?? { role: session.role, clinic_id: 0 },
          'inbox summary scope'
        );
        const nextSummary: Summary = {
          alerts: countFrom(summaryBody.alerts),
          notifications: countFrom(summaryBody.notifications),
          total: countFrom(summaryBody.total),
          scope
        };
        const unreadBody = await readObject<Record<string, unknown>>(
          unreadResponse,
          'inbox unread count'
        );
        const nextUnread: Unread = {
          unread_count: countFrom(unreadBody.unread_count),
          unresolved_alert_count: countFrom(unreadBody.unresolved_alert_count)
        };
        let nextPlanJobsPage: PlanJobsPage | null = null;
        if (jobsResponse.ok) {
          try {
            nextPlanJobsPage = await readPlanJobsPage(jobsResponse);
          } catch {
            nextPlanJobsPage = null;
          }
        }
        if (active && generation === feedGeneration.current) {
          setSummary(nextSummary);
          setUnread(nextUnread);
          setFeed(nextFeed);
          if (nextPlanJobsPage) {
            setPlanJobsPage(nextPlanJobsPage);
            setPlanJobsPageIndex(0);
            setPlanJobsCursors(
              nextPlanJobsPage.hasNext && nextPlanJobsPage.nextCursor
                ? [null, nextPlanJobsPage.nextCursor]
                : [null]
            );
            setPlanJobsState('ready');
          } else {
            setPlanJobsState('error');
          }
          setState(
            nextFeed.items.length ||
            (nextPlanJobsPage?.items.length ?? 0) ||
            nextPlanJobsPage === null
              ? 'ready'
              : 'empty'
          );
        }
      } catch {
        if (active) setState('error');
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [feedPath, lang, planJobsPath, session.role]);

  // The loading view has the shape of the result (the feed beside its triage
  // rail), so the page does not jump from one small block to the full view.
  if (state === 'loading') return <InboxSkeleton label={copy.eyebrow} />;
  if (state === 'signed-out') return <SignedOutState heading={copy.signedOutTitle} description={copy.signedOutBody} />;
  if (state === 'forbidden')
    return <ForbiddenState description={t('inboxForbiddenBody', 'Your current role cannot open doctor alert and notification feeds.')} />;
  if (state === 'error' || !feed || !summary || !unread)
    return (
      <ErrorState
        title={t('inboxErrorTitle', 'We could not load your clinical inbox.')}
        description={t('auditErrorBody', 'No cached or substitute data was used. Try again when the clinical service is available.')}
        onRetry={() => window.location.reload()}
      />
    );

  /* The severity index of the list, from the response that produced the list.
     It is NOT `unread.by_severity` — that counts a different population, and
     labelling this control with it is defect 11. */
  const severityPairs = feed.severity_totals;
  const censusTotal = severityPairs.reduce((sum, row) => sum + row.total, 0);

  /* THE TRIAGE RAIL. The three counters (`data-inbox-counter` is the hook the
     alert-lifecycle and live specs read them by: matching, unread, unresolved)
     and the feed's own severity census drawn as one bar. Every number here is
     a server number; none is derived beyond the bar's proportions. */
  const summaryCard = (
    <WbCard aria-labelledby="inbox-triage-title" className="order-1" data-inbox-counters="">
      <WbHeader title={ic.triageTitle} titleId="inbox-triage-title" />
      <div className="grid md:max-xl:grid-cols-2 md:max-xl:divide-x md:max-xl:divide-line">
      <dl className={cn('m-0 grid content-start divide-y divide-line', feed.total > 0 && 'xl:border-b xl:border-line')}>
        {(
          [
            ['matching', copy.total, feed.total, false],
            ['unread', copy.unread, unread.unread_count, false],
            ['unresolved', copy.unresolved, unread.unresolved_alert_count, unread.unresolved_alert_count > 0]
          ] as const
        ).map(([key, label, value, alarm]) => (
          <div className="flex min-h-14 min-w-0 items-center justify-between gap-4 px-panel py-2" key={key}>
            <dt className="min-w-0 text-paragraph-sm break-normal hyphens-none text-muted-foreground">{label}</dt>
            <dd className="m-0 shrink-0">
              <strong className={cn('tabular text-title-h5 font-medium', alarm ? 'text-danger' : 'text-foreground')} data-inbox-counter={key}>
                {value}
              </strong>
            </dd>
          </div>
        ))}
      </dl>
      {/* On a phone the chips above the feed state the same census, so the
          breakdown is left to wider screens. Nothing is said for an empty feed. */}
      {feed.total > 0 ? (
      <div className="grid gap-3 p-panel max-md:hidden">
        <h3 className="text-label-sm text-foreground">{ic.bySeverity}</h3>
        {severityPairs.length && censusTotal > 0 ? (
          <>
            <div aria-hidden="true" className="flex h-2 gap-0.5 overflow-hidden rounded-full bg-weak">
              {severityPairs.map((row) =>
                row.total > 0 ? (
                  <span className={cn('h-full min-w-1', SEVERITY_FILL[severityKey(row.severity)])} key={row.severity} style={{ flexGrow: row.total }} />
                ) : null
              )}
            </div>
            <ul className="m-0 grid list-none gap-0.5 p-0">
              {severityPairs.map((row) => (
                <li className="flex min-h-8 items-center gap-2.5 text-paragraph-sm" key={row.severity}>
                  <span aria-hidden="true" className={cn('size-2 shrink-0 rounded-full', SEVERITY_FILL[severityKey(row.severity)])} />
                  <span className="min-w-0 flex-1 truncate text-foreground">{severityLabel(row.severity, t)}</span>
                  {row.unread > 0 ? (
                    <span className="tabular text-paragraph-xs text-primary">
                      {row.unread} {copy.unreadShort}
                    </span>
                  ) : null}
                  <span className="tabular w-8 text-right text-label-sm text-foreground">{row.total}</span>
                </li>
              ))}
            </ul>
          </>
        ) : (
          <p className="m-0 text-paragraph-xs text-muted-foreground">{ic.noCensus}</p>
        )}
      </div>
      ) : null}
      </div>
    </WbCard>
  );

  const feedHeader = <WbHeader description={copy.body} meta={feed.total} title={copy.title} titleId="inbox-feed-title" />;

  /* THE SEVERITY FILTER. One 40px chip per severity the feed reported, in the
     server's order, each stating the count its own request returns (and the
     unread share when the server reported one). One line that scrolls
     sideways when it runs out of room; a label never breaks inside a word.
     `data-severity-filter` / `data-severity` are the hooks the severity specs
     read. */
  const severityFilterBar = severityPairs.length ? (
    <div className="grid gap-2 border-b border-line px-panel py-3">
      <div aria-label={copy.severity} className="-mx-1 flex gap-2 overflow-x-auto px-1 py-0.5 [scrollbar-width:none] [mask-image:linear-gradient(to_right,black_calc(100%-1.5rem),transparent)]" data-severity-filter="" role="group">
        <Button
          aria-pressed={severityFilter === null}
          className={CHIP}
          disabled={feedBusy}
          onClick={() => void selectSeverity(null)}
          size="sm"
          variant="secondary"
        >
          {t('patViewAll', 'All')}
        </Button>
        {severityPairs.map(({ severity, total, unread: unreadForSeverity }) => (
          <Button
            aria-pressed={severityFilter === severity}
            className={CHIP}
            data-severity={severity}
            disabled={feedBusy}
            key={severity}
            onClick={() => {
              // Re-selecting the active severity clears it, so the control
              // that filtered can also unfilter.
              void selectSeverity(severityFilter === severity ? null : severity);
            }}
            size="sm"
            variant="secondary"
          >
            <span aria-hidden="true" className={cn('size-2 shrink-0 rounded-full', SEVERITY_FILL[severityKey(severity)])} />
            {severityLabel(severity, t)}
            <span className="tabular text-soft-foreground"> · {total}</span>
            {unreadForSeverity > 0 ? (
              <span className="tabular text-primary">
                {' '}· {unreadForSeverity} {copy.unreadShort}
              </span>
            ) : null}
          </Button>
        ))}
      </div>
      <p className="m-0 text-paragraph-xs text-muted-foreground" role="note">{copy.severityHint}</p>
    </div>
  ) : null;

  /* THE FEED. Alerts and notifications lead: a critical alert is never read
     below a page of routine plan-review rows (clinical IA, mandate §6). A row
     is triage-shaped: severity on its edge and as its icon, what and when,
     the handling word, and the row's own actions at its end. `data-alert-row`
     (with `data-severity`), `data-alert-kind` and `data-alert-handling` are
     the hooks the severity and alert-lifecycle specs read. */
  const feedList = (
    <ul className="m-0 grid list-none divide-y divide-line p-0" aria-busy={feedBusy || undefined}>
      {feed.items.map((item) => {
        const busyForItem = busyAlertAction?.itemId === item.item_id;
        const linkedJob =
          item.reference_type === 'plan_job' && typeof item.template_params?.job_id === 'string'
            ? item.template_params.job_id
            : null;
        // A RehabPlan reference opens its patient's chart, where the plan lives:
        // the composer's ?plan_id= screen was the readiness review, removed with
        // the clearance section (owner decision 2026-10-01).
        const planPatient = item.reference_type === 'rehab_plan' && typeof item.patient_id === 'number' ? item.patient_id : null;
        // Patient-scoped notifications — adherence summaries, missed vitals,
        // missed doses — already carry the patient they are about, either as
        // reference_id or in template_params.patient_id. The compound
        // reference_type for missed doses ("patient_doses_missed_slot:08:00")
        // is matched by prefix, so a new slot never silently stops linking.
        const patientRef =
          typeof item.template_params?.patient_id === 'number'
            ? item.template_params.patient_id
            : item.reference_type === 'patient' ||
                item.reference_type?.startsWith('patient_doses_missed') ||
                item.reference_type?.startsWith('patient_exercises_missed')
              ? item.reference_id
              : null;
        // The patient is named on every card (Astra F-5: four identical "Plan generation
        // stopped" cards); a job link does not replace the patient link.
        const linkedPatient = planPatient ?? patientRef ?? (typeof item.patient_id === 'number' ? item.patient_id : null);
        const severity = String(item.severity ?? '').toLowerCase();
        const when = item.created_at ? formatDateTime(lang, item.created_at, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '';
        const title = clinicianFacingInboxText(item.title, lang);
        const unreadRow = !item.is_read && !item.is_resolved;
        return (
          <li className="min-w-0" data-alert-item="" key={item.item_id}>
            <article
              aria-busy={busyForItem}
              className={cn(
                'relative grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-2 py-4 pr-panel pl-panel transition-colors duration-200 hover:bg-surface-2 sm:grid-cols-[auto_minmax(0,1fr)_auto]',
                'before:absolute before:inset-y-0 before:left-0 before:w-[3px]',
                item.is_resolved ? 'before:bg-transparent' : SEVERITY_EDGE[severityKey(severity)]
              )}
              data-alert-row=""
              data-severity={severity}
            >
              <span className="row-span-3 pt-0.5 sm:row-span-2">
                <SeverityIcon severity={severity} />
              </span>
              <div className="grid min-w-0 gap-1">
                <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 text-paragraph-xs text-muted-foreground">
                  <p className="m-0 leading-[1.2]" data-alert-kind="">
                    {vocabularyLabel(item.source, INBOX_SOURCE_VOCAB, INBOX_SOURCE_UNKNOWN, t)} |{' '}
                    {severityLabel(item.severity, t)} |{' '}
                    {vocabularyLabel(item.category, INBOX_CATEGORY_VOCAB, INBOX_CATEGORY_UNKNOWN, t)}
                  </p>
                  {when && item.created_at ? (
                    <time className="tabular text-soft-foreground" dateTime={item.created_at}>
                      {when}
                    </time>
                  ) : null}
                </div>
                <h3 className={cn('flex min-w-0 items-baseline gap-2 text-label-sm', item.is_resolved ? 'text-muted-foreground' : 'text-foreground')}>
                  {unreadRow ? <span aria-hidden="true" className="size-2 shrink-0 self-center rounded-full bg-brand-solid" /> : null}
                  <span className={cn('min-w-0', unreadRow && 'font-semibold')}>{title}</span>
                </h3>
                <p className="m-0 line-clamp-2 max-w-[72ch] text-paragraph-sm text-muted-foreground">{item.body ? clinicianFacingInboxText(item.body, lang) : copy.noBody}</p>
              </div>
              {/* One vocabulary, one register, from the two facts the server
                  sends about this row — see INBOX_HANDLING_VOCAB. */}
              <Badge className="col-start-2 justify-self-start rounded-[6px] sm:col-start-3 sm:row-start-1 sm:justify-self-end" data-alert-handling="" dot tone={item.is_resolved ? 'success' : item.is_read ? 'neutral' : 'brand'}>
                {inboxHandlingLabel(item, t)}
              </Badge>
              {linkedJob || linkedPatient || item.source === 'alert' ? (
                <div className="col-start-2 flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 sm:col-span-2">
                  <div className="-ml-3 flex min-w-0 flex-wrap gap-x-1">
                    {linkedJob ? (
                      <LinkButton className="text-primary hover:text-primary" href={`/dashboard/composer?job_id=${encodeURIComponent(linkedJob)}`} size="sm" variant="ghost">
                        <ClipboardCheck aria-hidden="true" className="size-4" />
                        {copy.review}
                      </LinkButton>
                    ) : null}
                    {linkedPatient ? (
                      <>
                        <LinkButton className="text-primary hover:text-primary" href={`/dashboard/patient-chart?patient_id=${encodeURIComponent(linkedPatient)}`} size="sm" variant="ghost">
                          <UserRound aria-hidden="true" className="size-4" />
                          {t('inboxOpenPatient', 'Open patient')}
                          <span className="tabular-nums" data-inbox-patient-id={linkedPatient}>{linkedPatient}</span>
                        </LinkButton>
                        <Tooltip content={t('convoMessagePatient', 'Message patient')}>
                          <LinkButton
                            aria-label={t('convoMessagePatient', 'Message patient')}
                            className="size-10 px-0"
                            href={`/dashboard/inbox?patient_id=${encodeURIComponent(linkedPatient)}`}
                            size="sm"
                            variant="ghost"
                          >
                            <MessagesSquare aria-hidden="true" className="size-4" />
                          </LinkButton>
                        </Tooltip>
                      </>
                    ) : null}
                  </div>
                  {item.source === 'alert' ? (
                    <div aria-label={title} className="flex flex-wrap items-center gap-2" role="group">
                      <Button
                        disabled={busyAlertAction !== null || session.readOnly || item.is_read || item.is_resolved}
                        onClick={() => void changeAlert(item, 'acknowledge')}
                        size="sm"
                        variant={item.is_read || item.is_resolved ? 'secondary' : 'lighter'}
                      >
                        <Check aria-hidden="true" className="size-4" />
                        {busyForItem && busyAlertAction?.action === 'acknowledge'
                          ? copy.acknowledging
                          : item.is_read || item.is_resolved
                            ? copy.acknowledged
                            : copy.acknowledge}
                      </Button>
                      <Button
                        disabled={busyAlertAction !== null || session.readOnly || item.is_resolved}
                        onClick={() => setConfirmResolve(item)}
                        size="sm"
                        variant="secondary"
                      >
                        <CheckCheck aria-hidden="true" className="size-4" />
                        {busyForItem && busyAlertAction?.action === 'resolve'
                          ? copy.resolving
                          : item.is_resolved
                            ? copy.resolvedAlert
                            : copy.resolve}
                      </Button>
                    </div>
                  ) : null}
                </div>
              ) : null}
              {item.source === 'alert' && (session.readOnly || alertActionError === item.item_id) ? (
                <div className="col-start-2 grid gap-2 sm:col-span-2">
                  {session.readOnly ? <p className="m-0 text-paragraph-xs text-muted-foreground">{copy.readOnlyAction}</p> : null}
                  {alertActionError === item.item_id ? (
                    <Alert role="alert" size="xsmall" status="error">
                      {copy.actionFailed}
                    </Alert>
                  ) : null}
                </div>
              ) : null}
            </article>
          </li>
        );
      })}
    </ul>
  );

  const feedCard = (
    <WbCard aria-labelledby="inbox-feed-title">
      {feedHeader}
      {state === 'empty' ? (
        <WbBody flush>
          <EmptyState
            icon={<BellRing />}
            size="inline"
            title={t('inboxEmptyTitle', 'No inbox items right now.')}
            description={t('inboxHintSystem', 'No system notifications yet.')}
          />
        </WbBody>
      ) : (
        <>
          {severityFilterBar}
          <WbBody flush>{feedList}</WbBody>
          <WbFooter className="justify-between">
            <p className="m-0 text-paragraph-xs text-muted-foreground" aria-live="polite" role="status">
              {fill(t('inboxShowingOfCount', 'Showing {shown} of {total}.'), {
                shown: feed.items.length,
                total: feed.total
              })}
            </p>
            {feed.has_more || loadMoreError ? (
              <Button disabled={feedBusy} onClick={() => void loadMore()} size="sm" variant="secondary">
                {feedBusy
                  ? copy.loadingMore
                  : fill(t('inboxShowMore', 'Show {count} more'), {
                      count: Math.min(feed.limit, Math.max(0, feed.total - feed.items.length))
                    })}
              </Button>
            ) : null}
            {loadMoreError ? (
              <Alert className="basis-full" role="alert" size="xsmall" status="error">
                {copy.loadMoreFailed}
              </Alert>
            ) : null}
          </WbFooter>
        </>
      )}
    </WbCard>
  );

  /* Plans awaiting physician review: a table — one row per plan, the facts
     a physician scans in fixed columns, the action last; it stacks into cards
     under 768px. Cursor-paged; a page change moves focus to the heading
     (doctor-inbox-pagination.spec.ts). */
  const planCard = (
    <WbCard aria-labelledby="plan-review-queue">
      <div className="flex min-h-14 shrink-0 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-panel py-3" data-wb-header="">
        <h2 className="min-w-0 flex-1 text-foreground outline-none" id="plan-review-queue" ref={planJobsHeadingRef} tabIndex={-1}>
          {copy.reviewQueue}
        </h2>
        {planJobsPage.total ? <Badge className="tabular">{planJobsPage.total}</Badge> : null}
      </div>
      <p className="sr-only" aria-live="polite" role="status">{planJobsAnnouncement}</p>
      <WbBody flush={planJobsState !== 'error' || planJobsPage.items.length > 0}>
        {planJobsPage.items.length ? (
          <div aria-busy={planJobsState === 'loading'}>
            <Table stack caption={copy.reviewQueue}>
              <thead>
                <tr>
                  <Th className={WB_TH}>{copy.patient}</Th>
                  <Th className={WB_TH}>{t('inboxColGenerated', 'Generated')}</Th>
                  <Th className={cn(WB_TH, 'min-w-[10rem]')}>{t('inboxColVerdict', 'Verdict')}</Th>
                  <Th className={WB_TH}>{t('inboxColQueue', 'Queue')}</Th>
                  <Th className={WB_TH}><span className="sr-only">{t('inboxColAction', 'Action')}</span></Th>
                </tr>
              </thead>
              <tbody>
                {planJobsPage.items.map((job, index) => (
                  <Tr key={job.job_id}>
                    <Td data-lead="true"><strong className="text-label-sm whitespace-nowrap">{copy.patient} {job.patient_id}</strong></Td>
                    <Td className="tabular text-paragraph-sm whitespace-nowrap text-muted-foreground" data-label={t('inboxColGenerated', 'Generated')}>{formatJobDate(job.created_at, lang)}</Td>
                    <Td className="text-paragraph-sm" data-job-outcome={job.outcome ?? undefined} data-label={t('inboxColVerdict', 'Verdict')}>{jobLifecycleKey(job) !== `planLifecycle_${job.status}` ? t(jobLifecycleKey(job)) : describeJob(job.verdict, job.escalation_level) || t('mdtNotRecorded', 'Not recorded')}</Td>
                    <Td data-label={t('inboxColQueue', 'Queue')} className="tabular text-paragraph-sm text-muted-foreground">
                      {fill(copy.queuePosition, {
                        current: planJobsPageIndex * planJobsPage.limit + index + 1,
                        total: planJobsPage.total
                      })}
                    </Td>
                    <Td align="end">
                      <LinkButton
                        aria-label={`${copy.review}: ${copy.patient} ${job.patient_id ?? '—'}`}
                        className="-mr-3 text-primary hover:text-primary"
                        href={`/dashboard/composer?job_id=${encodeURIComponent(job.job_id)}`}
                        size="sm"
                        variant="ghost"
                      >
                        {copy.review}
                        <ChevronRight aria-hidden="true" className="size-4" />
                      </LinkButton>
                    </Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </div>
        ) : planJobsState === 'ready' ? (
          <EmptyState icon={<ClipboardCheck />} size="inline" title={copy.emptyPlans} />
        ) : null}
        {planJobsState === 'error' ? (
          <div className={planJobsPage.items.length ? 'border-t border-line p-panel' : undefined}>
            <Alert
              role="alert"
              status="error"
              action={
                <Button
                  onClick={() => {
                    const target = planJobsRetryTarget.current;
                    void loadPlanJobs(target.index, target.cursor);
                  }}
                  size="sm"
                  variant="secondary"
                >
                  {copy.jobsRetry}
                </Button>
              }
            >
              {copy.jobsError}
            </Alert>
          </div>
        ) : null}
      </WbBody>
      {planJobsPage.items.length && (planJobsPageIndex > 0 || planJobsPage.hasNext || planJobsState === 'loading') ? (
        <WbFooter className="justify-between">
          <nav className="flex w-full flex-wrap items-center justify-between gap-3" aria-label={copy.reviewQueue}>
            <p className="m-0 text-paragraph-xs text-muted-foreground">
              {fill(copy.jobsShowing, {
                first: planJobsPageIndex * planJobsPage.limit + 1,
                last: Math.min(planJobsPage.total, planJobsPageIndex * planJobsPage.limit + planJobsPage.items.length),
                total: planJobsPage.total
              })}
            </p>
            {planJobsState === 'loading' ? (
              <p className="m-0 text-paragraph-xs text-muted-foreground" role="status" aria-busy="true">{copy.jobsLoading}</p>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
              <Button
                disabled={planJobsState === 'loading' || planJobsPageIndex === 0}
                onClick={() => {
                  const targetIndex = planJobsPageIndex - 1;
                  void loadPlanJobs(targetIndex, planJobsCursors[targetIndex] ?? null);
                }}
                size="sm"
                variant="secondary"
              >
                <ChevronLeft aria-hidden="true" className="size-4" />
                {copy.jobsPrevious}
              </Button>
              <Button
                disabled={planJobsState === 'loading' || !planJobsPage.hasNext}
                onClick={() => {
                  if (!planJobsPage.nextCursor) return;
                  void loadPlanJobs(planJobsPageIndex + 1, planJobsPage.nextCursor);
                }}
                size="sm"
                variant="secondary"
              >
                {copy.jobsNext}
                <ChevronRight aria-hidden="true" className="size-4" />
              </Button>
            </div>
          </nav>
        </WbFooter>
      ) : null}
    </WbCard>
  );

  /* The layout: the feed and the plan queue in the main column, the triage
     rail beside it from xl. Below xl one column in reading order — the triage
     summary, the feed, then the plan queue (the rail's wrapper dissolves so
     its card takes its own place). */
  return (
    <div className="flex min-w-0 flex-col gap-section xl:grid xl:grid-cols-[minmax(0,1fr)_minmax(19rem,21rem)] xl:items-start">
      {alertActionAnnouncement ? (
        <Alert className="order-0 xl:col-span-2" status="success" role="status" aria-live="polite">
          {alertActionAnnouncement}
        </Alert>
      ) : null}
      <div className="order-2 flex min-w-0 flex-col gap-section xl:order-none">
        {feedCard}
        {planCard}
      </div>
      <div className="contents xl:sticky xl:top-4 xl:flex xl:min-w-0 xl:flex-col xl:gap-section">
        {summaryCard}
      </div>
      <ConfirmDialog
        open={confirmResolve !== null}
        title={t('inboxConfirmResolveTitle', 'Resolve this alert?')}
        body={confirmResolve ? `${clinicianFacingInboxText(confirmResolve.title, lang)} — ${t('inboxConfirmResolveBody', 'It leaves the unresolved list for every clinician; the record keeps who resolved it and when.')}` : ''}
        confirmLabel={copy.resolve}
        onCancel={() => setConfirmResolve(null)}
        onConfirm={() => {
          const target = confirmResolve;
          setConfirmResolve(null);
          if (target) void changeAlert(target, 'resolve');
        }}
      />
    </div>
  );
}

/* A severity's colour, from the server's own value — never a re-ranking. */
type SeverityKey = 'critical' | 'high' | 'medium' | 'low' | 'normal' | 'other';
function severityKey(severity: string | null | undefined): SeverityKey {
  const value = String(severity ?? '').toLowerCase();
  if (value === 'critical' || value === 'high' || value === 'low' || value === 'normal') return value;
  if (value === 'medium' || value === 'moderate') return 'medium';
  return 'other';
}
const SEVERITY_FILL: Record<SeverityKey, string> = {
  critical: 'bg-danger',
  high: 'bg-warning',
  medium: 'bg-caution',
  low: 'bg-primary',
  normal: 'bg-soft-foreground',
  other: 'bg-line-strong'
};
const SEVERITY_EDGE: Record<SeverityKey, string> = {
  critical: 'before:bg-danger',
  high: 'before:bg-warning',
  medium: 'before:bg-caution',
  low: 'before:bg-primary',
  normal: 'before:bg-transparent',
  other: 'before:bg-transparent'
};
/** A filter chip: whole words only, and the pressed one reads as chosen. */
const CHIP =
  'shrink-0 gap-2 whitespace-nowrap hyphens-none aria-pressed:bg-primary-soft aria-pressed:text-primary-soft-foreground aria-pressed:shadow-none aria-pressed:ring-primary/40';

/** The severity a row carries, as its 16px icon: the server's own value, never a re-ranking. */
function SeverityIcon({ severity }: { severity: string | null | undefined }) {
  const value = severityKey(severity);
  if (value === 'critical') return <AlertOctagon aria-hidden="true" className="size-4 shrink-0 text-danger" />;
  if (value === 'high') return <AlertTriangle aria-hidden="true" className="size-4 shrink-0 text-warning" />;
  if (value === 'medium') return <AlertCircle aria-hidden="true" className="size-4 shrink-0 text-caution" />;
  if (value === 'low') return <Info aria-hidden="true" className="size-4 shrink-0 text-primary" />;
  return <Bell aria-hidden="true" className="size-4 shrink-0 text-soft-foreground" />;
}

/** Loading, in the shape of the view it becomes: the feed beside its triage rail. */
function InboxSkeleton({ label }: { label: string }) {
  const bone = 'uz-shimmer rounded-sm bg-weak';
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section xl:grid-cols-[minmax(0,1fr)_minmax(19rem,21rem)] xl:items-start" role="status">
      <span className="sr-only">{label}</span>
      <WbCard aria-hidden="true" as="div" className="xl:col-start-2 xl:row-start-1">
        <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
          <span className={cn(bone, 'h-4 w-40')} />
        </div>
        <div className="grid divide-y divide-line">
          {[0, 1, 2].map((cell) => (
            <span className="flex min-h-14 items-center justify-between px-panel" key={cell}>
              <span className={cn(bone, 'h-3 w-28')} />
              <span className={cn(bone, 'h-5 w-8')} />
            </span>
          ))}
        </div>
      </WbCard>
      <WbCard aria-hidden="true" as="div" className="xl:col-start-1 xl:row-start-1">
        <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
          <span className={cn(bone, 'h-4 w-64 max-w-full')} />
        </div>
        <div className="flex gap-2 border-b border-line px-panel py-3">
          {['w-16', 'w-28', 'w-24', 'w-28'].map((width, index) => (
            <span className={cn(bone, 'h-10 rounded-[10px]', width)} key={index} />
          ))}
        </div>
        <WbRowsSkeleton label={label} rows={5} />
      </WbCard>
    </div>
  );
}
