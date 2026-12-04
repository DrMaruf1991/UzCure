import type { MetadataRoute } from 'next';

// Required by output: export — a static build must know this route is static
// rather than request-dependent, or page-data collection fails outright.
export const dynamic = "force-static";

/**
 * There was previously no robots.txt — /robots.txt returned the SPA 404 page.
 *
 * The per-route `noindex` meta tags are the real enforcement (a crawler must
 * fetch a page to see them, so they also cover anything not listed here). This
 * file states the same policy up front so well-behaved crawlers never request
 * the protected routes at all.
 */
export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: '*',
      allow: '/',
      disallow: ['/dashboard/', '/api/'],
    },
    sitemap: 'https://uzcure.com/sitemap.xml',
    host: 'https://uzcure.com',
  };
}
