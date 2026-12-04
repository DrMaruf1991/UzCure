/**
 * Sentry — browser/frontend exceptions + release health ONLY (v1.1 §F).
 *
 * Scope is deliberately narrow per the architecture's third-audit override:
 * backend observability uses sanitized tracing and structured logs; Sentry earns its keep on
 * browser JavaScript failures, release regressions and frontend error
 * correlation. It must never become a second workflow ledger.
 *
 * Privacy: same allowlist-first posture as the backend boundary. No request
 * bodies, no clinical text, no PII — beforeSend strips URLs down to path and
 * drops breadcrumb payloads that could carry case content.
 *
 * Release identity comes from the git-stamped build (scripts/stamp-build.mjs
 * → NEXT_PUBLIC_BUILD_SHA), so every event is attributable to the exact
 * commit serving uzcure.com — the same value /build.json attests.
 *
 * DSN is provided at build time via NEXT_PUBLIC_SENTRY_DSN. Absent DSN = the
 * SDK stays fully inert (local dev, CI), and this module is a no-op.
 */
const dsn = process.env.NEXT_PUBLIC_SENTRY_DSN;

/* The SDK is imported only when a DSN exists. A static import shipped a
   468 KB chunk on every route of every role while the DSN was empty, and
   Lighthouse measured it as the largest single cost on the workspace
   (performance 64–92 across 50 routes). Without a DSN nothing is loaded;
   with one, the same init runs after the page is interactive. */
if (dsn) {
  void import("@sentry/nextjs").then((Sentry) => {
  Sentry.init({
    dsn,
    release: process.env.NEXT_PUBLIC_BUILD_SHA ?? "unknown",
    environment:
      process.env.NEXT_PUBLIC_DEPLOY_TARGET === "static-export"
        ? "production"
        : "development",

    // Errors-first: full error sampling, no performance tracing noise until
    // a demonstrated need (§F: distinct value only).
    sampleRate: 1.0,
    tracesSampleRate: 0,

    // Only our own origins — third-party script noise is not our regression
    // signal.
    allowUrls: [/https:\/\/(www\.)?uzcure\.com/],

    beforeSend(event) {
      // Allowlist-first: strip anything that could carry clinical content.
      if (event.request) {
        delete event.request.cookies;
        delete event.request.data;
        delete event.request.headers;
        if (event.request.url) {
          // keep path, drop query (could hold tokens or search text)
          event.request.url = event.request.url.split("?")[0];
        }
      }
      delete event.user;
      if (event.breadcrumbs) {
        event.breadcrumbs = event.breadcrumbs
          .filter((b) => b.category !== "console") // console lines may echo case text
          .map((b) => {
            if (b.data && typeof b.data.url === "string") {
              b.data.url = b.data.url.split("?")[0];
            }
            delete b.message;
            return b;
          });
      }
      return event;
    },
  });

  // Controlled-test-exception hook (v1.1: "prove the integration using a
  // controlled test exception"). Never fires on its own; a human (or the
  // verification script) calls window.__uzcureSentryProbe() explicitly.
  (window as unknown as Record<string, unknown>).__uzcureSentryProbe = (
    tag = "manual",
  ) => {
    Sentry.captureException(
      new Error(`UzCure Sentry integration probe [${tag}]`),
    );
  };
  });
}
