"use client";

/**
 * The Settings page's frame, on the workbench card grammar
 * (@/components/uz/workbench): one navigation card holding the page's own
 * heading and the ordered list of sections as tabs — a side menu from lg up,
 * an underline strip below it — and the chosen section's cards beside it. The
 * chosen tab is kept in the URL hash (#security), so a link can open a section
 * and a reload keeps it.
 *
 * Sections are built from SettingsSection (a WbCard rendered as an <article>,
 * the element the settings specs select by: a 56px header with the card's h2
 * and one quiet description line, then the body) holding SettingsRows — label
 * and help on the left, the value or control on the right, on a two-column
 * grid that opens once the CARD is wide enough (a container query: a viewport
 * breakpoint cannot know the card sits beside the menu).
 */
import { useCallback, useSyncExternalStore, type HTMLAttributes, type ReactNode } from "react";
import { Tabs as BaseTabs } from "@base-ui/react/tabs";

import { cn } from "@/lib/utils";
import { WbCard, WbHeader } from "@/components/uz/workbench";

export type SettingsTab<T extends string> = { value: T; label: string; hint?: string; icon: ReactNode };

const subscribeHash = (onChange: () => void) => {
  window.addEventListener("hashchange", onChange);
  return () => window.removeEventListener("hashchange", onChange);
};
/* Only a hash that names a settings tab moves the tab. Any other hash — the
   shell's "Skip to content" link sets #uz-main — leaves the open tab where it
   was instead of dropping the reader back on the first one. */
const knownTabs = new Set<string>();
let settledTab = "";
const readHash = () => {
  const hash = window.location.hash.slice(1);
  if (!hash || knownTabs.has(hash)) settledTab = hash;
  return settledTab;
};

const WIDE = "(min-width: 1024px)";
const subscribeWide = (onChange: () => void) => {
  const media = window.matchMedia(WIDE);
  media.addEventListener("change", onChange);
  return () => media.removeEventListener("change", onChange);
};
const readWide = () => window.matchMedia(WIDE).matches;

/** The open tab, read from and written to the URL hash. */
export function useSettingsTab<T extends string>(tabs: ReadonlyArray<SettingsTab<T>>): [T, (next: T) => void] {
  for (const tab of tabs) knownTabs.add(tab.value);
  const hash = useSyncExternalStore(subscribeHash, readHash, () => "");
  const current = (tabs.find((tab) => tab.value === hash)?.value ?? tabs[0].value) as T;
  const select = useCallback((next: T) => {
    // replaceState, not location.hash: a tab is not a page, so it must not
    // pile up history entries or scroll the page to an anchor.
    window.history.replaceState(window.history.state, "", `#${next}`);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  }, []);
  return [current, select];
}

export function SettingsLayout<T extends string>({
  label,
  tabs,
  value,
  onValueChange,
  title,
  titleId,
  description,
  children,
}: {
  /** Accessible name of the section list. */
  label: string;
  tabs: ReadonlyArray<SettingsTab<T>>;
  value: T;
  onValueChange: (value: T) => void;
  /** The page's own heading (an h2), at the head of the navigation card. */
  title?: ReactNode;
  titleId?: string;
  /** One quiet line under that heading. */
  description?: ReactNode;
  children: ReactNode;
}) {
  const wide = useSyncExternalStore(subscribeWide, readWide, () => true);
  return (
    <BaseTabs.Root
      value={value}
      onValueChange={(next) => onValueChange(next as T)}
      orientation={wide ? "vertical" : "horizontal"}
      className="grid min-w-0 items-start gap-section lg:grid-cols-[18rem_minmax(0,1fr)]"
    >
      <WbCard as="div" className="lg:sticky lg:top-[calc(var(--uz-topbar-height,4rem)+1.5rem)]" data-settings-nav="">
        {title ? <WbHeader title={title} titleId={titleId} description={description} /> : null}
        <BaseTabs.List
          aria-label={label}
          className="flex gap-6 overflow-x-auto px-panel [scrollbar-width:none] lg:grid lg:gap-1 lg:overflow-visible lg:p-2"
        >
          {tabs.map((tab) => (
            <BaseTabs.Tab
              key={tab.value}
              value={tab.value}
              className={cn(
                "group/tab relative flex shrink-0 items-center gap-3 text-left text-label-sm text-muted-foreground outline-none transition-colors duration-200 hover:text-foreground data-active:text-foreground focus-visible:shadow-focus-neutral",
                // below lg: an underline strip along the card's foot
                "h-12 after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:bg-transparent data-active:after:bg-primary",
                // lg: a menu row, its hint on a second line
                "lg:h-auto lg:min-h-12 lg:rounded-[10px] lg:px-3 lg:py-2 lg:after:hidden lg:hover:bg-weak lg:data-active:bg-weak",
              )}
            >
              <span aria-hidden="true" className="hidden shrink-0 text-soft-foreground transition-colors duration-200 group-data-active/tab:text-primary lg:grid [&_svg]:size-4">
                {tab.icon}
              </span>
              <span className="grid min-w-0 flex-1 gap-0.5">
                <span className="whitespace-nowrap lg:whitespace-normal">{tab.label}</span>
                {tab.hint ? <span className="hidden text-paragraph-xs text-muted-foreground lg:block">{tab.hint}</span> : null}
              </span>
            </BaseTabs.Tab>
          ))}
        </BaseTabs.List>
      </WbCard>
      {children}
    </BaseTabs.Root>
  );
}

export function SettingsPanel({ value, children }: { value: string; children: ReactNode }) {
  return (
    <BaseTabs.Panel value={value} className="grid min-w-0 gap-section outline-none">
      {children}
    </BaseTabs.Panel>
  );
}

/**
 * The card every settings screen is built from: a WbCard rendered as an
 * <article> (the element the settings specs select by) with the workbench
 * header — the card's h2, an optional quiet `meta` on the title line, one
 * description line, actions on the right — over its body.
 */
export function SettingsCard({
  eyebrow,
  title,
  titleId,
  description,
  action,
  className,
  bodyClassName,
  children,
  ...props
}: Omit<HTMLAttributes<HTMLElement>, "title"> & {
  /** Quiet context on the title's line (a product area, a count). */
  eyebrow?: ReactNode;
  title: ReactNode;
  titleId?: string;
  description?: ReactNode;
  action?: ReactNode;
  bodyClassName?: string;
}) {
  return (
    <WbCard as="article" className={className} {...props}>
      <WbHeader title={title} titleId={titleId} meta={eyebrow} description={description} actions={action} className={children ? undefined : "border-b-0"} />
      {/* @container: a SettingsRow lays its label beside its value only when
          THIS card is wide enough. */}
      {children ? <div className={cn("@container grid min-w-0 flex-1 content-start gap-6 p-panel", bodyClassName)}>{children}</div> : null}
    </WbCard>
  );
}

/** A settings card whose body is a column of SettingsRows, 24px apart. */
export function SettingsSection(props: Parameters<typeof SettingsCard>[0]) {
  return <SettingsCard {...props} />;
}

/**
 * Loading, in the geometry of what it waits for: a settings card's header and
 * `rows` label/value rows. `withNav` adds the navigation card beside it, for a
 * gate that has not resolved the session yet.
 */
export function SettingsSkeleton({ label, rows = 3, withNav = false }: { label: string; rows?: number; withNav?: boolean }) {
  const bone = "uz-shimmer rounded-sm bg-weak";
  const card = (
    <WbCard as="div">
      <div className="grid min-h-14 content-center gap-2 border-b border-line px-panel py-3">
        <span className={cn(bone, "h-4 w-40")} />
        <span className={cn(bone, "h-3 w-64 max-w-full")} />
      </div>
      <div className="grid gap-6 p-panel">
        {Array.from({ length: rows }, (_, row) => (
          <div className="grid gap-2 sm:grid-cols-[16rem_minmax(0,1fr)] sm:items-center sm:gap-8" key={row}>
            <span className={cn(bone, "h-3 w-28")} />
            <span className={cn(bone, "h-10 w-full max-w-xs rounded-[10px]")} />
          </div>
        ))}
      </div>
    </WbCard>
  );
  return (
    <div aria-busy="true" aria-live="polite" className={cn("grid min-w-0 items-start gap-section", withNav && "lg:grid-cols-[18rem_minmax(0,1fr)]")} role="status">
      <span className="sr-only">{label}</span>
      {withNav ? (
        <WbCard as="div" className="hidden lg:flex">
          <div className="grid min-h-14 content-center gap-2 border-b border-line px-panel py-3">
            <span className={cn(bone, "h-4 w-32")} />
          </div>
          <div className="grid gap-1 p-2">
            {[0, 1, 2, 3].map((row) => (
              <span className="flex min-h-12 items-center gap-3 px-3" key={row}>
                <span className={cn(bone, "size-4 shrink-0")} />
                <span className={cn(bone, "h-3 w-28")} />
              </span>
            ))}
          </div>
        </WbCard>
      ) : null}
      {card}
    </div>
  );
}

/** One setting: what it is (and its help) on the left, its value or control on the right. */
export function SettingsRow({ label, description, children, className }: { label: ReactNode; description?: ReactNode; children?: ReactNode; className?: string }) {
  return (
    <div className={cn("grid min-w-0 gap-x-8 gap-y-2 @xl:grid-cols-[16rem_minmax(0,1fr)] @xl:items-center", className)}>
      <div className="grid min-w-0 content-start gap-1">
        <div className="text-label-sm text-foreground">{label}</div>
        {description ? <p className="text-paragraph-xs text-muted-foreground">{description}</p> : null}
      </div>
      <div className="min-w-0 text-paragraph-sm text-foreground">{children}</div>
    </div>
  );
}
