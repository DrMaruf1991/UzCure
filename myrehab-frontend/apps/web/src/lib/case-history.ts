/** Match Python str.split(), the deployed admission contract. Unicode White_Space
 * excludes FEFF and includes NEL; Python additionally treats information
 * separators U+001C–001F as whitespace. Do not change the submitted text. */
export function caseHistoryWordCount(value: string): number {
  return value.split(/[\p{White_Space}\u001c-\u001f]+/u).filter(Boolean).length;
}
