/* THE TOAST LANDMARK IS ANNOUNCED IN THE READER'S LANGUAGE.

   Base UI names the toast viewport region "Notifications" in English unless it
   is given an aria-label; the LIVE reader-language sweep found that English
   label on every page of every role in ru, uz and uz-Cyrl (36c16e0f). Asserts
   that the viewport's aria-label is the corpus key toastRegion, and that every
   language has its own word for it.
   Run: node scripts/test-toast-region-language.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');
const { dictionaries, runner } = require('./support/tsx-harness.cjs');

const { check, finish } = runner('the toast landmark speaks the reader language');
const file = path.join(__dirname, '../src/components/uz/ui/toast.tsx');
const ast = ts.createSourceFile(file, fs.readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const declarations = new Map();
let viewportLabel;
(function visit(node) {
  if (ts.isVariableDeclaration(node) && node.initializer) declarations.set(node.name.getText(ast), node.initializer.getText(ast));
  if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText(ast) === 'Toast.Viewport') {
    const attribute = node.attributes.properties.find((p) => ts.isJsxAttribute(p) && p.name.getText(ast) === 'aria-label');
    viewportLabel = attribute?.initializer?.expression ? attribute.initializer.expression.getText(ast) : null;
  }
  ts.forEachChild(node, visit);
})(ast);

check('the toast viewport is labelled from the corpus key toastRegion', () => {
  assert.ok(viewportLabel, 'Toast.Viewport has no aria-label: Base UI announces it in English');
  const expression = declarations.get(viewportLabel) ?? viewportLabel;
  assert.match(expression, /^t\(\s*["']toastRegion["']/);
});
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: toastRegion is worded${lang === 'en' ? '' : ' in the language itself'}`, () => {
    const value = dictionaries[lang].toastRegion;
    assert.ok(value);
    if (lang !== 'en') assert.notEqual(value, dictionaries.en.toastRegion);
  });
}
finish();
