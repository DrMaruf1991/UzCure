"use client";

/**
 * Quick search (Ctrl/⌘ K): the role's pages, and for a doctor the patients
 * assigned to them.
 *
 * Patients come from GET /doctor-patient/my — the same permission-bounded
 * roster the Patients page reads — fetched the first time the palette opens
 * and filtered here by name, ID and diagnosis. Nothing is searched on the
 * server and nothing outside the doctor's own roster can appear. If the roster
 * cannot be read the palette says so and still searches pages; it never
 * shows "no patients" for a list it did not get.
 */
import { useEffect, useId, useMemo, useRef, useState, type ComponentType } from "react";
import { useRouter } from "next/navigation";
import { CornerDownLeft, Search, UserRound } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { fill, useLanguage } from "@/lib/i18n";
import { patientChartHref } from "@/lib/links";
import { shellCopy } from "@/lib/shell-copy";
import { cn } from "@/lib/utils";
import { Avatar } from "../primitives";
import { Modal } from "../ui/modal";
import { SearchInput } from "../ui/field";
import { workspaceNav, type WorkspaceRole } from "../nav";
import { armNavigation } from "./nav-watchdog";

type RosterPatient = { patient_id: number; name?: string | null; diagnosis?: string | null };
type Roster = { state: "idle" | "ready" | "failed"; rows: RosterPatient[] };

let rosterCache: { at: number; rows: RosterPatient[] } | null = null;
const ROSTER_FRESH_MS = 60_000;

/** Case-, script-mark- and apostrophe-insensitive: an ASCII apostrophe, the
    turned comma (U+02BB) and a typographic quote after o/g all match. */
function normalise(value: string): string {
  return value
    .toLocaleLowerCase()
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/['‘’ʻʼ`´]/g, "");
}

type Result = { key: string; kind: "page" | "patient"; label: string; detail?: string; href: string; icon?: ComponentType<{ className?: string }> };

export function CommandPalette({ role, open, onClose }: { role: WorkspaceRole; open: boolean; onClose: () => void }) {
  const { lang, t } = useLanguage();
  const copy = shellCopy[lang];
  const router = useRouter();
  const listId = useId();
  const [query, setQuery] = useState("");
  const [cursor, setCursor] = useState(0);
  // A roster read in this tab within the last minute is reused as the
  // starting state; otherwise the first open fetches it.
  const [roster, setRoster] = useState<Roster>(() =>
    rosterCache && Date.now() - rosterCache.at < ROSTER_FRESH_MS ? { state: "ready", rows: rosterCache.rows } : { state: "idle", rows: [] },
  );
  const listRef = useRef<HTMLDivElement>(null);
  const searchesPatients = role === "doctor";

  useEffect(() => {
    if (!open || !searchesPatients || roster.state !== "idle") return;
    const controller = new AbortController();
    (async () => {
      const response = await apiFetch("/doctor-patient/my", { signal: controller.signal });
      if (!response.ok) throw new Error(`doctor-patient/my ${response.status}`);
      const payload = (await response.json()) as unknown;
      const rows = Array.isArray(payload)
        ? (payload as RosterPatient[])
        : payload && typeof payload === "object" && Array.isArray((payload as { items?: unknown[] }).items)
          ? (payload as { items: RosterPatient[] }).items
          : [];
      rosterCache = { at: Date.now(), rows };
      setRoster({ state: "ready", rows });
    })().catch(() => {
      // A timeout is a failure the panel states; only this effect's own
      // cleanup (a newer request, leaving the page) is silent.
      if (controller.signal.aborted) return;
      setRoster({ state: "failed", rows: [] });
    });
    return () => controller.abort();
  }, [open, searchesPatients, roster.state]);

  // "Loading" is the time between opening and the roster's answer.
  const rosterLoading = open && searchesPatients && roster.state === "idle";

  const results = useMemo(() => {
    const needle = normalise(query.trim());
    const pages: Result[] = workspaceNav[role]
      .map((item) => ({ key: `page-${item.page}`, kind: "page" as const, label: item.i18nKey ? t(item.i18nKey, item.label) : item.label, href: item.href, icon: item.icon }))
      .filter((page) => !needle || normalise(page.label).includes(needle));
    const patients: Result[] = roster.rows
      .filter((row) => {
        if (!needle) return true;
        const id = String(row.patient_id);
        return normalise(row.name ?? "").includes(needle) || normalise(row.diagnosis ?? "").includes(needle) || id === needle.replace(/^#/, "");
      })
      .slice(0, needle ? 8 : 5)
      .map((row) => ({
        key: `patient-${row.patient_id}`,
        kind: "patient" as const,
        label: row.name || `#${row.patient_id}`,
        detail: [`ID ${row.patient_id}`, row.diagnosis].filter(Boolean).join(" · "),
        href: patientChartHref(row.patient_id),
      }));
    return { pages, patients, all: [...pages, ...patients] };
  }, [query, role, roster.rows, t]);

  const active = Math.min(cursor, Math.max(results.all.length - 1, 0));

  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  function close() {
    setQuery("");
    setCursor(0);
    // A failed read is retried the next time the palette opens.
    if (roster.state === "failed") setRoster({ state: "idle", rows: [] });
    onClose();
  }

  function go(result: Result | undefined) {
    if (!result) return;
    armNavigation(result.href);
    router.push(result.href);
    close();
  }

  const optionId = (index: number) => `${listId}-option-${index}`;
  const renderGroup = (label: string, rows: Result[], offset: number) =>
    rows.length ? (
      <div role="group" aria-label={label} className="grid gap-0.5">
        <p className="px-3 pt-2 pb-1 text-xs font-medium tracking-wide text-soft-foreground uppercase" aria-hidden="true">
          {label}
        </p>
        {rows.map((row, index) => {
          const position = offset + index;
          const selected = position === active;
          const Icon = row.icon;
          return (
            <div
              key={row.key}
              id={optionId(position)}
              role="option"
              aria-selected={selected}
              data-index={position}
              onPointerMove={() => setCursor(position)}
              onClick={() => go(row)}
              className={cn("flex min-h-11 cursor-pointer items-center gap-3 rounded-lg px-3 py-1.5 text-sm", selected ? "bg-weak text-foreground" : "text-foreground")}
            >
              {row.kind === "patient" ? (
                <Avatar name={row.label} className="size-8" />
              ) : (
                <span aria-hidden="true" className="grid size-8 shrink-0 place-content-center rounded-full bg-surface-1 text-muted-foreground ring-1 ring-inset ring-line [&_svg]:size-4.5">
                  {Icon ? <Icon /> : <UserRound />}
                </span>
              )}
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{row.label}</span>
                {row.detail ? <span className="block truncate text-xs text-muted-foreground">{row.detail}</span> : null}
              </span>
              {selected ? <CornerDownLeft aria-hidden="true" className="size-4 shrink-0 text-soft-foreground" /> : null}
            </div>
          );
        })}
      </div>
    ) : null;

  return (
    <Modal open={open} onClose={close} title={copy.paletteTitle} icon={<Search />} className="mt-[12dvh] w-[min(40rem,calc(100%-2rem))]" bodyClassName="p-0">
      <div className="border-b border-line p-3">
        <SearchInput
          data-autofocus=""
          role="combobox"
          aria-label={copy.searchLabel}
          aria-expanded="true"
          aria-controls={listId}
          aria-activedescendant={results.all.length ? optionId(active) : undefined}
          aria-autocomplete="list"
          autoComplete="off"
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setCursor(0);
          }}
          onKeyDown={(event) => {
            if (event.key === "ArrowDown") {
              event.preventDefault();
              setCursor((current) => (results.all.length ? (Math.min(current, results.all.length - 1) + 1) % results.all.length : 0));
            } else if (event.key === "ArrowUp") {
              event.preventDefault();
              setCursor((current) => (results.all.length ? (Math.min(current, results.all.length - 1) - 1 + results.all.length) % results.all.length : 0));
            } else if (event.key === "Enter") {
              event.preventDefault();
              go(results.all[active]);
            }
          }}
          placeholder={searchesPatients ? copy.searchPlaceholder : copy.searchPagesPlaceholder}
        />
      </div>
      <div ref={listRef} id={listId} role="listbox" aria-label={copy.paletteTitle} className="grid max-h-[min(26rem,60dvh)] gap-2 overflow-y-auto p-2">
        {renderGroup(copy.palettePages, results.pages, 0)}
        {renderGroup(copy.palettePatients, results.patients, results.pages.length)}
        {results.all.length === 0 && query.trim() ? <p className="px-3 py-6 text-center text-sm text-muted-foreground">{fill(copy.paletteEmpty, { q: query.trim() })}</p> : null}
      </div>
      {rosterLoading || (searchesPatients && roster.state === "failed") ? (
        <p className="border-t border-line px-4 py-2.5 text-xs text-muted-foreground" role="status">
          {rosterLoading ? copy.palettePatientsLoading : copy.palettePatientsFailed}
        </p>
      ) : null}
      <p className="hidden border-t border-line px-4 py-2.5 text-xs text-soft-foreground sm:block" aria-hidden="true">
        {copy.paletteHint}
      </p>
    </Modal>
  );
}
