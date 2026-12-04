'use client';

import type { PlanReview } from '@/lib/plan-review-contract';
import type { PlanReviewQueueLanguage } from '@/lib/plan-review-queue-copy';

/* EXTERNAL EVIDENCE THAT COULD NOT BE READ (engine application/evidence_gaps,
   owner order 2026-10-09). The plan was generated without a source (refused,
   unavailable or late); each gap names its domain, source, reason and the
   medicines or items it concerns, and approval stays blocked until the doctor
   records a decision on the gap's finding. Shown first, above the review queue,
   never folded into it. The sentence is the server's reviewed copy in the
   reader's language (finding.detail / detail_language); this component adds
   only its own static labels and never computes readiness. */

export type EvidenceGapRow = {
  gap_id: string;
  domain: string;
  source: string;
  reason: string;
  affected_items: string[];
  finding_id: string | null;
};

type Copy = { title: string; lead: string; items: string; decided: string; pending: string; open: string };
const COPY: Record<'en' | 'ru' | 'uz' | 'uz_cyrl', Copy> = {
  en: {
    title: 'Evidence gaps — clinician must verify before release',
    lead: 'This plan was generated without some external evidence. Content in these areas rests only on the case, the exercise registry and the other sources. Approval is blocked until you record a decision on each gap.',
    items: 'Concerns', decided: 'Decision recorded', pending: 'Decision required before approval', open: 'Open decision',
  },
  ru: {
    title: 'Пробелы в доказательной базе — врач должен проверить до выдачи',
    lead: 'План составлен без части внешних доказательных данных. Содержание этих разделов основано только на данных случая, реестре упражнений и других источниках. Утверждение заблокировано, пока вы не зафиксируете решение по каждому пробелу.',
    items: 'Касается', decided: 'Решение зафиксировано', pending: 'Требуется решение до утверждения', open: 'Открыть решение',
  },
  uz: {
    title: 'Dalillardagi boʻshliqlar — berishdan oldin shifokor tekshirishi shart',
    lead: 'Reja ayrim tashqi dalillarsiz tuzildi. Bu boʻlimlardagi mazmun faqat holat maʼlumotlari, mashqlar reyestri va boshqa manbalarga asoslangan. Har bir boʻshliq boʻyicha qaror qayd etmaguningizcha tasdiqlash bloklanadi.',
    items: 'Tegishli', decided: 'Qaror qayd etilgan', pending: 'Tasdiqlashdan oldin qaror talab qilinadi', open: 'Qarorni ochish',
  },
  uz_cyrl: {
    title: 'Далиллардаги бўшлиқлар — беришдан олдин шифокор текшириши шарт',
    lead: 'Режа айрим ташқи далилларсиз тузилди. Бу бўлимлардаги мазмун фақат ҳолат маълумотлари, машқлар реестри ва бошқа манбаларга асосланган. Ҳар бир бўшлиқ бўйича қарор қайд этмагунингизча тасдиқлаш блокланади.',
    items: 'Тегишли', decided: 'Қарор қайд этилган', pending: 'Тасдиқлашдан олдин қарор талаб қилинади', open: 'Қарорни очиш',
  },
};

const isDict = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);
const str = (value: unknown): string => (typeof value === 'string' ? value : '');

/** The plan's gaps as the server delivered them; malformed rows are dropped, never guessed. */
export function evidenceGapRows(result: Record<string, unknown>): EvidenceGapRow[] {
  const rows = Array.isArray(result.evidence_gaps) ? result.evidence_gaps : [];
  return rows.filter(isDict).flatMap(row => {
    const gap_id = str(row.gap_id);
    if (!gap_id) return [];
    return [{
      gap_id, domain: str(row.domain), source: str(row.source), reason: str(row.reason),
      affected_items: (Array.isArray(row.affected_items) ? row.affected_items : []).map(str).filter(Boolean),
      finding_id: str(row.finding_id) || null,
    }];
  });
}

function copyFor(lang: PlanReviewQueueLanguage): Copy {
  const key = String(lang).toLowerCase().replace('-', '_');
  return key === 'ru' ? COPY.ru : key === 'uz' ? COPY.uz : key === 'uz_cyrl' ? COPY.uz_cyrl : COPY.en;
}

/* A gap whose finding the server put in a decision_queue task is drawn and
   decided by that task's one record (plan-review-tasks.tsx, UI-R1); only a gap
   no task carries is read here, as plan content. */
export function PlanEvidenceGaps({ result, review, lang, onOpen, decidedInTasks = [] }: {
  result: Record<string, unknown>;
  review: PlanReview | null;
  lang: PlanReviewQueueLanguage;
  onOpen?: (findingId: string) => void;
  decidedInTasks?: readonly string[];
}) {
  const gaps = evidenceGapRows(result).filter(gap => !gap.finding_id || !decidedInTasks.includes(gap.finding_id));
  if (!gaps.length) return null;
  const copy = copyFor(lang);
  const findings = (Array.isArray(result.findings) ? result.findings : []).filter(isDict);
  const decided = new Set(
    (review?.decision_queue ?? []).flatMap(task => {
      const dispositions = task.current_decision && isDict(task.current_decision.dispositions) ? task.current_decision.dispositions : {};
      return task.finding_ids.filter(id => Object.hasOwn(dispositions, id));
    }),
  );
  return (
    <section className="grid min-w-0 gap-3 rounded-[10px] border-2 border-warning px-4 py-3" role="region" aria-labelledby="plan-evidence-gaps-title" data-plan-evidence-gaps="" data-gap-count={gaps.length}>
      <h2 className="m-0 text-label-md text-warning-soft-foreground" id="plan-evidence-gaps-title">{copy.title}</h2>
      <p className="m-0 text-paragraph-sm text-foreground">{copy.lead}</p>
      <ul className="m-0 grid list-none gap-3 p-0">
        {gaps.map(gap => {
          const finding = findings.find(row => gap.finding_id && str(row.finding_id) === gap.finding_id);
          const recorded = gap.finding_id ? decided.has(gap.finding_id) : false;
          return (
            <li className="grid gap-1 rounded-md bg-warning-soft px-3 py-2" key={gap.gap_id} data-evidence-gap={gap.gap_id} data-gap-reason={gap.reason} data-gap-source={gap.source} data-gap-domain={gap.domain} data-gap-decided={recorded}>
              {/* The domain is the plan's own words for what was not read: drawn,
                  not only carried in an attribute (it was reported "not on screen"). */}
              {gap.domain ? <p className="m-0 text-label-sm text-foreground" data-gap-domain-text="">{gap.domain}</p> : null}
              {finding && str(finding.detail) ? <p className="m-0 text-paragraph-sm text-foreground" lang={str(finding.detail_language) || undefined}>{str(finding.detail)}</p> : null}
              {gap.affected_items.length ? <p className="m-0 text-paragraph-sm text-foreground" data-gap-items=""><span className="text-muted-foreground">{copy.items}: </span>{gap.affected_items.join(', ')}</p> : null}
              <p className="m-0 flex flex-wrap items-center gap-3 text-paragraph-xs">
                <span className={recorded ? 'text-muted-foreground' : 'text-warning-soft-foreground'} data-gap-decision="">{recorded ? copy.decided : copy.pending}</span>
                {gap.finding_id && onOpen ? <button className="min-h-10 rounded-md border border-line px-3 text-label-sm text-primary hover:bg-weak focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring print:hidden" type="button" data-gap-open="" onClick={() => onOpen(gap.finding_id as string)}>{copy.open}</button> : null}
              </p>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
