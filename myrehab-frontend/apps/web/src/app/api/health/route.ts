import { NextResponse } from "next/server";

export const dynamic = "force-static";

/**
 * Liveness and build provenance for the deployed web bundle.
 *
 * This endpoint is public and unauthenticated. It used to answer
 * `status: "preview-ready"`, `maturity: "isolated-foundation"`,
 * `surface: "non-clinical-migration-preview"` and `phi: "not-connected"` —
 * a description of the migration this app finished long ago. It was still being
 * served on the same origin that sells a seven-role clinical platform, so the
 * product and its own health endpoint publicly contradicted each other.
 *
 * It now reports only what a static web bundle can truthfully attest to: that it
 * is serving, the commit it was built from, and the API it is configured
 * against. Statements about PHI handling and clinical maturity belong to the
 * backend that actually holds the data; a static export cannot know them, and
 * answering anyway is precisely how it came to answer wrongly.
 */
export function GET() {
  return NextResponse.json(
    {
      status: "ok",
      surface: "web",
      // `build` was `NEXT_PUBLIC_BUILD_SHA ?? "local-development"` and nothing
      // ever set that variable, so PRODUCTION answered "local-development" —
      // verified live. next.config.ts now bakes the value from public/build.json,
      // which scripts/stamp-build.mjs writes from the real commit immediately
      // before the build. "unstamped" is the only remaining fallback, and it is
      // honest rather than misleading.
      build: process.env.NEXT_PUBLIC_BUILD_SHA ?? "unstamped",
      // A bundle built on top of uncommitted edits is not the commit it names.
      // Publishing that fact is the difference between provenance and decoration.
      build_dirty: process.env.NEXT_PUBLIC_BUILD_DIRTY === "true",
      // Which build profile produced this bundle; a static export and a
      // standalone server behave differently and are worth telling apart.
      target: process.env.NEXT_PUBLIC_DEPLOY_TARGET ?? "standalone",
      backend: process.env.NEXT_PUBLIC_API_BASE_URL ?? "not-configured",
    },
    { headers: { "Cache-Control": "private, no-store" } },
  );
}
