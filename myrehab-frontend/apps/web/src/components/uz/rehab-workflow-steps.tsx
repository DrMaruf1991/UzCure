'use client';

import { Fragment } from 'react';

import { useLanguage } from '@/lib/i18n';
import { cn } from '@/lib/utils';
import { WbStepMark } from './workbench';

const COPY = {
  en: { label: 'Rehabilitation workflow', steps: ['Case input', 'Generation', 'Plan review'] },
  uz: { label: 'Reabilitatsiya ish jarayoni', steps: ['Klinik maʼlumotlar', 'Reja yaratish', 'Rejani koʻrib chiqish'] },
  ru: { label: 'Подготовка плана реабилитации', steps: ['Данные пациента', 'Формирование', 'Проверка плана'] },
  'uz-Cyrl': { label: 'Реабилитация иш жараёни', steps: ['Клиник маълумотлар', 'Режа яратиш', 'Режани кўриб чиқиш'] },
} as const;
export const WORKFLOW_STEPS_COPY = COPY;
const STAGES = ['input', 'progress', 'plan'] as const;

/** Orientation only: changing a stage never starts, cancels or approves a job.
 *  `inline` is the composer's compact stepper (marks joined by a rule, for a
 *  page header); the default is the full-width rail the run and review
 *  screens lay out against. */
export function RehabWorkflowSteps({ current, variant = 'rail', className, compact = false }: { current: typeof STAGES[number]; variant?: 'rail' | 'inline'; className?: string; /** Only the current step keeps its name at every width (a 17.5rem rail). */ compact?: boolean }) {
  const { lang } = useLanguage();
  const copy = COPY[lang as keyof typeof COPY] ?? COPY.en;
  const active = STAGES.indexOf(current);
  if (variant === 'inline')
    return (
      <nav className={cn('min-w-0', className)} aria-label={copy.label}>
        <ol className="m-0 flex list-none items-center gap-2 p-0">
          {STAGES.map((stage, index) => (
            <Fragment key={stage}>
              {index > 0 && !compact ? (
                <li aria-hidden="true" className={cn('h-px w-6 shrink-0 sm:w-10', index <= active ? 'bg-primary' : 'bg-line-strong')} />
              ) : null}
              <li
                aria-current={stage === current ? 'step' : undefined}
                className={cn(
                  'flex min-w-0 items-center gap-2 text-label-sm',
                  compact ? 'whitespace-normal' : 'whitespace-nowrap',
                  compact && index === active && 'flex-1',
                  index === active ? 'text-foreground' : index < active ? 'text-muted-foreground' : 'text-soft-foreground',
                )}
              >
                <WbStepMark state={index < active ? 'done' : index === active ? 'current' : 'todo'} index={index + 1} />
                {/* Below sm only the current step keeps its name; the marks carry the rest. */}
                <span className={cn(compact && 'min-w-0', index !== active && (compact ? 'sr-only' : 'max-sm:sr-only'))}>{copy.steps[index]}</span>
              </li>
            </Fragment>
          ))}
        </ol>
      </nav>
    );
  return (
    <nav className="rehab-workflow-steps" aria-label={copy.label}>
      <ol>
        {STAGES.map((stage, index) => (
          <li key={stage} aria-current={stage === current ? 'step' : undefined} data-past={index < active || undefined}>
            <span className="rehab-step-number" aria-hidden="true">{index + 1}</span>
            <span>{copy.steps[index]}</span>
          </li>
        ))}
      </ol>
    </nav>
  );
}
