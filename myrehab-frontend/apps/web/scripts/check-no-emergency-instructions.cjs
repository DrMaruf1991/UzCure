/* No emergency-call instruction and no static red-flag symptom list in the web
   client (owner decision 2026-10-08, "Remove all"; docs/UNIVERSAL-EVIDENCE-GENERATION.md:
   UzCure hardcodes no red-flag list and no emergency dictionary).

   Scans every locale value (en, ru, uz, uz-Cyrl) and every string in the .ts/.tsx files under src/
   (comments stripped) for:
     - an instruction to call / dial an emergency number, an ambulance or
       emergency services, in the four languages, and tel: links to them;
     - a red-flag symptom list: one string naming two or more acute symptoms, or one
       file / one locale key family naming three or more.
   The allowed state is zero. A factual disclaimer ("Messages are not an emergency
   service", "UzCure is not an emergency service") is not an instruction.
   Run: node scripts/check-no-emergency-instructions.cjs [--self-test] */
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const LOCALES = ['en', 'ru', 'uz', 'uz-Cyrl'];
const APOS = "['ʻ’`]?";
const CALL = new RegExp([
  String.raw`\b(?:call|dial|ring|phone)\b[^.\n]{0,40}(?:(?<!\d)(?:103|112|911|999)(?!\d)|emergency|ambulance)`,
  String.raw`\bambulance\b`,
  String.raw`emergency (?:services|number|dispatch|help)\b`,
  String.raw`tel:(?:103|112|911|999)\b`,
  String.raw`(?:звоните|позвоните|вызовите|вызывайте|звонить|позвонить)[^.\n]{0,40}(?:103|112|скор|экстрен)`,
  String.raw`скор\w*\s+помощ`,
  String.raw`номер\w*\s+экстренн`,
  String.raw`(?:(?<!\d)(?:103|112)(?!\d)|tez\s+yordam)[^.\n]{0,25}(?:qo${APOS}ng${APOS}iroq|chaqir)`,
  String.raw`tez\s+yordam(?!\s+xizmati\s+emas)`,
  String.raw`favqulodda\s+yordam\s+raqam`,
  String.raw`(?:(?<!\d)(?:103|112)(?!\d)|тез\s+ёрдам)[^.\n]{0,25}(?:қўнғироқ|чақир)`,
  String.raw`тез\s+ёрдам(?!\s+хизмати\s+эмас)`,
  String.raw`фавқулодда\s+ёрдам\s+рақам`,
].join('|'), 'iu');
const STANDALONE_103 = /(?<![\d/.\-])103(?![\d/.\-])/u;
const SYMPTOMS = ['chest pain', 'chest pressure', 'fainting', 'shortness of breath', 'trouble breathing',
  'difficulty breathing', 'breathing difficulty', 'slurred speech', 'trouble speaking', 'facial droop',
  'sudden weakness', 'loss of consciousness', 'unresponsive', 'severe headache', 'heavy bleeding', 'seizure'];
const symptomsIn = (text) => SYMPTOMS.filter((s) => text.toLowerCase().includes(s));

function stripComments(source) {
  return source.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '))
    .replace(/(^|[^:"'`\\])\/\/[^\n]*/g, (m, p) => p + ' '.repeat(m.length - p.length));
}

function stringsOf(source) {
  const out = [];
  const re = /(["'`])((?:\\.|(?!\1)[^\\\n])*)\1/g;
  let m;
  while ((m = re.exec(source))) out.push({ text: m[2], line: source.slice(0, m.index).split('\n').length });
  return out;
}

function scanLocale(lang, dict) {
  const hits = [];
  const families = {};
  for (const [key, value] of Object.entries(dict)) {
    if (typeof value !== 'string') continue;
    if (CALL.test(value) || STANDALONE_103.test(value)) hits.push(`locales/${lang}.json ${key}: call instruction: ${value}`);
    const found = symptomsIn(value);
    if (found.length >= 2) hits.push(`locales/${lang}.json ${key}: symptom list ${found.join(', ')}`);
    const family = key.replace(/\d+$/, '').replace(/[A-Z][a-z0-9]*$/, '');
    for (const s of found) (families[family] = families[family] || new Set()).add(s);
  }
  for (const [family, set] of Object.entries(families)) {
    if (set.size >= 3) hits.push(`locales/${lang}.json ${family}*: red-flag symptom list ${[...set].join(', ')}`);
  }
  return hits;
}

function scanSource(rel, source) {
  const hits = [];
  const seen = new Set();
  for (const { text, line } of stringsOf(stripComments(source))) {
    if (CALL.test(text)) hits.push(`${rel}:${line}: call instruction: ${text}`);
    const found = symptomsIn(text);
    if (found.length >= 2) hits.push(`${rel}:${line}: symptom list ${found.join(', ')}`);
    found.forEach((s) => seen.add(s));
  }
  if (seen.size >= 3) hits.push(`${rel}: red-flag symptom list across strings ${[...seen].join(', ')}`);
  return hits;
}

function walk(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) { if (entry.name !== 'locales') walk(full, out); }
    else if (/\.(ts|tsx)$/.test(entry.name) && !/\.test\./.test(entry.name)) out.push(full);
  }
  return out;
}

function scanTree() {
  const hits = [];
  for (const lang of LOCALES) {
    hits.push(...scanLocale(lang, JSON.parse(fs.readFileSync(path.join(root, 'src/locales', `${lang}.json`), 'utf8'))));
  }
  for (const file of walk(path.join(root, 'src'))) {
    hits.push(...scanSource(path.relative(root, file).split(path.sep).join('/'), fs.readFileSync(file, 'utf8')));
  }
  return hits;
}

function selfTest() {
  const red = [
    ['en', { k: 'Call emergency services if this is urgent.' }],
    ['en', { k: 'If you are experiencing a medical emergency, call 103 immediately.' }],
    ['en', { k: 'Emergency dispatch 103' }],
    ['ru', { k: 'Если ситуация срочная, вызовите скорую помощь.' }],
    ['uz', { k: 'Holat shoshilinch boʻlsa, tez yordam chaqiring.' }],
    ['uz-Cyrl', { k: 'Ҳолат шошилинч бўлса, тез ёрдам чақиринг.' }],
    ['en', { k: 'Trouble breathing, or fainting' }],
    ['en', { cgRfEmg1: 'Chest pain or pressure', cgRfEmg2: 'Sudden weakness, or trouble speaking', cgRfEmg4: 'Loss of consciousness' }],
  ];
  const green = [
    ['en', { k: 'Messages are not an emergency service.' }],
    ['uz', { k: 'Xabarlar tez yordam xizmati emas.' }],
    ['uz-Cyrl', { k: 'Хабарлар тез ёрдам хизмати эмас.' }],
    ['en', { k: 'We could not alert your care team.' }],
    ['en', { k: 'Form 112/u — Patronage journal' }],
  ];
  const failures = [];
  for (const [lang, dict] of red) if (!scanLocale(lang, dict).length) failures.push(`not detected: ${JSON.stringify(dict)}`);
  for (const [lang, dict] of green) if (scanLocale(lang, dict).length) failures.push(`false positive: ${JSON.stringify(dict)}`);
  const tsx = 'const a = <a href="tel:103">{t("x", "Call 103")}</a>;\nconst list = ["Chest pain or pressure", "Loss of consciousness", "Heavy bleeding"];\n';
  const srcHits = scanSource('synthetic.tsx', tsx);
  if (srcHits.length < 2) failures.push(`source scan missed: ${JSON.stringify(srcHits)}`);
  if (scanSource('ok.tsx', '/* when to call 103 */\nconst x = "Alerts your care team immediately.";\n').length) failures.push('comment counted');
  return failures;
}

const failures = selfTest();
if (failures.length) {
  console.log(`detector self-test failed:\n  ${failures.join('\n  ')}`);
  process.exit(1);
}
if (process.argv.includes('--self-test')) { console.log('detector self-test passed'); process.exit(0); }
const hits = scanTree();
if (hits.length) {
  console.log(`emergency-call text or static red-flag lists in the web client (${hits.length}):\n  ${hits.join('\n  ')}`);
  process.exit(1);
}
console.log('No emergency-call instruction or static red-flag list in 4 locales and src/**/*.ts(x).');
