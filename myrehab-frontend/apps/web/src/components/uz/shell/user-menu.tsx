"use client";

/**
 * Who is signed in, and how they leave: the header's account menu is the one
 * place for both (the sidebar no longer repeats the person at its foot).
 */
import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Menu } from "@base-ui/react/menu";
import { ChevronDown, LogOut, Settings, UserRound } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { clearClinicalDrafts } from "@/lib/clinical-drafts";
import { useLanguage } from "@/lib/i18n";
import { shellCopy } from "@/lib/shell-copy";
import { cn } from "@/lib/utils";
import { Avatar } from "../primitives";
import { useSession } from "../session";
import { workspaceLabel, workspaceNav, type WorkspaceRole } from "../nav";
import { onNavClick } from "./nav-watchdog";

export function useSignOut() {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  async function signOut() {
    setBusy(true);
    try {
      await apiFetch("/auth/logout", { method: "POST" });
    } catch {
      /* fall through — the redirect below still leaves the workspace */
    } finally {
      /* Leaving is leaving, whether or not the server answered: no unsent
         clinical text stays in the tab for the next account (N4). */
      clearClinicalDrafts();
      // replace keeps this an in-app navigation; refresh() drops any cached
      // router entry so a signed-out user cannot see a stale workspace.
      router.replace("/login");
      router.refresh();
    }
  }
  return { signOut, busy };
}

/** A role's own settings page — the doctor's and the patient's differ. */
function settingsHref(role: WorkspaceRole): string | null {
  return workspaceNav[role].find((item) => item.page === "settings" || item.page === "patient-settings")?.href ?? null;
}

const itemClass =
  "flex h-9 cursor-pointer items-center gap-2.5 rounded-sm px-2.5 text-paragraph-sm text-foreground no-underline outline-none select-none transition-colors duration-200 data-highlighted:bg-weak [&_svg]:size-[1.125rem] [&_svg]:shrink-0 [&_svg]:text-soft-foreground";

/** The person's initials, or a neutral person glyph while no name is known. */
export function PersonMark({ name, className }: { name: string; className?: string }) {
  if (name) return <Avatar name={name} className={className} />;
  return (
    <span aria-hidden="true" className={cn("grid shrink-0 place-content-center rounded-full bg-weak text-soft-foreground [&_svg]:size-[55%]", className)}>
      <UserRound />
    </span>
  );
}

/**
 * The header's account control. It is also the header's identity slot
 * (`data-shell-identity`, shell-identity.spec.ts): the name is read after the
 * session resolves (/auth/me), so the slot has a FIXED width from first paint
 * and nothing beside it moves when the name lands.
 */
export function UserMenu({ role }: { role: WorkspaceRole | null }) {
  const session = useSession();
  const { lang, t, ui } = useLanguage();
  const copy = shellCopy[lang];
  const { signOut, busy } = useSignOut();
  const name = session.displayName ?? "";
  const settings = role ? settingsHref(role) : null;
  return (
    <Menu.Root>
      <Menu.Trigger
        data-shell-identity=""
        aria-label={name ? `${copy.account}: ${name}` : copy.account}
        disabled={!role}
        className={cn(
          "flex min-h-10 min-w-0 items-center gap-2 rounded-[10px] p-1 text-left transition-colors duration-200 hover:bg-weak data-popup-open:bg-weak 2xl:pr-2",
          !role && "invisible",
        )}
      >
        {/* Until /auth/me answers (or when it fails) there is no name to show
            and none is invented: a person glyph holds the slot, and the menu —
            with its sign-out — stays reachable. */}
        <PersonMark name={name} className="size-8" />
        {/* The name shows beside the avatar only where the header has room for
            it and the breadcrumb trail both (2xl); below that the trigger's
            accessible name and the open menu's head name the signed-in person,
            and the name stays in the DOM. */}
        <span className="hidden w-36 min-w-0 truncate text-sm font-medium text-foreground 2xl:block" title={session.displayName ?? undefined}>
          {session.displayName}
        </span>
        <ChevronDown aria-hidden="true" className="hidden size-4 shrink-0 text-soft-foreground 2xl:block" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner sideOffset={8} align="end" className="z-[var(--uz-z-menu)] outline-none">
          <Menu.Popup className="uz-popup flex w-64 flex-col rounded-xl bg-surface-1 p-1.5 text-foreground shadow-regular-md ring-1 ring-inset ring-line outline-none">
            <div className="flex items-center gap-2.5 p-2">
              <PersonMark name={name} className="size-9" />
              <div className="grid min-w-0">
                <span className="truncate text-label-sm text-foreground">{name}</span>
                {role ? <span className="truncate text-paragraph-xs text-muted-foreground">{t(workspaceLabel[role].i18nKey, workspaceLabel[role].label)}</span> : null}
              </div>
            </div>
            <Menu.Separator className="-mx-1.5 my-1.5 h-px bg-line" />
            {settings ? (
              <Menu.LinkItem render={<Link href={settings} prefetch={false} onClick={onNavClick(settings)} />} className={itemClass}>
                <Settings aria-hidden="true" />
                <span className="min-w-0 flex-1 truncate">{copy.accountSettings}</span>
              </Menu.LinkItem>
            ) : null}
            {/* data-leaves-page: sign-out leaves without an href, so it declares
                itself to the unsaved-changes guard, which holds it behind the
                same "leave without saving?" dialog as a link. */}
            <Menu.Item onClick={signOut} disabled={busy} data-leaves-page="true" className={cn(itemClass, "text-danger data-highlighted:bg-danger-soft [&_svg]:text-danger")}>
              <LogOut aria-hidden="true" />
              <span className="min-w-0 flex-1 truncate">{ui("logout", "Sign out securely")}</span>
            </Menu.Item>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}
