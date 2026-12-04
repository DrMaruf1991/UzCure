import { execFileSync } from "node:child_process";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { act, screen } from "@testing-library/react";
import { FIXTURES, PLAN_LANGUAGES } from "../src/fixtures";
import { UI_LOCALES, UI_MESSAGES } from "../src/i18n";
import { CALL_LABEL, STEP_LABEL, buildProgression, callState, rowState } from "../src/lib/progression";
import { Progression } from "../src/screens/Progression";
import { renderIn } from "./helpers";

// Read the domain's actual exported value. Parentheses or quoted words in Python
// comments must not change which stages the preview assertions can observe.
const engineSteps = resolve(__dirname, "../../../app/features/plan_generation/domain/progress_steps.py");
const python = process.env.PYTHON_EXECUTABLE ?? (process.platform === "win32" ? "python" : "python3");
const PROGRESS_STEPS: string[] = JSON.parse(execFileSync(python, [
  "-c", "import json,runpy,sys; print(json.dumps(runpy.run_path(sys.argv[1])['PROGRESS_STEPS']))", engineSteps,
], { encoding: "utf8", timeout: 10_000 }));

describe("progression follows the engine", () => {
  it("reads the engine vocabulary", () => {
    expect(PROGRESS_STEPS).toContain("assess_patient_context");
    expect(PROGRESS_STEPS.length).toBeGreaterThan(10);
  });

  it("labels every engine step and every label exists in all four locales", () => {
    for (const step of PROGRESS_STEPS) expect(STEP_LABEL[step], step).toBeTruthy();
    for (const key of [...Object.values(STEP_LABEL), ...Object.values(CALL_LABEL)]) {
      for (const locale of UI_LOCALES) expect(UI_MESSAGES[locale][key], `${locale}:${key}`).toBeTruthy();
    }
  });

  for (const language of PLAN_LANGUAGES) {
    it(`${language}: rows are the engine's steps, in the engine's order`, () => {
      const fixture = FIXTURES[language];
      const progression = buildProgression(fixture);
      const shown = progression.rows.flatMap((row) => row.steps);
      // every pipeline step the engine reported, nothing else, same order
      expect(shown.filter((step) => fixture.engine_steps.includes(step))).toEqual(fixture.engine_steps);
      // and the whole sequence is monotonic in the engine's PROGRESS_STEPS order
      const indices = shown.map((step) => PROGRESS_STEPS.indexOf(step));
      expect(indices.every((index) => index >= 0)).toBe(true);
      expect([...indices].sort((a, b) => a - b)).toEqual(indices);
      // starts are on the recorded time base and never go backwards
      const starts = progression.rows.map((row) => row.startMs);
      expect([...starts].sort((a, b) => a - b)).toEqual(starts);
      // the three logical calls, in order, with recorded spans
      expect(progression.calls.map((call) => call.stage)).toEqual([
        "assess_patient_context",
        "author_grounded_rehabilitation_plan",
        "verify_complete_artifact",
      ]);
      for (const call of progression.calls) {
        expect(call.endMs - call.startMs).toBe(call.record?.latency_ms);
      }
    });

    it(`${language}: replay state advances only with recorded time`, () => {
      const progression = buildProgression(FIXTURES[language]);
      const { rows, calls, totalMs } = progression;
      expect(rows.map((row) => rowState(row, 0, totalMs))[0]).toBe("active");
      expect(rows.slice(1).every((row) => rowState(row, 0, totalMs) === "pending")).toBe(true);
      const authoring = calls[1];
      const mid = (authoring.startMs + authoring.endMs) / 2;
      expect(callState(calls[0], mid)).toBe("done");
      expect(callState(authoring, mid)).toBe("active");
      expect(callState(calls[2], mid)).toBe("pending");
      const authorRow = rows.find((row) => row.steps.includes("author_grounded_rehabilitation_plan"))!;
      expect(rowState(authorRow, mid, totalMs)).toBe("active");
      expect(rows.every((row) => rowState(row, totalMs, totalMs) === "done")).toBe(true);
    });
  }

  it("renders no percentage and no estimate; tokens appear only after a call ends", () => {
    const fixture = FIXTURES.en;
    const { container } = renderIn("en", <Progression fixture={fixture} onOpenPlan={() => {}} initialElapsedMs={0} />);
    expect(container.textContent).not.toMatch(/%/);
    expect(container.querySelectorAll('[role="progressbar"]').length).toBe(0);
    expect(screen.queryAllByText("Input tokens").length).toBe(0);
    act(() => {
      screen.getByRole("button", { name: "Skip to end" }).click();
    });
    expect(container.textContent).not.toMatch(/%/);
    expect(screen.getAllByText("Input tokens").length).toBe(3);
    expect(container.querySelector('[data-testid="progression"]')?.getAttribute("data-finished")).toBe("true");
    expect(screen.getByRole("button", { name: "Open the plan for review" }).hasAttribute("disabled")).toBe(false);
  });

  it("shows the replay speed control", () => {
    renderIn("ru", <Progression fixture={FIXTURES.ru} onOpenPlan={() => {}} />);
    const select = screen.getByRole("combobox") as HTMLSelectElement;
    expect([...select.options].map((o) => o.value)).toEqual(["1", "2", "5", "10", "20"]);
  });
});
