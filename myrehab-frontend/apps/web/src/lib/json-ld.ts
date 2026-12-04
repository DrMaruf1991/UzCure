/**
 * The text of a `<script type="application/ld+json">` element.
 *
 * JSON.stringify leaves `<`, `>` and `&` as they are, so a string holding
 * `</script>` would close the element and the rest would parse as markup. Each
 * of those characters is written as a JSON \u escape instead, which a JSON-LD
 * reader decodes to the same value; U+2028 and U+2029 are escaped too, since
 * some script parsers treat them as line breaks. This is the only text the app
 * places inside an element without React escaping it.
 */
export function jsonLdText(data: unknown): string {
  return JSON.stringify(data).replace(/[<>&\u2028\u2029]/g, (ch) => `\\u${ch.charCodeAt(0).toString(16).padStart(4, '0')}`);
}
