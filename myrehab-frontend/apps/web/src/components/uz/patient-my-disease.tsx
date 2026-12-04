'use client';

/**
 * Patient "My disease" — health guidance chosen for the patient's diagnosis
 * and stage (GET /patient/education?lang=…).
 *
 * LAYOUT (round 4). Three figures (topics, the ones marked important, how
 * many are read), then the guidance as one card: a filter strip (topic and
 * read state) and the topics as an accordion — the title, its topic and its
 * state on one row; the text, in a readable measure, and its clinical source
 * when opened. The first topic still to read opens by itself.
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronDown } from 'lucide-react';

import { apiFetch } from '@/lib/api';
import { fill, useLanguage } from '@/lib/i18n';
import { formatNumber } from '@/lib/i18n/datetime';
import { patientUiCopy } from '@/lib/patient-ui-copy';
import { cn } from '@/lib/utils';
import { Badge } from './primitives';
import { EmptyState, ErrorState } from './states';
import { SegmentedControl } from './ui/choice';
import { Select } from './ui/field';
import { StatCard, StatStrip } from './ui/layout';
import { WbBody, WbCard, WbHeader, WbList } from './workbench';

type EducationEntry = {
  id: number;
  education_id: string;
  title: string;
  content: string;
  category: string;
  is_mandatory: boolean;
  evidence_source?: string | null;
  is_read: boolean;
};

type EducationResponse = {
  total: number;
  mandatory_count: number;
  categories: string[];
  entries: EducationEntry[];
};

type ReadFilter = 'all' | 'unread' | 'important';

const copy = {
  en: {
    title: 'Understanding your condition',
    description: 'Guidance selected for your diagnosis and current rehabilitation stage.',
    loading: 'Loading your health guidance',
    empty: 'No guidance is available yet.',
    emptyBody: 'Your care team will add reliable information when it is relevant to your plan.',
    required: 'Important',
    read: 'Read',
    unread: 'To read',
    source: 'Clinical source',
    error: 'We could not load your health guidance.',
    errorBody: 'Try again when your care service is available.'
  },
  uz: {
    title: 'Kasalligingizni tushunish',
    description: 'Tashxisingiz va reabilitatsiya bosqichingizga mos tavsiyalar.',
    loading: 'Sogʻliq boʻyicha tavsiyalar yuklanmoqda',
    empty: 'Hozircha tavsiyalar mavjud emas.',
    emptyBody: 'Parvarish jamoangiz rejangizga mos ishonchli maʼlumotlarni qoʻshadi.',
    required: 'Muhim',
    read: 'Oʻqilgan',
    unread: 'Oʻqish kerak',
    source: 'Klinik manba',
    error: 'Sogʻliq boʻyicha tavsiyalarni yuklab boʻlmadi.',
    errorBody: 'Tibbiy xizmat qayta ishlaganda yana urinib koʻring.'
  },
  ru: {
    title: 'Понимание вашего заболевания',
    description: 'Рекомендации с учётом диагноза и текущего этапа реабилитации.',
    loading: 'Загружаем рекомендации',
    empty: 'Пока нет доступных рекомендаций.',
    emptyBody:
      'Лечащая команда добавит проверенную информацию, когда она понадобится в вашем плане.',
    required: 'Важно',
    read: 'Прочитано',
    unread: 'Прочитать',
    source: 'Клинический источник',
    error: 'Не удалось загрузить рекомендации.',
    errorBody: 'Повторите попытку, когда медицинский сервис будет доступен.'
  },
  'uz-Cyrl': {
    title: 'Касаллигингизни тушуниш',
    description: 'Ташхисингиз ва реабилитация босқичингизга мос тавсиялар.',
    loading: 'Соғлиқ бўйича тавсиялар юкланмоқда',
    empty: 'Ҳозирча тавсиялар мавжуд эмас.',
    emptyBody: 'Парвариш жамоангиз режангизга мос ишончли маълумотларни қўшади.',
    required: 'Муҳим',
    read: 'Ўқилган',
    unread: 'Ўқиш керак',
    source: 'Клиник манба',
    error: 'Соғлиқ бўйича тавсияларни юклаб бўлмади.',
    errorBody: 'Тиббий хизмат қайта ишлаганда яна уриниб кўринг.'
  }
} as const;

export function PatientMyDisease() {
  const { lang } = useLanguage();
  const c = copy[lang];
  const ui = patientUiCopy[lang].disease;
  const [nonce, setNonce] = useState(0);
  const [result, setResult] = useState<{
    nonce: number;
    data: EducationResponse | null;
    failed: boolean;
  }>({ nonce: -1, data: null, failed: false });
  const [category, setCategory] = useState('all');
  const [filter, setFilter] = useState<ReadFilter>('all');
  /* null until the reader toggles a topic: until then the first topic still
     to read (an important one first) is the open one. */
  const [openIds, setOpenIds] = useState<Set<string> | null>(null);
  const retry = useCallback(() => setNonce((value) => value + 1), []);

  useEffect(() => {
    let active = true;
    const request = nonce;
    (async () => {
      try {
        const response = await apiFetch(`/patient/education?lang=${encodeURIComponent(lang)}`);
        if (!response.ok) throw new Error(String(response.status));
        const data = (await response.json()) as EducationResponse;
        if (active) setResult({ nonce: request, data, failed: false });
      } catch {
        if (active) setResult({ nonce: request, data: null, failed: true });
      }
    })();
    return () => {
      active = false;
    };
  }, [lang, nonce]);

  const entries = useMemo(() => result.data?.entries ?? [], [result.data]);
  const firstToRead = useMemo(
    () =>
      (entries.find((entry) => entry.is_mandatory && !entry.is_read) ??
        entries.find((entry) => !entry.is_read) ??
        entries[0])?.education_id ?? null,
    [entries]
  );

  if (result.nonce !== nonce) return <DiseaseSkeleton label={c.loading} />;
  if (result.failed || !result.data)
    return <ErrorState heading={c.error} body={c.errorBody} onRetry={retry} />;
  if (entries.length === 0) return <EmptyState title={c.empty} description={c.emptyBody} />;

  const data = result.data;
  const open = openIds ?? new Set(firstToRead ? [firstToRead] : []);
  const toggle = (id: string) => {
    const next = new Set(open);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setOpenIds(next);
  };
  const readCount = entries.filter((entry) => entry.is_read).length;
  const categories = data.categories?.length ? data.categories : [...new Set(entries.map((entry) => entry.category))];
  const shown = entries.filter(
    (entry) =>
      (category === 'all' || entry.category === category) &&
      (filter === 'all' || (filter === 'unread' ? !entry.is_read : entry.is_mandatory))
  );

  return (
    <div className="grid min-w-0 gap-section">
      <StatStrip className="grid-cols-3">
        <StatCard label={ui.topicsFigure} value={<span className="tabular-nums">{formatNumber(lang, data.total)}</span>} />
        <StatCard label={ui.importantFigure} value={<span className="tabular-nums">{formatNumber(lang, data.mandatory_count)}</span>} />
        <StatCard label={ui.readFigure} value={<span className="tabular-nums">{fill(ui.readValue, { read: readCount, total: entries.length })}</span>} />
      </StatStrip>

      <WbCard aria-labelledby="pt-disease-title">
        <WbHeader
          title={c.title}
          titleId="pt-disease-title"
          meta={ui.topicCount(data.total)}
          description={c.description}
        />
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3">
          <Select
            aria-label={ui.categoryLabel}
            className="w-full sm:w-64"
            value={category}
            onValueChange={setCategory}
            options={[{ value: 'all', label: ui.allCategories }, ...categories.map((item) => ({ value: item, label: item }))]}
          />
          <SegmentedControl<ReadFilter>
            className="w-full sm:w-auto"
            label={ui.showLabel}
            value={filter}
            onChange={setFilter}
            options={[
              { value: 'all', label: ui.all },
              { value: 'unread', label: ui.toRead },
              { value: 'important', label: ui.important }
            ]}
          />
        </div>
        <WbBody flush>
          {shown.length === 0 ? (
            <EmptyState
              size="inline"
              variant="no-results"
              onClearFilters={() => {
                setCategory('all');
                setFilter('all');
              }}
            />
          ) : (
            <WbList>
              {shown.map((entry) => {
                const isOpen = open.has(entry.education_id);
                const bodyId = `pt-disease-${entry.education_id}`;
                return (
                  <li className="min-w-0" data-education-id={entry.education_id} key={entry.education_id}>
                    <article aria-label={entry.title}>
                      {/* The WAI-ARIA accordion: the heading holds the button,
                          the whole 64px row is the target. */}
                      <h3 className="m-0">
                        <button
                          aria-controls={bodyId}
                          aria-expanded={isOpen}
                          className="flex min-h-16 w-full min-w-0 items-center gap-3 px-panel py-3 text-left transition-colors duration-200 hover:bg-weak focus-visible:bg-weak"
                          onClick={() => toggle(entry.education_id)}
                          type="button"
                        >
                          <span className="grid min-w-0 flex-1 gap-0.5">
                            <span className="text-label-sm break-words text-foreground">{entry.title}</span>
                            <span className="text-paragraph-xs font-normal text-muted-foreground">{entry.category}</span>
                          </span>
                          <Badge
                            className="shrink-0"
                            dot={!entry.is_read}
                            tone={entry.is_mandatory ? 'warning' : entry.is_read ? 'success' : 'neutral'}
                          >
                            {entry.is_mandatory ? c.required : entry.is_read ? c.read : c.unread}
                          </Badge>
                          <ChevronDown
                            aria-hidden="true"
                            className={cn(
                              'size-5 shrink-0 text-soft-foreground transition-transform duration-200 motion-reduce:transition-none',
                              isOpen && 'rotate-180'
                            )}
                          />
                        </button>
                      </h3>
                      <div className="grid gap-4 px-panel pb-5" hidden={!isOpen} id={bodyId}>
                        {/* Running text keeps a readable measure. */}
                        <p className="max-w-3xl text-body-patient text-pretty whitespace-pre-line text-foreground">{entry.content}</p>
                        {entry.evidence_source ? (
                          <p className="text-paragraph-xs text-muted-foreground">
                            {c.source}: {entry.evidence_source}
                          </p>
                        ) : null}
                      </div>
                    </article>
                  </li>
                );
              })}
            </WbList>
          )}
        </WbBody>
      </WbCard>
    </div>
  );
}

/** The page's shape while the guidance loads: the figures and the topic rows. */
function DiseaseSkeleton({ label }: { label: string }) {
  const bone = 'uz-shimmer rounded-full bg-weak';
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="grid grid-cols-3 gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line">
        {[0, 1, 2].map((cell) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={cell}>
            <span className={cn(bone, 'h-3 w-20')} />
            <span className="uz-shimmer h-7 w-12 rounded-md bg-weak" />
          </div>
        ))}
      </div>
      <WbCard aria-hidden="true" as="div">
        <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
          <span className={cn(bone, 'h-4 w-56')} />
        </div>
        {[0, 1, 2, 3, 4].map((row) => (
          <div className="grid min-h-16 content-center gap-2 border-b border-line px-panel py-3 last:border-b-0" key={row}>
            <span className={cn(bone, 'h-3.5 w-1/2')} />
            <span className={cn(bone, 'h-3 w-1/4')} />
          </div>
        ))}
      </WbCard>
    </div>
  );
}
