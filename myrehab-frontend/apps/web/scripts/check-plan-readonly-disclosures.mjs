import assert from 'node:assert/strict';
import fs from 'node:fs';
import ts from 'typescript';
const src=fs.readFileSync(new URL('../src/components/uz/plan-workspace.tsx',import.meta.url),'utf8');
const ast=ts.createSourceFile('plan.tsx',src,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
const lifecycle=ast.statements.find(n=>ts.isFunctionDeclaration(n)&&n.name?.text==='approvalCompleted');
const approvalCompleted=new Function(ts.transpileModule(lifecycle.getText(ast),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText+';return approvalCompleted;')();
for(const status of ['approved','delivered'])assert.equal(approvalCompleted(status),true);
for(const status of ['succeeded','approving','failed','rejected','cancelled','active','paused','completed','unknown',null,undefined])assert.equal(approvalCompleted(status),false);
// Guard against regressing the actual presentation back to edit-only access.
let disclosure;
function walk(n){if(ts.isJsxElement(n)&&n.openingElement.tagName.getText(ast)==='details'&&n.getText(ast).includes('planFittNotApplicableDetails'))disclosure=n;ts.forEachChild(n,walk)}walk(ast);
assert.ok(disclosure,'Applicability disclosure exists');
for(let p=disclosure;p&&!ts.isReturnStatement(p);p=p.parent){if(ts.isConditionalExpression(p))assert.ok(!p.condition.getText(ast).includes('onEditDose'),'Read-only access must not depend on edit permissions');}
assert.ok(disclosure.getText(ast).includes('fittPlaceholder(fitt, f.field, t)'),'Same supplied reason mapping as editor');
assert.ok(src.includes('aiDisclosure.requires_clinician_review === true && !approvedRecord'),'Generation flag cannot override approved lifecycle');
for(const lang of ['en','ru','uz','uz-Cyrl']){const d=JSON.parse(fs.readFileSync(new URL(`../src/locales/${lang}.json`,import.meta.url),'utf8'));for(const k of ['planFittNotApplicableDetails','planApprovedRecord'])assert.ok(d[k]);}
console.log('PASS: approved/delivered lifecycle, unresolved states, independent read-only applicability disclosure and four locale labels');

// Both rendered summaries use the lifecycle-aware projection, while gate counts retain decisionItems.
assert.equal((src.match(/\{displayedDecisionItems\.map/g)||[]).length,2);
assert.ok(src.includes('}) : decisionItems;'),'Draft decision instructions remain unchanged');
assert.ok(src.includes('approval does not establish that this finding was resolved.'));
