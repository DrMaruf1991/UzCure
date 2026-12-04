'use client';

/**
 * MyHub (/dashboard/news) — the doctor's professional-learning hub.
 *
 *   identity band   the recorded specialty and its verification, and the
 *                   learning figures /doctor/education/stats sent
 *   figures         learning items, unread journals, completed cases,
 *                   questions answered — "—" for a figure nobody sent
 *   sections        Today (a digest: today's reading, question of the day,
 *                   case of the week, next event), News, Board Exams,
 *                   Clinical Cases, Congress & CME, Saved
 *   reader          an item opens into a drawer that reads it in full and
 *                   offers its one action (components/uz/myhub/reader.tsx)
 *
 * States: loading · signed-out · forbidden · error · no specialty · specialty
 * pending · empty · ready. No feed is ever shown for a specialty the platform
 * does not hold (ADD-SPEC-005).
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Award, Bookmark, Brain, CalendarDays, Check, CheckCircle2, Clock, GraduationCap, MapPin, Newspaper, RotateCcw, Sparkles, Stethoscope, Video } from 'lucide-react';

import { apiFetch } from '@/lib/api';

import { fill, useLanguage, type LanguageCode } from '@/lib/i18n';

import { useSpecialtyNames } from '@/lib/specialties';

import { readCollection, readObject } from '@/lib/payload';
import { formatDateTime, formatPartialDate } from '@/lib/i18n/datetime';
import { myhubCopy, type MyhubCopy } from '@/lib/myhub-copy';
import { SPECIALTY_STEP_ROUTE } from '@/lib/doctor-specialty';
import { Button, LinkButton } from '@/components/uz/primitives';
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from '@/components/uz/states';
import { Alert } from '@/components/uz/ui/alert';
import { StatCard, StatStrip } from '@/components/uz/ui/layout';
import { Tabs } from '@/components/uz/ui/tabs';
import { FeedSection, TodayDigest, type FeedFilter, type HubCardModel } from '@/components/uz/myhub/feed';
import { MyhubGateCard, MyhubHero, MyhubSkeleton, type HeroStatus, type StudyStats } from '@/components/uz/myhub/hero';
import { pick, plain, text, type Dict } from '@/components/uz/myhub/parts';



type JournalItem = {

  id: number;

  title?: string | null;

  title_ru?: string | null;

  title_uz?: string | null;

  source?: string | null;

  specialty?: string | null;

  evidence_level?: string | null;

  summary?: string | null;

  bottom_line?: string | null;

  relevance_to_doctor?: string | null;
  relevance_to_doctor_ru?: string | null;
  relevance_to_doctor_uz?: string | null;

  quality_narrative?: string | null;

  limitations_note?: string | null;

  read_time_minutes?: number | null;

  is_read?: boolean;

  is_saved?: boolean;

  is_retracted?: boolean;

  published_at?: string | null;
  pub_date?: string | null;

};



type ClinicalCase = {

  id: number;

  case_type?: string | null;

  title?: string | null;

  title_ru?: string | null;

  title_uz?: string | null;

  specialty?: string | null;

  difficulty?: string | number | null;

  week_label?: string | null;

  is_completed?: boolean;

  is_correct?: boolean | null;

  content?: Record<string, unknown> | null;
  content_ru?: Record<string, unknown> | null;
  content_uz?: Record<string, unknown> | null;

};



type CmeEvent = {

  id: number;

  name?: string | null;

  name_ru?: string | null;

  name_uz?: string | null;

  event_type?: string | null;

  organizer?: string | null;

  start_date?: string | null;

  end_date?: string | null;

  location_city?: string | null;

  location_country?: string | null;

  is_virtual?: boolean;

  cpd_credits?: number | null;

  registration_url?: string | null;

};



type BoardQuestion = {

  id: number;

  specialty?: string | null;

  question_en?: string | null;

  question_ru?: string | null;

  question_uz?: string | null;

  scenario_en?: string | null;

  scenario_ru?: string | null;

  scenario_uz?: string | null;

  difficulty_proxy?: number | null;

  reference?: string | null;

  is_answered?: boolean;

};

type Profession = {

  specialty?: string | null;

  subspecialties?: string[];

  status?: string | null;

  pending_change?: unknown;

};

type MyHubTab = 'today' | 'news' | 'boards' | 'cases' | 'cme' | 'saved';



type State = 'loading' | 'signed-out' | 'forbidden' | 'ready' | 'empty' | 'error';

/**
 * What each MyHub section's request actually answered.
 *
 * Every non-2xx answer used to become `[]`, so a section the server REFUSED
 * because the doctor has no recorded specialty (409 verified_specialty_required,
 * doctor_education_extra.py:144 / :423; 428 SPECIALTY_REQUIRED on the web hold,
 * deps/__init__.py:236) and a section whose request FAILED both rendered as
 * "No eligible learning items are available for this specialty yet" — a claim
 * about content for a specialty the platform does not know.
 */
export type SectionAnswer = 'ok' | 'specialty-required' | 'failed';

export async function sectionAnswer(response: Response): Promise<SectionAnswer> {
  if (response.ok) return 'ok';
  if (response.status === 409 || response.status === 428) {
    try {
      const body = (await response.clone().json()) as { error?: { code?: unknown; message?: unknown }; detail?: unknown };
      const said = [body?.error?.code, body?.error?.message, body?.detail].map((v) => String(v ?? '').toLowerCase());
      if (said.some((v) => v.includes('verified_specialty_required') || v.includes('specialty_required'))) return 'specialty-required';
    } catch {
      /* an unreadable refusal is a failure, not a specialty verdict */
    }
  }
  return 'failed';
}

/**
 * Whether the platform has a specialty on record for this doctor. Keyed on the
 * profile's `specialty` being present and its status, never on a placeholder
 * string: the backend returns `null` for placeholders (ec7b4c19, 3f5792e5). A
 * `pending` declaration is recorded — it only waits for licence verification.
 */
export function specialtyRecorded(profession: { specialty?: string | null; status?: string | null } | null): boolean {
  return Boolean(profession?.specialty) && (profession?.status === 'verified' || profession?.status === 'pending');
}



/** The first translation that exists, or '' when the item has none. */
function firstText(...values: Array<string | null | undefined>) {
  return (
    values.find((value) => typeof value === 'string' && value.trim().length > 0)?.trim() || ''
  );

}



function localizedText(

  lang: LanguageCode,

  item: { title?: string | null; title_ru?: string | null; title_uz?: string | null }

) {

  if (lang === 'ru') return firstText(item.title_ru, item.title, item.title_uz) || untitledFor(lang);

  if (lang === 'en') return firstText(item.title, item.title_uz, item.title_ru) || untitledFor(lang);

  return firstText(item.title_uz, item.title, item.title_ru) || untitledFor(lang);

}



const UNTITLED: Record<string, string> = {
  en: 'Untitled update',
  ru: 'Без заголовка',
  uz: 'Sarlavhasiz',
  'uz-Cyrl': 'Сарлавҳасиз'
};

/* firstText() returns '' when a record carries no text in any language, and
   every caller renders the result straight into an <h3>. That shipped an empty
   heading — invisible to a reader and unlabelled to a screen reader. This is
   the fallback UNTITLED was declared for. */
function untitledFor(lang: LanguageCode) {
  return UNTITLED[lang as string] ?? UNTITLED.en;
}

/**
 * The reader's-language reading of `relevance_to_doctor`.
 *
 * The contract (be/app/schemas/education.py DoctorJournalFeedBase) already
 * sends `relevance_to_doctor_ru`/`_uz` alongside the English original — the
 * reader (myhub/reader.tsx) reads all three via its own `pick()`. This card's
 * teaser was reading only the unsuffixed English field, so ru/uz/uz-Cyrl
 * readers saw an English teaser on every card even though the server had
 * already sent a translation — not a backend gap (SR-I18N-SERVER-TEXT applies
 * to fields the contract has no translated variant for at all, which this is
 * not).
 */
function localizedRelevance(lang: LanguageCode, item: JournalItem) {
  if (lang === 'ru') return firstText(item.relevance_to_doctor_ru, item.relevance_to_doctor, item.relevance_to_doctor_uz);
  if (lang === 'en') return firstText(item.relevance_to_doctor, item.relevance_to_doctor_uz, item.relevance_to_doctor_ru);
  return firstText(item.relevance_to_doctor_uz, item.relevance_to_doctor, item.relevance_to_doctor_ru);
}

function localizedEventName(lang: LanguageCode, item: CmeEvent) {

  if (lang === 'ru') return firstText(item.name_ru, item.name, item.name_uz) || untitledFor(lang);

  if (lang === 'en') return firstText(item.name, item.name_uz, item.name_ru) || untitledFor(lang);

  return firstText(item.name_uz, item.name, item.name_ru) || untitledFor(lang);

}

/**
 * A server vocabulary value (case type, event type) in the reader's language.
 * A known key is translated; free text the server already wrote for people
 * passes through; an unknown snake_case KEY is never printed raw
 * (i18n:raw-server-enum) — the caller falls back to its own generic label.
 */
function vocabularyText(map: Record<string, string>, value: unknown): string {
  const raw = text(value);
  if (!raw) return '';
  const key = raw.toLowerCase().replace(/[\s-]+/g, '_');
  if (map[key]) return map[key];
  return /^[a-z0-9_]+$/.test(raw) ? '' : raw;
}

/** A case's difficulty as the service graded it, or '' when it is not one we can name. */
function difficultyText(copy: MyhubCopy, value: unknown): string {
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  const raw = text(value).toLowerCase();
  if (!raw) return '';
  if (/^\d+$/.test(raw)) return raw;
  if (['basic', 'beginner', 'easy', 'introductory'].includes(raw)) return copy.difficulty.basic;
  if (['intermediate', 'moderate', 'medium'].includes(raw)) return copy.difficulty.intermediate;
  if (['advanced', 'hard', 'difficult', 'expert'].includes(raw)) return copy.difficulty.advanced;
  return '';
}

/** The case's presenting story in the reader's language, for the card's teaser. */
function casePresentation(lang: LanguageCode, item: ClinicalCase): string {
  const raw = (item.content && typeof item.content === 'object' ? item.content : {}) as Dict;
  const alt = ((lang === 'ru' && item.content_ru) || ((lang === 'uz' || lang === 'uz-Cyrl') && item.content_uz) || null) as Dict | null;
  const content: Dict = alt ? { ...raw, ...alt } : raw;
  const suffix = lang === 'ru' ? '_ru' : lang === 'en' ? '' : '_uz';
  const presentation = suffix && content[`presentation${suffix}`] != null ? content[`presentation${suffix}`] : content.presentation;
  if (presentation && typeof presentation === 'object') {
    const p = presentation as Dict;
    return text(p.history) || text(p.chief_complaint);
  }
  return text(presentation);
}

function shortDate(lang: LanguageCode, value: string | null | undefined) {
  return value ? formatDateTime(lang, value, { day: 'numeric', month: 'short' }) : '';
}



export function DoctorNewsGate() {

  const { lang, t } = useLanguage();

  const specialties = useSpecialtyNames();

  const copy = myhubCopy[lang];

  const [state, setState] = useState<State>('loading');

  const [journals, setJournals] = useState<JournalItem[]>([]);

  const [cases, setCases] = useState<ClinicalCase[]>([]);

  const [events, setEvents] = useState<CmeEvent[]>([]);

  const [questions, setQuestions] = useState<BoardQuestion[]>([]);
  /* An error-aware empty state for the feeds was started and never finished:
     a `feedFailures` counter was declared here and then neither set nor read,
     so a tab whose feed FAILED still reads as "nothing eligible". Each section
     now carries its own answer (`answers`), and a failed one says so in its
     own place. */

  const [stats, setStats] = useState<StudyStats | null>(null);

  const [profession, setProfession] = useState<Profession | null>(null);

  const [answers, setAnswers] = useState<SectionAnswer[]>([]);

  const [activeTab, setActiveTab] = useState<MyHubTab>('today');



  useEffect(() => {

    let active = true;

    async function load() {

      try {

        // WorkspaceShell has already resolved the authenticated doctor session

        // before this gate can mount. The data calls below still fail closed on

        // 401/403 so an expired or revoked session cannot reveal stale content.

        const responses = await Promise.all([

          apiFetch('/doctor/education/journal-feed?limit=8'),

          apiFetch('/doctor/education/clinical-cases?limit=6'),

          apiFetch('/doctor/education/cme/events?limit=6'),

          apiFetch('/doctor/education/stats'),

          apiFetch('/doctor/education/board-questions?limit=6')

        ]);

        // The stable doctor profile endpoint is the single read contract across

        // production and preview deployments. Specialty verification metadata

        // is additive there; older deployments still return the authoritative

        // specialty without forcing a failed request to a newer route.

        const professionResponse = await apiFetch('/doctors/me/profile');

        if (responses.some((response) => response.status === 401))

          return active && setState('signed-out');

        if (responses.some((response) => response.status === 403))

          return active && setState('forbidden');

        // Each feed is read with `.filter`/`.length` during render. The education

        // endpoints return a bare list in some deployments and a wrapped object in

        // others, so accept both here and reject anything else at the parse.

        const [nextJournals, nextCases, nextEvents, nextStats, nextQuestions] = await Promise.all([

          responses[0].ok

            ? readCollection<JournalItem>(responses[0], 'journal feed', 'articles', 'items')

            : [],

          responses[1].ok

            ? readCollection<ClinicalCase>(responses[1], 'clinical cases', 'cases', 'items')

            : [],

          responses[2].ok

            ? readCollection<CmeEvent>(responses[2], 'CME events', 'events', 'items')

            : [],

          responses[3].ok ? readObject<StudyStats>(responses[3], 'education stats') : null,

          responses[4].ok

            ? readCollection<BoardQuestion>(responses[4], 'board questions', 'questions', 'items')

            : []

        ]);

        /* The profile is what decides whether MyHub may personalise at all. If it
           cannot be read, that is a failure to report — not a doctor without a
           specialty. */
        if (!professionResponse.ok && professionResponse.status !== 401 && professionResponse.status !== 403) throw new Error('doctor profile');

        const nextAnswers = await Promise.all([responses[0], responses[1], responses[2], responses[4]].map(sectionAnswer));

        const nextProfession = professionResponse.ok

          ? (() => {

              return readObject<Profession & {

                specialty_status?: string | null;

                subspecialties?: string[];

              }>(professionResponse, 'doctor profession').then((profile) => ({

                specialty: profile.specialty,

                subspecialties: profile.subspecialties,

                status: profile.specialty_status ?? profile.status ?? null,

                pending_change: profile.pending_change,

              }));

            })()

          : null;

        if (active) {

          setJournals(nextJournals);

          setCases(nextCases);

          setEvents(nextEvents);

          setStats(nextStats);

          setQuestions(nextQuestions);

          setProfession(await nextProfession);

          setAnswers(nextAnswers);

          setState(

            nextJournals.length || nextCases.length || nextEvents.length || nextQuestions.length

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

  }, []);

  /* answers[] order: journal feed, clinical cases, CME events, board questions. */
  const [journalAnswer = 'ok', caseAnswer = 'ok', eventAnswer = 'ok', questionAnswer = 'ok'] = answers;

  /* The four figures. A figure drawn from a section that did not answer is
     not a zero — it is "—" (StatCard value={null}). */
  const metrics = useMemo(() => {
    const failed = answers.some((answer) => answer === 'failed');
    return {
      totalLearning: failed ? null : journals.length + cases.length + events.length + questions.length,
      journalTotal: journalAnswer === 'ok' ? journals.length : null,
      unread: journalAnswer === 'ok' ? journals.filter((item) => !item.is_read).length : null,
      caseTotal: caseAnswer === 'ok' ? cases.length : null,
      completedCases: caseAnswer === 'ok' ? cases.filter((item) => item.is_completed).length : null,
      saved: journals.filter((item) => item.is_saved).length,
    };
  }, [answers, journalAnswer, caseAnswer, journals, cases, events, questions]);

  /* ------------------------------------------------------------ card models -- */

  const journalCards: HubCardModel[] = journals.map((item) => {
    const date = item.pub_date ?? item.published_at;
    const minutes = typeof item.read_time_minutes === 'number' ? `${item.read_time_minutes} ${t('myhubMinutes', 'min')}` : '';
    const summary = plain(pick(lang, item as unknown as Dict, 'summary_html') || text(item.summary));
    return {
      key: `journal-${item.id}`,
      kind: 'journal',
      item: item as unknown as Dict,
      kindLabel: copy.kindJournal,
      // item.specialty is the backend KEY ("neurology"); it is only ever shown
      // through specialties.label() (trace fe:myhub-card-i18n).
      meta: [
        item.evidence_level ? fill(copy.evidence, { level: item.evidence_level }) : specialties.label(item.specialty) ?? '',
        date ? formatPartialDate(lang, date) : '',
        minutes,
      ],
      title: localizedText(lang, item),
      // bottom_line and summary are not fields the journal-feed API contract
      // sends; relevance_to_doctor is, with its _ru/_uz siblings.
      teaser: localizedRelevance(lang, item) || summary[0] || '',
      status: item.is_retracted
        ? { label: copy.retracted, tone: 'danger', dot: true }
        : item.is_read
          ? { label: copy.read, tone: 'neutral', icon: <Check aria-hidden="true" className="size-3.5" /> }
          : { label: copy.unread, tone: 'brand', dot: true },
      onChange: (next) => setJournals((list) => list.map((row) => (row.id === item.id ? ({ ...row, ...next } as JournalItem) : row))),
    };
  });

  const questionCards: HubCardModel[] = questions.map((item) => ({
    key: `question-${item.id}`,
    kind: 'question',
    item: item as unknown as Dict,
    kindLabel: copy.kindQuestion,
    meta: [specialties.label(item.specialty) ?? '', typeof item.difficulty_proxy === 'number' ? fill(copy.level, { level: item.difficulty_proxy }) : ''],
    title: firstText(lang === 'ru' ? item.question_ru : lang === 'en' ? item.question_en : item.question_uz, item.question_en, item.question_ru) || untitledFor(lang),
    teaser: firstText(lang === 'ru' ? item.scenario_ru : lang === 'en' ? item.scenario_en : item.scenario_uz, item.scenario_en, item.scenario_ru),
    status: item.is_answered
      ? { label: copy.answered, tone: 'success', icon: <CheckCircle2 aria-hidden="true" className="size-3.5" /> }
      : { label: copy.unanswered, tone: 'brand', dot: true },
    onChange: (next) => setQuestions((list) => list.map((row) => (row.id === item.id ? ({ ...row, ...next } as BoardQuestion) : row))),
  }));

  const caseCards: HubCardModel[] = cases.map((item) => {
    const level = difficultyText(copy, item.difficulty);
    return {
      key: `case-${item.id}`,
      kind: 'case',
      item: item as unknown as Dict,
      kindLabel: copy.kindCase,
      // case_type falls back to nothing, never to the raw specialty key.
      meta: [
        vocabularyText(copy.caseTypes, item.case_type),
        item.week_label ? fill(copy.week, { week: item.week_label }) : '',
        level ? fill(copy.level, { level }) : '',
      ],
      title: localizedText(lang, item),
      teaser: casePresentation(lang, item),
      status: item.is_completed
        ? item.is_correct === false
          ? { label: copy.review, tone: 'warning', icon: <RotateCcw aria-hidden="true" className="size-3.5" /> }
          : { label: copy.completed, tone: 'success', icon: <CheckCircle2 aria-hidden="true" className="size-3.5" /> }
        : { label: copy.available, tone: 'brand', dot: true },
      onChange: (next) => setCases((list) => list.map((row) => (row.id === item.id ? ({ ...row, ...next } as ClinicalCase) : row))),
    };
  });

  const eventCards: HubCardModel[] = events.map((item) => {
    const place = firstText(item.location_city, item.location_country);
    const range = [shortDate(lang, item.start_date), shortDate(lang, item.end_date)].filter(Boolean).join(' – ');
    return {
      key: `event-${item.id}`,
      kind: 'event',
      item: item as unknown as Dict,
      kindLabel: vocabularyText(copy.eventTypes, item.event_type) || copy.kindEvent,
      meta: [range, text(item.organizer)],
      title: localizedEventName(lang, item),
      teaser: pick(lang, item as unknown as Dict, 'description'),
      eventDate: item.start_date,
      facts:
        item.is_virtual || place || item.cpd_credits ? (
          <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-paragraph-xs text-muted-foreground">
            {item.is_virtual || place ? (
              <span className="inline-flex items-center gap-2">
                {item.is_virtual ? <Video aria-hidden="true" className="size-4 text-soft-foreground" /> : <MapPin aria-hidden="true" className="size-4 text-soft-foreground" />}
                {item.is_virtual ? copy.online : place}
              </span>
            ) : null}
            {item.cpd_credits ? (
              <span className="inline-flex items-center gap-2">
                <Award aria-hidden="true" className="size-4 text-soft-foreground" />
                {fill(copy.cpd, { count: item.cpd_credits })}
              </span>
            ) : null}
          </p>
        ) : undefined,
      status: item.registration_url ? { label: copy.registrationOpen, tone: 'success', dot: true } : { label: copy.registrationMissing, tone: 'neutral' },
      onChange: (next) => setEvents((list) => list.map((row) => (row.id === item.id ? ({ ...row, ...next } as CmeEvent) : row))),
    };
  });



  if (state === 'loading') return <MyhubSkeleton />;

  if (state === 'signed-out') return <SignedOutState heading={copy.signInTitle} description={copy.signInBody} />;

  if (state === 'forbidden') return <ForbiddenState heading={copy.forbiddenTitle} description={copy.forbiddenBody} />;

  if (state === 'error')
    return <ErrorState heading={copy.errorTitle} body={copy.errorBody} onRetry={() => window.location.reload()} />;

  /* The backend stores the specialty as a KEY. replaceAll('_',' ') turned
     internal_medicine into "internal medicine" -- English, for every reader, on
     the one panel that tells a doctor what the platform believes their
     specialty is. lib/specialties.ts holds the 28 labels the API itself serves
     from GET /api/eb-feed/specialties. */
  const specialty = specialties.label(profession?.specialty);

  const heroStatus: HeroStatus = profession?.pending_change
    ? 'change'
    : profession?.status === 'verified'
      ? 'verified'
      : profession?.status === 'pending'
        ? 'pending'
        : 'none';

  /* ADD-SPEC-005: no feed is shown as personalised to a specialty the platform
     does not have. The sign-in selection step (OPUS-1) is where a specialty is
     chosen; MyHub only points there. */
  if (!specialtyRecorded(profession) || answers.every((answer) => answer === 'specialty-required'))
    return (
      <div className="grid gap-section">
        <MyhubHero specialty={specialty} status={heroStatus} />
        <MyhubGateCard
          action={
            <LinkButton href={`${SPECIALTY_STEP_ROUTE}?next=${encodeURIComponent('/dashboard/news')}`} size="sm" variant="primary">
              <GraduationCap aria-hidden="true" className="size-4" />
              {t('specStepTitle', 'Choose your specialty')}
            </LinkButton>
          }
          icon={<GraduationCap />}
          sentence={t('myhubNoSpecialtyBody', 'MyHub shows learning only for your own specialty. Your specialty is not recorded yet, so no news, board questions, clinical cases or congresses are shown.')}
          title={copy.noSpecialtyTitle}
          tone="info"
        />
      </div>
    );

  /* A declared specialty that the platform has not confirmed yet (backend
     bf9f9cb0: confirmed automatically once the doctor is approved, the clinic
     membership is active and the clinic is active). The feed requires a
     confirmed specialty; until then nothing is shown rather than rows that may
     belong to another specialty. */
  if (profession?.status !== 'verified')
    return (
      <div className="grid gap-section">
        <MyhubHero specialty={specialty} status={heroStatus} />
        <MyhubGateCard
          icon={<Clock />}
          sentence={t('myhubAwaitingConfirmation', 'Your specialty, {specialty}, is waiting for confirmation. MyHub opens with learning for this specialty as soon as it is confirmed.').replace('{specialty}', specialty ?? '')}
          title={copy.pendingTitle}
          tone="warning"
        />
      </div>
    );

  const failedSections = answers.filter((answer) => answer === 'failed').length;
  const awaitingVerification = answers.some((answer) => answer === 'specialty-required');
  const emptyForSpecialty = t('myhubEmptyForSpecialty', 'Nothing has been published for {specialty} yet.').replace('{specialty}', specialty ?? '');

  /* Section names and their counts, as every underline tab strip in the
     workspace draws them: no icons beside the words. */
  const tabItems: Array<{ value: MyHubTab; label: string; count?: number }> = [
    { value: 'today', label: copy.tabs[0] },
    { value: 'news', label: copy.tabs[1], count: journalAnswer === 'ok' ? journals.length : undefined },
    { value: 'boards', label: copy.tabs[2], count: questionAnswer === 'ok' ? questions.length : undefined },
    { value: 'cases', label: copy.tabs[3], count: caseAnswer === 'ok' ? cases.length : undefined },
    { value: 'cme', label: copy.tabs[4], count: eventAnswer === 'ok' ? events.length : undefined },
    { value: 'saved', label: copy.tabs[5], count: journalAnswer === 'ok' ? metrics.saved : undefined },
  ];

  const emptyTab = (title: string, icon: ReactNode) => <EmptyState description={emptyForSpecialty} icon={icon} title={title} />;

  const newsFilters: FeedFilter[] = [
    { value: 'unread', label: copy.filters.unread, test: (card) => !card.item.is_read },
    { value: 'saved', label: copy.filters.saved, test: (card) => Boolean(card.item.is_saved) },
  ];
  const boardFilters: FeedFilter[] = [
    { value: 'unanswered', label: copy.filters.unanswered, test: (card) => !card.item.is_answered },
    { value: 'answered', label: copy.filters.answered, test: (card) => Boolean(card.item.is_answered) },
  ];
  const caseFilters: FeedFilter[] = [
    { value: 'available', label: copy.filters.available, test: (card) => !card.item.is_completed },
    { value: 'completed', label: copy.filters.completed, test: (card) => Boolean(card.item.is_completed) },
  ];
  /* Online / in person only when the service says which each event is. */
  const eventFilters: FeedFilter[] | undefined = events.some((item) => typeof item.is_virtual === 'boolean')
    ? [
        { value: 'online', label: copy.online, test: (card) => card.item.is_virtual === true },
        { value: 'in-person', label: copy.inPerson, test: (card) => card.item.is_virtual === false },
      ]
    : undefined;

  const content =
    activeTab === 'today' ? (
      <TodayDigest
        empty={failedSections ? null : <EmptyState icon={<Sparkles />} title={emptyForSpecialty} />}
        slots={[
          { key: 'reading', title: copy.todayReading, description: copy.todayReadingHint, cards: journalCards.slice(0, 2), answer: journalAnswer },
          { key: 'question', title: copy.todayQuestion, description: copy.todayQuestionHint, cards: questionCards.slice(0, 1), answer: questionAnswer },
          { key: 'case', title: copy.todayCase, description: copy.todayCaseHint, cards: caseCards.slice(0, 1), answer: caseAnswer },
          { key: 'event', title: copy.todayEvent, description: copy.todayEventHint, cards: eventCards.slice(0, 1), answer: eventAnswer },
        ]}
      />
    ) : activeTab === 'news' ? (
      <FeedSection answer={journalAnswer} cards={journalCards} description={t('myhubNewsIntro', 'Practice-changing evidence distilled into what matters and what to do next.')} empty={emptyTab(copy.emptyNews, <Newspaper />)} filters={newsFilters} key="news" title={copy.tabs[1]} />
    ) : activeTab === 'boards' ? (
      <FeedSection answer={questionAnswer} cards={questionCards} description={copy.boardsIntro} empty={emptyTab(copy.emptyBoards, <Brain />)} filters={boardFilters} key="boards" title={copy.tabs[2]} />
    ) : activeTab === 'cases' ? (
      <FeedSection answer={caseAnswer} cards={caseCards} description={t('myhubCasesIntro', 'Work through focused diagnostic and management challenges, then reveal the reasoning.')} empty={emptyTab(copy.emptyCases, <Stethoscope />)} filters={caseFilters} key="cases" title={copy.tabs[3]} />
    ) : activeTab === 'cme' ? (
      <FeedSection answer={eventAnswer} cards={eventCards} description={t('myhubCmeIntro', 'Discover accredited events and learning opportunities matched to your clinical interests.')} empty={emptyTab(copy.emptyCme, <CalendarDays />)} filters={eventFilters} key="cme" title={copy.tabs[4]} />
    ) : (
      <FeedSection
        answer={journalAnswer}
        cards={journalCards}
        description={copy.savedIntro}
        empty={
          /* The Saved tab rendered an empty grid and nothing else — a blank
             panel that reads as a failed load rather than as "you have saved
             nothing". */
          <EmptyState
            action={
              <Button onClick={() => setActiveTab('news')} size="sm" variant="secondary">
                <Newspaper aria-hidden="true" className="size-4" />
                {copy.goToNews}
              </Button>
            }
            description={t('myhubSavedEmpty', 'Nothing saved yet. Open a news item and choose Save to keep it here.')}
            icon={<Bookmark />}
            title={copy.savedEmptyTitle}
          />
        }
        key="saved"
        scope={savedScope}
        title={copy.tabs[5]}
      />
    );

  return (
    <div className="grid gap-section">
      <MyhubHero specialty={specialty} stats={stats} status={heroStatus} />

      {awaitingVerification ? <Alert role="note" status="information">{t('myhubAwaitingVerification', 'Some sections open once your clinic verifies your specialty. Until then they stay closed rather than showing other specialties.')}</Alert> : null}
      {failedSections ? <Alert role="alert" status="warning">{t('myhubSectionsFailed', 'Some sections could not be loaded. What is shown is incomplete; try again later.')}</Alert> : null}

      <StatStrip className="sm:grid-cols-2 xl:grid-cols-4">
        <StatCard hint={copy.learningItemsHint} label={copy.learningItems} value={metrics.totalLearning} />
        <StatCard hint={metrics.journalTotal === null ? undefined : fill(copy.unreadJournalsHint, { total: metrics.journalTotal })} label={copy.unreadJournals} value={metrics.unread} />
        <StatCard hint={metrics.caseTotal === null ? undefined : fill(copy.completedCasesHint, { total: metrics.caseTotal })} label={copy.completedCases} value={metrics.completedCases} />
        <StatCard
          hint={typeof stats?.correct_answers === 'number' ? fill(copy.correctHint, { count: stats.correct_answers }) : undefined}
          label={copy.questionsAnswered}
          source="questions_answered"
          value={typeof stats?.questions_answered === 'number' ? stats.questions_answered : null}
        />
      </StatStrip>

      <div className="grid gap-section">
        <Tabs items={tabItems} label={copy.sections} onValueChange={setActiveTab} value={activeTab} />
        {content}
      </div>
    </div>
  );
}

const savedScope = (card: HubCardModel) => Boolean(card.item.is_saved);
