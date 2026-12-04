import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
const src=path.resolve(import.meta.dirname,'../src');
const files=['uz/states.tsx','admin-dashboard-gate.tsx','caregiver-today-gate.tsx','operations-route-gate.tsx','role-settings-gate.tsx'];
for(const file of files){const text=fs.readFileSync(path.join(src,'components',file),'utf8');assert(!/Nothing was cached or substituted/.test(text),`${file}: technical error fallback`);}
const banned={en:/stored|stand-in|cached|substitut/i,ru:/Сохранённые|подменные/i,uz:/Saqlangan|oʻrnini bosuvchi/i,'uz-Cyrl':/Кешланган|Сақланган|ўрнини босувчи/i};
for(const lang of Object.keys(banned)){const locale=JSON.parse(fs.readFileSync(path.join(src,'locales',`${lang}.json`),'utf8'));for(const key of ['sharedStateLoadErrorDescription','docPatientsErrorBody']){assert(locale[key]?.trim(),`${lang}:${key} absent`);assert(!banned[lang].test(locale[key]),`${lang}:${key} exposes implementation details`);}assert(locale.sharedStateLoadErrorTitle);assert(locale.sharedStateRetry);}
const states=fs.readFileSync(path.join(src,'components/uz/states.tsx'),'utf8');assert(states.includes('title = "We could not load this information."'));assert(states.includes('onClick={onRetry}'));
console.log('Shared error copy: default/fallbacks and four locales PASS; error title/retry binding retained.');
