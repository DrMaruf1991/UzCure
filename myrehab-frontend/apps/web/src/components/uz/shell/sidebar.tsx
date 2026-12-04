"use client";

/**
 * The workspace sidebar — Align UI's light sidebar.
 *
 *   >=1024px  a persistent column: brand, then the grouped menu to the foot
 *             (who is signed in, and sign-out, live in the header's account
 *             menu only — user-menu.tsx).
 *             It collapses to an icon rail (80px); the choice is remembered
 *             and stamped before first paint (sidebar-state.ts).
 *   <1024px   the same menu inside a left drawer, opened from the header.
 *
 * Menu items are grouped when the role's nav declares groups (the doctor:
 * Main · Clinical work · Other); every other role keeps one list under its
 * workspace label. The current item is the strong one — tinted ground, a
 * primary icon, a primary bar on the sidebar's edge and a trailing chevron.
 */
import { useState } from "react";
import Link, { useLinkStatus } from "next/link";
import { usePathname } from "next/navigation";
import { Menu as MenuIcon } from "lucide-react";

import { cn } from "@/lib/utils";
import { fill, useLanguage } from "@/lib/i18n";
import { shellCopy } from "@/lib/shell-copy";
import { Button } from "../primitives";
import { BrandLogo } from "../brand-logo";
import { Drawer } from "../ui/modal";
import { Tooltip } from "../ui/tooltip";
import { workspaceLabel, workspaceNav, type NavGroup, type NavItem, type WorkspaceRole } from "../nav";
import { onNavClick } from "./nav-watchdog";
import { useInboxUnread } from "./inbox-unread";
import { useSidebarCollapsed } from "./sidebar-state";

const GROUP_ORDER: NavGroup[] = ["main", "clinical", "other"];

/** The nav item a pathname belongs to: its own href, or a deep-link page it owns (DD-3). */
export function activeNavItem(role: WorkspaceRole, pathname: string): NavItem | null {
  return workspaceNav[role].find((item) => pathname === item.href || (item.activePathnames?.includes(pathname) ?? false)) ?? null;
}

/**
 * A clicked link's pending navigation, announced to assistive technology
 * only. The visible pulsing dot it used to draw is gone: it flashed on every
 * click and sat in its own 8px slot at the end of each item, so the items'
 * right edge (badge, chevron) never matched their left padding.
 */
function NavPendingHint() {
  const { pending } = useLinkStatus();
  const { t } = useLanguage();
  return (
    <span className="uz-nav-pending-slot sr-only" data-nav-pending="" role="status" aria-live="polite" data-link-pending={pending ? "true" : "false"}>
      {pending ? t("navOpeningPage", "Opening page") : ""}
    </span>
  );
}

/**
 * Brand: the mark and the product, with the workspace named beneath it in
 * the sidebar. `prefetch={false}` is load-bearing on the static-export target
 * (a full prefetch asks SWA for an extensionless RSC payload, gets HTML, and
 * hangs the router), see e2e/shell-persistent-chrome.spec.ts.
 */
export function Brand({ role, compact = false }: { role?: WorkspaceRole | null; compact?: boolean }) {
  const { t } = useLanguage();
  return (
    // aria-label: in the collapsed rail the words are display:none and the
    // mark is decorative, so the link needs its name stated.
    <Link href="/dashboard" prefetch={false} aria-label="UzCure" title="UzCure" className="relative flex min-h-11 min-w-11 items-center gap-3 no-underline" onClick={onNavClick("/dashboard")}>
      <BrandLogo className="size-9 shrink-0" />
      <span className={cn("uz-side-text grid min-w-0 leading-tight", compact && "max-sm:sr-only")}>
        <span className="uz-brand-name truncate text-[0.95rem] font-semibold tracking-tight text-foreground">UzCure</span>
        {role && !compact ? <span className="truncate text-xs text-muted-foreground">{t(workspaceLabel[role].i18nKey, workspaceLabel[role].label)}</span> : null}
      </span>
      <NavPendingHint />
    </Link>
  );
}

function NavBadge({ value, label }: { value: number; label: string }) {
  return (
    <span className="uz-side-badge tabular grid h-5 min-w-5 place-content-center rounded-full bg-brand-solid px-1.5 text-[0.6875rem] leading-none font-semibold text-on-brand" aria-label={label}>
      {value > 99 ? "99+" : value}
    </span>
  );
}

function NavLink({ item, active, collapsed }: { item: NavItem; active: boolean; collapsed: boolean }) {
  const { lang, t } = useLanguage();
  const unread = useInboxUnread();
  const label = item.i18nKey ? t(item.i18nKey, item.label) : item.label;
  const badge = item.badge === "inbox-unread" && unread.unread !== null && unread.unread > 0 ? unread.unread : null;
  const Icon = item.icon;
  const link = (
    <Link
      href={item.href}
      prefetch={false}
      aria-current={active ? "page" : undefined}
      aria-label={collapsed ? label : undefined}
      className="uz-side-link relative flex min-h-10 items-center gap-2.5 rounded-[10px] px-3 text-sm font-medium no-underline"
      data-nav-link=""
      onClick={onNavClick(item.href)}
    >
      <span className="relative grid shrink-0 place-content-center">
        <Icon className="uz-side-icon size-5" />
        {badge !== null ? <span className="uz-side-dot" aria-hidden="true" /> : null}
      </span>
      <span className="uz-side-label min-w-0 flex-1 truncate">{label}</span>
      {badge !== null ? <NavBadge value={badge} label={fill(shellCopy[lang].unread, { n: badge })} /> : null}
      <NavPendingHint />
    </Link>
  );
  return collapsed ? (
    <Tooltip content={badge !== null ? `${label} · ${badge}` : label} side="right">
      {link}
    </Tooltip>
  ) : (
    link
  );
}

export function SidebarNav({ role, collapsed = false }: { role: WorkspaceRole; collapsed?: boolean }) {
  const pathname = usePathname();
  const { lang, t } = useLanguage();
  const copy = shellCopy[lang];
  const items = workspaceNav[role];
  const active = activeNavItem(role, pathname);
  const grouped = items.some((item) => item.group);
  const sections = grouped
    ? GROUP_ORDER.map((group) => ({ key: group, label: copy.navGroups[group], items: items.filter((item) => item.group === group) })).filter((section) => section.items.length)
    : [{ key: "all", label: t(workspaceLabel[role].i18nKey, workspaceLabel[role].label), items }];
  return (
    <nav aria-label={t("navWorkspaceAria", "Workspace navigation")} className="grid gap-5" data-nav="">
      {sections.map((section) => (
        <div key={section.key} className="uz-side-group grid gap-1">
          <p className="uz-side-group-label px-3 pb-1 text-xs font-medium tracking-wide text-soft-foreground uppercase">{section.label}</p>
          {section.items.map((item) => (
            <NavLink key={item.page} item={item} active={active?.page === item.page} collapsed={collapsed} />
          ))}
        </div>
      ))}
    </nav>
  );
}

export function Sidebar({ role }: { role: WorkspaceRole | null }) {
  const collapsed = useSidebarCollapsed();
  return (
    <aside className="uz-sidebar sticky top-0 z-[var(--uz-z-sticky-content)] hidden h-dvh flex-col lg:flex" data-sidebar-rail="">
      <div className="uz-side-head flex h-16 shrink-0 items-center border-b border-line">
        <div className="uz-side-brand min-w-0">
          <Brand role={role} />
        </div>
      </div>
      <div className="uz-side-body min-h-0 flex-1 overflow-y-auto" data-shell-side-body="">{role ? <SidebarNav role={role} collapsed={collapsed} /> : null}</div>
    </aside>
  );
}

/**
 * Below the desktop breakpoint the sidebar becomes a drawer (Align UI's
 * responsive pattern). The trigger holds its slot from first paint whether or
 * not the role is known yet, so the header never shifts; the drawer closes
 * itself on every route change.
 */
export function MobileNav({ role }: { role: WorkspaceRole | null }) {
  const { t } = useLanguage();
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [openedAt, setOpenedAt] = useState(pathname);
  if (open && openedAt !== pathname) setOpen(false);
  const label = t("navOpenMenu", "Open menu");
  return (
    <>
      <Button
        variant="ghost"
        size="icon"
        className={cn("lg:hidden", !role && "invisible")}
        aria-label={label}
        title={label}
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => {
          setOpenedAt(pathname);
          setOpen(true);
        }}
      >
        <MenuIcon aria-hidden="true" className="size-5" />
      </Button>
      {role ? (
        <Drawer
          side="left"
          open={open}
          onClose={() => setOpen(false)}
          title={t(workspaceLabel[role].i18nKey, workspaceLabel[role].label)}
          icon={<BrandLogo className="size-6" />}
          bodyClassName="uz-side-drawer p-4"
        >
          <SidebarNav role={role} />
        </Drawer>
      ) : null}
    </>
  );
}
