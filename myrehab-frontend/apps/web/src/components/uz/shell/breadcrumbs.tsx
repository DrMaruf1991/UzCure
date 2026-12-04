"use client";

/**
 * Breadcrumbs, derived from the role's own menu so no route has to declare
 * them: the workspace home, the menu item the page belongs to, then the page
 * itself. A deep-linked page (Patient 360 under Patients, DD-3) gets its
 * parent as a link and its own title as the last crumb.
 *
 * `trailing` is for routes whose page title sits in the header row itself
 * (the compact title, uzcure-theme.css): the trail stops at the parent and
 * ends in a separator, and the route's h1 completes it.
 */
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ChevronRight, House } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";
import { shellCopy } from "@/lib/shell-copy";
import { workspaceLabel, workspaceNav, type WorkspaceRole } from "../nav";
import { onNavClick } from "./nav-watchdog";
import { activeNavItem } from "./sidebar";

type Crumb = { label: string; href?: string; home?: boolean };

export function useBreadcrumbs(role: WorkspaceRole, title: string, includeCurrent: boolean): Crumb[] {
  const pathname = usePathname();
  const { t } = useLanguage();
  const home = workspaceNav[role][0];
  const crumbs: Crumb[] = [{ label: t(workspaceLabel[role].i18nKey, workspaceLabel[role].label), href: home.href, home: true }];
  const item = activeNavItem(role, pathname);
  if (item) {
    const itemLabel = item.i18nKey ? t(item.i18nKey, item.label) : item.label;
    crumbs.push({ label: itemLabel, href: pathname === item.href ? undefined : item.href });
    if (pathname !== item.href) crumbs.push({ label: title });
  } else {
    crumbs.push({ label: title });
  }
  if (!includeCurrent) {
    const last = crumbs[crumbs.length - 1];
    if (!last.href && crumbs.length > 1) crumbs.pop();
  }
  return crumbs;
}

export function Breadcrumbs({
  role,
  title,
  trailing = false,
  wrap = false,
  className,
}: {
  role: WorkspaceRole;
  title: string;
  trailing?: boolean;
  /** Wrap onto more lines (above the page title) instead of truncating (the header row). */
  wrap?: boolean;
  className?: string;
}) {
  const { lang } = useLanguage();
  const crumbs = useBreadcrumbs(role, title, !trailing);
  return (
    <nav aria-label={shellCopy[lang].breadcrumbAria} className={cn("min-w-0", className)} data-shell-breadcrumbs="">
      <ol className={cn("flex min-w-0 items-center gap-x-1 text-sm", wrap && "flex-wrap")}>
        {crumbs.map((crumb, index) => {
          const last = index === crumbs.length - 1;
          return (
            <li key={`${index}-${crumb.label}`} className={cn("flex min-w-0 items-center gap-1", !last && !crumb.home && "max-w-[16rem]", crumb.home && "shrink-0", !wrap && !last && "shrink-[2]")}>
              {crumb.href ? (
                <Link
                  href={crumb.href}
                  prefetch={false}
                  onClick={onNavClick(crumb.href)}
                  aria-label={crumb.home ? crumb.label : undefined}
                  title={crumb.home ? crumb.label : undefined}
                  className={cn(
                    "flex min-h-10 min-w-0 items-center gap-1.5 rounded-md font-medium text-muted-foreground no-underline transition-colors duration-200 hover:text-foreground",
                    crumb.home ? "min-w-10 justify-center hover:bg-weak" : "px-1",
                  )}
                >
                  {/* The workspace home is its icon alone: its name already
                      heads the sidebar, and in the header row it cost the
                      page's own crumb its room (Russian, 1280px). */}
                  {crumb.home ? <House aria-hidden="true" className="size-4.5 shrink-0" /> : <span className="truncate">{crumb.label}</span>}
                </Link>
              ) : (
                <span aria-current="page" className="min-w-0 truncate px-1 font-medium text-foreground" title={crumb.label}>
                  {crumb.label}
                </span>
              )}
              {!last || trailing ? <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-disabled" /> : null}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
