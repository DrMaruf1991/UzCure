import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {renderDerivedGateEffects} from './lib/render-derived-workspace-gate.mjs';
const source=readFileSync('src/components/patient-chart-gate.tsx','utf8').replace(/\r\n/g,'\n');
assert.deepEqual(renderDerivedGateEffects(source,'gate'),{matched:true,errors:[]});
for(const [name,mutated] of [
 ['missing ready refusal',source.replace("if (gate !== 'ready') {","if (gate === 'ready') {")],
 ['missing gate dependency',source.replace('[gate, lang, patientId]','[lang, patientId]')],
 ['read before guard',source.replace("if (gate === 'loading') return;","apiFetch('/injected-before-guard'); if (gate === 'loading') return;")],
 ['conditional guard is insufficient',source.replace("if (gate !== 'ready') {\n          if (active) setState(gate);\n          return;\n        }","if (false) { if (gate !== 'ready') { return; } }")],
 ['comment is not a guard',source.replace("if (gate !== 'ready') {","/* gate !== ready */ if (false) {")],
]) assert.ok(renderDerivedGateEffects(mutated,'gate').errors.length,name);
console.log('Render-derived workspace gate: real chart passes; five unsafe mutations fail.');
