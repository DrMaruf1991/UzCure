import type { MetadataRoute } from 'next';

// Required by output: export — a static build must know this route is static
// rather than request-dependent, or page-data collection fails outright.
export const dynamic = "force-static";

/**
 * Only the two genuinely public routes. Dashboard routes are deliberately
 * absent: they require a session, and listing them would advertise the product's
 * internal role taxonomy to anyone reading the sitemap.
 */
/**
 * `lastModified` is the moment this build was produced, not `new Date()` at
 * request time. The route is `force-static`, so the constant below is evaluated
 * once during `next build` and frozen into the emitted XML — which is exactly
 * what the field is supposed to mean. A sitemap that reports "changed just now"
 * on every fetch teaches crawlers to ignore the field entirely.
 */
const lastModified = new Date();

export default function sitemap(): MetadataRoute.Sitemap {
  return [
    { url: 'https://uzcure.com/', lastModified, changeFrequency: 'weekly', priority: 1 },
    { url: 'https://uzcure.com/login', lastModified, changeFrequency: 'monthly', priority: 0.5 },
  ];
}
