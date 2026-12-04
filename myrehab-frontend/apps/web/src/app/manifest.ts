import type { MetadataRoute } from 'next';

/**
 * The PWA manifest, migrated natively from the archived HTML application.
 *
 * WHERE THIS CAME FROM. `archive/legacy-html-reference/public/manifest.webmanifest` (archive since DELETED 2026-08-26; recoverable only from git history)
 * was the only web manifest in the repository, and the archive's `public/icons/`
 * held the only icon set. Neither had a native counterpart: before this file,
 * `apps/web/public/` contained exactly `build.json`, `static-export.config.json`
 * and `uzcure-logo.png`, and production answered 404 for `/manifest.webmanifest`,
 * `/sw.js` and `/offline.html`. Deleting the archive without migrating these
 * would have destroyed the only maskable icons UzCure has.
 *
 * WHY A TYPED ROUTE RATHER THAN A COPIED FILE. `app/manifest.ts` is the Next.js
 * file convention for this (verified against next@16.3.0's own docs at
 * dist/docs/01-app/03-api-reference/03-file-conventions/01-metadata/manifest.md).
 * It is typechecked against `MetadataRoute.Manifest`, so a malformed manifest
 * fails the build instead of failing silently in a browser months later, and it
 * is versioned with the app rather than drifting as a loose static asset — which
 * is precisely how the legacy copy became orphaned.
 *
 * Every field is carried over unchanged from the legacy manifest. The icon paths
 * resolve to `public/icons/*`, whose files are byte-identical copies of the
 * archived originals (md5-verified at migration).
 *
 * NOTE ON ACTIVATION. This makes the manifest and icons exist and be served. It
 * does NOT register a service worker: PWA remains gated behind the backend flags
 * PWA_KILL_SWITCH, PWA_OFFLINE_CACHE_ENABLED, PWA_SERVICE_WORKER_REGISTRATION_ENABLED
 * and PWA_INSTALL_PROMPT_ENABLED, all of which read `false` in production. Turning
 * the PWA on is a separate, deliberate decision; this file only ensures the assets
 * survive and are correct when that decision is made.
 */
/**
 * Required by `output: "export"`. A metadata route is a Route Handler, and the
 * static export refuses to collect one that has not declared itself static:
 *
 *   Error: export const dynamic = "force-static" ... not configured on route
 *   "/manifest.webmanifest" with "output: export"
 *
 * This manifest is a pure constant with no request-time input, so forcing static
 * is exact rather than a workaround. Omitting it fails the SWA build outright —
 * caught here by building the real deployment target, not the local default.
 */
export const dynamic = 'force-static';

export default function manifest(): MetadataRoute.Manifest {
  return {
    id: '/',
    name: 'UzCure — Medical Rehabilitation Platform',
    short_name: 'UzCure',
    description:
      'Coordinated rehabilitation care for doctors, patients, caregivers and nurses.',
    start_url: '/',
    scope: '/',
    display: 'standalone',
    orientation: 'any',
    background_color: '#ffffff',
    theme_color: '#335CFF',
    lang: 'en',
    dir: 'ltr',
    categories: ['medical', 'health', 'productivity'],
    // Regenerated from public/uzcure/logo.svg by
    // scripts/build-uzcure-icons.mjs, so the home-screen icon is the same mark
    // as the browser tab and the product header. The `any` pair is transparent
    // — the platform draws its own ground; the `maskable` pair carries a white
    // ground and keeps the mark inside the central 80% safe circle, because a
    // maskable icon may be cropped to any shape. theme_color follows the
    // redesign's primary.
    icons: [
      { src: '/uzcure/mark.svg', sizes: 'any', type: 'image/svg+xml', purpose: 'any' },
      { src: '/icons/icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
      { src: '/icons/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
      {
        src: '/icons/icon-maskable-192.png',
        sizes: '192x192',
        type: 'image/png',
        purpose: 'maskable',
      },
      {
        src: '/icons/icon-maskable-512.png',
        sizes: '512x512',
        type: 'image/png',
        purpose: 'maskable',
      },
    ],
  };
}
