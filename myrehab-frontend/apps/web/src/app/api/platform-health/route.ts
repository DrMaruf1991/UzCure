import { NextResponse } from "next/server";

export const dynamic = "force-static";

/**
 * Same contract as /api/health, kept as a stable alias for deployment smoke
 * checks. See the note there: the previous "non-clinical-migration-preview" /
 * "phi: not-connected" payload described a finished migration and publicly
 * contradicted the product served from the same origin.
 */
export function GET() {
  return NextResponse.json(
    {
      status: "ok",
      surface: "web",
      // Kept byte-identical to /api/health's provenance block on purpose: two
      // health surfaces that disagree about which bundle is running are worse
      // than one. See the note there for why "local-development" was wrong.
      build: process.env.NEXT_PUBLIC_BUILD_SHA ?? "unstamped",
      build_dirty: process.env.NEXT_PUBLIC_BUILD_DIRTY === "true",
      target: process.env.NEXT_PUBLIC_DEPLOY_TARGET ?? "standalone",
      backend: process.env.NEXT_PUBLIC_API_BASE_URL ?? "not-configured",
    },
    { headers: { "Cache-Control": "private, no-store" } },
  );
}
