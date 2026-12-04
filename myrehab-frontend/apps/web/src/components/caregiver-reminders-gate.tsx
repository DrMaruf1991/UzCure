'use client';

/**
 * Reminders for the people a caregiver is linked to (GET /caregivers/my/alerts):
 * medicines, exercises, measurements, appointments and plan changes, newest
 * first, grouped by day, in the feed shape the red-flags page shares
 * (components/uz/care-alert-list.tsx). "Unread" narrows the list to what the
 * caregiver has not seen yet; it filters the rows already received.
 */
import { useCallback, useState } from 'react';
import { BellOff } from 'lucide-react';

import { apiFetch } from '@/lib/api';
import { useLanguage } from '@/lib/i18n';
import { collectionFrom, optionalCount, readObject } from '@/lib/payload';
import { communityCareCopy } from '@/lib/community-care-copy';
import { caregiverUiCopy } from '@/lib/caregiver-ui-copy';
import { CaregiverSkeleton, useCaregiverLoad, type CaregiverOutcome } from '@/components/caregiver-today-gate';
import { ErrorState, ForbiddenState, SignedOutState } from '@/components/uz/states';
import { SegmentedControl } from '@/components/uz/ui/choice';
import { CareAlertFeed } from '@/components/uz/care-alert-list';
import { severityLabel, severityTone } from '@/components/uz/care-severity';

type Alert = {
  id: number;
  patient_id: number;
  alert_type: string;
  severity: string;
  title: string;
  message: string;
  created_at: string;
  read_at?: string | null;
};
type Payload = { alerts: Alert[]; unread_count: number | null };

export function CaregiverRemindersGate() {
  const { lang, t } = useLanguage();
  const care = communityCareCopy[lang];
  const text = care.reminders;
  const ui = caregiverUiCopy[lang];
  const [show, setShow] = useState<'all' | 'unread'>('all');

  // The endpoint resolves a recovered title through the template registry, so
  // it is told which language this page is rendering in — otherwise a
  // reminder comes back in the account's preferred language inside an
  // interface set to another one. uz-Cyrl is sent as itself. `lang` is part
  // of the request, so switching language re-fetches.
  const path = `/caregivers/my/alerts?limit=20&lang=${lang}`;
  const load = useCallback(
    async (signal: AbortSignal): Promise<CaregiverOutcome<Payload>> => {
      const response = await apiFetch(path, { signal });
      if (response.status === 401) return { state: 'signed-out' };
      if (response.status === 403) return { state: 'forbidden' };
      if (!response.ok) throw new Error('caregiver-alerts');
      const body = await readObject<Record<string, unknown>>(response, 'caregiver reminders');
      return { state: 'ready', value: { alerts: collectionFrom<Alert>(body, 'caregiver reminders', 'alerts'), unread_count: optionalCount(body.unread_count) } };
    },
    [path],
  );
  const { state, value: payload, retry } = useCaregiverLoad(path, load);

  if (state === 'loading') return <CaregiverSkeleton label={text.loading} figures={2} rows={4} />;
  if (state === 'signed-out') return <SignedOutState />;
  if (state === 'forbidden') return <ForbiddenState />;
  if (state === 'error' || !payload) return <ErrorState onRetry={retry} />;

  /* `unread_count` is optional in this response. It used to be read through
     `countFrom`, whose zero default printed "Unread 0" for a caregiver the
     server had told nothing about — in the same shape as a real zero; an
     absent count renders "—". Rows written before the router rendered the
     caregiver's copy have no title and no message: the time is always shown
     and a missing title is named rather than left blank. `severity` goes
     through the shared community-care vocabulary, never the backend token. */
  const shown = show === 'unread' ? payload.alerts.filter((alert) => !alert.read_at) : payload.alerts;
  return (
    <CareAlertFeed
      actions={
        payload.alerts.length ? (
          <SegmentedControl
            label={ui.showLabel}
            onChange={setShow}
            options={[
              { value: 'all', label: ui.all },
              { value: 'unread', label: ui.unreadFilter },
            ]}
            value={show}
          />
        ) : null
      }
      description={text.body}
      empty={show === 'unread' && payload.alerts.length ? care.noUnreadAlerts : text.empty}
      emptyIcon={<BellOff />}
      figures={[
        { label: text.total, value: payload.alerts.length, source: 'caregivers/my/alerts.alerts.length' },
        { label: text.unread, value: payload.unread_count ?? null, source: 'unread_count' },
      ]}
      rows={shown.map((alert) => ({
        id: alert.id,
        kind: alert.alert_type,
        title: alert.title || text.noTitle,
        message: alert.message || null,
        whenIso: alert.created_at,
        state: alert.read_at ? text.read : text.attention,
        unread: !alert.read_at,
        severity: severityLabel(t, alert.severity) ?? text.noSeverity,
        tone: severityTone(alert.severity),
      }))}
      title={text.title}
      titleId="caregiver-reminders-title"
    />
  );
}
