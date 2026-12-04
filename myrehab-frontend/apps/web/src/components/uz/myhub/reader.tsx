"use client";

/**
 * The MyHub reader: an opened item as a drawer (native <dialog>, top layer).
 *
 * Each kind reads as a proper reading view and offers the one action its type
 * has — journals save and mark read, board questions and cases are answered,
 * events link to registration. The drawer is rendered INSIDE the item's
 * <article>, so the item's own specs still find everything it shows within
 * the card. Every action changes the card only after the server answered it.
 */
import { useState, type ReactNode } from "react";
import {
  AlertTriangle,
  ArrowUpRight,
  Award,
  Banknote,
  BookMarked,
  Bookmark,
  BookmarkCheck,
  Building2,
  CalendarClock,
  CalendarDays,
  Check,
  CheckCircle2,
  FileText,
  FlaskConical,
  Lightbulb,
  MapPin,
  Microscope,
  Target,
  UserCheck,
  Users,
  Video,
  XCircle,
} from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { formatDateTime, formatPartialDate } from "@/lib/i18n/datetime";
import { myhubCopy } from "@/lib/myhub-copy";
import { cn } from "@/lib/utils";
import { Badge, Button, buttonVariants } from "../primitives";
import { Alert } from "../ui/alert";
import { Drawer } from "../ui/modal";
import { FactGrid, KindIcon, ReaderSection, pick, plain, text, type Dict, type HubKind } from "./parts";

export type ReaderProps = {
  item: Dict;
  open: boolean;
  onClose: () => void;
  title: string;
  /** The card's kind label and meta line, repeated under the reader's title. */
  description: ReactNode;
  /** The id the card's Open button points at (aria-controls). */
  bodyId: string;
  /** The item after a server-confirmed action (read, saved, answered, completed). */
  onChange: (next: Dict) => void;
};

/** One POST/DELETE with the server's own refusal text surfaced, never swallowed. */
function useItemAction() {
  const { t } = useLanguage();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");

  async function act(path: string, body?: unknown, method: "POST" | "DELETE" = "POST") {
    setBusy(true);
    setFailure("");
    try {
      const response = await apiFetch(path, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
      if (!response.ok) {
        let detail = "";
        try {
          const j = (await response.json()) as { message?: unknown; detail?: unknown; error?: { message?: unknown } };
          detail = text(j.message ?? j.detail ?? j.error?.message);
        } catch {
          detail = "";
        }
        throw new Error(detail || String(response.status));
      }
      return (await response.json().catch(() => ({}))) as Dict;
    } catch (error) {
      setFailure(error instanceof Error && error.message ? error.message : t("shared.empty.retry", "Try again"));
      return null;
    } finally {
      setBusy(false);
    }
  }

  return { busy, failure, setFailure, act };
}

function ReaderDrawer({
  kind,
  open,
  onClose,
  title,
  description,
  bodyId,
  footer,
  failure,
  children,
}: Pick<ReaderProps, "open" | "onClose" | "title" | "description" | "bodyId"> & { kind: HubKind; footer?: ReactNode; failure: string; children?: ReactNode }) {
  return (
    <Drawer
      // `!`: the drawer's 28rem width is an unlayered theme rule; a reader
      // wants a longer line, so it is widened from the small breakpoint up.
      bodyClassName="p-5 sm:p-6"
      className="sm:w-[min(38rem,100%)]!"
      description={
        <span className="inline-flex items-start gap-2">
          <KindIcon className="mt-px" kind={kind} />
          <span>{description}</span>
        </span>
      }
      footer={open ? footer : undefined}
      onClose={onClose}
      open={open}
      title={title}
    >
      {open ? (
        <div className="grid gap-6 text-foreground" id={bodyId}>
          {children}
          {failure ? (
            <Alert role="alert" status="error">
              {failure}
            </Alert>
          ) : null}
        </div>
      ) : null}
    </Drawer>
  );
}

function ExternalAction({ href, label, variant = "secondary", className }: { href: string; label: string; variant?: "primary" | "secondary"; className?: string }) {
  const { t } = useLanguage();
  return (
    <a className={cn(buttonVariants({ variant, size: "sm" }), "no-underline", className)} href={href} rel="noopener noreferrer" target="_blank">
      {label}
      <ArrowUpRight aria-hidden="true" className="size-4" />
      <span className="sr-only"> ({t("myhubOpensNewTab", "opens in a new tab")})</span>
    </a>
  );
}

/** A bordered block that carries the one thing to take away: a neutral
    surface with a hairline, its label in sentence case (the icon carries the
    kind; the block is not tinted). */
function Callout({ label, icon, tone = "brand", children }: { label: ReactNode; icon: ReactNode; tone?: "brand" | "neutral"; children: ReactNode }) {
  return (
    <div className="grid gap-2 rounded-[10px] bg-surface-1 p-4 ring-1 ring-line ring-inset">
      <p className="flex items-center gap-2 text-label-sm text-foreground [&_svg]:size-4">
        <span className={cn("inline-flex", tone === "brand" ? "text-primary" : "text-soft-foreground")}>{icon}</span>
        {label}
      </p>
      <div className="text-paragraph-md text-foreground">{children}</div>
    </div>
  );
}

/**
 * The answer choices of a question or a case: a fieldset, so disabling it
 * disables every choice at once once the item is answered or while a request
 * is in flight. Each choice is a whole-row target (the native radio covers
 * the row, transparent) led by its letter; the ground says whether it was the
 * correct or the chosen wrong answer.
 */
function AnswerOptions({
  legend,
  name,
  options,
  choice,
  onChoose,
  disabled,
  verdictFor,
}: {
  legend: string;
  name: string;
  options: Array<{ key: string; label: string }>;
  choice: string;
  onChoose: (key: string) => void;
  disabled: boolean;
  verdictFor: (key: string) => "correct" | "wrong" | null;
}) {
  return (
    <fieldset className="m-0 grid min-w-0 gap-2 border-0 p-0" disabled={disabled}>
      <legend className="sr-only">{legend}</legend>
      {options.map((o) => {
        const verdict = verdictFor(o.key);
        const checked = choice === o.key;
        return (
          <label
            className={cn(
              "relative flex min-h-12 cursor-pointer items-center gap-3 rounded-[10px] px-3 py-2.5 ring-1 ring-inset transition-[background-color,box-shadow] duration-200 has-disabled:cursor-default has-focus-visible:shadow-focus-primary",
              verdict === "correct"
                ? "bg-success-soft ring-success/40"
                : verdict === "wrong"
                  ? "bg-danger-soft ring-danger/40"
                  : checked
                    ? "bg-primary-soft ring-primary"
                    : "bg-surface-1 ring-line hover:bg-weak has-disabled:hover:bg-surface-1",
            )}
            key={o.key}
          >
            <input
              checked={checked}
              className="absolute inset-0 m-0 size-full cursor-pointer rounded-[10px] opacity-0 disabled:cursor-default"
              name={name}
              onChange={() => onChoose(o.key)}
              type="radio"
              value={o.key}
            />
            <span
              aria-hidden="true"
              className={cn(
                "grid size-7 shrink-0 place-content-center rounded-full text-label-xs ring-1 ring-inset transition-colors duration-200",
                verdict === "correct"
                  ? "bg-success text-on-solid ring-transparent"
                  : verdict === "wrong"
                    ? "bg-danger text-on-solid ring-transparent"
                    : checked
                      ? "bg-primary text-on-brand ring-transparent"
                      : "bg-surface-1 text-muted-foreground ring-line",
              )}
            >
              {o.key}
            </span>
            <span className="min-w-0 flex-1 text-paragraph-sm text-foreground">{o.label}</span>
            {verdict === "correct" ? <CheckCircle2 aria-hidden="true" className="size-5 shrink-0 text-success" /> : null}
            {verdict === "wrong" ? <XCircle aria-hidden="true" className="size-5 shrink-0 text-danger" /> : null}
          </label>
        );
      })}
    </fieldset>
  );
}

/* ---------------------------------------------------------------- journal -- */

export function JournalReader({ item, open, onClose, title, description, bodyId, onChange }: ReaderProps) {
  const { lang, t } = useLanguage();
  const copy = myhubCopy[lang];
  const { busy, failure, setFailure, act } = useItemAction();
  const id = String(item.id);
  if (!open) return <ReaderDrawer bodyId={bodyId} description={description} failure="" kind="journal" onClose={onClose} open={false} title={title} />;

  const summary = plain(pick(lang, item, "summary_html") || text(item.summary));
  const bottom = pick(lang, item, "clinical_bottom_line") || text(item.bottom_line);
  const relevance = pick(lang, item, "relevance_to_doctor");
  const limits = pick(lang, item, "limitations_note") || text(item.limitations_note);
  const doi = text(item.source_doi);
  const pmid = text(item.source_pmid);
  const byline =
    [text(item.authors_short), text(item.journal_name), text(item.pub_date) ? formatPartialDate(lang, text(item.pub_date)) : ""].filter(Boolean).join(" · ") +
    (text(item.read_time_minutes) ? ` · ${text(item.read_time_minutes)} ${t("myhubMinutes", "min")}` : "");

  const footer = (
    <>
      {doi ? (
        <ExternalAction className="mr-auto" href={`https://doi.org/${doi}`} label={t("myhubOpenSource", "Open the source")} />
      ) : pmid ? (
        <ExternalAction className="mr-auto" href={`https://pubmed.ncbi.nlm.nih.gov/${pmid}/`} label={t("myhubOpenSource", "Open the source")} />
      ) : null}
      {/* Save state is the server's (POST/DELETE /journal-feed/{id}/save,
          backend 46cfe795); the card changes only after it answers. */}
      <Button
        aria-pressed={Boolean(item.is_saved)}
        disabled={busy}
        onClick={async () => {
          const next = await act(`/doctor/education/journal-feed/${id}/save`, undefined, item.is_saved ? "DELETE" : "POST");
          /* Only the server's answer moves the switch: a response without
             is_saved is not treated as success. */
          if (next && typeof next.is_saved === "boolean") onChange({ ...item, ...next, is_saved: next.is_saved });
          else if (next) setFailure(t("shared.empty.retry", "Try again"));
        }}
        size="sm"
        variant="secondary"
      >
        {item.is_saved ? <BookmarkCheck aria-hidden="true" className="size-4" /> : <Bookmark aria-hidden="true" className="size-4" />}
        {item.is_saved ? t("myhubUnsave", "Remove from saved") : t("myhubSave", "Save")}
      </Button>
      {item.is_read ? null : (
        <Button
          disabled={busy}
          onClick={async () => {
            const next = await act(`/doctor/education/journal-feed/${id}/read`);
            if (next) onChange({ ...item, ...next, is_read: true });
          }}
          size="sm"
          variant="primary"
        >
          <Check aria-hidden="true" className="size-4" />
          {t("myhubMarkRead", "Mark as read")}
        </Button>
      )}
    </>
  );

  return (
    <ReaderDrawer bodyId={bodyId} description={description} failure={failure} footer={footer} kind="journal" onClose={onClose} open title={title}>
      <div className="grid gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {item.is_retracted ? (
            <Badge dot tone="danger">
              {copy.retracted}
            </Badge>
          ) : item.is_read ? (
            <Badge tone="neutral">
              <Check aria-hidden="true" className="size-3.5" />
              {copy.read}
            </Badge>
          ) : (
            <Badge dot tone="brand">
              {copy.unread}
            </Badge>
          )}
          {item.is_saved ? (
            <Badge tone="violet">
              <BookmarkCheck aria-hidden="true" className="size-3.5" />
              {copy.saved}
            </Badge>
          ) : null}
        </div>
        {byline ? <p className="text-paragraph-sm text-muted-foreground">{byline}</p> : null}
      </div>
      {bottom ? (
        <Callout icon={<Lightbulb aria-hidden="true" />} label={t("myhubBottomLine", "Bottom line")}>
          <p className="font-medium">{bottom}</p>
        </Callout>
      ) : null}
      <div className="grid gap-3 text-paragraph-md text-foreground">
        {summary.length ? summary.map((p, i) => <p key={i}>{p}</p>) : <p className="text-muted-foreground">{t("myhubNoSummary", "The source did not provide a summary.")}</p>}
      </div>
      {relevance ? (
        <ReaderSection icon={<Target aria-hidden="true" />} label={t("myhubRelevance", "Why it matters to you")}>
          <p className="text-paragraph-sm text-foreground">{relevance}</p>
        </ReaderSection>
      ) : null}
      {limits ? (
        <ReaderSection icon={<AlertTriangle aria-hidden="true" />} label={t("myhubLimits", "Limitations")}>
          <p className="text-paragraph-sm text-muted-foreground">{limits}</p>
        </ReaderSection>
      ) : null}
      <FactGrid
        className="sm:grid-cols-3"
        items={[
          text(item.evidence_level) ? { key: "level", icon: <FlaskConical />, label: copy.evidenceLevel, value: text(item.evidence_level) } : null,
          text(item.study_design) ? { key: "design", icon: <Microscope />, label: copy.studyDesign, value: text(item.study_design) } : null,
          text(item.sample_size) ? { key: "sample", icon: <Users />, label: copy.sampleSize, value: `n = ${text(item.sample_size)}` } : null,
        ]}
      />
    </ReaderDrawer>
  );
}

/* --------------------------------------------------------------- question -- */

export function QuestionReader({ item, open, onClose, title, description, bodyId, onChange }: ReaderProps) {
  const { lang, t } = useLanguage();
  const copy = myhubCopy[lang];
  const { busy, failure, act } = useItemAction();
  const [choice, setChoice] = useState("");
  const [result, setResult] = useState<{ is_correct?: boolean | null; correct_option?: string; explanation?: string } | null>(null);
  const id = String(item.id);
  if (!open) return <ReaderDrawer bodyId={bodyId} description={description} failure="" kind="question" onClose={onClose} open={false} title={title} />;

  const scenario = pick(lang, item, "scenario");
  const question = pick(lang, item, "question");
  const options = (["a", "b", "c", "d"] as const).map((k) => ({ key: k.toUpperCase(), label: pick(lang, item, `option_${k}`) })).filter((o) => o.label);
  const answered = Boolean(item.is_answered) || result !== null;
  /* The verdict survives a tab change: the parent keeps correct_option and
     the explanation on the item, and the list endpoint sends them for a
     question answered earlier. */
  const known = result ?? (item.is_answered ? { is_correct: typeof item.is_correct === "boolean" ? item.is_correct : null, correct_option: text(item.correct_option), explanation: pick(lang, item, "explanation") } : null);

  const footer =
    !answered && options.length ? (
      <Button
        disabled={busy || !choice}
        onClick={async () => {
          const r = await act(`/doctor/education/board-questions/${id}/answer`, { selected_option: choice });
          if (!r) return;
          const explanation = pick(lang, { explanation_en: r.explanation, explanation_ru: r.explanation_ru, explanation_uz: r.explanation_uz }, "explanation");
          setResult({ is_correct: Boolean(r.is_correct), correct_option: text(r.correct_option), explanation });
          onChange({ ...item, is_answered: true, is_correct: Boolean(r.is_correct), correct_option: text(r.correct_option), explanation_en: r.explanation, explanation_ru: r.explanation_ru, explanation_uz: r.explanation_uz });
        }}
        size="sm"
        variant="primary"
      >
        {t("myhubAnswer", "Answer")}
      </Button>
    ) : undefined;

  return (
    <ReaderDrawer bodyId={bodyId} description={description} failure={failure} footer={footer} kind="question" onClose={onClose} open title={title}>
      {scenario ? (
        <Callout icon={<BookMarked aria-hidden="true" />} label={copy.scenario} tone="neutral">
          <p>{scenario}</p>
        </Callout>
      ) : null}
      <ReaderSection label={t("myhubCase_question", "Question")}>
        <p className="text-label-md text-foreground">{question}</p>
      </ReaderSection>
      {options.length ? (
        <AnswerOptions
          choice={choice}
          disabled={answered || busy}
          legend={t("myhubChooseAnswer", "Choose an answer")}
          name={`q-${id}`}
          onChoose={setChoice}
          options={options}
          verdictFor={(key) => ((result?.correct_option || text(item.correct_option)) === key ? "correct" : result && choice === key ? "wrong" : null)}
        />
      ) : null}
      {known ? (
        <Alert role="status" size="large" status={known.is_correct === false ? "error" : known.is_correct === true ? "success" : "information"}>
          {known.is_correct === true ? t("myhubCorrect", "Correct.") : known.is_correct === false ? `${t("myhubIncorrect", "Not correct.")} ${t("myhubCorrectAnswer", "Correct answer")}: ${known.correct_option || "—"}.` : t("myhubAlreadyAnswered", "You have answered this question.")}
          {known.correct_option && known.is_correct === true ? ` ${t("myhubCorrectAnswer", "Correct answer")}: ${known.correct_option}.` : ""}
          {known.explanation ? ` ${known.explanation}` : ""}
          {text(item.reference) ? ` · ${text(item.reference)}` : ""}
          {text(item.pmid_reference) ? ` · PMID ${text(item.pmid_reference)}` : ""}
        </Alert>
      ) : text(item.reference) ? (
        <p className="text-paragraph-xs text-muted-foreground">
          {copy.source}: {text(item.reference)}
        </p>
      ) : null}
    </ReaderDrawer>
  );
}

/* ------------------------------------------------------------------- case -- */

export function CaseReader({ item, open, onClose, title, description, bodyId, onChange }: ReaderProps) {
  const { lang, t } = useLanguage();
  const { busy, failure, act } = useItemAction();
  const [choice, setChoice] = useState("");
  const [result, setResult] = useState<{ is_correct?: boolean | null } | null>(null);
  const id = String(item.id);
  if (!open) return <ReaderDrawer bodyId={bodyId} description={description} failure="" kind="case" onClose={onClose} open={false} title={title} />;

  /* The generator's contract (clinical_case_generation_service.py): one
     content object carrying English fields and their _ru/_uz siblings, a
     nested presentation {chief_complaint, history}, options {A..D},
     correct_answer, explanation, learning_points and references. */
  const raw = (item.content && typeof item.content === "object" ? item.content : {}) as Dict;
  const alt = ((lang === "ru" && item.content_ru) || ((lang === "uz" || lang === "uz-Cyrl") && item.content_uz) || null) as Dict | null;
  const content: Dict = alt ? { ...raw, ...alt } : raw;
  const suffix = lang === "ru" ? "_ru" : lang === "en" ? "" : "_uz";
  const localised = (key: string): unknown => (suffix && content[`${key}${suffix}`] != null ? content[`${key}${suffix}`] : content[key]);
  const presentation = localised("presentation");
  const question = text(localised("question"));
  const optionsRaw = localised("options") ?? localised("choices");
  const options: Array<{ key: string; label: string }> = Array.isArray(optionsRaw)
    ? optionsRaw.map((o, i) => (typeof o === "string" ? { key: String.fromCharCode(65 + i), label: o } : { key: text((o as Dict).key ?? (o as Dict).id ?? String.fromCharCode(65 + i)), label: text((o as Dict).label ?? (o as Dict).text) }))
    : optionsRaw && typeof optionsRaw === "object"
      ? Object.entries(optionsRaw as Dict).map(([k, v]) => ({ key: k.toUpperCase(), label: text(v) }))
      : [];
  const done = Boolean(item.is_completed) || result !== null;
  const label = (k: string) => t(`myhubCase_${k}`, "") || t("planFieldOther", "Other detail");
  const hidden = /^(correct_answer|answer|explanation|options|choices|learning_points|references|question|presentation)(_ru|_uz|_en)?$/;
  const extra = Object.entries(content).filter(([k, v]) => !hidden.test(k) && !/_(ru|uz|en)$/.test(k) && (typeof v === "string" || typeof v === "number") && text(v));
  const points = localised("learning_points");
  /* Sources: the top-level fields the backend now returns (46cfe795), falling
     back to the generator's JSON for rows written before. */
  const refs = Array.isArray(item.references) && item.references.length ? item.references : content.references;
  const evidenceSource = text(item.evidence_source) || text(content.evidence_source);
  const verdict = result?.is_correct ?? (typeof item.is_correct === "boolean" ? item.is_correct : null);
  const facts = [
    ...(presentation && typeof presentation === "object"
      ? Object.entries(presentation as Dict).filter(([, v]) => text(v)).map(([k, v]) => ({ key: `presentation-${k}`, label: label(k), value: text(v) }))
      : text(presentation)
        ? [{ key: "presentation", label: label("presentation"), value: text(presentation) }]
        : []),
    ...extra.filter(([k]) => k !== "evidence_source").map(([k, v]) => ({ key: `extra-${k}`, label: label(k), value: text(v) })),
  ];

  const footer = !done ? (
    <Button
      disabled={busy || (options.length > 0 && !choice)}
      onClick={async () => {
        const r = await act(`/doctor/education/clinical-cases/${id}/complete`, { selected_answer: choice || null });
        if (!r) return;
        setResult({ is_correct: typeof r.is_correct === "boolean" ? r.is_correct : null });
        onChange({ ...item, is_completed: true, is_correct: typeof r.is_correct === "boolean" ? r.is_correct : null });
      }}
      size="sm"
      variant="primary"
    >
      {options.length ? t("myhubAnswer", "Answer") : t("myhubMarkComplete", "Mark as completed")}
    </Button>
  ) : undefined;

  return (
    <ReaderDrawer bodyId={bodyId} description={description} failure={failure} footer={footer} kind="case" onClose={onClose} open title={title}>
      {facts.length ? (
        <dl className="m-0 grid gap-4 rounded-[10px] bg-surface-1 p-4 ring-1 ring-inset ring-line">
          {facts.map((fact) => (
            <div className="grid gap-1" key={fact.key}>
              <dt className="text-paragraph-xs text-muted-foreground">{fact.label}</dt>
              <dd className="text-paragraph-md text-foreground">{fact.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      {evidenceSource ? (
        <p className="flex items-center gap-1.5 text-paragraph-xs text-muted-foreground">
          <FlaskConical aria-hidden="true" className="size-4 shrink-0" />
          {t("myhubEvidence", "Evidence")}: {evidenceSource}
        </p>
      ) : null}
      {question ? (
        <ReaderSection label={t("myhubCase_question", "Question")}>
          <p className="text-label-md text-foreground">{question}</p>
        </ReaderSection>
      ) : null}
      {options.length ? (
        <AnswerOptions
          choice={choice}
          disabled={done || busy}
          legend={t("myhubChooseAnswer", "Choose an answer")}
          name={`c-${id}`}
          onChoose={setChoice}
          options={options}
          verdictFor={(key) => (done && text(content.correct_answer).toUpperCase() === key ? "correct" : result && choice === key && result.is_correct === false ? "wrong" : null)}
        />
      ) : null}
      {done ? (
        <div className="grid gap-5" role="status">
          <Alert size="large" status={verdict === false ? "error" : verdict === true ? "success" : "information"}>
            {verdict === false ? t("myhubIncorrect", "Not correct.") : verdict === true ? t("myhubCorrect", "Correct.") : t("myhubDone", "Completed")}
            {text(content.correct_answer) ? ` ${t("myhubCorrectAnswer", "Correct answer")}: ${text(content.correct_answer).toUpperCase()}.` : ""}
          </Alert>
          {text(localised("explanation")) ? <p className="text-paragraph-md text-foreground">{text(localised("explanation"))}</p> : null}
          {Array.isArray(points) && points.length ? (
            <ReaderSection icon={<Lightbulb aria-hidden="true" />} label={t("myhubLearningPoints", "Learning points")}>
              <ul className="m-0 grid list-none gap-2 p-0">
                {points.map((pt, i) => (
                  <li className="flex items-start gap-2 text-paragraph-sm text-foreground" key={i}>
                    <CheckCircle2 aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-success" />
                    <span className="min-w-0">{text(pt)}</span>
                  </li>
                ))}
              </ul>
            </ReaderSection>
          ) : null}
          {Array.isArray(refs) && refs.length ? (
            <ReaderSection icon={<FileText aria-hidden="true" />} label={t("myhubReferences", "References")}>
              <ol className="m-0 grid list-decimal gap-1 pl-5 text-paragraph-sm text-muted-foreground">
                {refs.map((ref, i) => (
                  <li key={i}>{text(ref)}</li>
                ))}
              </ol>
            </ReaderSection>
          ) : null}
        </div>
      ) : null}
    </ReaderDrawer>
  );
}

/* ------------------------------------------------------------------ event -- */

export function EventReader({ item, open, onClose, title, description, bodyId }: ReaderProps) {
  const { lang, t } = useLanguage();
  const copy = myhubCopy[lang];
  if (!open) return <ReaderDrawer bodyId={bodyId} description={description} failure="" kind="event" onClose={onClose} open={false} title={title} />;

  const url = text(item.registration_url);
  const about = pick(lang, item, "description");
  const place = [text(item.location_city), text(item.location_country)].filter(Boolean).join(", ");
  const footer = url ? (
    <ExternalAction href={url} label={t("myhubRegister", "Register")} variant="primary" />
  ) : (
    <p className="mr-auto text-paragraph-sm text-muted-foreground">{t("myhubNoRegistration", "No registration link was provided.")}</p>
  );

  return (
    <ReaderDrawer bodyId={bodyId} description={description} failure="" footer={footer} kind="event" onClose={onClose} open title={title}>
      <FactGrid
        items={[
          text(item.start_date)
            ? { key: "dates", icon: <CalendarDays />, label: t("myhubDates", "Dates"), value: [formatDateTime(lang, text(item.start_date)), text(item.end_date) ? formatDateTime(lang, text(item.end_date)) : ""].filter(Boolean).join(" – ") }
            : null,
          place
            ? { key: "location", icon: <MapPin />, label: t("myhubLocation", "Location"), value: place }
            : item.is_virtual === true
              ? { key: "location", icon: <Video />, label: t("myhubLocation", "Location"), value: copy.online }
              : null,
          text(item.organizer) ? { key: "organizer", icon: <Building2 />, label: t("myhubOrganizer", "Organiser"), value: text(item.organizer) } : null,
          text(item.cpd_credits) ? { key: "cpd", icon: <Award />, label: t("myhubCpd", "CPD"), value: text(item.cpd_credits) } : null,
          text(item.registration_deadline) ? { key: "registration-deadline", icon: <CalendarClock />, label: t("myhubRegistrationDeadline", "Registration deadline"), value: formatDateTime(lang, text(item.registration_deadline)) } : null,
          text(item.abstract_deadline) ? { key: "abstract-deadline", icon: <FileText />, label: t("myhubAbstractDeadline", "Abstract deadline"), value: formatDateTime(lang, text(item.abstract_deadline)) } : null,
          text(item.funding_amount) ? { key: "funding", icon: <Banknote />, label: t("myhubFunding", "Funding"), value: text(item.funding_amount) } : null,
          text(item.eligibility_notes) ? { key: "eligibility", icon: <UserCheck />, label: t("myhubEligibility", "Eligibility"), value: text(item.eligibility_notes) } : null,
        ]}
      />
      {about ? (
        <ReaderSection label={t("myhubDescription", "About the event")}>
          <p className="text-paragraph-md text-foreground">{about}</p>
        </ReaderSection>
      ) : null}
    </ReaderDrawer>
  );
}

export const READERS: Record<HubKind, (props: ReaderProps) => ReactNode> = {
  journal: JournalReader,
  question: QuestionReader,
  case: CaseReader,
  event: EventReader,
};
