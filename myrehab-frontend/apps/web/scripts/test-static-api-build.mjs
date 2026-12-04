import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {fileURLToPath} from 'node:url';
const script=fileURLToPath(new URL('./stamp-build.mjs',import.meta.url));
for(const [base,proxy,expected] of [['/api','',1],['/api','1',0],['','1',1],['/other','1',1],['//preview.uzcure.com/api','1',1],['http://preview.uzcure.com/api','1',1],['https://api.uzcure.com/api','',0]]){
 const result=spawnSync(process.execPath,[script],{env:{...process.env,NEXT_DEPLOY_TARGET:'static-export',NEXT_PUBLIC_API_BASE_URL:base,STATIC_SAME_ORIGIN_API_PROXY:proxy},encoding:'utf8'});
 assert.equal(result.status,expected,`${base} explicitProxy=${proxy}: ${result.stderr}`);
 console.log(`PASS static target base=${base||'<missing>'} proxy=${proxy||'<absent>'} exit=${expected}`);
}
