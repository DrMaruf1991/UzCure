"use client";

/* The plan's own language, for tagging clinical text inside an interface in
   another language. The screen's labels are in the doctor's language; the
   plan's content keeps the language it was written in, and says so (`lang`),
   so a screen reader pronounces it and a search finds it. */
import { createContext, useContext, type ReactNode } from "react";

export const DocLangContext = createContext<string | null>(null);

export function useDocLang(): string | null {
  return useContext(DocLangContext);
}

export type HeldSentenceMarker = { path: string; label: string };

/** Identity-only rendering metadata from the API's held paths, never a clinical judgement. */
export function heldSentenceMarker(path: string, paths: ReadonlySet<string> | undefined, label: string): HeldSentenceMarker | undefined {
  return paths?.has(path) ? { path, label } : undefined;
}

export function Clin({ children, held, interfaceText = false }: { children: ReactNode; held?: HeldSentenceMarker; interfaceText?: boolean }) {
  const lang = useContext(DocLangContext);
  if (!held) return <span data-clinical-text="" lang={lang ?? undefined}>{children}</span>;
  return <>
    <span data-clinical-text={interfaceText ? undefined : ""} data-plan-held-sentence={held.path} lang={interfaceText ? undefined : lang ?? undefined}>{children}</span>
    <span className="ml-1 inline text-paragraph-xs text-warning-soft-foreground" data-plan-held-marker={held.path}>{held.label}</span>
  </>;
}
