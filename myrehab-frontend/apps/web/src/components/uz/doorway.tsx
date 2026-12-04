"use client";

/**
 * The frame of every page that stands outside the workspace shell — sign-in's
 * siblings (/password-change, /specialty), the 404, /offline, the dashboard
 * dispatcher and the workspace's last-resort error boundary: a 64px bar with
 * the brand and the language/theme controls (the same height and hairline as
 * the workspace header), and one centred workbench card holding the page's
 * state — its header (a quiet context line with a 16px mark in the state's
 * tone, the page's h1, one description) over its body.
 *
 * It mounts `uz-app` itself: these pages replace the shell, and without it the
 * workspace ground, type scale and tokens are absent.
 */
import type { ReactNode } from "react";
import Link from "next/link";

import { useLanguage } from "@/lib/i18n";
import { publicCopy } from "@/lib/public-copy";
import { cn } from "@/lib/utils";
import { BrandLogo } from "./brand-logo";
import { PublicControls } from "./public-controls";
import { WbCard } from "./workbench";

type Tone = "brand" | "danger" | "warning" | "neutral";

/* The state's colour lives in its 16px mark only; the card stays neutral. */
const markTone: Record<Tone, string> = {
  brand: "text-primary",
  danger: "text-danger",
  warning: "text-warning",
  neutral: "text-soft-foreground",
};

export function Doorway({
  titleId,
  eyebrow,
  title,
  description,
  icon,
  tone = "brand",
  brandLinksHome = true,
  wide = false,
  children,
}: {
  titleId: string;
  /** A quiet context line above the title, in sentence case. */
  eyebrow?: ReactNode;
  /** Omit when a child renders the page's own heading (the element with `titleId`). */
  title?: ReactNode;
  description?: ReactNode;
  /** A 16px mark before the context line, in the state's tone. */
  icon?: ReactNode;
  tone?: Tone;
  /** The brand is a link home, except on a step the reader cannot leave (specialty). */
  brandLinksHome?: boolean;
  /** A wider card for a form with a long list (specialty). */
  wide?: boolean;
  children?: ReactNode;
}) {
  const { lang } = useLanguage();
  const publicText = publicCopy[lang];
  const brand = (
    <>
      <BrandLogo className="size-8 shrink-0" />
      <span className="grid min-w-0">
        <span className="text-label-sm text-foreground">UzCure</span>
        <span className="truncate text-paragraph-xs text-muted-foreground">{publicText.rehabilitationLabel}</span>
      </span>
    </>
  );
  return (
    <div className="uz-app flex min-h-dvh flex-col bg-background">
      <header className="flex h-16 shrink-0 items-center justify-between gap-3 border-b border-line bg-surface-1 px-gutter">
        {brandLinksHome ? (
          <Link prefetch={false} href="/" aria-label={publicText.homeLabel} className="inline-flex min-h-10 min-w-0 items-center gap-2 rounded-[10px] no-underline">
            {brand}
          </Link>
        ) : (
          <span className="inline-flex min-w-0 items-center gap-2">{brand}</span>
        )}
        <PublicControls />
      </header>
      <main id="uz-main" aria-labelledby={titleId} className="grid flex-1 place-items-center px-4 py-10 sm:py-16">
        <WbCard as="div" className={cn("w-full", wide ? "max-w-xl" : "max-w-md")} data-doorway-card="">
          {title !== undefined ? (
            <div className="grid gap-1 border-b border-line px-panel py-4">
              {eyebrow ? (
                <p className="flex items-center gap-2 text-paragraph-xs text-muted-foreground">
                  {icon ? (
                    <span aria-hidden="true" className={cn("grid shrink-0 [&_svg]:size-4", markTone[tone])}>
                      {icon}
                    </span>
                  ) : null}
                  {eyebrow}
                </p>
              ) : null}
              <h1 id={titleId} className="text-foreground">
                {title}
              </h1>
              {description ? <div className="grid gap-1 text-paragraph-sm text-muted-foreground">{description}</div> : null}
            </div>
          ) : null}
          {children ? <div className="grid min-w-0 gap-4 p-panel">{children}</div> : null}
        </WbCard>
      </main>
    </div>
  );
}
