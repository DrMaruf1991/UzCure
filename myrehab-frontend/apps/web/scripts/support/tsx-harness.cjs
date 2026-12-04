/* Load the app's real TypeScript/TSX modules in Node, without a build: each
   file is transpiled by the repository's own TypeScript and evaluated with a
   require that resolves `@/…` to src/. A test names the few modules it
   replaces (the language hook, the router); everything else is the real code.
   Used by the scripts/test-*.cjs checks; no network, no browser. */
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');

const root = path.resolve(__dirname, '..', '..');
const dictionaries = Object.fromEntries(
  ['en', 'ru', 'uz', 'uz-Cyrl'].map((lang) => [lang, JSON.parse(fs.readFileSync(path.join(root, 'src/locales', `${lang}.json`), 'utf8'))]),
);

/** `overrides[name]` is an object, or a function given the real module that returns one. */
function createLoader(overrides = {}, globals = {}) {
  const cache = new Map();
  const resolve = (name, from) => {
    const base = name.startsWith('@/') ? path.join(root, 'src', name.slice(2)) : path.resolve(path.dirname(from), name);
    for (const candidate of [base, `${base}.ts`, `${base}.tsx`, path.join(base, 'index.ts'), path.join(base, 'index.tsx')]) {
      if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
    }
    throw new Error(`cannot resolve ${name} from ${from}`);
  };
  function load(file) {
    if (cache.has(file)) return cache.get(file);
    const moduleRecord = { exports: {} };
    cache.set(file, moduleRecord.exports);
    if (file.endsWith('.json')) {
      moduleRecord.exports = JSON.parse(fs.readFileSync(file, 'utf8'));
      cache.set(file, moduleRecord.exports);
      return moduleRecord.exports;
    }
    const source = fs.readFileSync(file, 'utf8');
    const code = ts.transpileModule(source, {
      compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022, esModuleInterop: true, resolveJsonModule: true },
      fileName: file,
    }).outputText;
    const localRequire = (name) => {
      const local = name.startsWith('@/') || name.startsWith('.');
      const key = local ? name : name;
      if (Object.prototype.hasOwnProperty.call(overrides, key)) {
        const override = overrides[key];
        if (typeof override !== 'function') return override;
        const real = local ? load(resolve(name, file)) : require(name);
        return override(real);
      }
      if (local) return load(resolve(name, file));
      return require(name);
    };
    const context = vm.createContext({ console, process, setTimeout, clearTimeout, setInterval, clearInterval, URL, URLSearchParams, TextEncoder, TextDecoder, AbortController, AbortSignal, structuredClone, queueMicrotask, Intl, Date, Math, JSON, Promise, Symbol, Map, Set, WeakMap, WeakSet, Array, Object, String, Number, Boolean, RegExp, Error, TypeError, RangeError, Reflect, Proxy, ...globals });
    vm.runInContext(`(function(require,module,exports){${code}\n})`, context, { filename: file })(localRequire, moduleRecord, moduleRecord.exports);
    cache.set(file, moduleRecord.exports);
    return moduleRecord.exports;
  }
  return { load: (relative) => load(path.join(root, relative)), root };
}

/** The real i18n module with a fixed language and the real locale files. */
function i18nOverride(state) {
  return (real) => ({
    ...real,
    useLanguage: () => ({
      lang: state.lang,
      t: (key, fallback) => dictionaries[state.lang][key] ?? fallback ?? key,
      setLang: () => undefined,
    }),
  });
}

/** React escapes text in static markup: compare a locale string the way React writes it. */
const html$ = (value) => value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#x27;');

function runner(title) {
  const results = [];
  return {
    check(name, fn) {
      try { fn(); results.push({ name, passed: true }); }
      catch (error) { results.push({ name, passed: false, error: String(error && error.stack || error).split('\n').slice(0, 4).join(' | ') }); }
    },
    async checkAsync(name, fn) {
      try { await fn(); results.push({ name, passed: true }); }
      catch (error) { results.push({ name, passed: false, error: String(error && error.stack || error).split('\n').slice(0, 4).join(' | ') }); }
    },
    finish() {
      const failed = results.filter((row) => !row.passed);
      for (const row of results) console.log(`${row.passed ? 'PASS' : 'FAIL'}  ${row.name}${row.passed ? '' : `\n      ${row.error}`}`);
      console.log(`${title}: ${results.length - failed.length} passed, ${failed.length} failed`);
      if (failed.length) process.exitCode = 1;
    },
  };
}

module.exports = { createLoader, i18nOverride, dictionaries, html$, runner, root };
