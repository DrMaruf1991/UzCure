"use client";

/**
 * Clinical documents attached to a generation.
 *
 * A rehabilitation plan is generated from the case history. In a real clinic
 * that history arrives as a discharge summary, a lab panel and an imaging
 * report — not as something the doctor retypes into a textarea. The composer
 * offered only the textarea, so every attached document had to be transcribed
 * by hand or left out of the case the plan was built from.
 *
 * POST /api/plans/upload-document binds the source to the selected patient,
 * validates extension, MIME, size, signature and malware, persists encrypted
 * extracted text plus its source hash, and returns
 * {document_id, extracted_text, extraction_method, file_size}. The generation
 * body carries document_id so the draft cannot lose its source provenance.
 *
 * A DOCUMENT IS SENT ONCE, AS ITS OWN SOURCE (FE-2 / OM-94). The server
 * snapshots each attached document's extracted text as a recorded source of
 * its own; this screen also appended the same text into the case history, so
 * the model received it twice, only the last document's id was sent, and
 * removing an attachment left its text in the case history (counted toward
 * the 900 words and sent). Every ready attachment's id is now sent
 * (lib/attached-documents) and nothing is appended. The extracted text is
 * shown in the attachment's own row, so an extraction the clinician has not
 * seen never becomes the silent basis of a plan; removing the row removes the
 * document from the generation.
 */
import { useId, useRef, useState, useEffect, type ReactNode } from "react";

import { attachedDocumentIds } from "@/lib/attached-documents";
import { File as FileIcon, FileText, FlaskConical, ScanLine, type LucideIcon } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { composerCopy } from "@/lib/composer-copy";
import { type LanguageCode, useLanguage } from "@/lib/i18n";
import { formatNumber } from "@/lib/i18n/datetime";
import { readRefusal, refusalText, type Refusal } from "@/lib/refusal";
import { cn } from "@/lib/utils";
import { Button } from "./primitives";
import { RiIcon } from "./align";

/** Mirrors the server's allow-list; the server remains the authority. */
const ACCEPT = ".pdf,.doc,.docx,.txt,.jpg,.jpeg,.png";
/* The formats the doctor is shown are the ones the file input accepts, read
   from the same list, so the two can never disagree. */
const ACCEPT_LABEL = ACCEPT.split(",").map((extension) => extension.slice(1).toUpperCase()).join(", ");

const DOCUMENT_COPY = {
  en: { title: 'Documents', pending: 'Processing', failed: 'Failed', ready: 'Ready', unreadable: 'This file could not be added. Check that it opens correctly. Supported formats: PDF, DOC, DOCX, TXT, JPG, JPEG and PNG.' },
  uz: { title: 'Hujjatlar', pending: 'Qayta ishlanmoqda', failed: 'Xato', ready: 'Tayyor', unreadable: 'Bu faylni qoʻshib boʻlmadi. Uning toʻgʻri ochilishini tekshiring. Mos formatlar: PDF, DOC, DOCX, TXT, JPG, JPEG va PNG.' },
  ru: { title: 'Документы', pending: 'Обработка', failed: 'Ошибка', ready: 'Готово', unreadable: 'Не удалось добавить файл. Убедитесь, что он открывается. Поддерживаемые форматы: PDF, DOC, DOCX, TXT, JPG, JPEG и PNG.' },
  'uz-Cyrl': { title: 'Ҳужжатлар', pending: 'Қайта ишланмоқда', failed: 'Хато', ready: 'Тайёр', unreadable: 'Бу файлни қўшиб бўлмади. Унинг тўғри очилишини текширинг. Мос форматлар: PDF, DOC, DOCX, TXT, JPG, JPEG ва PNG.' },
} as const;

/**
 * The four intents the legacy screen named, kept because they are clinical.
 *
 * Two labels each. The accessible name stays the full instruction — that is
 * what a screen reader announces and what the target-size sweep reports — while
 * the printed face is the noun alone. Measured at 1024x768 in Russian, the four
 * full labels wrap the button row onto a second line 197px tall, which the
 * case-history card (grid-template-rows: auto minmax(7rem,1fr) auto, overflow
 * hidden) then clips: "Загрузить прочие документы" sat at y=787 on a 768px
 * viewport, unreachable. The verb is the same on all four buttons and carries
 * no information the row's position does not already give.
 */
const KINDS: ReadonlyArray<{ id: string; label: string; fallback: string; shortLabel: string; shortFallback: string; icon: LucideIcon }> = [
  {
    id: "case",
    icon: FileText,
    label: "uploadCaseHistory",
    fallback: "Upload case history",
    shortLabel: "intakeUploadCase",
    shortFallback: "Case history",
  },
  {
    id: "lab",
    icon: FlaskConical,
    label: "uploadLabResults",
    fallback: "Upload lab results",
    shortLabel: "intakeUploadLab",
    shortFallback: "Lab results",
  },
  {
    id: "imaging",
    icon: ScanLine,
    label: "uploadImagingReport",
    fallback: "Upload imaging report",
    shortLabel: "intakeUploadImaging",
    shortFallback: "Imaging",
  },
  {
    id: "other",
    icon: FileIcon,
    label: "uploadOtherDocuments",
    fallback: "Upload other documents",
    shortLabel: "intakeUploadOther",
    shortFallback: "Other",
  },
];

type Attachment = {
  key: string;
  kind: string;
  name: string;
  size: number;
  state: "uploading" | "ready" | "failed";
  documentId?: number;
  chars?: number;
  /** The extracted text, shown read-only in the row: what the server sends. */
  text?: string;
  method?: string;
  error?: string | Refusal;
};

function sizeLabel(bytes: number, lang: LanguageCode): string {
  /* Through the shared formatter: it resolves Uzbek Latin onto the locale data
     Chrome actually carries, which a local Intl call cannot. */
  const unit = (value: number, u: "byte" | "kilobyte" | "megabyte", digits = 0) =>
    formatNumber(lang, value, { style: "unit", unit: u, unitDisplay: "short", maximumFractionDigits: digits });
  if (bytes < 1024) return unit(bytes, "byte");
  if (bytes < 1024 * 1024) return unit(Math.round(bytes / 1024), "kilobyte");
  return unit(bytes / (1024 * 1024), "megabyte", 1);
}

export function ComposerAttachments({
  disabled,
  patientId,
  onDocumentIds,
  onPendingChange,
}: {
  disabled?: boolean;
  patientId: number;
  /**
   * Every stored document still listed, sent with the generation, reported
   * whenever the list changes.
   *
   * `forPatientId` is the patient this list belongs to, and the caller must
   * drop a report that no longer matches the bound patient. An extraction
   * takes up to 120 seconds; a doctor who switches patient inside that window
   * gets the composer's patient-change reset, and the previous patient's
   * document must not be bound to the new one (the server refuses a
   * foreign-patient document with a 422; the screen must not try).
   */
  onDocumentIds: (ids: number[], forPatientId: number) => void;
  /** How many uploads are still extracting: the composer withholds Generate until zero. */
  onPendingChange?: (pending: number) => void;
}) {
  const { t, lang } = useLanguage();
  const listId = useId();
  const [items, setItems] = useState<Attachment[]>([]);
  const inputs = useRef<Record<string, HTMLInputElement | null>>({});
  /* Keys the doctor removed while the upload was in flight: their late
     callbacks must not bind a document (design board). */
  const removed = useRef<Set<string>>(new Set());
  const pending = items.filter((item) => item.state === "uploading").length;
  const failed = items.filter((item) => item.state === "failed").length;
  const documentCopy = DOCUMENT_COPY[lang] ?? DOCUMENT_COPY.en;
  useEffect(() => { onPendingChange?.(pending); }, [pending, onPendingChange]);
  /* THE IDS SENT ARE THE ROWS LISTED, always: reported from the list itself,
     so an upload, a failure and a removal cannot leave the two apart. */
  const idsKey = attachedDocumentIds(items).join(",");
  const report = useRef(onDocumentIds);
  useEffect(() => {
    report.current = onDocumentIds;
  }, [onDocumentIds]);
  useEffect(() => {
    report.current(idsKey ? idsKey.split(",").map(Number) : [], patientId);
  }, [idsKey, patientId]);

  async function upload(kind: string, file: File) {
    // Captured here, at the moment the doctor chose the file, and carried
    // through every continuation below. `patientId` in a closure is not enough
    // on its own — the caller cannot tell a stale closure from a live one, so
    // the value has to travel out with the result for it to be checked against
    // whoever is bound when the result lands.
    const forPatientId = patientId;
    const key = `${kind}-${file.name}-${file.size}-${items.length}`;
    setItems((current) => [
      ...current,
      { key, kind, name: file.name, size: file.size, state: "uploading" },
    ]);

    const body = new FormData();
    body.append("file", file);
    body.append("patient_id", String(forPatientId));
    body.append("document_kind", kind);
    const fail = (error: string | Refusal) =>
      setItems((current) => current.map((item) => (item.key === key ? { ...item, state: "failed", error } : item)));
    try {
      // Extraction is real work on a real file; the 12s default is a client
      // timeout on a request the server is still honestly processing.
      const response = await apiFetch("/plans/upload-document", { method: "POST", body }, 120000);
      // The server's reason is the useful one — unsupported type, too large,
      // failed signature check — stated from its code in the doctor's language.
      if (!response.ok) return fail(await readRefusal(response));
      const result = (await response.json()) as {
        document_id?: number;
        extracted_text?: string;
        extraction_method?: string;
      };
      if (result.document_id == null) {
        return fail(t("documentTraceabilityMissing", "The server did not preserve a traceable document record."));
      }
      const text = (result.extracted_text || "").trim();
      if (removed.current.has(key)) return;
      setItems((current) =>
        current.map((item) =>
          item.key === key
            ? {
                ...item,
                state: "ready",
                documentId: result.document_id,
                chars: text.length,
                text,
                method: result.extraction_method,
              }
            : item,
        ),
      );
    } catch {
      fail("");
    }
  }

  function remove(key: string) {
    removed.current.add(key);
    setItems((current) => current.filter((item) => item.key !== key));
  }

  /* Align UI FileUpload: a dashed drop area naming what can be attached, the
     four clinical intents as its buttons, then one row per file with its
     state. Files upload the moment they are chosen. */
  return (
    <div className="composer-attachments grid gap-3" data-composer-attachments="">
      <AttachArea
        disabled={disabled}
        labelId={`${listId}-help`}
        renderKind={(kind, face) => (
          /* `relative` contains the sr-only input: absolutely positioned with
             no positioned ancestor it resolved against the page and grew the
             document past the viewport. */
          <span className="relative" key={kind.id}>
            <Button
              aria-label={t(kind.label, kind.fallback)}
              data-upload-kind={kind.id}
              disabled={disabled}
              onClick={() => inputs.current[kind.id]?.click()}
              size="sm"
              title={t(kind.label, kind.fallback)}
              variant="secondary"
            >
              {face}
            </Button>
            {/* THE BUTTON IS THE CONTROL; this input only receives the file
                the button's chooser returns. Hidden from assistive technology:
                named like the button, it was exposed as a second "Upload case
                history" button a screen reader announced twice (and a named
                role query matched both, 30 Sep 2026). */}
            <input
              accept={ACCEPT}
              aria-hidden="true"
              className="sr-only"
              data-upload-input={kind.id}
              disabled={disabled}
              multiple
              onChange={(event) => {
                const files = Array.from(event.target.files ?? []);
                event.target.value = ""; // re-selecting the same file must re-fire
                files.forEach((file) => void upload(kind.id, file));
              }}
              ref={(element) => {
                inputs.current[kind.id] = element;
              }}
              tabIndex={-1}
              type="file"
            />
          </span>
        )}
        title={t("planAttachDocs", "Attach clinical documents")}
      />

      {items.length === 0 ? null : (
        /* THE LIST IS OPEN: every attached file, its state and its removal
           are in view without a disclosure (the Align UI FileUpload list). */
        <div className="grid gap-2" data-composer-uploads="">
          <p aria-live="polite" data-composer-uploads-status="" className="composer-document-status m-0 flex flex-wrap items-center gap-x-3 gap-y-1 text-paragraph-xs text-muted-foreground">
            <span className="text-label-xs text-foreground">{documentCopy.title} ({formatNumber(lang, items.length)})</span>
            {pending ? <span>{documentCopy.pending}: {formatNumber(lang, pending)}</span> : null}
            {failed ? <span className="composer-upload-error text-danger">{documentCopy.failed}: {formatNumber(lang, failed)}</span> : null}
            {!pending && !failed ? <span className="text-success">{documentCopy.ready}</span> : null}
          </p>
          <ul aria-describedby={`${listId}-note`} className="composer-upload-list m-0 grid list-none gap-2 p-0" data-composer-upload-list="">
            {items.map((item) => (
              <AttachmentRow item={item} key={item.key} onRemove={() => remove(item.key)} />
            ))}
          </ul>
          <p className="m-0 flex items-start gap-1.5 text-paragraph-xs text-soft-foreground" data-composer-uploads-note="" id={`${listId}-note`}>
            <RiIcon className="mt-px text-sm" name="information-line" />
            <span>
              {t(
                "filesSentAsSources",
                "Files upload immediately when selected. A document is sent as its own source; its text is not added to the case history and does not count toward its word limit. Removing a file removes it from the generation.",
              )}
            </span>
          </p>
        </div>
      )}
    </div>
  );
}

/** One attached file: its name, size, state, removal, and the text the
    server sends as its source (FE-2). Exported for the SSR check. */
export function AttachmentRow({ item, onRemove }: { item: Attachment; onRemove: () => void }) {
  const { t, lang } = useLanguage();
  const copy = composerCopy[lang];
  const documentCopy = DOCUMENT_COPY[lang] ?? DOCUMENT_COPY.en;
  const isFailed = item.state === "failed";
  return (
    <li
      className={cn(
        "grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 rounded-xl bg-surface-1 py-2.5 pr-1.5 pl-3 ring-1 ring-line ring-inset",
        isFailed && "ring-danger/40",
      )}
      data-state={item.state}
      data-upload-item=""
      key={item.key}
    >
      <span
        aria-hidden="true"
        className={cn("grid size-9 place-content-center rounded-[10px] bg-weak", isFailed ? "text-danger" : "text-muted-foreground")}
      >
        <RiIcon className="text-lg" name={kindIcon(item.kind)} />
      </span>
      <span className="grid min-w-0 gap-0.5">
        <span className="composer-upload-name truncate text-label-sm text-foreground" data-upload-name="" title={item.name}>
          {item.name}
        </span>
        <span className="composer-upload-meta flex min-w-0 items-center gap-1.5 truncate text-paragraph-xs text-muted-foreground tabular-nums">
          {sizeLabel(item.size, lang)}
          {item.state === "ready" && item.chars != null ? (
            <>
              <span aria-hidden="true">·</span>
              <RiIcon className="text-sm text-success" name="checkbox-circle-fill" />
              {copy.extracted(item.chars)}
            </>
          ) : null}
          {item.state === "uploading" ? (
            <>
              <span aria-hidden="true">·</span>
              <RiIcon className="animate-spin text-sm text-primary motion-reduce:animate-none" name="loader-4-line" />
              {copy.uploading}
            </>
          ) : null}
        </span>
      </span>
      <Button
        aria-label={t("planRemoveFile", "Remove")}
        className="size-10 px-0"
        data-upload-remove=""
        onClick={onRemove}
        size="sm"
        title={t("planRemoveFile", "Remove")}
        variant="ghost"
      >
        <RiIcon className="text-lg" name="delete-bin-line" />
      </Button>
      {item.state === "ready" && item.text ? (
        /* What the server sends as this document's source, read
           here, never copied into the case history (FE-2). */
        <details className="col-span-3 pr-3 text-paragraph-xs" data-upload-text="">
          <summary className="inline-flex min-h-8 cursor-pointer items-center text-primary">{t("composerDocumentTextShow", "Read the extracted text")}</summary>
          <p className="m-0 mt-1 max-h-64 overflow-auto whitespace-pre-wrap rounded-[10px] bg-weak/60 p-2 text-foreground [overflow-wrap:anywhere]" lang="">
            {item.text}
          </p>
        </details>
      ) : null}
      {isFailed ? (
        <span className="composer-upload-error col-span-3 pr-3 text-paragraph-xs text-danger [overflow-wrap:anywhere]" role="alert">
          {typeof item.error === "object" ? (
            item.error.code === "BAD_REQUEST" ? documentCopy.unreadable : refusalText(t, item.error)
          ) : item.error || t("shared.empty.retry", "Try again")}
        </span>
      ) : null}
    </li>
  );
}

/* Remix Icon names for the four clinical intents. */
const KIND_ICON: Readonly<Record<string, string>> = {
  case: "file-text-line",
  lab: "flask-line",
  imaging: "scan-2-line",
  other: "file-line",
};
const kindIcon = (kind: string) => KIND_ICON[kind] ?? "file-line";

/* The dashed area: an upload glyph, what can be attached, the formats, and
   the four intents as buttons (icons alone where the column is narrow; the
   accessible name and tooltip stay the full instruction). */
function AttachArea({
  labelId,
  title,
  renderKind,
  disabled,
}: {
  labelId?: string;
  title: string;
  renderKind?: (kind: (typeof KINDS)[number], face: ReactNode) => ReactNode;
  disabled?: boolean;
}) {
  const { t } = useLanguage();
  return (
    <div
      className={cn(
        "@container grid justify-items-center gap-3 rounded-xl border border-dashed border-line-strong bg-weak/40 px-4 py-5 text-center transition-colors duration-200",
        !disabled && "hover:border-primary/50 hover:bg-primary-soft/30",
      )}
      title={disabled ? title : undefined}
    >
      <RiIcon className="text-2xl text-soft-foreground" name="upload-cloud-2-line" />
      <div className="grid gap-0.5">
        <p className="m-0 text-label-sm text-foreground" id={labelId}>{title}</p>
        {/* File-format names are the same in every language: never translated. */}
        <p className="m-0 text-paragraph-xs text-soft-foreground" translate="no">{ACCEPT_LABEL}</p>
      </div>
      <div className="composer-upload-row flex flex-wrap justify-center gap-2" data-composer-upload-kinds="">
        {KINDS.map((kind) => {
          const face = (
            <>
              <RiIcon className="text-base" name={kindIcon(kind.id)} />
              <span className="@max-sm:sr-only">{t(kind.shortLabel, kind.shortFallback)}</span>
            </>
          );
          return renderKind ? (
            renderKind(kind, face)
          ) : (
            <Button aria-label={t(kind.label, kind.fallback)} data-upload-kind={kind.id} disabled key={kind.id} size="sm" variant="secondary">
              {face}
            </Button>
          );
        })}
      </div>
    </div>
  );
}

/** The same area before a patient is chosen: nothing can be uploaded without
    a patient to bind it to. */
export function ComposerAttachmentsPlaceholder() {
  const { lang } = useLanguage();
  const copy = composerCopy[lang];
  return (
    <div className="composer-attachments grid" data-composer-attachments="">
      <AttachArea disabled title={copy.attachNeedsPatient} />
    </div>
  );
}
