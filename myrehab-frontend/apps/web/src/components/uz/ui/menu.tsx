"use client";

/**
 * Align UI Dropdown (alignui dropdown.tsx) on Base UI's Menu: keyboard
 * navigation, typeahead, focus return and outside-click dismissal come from
 * Base UI; the surface is Align UI's — 16px radius, white, hairline ring,
 * md shadow, 8px padding, 8px-radius items that tint bg-weak-50 when
 * highlighted, and the fade + 96% zoom entry.
 *
 * Parts: items (icon, description, trailing shortcut, danger tone), link
 * items, checkbox and radio items with their indicators, section labels,
 * separators and submenus. Inside a modal the popup is portalled into that
 * <dialog> — the kit's Modal lives in the browser's top layer, and a popup on
 * <body> would open beneath it.
 */
import { useRef, type ReactElement, type ReactNode } from "react";
import Link from "next/link";
import { Menu } from "@base-ui/react/menu";
import { Check, ChevronRight, Circle } from "lucide-react";

import { cn } from "@/lib/utils";

const popupClass =
  "uz-popup flex min-w-56 flex-col gap-px rounded-xl bg-surface-1 p-1.5 text-foreground shadow-regular-md ring-1 ring-inset ring-line outline-none";

export function DropdownMenu({
  trigger,
  children,
  align = "end",
  side = "bottom",
  className,
}: {
  /** The trigger element (usually a <Button>); it receives the menu's aria wiring. */
  trigger: ReactElement;
  children: ReactNode;
  align?: "start" | "center" | "end";
  side?: "top" | "bottom" | "left" | "right";
  className?: string;
}) {
  // Where the popup portals: the trigger's <dialog> (the kit's Modal is in
  // the top layer, and a popup on <body> would open beneath it), or <body>.
  const portalRef = useRef<HTMLElement | null>(null);
  const trackPortal = (node: HTMLElement | null) => {
    if (node) portalRef.current = node.closest("dialog") ?? document.body;
  };
  return (
    <Menu.Root>
      <Menu.Trigger render={trigger} ref={trackPortal} />
      <Menu.Portal container={portalRef}>
        <Menu.Positioner sideOffset={8} align={align} side={side} className="z-[var(--uz-z-menu)] outline-none">
          <Menu.Popup className={cn(popupClass, className)}>{children}</Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}

const itemClass =
  "flex min-h-9 cursor-pointer items-center gap-2.5 rounded-sm px-2.5 py-1.5 text-paragraph-sm text-foreground no-underline outline-none select-none transition-colors duration-200 data-highlighted:bg-weak data-disabled:cursor-not-allowed data-disabled:text-disabled [&_svg]:size-[1.125rem] [&_svg]:shrink-0 [&_svg]:text-soft-foreground";

function ItemBody({ icon, children, description, shortcut }: { icon?: ReactNode; children: ReactNode; description?: ReactNode; shortcut?: ReactNode }) {
  return (
    <>
      {icon}
      <span className="grid min-w-0 flex-1 py-1.5">
        <span className="truncate">{children}</span>
        {description ? <span className="text-xs text-muted-foreground">{description}</span> : null}
      </span>
      {shortcut ? (
        <kbd className="ml-3 shrink-0 rounded-md bg-weak px-1.5 py-0.5 font-sans text-xs font-medium text-soft-foreground ring-1 ring-inset ring-line">{shortcut}</kbd>
      ) : null}
    </>
  );
}

export function DropdownItem({
  icon,
  children,
  description,
  shortcut,
  onClick,
  disabled,
  tone = "neutral",
  className,
}: {
  icon?: ReactNode;
  children: ReactNode;
  description?: ReactNode;
  /** A keyboard hint shown at the end of the row ("⌘K"). It restates; it does not bind. */
  shortcut?: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  tone?: "neutral" | "danger";
  className?: string;
}) {
  return (
    <Menu.Item onClick={onClick} disabled={disabled} className={cn(itemClass, tone === "danger" && "text-danger [&_svg]:text-danger", className)}>
      <ItemBody icon={icon} description={description} shortcut={shortcut}>
        {children}
      </ItemBody>
    </Menu.Item>
  );
}

/** An in-app link row: a same-document Next link, never a full page load. */
export function DropdownLinkItem({ icon, href, children, description, className }: { icon?: ReactNode; href: string; children: ReactNode; description?: ReactNode; className?: string }) {
  return (
    <Menu.LinkItem render={<Link href={href} prefetch={false} />} className={cn(itemClass, className)}>
      <ItemBody icon={icon} description={description}>
        {children}
      </ItemBody>
    </Menu.LinkItem>
  );
}

export function DropdownCheckboxItem({
  checked,
  onCheckedChange,
  children,
  description,
  disabled,
}: {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  children: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
}) {
  return (
    <Menu.CheckboxItem checked={checked} onCheckedChange={onCheckedChange} disabled={disabled} closeOnClick={false} className={cn(itemClass, "group/check")}>
      <span aria-hidden="true" className="grid size-5 shrink-0 place-content-center">
        <span className="grid size-4 place-content-center rounded-[4px] ring-1 ring-inset ring-line-strong transition-colors duration-200 group-data-checked/check:bg-primary group-data-checked/check:ring-primary">
          <Menu.CheckboxItemIndicator>
            <Check className="size-3! text-on-brand!" strokeWidth={3} />
          </Menu.CheckboxItemIndicator>
        </span>
      </span>
      <ItemBody description={description}>{children}</ItemBody>
    </Menu.CheckboxItem>
  );
}

export function DropdownRadioGroup<T extends string>({ value, onValueChange, children }: { value: T; onValueChange: (value: T) => void; children: ReactNode }) {
  return (
    <Menu.RadioGroup value={value} onValueChange={(next) => onValueChange(next as T)} className="flex flex-col gap-1">
      {children}
    </Menu.RadioGroup>
  );
}

export function DropdownRadioItem({ value, children, description, disabled }: { value: string; children: ReactNode; description?: ReactNode; disabled?: boolean }) {
  return (
    <Menu.RadioItem value={value} disabled={disabled} closeOnClick={false} className={itemClass}>
      <span aria-hidden="true" className="grid size-5 shrink-0 place-content-center">
        <Menu.RadioItemIndicator keepMounted className="grid size-4 place-content-center rounded-full ring-1 ring-inset ring-line-strong data-checked:bg-primary data-checked:ring-primary">
          <Circle className="size-1.5! fill-current text-on-brand!" />
        </Menu.RadioItemIndicator>
      </span>
      <ItemBody description={description}>{children}</ItemBody>
    </Menu.RadioItem>
  );
}

/** A nested menu opened from a row that shows a trailing chevron. */
export function DropdownSubmenu({ icon, label, children }: { icon?: ReactNode; label: ReactNode; children: ReactNode }) {
  return (
    <Menu.SubmenuRoot>
      <Menu.SubmenuTrigger className={cn(itemClass, "data-popup-open:bg-weak")}>
        <ItemBody icon={icon}>{label}</ItemBody>
        <ChevronRight aria-hidden="true" className="size-4!" />
      </Menu.SubmenuTrigger>
      <Menu.Portal>
        <Menu.Positioner sideOffset={4} alignOffset={-8} className="z-[var(--uz-z-menu)] outline-none">
          <Menu.Popup className={popupClass}>{children}</Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.SubmenuRoot>
  );
}

export function DropdownLabel({ children }: { children: ReactNode }) {
  return <div className="px-2 pt-1 pb-1 text-xs font-medium tracking-wide text-soft-foreground uppercase">{children}</div>;
}

export function DropdownSeparator() {
  return <Menu.Separator className="my-1 h-px bg-line" />;
}
