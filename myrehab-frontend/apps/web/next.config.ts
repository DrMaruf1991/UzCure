import type { NextConfig } from "next";
import { readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { getBuildDirectory } from "./scripts/build-profile.mjs";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
const root = path.dirname(fileURLToPath(import.meta.url));
const isStaticExport = process.env.NEXT_DEPLOY_TARGET === "static-export";

/**
 * Build provenance, read from the stamp instead of an environment variable
 * nobody remembers to set.
 *
 * THE DEFECT THIS CLOSES. `/api/health` reported
 * `build: process.env.NEXT_PUBLIC_BUILD_SHA ?? "local-development"`, and nothing
 * ever set that variable. Production therefore answered
 * `{"build":"local-development"}` — verified live on uzcure.com — so the one
 * endpoint whose job is to say which bundle is serving could not say it. The
 * machinery already existed: `scripts/stamp-build.mjs` computes the real commit
 * and writes `public/build.json`, and it runs immediately before `next build` in
 * the `build` script. The two halves were simply never connected.
 *
 * Reading the stamp here rather than passing an env var on the command line means
 * a deploy cannot silently lose its identity again: any build that produced a
 * stamp exposes it, with no step for a human to forget.
 *
 * `dirty` is carried through deliberately. A bundle built on top of uncommitted
 * edits is NOT the commit it names, and a health endpoint that hides that is
 * worse than one that says "local-development", because it looks authoritative.
 */
function readBuildStamp(): { sha: string; dirty: string } {
  try {
    const stamp = JSON.parse(
      readFileSync(path.join(root, "public", "build.json"), "utf8"),
    ) as { commit?: unknown; dirty?: unknown };
    const commit = typeof stamp.commit === "string" ? stamp.commit : "";
    // Never publish a value that is not a real commit id; "unstamped" is honest.
    if (!/^[0-9a-f]{40}$/.test(commit)) return { sha: "unstamped", dirty: "false" };
    return { sha: commit, dirty: stamp.dirty === true ? "true" : "false" };
  } catch {
    return { sha: "unstamped", dirty: "false" };
  }
}

const buildStamp = readBuildStamp();
const devApiProxy = process.env.DEV_API_PROXY?.replace(/\/$/, "");

const nextConfig: NextConfig = {
  basePath,
  reactProductionProfiling: process.env.UZCURE_REHAB_PROFILE === '1',
  // Root and strangler builds run sequentially in CI. Isolating artifacts by
  // compiled basePath prevents incompatible client-reference manifest reuse.
  distDir: getBuildDirectory(basePath),
  output: isStaticExport ? "export" : "standalone",
  // A static export has no /_next/image server; next/image must emit the file path.
  images: { unoptimized: isStaticExport },
  // Baked at build time so the deployed bundle can state its own identity.
  env: {
    NEXT_PUBLIC_BUILD_SHA: buildStamp.sha,
    // Sentry (v1.1 §F): DSN injected at build time; absent = SDK fully inert.
    NEXT_PUBLIC_SENTRY_DSN: process.env.NEXT_PUBLIC_SENTRY_DSN ?? "",
    NEXT_PUBLIC_BUILD_DIRTY: buildStamp.dirty,
    NEXT_PUBLIC_DEPLOY_TARGET: process.env.NEXT_DEPLOY_TARGET ?? "standalone",
  },
  poweredByHeader: false,
  turbopack: { root },
  // The dev server's on-disk Turbopack cache panicked twice under parallel
  // page loads ("Restore of All for task … failed in another thread") and
  // took the server down; dev keeps the in-memory cache only.
  experimental: { turbopackFileSystemCacheForDev: false },
  // Local dev against a deployed API: proxy /api through this origin so the
  // API's SameSite=Lax session cookies are first-party on localhost.
  ...(devApiProxy && {
    // React's development double-mount runs every effect twice, and against a
    // deployed API each run is a real request: Doctor Today sent 14 reads
    // instead of 7, the browser's six connections to this origin queued the
    // rest, and the queued ones ran out apiFetch's 12s budget before they were
    // even sent. Development against the local stack keeps Strict Mode.
    reactStrictMode: false,
    async rewrites() {
      return { beforeFiles: [], afterFiles: [], fallback: [{ source: "/api/:path*", destination: `${devApiProxy}/:path*` }] };
    },
  }),
  async headers() {
    return [{
      source: "/:path*",
      headers: [
        { key: "Cache-Control", value: "private, no-store" },
        { key: "Strict-Transport-Security", value: "max-age=31536000; includeSubDomains" },
        { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        { key: "X-Content-Type-Options", value: "nosniff" },
        { key: "X-Frame-Options", value: "DENY" },
        { key: "Permissions-Policy", value: "camera=(), geolocation=(), microphone=(), payment=(), usb=()" },
      ],
    }];
  },
};

export default nextConfig;
