/* FE-2 / OM-94: attached documents.
   The server snapshots each attached document's extracted text as its own
   recorded source (patient_context_snapshot.py; worker._candidate_source_texts
   "[source_id=document:N] RECORDED SOURCE"). The composer ALSO appended the
   same text to the case history (doctor-plans-gate.tsx:1527-1533), so every
   document reached the model twice; it sent only the last stored document_id;
   and removing an attachment left its text in the case history, counted
   toward the 900 words and sent. Now every listed document's id is sent once
   and nothing is appended; the text is read in the attachment's own row.
   Run: node scripts/test-attached-documents.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, root, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
const loader = createLoader({ '@/lib/i18n': i18nOverride(state) });
const docs = loader.load('src/lib/attached-documents.ts');
const { AttachmentRow } = loader.load('src/components/uz/composer-attachments.tsx');
const { check, finish } = runner('an attached document is sent once, as its own source');
const composer = fs.readFileSync(path.join(root, 'src/components/doctor-plans-gate.tsx'), 'utf8');
const attachments = fs.readFileSync(path.join(root, 'src/components/uz/composer-attachments.tsx'), 'utf8');

check('every listed, stored document is sent — not only the last one', () => {
  const ids = docs.attachedDocumentIds([
    { state: 'ready', documentId: 5 }, { state: 'failed' }, { state: 'uploading' }, { state: 'ready', documentId: 9 }, { state: 'ready', documentId: 5 },
  ]);
  assert.deepEqual(Array.from(ids), [5, 9]);
});
check('one document keeps the single-id request; more send every id', () => {
  assert.deepEqual({ ...docs.documentFields([5]) }, { document_id: 5 });
  assert.deepEqual(JSON.parse(JSON.stringify(docs.documentFields([5, 9]))), { document_id: 5, document_ids: [5, 9] });
  assert.deepEqual({ ...docs.documentFields([]) }, { document_id: null });
});
check('the composer sends the documents list and appends no document text to the case history', () => {
  assert.match(composer, /\.\.\.documentFields\(documentIds\)/);
  assert.doesNotMatch(composer, /onExtracted/);
  assert.doesNotMatch(composer, /\[\$\{fileName\}\]/);
  assert.doesNotMatch(attachments, /onExtracted/);
  assert.match(attachments, /onDocumentIds/);
});
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  check(`${lang}: the extracted text is read in the attachment's own row`, () => {
    const text = 'Discharge summary: left MCA infarct, walks 20 m with a frame.';
    const html = renderToStaticMarkup(React.createElement('ul', null, React.createElement(AttachmentRow, { item: { key: 'k', kind: 'case', name: 'summary.txt', size: 64, state: 'ready', documentId: 5, chars: text.length, text }, onRemove: () => undefined })));
    assert.match(html, /data-upload-text=""/);
    assert.ok(html.includes(html$(text)));
    assert.ok(html.includes(html$(dictionaries[lang].composerDocumentTextShow)));
  });
  check(`${lang}: the note says a document is its own source and removal removes it`, () => {
    assert.ok(dictionaries[lang].filesSentAsSources);
    assert.equal(dictionaries[lang].filesSelectedPendingUpload, undefined);
  });
}

finish();
