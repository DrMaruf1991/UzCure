"use client";

/**
 * MyHub's content under the tabs: the Today digest and the per-section feeds.
 *
 * A section feed is a header row (title, count, one line on what it holds)
 * with a search and a state filter beside it, then a card grid. Searching and
 * filtering are client-side over what the server already sent. A card opened
 * while a filter is active stays on screen until the filter changes, so
 * marking an unread item read (or unsaving a saved one) never pulls the card
 * out from under its open reader.
 *
 * `myhub-grid` wraps every item grid: the MyHub geometry specs measure
 * `.myhub-grid .workflow-card`, and read `.myhub-grid article` first on Today
 * as its first journal.
 */
import { useId, useMemo, useState, type ReactNode } from "react";
import { Lock, WifiOff } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { myhubCopy } from "@/lib/myhub-copy";
import { cn } from "@/lib/utils";
import { Button } from "../primitives";
import { EmptyState, StateCard } from "../states";
import { SearchInput } from "../ui/field";
import { SegmentedControl } from "../ui/choice";
import { PageSection, Toolbar } from "../ui/layout";
import { HubItem, type HubStatus } from "../myhub-item";
import { WbCard } from "../workbench";
import type { Dict, HubKind } from "./parts";
import type { SectionAnswer } from "@/components/doctor-news-gate";

export type HubCardModel = {
  key: string;
  kind: HubKind;
  item: Dict;
  kindLabel: string;
  meta: string[];
  title: string;
  teaser: string;
  status: HubStatus;
  facts?: ReactNode;
  eventDate?: string | null;
  onChange: (next: Dict) => void;
};

export type FeedFilter = { value: string; label: string; test: (card: HubCardModel) => boolean };

function Card({ model, onOpenChange }: { model: HubCardModel; onOpenChange?: (open: boolean) => void }) {
  return (
    <HubItem
      eventDate={model.eventDate}
      facts={model.facts}
      item={model.item}
      kind={model.kind}
      kindLabel={model.kindLabel}
      meta={model.meta}
      onChange={model.onChange}
      onOpenChange={onOpenChange}
      status={model.status}
      teaser={model.teaser}
      title={model.title}
    />
  );
}

/** A section the server refused (specialty not yet verified) or failed to answer. */
export function SectionState({ answer, size = "panel" }: { answer: SectionAnswer; size?: "panel" | "compact" }) {
  const { lang, t } = useLanguage();
  const copy = myhubCopy[lang];
  if (answer === "specialty-required")
    return (
      <StateCard
        description={t("myhubAwaitingVerification", "Some sections open once your clinic verifies your specialty. Until then they stay closed rather than showing other specialties.")}
        icon={<Lock />}
        size={size === "compact" ? "compact" : undefined}
        state="locked"
        title={copy.sectionLockedTitle}
        tone="info"
      />
    );
  /* No role here: the page's own notice (role="alert") has already said that
     part of MyHub failed; this names which part, where it would have been. */
  return (
    <StateCard
      action={
        <Button onClick={() => window.location.reload()} size="sm" variant="secondary">
          {copy.retry}
        </Button>
      }
      description={copy.sectionFailedBody}
      icon={<WifiOff />}
      size={size === "compact" ? "compact" : undefined}
      state="failed"
      title={copy.sectionFailedTitle}
      tone="danger"
    />
  );
}

export function FeedSection({
  title,
  description,
  cards,
  scope,
  filters,
  answer,
  empty,
}: {
  title: string;
  description: string;
  cards: HubCardModel[];
  /** The cards this section holds (Saved: the saved journals). */
  scope?: (card: HubCardModel) => boolean;
  filters?: FeedFilter[];
  answer: SectionAnswer;
  empty: ReactNode;
}) {
  const { lang } = useLanguage();
  const copy = myhubCopy[lang];
  const titleId = useId();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [kept, setKept] = useState<ReadonlySet<string>>(new Set());
  const inScope = useMemo(() => cards.filter((card) => !scope || scope(card)), [cards, scope]);
  const active = filters?.find((f) => f.value === filter);
  const needle = query.trim().toLocaleLowerCase();
  const shown = cards.filter(
    (card) =>
      kept.has(card.key) ||
      ((!scope || scope(card)) && (!active || active.test(card)) && (!needle || `${card.title} ${card.teaser}`.toLocaleLowerCase().includes(needle))),
  );
  const reset = () => {
    setQuery("");
    setFilter("all");
    setKept(new Set());
  };
  const toolbar = answer === "ok" && inScope.length > 0;

  return (
    <section aria-labelledby={titleId} className="grid min-w-0 gap-4">
      <div className="grid min-w-0 gap-1">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2">
          <h2 className="text-label-md text-foreground" id={titleId}>
            {title}
          </h2>
          {answer === "ok" ? <span className="tabular text-paragraph-xs text-muted-foreground">{inScope.length}</span> : null}
        </div>
        <p className="text-paragraph-sm text-muted-foreground">{description}</p>
      </div>
      {toolbar ? (
        <Toolbar
          actions={
            filters?.length ? (
              <SegmentedControl
                className="w-full sm:w-auto"
                label={copy.filterLabel}
                onChange={(value) => {
                  setFilter(value);
                  setKept(new Set());
                }}
                options={[
                  { value: "all", label: <FilterLabel count={inScope.length} label={copy.all} /> },
                  ...filters.map((f) => ({ value: f.value, label: <FilterLabel count={inScope.filter(f.test).length} label={f.label} /> })),
                ]}
                value={filter}
              />
            ) : undefined
          }
          className="[&>div:last-child]:max-sm:w-full"
          search={
            <SearchInput
              aria-label={copy.searchPlaceholder}
              onChange={(event) => {
                setQuery(event.target.value);
                setKept(new Set());
              }}
              placeholder={copy.searchPlaceholder}
              value={query}
            />
          }
        />
      ) : null}
      {answer !== "ok" ? (
        <SectionState answer={answer} />
      ) : inScope.length === 0 && kept.size === 0 ? (
        empty
      ) : shown.length === 0 ? (
        <EmptyState onClearFilters={reset} variant="no-results" />
      ) : (
        <ItemGrid className="auto-rows-fr sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
          {shown.map((card) => (
            <Card
              key={card.key}
              model={card}
              onOpenChange={(open) => {
                if (open) setKept((current) => new Set(current).add(card.key));
              }}
            />
          ))}
        </ItemGrid>
      )}
    </section>
  );
}

/** An item grid; `data-myhub-grid` is the specs' hook. */
function ItemGrid({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={cn("myhub-grid grid min-w-0 gap-section", className)} data-myhub-grid="">{children}</div>;
}

function FilterLabel({ label, count }: { label: string; count: number }) {
  return (
    <>
      {label}
      <span className="tabular text-xs text-soft-foreground">{count}</span>
    </>
  );
}

export type TodaySlot = { key: string; title: string; description: string; cards: HubCardModel[]; answer: SectionAnswer };

/**
 * Today: a digest, not a grid of equals — today's reading (two journals side
 * by side), the question of the day, the case of the week and the next event,
 * on a 2×2 grid whose rows share one height. A slot with nothing in it is left
 * out; a slot whose section failed says so where it would have been.
 */
export function TodayDigest({ slots, empty }: { slots: TodaySlot[]; empty: ReactNode }) {
  const shown = slots.filter((slot) => slot.cards.length > 0 || slot.answer === "failed");
  if (!shown.length) return <>{empty}</>;
  return (
    <div className="grid gap-section xl:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)]">
      {shown.map((slot) => (
        <PageSection className="grid-rows-[auto_1fr]" description={slot.description} key={slot.key} title={slot.title} titleId={`myhub-today-${slot.key}`}>
          {slot.cards.length ? (
            <ItemGrid className={cn("auto-rows-fr", slot.cards.length > 1 && "sm:grid-cols-2")}>
              {slot.cards.map((card) => (
                <Card key={card.key} model={card} />
              ))}
            </ItemGrid>
          ) : (
            <WbCard className="grid place-content-center">
              <SectionState answer={slot.answer} size="compact" />
            </WbCard>
          )}
        </PageSection>
      ))}
    </div>
  );
}
