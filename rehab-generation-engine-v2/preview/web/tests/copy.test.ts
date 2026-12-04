import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";
import { FIXTURES, PLAN_LANGUAGES, type Json } from "../src/fixtures";
import { FRONTEND, UI_LOCALES, UI_MESSAGES } from "../src/i18n";

const SRC = resolve(__dirname, "../src");
const files = (dir: string): string[] =>
  readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });
const sources = files(SRC).filter((path) => /\.(tsx?|css)$/.test(path));
const tsx = sources.filter((path) => path.endsWith(".tsx"));

describe("four-language interface copy", () => {
  it("all four UI locales carry exactly the same keys, none empty", () => {
    const keys = Object.keys(UI_MESSAGES.en).sort();
    for (const locale of UI_LOCALES) {
      expect(Object.keys(UI_MESSAGES[locale]).sort(), locale).toEqual(keys);
      for (const key of keys) expect(UI_MESSAGES[locale][key].trim(), `${locale}:${key}`).not.toBe("");
    }
  });

  it("every literal key the components ask for exists", () => {
    const used = new Set<string>();
    for (const path of sources) {
      for (const match of readFileSync(path, "utf8").matchAll(/\bt\(\s*"([^"]+)"/g)) used.add(match[1]);
    }
    const missing = [...used].filter((key) => !(key in UI_MESSAGES.en) && !(key in FRONTEND.messages.en));
    expect(missing).toEqual([]);
  });

  it("dynamic key families are complete", () => {
    const families: Record<string, string[]> = {
      "language.plan.": [...PLAN_LANGUAGES],
      "language.ui.": [...UI_LOCALES],
      "media.state.": ["INTERNAL_VIDEO_AVAILABLE", "VIDEO_NOT_REQUIRED", "USEFUL_VIDEO_UNAVAILABLE", "DOCTOR_LINKED_VIDEO", "UNKNOWN"],
      "video.error.": ["empty", "not_url", "not_https", "host_not_allowed", "no_video_reference"],
      "review.state.": ["ai_draft", "in_review", "approved", "rejected"],
      "review.event.": ["generated", "review_started", "edit", "acknowledged", "unacknowledged", "approved", "rejected", "reopened"],
      "progress.state.": ["pending", "active", "done"],
      "progress.callState.": ["pending", "active", "done"],
      "diet.": ["tailored_for", "recommended_foods", "foods_to_avoid", "supplements", "additional_recommendations"],
      "screen.": ["input", "progress", "plan", "input.title", "progress.title", "plan.title"],
    };
    for (const [prefix, names] of Object.entries(families)) {
      for (const name of names) expect(UI_MESSAGES.en[`${prefix}${name}`], `${prefix}${name}`).toBeTruthy();
    }
    // every finding code and fact category in the fixtures has the product's own headline in all four
    for (const language of PLAN_LANGUAGES) {
      const result = FIXTURES[language].poll.result;
      for (const finding of result.findings as Array<Record<string, string>>) {
        for (const locale of UI_LOCALES) expect(FRONTEND.messages[locale][finding.message_key], `${locale}:${finding.message_key}`).toBeTruthy();
      }
    }
    for (const [key] of Object.values(FRONTEND.factCategory)) {
      for (const locale of UI_LOCALES) expect(FRONTEND.messages[locale][key], `${locale}:${key}`).toBeTruthy();
    }
  });

  it("Uzbek Latin uses the real letters oʻ gʻ and the tutuq belgisi, never ASCII apostrophes", () => {
    for (const [key, text] of Object.entries(UI_MESSAGES.uz)) {
      expect(text, key).not.toMatch(/['‘’`]/);
    }
  });

  it("Uzbek Cyrillic carries no Latin words except product names and codes", () => {
    const allowed = /\b(UzCure|IPS|PMID|PubMed|API|v2|YouTube|Vimeo|https|English|Oʻzbekcha)\b/g;
    for (const [key, text] of Object.entries(UI_MESSAGES["uz-Cyrl"])) {
      const stripped = text.replace(allowed, "").replace(/\{[a-z]+\}/gi, "");
      expect(stripped, key).not.toMatch(/[A-Za-z]/);
    }
  });
});

describe("no hardcoded copy or clinical content in components", () => {
  it("JSX carries no literal words; attributes shown to people are translated", () => {
    const offenders: string[] = [];
    for (const path of tsx) {
      const file = ts.createSourceFile(path, readFileSync(path, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
      const visit = (node: ts.Node) => {
        if (ts.isJsxText(node) && /[A-Za-zА-Яа-яЎўҚқҒғҲҳ]/.test(node.text)) offenders.push(`${path}: ${node.text.trim()}`);
        if (ts.isJsxAttribute(node) && node.initializer && ts.isStringLiteral(node.initializer)) {
          const name = node.name.getText(file);
          if (["aria-label", "title", "placeholder", "alt"].includes(name) && /[A-Za-z]/.test(node.initializer.text)) offenders.push(`${path}: ${name}`);
        }
        ts.forEachChild(node, visit);
      };
      visit(file);
    }
    expect(offenders).toEqual([]);
  });

  it("no clinical text from any fixture appears in the source", () => {
    const strings = new Set<string>();
    const walk = (value: Json) => {
      if (typeof value === "string" && value.length >= 16 && /\s/.test(value)) strings.add(value);
      else if (Array.isArray(value)) value.forEach(walk);
      else if (value && typeof value === "object") Object.values(value).forEach(walk);
    };
    for (const language of PLAN_LANGUAGES) {
      walk(FIXTURES[language].poll.result);
      walk(FIXTURES[language].case.text);
      walk(FIXTURES[language].patient_preview);
    }
    const corpus = sources.map((path) => readFileSync(path, "utf8")).join("\n");
    const leaked = [...strings].filter((value) => corpus.includes(value));
    expect(strings.size).toBeGreaterThan(200);
    expect(leaked).toEqual([]);
  });
});
