'use client';

import { useSearchParams } from 'next/navigation';
import { FormEvent, type SetStateAction, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { apiFetch } from '@/lib/api';
import { GENERATION_ADMISSION_TIMEOUT_MS, RECEIPT_RECOVERY_DELAYS_MS, awaitReceipt } from '@/lib/generation-receipt';
import { patientHistoryPath, readPatientHistory } from '@/lib/patient-plan-history';
import { documentFields } from '@/lib/attached-documents';
import { caseHistoryWordCount } from '@/lib/case-history';

import Link from 'next/link';
import { ComposerAttachments, ComposerAttachmentsPlaceholder } from '@/components/uz/composer-attachments';
import { ComposerPatientPicker } from '@/components/uz/composer-patient-picker';
import { Avatar, Button, LinkButton } from '@/components/uz/primitives';
import { Label, Select } from '@/components/uz/ui/field';
import { Alert, type AlertStatus } from '@/components/uz/ui/alert';
import { EmptyState, LoadingState } from '@/components/uz/states';
import { Divider, FancyButton, ProgressCircle, RiIcon, SectionRow, StatusBadge, Tag } from '@/components/uz/align';
import { ComposerShell } from '@/components/uz/composer-shell';
import { composerCopy } from '@/lib/composer-copy';
import { cn } from '@/lib/utils';
import { ComposerRegisterPatient } from '@/components/uz/composer-register-patient';
import { readDraft, writeDraft, type IntakeDraft } from '@/components/uz/intake-draft';
import { draftScope } from '@/lib/clinical-drafts';
import { readSubmittedCase, recoveryDisposition, saveRecoveryBackup, readRecoveryBackup, type SubmittedCase, type RecoverySnapshot } from '@/components/uz/submitted-case';
import { IntakeLoadFailure } from '@/components/uz/intake-load-failure';
import {
  composeRecordBlock,
  fetchPatientRecord,
  summariseRecord,
  type RecordState
} from '@/components/uz/intake-patient-record';
import { IntakeRecordSummary } from '@/components/uz/intake-record-summary';
import { codeText, fill, useLanguage } from '@/lib/i18n';
import { formatDateTime, formatNumber } from '@/lib/i18n/datetime';
import { readRefusal, refusalText, type LabelLine, type Refusal } from '@/lib/refusal';
import { useSession } from '@/components/uz/session';
import { resolveOutcome } from '@/components/uz/progression-outcome';
import { completeGenerationIntent, generationIntentKey } from '@/components/uz/generation-intent';
import { HeldDetail } from '@/components/uz/plan-generation-progress';
import { readEnqueued, readJobRecord, type JobRecord, type JobEnqueued } from '@/lib/job-contract';
import { counted, counter } from '@/lib/i18n/counted';

/* useLayoutEffect in the browser; the static export also renders on the server,
   where a layout effect has nothing to measure. */
const useIsomorphicLayoutEffect = typeof window === 'undefined' ? useEffect : useLayoutEffect;

/* The four plan languages, named in the doctor's language, so "automatic" can
   say which one it means rather than leaving the doctor to find out from the
   plan. Not the autonym: an <option> cannot mark part of its text with lang. */
const PLAN_LANGUAGE_NAMES: Record<string, readonly [string, string]> = {
  uz: ['planLangUz', 'Uzbek (Latin)'],
  'uz-latn': ['planLangUz', 'Uzbek (Latin)'],
  'uz-cyrl': ['planLangUzCyrl', 'Uzbek (Cyrillic)'],
  ru: ['planLangRu', 'Russian'],
  en: ['planLangEn', 'English'],
};

function planLanguageName(t: (key: string, fallback: string) => string, code: string): string {
  const name = PLAN_LANGUAGE_NAMES[code.toLowerCase()];
  return name ? t(name[0], name[1]) : fill(t('codeUnrecognised', 'Unrecognised value ({code})'), { code });
}

type Patient = {
  patient_id: number;
  name?: string | null;
  diagnosis?: string | null;
  assigned_at?: string | null;
  /* THE LANGUAGE "AUTOMATIC" WILL RESOLVE TO. The selector below defaults to
     automatic, which sends no `output_language`, and the server then resolves
     from the patient's own record. Production job 28bcc48c recorded
     `requested: null, source: "patient", resolved: "uz"`: a doctor wrote a case
     in Uzbek Cyrillic and received a plan in Uzbek Latin, and the screen could
     not have warned them, because this field was not on the roster at all. A
     default whose value is invisible until after a five-minute generation is
     not a default anyone can consent to. */
  primary_language?: string | null;
  gender_as_recorded?: string | null;
};
type Job = {
  job_id: string;
  patient_id?: number | null;
  status: string;
  created_at: string;
  verdict?: string | null;
  progress_step?: string | null;
  error_code?: string | null;
  /* NOT currently sent on this route. GET /plans/jobs answers with
     JobListItemDTO, which carries error_code and error_message and no
     failure_class, while GET /plans/jobs/{id} carries the class. Declared
     because the resolver takes both and the server's own value must win the
     day the list route grows one; until then planStopState derives the class
     from error_code. */
  failure_class?: string | null;
  error_message?: string | null;
};
/* The doctor's case history is 20 to 900 WORDS (owner, 2026-09-29). The backend
   enforces the same numbers at admission (domain/case_history_limits.py) and
   refuses rather than truncates, so the counter shows exactly what is enforced. */
const CASE_HISTORY_MIN_WORDS = 20;
const CASE_HISTORY_MAX_WORDS = 900;

/* 'error' means the PATIENT ROSTER did not load, and nothing else. A failed
   plan-history fetch is tracked separately and degrades the one panel it feeds,
   because a doctor whose roster loaded can still choose a patient, write a case
   and generate — taking the whole screen down for it removed a capability the
   failure had not actually removed. */
type LoadState = 'loading' | 'signed-out' | 'forbidden' | 'ready' | 'empty' | 'error';

const copyByLanguage = {
  en: {
    title: 'Create a rehabilitation plan',
    submitted: "Case submitted",
    openSubmitted: "Open the submitted job",
    reviseSubmitted: "Revise as a new case",
    body: 'Choose the patient, add the case history, and generate a plan for your review.',
    loading: 'Loading your patients and their recent plans…',
    patient: 'Patient',
    choose: 'Choose a patient',
    patientSearch: 'Search by patient name or ID',
    review: 'Open patient chart',
    history: 'Case history',
    help: 'The plan is built from this text and the documents you attach.',
    placeholder:
      'Current condition, restrictions, response to previous rehabilitation, examination findings and goals…',
    language: 'Plan language',
    automatic: 'Patient’s language',
    sex: 'Sex/gender as recorded',
    unknown: 'Not specified',
    female: 'Female',
    male: 'Male',
    generate: 'Generate rehabilitation plan',
    generating: 'Sending…',
    queued: 'Generation started',
    queuedBody:
      'You can follow its progress and review the plan when it is ready.',
    queue: 'Open review queue',
    recent: 'Previous plans for this patient',
    none: 'No plans yet for this patient.',
    job: 'Plan',
    status: 'Status',
    failureDetails: 'Review why generation stopped',
    failureUnknown: 'Generation stopped without producing a plan. Open the record for details.',
    safety: 'Before you generate',
    safetyBody:
      'A generated plan is a draft. It reaches the patient only after you approve it.',
    readiness: 'Submission readiness',
    patientChangedCleared: 'Patient changed — the case history was cleared so it cannot be submitted for the wrong patient.',
    ready: 'Ready for clinical context assessment',
    needsInput: 'Needs input',
    patientReady: 'Patient selected',
    patientMissing: 'Choose patient',
    historyReady: 'Case history entered',
    historyMissing: 'Add clinical history',
    documentsReady: 'Documents attached',
    documentsOptional: 'Optional: attach documents',
    includeTitle: 'Include if relevant',
    include: ['Diagnosis', 'Contraindications', 'Medicines', 'Assessments'],
    safetyCheck: 'Doctor review required before patient delivery',
    chars: 'characters',
    wordsOfMax: counter('en', { one: '{used} / {n} word', other: '{used} / {n} words' }),
    required: 'Add at least 20 words of case history.',
    tooManyWords: counter('en', { one: 'The case history is {n} word; the limit is 900. Shorten it before generating. It is never cut automatically.', other: 'The case history is {n} words; the limit is 900. Shorten it before generating. It is never cut automatically.' }),
    failed: 'The plan could not be requested. Nothing was saved.',
    unconfirmed:
      'We stopped waiting for a reply. That does not mean nothing was saved: the request may already have been accepted and a plan may be generating. Check the review queue before generating again.'
  },
  uz: {
    title: 'Reabilitatsiya rejasini yaratish',
    submitted: "Holat yuborildi",
    openSubmitted: "Yuborilgan holatni ochish",
    reviseSubmitted: "Yangi holat sifatida tahrirlash",
    body: 'Bemorni tanlang, kasallik tarixini kiriting va koʻrib chiqishingiz uchun reja yarating.',
    loading: 'Bemorlaringiz va ularning soʻnggi rejalari yuklanmoqda…',
    patient: 'Bemor',
    choose: 'Bemorni tanlang',
    patientSearch: 'Bemor ismi yoki ID boʻyicha qidiring',
    review: 'Bemor kartasini ochish',
    history: 'Kasallik tarixi',
    help: 'Reja shu matn va siz biriktirgan hujjatlar asosida tuziladi.',
    placeholder:
      'Hozirgi holat, cheklovlar, oldingi reabilitatsiyaga javob, koʻrik natijalari va maqsadlar…',
    language: 'Reja tili',
    automatic: 'Bemor tili',
    sex: 'Qayd etilgan jinsi',
    unknown: 'Koʻrsatilmagan',
    female: 'Ayol',
    male: 'Erkak',
    generate: 'Reabilitatsiya rejasini yaratish',
    generating: 'Yuborilmoqda…',
    queued: 'Yaratish boshlandi',
    queuedBody:
      'Jarayonni kuzatib borishingiz va tayyor boʻlganda rejani koʻrib chiqishingiz mumkin.',
    queue: 'Koʻrib chiqish navbatini ochish',
    recent: 'Bu bemorning oldingi rejalari',
    none: 'Bu bemor uchun hali reja yoʻq.',
    job: 'Reja',
    status: 'Holat',
    failureDetails: 'Yaratish nega toʻxtaganini koʻrish',
    failureUnknown: 'Yaratish reja hosil qilmasdan toʻxtadi. Tafsilotlar uchun yozuvni oching.',
    safety: 'Yaratishdan oldin',
    safetyBody:
      'Yaratilgan reja — qoralama. U siz tasdiqlagandan keyingina bemorga yetib boradi.',
    readiness: 'Yuborishga tayyorgarlik',
    patientChangedCleared: 'Bemor almashtirildi — kasallik tarixi notoʻgʻri bemorga yuborilmasligi uchun tozalandi.',
    ready: 'Klinik kontekstni baholashga tayyor',
    needsInput: 'Maʼlumot kerak',
    patientReady: 'Bemor tanlandi',
    patientMissing: 'Bemorni tanlang',
    historyReady: 'Kasallik tarixi kiritildi',
    historyMissing: 'Klinik tarixni kiriting',
    documentsReady: 'Hujjatlar biriktirildi',
    documentsOptional: 'Ixtiyoriy: hujjat biriktiring',
    includeTitle: 'Kerak boʻlsa kiriting',
    include: ['Tashxis', 'Qarshi koʻrsatmalar', 'Dorilar', 'Baholashlar'],
    safetyCheck: 'Bemorga yuborishdan oldin shifokor koʻrigi shart',
    chars: 'belgi',
    wordsOfMax: counter('uz', { one: '{used} / {n} soʻz', other: '{used} / {n} soʻz' }),
    required: 'Kasallik tarixiga kamida 20 ta soʻz yozing.',
    tooManyWords: counter('uz', { one: 'Kasallik tarixi {n} soʻzdan iborat; chegara 900 soʻz. Yaratishdan oldin qisqartiring. Matn hech qachon avtomatik qisqartirilmaydi.', other: 'Kasallik tarixi {n} soʻzdan iborat; chegara 900 soʻz. Yaratishdan oldin qisqartiring. Matn hech qachon avtomatik qisqartirilmaydi.' }),
    failed: 'Rejani soʻrab boʻlmadi. Hech narsa saqlanmadi.',
    unconfirmed:
      'Javobni kutishni toʻxtatdik. Bu hech narsa saqlanmadi degani emas: soʻrov allaqachon qabul qilingan va reja yaratilayotgan boʻlishi mumkin. Qaytadan yaratishdan oldin koʻrib chiqish navbatini tekshiring.'
  },
  ru: {
    title: 'Создать план реабилитации',
    submitted: "Случай отправлен",
    openSubmitted: "Открыть отправленный случай",
    reviseSubmitted: "Редактировать как новый случай",
    body: 'Выберите пациента, добавьте историю болезни и создайте план для вашей проверки.',
    loading: 'Загружаем ваших пациентов и их последние планы…',
    patient: 'Пациент',
    choose: 'Выберите пациента',
    patientSearch: 'Поиск по имени пациента или ID',
    review: 'Открыть карту пациента',
    history: 'История болезни',
    help: 'План строится по этому тексту и приложенным документам.',
    placeholder:
      'Текущее состояние, ограничения, ответ на предыдущую реабилитацию, данные осмотра и цели…',
    language: 'Язык плана',
    automatic: 'Язык пациента',
    sex: 'Пол по записи',
    unknown: 'Не указан',
    female: 'Женский',
    male: 'Мужской',
    generate: 'Создать план реабилитации',
    generating: 'Отправка…',
    queued: 'Создание началось',
    queuedBody:
      'Вы можете следить за ходом и проверить план, когда он будет готов.',
    queue: 'Открыть очередь проверки',
    recent: 'Предыдущие планы этого пациента',
    none: 'У этого пациента пока нет планов.',
    job: 'План',
    status: 'Статус',
    failureDetails: 'Проверить, почему создание остановлено',
    failureUnknown: 'Создание остановлено без плана. Откройте запись для подробностей.',
    safety: 'Перед созданием',
    safetyBody:
      'Созданный план — черновик. Он попадёт к пациенту только после вашего утверждения.',
    readiness: 'Готовность к отправке',
    patientChangedCleared: 'Пациент изменён — история болезни очищена, чтобы её нельзя было отправить не тому пациенту.',
    ready: 'Готово к оценке клинического контекста',
    needsInput: 'Нужны данные',
    patientReady: 'Пациент выбран',
    patientMissing: 'Выберите пациента',
    historyReady: 'История болезни введена',
    historyMissing: 'Добавьте клинический анамнез',
    documentsReady: 'Документы прикреплены',
    documentsOptional: 'Опционально: прикрепите документы',
    includeTitle: 'Если важно, укажите',
    include: ['Диагноз', 'Противопоказания', 'Препараты', 'Оценки'],
    safetyCheck: 'Перед отправкой пациенту требуется проверка врача',
    chars: 'символов',
    wordsOfMax: counter('ru', { one: '{used} / {n} слово', few: '{used} / {n} слова', many: '{used} / {n} слов', other: '{used} / {n} слова' }),
    required: 'Добавьте в историю болезни не менее 20 слов.',
    tooManyWords: counter('ru', { one: 'Слов в истории болезни: {n}; предел — 900. Сократите её перед созданием плана. Текст никогда не обрезается автоматически.', few: 'Слов в истории болезни: {n}; предел — 900. Сократите её перед созданием плана. Текст никогда не обрезается автоматически.', many: 'Слов в истории болезни: {n}; предел — 900. Сократите её перед созданием плана. Текст никогда не обрезается автоматически.', other: 'Слов в истории болезни: {n}; предел — 900. Сократите её перед созданием плана. Текст никогда не обрезается автоматически.' }),
    failed: 'Не удалось запросить план. Ничего не сохранено.',
    unconfirmed:
      'Мы перестали ждать ответ. Это не значит, что ничего не сохранено: запрос мог быть уже принят, и план может создаваться. Проверьте очередь проверки, прежде чем создавать заново.'
  },
  'uz-Cyrl': {
    title: 'Реабилитация режасини яратиш',
    submitted: "Ҳолат юборилди",
    openSubmitted: "Юборилган ҳолатни очиш",
    reviseSubmitted: "Янги ҳолат сифатида таҳрирлаш",
    body: 'Беморни танланг, касаллик тарихини киритинг ва кўриб чиқишингиз учун режа яратинг.',
    loading: 'Беморларингиз ва уларнинг сўнгги режалари юкланмоқда…',
    patient: 'Бемор',
    choose: 'Беморни танланг',
    patientSearch: 'Бемор исми ёки ID бўйича қидиринг',
    review: 'Бемор картасини очиш',
    history: 'Касаллик тарихи',
    help: 'Режа шу матн ва сиз бириктирган ҳужжатлар асосида тузилади.',
    placeholder:
      'Ҳозирги ҳолат, чекловлар, олдинги реабилитацияга жавоб, кўрик натижалари ва мақсадлар…',
    language: 'Режа тили',
    automatic: 'Бемор тили',
    sex: 'Қайд этилган жинси',
    unknown: 'Кўрсатилмаган',
    female: 'Аёл',
    male: 'Эркак',
    generate: 'Реабилитация режасини яратиш',
    generating: 'Юборилмоқда…',
    queued: 'Яратиш бошланди',
    queuedBody:
      'Жараённи кузатиб боришингиз ва тайёр бўлганда режани кўриб чиқишингиз мумкин.',
    queue: 'Кўриб чиқиш навбатини очиш',
    recent: 'Бу беморнинг олдинги режалари',
    none: 'Бу бемор учун ҳали режа йўқ.',
    job: 'Режа',
    status: 'Ҳолат',
    failureDetails: 'Яратиш нима учун тўхтаганини кўриш',
    failureUnknown: 'Яратиш режа ҳосил қилмасдан тўхтади. Тафсилотлар учун ёзувни очинг.',
    safety: 'Яратишдан олдин',
    safetyBody:
      'Яратилган режа — қоралама. У сиз тасдиқлагандан кейингина беморга етиб боради.',
    readiness: 'Юборишга тайёргарлик',
    patientChangedCleared: 'Бемор алмаштирилди — касаллик тарихи нотўғри беморга юборилмаслиги учун тозаланди.',
    ready: 'Клиник контекстни баҳолашга тайёр',
    needsInput: 'Маълумот керак',
    patientReady: 'Бемор танланди',
    patientMissing: 'Беморни танланг',
    historyReady: 'Касаллик тарихи киритилди',
    historyMissing: 'Клиник тарихни киритинг',
    documentsReady: 'Ҳужжатлар бириктирилди',
    documentsOptional: 'Ихтиёрий: ҳужжат бириктиринг',
    includeTitle: 'Керак бўлса киритинг',
    include: ['Ташхис', 'Қарши кўрсатмалар', 'Дорилар', 'Баҳолашлар'],
    safetyCheck: 'Беморга юборишдан олдин шифокор кўриги шарт',
    chars: 'белги',
    wordsOfMax: counter('uz-Cyrl', { one: '{used} / {n} сўз', other: '{used} / {n} сўз' }),
    required: 'Касаллик тарихига камида 20 та сўз ёзинг.',
    tooManyWords: counter('uz-Cyrl', { one: 'Касаллик тарихи {n} сўздан иборат; чегара 900 сўз. Яратишдан олдин қисқартиринг. Матн ҳеч қачон автоматик қисқартирилмайди.', other: 'Касаллик тарихи {n} сўздан иборат; чегара 900 сўз. Яратишдан олдин қисқартиринг. Матн ҳеч қачон автоматик қисқартирилмайди.' }),
    failed: 'Режани сўраб бўлмади. Ҳеч нарса сақланмади.',
    unconfirmed:
      'Жавобни кутишни тўхтатдик. Бу ҳеч нарса сақланмади дегани эмас: сўров аллақачон қабул қилинган ва режа яратилаётган бўлиши мумкин. Қайтадан яратишдан олдин кўриб чиқиш навбатини текширинг.'
  }
} as const;

function patientId(value: string | null): number | null {
  const parsed = Number(value);
  return value && Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

/** Text values only; the contract allows a string or an object per item. */

/** A lost 202 is recovered by asking for the receipt of the same intent. The
    read has no generation side effect (backend routes.py:626-658). */
const NO_JOBS: Job[] = [];
const NO_DOCUMENTS: number[] = [];

async function recoverReceipt(patientId: number, intentKey: string): Promise<JobEnqueued | null> {
  try {
    const response = await apiFetch(`/plans/job-receipts/${encodeURIComponent(String(patientId))}`, { headers: { 'Idempotency-Key': intentKey } });
    return response.ok ? readEnqueued(await response.json(), 202) : null;
  } catch {
    return null;
  }
}

export function DoctorPlansGate() {
  const router = useRouter();
  const session = useSession();
  const search = useSearchParams();
  const searchString = search.toString();
  const requested = patientId(search.get('patient_id'));
  const sourceJob = search.get('source_job_id') || '';
  const recoveryScope = `${session.userId}:${session.clinicSlug}`;
  /* Whose unsent drafts this screen reads and writes (N4): never another account's. */
  const draftOwner = draftScope(session.userId, session.clinicSlug);
  const { lang, t } = useLanguage();
  const copy = copyByLanguage[lang];
  const composer = composerCopy[lang];
  const [state, setState] = useState<LoadState>('loading');
  const [patients, setPatients] = useState<Patient[]>([]);
  /* PREVIOUS PLANS PER PATIENT, as the server answers for that patient
     (lib/patient-plan-history, FE-3), kept for this screen so switching back
     to a patient does not ask again. `token` is the retry count it answers. */
  const [historyByPatient, setHistoryByPatient] = useState<Record<number, { token: number; state: 'loading' | 'ready' | 'error'; items: Job[]; total: number }>>({});
  /* THREE STATES, BECAUSE THE SPLIT BELOW CREATED A THIRD.
     While the roster and the plan history shared one Promise.all the screen
     stayed in `state === 'loading'` until both settled, so this card never
     rendered mid-flight and a boolean was enough. Now `state` reaches 'ready'
     on the roster alone while this request is still out, and a boolean makes
     the card fall through to "No plans yet for this patient." for the whole
     duration of the heavier /plans/jobs?limit=100 round-trip. That is a
     definite clinical negative stated about a record nobody has read yet: a
     doctor who deep-links from the patient chart has `selectedId` bound at
     mount, reads it, misses a prior job sitting in needs_clinician_input and
     generates a duplicate. A record that cannot be READ YET is not a record
     that is EMPTY. */
  const [rosterToken, setRosterToken] = useState(0);
  const [jobsToken, setJobsToken] = useState(0);
  const [recordToken, setRecordToken] = useState(0);
  const [selectedId, setSelectedId] = useState<number | null>(requested);
  const [patientQuery, setPatientQuery] = useState('');
  const [history, setHistoryValue] = useState('');
  const caseEditVersion = useRef(0);
  // Explicit Doctor/draft choices belong to one patient, including an empty choice.
  const [genderOverride, setGenderOverride] = useState<{ patientId: number | null; value: string } | null>(null);
  const setGender = (value: string | null) =>
    setGenderOverride(value === null ? null : { patientId: selectedId, value });
  const [language, setLanguage] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const submitInFlightRef = useRef(false);
  const [documentIds, setDocumentIds] = useState<number[]>(NO_DOCUMENTS);
  const [queued, setQueued] = useState(false);
  const [message, setMessage] = useState('');
  /* Patient-label lines the server refused to send as written, for the draft
     they were measured on (any edit makes them stale). */
  /* Case words that match the patient's name (POST /plans/jobs/name-check),
     bound to the draft they were found in so an edit retires the warning, with
     the decision that submit carried so "Submit anyway" keeps it. */
  const [nameWords, setNameWords] = useState<{ signature: string; words: string[]; decision: { withhold?: readonly LabelLine[]; release?: readonly LabelLine[]; regenerate?: boolean } } | null>(null);
  const nameWarningRef = useRef<HTMLDivElement>(null);
  const [labelLines, setLabelLines] = useState<{ signature: string; lines: LabelLine[] } | null>(null);
  // The patient-change notice describes the discarded draft. Once replacement
  // history exists (typed, restored or extracted), that notice is obsolete.
  const setHistory = useCallback((value: SetStateAction<string>) => {
    caseEditVersion.current += 1;
    setHistoryValue(value);
    setMessage((current) => Object.values(copyByLanguage).some((item) => item.patientChangedCleared === current) ? '' : current);
  }, []);
  const [record, setRecord] = useState<RecordState>({ status: 'idle' });
  const [recordCopied, setRecordCopied] = useState(false);
  /* We stopped waiting — which is not the same as nothing happened. Kept apart
     from `message` so the doctor is given the one thing that resolves it: a way
     to look at the queue and see whether a job is there.

     Stored as the DRAFT THIS DESCRIBES rather than a boolean. As a boolean it
     was cleared only on the next submit, so the "we don't know" sentence and
     its queue link survived every subsequent edit — sitting over a case the
     doctor had since rewritten, still claiming a job might exist for it. The
     uncertainty belongs to one exact request; the moment the request changes,
     it stops being true, and a derived comparison cannot forget to say so. */
  const [unconfirmedFor, setUnconfirmedFor] = useState<string | null>(null);

  /* The patient the URL asked for on arrival. Held in a ref so the roster fetch
     can honour a deep link without listing `requested` among its dependencies:
     this screen now writes the selected patient BACK into the URL, and a load
     effect keyed on the URL would re-run — and re-fetch — every time the doctor
     changed patient. */
  const arrivedWith = useRef(requested);

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      if (session.role !== 'doctor') return setState('forbidden');
      try {
        const response = await apiFetch('/doctor-patient/my', { signal: controller.signal });
        if (response.status === 401) return setState('signed-out');
        if (response.status === 403) return setState('forbidden');
        if (!response.ok) throw new Error('roster');
        const payload = (await response.json()) as Patient[];
        let roster = Array.isArray(payload) ? payload : [];
        /* A patient named in the URL who is not on the roster page is looked
           up by id before being dropped: the roster is a page, not the set of
           patients this doctor may treat (design board, closing round). */
        const wantedNow = arrivedWith.current;
        if (wantedNow !== null && !roster.some((item) => item.patient_id === wantedNow)) {
          try {
            const one = await apiFetch(`/doctor-patient/patient/${encodeURIComponent(String(wantedNow))}`, { signal: controller.signal });
            if (one.ok) {
              const detail = (await one.json()) as Record<string, unknown>;
              const name = typeof detail.name === 'string' ? detail.name : typeof detail.full_name === 'string' ? detail.full_name : null;
              roster = [{ patient_id: wantedNow, name, diagnosis: typeof detail.diagnosis === 'string' ? detail.diagnosis : null } as Patient, ...roster];
            }
          } catch {
            /* the roster decides */
          }
        }
        setPatients(roster);
        setSelectedId((current) => {
          const wanted = current ?? arrivedWith.current;
          return wanted !== null && roster.some((item) => item.patient_id === wanted)
            ? wanted
            : null;
        });
        setState(roster.length ? 'ready' : 'empty');
      } catch (error) {
        if (!(error instanceof DOMException && error.name === 'AbortError')) setState('error');
      }
    })();
    return () => controller.abort();
  }, [session.role, rosterToken]);

  /* The plan history is a SEPARATE request with a separate failure.
     Both used to share one Promise.all and one catch, so a 500 from the jobs
     route rendered the whole screen as failed even though the roster had
     arrived and the doctor could have written a case and generated. */
  /* What this screen already holds, readable by the effect below without
     re-running it on every answer. Written after commit. */
  const historyRef = useRef(historyByPatient);
  useEffect(() => {
    historyRef.current = historyByPatient;
  }, [historyByPatient]);
  useEffect(() => {
    if (session.role !== 'doctor' || selectedId === null) return;
    /* ASKED FOR THIS PATIENT, ONCE (FE-3). The latest-100 list across every
       patient, filtered here, said "No plans yet" for a patient whose plans
       were older than the doctor's 100 newest jobs, and was asked again on
       every patient switch. A patient already answered for this retry count
       is not asked again. */
    const held = historyRef.current[selectedId];
    if (held && held.token === jobsToken && held.state === 'ready') return;
    const patient = selectedId;
    const controller = new AbortController();
    const put = (entry: { state: 'loading' | 'ready' | 'error'; items: Job[]; total: number }) =>
      setHistoryByPatient((current) => ({ ...current, [patient]: { token: jobsToken, ...entry } }));
    /* The whole request lifecycle lives in the request, 'loading' included: an
       async function runs synchronously up to its first await, so the order is
       unchanged, and the effect body itself no longer sets state. */
    void (async () => {
      put({ state: 'loading', items: held?.items ?? [], total: held?.total ?? 0 });
      try {
        /* The list route filters by patient itself (routes.py list_plan_jobs).
           Route mocks match on the pathname, which this keeps. */
        const response = await apiFetch(patientHistoryPath(patient), { signal: controller.signal });
        if (!response.ok) throw new Error('jobs');
        put({ state: 'ready', ...readPatientHistory<Job>(await response.json(), patient) });
      } catch (error) {
        if (!(error instanceof DOMException && error.name === 'AbortError')) put({ state: 'error', items: [], total: 0 });
      }
    })();
    return () => controller.abort();
  }, [session.role, jobsToken, selectedId]);

  /* THE URL NAMES THE PATIENT, SO A REFRESH LANDS ON THE SAME CASE.
     The selected patient lived only in component state, so F5 — or the old
     load-failure retry, which called location.reload() — dropped the doctor
     back onto an empty screen with the draft gone. Written with replace() so
     changing patient does not fill the back button with intermediate states.

     ONE EFFECT FOR BOTH DIRECTIONS, because as two they fight each other.
     The writer was declared first, so on any inbound URL change it ran in the
     same flush as the reader and saw the NEW url beside the PREVIOUS selection:
     it "corrected" the address bar back, and the reader then read that
     correction as an instruction and put the previous patient back. Each half
     fires the patient-change reset, so the pair does not settle — it
     oscillates. Captured from the two-effect version on an ordinary arrival
     from another screen (the patient chart's "Create revised plan" link, or the
     back button), with the reader and the router logged:

         2241ms  --- external nav to 43
         2307ms  [reader] requested=43 last=42 selected=42   -> selects 43
         2445ms  NAV ?patient_id=42          <- the writer, one flush behind
         2450ms  [reader] requested=42 last=43 selected=43
         2611ms  NAV ?patient_id=43
         2618ms  [reader] requested=43 last=42 selected=42
         ... every ~170ms, for as long as the page is open

     The case history is wiped several times a second and the bound patient is
     whichever one the render happened to catch. Read first, write second, in
     one effect, and an adopted URL value produces no write at all — the URL
     already says it.

     THE QUEUE, AND WHAT IT IS KEYED ON. router.replace is a whole asynchronous
     router navigation, so a selection comes back through the URL some renders
     after the doctor has made it, and this effect has no other way to tell that
     echo apart from a real deep link. Comparing against the previously-seen URL
     value is not enough on its own: it rejects a REPEATED value and would pass a
     stale-but-different one straight through as an instruction, putting the
     earlier patient back and firing the reset that wipes typed case history.

     A CORRECTION, because the first version of this comment stated that race as
     something observed and it is not. Instrumenting history.replaceState and
     this effect on the real screen (localhost:3000, the roster stubbed, the
     gesture composer-stable-layout.spec.ts drives: select 42, mis-select
     Malika, correct back to 42) shows the router COALESCING, in both the
     batched and the one-selection-per-task form:

         write 42 queue=[42]                                  <- three effect
         write 43 queue=[42,43]                                  runs, all
         write 42 queue=[42,43,42]                               against the
         read requested=42 selected=42 queue=[42,43,42] echoIndex=0
         history.replaceState /dashboard/composer?patient_id=42  ... ONE

     Three writes, one navigation, one echo. So a queue holding one entry per
     effect RUN over-counts what the router will ever deliver, and the two
     entries left behind poison it: the next ordinary arrival for patient 43 —
     the patient chart's "Create revised plan" link, or the back button — found
     43 sitting in that residue, was consumed as an echo, and the effect wrote
     the address bar back to 42. Measured end to end on the same build:
     `read requested=43 selected=42 queue=[43,42] echoIndex=0`, then
     `replaceState ?patient_id=42`, leaving the URL saying 43 -> 42 and the
     action reading "For Dilshod Karimov · ID 42" — the doctor's navigation to
     the other patient silently discarded, which is the wrong-patient direction
     of the same defect.

     So an entry is keyed on the address-bar value it was written AGAINST, and a
     second write issued before the URL has moved replaces the first rather than
     queueing beside it — the same collapse the router performs. Writes made
     from different observed URLs stay separate and are still consumed in order,
     which is what the position matching is for: 42 -> 43 -> 42 echoes the same
     id twice, and each echo must consume exactly one write. */
  const urlEchoesPending = useRef<{ from: string | null; value: number | null }[]>([]);
  const lastRequestedRef = useRef(requested);
  useEffect(() => {
    if (state !== 'ready' && state !== 'empty') return;
    /* The one state transition an inbound URL is allowed to make. */
    const adoptPatientFromUrl = (patientId: number) => {
      setSelectedId(patientId);
      setPatientQuery('');
    };

    if (requested !== lastRequestedRef.current) {
      lastRequestedRef.current = requested;
      const echo = urlEchoesPending.current.findIndex((entry) => entry.value === requested);
      if (echo !== -1) {
        /* Anything queued before it was coalesced away by the router and will
           never arrive; left in the queue it would swallow a later real
           navigation instead. */
        urlEchoesPending.current.splice(0, echo + 1);
      } else if (
        requested !== null &&
        requested !== selectedId &&
        patients.some((item) => item.patient_id === requested)
      ) {
        // A genuine navigation, which supersedes every write still out — and
        // needs no write of its own, because the address bar already says it.
        urlEchoesPending.current.length = 0;
        adoptPatientFromUrl(requested);
        return;
      }
    }

    const params = new URLSearchParams(searchString);
    if (selectedId !== requested) params.delete('source_job_id');
    const current = params.get('patient_id');
    const next = selectedId === null ? null : String(selectedId);
    if (current === next) return;
    if (next === null) params.delete('patient_id');
    else params.set('patient_id', next);
    const query = params.toString();
    const queue = urlEchoesPending.current;
    const last = queue[queue.length - 1];
    // Written against a URL that has not moved since the previous write, so the
    // router will deliver one navigation, not two: replace, do not queue beside.
    if (last && last.from === current) last.value = selectedId;
    else queue.push({ from: current, value: selectedId });
    router.replace(query ? `/dashboard/composer?${query}` : '/dashboard/composer', {
      scroll: false
    });
  }, [requested, selectedId, patients, state, searchString, router]);

  const selected = useMemo(
    () => patients.find((item) => item.patient_id === selectedId) ?? null,
    [patients, selectedId]
  );
  const recordedGender = selected?.gender_as_recorded;
  const explicitGender = genderOverride?.patientId === selectedId ? genderOverride.value : undefined;
  const gender = explicitGender !== undefined
    ? explicitGender
    : recordedGender === 'male' || recordedGender === 'female' ? recordedGender : '';
  const patientLabel = (item: Patient) =>
    item.diagnosis
      ? `${item.name || item.patient_id} · ${item.diagnosis} · ID ${item.patient_id}`
      : `${item.name || item.patient_id} · ID ${item.patient_id}`;
  const patientHistory = selectedId !== null ? historyByPatient[selectedId] : undefined;
  /* A record that cannot be READ YET is not a record that is EMPTY: no entry,
     or one still loading, is 'loading'. */
  const jobsState: 'loading' | 'ready' | 'error' = patientHistory?.state ?? 'loading';
  const patientJobs = patientHistory?.items ?? NO_JOBS;
  const patientJobsTotal = patientHistory?.total ?? 0;

  /* WHAT THE GENERATION ACTUALLY RECEIVES.
     GeneratePlanRequestDTO declares extra="forbid", so the goal cannot travel
     as its own field; it is composed into the case history under a translated
     label. Composed in ONE place, used by the readiness check, the idempotency
     key, the length guard and the submit, so those four can never disagree
     about what the case is. */
  /* The rehabilitation goal field is gone (owner, 2026-09-05): goals belong in
     the case history the doctor writes, where layer 1 reads them as facts. */
  const caseText = history;

  /* Word count matters here in a way a character count does not: the rule the
     doctor works to, and the server enforces, is 20 to 900 words. */
  const caseWords = useMemo(
    () => caseHistoryWordCount(caseText),
    [caseText]
  );
  const historyReady = caseWords >= CASE_HISTORY_MIN_WORDS && caseWords <= CASE_HISTORY_MAX_WORDS;
  const overWords = caseWords > CASE_HISTORY_MAX_WORDS;
  const [uploadsPending, setUploadsPending] = useState(0);
  const generationReady = Boolean(selected && historyReady && !overWords && uploadsPending === 0);
  const readinessItems = [
    {
      ready: Boolean(selected),
      readyText: copy.patientReady,
      missingText: copy.patientMissing,
      // Whom the plan is for is said under Generate (composer-generate-target),
      // where it is read last; the readiness panel stays within its 160 px.
      detail: ''
    },
    {
      ready: historyReady,
      readyText: copy.historyReady,
      missingText: overWords ? copy.tooManyWords(caseWords) : `${copy.historyMissing} · ${copy.wordsOfMax(CASE_HISTORY_MIN_WORDS, { used: formatNumber(lang, caseWords) })}`,
      detail: ''
    },
    {
      ready: documentIds.length > 0,
      readyText: copy.documentsReady,
      missingText: copy.documentsOptional,
      detail: '',
      optional: true
    }
  ];

  /* A CASE HISTORY BELONGS TO EXACTLY ONE PATIENT.
     `history`, `gender`, `documentId` and the readiness verdict were plain
     component state with no reset on a patient change. Typing patient A's
     history, switching the search box to patient B, and pressing Generate
     submitted A's case verbatim under `patient_id: B` — and the server cannot
     detect it, because the text is free-form and arrives correctly scoped to B.
     The result is a clinically wrong plan for a real patient with no error
     anywhere in the system. `document_id` was already caught server-side
     (routes.py rejects a foreign-patient document with 422); the case text,
     which is the part that actually drives the plan, was not.

     The comparison is against the last BOUND patient, not the last rendered
     value: clearing the search box sets `selectedId` to null, so a
     A → (cleared) → B sequence would slip through a naive previous-value check
     while still carrying A's text.

     The first bind of a mount is where a refresh lands, so it is the one place
     a stored draft may be adopted — and only a draft written for this same
     patient id, which is the same rule enforced one line further down. */
  const boundPatientRef = useRef<number | null>(null);
  const [draftRestored, setDraftRestored] = useState(false);
  const [submittedJobId, setSubmittedJobId] = useState<string | null>(null);
  /* The running job a changed Generate joined (C6); the revision was not used. */
  const [joinedJobId, setJoinedJobId] = useState<string | null>(null);
  /* C-C4 (v2 request_receipts._plan_from_same_input): an identical request
     whose plan succeeded is answered by that plan, with no new run. The doctor
     is told so and chooses: open that plan, or Regenerate (`regenerate: true`). */
  const [reusedJobId, setReusedJobId] = useState<string | null>(null);
  const acceptedJobRef = useRef<string | null>(null);
  const submittedRef = useRef(false);
  /* The two transitions a bind can make, named so the effect below only
     decides WHICH one applies and never sets state itself. */
  const restoreDraftFor = (patientId: number) => {
    const draft = readDraft(patientId, draftOwner);
    // Never overwrite text the doctor has already typed in this session.
    if (!draft || history.trim()) return;
    // A known submitted case from another scope is never an unsent draft.
    if (draft.submittedJobId && draft.submittedScope !== `${session.userId}:${session.clinicSlug}`) return;
    setHistory(draft.history);
    setGender(draft.gender);
    setLanguage(draft.language);
    const accepted = draft.submittedScope === `${session.userId}:${session.clinicSlug}`
      ? draft.submittedJobId ?? null : null;
    acceptedJobRef.current = accepted;
    submittedRef.current = Boolean(accepted);
    setSubmittedJobId(accepted);
    setDraftRestored(!accepted);
  };
  const clearForPatientChange = () => {
    acceptedJobRef.current = null;
    submittedRef.current = false;
    setSubmittedJobId(null);
    setHistory('');
    setGender(null);
    setLanguage('');
    setDocumentIds(NO_DOCUMENTS);
    setQueued(false);
    setRecordCopied(false);
    setDraftRestored(false);
    setJoinedJobId(null);
    setReusedJobId(null);
    /* Say it, rather than silently discarding typed clinical text. */
    setMessage(copy.patientChangedCleared);
  };
  useEffect(() => {
    if (selectedId === null) return;              // nothing bound; keep the draft
    const previous = boundPatientRef.current;
    if (previous === selectedId) return;
    boundPatientRef.current = selectedId;
    if (previous === null) restoreDraftFor(selectedId);
    else clearForPatientChange();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId]);

  const [recoveredJob, setRecoveredJob] = useState<JobRecord | null>(null);
  const recoveredOutcome = resolveOutcome(recoveredJob);
  const [recoveredCase, setRecoveredCase] = useState<SubmittedCase | null>(null);
  const recoveryIdentity = `${recoveryScope}:${sourceJob}:${selectedId}`;
  const [recoveryOwner, setRecoveryOwner] = useState('');
  const [recoveryState, setRecoveryState] = useState<'idle' | 'loading' | 'offer' | 'restored' | 'error'>('idle');
  const [priorDraft, setPriorDraft] = useState<Omit<IntakeDraft, 'scope'> | null>(null);
  const recoveryNow = useRef<RecoverySnapshot>({ scope: recoveryScope, patient: selectedId, job: sourceJob, editVersion: 0, occupied: false });
  const restoreSubmittedCase = (original: SubmittedCase) => {
    if (session.readOnly || submitting || uploadsPending || documentIds.length > 0 || original.patient_id !== selectedId || original.job_id !== sourceJob) return;
    const alreadyOriginal = history === original.case_history_text && gender === (original.patient_gender || '') && language === original.output_language;
    if ((history || explicitGender !== undefined || language) && !alreadyOriginal) {
      const backup = { patientId: original.patient_id, history, gender, language };
      const existing = readRecoveryBackup(recoveryScope, sourceJob, original.patient_id);
      // Never erase a prior backup to replace a third, newly edited draft.
      if ((existing && JSON.stringify(existing) !== JSON.stringify(backup)) || !saveRecoveryBackup(recoveryScope, sourceJob, backup)) {
        setMessage(t('intakeRecoveryBackupFailed', 'Your current draft could not be kept safely. Copy it before replacing it.')); return;
      }
      setPriorDraft(backup);
    }
    acceptedJobRef.current = null;
    submittedRef.current = false;
    setSubmittedJobId(null);
    setQueued(false);
    setDraftRestored(false);
    setHistory(original.case_history_text);
    setGender(original.patient_gender || '');
    setLanguage(original.output_language);
    writeDraft({ patientId: original.patient_id, scope: draftOwner, history: original.case_history_text, gender: original.patient_gender || '', language: original.output_language });
    setRecoveryState('restored');
  };
  const recoveryApply = useRef(restoreSubmittedCase);
  /* THE LATEST COMMITTED STATE, WRITTEN AFTER COMMIT. These refs were
     assigned during render, so a render React discarded or replayed could
     leave them describing a state that never reached the screen, and the
     recovery effect below would read it. A layout effect writes them after
     commit and before any passive effect runs. */
  useIsomorphicLayoutEffect(() => {
    recoveryNow.current = { scope: recoveryScope, patient: selectedId, job: sourceJob, editVersion: caseEditVersion.current,
      occupied: Boolean(history || explicitGender !== undefined || language || documentIds.length > 0 || uploadsPending) };
    recoveryApply.current = restoreSubmittedCase;
  });
  useEffect(() => {
    if (!sourceJob || selectedId === null || selectedId !== requested || state !== 'ready' || session.role !== 'doctor') return;
    const controller = new AbortController();
    const start = { ...recoveryNow.current };
    setRecoveryOwner(`${start.scope}:${start.job}:${start.patient}`);
    setRecoveryState('loading');
    setRecoveredCase(null);
    setRecoveredJob(null);
    setPriorDraft(null);
    void (async () => {
      try {
        const [response, findingsResponse] = await Promise.all([
          apiFetch(`/plans/jobs/${encodeURIComponent(sourceJob)}/case-input?patient_id=${selectedId}`, { signal: controller.signal }),
          apiFetch(`/plans/jobs/${encodeURIComponent(sourceJob)}`, { signal: controller.signal }),
        ]);
        if (!findingsResponse.ok) throw new Error('submitted findings unavailable');
        const findings = readJobRecord(await findingsResponse.json(), sourceJob, selectedId);
        if (!findings || findings.patient_id !== selectedId) throw new Error('submitted findings mismatch');
        if (!response.ok) throw new Error('submitted case unavailable');
        const original = readSubmittedCase(await response.json(), sourceJob, selectedId);
        if (!original) throw new Error('submitted case mismatch');
        const current = { ...recoveryNow.current, editVersion: caseEditVersion.current };
        const decision = recoveryDisposition(start, current);
        if (controller.signal.aborted || decision === 'stale') return;
        setRecoveredCase(original);
        setRecoveredJob(findings);
        setPriorDraft(readRecoveryBackup(recoveryScope, sourceJob, selectedId));
        // A locally stored draft is also newer work, even before its state update renders.
        if (decision === 'restore' && !readDraft(selectedId, draftOwner)?.history && !session.readOnly) recoveryApply.current(original);
        else setRecoveryState('offer');
      } catch {
        if (!controller.signal.aborted && recoveryDisposition(start, recoveryNow.current) !== 'stale') setRecoveryState('error');
      }
    })();
    return () => controller.abort();
  }, [sourceJob, selectedId, requested, state, session.role, session.readOnly, recoveryScope, draftOwner]);

  /* The draft is written on a timer rather than on every keystroke: a 5,000
     word case is ~33KB, and serialising it synchronously on each character is
     work the typing thread does not need to do.

     `submittedRef` closes the race the timer opens. A doctor who types and
     presses Generate inside 400ms leaves a pending write behind; it would fire
     after the submit had cleared the draft and hand them their own submitted
     case back as unsent work the next time they opened this patient.

     Read at FIRE time, not at SCHEDULE time. Setting a ref changes no
     dependency, so the effect does not re-run on submit and its cleanup never
     gets the chance to cancel a write already scheduled — checking the flag on
     the way in cancelled nothing, and the race was closed only incidentally, by
     unmount beating the timer during router.push. When the timer won, the
     just-sent case was rewritten to sessionStorage and the screen later told
     the doctor "An unsent case history for this patient was restored" about
     work that had in fact been sent. */
  useEffect(() => {
    if (selectedId === null) return;
    const handle = window.setTimeout(() => {
      if (submittedRef.current) return;
      writeDraft({ patientId: selectedId, scope: draftOwner, history, gender, language });
    }, 400);
    return () => window.clearTimeout(handle);
  }, [selectedId, draftOwner, history, gender, language]);

  /* THE PATIENT BOUND RIGHT NOW, READABLE FROM A CALLBACK MADE FOR AN EARLIER
     ONE. A document upload runs for up to 120 seconds and its continuation
     closes over the props of the render that started it, so `selected` inside
     that closure is whoever was bound when the doctor chose the file — never
     whoever is bound when it resolves. Only a ref can answer the question the
     attachment callbacks below have to ask. */
  const boundNowRef = useRef<number | null>(selectedId);
  useEffect(() => {
    boundNowRef.current = selectedId;
  }, [selectedId]);
  /* Whether this screen is still mounted: a receipt read that outlives it
     must not navigate the doctor from wherever they went (UA-1). */
  const mountedRef = useRef(false);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  /* The patient record, read once per patient and per language. The alert
     strings the chart returns are localized server-side from `lang`. */
  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      if (selectedId === null) {
        setRecord({ status: 'idle' });
        return;
      }
      setRecord({ status: 'loading' });
      try {
        setRecord(await fetchPatientRecord(selectedId, lang, controller.signal));
      } catch (error) {
        if (!(error instanceof DOMException && error.name === 'AbortError'))
          setRecord({ status: 'error' });
      }
    })();
    return () => controller.abort();
  }, [selectedId, lang, recordToken]);

  const recordSummary = record.status === 'ready' ? summariseRecord(record.record) : null;
  /* The acute state is the patient's own record. The case's clinical
     judgement is layer 1's, made once, on Generate — the separate paid
     pre-check that used to run here is gone (2026-09-05). */
  const acute = Boolean(recordSummary?.acute);

  const copyRecordIntoHistory = useCallback(() => {
    if (record.status !== 'ready') return;
    const block = composeRecordBlock(record.record, {
      title: t('intakeBlockTitle', 'From the patient record:'),
      medications: t('intakeBlockMedications', 'Current medications'),
      symptoms: t('intakeBlockSymptoms', 'Recent symptom logs'),
      alerts: t('intakeBlockAlerts', 'Unresolved alerts'),
      flags: t('intakeBlockFlags', 'Safety flags in recorded sessions'),
      pain: t('intakeBlockPain', 'pain'),
      clinicalContext: t('intakeBlockClinicalContext', 'Known clinical context (from the chart)'),
      rehabilitationContext: t('intakeBlockRehabContext', 'Rehabilitation context (from the chart)'),
      field: (field) => t(`intakeCtx_${field}`, '') || t('planFieldOther', 'Other detail')
    });
    if (!block) return;
    setHistory((current) =>
      current.includes(block) ? current : `${current.trim()}${current.trim() ? '\n\n' : ''}${block}`
    );
    setRecordCopied(true);
  }, [record, t, setHistory]);

  function updatePatientQuery(value: string) {
    setPatientQuery(value);
    const normalized = value.trim().toLocaleLowerCase();
    if (!normalized) {
      setSelectedId(null);
      setDocumentIds(NO_DOCUMENTS);
      return;
    }
    const exact = patients.find((item) => {
      const id = String(item.patient_id);
      const name = String(item.name || '').toLocaleLowerCase();
      const label = patientLabel(item).toLocaleLowerCase();
      return normalized === id || normalized === name || normalized === label;
    });
    if (exact) {
      setSelectedId(exact.patient_id);
      return;
    }
    const candidates = patients.filter((item) => {
      const id = String(item.patient_id);
      const name = String(item.name || '').toLocaleLowerCase();
      return id.includes(normalized) || name.includes(normalized);
    });
    /* A single substring candidate binds the patient — but the box kept showing
       the typed fragment, so "12" could display while patient 512 was bound and
       about to receive the plan. Two characters against a numeric id is not an
       identification. Require three, and REWRITE the field to the canonical
       label so what the doctor reads is what the server will receive. */
    if (candidates.length === 1 && normalized.length >= 3) {
      setSelectedId(candidates[0].patient_id);
      setPatientQuery(patientLabel(candidates[0]));
    } else setSelectedId(null);
  }

  /* Identify which visible draft has an unresolved response. The request
     intent separately fingerprints every field actually sent to the server. */
  const draftSignature = JSON.stringify([selectedId, caseText, language, gender, documentIds]);
  const unconfirmed = unconfirmedFor !== null && unconfirmedFor === draftSignature;
  /* The draft on screen now, for a receipt read that started on an earlier one (UA-1). */
  const draftSignatureRef = useRef(draftSignature);
  const nameWordsShown = nameWords?.signature === draftSignature;
  useEffect(() => { if (nameWordsShown) nameWarningRef.current?.focus(); }, [nameWordsShown]);
  useEffect(() => {
    draftSignatureRef.current = draftSignature;
  }, [draftSignature]);

  /* `decision` is the doctor's explicit answer for exactly the patient-label
     lines a refusal named (backend domain/patient_label_ambiguity.py), by the
     server's own keys, each bound to the line's exact text: `release` = the
     doctor confirms the lines hold no name or identifier and they are sent as
     written; `withhold` = generate without them. Sent only when non-empty, so
     every other request keeps its idempotency fingerprint. */
  async function checkNameWords(patientId: number, text: string): Promise<string[]> {
    try {
      const response = await apiFetch('/plans/jobs/name-check', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ patient_id: patientId, case_history_text: text })
      }, 4000);
      if (response.status !== 200) return [];
      const body = await response.json().catch(() => null);
      const words = body?.words;
      return Array.isArray(words) ? words.filter((word): word is string => typeof word === 'string' && word.trim() !== '') : [];
    } catch {
      return [];
    }
  }

  async function submit(
    event: FormEvent<HTMLFormElement> | null,
    decision: { withhold?: readonly LabelLine[]; release?: readonly LabelLine[]; regenerate?: boolean; nameChecked?: boolean } = {},
  ) {
    const withhold = decision.withhold ?? [];
    const release = decision.release ?? [];
    event?.preventDefault();
    if (submitInFlightRef.current || acceptedJobRef.current) return;
    setMessage('');
    setLabelLines(null);
    setNameWords(null);
    setQueued(false);
    setUnconfirmedFor(null);
    setJoinedJobId(null);
    setReusedJobId(null);
    if (session.readOnly) return;
    if (session.userId === null || !session.clinicSlug) return setMessage(copy.failed);
    if (!selected) return setMessage(copy.choose);
    if (overWords) return setMessage(copy.tooManyWords(caseWords));
    if (!historyReady) return setMessage(copy.required);
    submitInFlightRef.current = true;
    setSubmitting(true);
    /* "NOTHING WAS SAVED" IS A STATEMENT ABOUT DURABLE STATE, SO IT NEEDS A
       SERVER TO HAVE SAID IT.
       apiFetch aborts this request client-side after 12s (lib/api.ts). That
       abort landed in the same catch as a refusal and printed "The plan could
       not be requested. Nothing was saved." — a claim the browser was in no
       position to make. POST /plans/jobs answers 202 ACCEPTED *after* the job
       row is committed and scheduled, and the backend is explicitly built for
       a client that loses that 202: the Idempotency-Key sent below is replayed
       through _find_job_by_hash, and an in-flight request-hash dedupe returns
       the existing job unconditionally, header or not, rather than starting a
       second billed generation. So a timed-out or dropped request means the
       plan may well be generating right now.

       A refusal, on the other hand, is knowable: every 4xx this route raises —
       the foreign-document 422, the patient-access 403/404, the
       missing-reference 422 — is raised BEFORE job_repo.create, so a sub-500
       answer really does mean no job exists. Anything else (an abort, a
       network failure, a 5xx, a 202 whose body would not parse) is
       unconfirmed, and is now said to be unconfirmed. */
    /* A privacy courtesy, never a gate: any failure of the check (network, an
       older backend's 404, a non-200, a malformed body) submits normally. */
    if (!decision.nameChecked) {
      const words = await checkNameWords(selected.patient_id, caseText);
      if (words.length) {
        setNameWords({ signature: draftSignature, words, decision: { withhold, release, regenerate: decision.regenerate } });
        submitInFlightRef.current = false;
        setSubmitting(false);
        return;
      }
    }
    let refused = false;
    let refusal: Refusal | null = null;
    let intentKey = '';
    const adopt = (result: JobEnqueued) => {
      completeGenerationIntent(intentKey);
      /* C6: `joined` answers a CHANGED request with the patient's running
         job, which is generating from the earlier text. Adopting it wrote this
         revision into the draft as that job's case and opened it; the plan
         screen then cleared the draft, so a revision (an acute sign, an
         anticoagulant) was dropped without a word (final review I1). The text
         stays here and the screen says so. An identical duplicate is
         `replayed`, not joined, and is adopted as before. */
      if (result.joined === true) return setJoinedJobId(result.job_id);
      /* C-C4: no generation ran. Opening the earlier plan as if this Generate
         had produced it would hide that; the doctor decides (open or regenerate). */
      if (result.reused === true) return setReusedJobId(result.job_id);
      acceptedJobRef.current = result.job_id;
      setSubmittedJobId(result.job_id);
      // A replay may name an old terminal job. Its review route reads the
      // authoritative record; never invent a new creation time or start event.
      setQueued(result.status === 'queued' && result.replayed !== true);
      // The draft has become a job. It is KEPT, and stops being rewritten:
      // a run that holds or fails brings the doctor back to this screen for
      // the same patient, and the case must be here to revise — not retyped
      // (owner, 2026-09-05: the held run's return path found an empty form).
      // The plan screen clears it the moment a plan exists for this patient.
      submittedRef.current = true;
      writeDraft({ patientId: selected.patient_id, scope: draftOwner, history, gender, language,
        submittedJobId: result.job_id, submittedScope: `${session.userId}:${session.clinicSlug}` });
      // Hand straight over to the job's own URL. Before this the composer
      // printed "queued" and stopped: it never polled, so the doctor watched
      // one static line for the three to five minutes a generation takes and
      // had to reload to learn the outcome. The job id in the URL also makes
      // the run deep-linkable and survivable across a refresh.
      /* NEVER-FAIL d34: attachments the server left out travel to the run
         screen, which says so while the plan is prepared without them. */
      const unattached = result.documents_not_attached?.length ? `&documents_not_attached=${result.documents_not_attached.join(',')}` : '';
      router.push(`/dashboard/composer?job_id=${encodeURIComponent(result.job_id)}${unattached}`);
    };
    try {
      // Preserve a submitted draft before an immediate lost response/refresh.
      writeDraft({ patientId: selected.patient_id, scope: draftOwner, history, gender, language });
      const payload = {
          patient_id: selected.patient_id,
          patient_gender: gender || null,
          case_history_text: caseText,
          ...documentFields(documentIds),
          output_language: language || null,
          /* The language the DOCTOR reads, which is not the language the plan is
             written in. A plan is written for the patient; the refusal that
             comes back when no plan can be produced is written for the doctor.
             Without this it inherits the patient's language — measured across
             the 8-case corpus, English and Russian cases both returned their
             safety reasoning in Uzbek, and the Cyrillic cases in Latin script. */
          clinician_language: lang,
          ...(withhold.length ? { withhold_ambiguous_label_lines: withhold.map((row) => row.key) } : {}),
          ...(release.length ? { release_ambiguous_label_lines: release.map((row) => row.key) } : {}),
          /* The doctor's explicit Regenerate of an identical case (v2 schemas.py
             GeneratePlanRequestDTO.regenerate). Sent only when chosen, so every
             other request keeps its idempotency fingerprint. */
          ...(decision.regenerate ? { regenerate: true } : {})
      };
      intentKey = await generationIntentKey(payload, `${session.userId}:${session.clinicSlug}`);
      /* Admission answers 202 only after it has committed the job, which can
         take longer than apiFetch's 12 s default (UA-1, lib/generation-receipt). */
      const response = await apiFetch('/plans/jobs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': intentKey },
        body: JSON.stringify(payload)
      }, GENERATION_ADMISSION_TIMEOUT_MS);
      if (!response.ok) {
        const read = await readRefusal(response);
        if (read.status === 413) read.code = 'CASE_HISTORY_PAYLOAD_TOO_LARGE';
        // The policy gate answers 503 before any job exists (routes.py
        // prepare_payload), so that 5xx is a refusal too, not an unknown (M8).
        refused = response.status < 500 || ['CLINICAL_POLICY_NOT_APPROVED', 'GENERATION_QUEUE_FULL', 'GENERATION_CAPACITY_NOT_CONFIGURED'].includes(read.code);
        if (refused) refusal = read;
        if (read.code === 'PATIENT_LABEL_AMBIGUOUS' && read.labelLines?.length) setLabelLines({ signature: draftSignature, lines: read.labelLines });
        throw new Error('plan job not accepted');
      }
      /* 202: a new or replayed job. 200 + joined: C6, this patient's generation
         that was already running — the other request receives that job. */
      const result = readEnqueued(await response.json().catch(() => null), response.status);
      if (!result) throw new Error('Unconfirmed generation receipt');
      adopt(result);
    } catch {
      // A received receipt stays authoritative even if client handoff fails.
      if (acceptedJobRef.current) return;
      /* No answer is not "nothing was saved". Ask for the receipt of the same
         intent; 404 is not proof either (the request may still be committing),
         so only a receipt changes what is said. */
      /* Not once and at once: the request may still be committing. The same
         intent's receipt is asked for on a bounded schedule, while the doctor
         is still on this patient, so a job that exists is opened (UA-1). */
      if (!refused && intentKey) {
        const patient = selected.patient_id;
        const asked = draftSignature;
        const ask = () => recoverReceipt(patient, intentKey);
        const recovered = await ask();
        if (recovered) return adopt(recovered);
        /* Said at once ("we do not know yet"), and looked for in the
           background while the doctor stays on this exact draft: the job is
           opened the moment its receipt appears. */
        void awaitReceipt(ask, {
          delays: RECEIPT_RECOVERY_DELAYS_MS.slice(1),
          stillWanted: () => mountedRef.current && boundNowRef.current === patient && !acceptedJobRef.current && draftSignatureRef.current === asked,
        }).then((late) => {
          if (late && mountedRef.current && !acceptedJobRef.current && draftSignatureRef.current === asked) adopt(late);
        });
      }
      setUnconfirmedFor(refused ? null : draftSignature);
      // The unconfirmed sentence is rendered from the derived flag, not stored
      // here, so it disappears with the draft it describes.
      // A refusal means no job exists, so "nothing was saved" stays said; its code then says why.
      setMessage(refused ? (refusal ? `${copy.failed} ${refusalText(t, refusal)}` : copy.failed) : '');
    } finally {
      submitInFlightRef.current = false;
      setSubmitting(false);
    }
  }

  /* A reception registered from this screen joins the roster and is bound,
     from the unbound patient card and from the empty-roster state alike. */
  const adoptRegistered = (patient: { patient_id: number; name?: string | null }) => {
    setPatients((current) =>
      current.some((item) => item.patient_id === patient.patient_id)
        ? current
        : [{ patient_id: patient.patient_id, name: patient.name }, ...current]
    );
    setSelectedId(patient.patient_id);
    setPatientQuery(`${patient.name || patient.patient_id} · ID ${patient.patient_id}`);
    setState('ready');
  };

  if (state === 'loading') return <LoadingState label={copy.loading} localized rows={3} />;
  if (state === 'signed-out')
    return (
      <EmptyState
        title={t('cgSignInEyebrow', 'Sign-in required')}
        action={<LinkButton href="/login" variant="primary">{t('sharedStateSignIn', 'Sign in securely')}</LinkButton>}
      />
    );
  if (state === 'forbidden')
    return (
      <EmptyState
        title={t('cgForbiddenEyebrow', 'Permission boundary')}
        description={t('docPlansVerifiedOnly', 'Only a verified doctor can generate or review a rehabilitation plan.')}
      />
    );
  if (state === 'error')
    return (
      <IntakeLoadFailure
        onRetry={() => {
          setState('loading');
          setRosterToken((current) => current + 1);
        }}
      />
    );
  if (state === 'empty')
    return (
      <EmptyState
        title={composer.emptyRosterTitle}
        description={t('docPlansEmptyRoster', 'Your roster has no patients, so plan generation is unavailable.')}
        action={<ComposerRegisterPatient disabled={session.readOnly} onRegistered={adoptRegistered} trigger="button" />}
      />
    );

  const locked = session.readOnly || submitting || Boolean(submittedJobId);
  const requiredDone = (selected ? 1 : 0) + (historyReady && !overWords ? 1 : 0);
  /* GENERATE BROADLY, WARN PRECISELY (FE-6): an acute alert does not stop
     generation; the result names the concern and nothing reaches the patient
     until the doctor records that activation is permitted. */
  const stateBody = t('intakeAcuteReviewBody', 'The patient record carries an unresolved acute alert. Generation checks it first: the result names the acute concern, and nothing reaches the patient until you record that activation is permitted.');
  /* Why Generate is unavailable, derived from the same state as the badge. */
  const blockedReason = generationReady || submitting
    ? ''
    : !selected
      ? copy.choose
      : overWords
        ? t('intakeTooLongShort', 'The case is too long to send.')
        : uploadsPending > 0
          ? counted(t, lang, 'intakeUploadsPending', uploadsPending)
          : copy.required;
  const messageStatus: AlertStatus = message === copy.patientChangedCleared
    ? 'information'
    : message.startsWith(copy.failed)
      ? 'error'
      : 'warning';
  /* THE SHARED FORMATTER, NOT A LOCAL Intl CALL: Chrome carries no Uzbek
     Latin calendar data, and `formatDateTime` is the one place that knows to
     substitute the Latin month names. */
  const dateOf = (value: string) =>
    formatDateTime(lang, value, { dateStyle: 'medium', timeStyle: 'short' });
  const chartHref = selected ? `/dashboard/patient-chart?patient_id=${selected.patient_id}` : null;

  /* The readiness state, once, worn by the rail's readiness section and by the
     panel's head below xl (`data-composer-status` names it for the specs). */
  const statusBadgeAlign = acute ? (
    <StatusBadge data-composer-status="acute" icon="alarm-warning-fill" status="danger">{composer.statusAcute}</StatusBadge>
  ) : generationReady ? (
    <StatusBadge data-composer-status="ready" icon="checkbox-circle-fill" status="success">{composer.statusReady}</StatusBadge>
  ) : (
    <StatusBadge data-composer-status="needs-input" icon="time-line" status="neutral">{copy.needsInput}</StatusBadge>
  );

  return (
    <ComposerShell
      current="input"
      data-screen="input"
      rail={
        <>
          {/* READINESS: the two required steps and the optional one, the
              same derivation as the badge and the footer. */}
          <section aria-labelledby="rg-readiness-title" className="grid gap-3 px-2" data-composer-readiness="">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-label-sm text-foreground" id="rg-readiness-title">{composer.readinessTitle}</h3>
              {statusBadgeAlign}
            </div>
            <ul aria-label={composer.stepsLabel} className="m-0 grid list-none gap-2 p-0" data-composer-checklist="">
              {readinessItems.map((item) => (
                <li className="flex min-h-10 items-start gap-2 text-paragraph-sm" data-ready={item.ready ? 'true' : item.optional ? 'optional' : 'false'} key={item.readyText}>
                  <RiIcon
                    className={cn('mt-px text-lg', item.ready ? 'text-success' : item.optional ? 'text-soft-foreground' : 'text-muted-foreground')}
                    name={item.ready ? 'checkbox-circle-fill' : item.optional ? 'indeterminate-circle-line' : 'checkbox-blank-circle-line'}
                  />
                  <span className={cn('min-w-0', item.ready ? 'text-foreground' : 'text-muted-foreground')}>
                    {item.ready ? item.readyText : item.missingText}
                  </span>
                </li>
              ))}
            </ul>
            {acute ? (
              <Alert data-composer-acute="" role="status" size="small" status="error" title={t('intakeAcutePill', 'Acute signal — read before generating')} variant="lighter">
                {stateBody}
              </Alert>
            ) : null}
          </section>

          {selected ? (
            <>
              <Divider />
              {/* PREVIOUS PLANS: the last three, always visible. Folding them
                  hid a hold a doctor has to resolve, so they are capped, not hidden. */}
              <section aria-labelledby="recent-plan-work" className="grid gap-2" data-rail-history="">
                <div className="flex items-baseline justify-between gap-2 px-2">
                  <h3 className="text-label-sm text-foreground" id="recent-plan-work">{copy.recent}</h3>
                  {patientJobsTotal ? <span className="text-paragraph-xs text-soft-foreground tabular-nums">{formatNumber(lang, patientJobsTotal)}</span> : null}
                </div>
                {jobsState === 'error' ? (
                  <div className="grid gap-2 px-2">
                    <p className="m-0 text-paragraph-xs text-muted-foreground" role="status">
                      {t('intakeJobsUnavailable', 'Previous plans for this patient could not be loaded. Everything else on this screen is unaffected.')}
                    </p>
                    <Button className="justify-self-start" onClick={() => setJobsToken((current) => current + 1)} size="sm" variant="secondary">
                      {t('intakeJobsRetry', 'Load previous plans again')}
                    </Button>
                  </div>
                ) : patientJobs.length ? (
                  <ul className="m-0 grid list-none gap-1 p-0">
                    {patientJobs.slice(0, 3).map((job) => {
                      const outcome = resolveOutcome(job);
                      const status: 'success' | 'neutral' | 'warning' | 'information' = outcome?.id === 'plan_ready'
                        ? 'success'
                        : outcome?.id === 'technical_failure'
                          ? 'neutral'
                          : outcome
                            ? 'warning'
                            : 'information';
                      const icon = status === 'success' ? 'checkbox-circle-fill' : status === 'warning' ? 'error-warning-fill' : status === 'neutral' ? 'close-circle-fill' : 'loader-4-line';
                      const action = outcome?.id === 'plan_ready'
                        ? t('prog.action.openPlan', 'Open the plan')
                        : outcome?.id === 'technical_failure'
                          ? t('intakeReviewFailed', 'Review the failed attempt')
                          : outcome && !outcome.cancelled
                            ? t('intakeResolveHold', 'Resolve the clinical hold')
                            : t('prog.badge.open', 'Open the result');
                      return (
                        <li data-rail-job={job.job_id} key={job.job_id}>
                          <Link
                            className="group/job grid min-h-12 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-2.5 rounded-[10px] px-2 py-2 text-left no-underline transition-colors duration-200 hover:bg-surface-1 hover:shadow-regular-xs"
                            href={`/dashboard/composer?job_id=${encodeURIComponent(job.job_id)}`}
                            prefetch={false}
                          >
                            <RiIcon
                              className={cn('text-lg', status === 'success' ? 'text-success' : status === 'warning' ? 'text-warning' : status === 'information' ? 'text-primary' : 'text-soft-foreground')}
                              name={icon}
                            />
                            <span className="grid min-w-0 gap-0.5">
                              <span className="truncate text-label-xs text-foreground" data-history-status="">
                                {['approved', 'rejected', 'delivered', 'approving'].includes(job.status)
                                  ? codeText(t, 'planLifecycle_', job.status)
                                  : outcome ? t(outcome.name.key, outcome.name.fallback) : t('prog.badge.live', 'Generating')}
                              </span>
                              <time className="text-paragraph-xs text-soft-foreground tabular-nums" data-history-date="" dateTime={job.created_at}>{dateOf(job.created_at)}</time>
                              {outcome && outcome.reason && outcome.id !== 'plan_ready' ? (
                                <span className="line-clamp-2 text-paragraph-xs text-muted-foreground" role="alert">{t(outcome.reason.key, outcome.reason.fallback)}</span>
                              ) : null}
                              <span className="sr-only">{action}</span>
                            </span>
                            <RiIcon className="text-lg text-soft-foreground transition-transform duration-200 group-hover/job:translate-x-0.5" name="arrow-right-s-line" />
                          </Link>
                        </li>
                      );
                    })}
                    {patientJobsTotal > 3 ? (
                      <li className="px-2 pt-1">
                        <Link className="text-label-xs text-primary no-underline hover:underline" href="/dashboard/inbox" prefetch={false}>
                          {counted(t, lang, 'intakeAllPlans', patientJobsTotal)}
                        </Link>
                      </li>
                    ) : null}
                  </ul>
                ) : (
                  <p aria-busy={jobsState === 'loading' || undefined} className="m-0 px-2 text-paragraph-xs text-muted-foreground" role="status">
                    {jobsState === 'loading' ? t('intakeJobsLoading', 'Reading this patient’s previous plans…') : copy.none}
                  </p>
                )}
              </section>
            </>
          ) : null}

          <p className="m-0 mt-auto flex items-start gap-2 px-2 text-paragraph-xs text-soft-foreground">
            <RiIcon className="mt-px text-base" name="shield-check-line" />
            <span>{t('prog.whileYouWait', 'A generated plan is a draft. Nothing reaches the patient until you approve it.')}</span>
          </p>
        </>
      }
    >
      {/* THE PANEL'S HEAD: what this screen does, and whether it is ready. */}
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3 px-5 pt-5 pb-4 sm:px-6">
        <div className="grid min-w-0 gap-1">
          <h2 className="text-title-h6 text-foreground">{copy.title}</h2>
          <p className="m-0 text-paragraph-sm text-muted-foreground">{copy.body}</p>
        </div>
        <span className="xl:hidden">{statusBadgeAlign}</span>
      </div>
      <Divider />

      <div className="@container px-5 py-6 sm:px-6 xl:min-h-0 xl:flex-1 xl:overflow-y-auto" data-composer-body="">
        {/* WHO IS THE PATIENT — once, first. The bound patient is named in
            full beside the field that chose them, so the case is always read
            against the right person. */}
        <SectionRow
          aside={
            selected ? null : (
              /* A patient reception never registered used to end the
                 workflow here; the new record joins the roster and is bound. */
              <div className="pt-2"><ComposerRegisterPatient disabled={locked} onRegistered={adoptRegistered} trigger="header" /></div>
            )
          }
          className={cn(!selected && 'is-unbound')}
          data-composer-patient=""
          description={composer.patientCardHint}
          title={copy.patient}
          titleId="composer-patient-section"
        >
          <form aria-label={copy.title} className="grid gap-4" id="composer-form" noValidate onSubmit={submit}>
            <div className="grid min-w-0 content-start gap-1.5">
              <Label htmlFor="composer-patient">{copy.patientSearch}</Label>
              <ComposerPatientPicker
                disabled={locked}
                id="composer-patient"
                labelOf={patientLabel}
                onQuery={updatePatientQuery}
                patients={patients}
                placeholder={copy.patientSearch}
                query={patientQuery}
                selected={selected}
                value={patientQuery || (selected ? patientLabel(selected) : '')}
              />
            </div>

            {selected ? (
              <div className="flex flex-wrap items-center gap-3 rounded-xl bg-surface-1 p-3.5 ring-1 ring-line ring-inset">
                <Avatar name={selected.name || String(selected.patient_id)} className="size-10 text-sm" />
                <div className="grid min-w-[min(100%,12rem)] flex-1 gap-1">
                  <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
                    <h3 className="text-label-md break-words text-foreground" id="rg-band-title" translate="no">{selected.name || `ID ${selected.patient_id}`}</h3>
                    {selected.name ? <span className="text-paragraph-xs text-soft-foreground tabular-nums">ID {selected.patient_id}</span> : null}
                  </div>
                  {selected.diagnosis ? <div className="flex flex-wrap gap-1.5"><Tag icon="stethoscope-line">{selected.diagnosis}</Tag></div> : null}
                </div>
                {chartHref ? (
                  <LinkButton className="text-primary hover:text-primary" href={chartHref} size="sm" variant="ghost">
                    {copy.review}
                    <RiIcon className="text-base" name="arrow-right-up-line" />
                  </LinkButton>
                ) : null}
              </div>
            ) : (
              <h3 className="sr-only" id="rg-band-title">{copy.choose}</h3>
            )}

            <div className="grid gap-4 @md:grid-cols-2">
              <div className="grid min-w-0 content-start gap-1.5">
                <Label htmlFor="composer-sex">{copy.sex}</Label>
                <Select
                  disabled={locked || !selected}
                  form="composer-form"
                  id="composer-sex"
                  onValueChange={(value) => { caseEditVersion.current += 1; setGender(value); }}
                  options={[
                    { value: '', label: copy.unknown },
                    { value: 'female', label: copy.female },
                    { value: 'male', label: copy.male },
                  ]}
                  value={gender}
                />
                {recordedGender && recordedGender !== 'male' && recordedGender !== 'female' ? (
                  <p data-recorded-gender className="text-xs text-muted-foreground">
                    {{ en: 'Patient record', ru: 'В записи пациента', uz: 'Bemor yozuvida', 'uz-Cyrl': 'Бемор ёзувида' }[lang]}: {recordedGender}
                  </p>
                ) : null}
              </div>
              <div className="grid min-w-0 content-start gap-1.5">
                <Label htmlFor="composer-language">{copy.language}</Label>
                <Select
                  disabled={locked || !selected}
                  form="composer-form"
                  icon={<RiIcon name="translate-2" />}
                  id="composer-language"
                  onValueChange={(value) => { caseEditVersion.current += 1; setLanguage(value); }}
                  options={[
                    /* "Automatic" says which language it resolves to: the
                       server reads the patient's own record when no
                       output_language is sent. */
                    {
                      value: '',
                      label: selected?.primary_language ? planLanguageName(t, selected.primary_language) : copy.automatic,
                      description: selected?.primary_language ? copy.automatic : undefined,
                      text: copy.automatic,
                    },
                    /* Each language under its own name, marked as such (WCAG 3.1.2). */
                    { value: 'uz', label: <span lang="uz">Oʻzbekcha</span>, text: 'Oʻzbekcha' },
                    { value: 'uz-cyrl', label: <span lang="uz-Cyrl">Ўзбекча</span>, text: 'Ўзбекча' },
                    { value: 'ru', label: <span lang="ru">Русский</span>, text: 'Русский' },
                    { value: 'en', label: <span lang="en">English</span>, text: 'English' },
                  ]}
                  value={language}
                />
              </div>
            </div>

            {selected ? (
              <div className="rounded-xl bg-weak/60 p-3.5" data-composer-record="">
                <IntakeRecordSummary
                  chartHref={null}
                  chartLabel={copy.review}
                  copied={recordCopied}
                  disabled={locked}
                  onCopy={copyRecordIntoHistory}
                  onRetry={() => setRecordToken((current) => current + 1)}
                  state={record}
                />
              </div>
            ) : null}
          </form>
        </SectionRow>

        <Divider />

        {/* THE CASE. What a complete case carries is listed beside the field,
            as a prompt rather than as more fields. */}
        <SectionRow
          aside={
            <ul className="m-0 mt-2 grid list-none gap-1.5 p-0 text-paragraph-xs text-muted-foreground" aria-label={copy.includeTitle}>
              <li className="text-label-xs text-foreground">{copy.includeTitle}</li>
              {copy.include.map((item) => (
                <li className="flex items-center gap-1.5" key={item}>
                  <RiIcon className="text-sm text-soft-foreground" name="add-line" />
                  {item}
                </li>
              ))}
            </ul>
          }
          data-composer-editor=""
          description={<span id="composer-help">{copy.help}</span>}
          title={<label htmlFor="composer-history">{copy.history}</label>}
          titleId="composer-history-title"
        >
          {sourceJob && selectedId === requested && recoveryOwner === recoveryIdentity && recoveryState !== 'idle' ? (
            <div className="grid gap-2 rounded-xl bg-weak/60 p-3.5 text-paragraph-sm" data-testid="submitted-case-recovery">
              <p className="m-0" role="status">{t(`intakeRecovery_${recoveryState}`, recoveryState === 'loading' ? 'Loading the earlier case…' : recoveryState === 'offer' ? 'Your current draft is unchanged. You can review the earlier submitted case below.' : recoveryState === 'restored' ? 'The earlier submitted case was restored for review. No generation has started.' : 'The earlier case could not be loaded. Your current draft is unchanged.')}</p>
              {recoveredJob && recoveredOutcome && recoveredJob.patient_id === selectedId && recoveredJob.result?.artifact_type === 'clinical_context_assessment' ? <HeldDetail job={recoveredJob} outcome={recoveredOutcome} lang={lang} t={t} /> : null}
              {recoveredCase && recoveryState === 'offer' ? (
                <details className="group/rec grid gap-2">
                  <summary className="inline-flex min-h-10 cursor-pointer list-none items-center gap-1.5 text-label-sm text-primary [&::-webkit-details-marker]:hidden">
                    <RiIcon className="text-lg transition-transform duration-200 group-open/rec:rotate-90" name="arrow-right-s-line" />
                    {t('intakeRecoveryReview', 'Review the earlier case')}
                  </summary>
                  <pre data-recovery-case-text="" className="m-0 max-h-64 overflow-auto rounded-[10px] bg-surface-1 p-3 font-sans text-paragraph-sm whitespace-pre-wrap [overflow-wrap:anywhere] ring-1 ring-line ring-inset">{recoveredCase.case_history_text}</pre>
                  <Button className="justify-self-start" disabled={session.readOnly || submitting || documentIds.length > 0 || uploadsPending > 0} onClick={() => restoreSubmittedCase(recoveredCase)} size="sm" variant="secondary">{t('intakeRecoveryUse', 'Use this earlier case')}</Button>
                  {documentIds.length > 0 || uploadsPending ? <p className="m-0 text-paragraph-xs text-muted-foreground">{t('intakeRecoveryAttachedDraft', 'Your current draft has attachments. Keep it, or finish reviewing its attachments before replacing the text.')}</p> : null}
                </details>
              ) : null}
              {recoveredCase?.attachments_require_review ? <p className="m-0 text-paragraph-xs text-warning" role="note">{t('intakeRecoveryAttachments', 'The earlier case included attachments. They have not been restored. Review and attach the required documents again before generating.')}</p> : null}
              {priorDraft && recoveredCase?.patient_id === selectedId ? (
                <Button className="justify-self-start" disabled={session.readOnly || submitting || documentIds.length > 0 || uploadsPending > 0} onClick={() => {
                  if (priorDraft.patientId !== selectedId) return;
                  setHistory(priorDraft.history); setGender(priorDraft.gender); setLanguage(priorDraft.language);
                  writeDraft({ ...priorDraft, scope: draftOwner }); setPriorDraft(null); setRecoveryState('offer');
                }} size="sm" variant="secondary">{t('intakeRecoveryUndo', 'Restore my previous draft')}</Button>
              ) : null}
            </div>
          ) : null}
          {/* Align UI textarea: the counter sits inside the field's frame. */}
          <div className="group/ta grid overflow-hidden rounded-[10px] bg-surface-1 shadow-regular-xs ring-1 ring-line ring-inset transition duration-200 focus-within:shadow-focus-primary focus-within:ring-primary hover:ring-line-strong has-disabled:bg-weak has-disabled:shadow-none">
            <textarea
              aria-describedby="composer-help composer-message"
              className="uz-bare min-h-64! w-full resize-y px-3.5 pt-3 pb-1 text-paragraph-md leading-relaxed text-foreground placeholder:text-soft-foreground disabled:cursor-not-allowed xl:min-h-72!"
              disabled={locked}
              form="composer-form"
              id="composer-history"
              onChange={(event) => setHistory(event.target.value)}
              placeholder={copy.placeholder}
              rows={3}
              value={history}
            />
            <div className="flex items-center justify-between gap-2 px-3.5 pt-1 pb-2.5">
              <span className="text-paragraph-xs text-soft-foreground" id="composer-history-limit">
                {overWords ? copy.tooManyWords(caseWords) : historyReady ? null : copy.required}
              </span>
              <span
                aria-live="polite"
                className={`min-w-48 text-right text-paragraph-xs tabular-nums ${historyReady && !overWords ? 'text-soft-foreground' : 'text-danger'}`}
                data-testid="composer-word-counter"
              >
                {copy.wordsOfMax(CASE_HISTORY_MAX_WORDS, { used: formatNumber(lang, caseWords) })}
              </span>
            </div>
          </div>
        </SectionRow>

        <Divider />

        {/* A CASE HISTORY BELONGS TO EXACTLY ONE PATIENT, INCLUDING THE PART
            THAT ARRIVES FROM A FILE. `key` gives each patient their own
            attachment list; the guards close the in-flight upload hole. */}
        <SectionRow
          data-composer-documents=""
          description={composer.extractedNote}
          title={
            <>
              {composer.attach}
              <span className="ml-1.5 text-paragraph-sm text-soft-foreground">{copy.documentsOptional.split(':')[0]}</span>
            </>
          }
          titleId="composer-documents-title"
        >
          {selected ? (
            <ComposerAttachments
              disabled={locked}
              key={selected.patient_id}
              patientId={selected.patient_id}
              /* Every listed document, sent once as its own source; its text is
                 never appended to the case history (FE-2, lib/attached-documents). */
              onDocumentIds={(ids, forPatient) => {
                if (forPatient !== boundNowRef.current) return;
                if (ids.length) caseEditVersion.current += 1;
                setDocumentIds((current) => (current.join(',') === ids.join(',') ? current : ids));
              }}
              onPendingChange={(count) => { if (count > 0) caseEditVersion.current += 1; setUploadsPending(count); }}
            />
          ) : (
            <ComposerAttachmentsPlaceholder />
          )}
        </SectionRow>
      </div>

      {/* THE FOOTER: whether the case is ready, whom Generate is for, and
          Generate. Pinned to the panel's foot, and to the viewport's foot
          below xl, so the action is always in view. */}
      <div
        className="@container/action sticky bottom-0 z-[var(--uz-z-sticky-local)] grid gap-3 rounded-b-xl border-t border-line bg-surface-1/95 px-5 py-4 backdrop-blur sm:px-6 xl:static xl:bg-surface-1"
        data-composer-action=""
      >
        <div id="composer-message" role={message || unconfirmed ? 'alert' : 'status'}>
          {unconfirmed ? (
            <Alert size="small" status="warning" variant="lighter">{copy.unconfirmed}</Alert>
          ) : message ? (
            <Alert size="small" status={messageStatus} variant="lighter">{message}</Alert>
          ) : null}
        </div>
        {labelLines && labelLines.signature === draftSignature ? (
          <div className="grid gap-2" data-label-lines="">
            <ul className="m-0 grid list-disc gap-1 pl-5 text-paragraph-sm">
              {labelLines.lines.map((row) => (
                <li data-label-line={`${row.source_id}#${row.line}`} key={`${row.source_id}#${row.line}`}>
                  {fill(
                    row.source_id === 'case_history'
                      ? t('composerLabelLineCase', 'Case history, line {line}')
                      : row.source_id.startsWith('document:')
                        ? t('composerLabelLineDocument', 'Attached document, line {line}')
                        : t('composerLabelLineRecord', 'Patient record, line {line}'),
                    { line: formatNumber(lang, row.line) },
                  )}
                </li>
              ))}
            </ul>
            <div className="flex flex-wrap gap-2">
              <Button
                data-label-lines-release=""
                disabled={session.readOnly || submitting}
                onClick={() => void submit(null, { release: labelLines.lines })}
                size="sm"
                variant="secondary"
              >
                {t('composerLabelLinesRelease', 'No names or identifiers — send these lines as written')}
              </Button>
              <Button
                data-label-lines-withhold=""
                disabled={session.readOnly || submitting}
                onClick={() => void submit(null, { withhold: labelLines.lines })}
                size="sm"
                variant="ghost"
              >
                {t('composerLabelLinesWithhold', 'Generate without these lines')}
              </Button>
            </div>
          </div>
        ) : null}
        {nameWords && nameWords.signature === draftSignature ? (
          <div className="grid gap-2" data-name-words="" ref={nameWarningRef} role="alert" tabIndex={-1}>
            <Alert size="small" status="warning" variant="lighter">
              {fill(t('composerNameWordsWarning', "These words in the case match the patient's name: {words}. They will be treated as the name and hidden from the AI and from evidence searches, so information about them may be lost. Check the patient's name, or submit anyway."), { words: nameWords.words.join(', ') })}
            </Alert>
            <div className="flex flex-wrap gap-2">
              <Button
                data-name-words-submit=""
                disabled={session.readOnly || submitting}
                onClick={() => void submit(null, { ...nameWords.decision, nameChecked: true })}
                size="sm"
                variant="secondary"
              >
                {t('composerNameWordsSubmit', 'Submit anyway')}
              </Button>
              <Button
                data-name-words-edit=""
                onClick={() => { setNameWords(null); document.getElementById('composer-history')?.focus(); }}
                size="sm"
                variant="ghost"
              >
                {t('composerNameWordsEdit', 'Edit case')}
              </Button>
            </div>
          </div>
        ) : null}
        {unconfirmed ? (
          <LinkButton className="justify-self-start" href="/dashboard/inbox" size="sm" variant="secondary">{copy.queue}</LinkButton>
        ) : null}
        {joinedJobId ? (
          <Alert
            action={<LinkButton href={`/dashboard/composer?job_id=${encodeURIComponent(joinedJobId)}`} size="sm" variant="secondary">{t('intakeJoinedOpen', 'Open it')}</LinkButton>}
            role="alert"
            size="large"
            status="warning"
            variant="lighter"
          >
            {t('intakeJoinedRunning', 'A generation for this patient from your earlier text is still running. Your changes were not used. Open it to follow or cancel it, then generate again with your changes.')}
          </Alert>
        ) : null}
        {reusedJobId ? (
          <Alert
            action={
              <>
                <LinkButton data-reused-open="" href={`/dashboard/composer?job_id=${encodeURIComponent(reusedJobId)}`} size="sm" variant="secondary">{t('intakeReusedOpen', 'Open that plan')}</LinkButton>
                <Button data-reused-regenerate="" disabled={session.readOnly || submitting} onClick={() => void submit(null, { regenerate: true })} size="sm" variant="ghost">
                  {t('intakeRegenerate', 'Regenerate')}
                </Button>
              </>
            }
            data-reused-plan={reusedJobId}
            role="status"
            size="large"
            status="information"
            variant="lighter"
          >
            {t('intakeReusedPlan', 'This exact case already produced a plan for this patient, so no new generation was run. Open that plan, or regenerate to run a new generation.')}
          </Alert>
        ) : null}
        {submittedJobId ? (
          <Alert
            action={
              <>
                <LinkButton href={`/dashboard/composer?job_id=${encodeURIComponent(submittedJobId)}`} size="sm" variant="secondary">{copy.openSubmitted}</LinkButton>
                <Button disabled={session.readOnly || submitting} onClick={() => {
                  acceptedJobRef.current = null;
                  submittedRef.current = false;
                  setSubmittedJobId(null);
                  setQueued(false);
                  if (selectedId !== null) writeDraft({ patientId: selectedId, scope: draftOwner, history, gender, language });
                }} size="sm" variant="ghost">{copy.reviseSubmitted}</Button>
              </>
            }
            role="status"
            size="large"
            status="success"
            title={copy.submitted}
            variant="lighter"
          />
        ) : null}
        {queued ? (
          <p className="m-0 text-paragraph-xs text-muted-foreground" role="status">{copy.queued}. {copy.queuedBody}</p>
        ) : null}
        {draftRestored ? (
          <p className="m-0 text-paragraph-xs text-muted-foreground" role="status">{t('intakeDraftRestored', 'An unsent case history for this patient was restored in this tab.')}</p>
        ) : null}

        {/* THE ACTION ROW: the readiness state, whom Generate is for, and
            Generate. One row from 56rem of footer; narrower than that the
            readiness state takes a row of its own above the other two, so it
            is never squeezed into a column of single words (measured at
            1280x800 with a one-row layout). Either way the slot for whom
            Generate is for is sized by the footer, never by the line in it. */}
        <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-3 @4xl/action:grid-cols-[minmax(0,1fr)_18rem_auto]">
          <div className="col-span-2 flex min-w-0 items-center gap-3 @4xl/action:col-span-1">
            <ProgressCircle max={2} size={40} tone={acute ? 'danger' : requiredDone === 2 ? 'success' : 'primary'} value={requiredDone}>
              {requiredDone}/2
            </ProgressCircle>
            <div className="grid min-w-0 gap-0.5">
              <p className="m-0 text-label-sm text-foreground">
                {generationReady ? composer.statusReady : acute ? composer.statusAcute : composer.readinessTitle}
                <span className="sr-only"> · {composer.requiredDone(2, { done: formatNumber(lang, requiredDone) })}</span>
              </p>
              {selected && blockedReason ? (
                <p className="m-0 text-paragraph-xs text-muted-foreground" id="composer-generate-blocked">{blockedReason}</p>
              ) : !selected ? (
                <p className="m-0 text-paragraph-xs text-muted-foreground">{composer.noPatientYet}</p>
              ) : null}
            </div>
          </div>
          {/* WHOM GENERATE IS FOR, VISIBLE BESIDE IT, IN A SLOT THAT IS
              ALWAYS THERE. The slot's width comes from the grid (the row's
              remaining width, or 18rem from 56rem) whether the line is in it
              or not, so naming the patient - or binding one - never changes
              the room the readiness text has, and Generate keeps its box.
              Measured at 1024x820 before this: the line made the readiness
              sentence wrap and moved Generate 5-13px (composer-generate-
              patient). The ID never shortens; a long name ends in an
              ellipsis, whole in the title. */}
          <span className="flex min-w-0 justify-end" data-composer-target-slot="">
              {selected ? (() => {
                const line = fill(t('intakeGenerateFor', 'For {name} · ID {id}'), {
                  name: selected.name || selected.patient_id,
                  id: selected.patient_id
                });
                const [lead, ...rest] = line.split(' · ');
                return (
                  <p className="m-0 flex min-w-0 max-w-full text-paragraph-sm text-muted-foreground" id="composer-generate-target" title={line}>
                    <b className="min-w-0 truncate font-medium text-foreground">{lead}</b>
                    {/* A flex item drops a leading space, so the gap before the dot is a no-break space. */}
                    {rest.length ? <span className="shrink-0" data-composer-target-id="">{' · '}{rest.join(' · ')}</span> : null}
                  </p>
                );
              })() : null}
          </span>
          <FancyButton
            aria-describedby={
                [selected ? 'composer-generate-target' : '', !generationReady && !submitting && selected ? 'composer-generate-blocked' : '']
                  .filter(Boolean)
                  .join(' ') || undefined
              }
              className="max-sm:w-full"
              data-testid="composer-generate"
              disabled={locked || !generationReady}
              form="composer-form"
              size="lg"
              type="submit"
            >
              {submitting ? <RiIcon className="animate-spin text-lg motion-reduce:animate-none" name="loader-4-line" /> : null}
              {submitting ? copy.generating : copy.generate}
              {submitting ? null : <RiIcon className="text-lg" name="arrow-right-line" />}
            </FancyButton>
        </div>
      </div>
    </ComposerShell>
  );
}
