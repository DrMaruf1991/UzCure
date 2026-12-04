import assert from 'node:assert/strict';
import fs from 'node:fs';
import ts from 'typescript';
const source=fs.readFileSync(new URL('../src/components/uz/plan-workspace.tsx',import.meta.url),'utf8');
const ast=ts.createSourceFile('plan.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
let checked=0;
function walk(node){
 if(ts.isJsxElement(node)&&node.openingElement.tagName.getText(ast)==='details'){
  checked++;
  for(let parent=node.parent;parent;parent=parent.parent){
   if(!ts.isJsxElement(parent))continue;
   assert.notEqual(parent.openingElement.tagName.getText(ast),'dl','A disclosure cannot be a direct definition-list child; put it after the list or within a definition');
   break;
  }
 }
 ts.forEachChild(node,walk);
}
walk(ast);assert.ok(checked>0);
// The verification record and its detail projections left the plan with the
// "Evidence and safety checks" section (owner decision, 2026-10-01).
assert.ok(!source.includes('verification.selfViolationDetails'),'the retired verification record is drawn again');
console.log(`PASS ${checked} disclosure structures; the retired verification record is not drawn`);
