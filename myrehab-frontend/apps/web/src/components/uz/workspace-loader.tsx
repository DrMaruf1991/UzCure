"use client";

/**
 * The landing page's loader, on the clinical workspace: the same blurred
 * backdrop, blinking dots and ECG trace (components/uzcure/page-loader.tsx),
 * in the workspace's own light or dark theme.
 *
 * Mounted once in app/dashboard/layout.tsx, which `next/navigation` keeps
 * alive across same-document navigations, so it covers a fresh load of the
 * workspace — the first paint, the session decision — and never reappears on
 * a menu click. It waits for `window.load` and for the session to be decided,
 * stays at least 600 ms so a fast load does not flash, and gives up after
 * 8 s whatever is still pending; each page's own panels then show their own
 * loading states for their own data.
 */
import { PageLoader } from "@/components/uzcure/page-loader";
import { useLanguage } from "@/lib/i18n";
import { loaderCopy } from "@/lib/loader-copy";
import { useSession } from "./session";

export function WorkspaceLoader() {
  const session = useSession();
  const { lang } = useLanguage();
  const copy = loaderCopy[lang];
  /* Hydration and the session decision are the gate; window.load is not
     (page-loader.tsx `waitForLoad`): a painted plan must never sit under a blur
     waiting for its last video poster. */
  return <PageLoader theme="auto" label={copy.loading} ariaLabel={copy.ariaLabel} minDuration={300} ready={session.status !== "loading"} waitForLoad={false} />;
}
