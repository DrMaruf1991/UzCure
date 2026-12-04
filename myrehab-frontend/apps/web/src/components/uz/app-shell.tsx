"use client";

/**
 * The clinical workspace shell: sidebar, header, breadcrumbs and the route's
 * title, around every workspace page.
 *
 * Responsive contract:
 *   >=1024px  a persistent sidebar (272px, collapsible to an 80px icon rail)
 *             and a sticky header carrying the breadcrumb trail, quick search,
 *             notifications and the account menu
 *   <1024px   the header opens the same menu as a left drawer; breadcrumbs
 *             move above the page title
 *
 * The pieces live in ./shell/*; this file wires them to the session and owns
 * the geometry every sticky layout underneath reads (--uz-topbar-h & co).
 */
import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { PanelLeftClose, PanelLeftOpen, Search } from "lucide-react";

import { cn } from "@/lib/utils";
import { workspaceForSessionRole, type WorkspaceRole } from "./nav";
import { SessionProvider, useSession } from "./session";
import { LanguageMenu } from "./language-menu";
import { LocaleBoundary } from "./locale-boundary";
import { ThemeToggle } from "./theme-toggle";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { shellCopy } from "@/lib/shell-copy";
import { ErrorState, ForbiddenState, LoadingState, SignedOutState } from "./states";
import { useDocumentTitle } from "@/lib/use-document-title";
import { Tooltip } from "./ui/tooltip";
import { clearNavigationWatchdog } from "./shell/nav-watchdog";
import { Brand, MobileNav, Sidebar } from "./shell/sidebar";
import { Breadcrumbs } from "./shell/breadcrumbs";
import { CommandPalette } from "./shell/command-palette";
import { InboxUnreadProvider } from "./shell/inbox-unread";
import { NotificationsMenu } from "./shell/notifications-menu";
import { setSidebarCollapsed, useSidebarCollapsed } from "./shell/sidebar-state";
import { UserMenu } from "./shell/user-menu";

/* ---------------------------------------------------------------- header --- */

function CollapseToggle() {
  const { lang } = useLanguage();
  const copy = shellCopy[lang];
  const collapsed = useSidebarCollapsed();
  const label = collapsed ? copy.expand : copy.collapse;
  const Icon = collapsed ? PanelLeftOpen : PanelLeftClose;
  return (
    <Tooltip content={label} side="bottom">
      <button
        type="button"
        data-testid="shell-collapse"
        aria-label={label}
        aria-pressed={collapsed}
        onClick={() => setSidebarCollapsed(!collapsed)}
        className="hidden size-10 shrink-0 place-content-center rounded-[10px] text-soft-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground lg:grid"
      >
        <Icon aria-hidden="true" className="size-5" />
      </button>
    </Tooltip>
  );
}

const subscribeNever = () => () => undefined;
const readApplePlatform = () => /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);

/** Quick search: a field-shaped button on wide screens, an icon below them. */
function SearchTrigger({ onOpen, patients }: { onOpen: () => void; patients: boolean }) {
  const { lang } = useLanguage();
  const copy = shellCopy[lang];
  const mac = useSyncExternalStore(subscribeNever, readApplePlatform, () => false);
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={patients ? copy.searchPlaceholder : copy.searchPagesPlaceholder}
      aria-keyshortcuts="Control+K Meta+K"
      data-testid="shell-search"
      className="flex size-10 shrink-0 items-center justify-center gap-2.5 rounded-[10px] text-muted-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground xl:w-52 xl:justify-start 2xl:w-64 xl:bg-surface-1 xl:px-3 xl:shadow-regular-xs xl:ring-1 xl:ring-line xl:ring-inset xl:hover:bg-weak xl:hover:ring-transparent"
    >
      <Search aria-hidden="true" className="size-5 shrink-0 xl:text-soft-foreground" />
      <span className="hidden min-w-0 flex-1 truncate text-left text-sm text-soft-foreground xl:block">{copy.searchShort}</span>
      <kbd className="hidden h-6 shrink-0 items-center rounded-md bg-weak px-1.5 font-sans text-xs font-medium text-soft-foreground ring-1 ring-line ring-inset xl:inline-flex">
        {mac ? "⌘K" : "Ctrl K"}
      </kbd>
    </button>
  );
}

/* ----------------------------------------------------------------- shell --- */

/**
 * Wraps a workspace page. Resolves the session once, renders the shell, and
 * hands the page its content only when the session is genuinely authorised for
 * this role — so no page can paint clinical chrome around an unauthorised state.
 */
function ShellInner({
  role: requestedRole,
  title,
  eyebrow,
  description,
  actions,
  children,
  titleByLanguage,
  titleI18nKey,
  eyebrowByLanguage,
  eyebrowI18nKey,
  updateDocumentTitle,
  contentWidth = "default",
  fill = false,
}: ShellProps & { updateDocumentTitle: boolean }) {
  const session = useSession();
  const { lang, t } = useLanguage();
  const pathname = usePathname();
  const [paletteOpen, setPaletteOpen] = useState(false);
  // Any URL change proves the client router is alive — clear a pending
  // watchdog the instant one lands rather than waiting out its timeout.
  useEffect(() => {
    clearNavigationWatchdog();
    return clearNavigationWatchdog;
  }, [pathname]);
  const topbarRef = useRef<HTMLElement>(null);
  const leadRef = useRef<HTMLDivElement>(null);
  const routeHeadRef = useRef<HTMLDivElement>(null);
  // Publishes the shell's REAL rendered geometry as CSS vars, the one source
  // every layout that depends on the shell reads:
  //   --uz-topbar-h      the sticky header's height. `scroll-padding-top`
  //                      (globals.css) and every sticky offset under the
  //                      header (--uz-topbar-height) read it.
  //   --uz-topbar-controls-w  width of the header's right-hand controls, so a
  //                      compact route title sharing the header row never runs
  //                      under them.
  //   --uz-topbar-lead-w where the header's leading group (collapse toggle and
  //                      breadcrumbs) ends, so that compact title starts after
  //                      the trail it completes.
  //   --uz-shell-flow-h  what the shell occupies in the page flow above the
  //                      route's own content (header + route title block), read
  //                      by the case editor's viewport-bound height.
  useEffect(() => {
    const bar = topbarRef.current;
    if (!bar || typeof ResizeObserver === "undefined") return;
    const root = document.documentElement.style;
    const publish = () => {
      root.setProperty("--uz-topbar-h", `${bar.offsetHeight}px`);
      const barPosition = getComputedStyle(bar).position;
      const barInFlow = barPosition !== "absolute" && barPosition !== "fixed" ? bar.offsetHeight : 0;
      const controls = bar.lastElementChild as HTMLElement | null;
      root.setProperty("--uz-topbar-controls-w", `${controls ? controls.offsetWidth : 0}px`);
      const lead = leadRef.current;
      root.setProperty("--uz-topbar-lead-w", `${lead ? Math.round(lead.getBoundingClientRect().right - bar.getBoundingClientRect().left) : 0}px`);
      const head = routeHeadRef.current;
      const headPosition = head ? getComputedStyle(head).position : "static";
      const headInFlow =
        head && headPosition !== "absolute" && headPosition !== "fixed"
          ? head.offsetHeight + (parseFloat(getComputedStyle(head).marginBottom) || 0)
          : 0;
      root.setProperty("--uz-shell-flow-h", `${Math.round(barInFlow + headInFlow)}px`);
    };
    publish();
    const observer = new ResizeObserver(publish);
    observer.observe(bar);
    if (bar.lastElementChild) observer.observe(bar.lastElementChild);
    if (leadRef.current) observer.observe(leadRef.current);
    if (routeHeadRef.current) observer.observe(routeHeadRef.current);
    return () => {
      observer.disconnect();
      root.removeProperty("--uz-shell-flow-h");
      root.removeProperty("--uz-topbar-controls-w");
      root.removeProperty("--uz-topbar-lead-w");
    };
  }, []);
  // A few routes — /dashboard/settings above all — belong to every workspace,
  // so "auto" takes the workspace from the session instead of the route.
  const sessionWorkspace = workspaceForSessionRole(session.role);
  const role: WorkspaceRole = requestedRole === "auto" ? (sessionWorkspace ?? "doctor") : requestedRole;
  /* The route's OWN declared title is authoritative — never the menu word
     ("Overview"), which overwrote 50 of 54 correct server-rendered titles. */
  const resolvedTitle = titleByLanguage?.[lang] ?? (titleI18nKey ? t(titleI18nKey, title) : title);
  const declaredEyebrow = eyebrowByLanguage?.[lang] ?? (eyebrowI18nKey ? t(eyebrowI18nKey, eyebrow ?? "") : eyebrow);
  /* A subtitle that says the title again is the same word twice; dropped here
     rather than route by route, so no page can reintroduce it. */
  const resolvedEyebrow =
    declaredEyebrow && declaredEyebrow.trim().toLocaleLowerCase() === resolvedTitle.trim().toLocaleLowerCase() ? undefined : declaredEyebrow;
  useDocumentTitle(resolvedTitle, updateDocumentTitle);

  const authorised =
    session.status === "ready" && (requestedRole === "auto" ? sessionWorkspace !== null : matchesRole(session.role, role));

  /* The menu belongs to the SIGNED-IN user, never to the route being
     requested: a nurse who opens a doctor URL is refused the content and gets
     their own menu to navigate away with. A session that is loading, signed
     out, or errored has no known role and so gets no menu. */
  const menuRole: WorkspaceRole | null = authorised ? role : sessionWorkspace;

  // Ctrl/⌘ K opens quick search from anywhere in the workspace.
  useEffect(() => {
    if (!menuRole) return;
    const onKey = (event: KeyboardEvent) => {
      // event.code, not event.key: on a Russian or Uzbek-Cyrillic layout the
      // K key produces "л", and the shortcut the header advertises must work.
      if ((event.ctrlKey || event.metaKey) && !event.altKey && (event.code === "KeyK" || event.key.toLowerCase() === "k")) {
        event.preventDefault();
        setPaletteOpen(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [menuRole]);

  const subtitle = description ?? resolvedEyebrow;
  /* Every route is full width (product rule 2026-09-25): the page uses the
     columns the screen has, and a form or reading column caps ITSELF inside
     the page rather than the shell capping the whole route. */
  const maxWidth = contentWidth === "wide" ? "rg-main" : undefined;

  return (
    <InboxUnreadProvider enabled={authorised && menuRole === "doctor"}>
      <div className="uz-app" data-app-shell="">
        <a
          href="#uz-main"
          className="sr-only focus:not-sr-only focus:fixed focus:top-3 focus:left-3 focus:z-[var(--uz-z-menu)] focus:inline-flex focus:min-h-11 focus:items-center focus:rounded-md focus:bg-brand-solid focus:px-4 focus:py-2 focus:text-sm focus:text-on-brand"
        >
          {/* From the BUNDLED chrome dictionary: this is the first focusable
              element on every workspace route. */}
          {t("skipToContent", "Skip to content")}
        </a>

        <div className="lg:grid lg:grid-cols-[auto_minmax(0,1fr)] print:block" data-uz-shell-grid="">
          <Sidebar role={menuRole} />

          <div className={cn("relative min-w-0", fill && "lg:flex lg:h-dvh lg:min-h-0 lg:flex-col")}>
            {/* ONE header for every route and every role: 64px, the same
                controls in the same order. No route may restyle or resize it. */}
            <header
              ref={topbarRef}
              className="uz-workspace-topbar sticky top-0 z-[var(--uz-z-header)] flex h-16 items-center gap-2 border-b border-line bg-surface-1/90 px-gutter backdrop-blur"
              data-workspace-topbar=""
            >
              <div ref={leadRef} className="flex min-w-0 items-center gap-1 lg:gap-2">
                <MobileNav role={menuRole} />
                {/* Below 400px the header cannot hold the brand beside the menu
                    button and five 40px controls (320px is the reflow width);
                    the drawer the menu button opens carries the brand. */}
                <span className="max-[399px]:hidden lg:hidden">
                  <Brand compact />
                </span>
                <CollapseToggle />
                {menuRole ? (
                  <>
                    <span aria-hidden="true" className="hidden h-5 w-px shrink-0 bg-line lg:block" />
                    <Breadcrumbs role={menuRole} title={resolvedTitle} className="hidden lg:block" />
                  </>
                ) : null}
              </div>
              {/* The controls stay the header's LAST child: the geometry above
                  measures them as `lastElementChild`. Every control is mounted
                  from first paint (hidden with `visibility` until the session
                  is known) so the row never widens and shifts its siblings
                  when the session resolves. */}
              <div className="ml-auto flex shrink-0 items-center gap-1">
                <span className={cn("flex", !menuRole && "invisible")}>
                  <SearchTrigger onOpen={() => setPaletteOpen(true)} patients={menuRole === "doctor"} />
                </span>
                {menuRole ? <NotificationsMenu role={menuRole} /> : null}
                <LanguageMenu />
                <ThemeToggle />
                <span aria-hidden="true" className="mx-1.5 hidden h-6 w-px bg-line sm:block" />
                <UserMenu role={menuRole} />
              </div>
            </header>

            <main
              id="uz-main"
              aria-labelledby="uz-route-title"
              data-content-width={contentWidth}
              className={cn("mx-auto w-full px-gutter pt-6 pb-10", maxWidth, fill && "uz-fill lg:flex lg:min-h-0 lg:flex-1 lg:flex-col")}
            >
              {/* The page head is the same block on every route: breadcrumbs
                  (below lg, where the header has no room for them), the title,
                  its one-line description, and the route's actions. */}
              <div ref={routeHeadRef} className="uz-route-head mb-6">
                {menuRole ? <Breadcrumbs role={menuRole} title={resolvedTitle} wrap className="mb-1 -ml-1 lg:hidden" /> : null}
                <div className="flex min-h-12 flex-wrap items-end justify-between gap-x-4 gap-y-3">
                  <div className="min-w-0">
                    <h1 id="uz-route-title" className="text-foreground">
                      {resolvedTitle}
                    </h1>
                    {subtitle ? <div className="mt-1 text-paragraph-sm text-muted-foreground">{subtitle}</div> : null}
                  </div>
                  {actions && authorised ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
                </div>
              </div>

              {session.status === "loading" ? <LoadingState label={resolvedTitle} /> : null}
              {session.status === "signed-out" ? <SignedOutState /> : null}
              {session.status === "error" ? <ErrorState onRetry={session.reload} /> : null}
              {session.status === "ready" && !authorised ? <ForbiddenState /> : null}
              {/* Every authorised session renders the same interactive content;
                  there is no reviewer-only branch to go stale. */}
              {authorised ? (
                <div className="contents" data-workspace-content>
                  <LocaleBoundary>{children}</LocaleBoundary>
                </div>
              ) : null}
            </main>
          </div>
        </div>
        {menuRole ? <CommandPalette role={menuRole} open={paletteOpen} onClose={() => setPaletteOpen(false)} /> : null}
      </div>
    </InboxUnreadProvider>
  );
}

/** Aliases are resolved once, in lib/role-route.ts, for the shell and sign-in alike. */
function matchesRole(sessionRole: string | null, workspace: WorkspaceRole): boolean {
  return workspaceForSessionRole(sessionRole) === workspace;
}

/** "auto" resolves the workspace from the signed-in session — see ShellInner. */
export type ShellRole = WorkspaceRole | "auto";

type ShellProps = {
  role: ShellRole;
  title: string;
  eyebrow?: string;
  /** A line under the title; takes the eyebrow's place when both are given. */
  description?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  titleByLanguage?: Record<LanguageCode, string>;
  titleI18nKey?: string;
  eyebrowByLanguage?: Record<LanguageCode, string>;
  eyebrowI18nKey?: string;
  /** Embedded product previews keep the parent route's browser title. */
  updateDocumentTitle?: boolean;
  /** Every route is full width. "wide" only marks the three
      rehabilitation-generation screens (rg-main) for their own stylesheet. */
  contentWidth?: "default" | "wide" | "full";
  fill?: boolean;
};

export function WorkspaceShell(props: ShellProps) {
  return (
    <SessionProvider>
      <ShellInner {...props} updateDocumentTitle={props.updateDocumentTitle ?? true} />
    </SessionProvider>
  );
}
