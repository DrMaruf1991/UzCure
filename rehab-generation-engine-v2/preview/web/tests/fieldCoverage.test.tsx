import { describe, expect, it } from "vitest";
import { FIXTURES, PLAN_LANGUAGES } from "../src/fixtures";
import { otherLeaves } from "../src/lib/coverage";
import { leafPaths } from "../src/lib/fields";
import { PlanWorkstation } from "../src/screens/PlanWorkstation";
import { renderIn } from "./helpers";

const UI = { en: "en", ru: "ru", uz: "uz", "uz-cyrl": "uz-Cyrl" } as const;

describe("zero silent field loss", () => {
  for (const language of PLAN_LANGUAGES) {
    it(`${language}: every leaf of poll.result is rendered with its path`, () => {
      const fixture = FIXTURES[language];
      const { container } = renderIn(UI[language], <PlanWorkstation fixture={fixture} />);
      const rendered = new Map<string, Element[]>();
      for (const element of container.querySelectorAll("[data-fp]")) {
        const path = element.getAttribute("data-fp")!;
        rendered.set(path, [...(rendered.get(path) ?? []), element]);
      }
      const leaves = leafPaths(fixture.poll.result);
      expect(leaves.length).toBeGreaterThan(300);
      const missing: string[] = [];
      const wrongText: string[] = [];
      for (const leaf of leaves) {
        const elements = rendered.get(leaf.path);
        if (!elements) {
          missing.push(leaf.path);
          continue;
        }
        if ((typeof leaf.value === "string" && leaf.value !== "") || typeof leaf.value === "number") {
          if (!elements.some((element) => element.textContent?.includes(String(leaf.value)))) wrongText.push(leaf.path);
        }
      }
      expect(missing, `not rendered: ${missing.slice(0, 20).join(", ")}`).toEqual([]);
      expect(wrongText, `rendered without its value: ${wrongText.slice(0, 20).join(", ")}`).toEqual([]);
      // nothing rendered that is not in the result (a typo in a path would hide a real field)
      const known = new Set(leaves.map((leaf) => leaf.path));
      const stray = [...rendered.keys()].filter((path) => !path.startsWith("@poll") && !known.has(path));
      expect(stray).toEqual([]);
    });

    it(`${language}: the "other recorded fields" panel lists exactly the unclaimed leaves`, () => {
      const fixture = FIXTURES[language];
      const { container } = renderIn(UI[language], <PlanWorkstation fixture={fixture} />);
      const panel = container.querySelector("#other")!;
      const listed = [...panel.querySelectorAll("[data-fp]")].map((element) => element.getAttribute("data-fp"));
      expect(listed).toEqual(otherLeaves(fixture.poll.result).map((leaf) => leaf.path));
    });
  }

  it("identifier facts are never present (engine rule) and would never be rendered", () => {
    for (const language of PLAN_LANGUAGES) {
      const facts = FIXTURES[language].poll.result.case_facts as Array<Record<string, unknown>>;
      for (const fact of facts) {
        const annotations = (fact.assessment_annotations ?? {}) as Record<string, unknown>;
        expect([fact.category, annotations.category]).not.toContain("identifier");
      }
    }
  });
});
