const assert=require('node:assert/strict');
const { createLoader }=require('./support/tsx-harness.cjs');
const { DOSE_INPUT_BOUNDS, parseDoseInput }=createLoader().load('src/components/uz/plan-review/dose-input.ts');
let count=0;
for(const [field,[min,max]] of Object.entries(DOSE_INPUT_BOUNDS)) {
  for(const value of ['', '   ', null]) { assert.equal(parseDoseInput(field,value),null); count++; }
  for(const value of [String(min), String(max), ` ${max} `]) { assert.equal(parseDoseInput(field,value),Number(value)); count++; }
  for(const value of [String(min-1),String(max+1),'2.5','1e1','0x10','Infinity','NaN','1 2','１２','one']) { assert.equal(parseDoseInput(field,value),undefined,field+':'+value); count++; }
}
console.log(`PASS ${count} numeric boundaries, blank states and pasted-invalid values`);
