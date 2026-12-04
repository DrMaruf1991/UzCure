"use client";

/**
 * Patient documents — the patient's plans, lab results, medication records
 * and files, in one searchable table.
 *
 *   GET /patient/documents           the rows
 *   GET /patient/documents/summary   the counts in the figure strip
 *
 * A figure the summary does not carry renders "—", never 0.
 *
 * LAYOUT (round 4, archetype B). The four counts, then one card: its title
 * and count, the search and type filter as a strip inside it, the documents
 * as a table (a card per row on a phone), and a footer naming how many rows
 * the filters left. A document opens on the screen that shows its record.
 */
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { ArrowRight, FileText, FlaskConical, FolderOpen, Pill, ScrollText } from "lucide-react";
import { apiUrl, apiHeaders } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { patientPagesCopy } from "@/lib/patient-pages-copy";
import { patientUiCopy } from "@/lib/patient-ui-copy";
import { cn } from "@/lib/utils";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Badge, LinkButton } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { SearchInput, Select } from "@/components/uz/ui/field";
import { Table, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbFooter, WbHeader } from "@/components/uz/workbench";
import { counted } from "@/lib/i18n/counted";

type State = "loading" | "signed-out" | "forbidden" | "ready" | "empty" | "error";
type DocumentItem = { id: string; doc_type: string; title: string; subtitle?: string | null; date: string; status?: string | null; title_key?: string | null; status_key?: string | null; status_count?: number | null };

/**
 * A document's type and lifecycle state in the reader's language.
 *
 * Observed on production: a patient reading Uzbek saw "Rehabilitation Plan",
 * "plan" and "Approved" — the API humanises those server-side, so the client
 * used to receive finished English with nothing to look up. The endpoint now
 * also sends `title_key` and `status_key`; these map them.
 *
 * A value with no entry falls back to what the server sent, so an unfamiliar
 * status still reads as words rather than a blank or a raw key.
 */
const DOC_TYPE_KEYS: Readonly<Record<string, [string, string]>> = Object.freeze({
  plan: ["docTypePlan", "Rehabilitation plan"],
  lab: ["docTypeLab", "Lab result"],
  medication: ["docTypeMedication", "Medications"],
  file: ["docTypeFile", "Document"]
});
/**
 * Where each kind of document actually opens.
 *
 * A "document" here is a view over a clinical record rather than a stored file:
 * the list endpoint builds synthetic ids (plan_{id}, lab_{id}) and there is no
 * fetch-one or download route behind them. So the page listed three records the
 * patient owns and offered no way to read any of them — measured live as three
 * cards with zero links and zero buttons.
 *
 * These routes already exist and already show the record. Types with no
 * destination are deliberately absent rather than mapped to a placeholder: an
 * affordance that leads nowhere is worse than none. Production currently holds
 * two plans and one medication record, so every document a patient has today
 * opens; labs and uploaded files need a surface that has not been built.
 */
const DOC_TYPE_HREF: Readonly<Record<string, string>> = Object.freeze({
  plan: "/dashboard/patient-plan",
  medication: "/dashboard/patient-today"
});

const DOC_STATUS_KEYS: Readonly<Record<string, [string, string]>> = Object.freeze({
  draft: ["docStatusDraft", "Draft"],
  validated: ["docStatusValidated", "Pending approval"],
  approved: ["docStatusApproved", "Approved"],
  delivered: ["docStatusDelivered", "Delivered"],
  active: ["docStatusActive", "Active"],
  paused: ["docStatusPaused", "Paused"],
  completed: ["docStatusCompleted", "Completed"],
  expired: ["docStatusExpired", "Expired"],
  rejected: ["docStatusRejected", "Rejected"],
  blocked: ["docStatusBlocked", "Blocked"],
  normal: ["docStatusNormal", "Normal"],
  abnormal: ["docStatusAbnormal", "Abnormal"]
});
type Summary = { total_documents: number; plans: number; lab_results: number; medications: number; uploaded_files: number; unread_count: number };

/** A figure the summary carries, or null — never a substituted zero. */
const figure = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) ? value : null);

const TYPE_ICON: Readonly<Record<string, ReactNode>> = {
  plan: <ScrollText />,
  lab: <FlaskConical />,
  medication: <Pill />,
  file: <FileText />
};

/* The status' own tone; an unknown status stays neutral. */
const STATUS_TONE: Readonly<Record<string, "success" | "warning" | "danger" | "brand" | "neutral">> = {
  active: "success",
  delivered: "brand",
  approved: "success",
  normal: "success",
  abnormal: "danger",
  paused: "warning",
  validated: "warning",
  rejected: "danger",
  blocked: "danger",
  medications_active: "brand"
};

const TYPE_ORDER = ["plan", "lab", "medication", "file"];

export function PatientDocumentsGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = patientPagesCopy[lang];
  const ui = patientUiCopy[lang].docs;
  const [state, setState] = useState<State>("loading"); const [documents, setDocuments] = useState<DocumentItem[]>([]); const [summary, setSummary] = useState<Summary | null>(null);
  const [query, setQuery] = useState("");
  const [type, setType] = useState("all");
  useEffect(() => { const controller = new AbortController(); (async () => { const options = { credentials: "include" as const, headers: apiHeaders(), signal: controller.signal }; if (session.role !== "patient") { setState("forbidden"); return; } const [docsResponse, summaryResponse] = await Promise.all([fetch(apiUrl("/patient/documents"), options), fetch(apiUrl("/patient/documents/summary"), options)]); if ([docsResponse, summaryResponse].some(response => response.status === 401)) { setState("signed-out"); return; } if ([docsResponse, summaryResponse].some(response => response.status === 403)) { setState("forbidden"); return; } if ([docsResponse, summaryResponse].some(response => !response.ok)) throw new Error("documents"); const docs = await docsResponse.json() as { documents?: DocumentItem[] }; setDocuments(docs.documents ?? []); setSummary(await summaryResponse.json() as Summary); setState((docs.documents ?? []).length ? "ready" : "empty"); })().catch(() => { if (controller.signal.aborted) return; setState("error"); }); return () => controller.abort(); }, [session.role]);

  const typeLabel = (key: string) => {
    const entry = DOC_TYPE_KEYS[key];
    return entry ? t(entry[0], entry[1]) : key;
  };
  const titleOf = (document: DocumentItem) => (document.title_key ? t(document.title_key, document.title) : document.title);
  // The types this patient actually has, in a fixed order.
  const types = useMemo(() => TYPE_ORDER.filter((key) => documents.some((document) => document.doc_type === key)), [documents]);
  const needle = query.trim().toLocaleLowerCase();
  const rows = documents.filter((document) => {
    if (type !== "all" && document.doc_type !== type) return false;
    return !needle || `${titleOf(document)} ${document.subtitle ?? ""}`.toLocaleLowerCase().includes(needle);
  });

  // This component hardcoded TWO languages at once: the loading line was Uzbek
  // ("Shaxsiy hujjatlaringiz tayyorlanmoqda…") and every other state was
  // English, so a Russian patient read an Uzbek spinner followed by an English
  // privacy notice and neither matched the language they chose.
  if (state === "loading") return <DocumentsSkeleton label={t("ptDocsLoading", "Preparing your private documents")} />;
  if (state === "signed-out") return <SignedOutState description={t("ptDocsSignedOut", "Sign in before plans, lab results, or medication information is requested.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("ptDocsForbidden", "The current account does not have patient access. No documents were displayed.")} />;
  if (state === "error") return <ErrorState heading={t("ptDocsErrorTitle", "We could not load your documents.")} body={t("ptDocsErrorBody", "No cached or substitute records were used. Try again once the service responds.")} onRetry={() => window.location.reload()} />;
  if (state === "empty") return <EmptyState icon={<FolderOpen />} title={t("ptDocsEmptyTitle", "No documents are available yet.")} description={t("ptDocsEmptyBody", "Plans, lab results, and medication records will appear here when your care team adds them.")} />;
  // The loaded body was entirely Uzbek, and dates were formatted "uz-UZ" for
  // every reader, so a Russian patient saw Uzbek month names.
  const titleId = "patient-documents-title";
  const openLabel = t("wl2Open", "Open");
  return (
    <div className="grid min-w-0 gap-section">
      <StatStrip className="grid-cols-2 xl:grid-cols-4">
        <StatCard label={t("ptDocsTotal", "Total")} value={figure(summary?.total_documents) ?? documents.length} source="patient/documents/summary.total_documents" />
        <StatCard label={t("ptDocsPlans", "Plans")} value={figure(summary?.plans)} source="patient/documents/summary.plans" />
        <StatCard label={t("ptDocsLabs", "Lab results")} value={figure(summary?.lab_results)} source="patient/documents/summary.lab_results" />
        <StatCard label={t("ptDocsMeds", "Medications")} value={figure(summary?.medications)} source="patient/documents/summary.medications" />
      </StatStrip>
      <WbCard aria-label={t("ptDocsAria", "Patient documents")}>
        <WbHeader
          titleId={titleId}
          title={t("ptDocsEyebrow", "Your documents")}
          meta={ui.count(documents.length)}
          description={t("ptDocsBody", "Your plan, lab results and medication information.")}
        />
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3">
          <div className="min-w-[min(100%,16rem)] flex-1">
            <SearchInput value={query} onChange={(event) => setQuery(event.target.value)} placeholder={copy.searchDocuments} aria-label={copy.searchDocuments} />
          </div>
          {types.length > 1 ? (
            <Select
              aria-label={copy.typeColumn}
              className="w-full sm:w-56"
              value={type}
              onValueChange={setType}
              options={[{ value: "all", label: copy.allTypes }, ...types.map((key) => ({ value: key, label: typeLabel(key), icon: TYPE_ICON[key] }))]}
            />
          ) : null}
        </div>
        <WbBody flush>
          {rows.length === 0 ? (
            <EmptyState size="inline" variant="no-results" onClearFilters={() => { setQuery(""); setType("all"); }} />
          ) : (
            <Table caption={t("ptDocsAria", "Patient documents")} aria-labelledby={titleId} stack>
              <thead>
                <tr>
                  <Th>{copy.documentColumn}</Th>
                  <Th>{copy.typeColumn}</Th>
                  <Th>{copy.dateColumn}</Th>
                  <Th>{copy.statusColumn}</Th>
                  <Th>
                    <span className="sr-only">{openLabel}</span>
                  </Th>
                </tr>
              </thead>
              <tbody>
                {rows.map(document => {
                  const statusEntry = document.status_key ? DOC_STATUS_KEYS[document.status_key] : undefined;
                  const title = titleOf(document);
                  const kind = typeLabel(document.doc_type);
                  const status = document.status_key === "medications_active" && typeof document.status_count === "number"
                    ? counted(t, lang, "docStatusNActive", document.status_count)
                    : statusEntry
                      ? t(statusEntry[0], statusEntry[1])
                      : document.status || t("ptDocsAvailable", "Available");
                  // A plan document opens THAT plan (id "plan_<n>"), not whichever plan is
                  // current (board final round: "document identity is discarded").
                  const planId = document.doc_type === "plan" ? Number(String(document.id).replace(/^plan_/, "")) : NaN;
                  // Batch 1 also serves delivered-then-expired plans by identity as
                  // read-only history. Undelivered plans still have no patient view.
                  const openable = document.doc_type !== "plan" || ["delivered", "active", "expired"].includes(String(document.status_key ?? document.status ?? "").toLowerCase());
                  const href = !openable
                    ? undefined
                    : DOC_TYPE_HREF[document.doc_type] && Number.isInteger(planId) && planId > 0
                      ? `${DOC_TYPE_HREF[document.doc_type]}?plan=${planId}`
                      : DOC_TYPE_HREF[document.doc_type];
                  return (
                    <Tr key={document.id} data-document-id={document.id}>
                      <Td data-lead="" className="min-w-0 md:w-[44%]">
                        {/* The file type as a 16px icon beside the name: an icon
                            that carries meaning, not a decorative disc. */}
                        <span className="flex min-w-0 items-start gap-3">
                          <span aria-hidden="true" className="mt-0.5 shrink-0 text-muted-foreground [&_svg]:size-4">
                            {TYPE_ICON[document.doc_type] ?? <FileText />}
                          </span>
                          <span className="grid min-w-0 gap-0.5">
                            <span className="text-label-sm break-words text-foreground">{title}</span>
                            <span className="text-paragraph-xs break-words text-muted-foreground">{document.subtitle || kind}</span>
                          </span>
                        </span>
                      </Td>
                      <Td data-label={copy.typeColumn} className="text-muted-foreground">
                        <span>{kind}</span>
                      </Td>
                      <Td data-label={copy.dateColumn} className="text-muted-foreground">
                        <time className="whitespace-nowrap tabular-nums" dateTime={document.date}>{formatDateTime(lang, document.date)}</time>
                      </Td>
                      <Td data-label={copy.statusColumn}>
                        <span>
                          <Badge dot tone={STATUS_TONE[document.status_key ?? ""] ?? "neutral"}>{status}</Badge>
                        </span>
                      </Td>
                      {/* No column label: the link names itself. Empty on a phone card, so it is not drawn there. */}
                      <Td data-lead="" align="end" className={cn("md:w-px", href ? undefined : "max-md:hidden")}>
                        <span>
                          {href ? (
                            <LinkButton variant="ghost" size="sm" className="-mr-3 text-primary" href={href} aria-label={`${openLabel}: ${title}`}>
                              {openLabel}
                              <ArrowRight aria-hidden="true" className="size-4" />
                            </LinkButton>
                          ) : null}
                        </span>
                      </Td>
                    </Tr>
                  );
                })}
              </tbody>
            </Table>
          )}
        </WbBody>
        <WbFooter>
          <p className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(ui.shown, { shown: rows.length, total: documents.length })}</p>
        </WbFooter>
      </WbCard>
    </div>
  );
}

/** The page's shape while the documents load: the counts and the table rows. */
function DocumentsSkeleton({ label }: { label: string }) {
  const bone = "uz-shimmer rounded-full bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="grid grid-cols-2 gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line xl:grid-cols-4">
        {[0, 1, 2, 3].map((cell) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={cell}>
            <span className={cn(bone, "h-3 w-20")} />
            <span className="uz-shimmer h-7 w-10 rounded-md bg-weak" />
          </div>
        ))}
      </div>
      <WbCard aria-hidden="true" as="div">
        <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
          <span className={cn(bone, "h-4 w-40")} />
        </div>
        <div className="border-b border-line px-panel py-3">
          <span className="uz-shimmer block h-10 w-full max-w-md rounded-[10px] bg-weak" />
        </div>
        {[0, 1, 2, 3, 4].map((row) => (
          <div className="flex min-h-14 items-center gap-3 border-b border-line px-panel py-3 last:border-b-0" key={row}>
            <span className={cn(bone, "h-3.5 w-1/3")} />
            <span className={cn(bone, "ml-auto h-3 w-24")} />
          </div>
        ))}
      </WbCard>
    </div>
  );
}
