import { jsonLdText } from '@/lib/json-ld';
import { uzcureCopy } from '@/lib/uzcure-copy';

/**
 * Schema.org data for the public landing page, as one JSON-LD graph.
 *
 * WHY ENGLISH. Structured data has to describe what is on the page, and what a
 * crawler receives is the server-rendered HTML. Locale in this app is client
 * state restored after hydration (lib/i18n), so the server always renders the
 * default language — English. Emitting the Uzbek FAQ here would describe a page
 * Googlebot never sees, which is exactly the mismatch the FAQPage guidelines
 * exist to prevent. If the public default ever moves to Uzbek, this moves with
 * it: both read from the same table.
 *
 * WHY THESE THREE TYPES.
 *   Organization   the entity behind the site: name, mark, the same URL the
 *                  canonical points at. This is what a knowledge panel reads.
 *   WebSite        names the site so a search result can show the site name
 *                  rather than the bare domain.
 *   FAQPage        the landing page carries five genuine questions and answers,
 *                  visible to every reader with no interaction required beyond
 *                  opening the accordion. This is the one rich result this page
 *                  is actually eligible for, and the answers below are the same
 *                  strings the accordion renders — not a summary of them.
 *
 * The whole graph is a build-time constant: no request data touches it, so it
 * is safe in a static export.
 */
const SITE = 'https://uzcure.com';

export function LandingStructuredData() {
  const copy = uzcureCopy.en.landing;

  const graph = {
    '@context': 'https://schema.org',
    '@graph': [
      {
        '@type': 'Organization',
        '@id': `${SITE}/#organization`,
        name: 'UzCure',
        url: SITE,
        logo: {
          '@type': 'ImageObject',
          url: `${SITE}/uzcure/mark.svg`,
          caption: 'UzCure',
        },
        description:
          'UzCure coordinates the rehabilitation process between the patient, the doctor, the caregiver and clinic management.',
        areaServed: [
          { '@type': 'Country', name: 'Uzbekistan' },
          { '@type': 'Place', name: 'CIS' },
        ],
      },
      {
        '@type': 'WebSite',
        '@id': `${SITE}/#website`,
        url: SITE,
        name: 'UzCure',
        publisher: { '@id': `${SITE}/#organization` },
        inLanguage: ['en', 'uz', 'ru', 'uz-Cyrl'],
      },
      {
        '@type': 'FAQPage',
        '@id': `${SITE}/#faq`,
        isPartOf: { '@id': `${SITE}/#website` },
        mainEntity: copy.faq.items.map(([question, answer]) => ({
          '@type': 'Question',
          name: question,
          acceptedAnswer: { '@type': 'Answer', text: answer },
        })),
      },
    ],
  };

  return (
    <script
      type="application/ld+json"
      // Data, not markup: jsonLdText escapes every character that could close
      // the script, whatever the copy table holds.
      dangerouslySetInnerHTML={{ __html: jsonLdText(graph) }}
    />
  );
}
