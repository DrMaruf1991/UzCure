import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
const root=path.resolve(import.meta.dirname,'../src');
for(const [language,immediate,removal] of [['en','immediately','Removing a file'],['ru','сразу','Удаление файла'],['uz','darhol','Faylni olib tashlash'],['uz-Cyrl','дарҳол','Файлни олиб ташлаш']]){
 const copy=JSON.parse(fs.readFileSync(path.join(root,'locales',language+'.json'),'utf8')).filesSentAsSources;
 assert(copy.includes(immediate),language+': must disclose immediate upload');
 assert(copy.includes(removal),language+': must disclose that removal removes the document');
}
console.log('Four-language immediate upload and document-removal disclosure PASS');
