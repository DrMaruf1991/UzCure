"use client";

/**
 * One MyHub item: a card that opens into a reader drawer.
 *
 * Every card on MyHub was a teaser: four clamped lines and no way in. A doctor
 * who received a board question or a journal update from a colleague could see
 * its first sentence and nothing else, and the answer, read and completion
 * endpoints the backend already served had no control anywhere on the screen
 * (owner, 2026-09-06: "when a message comes from a doctor, it cannot be opened
 * or read"). Opened, an item shows the whole of what the server sent in the
 * reader's language and offers the one action its type has: answer, mark
 * read, complete, register (components/uz/myhub/reader.tsx).
 *
 * The card is a workbench card: the kind (its 16px icon and name) and the
 * meta line, the title, the teaser, then a 56px hairline footer with the
 * item's state and Open. The whole card is the Open button's target (a
 * stretched ::after), and Open stays the first button in the <article> — the
 * specs click it by that position.
 */
import { Fragment, useState, type ReactNode } from "react";
import { ArrowRight, BookmarkCheck } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { myhubCopy } from "@/lib/myhub-copy";
import { cn } from "@/lib/utils";
import { Badge, Button } from "./primitives";
import { KindIcon, type Dict, type HubKind, type HubTone } from "./myhub/parts";
import { READERS } from "./myhub/reader";

export type HubStatus = { label: string; tone: HubTone; dot?: boolean; icon?: ReactNode };

export function HubItem({
  kind,
  item,
  kindLabel,
  meta,
  title,
  teaser,
  status,
  facts,
  onChange,
  onOpenChange,
  className,
}: {
  kind: HubKind;
  item: Dict;
  /** What this item is ("Journal", or a case's / event's own type). */
  kindLabel: string;
  /** Short facts under the kind label: evidence, specialty, level, date. */
  meta: string[];
  title: string;
  teaser: string;
  status: HubStatus;
  /** Icon facts under the teaser (an event's place and credits). */
  facts?: ReactNode;
  /** An event's start date (the meta line already states it). */
  eventDate?: string | null;
  /** The item after a server-confirmed action (read, answered, completed). */
  onChange: (next: Dict) => void;
  onOpenChange?: (open: boolean) => void;
  className?: string;
}) {
  const { lang, t } = useLanguage();
  const copy = myhubCopy[lang];
  const [open, setOpen] = useState(false);
  const bodyId = `myhub-${kind}-${String(item.id)}-body`;
  const parts = meta.filter(Boolean);
  const metaLine = parts.join(" · ");
  const Reader = READERS[kind];
  const toggle = (next: boolean) => {
    setOpen(next);
    onOpenChange?.(next);
  };

  return (
    /* `data-myhub-item` and `data-kind` are the hooks the MyHub
       specs select on (myhub-open-items, myhub-specialty-contract,
       i18n-enum-primitive, live-desktop-fix-matrix). */
    <article
      data-myhub-item=""
      className={cn(
        "workflow-card myhub-item uz-surface group/item relative flex min-w-0 flex-col transition-[box-shadow] duration-200 ease-out hover:shadow-regular-md focus-within:ring-line-strong",
        className,
      )}
      data-kind={kind}
    >
      <div className="flex flex-1 flex-col gap-3 p-panel">
        <div className="flex items-start gap-2">
          <KindIcon className="mt-0.5" kind={kind} />
          <div className="grid min-w-0 flex-1 gap-0.5">
            <p className="text-label-sm text-foreground">{kindLabel}</p>
            {metaLine ? (
              <p className="text-paragraph-xs text-muted-foreground">
                {/* Short facts ("22 сент. 2026 г.", "6 мин") never break inside
                    themselves; the line wraps between facts. */}
                {parts.map((part, index) => (
                  <Fragment key={index}>
                    {index ? " · " : null}
                    <span className={part.length <= 24 ? "whitespace-nowrap" : undefined}>{part}</span>
                  </Fragment>
                ))}
              </p>
            ) : null}
          </div>
          {item.is_saved ? (
            <span className="grid size-5 shrink-0 place-content-center text-primary" title={copy.saved}>
              <BookmarkCheck aria-hidden="true" className="size-4" />
              <span className="sr-only">{copy.saved}</span>
            </span>
          ) : null}
        </div>
        {/* `!`: the workspace heading scale (`.uz-app h3`) is an unlayered theme rule. */}
        <h3 className="line-clamp-3 text-label-md! text-foreground">{title}</h3>
        {teaser ? <p className="line-clamp-3 text-paragraph-sm text-muted-foreground">{teaser}</p> : null}
        {facts}
      </div>
      <div className="flex min-h-14 flex-wrap items-center justify-between gap-x-3 gap-y-2 border-t border-line py-2 pr-panel pl-panel">
        <Badge dot={status.dot} tone={status.tone}>
          {status.icon}
          {status.label}
        </Badge>
        <Button
          aria-controls={bodyId}
          aria-expanded={open}
          className="static -mr-3 text-primary after:absolute after:inset-0 after:rounded-xl after:content-[''] hover:text-primary"
          onClick={() => toggle(!open)}
          size="sm"
          variant="ghost"
        >
          {open ? t("myhubClose", "Close") : t("myhubOpen", "Open")}
          <ArrowRight aria-hidden="true" className="size-4 transition-transform duration-200 group-hover/item:translate-x-0.5" />
        </Button>
      </div>
      {/* A board question's title IS the question, which the reader sets
          after its scenario; the reader's header names the kind instead. */}
      <Reader
        bodyId={bodyId}
        description={kind === "question" ? metaLine : [kindLabel, metaLine].filter(Boolean).join(" · ")}
        item={item}
        onChange={onChange}
        onClose={() => toggle(false)}
        open={open}
        title={kind === "question" ? kindLabel : title}
      />
    </article>
  );
}
