'use client';

import { Profiler, type ProfilerOnRenderCallback, type ReactNode } from 'react';

import { useScreenCollapsedSidebar } from '@/components/uz/shell/sidebar-state';

type WorkflowProfileEvent = {
  id: string;
  phase: 'mount' | 'update' | 'nested-update';
  actualDuration: number;
  baseDuration: number;
  startTime: number;
  commitTime: number;
};

declare global {
  interface Window {
    __UZCURE_REHAB_PROFILE__?: boolean;
    __UZCURE_REHAB_PROFILE_EVENTS__?: WorkflowProfileEvent[];
  }
}

// An explicit browser audit opt-in; no state updates, storage, or network traffic.
const recordCommit: ProfilerOnRenderCallback = (
  id, phase, actualDuration, baseDuration, startTime, commitTime,
) => {
  if (typeof window === 'undefined' || window.__UZCURE_REHAB_PROFILE__ !== true) return;
  const events = window.__UZCURE_REHAB_PROFILE_EVENTS__ ??= [];
  events.push({ id, phase, actualDuration, baseDuration, startTime, commitTime });
  if (events.length > 500) events.splice(0, events.length - 500);
};

export function RehabWorkflowSurface({ children }: { children: ReactNode }) {
  /* The composer's three screens share the icon-rail sidebar at 1024-1599px,
     stamped before paint by app/layout.tsx and kept here for the route's
     whole life, so the hand-over between them never moves the shell. */
  useScreenCollapsedSidebar(true);
  return (
    <Profiler id="rehab-workflow" onRender={recordCommit}>
      <div className="rehab-workflow" data-rehab-workflow="">{children}</div>
    </Profiler>
  );
}
