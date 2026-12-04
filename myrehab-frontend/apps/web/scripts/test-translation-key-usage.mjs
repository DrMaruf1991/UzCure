import assert from 'node:assert/strict';
import { test } from 'node:test';
import { translationKeyUsage, missingTranslations } from './lib/translation-key-usage.mjs';

const source = `
const ids: Record<string, string[]> = { overview: ['overview', 'goals'], safety: ['safety', 'assessments'] };
const copy: Readonly<Record<string, readonly [string, string]>> = { first: ['real.first', 'First'], second: ['real.second', 'Second'] };
const record = {key: 'real.data', fallback: 'Data'};
const field = {key: 'value', label: 'Clinical editor field'};
t('real.direct', 'Direct'); ui('real.ui', 'UI');
ctx.t('real.context', 'Context'); ctx.ui('real.contextUI', 'Context UI');
// t('comment.only', 'Not a call')
const prose = "t('string.only', 'Not a call')";
`;
const usage = translationKeyUsage(source, 'synthetic.tsx', { dataRecords: true, tupleRecords: true });
const expected = ['real.context', 'real.contextUI', 'real.data', 'real.direct', 'real.first', 'real.second', 'real.ui'];
const corpora = () => new Map(['en', 'ru', 'uz', 'uz-Cyrl'].map(locale => [locale, Object.fromEntries(expected.map(key => [key, 'Synthetic translated text']))]));

test('fixed key/fallback owners and literal calls are found; ID arrays, fields, comments and prose are excluded', () => {
  assert.deepEqual(usage.map(item => item.key).sort(), expected);
  assert.ok(usage.every(item => item.line > 1));
});
test('valid copy exists in all four corpora', () => assert.deepEqual(missingTranslations(usage, corpora()), []));
for (const locale of ['en', 'ru', 'uz', 'uz-Cyrl']) test(`a real missing copy key fails for ${locale}`, () => {
  const words = corpora();
  delete words.get(locale)['real.first'];
  assert.deepEqual(missingTranslations(usage, words).map(item => ({ key: item.key, locales: item.absentIn })),
    [{ key: 'real.first', locales: [locale] }]);
});
test('a key absent in every corpus still fails', () => {
  const words = corpora();
  for (const locale of words.values()) delete locale['real.data'];
  assert.equal(missingTranslations(usage, words)[0].everywhere, true);
});
test('all fixed tuple entries on one line remain in scope with readonly or satisfies syntax', () => {
  const rows = translationKeyUsage(`const copy: Record<string, [string,string]> = ({one:['a','A'],two:['b','B']} satisfies Record<string,[string,string]>);`, 'inline.ts', { tupleRecords: true });
  assert.deepEqual(rows.map(row => row.key), ['a', 'b']);
});
