"use client";

/**
 * The 404 page.
 *
 * WHAT WAS THERE BEFORE
 *
 * Nothing. With no `not-found.tsx`, Next emits its built-in page into
 * `out/404.html`, and that page is:
 *
 *   - English only. Measured with the language set to Russian, the body still
 *     read "404: This page could not be found." while `<html lang>` correctly
 *     said `ru` — declared language and actual language disagreeing, which is
 *     WCAG 3.1.1.
 *   - a dead end: zero anchors. No navigation, no route home, no brand.
 *   - outside the design system, carrying its own `prefers-color-scheme` block,
 *     so its body colour flipped between pure black and pure white independently
 *     of the app's theme.
 *
 * AND IT WAS NEVER EVEN SERVED
 *
 * Requesting a missing route on production returned Azure's OWN page: its title
 * read "Azure Static Web Apps - 404: Not found", the document language was
 * hard-coded to English, and it linked Azure's CDN favicon. That happened
 * because `staticwebapp.config.json` declared no `responseOverrides`, so the
 * platform's generic error page stood in for the product. That half of the fix
 * lives in that config file; this file is the page it now serves.
 *
 * WHY IT LOOKS LIKE THE REST OF THE WORKSPACE
 *
 * `uz-app` is what scopes the workspace background, surface treatment and type
 * scale. Without it a token-styled component inherits one theme's foreground
 * over the other theme's ground — the same defect that made the dashboard
 * dispatcher unreadable at 1.07:1 in dark mode.
 */
import { Compass } from "lucide-react";

import { LinkButton } from "@/components/uz/primitives";
import { Doorway } from "@/components/uz/doorway";
import { useLanguage } from "@/lib/i18n";
import { sharedUiCopy } from "@/lib/shared-ui-copy";

export default function NotFound() {
  // A public-scope page: the workspace corpus is not hydrated here
  // (components/locale-bootstrap.tsx), so `t()` answered every Uzbek and
  // Russian reader in English. The page reads its own four-language table,
  // which is also correct during static generation of out/404.html.
  const { lang } = useLanguage();
  const copy = sharedUiCopy[lang];

  return (
    <Doorway
      titleId="uz-not-found-title"
      icon={<Compass />}
      eyebrow="404"
      title={copy.notFoundTitle}
      description={copy.notFoundBody}
    >
      {/* A 404 with no way out is a dead end. This is the route home. */}
      <LinkButton href="/" variant="primary" className="w-full">
        {copy.notFoundHome}
      </LinkButton>
    </Doorway>
  );
}
