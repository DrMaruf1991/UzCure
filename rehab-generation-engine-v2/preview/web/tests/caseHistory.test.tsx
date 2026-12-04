import { describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { App } from "../src/App";
import { FIXTURES, PLAN_LANGUAGES } from "../src/fixtures";
import { CASE_HISTORY_MAX_WORDS, CASE_HISTORY_MIN_WORDS, caseHistoryState, caseHistoryWordCount } from "../src/lib/caseHistory";

const words = (n: number) => Array.from({ length: n }, (_, i) => `w${i}`).join(" ");

describe("the product's 20–900 word rule", () => {
  it("counts like Python str.split()", () => {
    expect(caseHistoryWordCount("")).toBe(0);
    expect(caseHistoryWordCount("  a\tb\nc  ")).toBe(3);
    expect(caseHistoryWordCount("a\u00a0b\u2003c")).toBe(3); // Unicode White_Space
    expect(caseHistoryWordCount("a\u001cb")).toBe(2); // Python treats information separators as space
    expect(caseHistoryWordCount("a\ufeffb")).toBe(1); // FEFF is not whitespace
  });

  it("states the boundaries exactly", () => {
    expect([CASE_HISTORY_MIN_WORDS, CASE_HISTORY_MAX_WORDS]).toEqual([20, 900]);
    expect(caseHistoryState(words(19))).toBe("too_short");
    expect(caseHistoryState(words(20))).toBe("ok");
    expect(caseHistoryState(words(900))).toBe("ok");
    expect(caseHistoryState(words(901))).toBe("too_long");
  });

  it("every recorded case is admissible and its count matches the export", () => {
    for (const language of PLAN_LANGUAGES) {
      const fixture = FIXTURES[language];
      expect(caseHistoryWordCount(fixture.case.text)).toBe(fixture.case.word_count);
      expect(caseHistoryState(fixture.case.text)).toBe("ok");
    }
  });

  it("disables Generate outside the range and shows the count", () => {
    render(<App initial={{ ui: "en", plan: "en", screen: "input", at: 0 }} />);
    const generate = screen.getByRole("button", { name: "Generate plan" });
    const textarea = screen.getByLabelText("Case history (free text)");
    expect((generate as HTMLButtonElement).disabled).toBe(false);
    fireEvent.change(textarea, { target: { value: words(19) } });
    expect(screen.getByTestId("word-count").textContent).toBe("19 words");
    expect((generate as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(textarea, { target: { value: words(20) } });
    expect((generate as HTMLButtonElement).disabled).toBe(false);
    fireEvent.change(textarea, { target: { value: words(901) } });
    expect(screen.getByTestId("word-count").textContent).toBe("901 words");
    expect((generate as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(textarea, { target: { value: words(900) } });
    expect((generate as HTMLButtonElement).disabled).toBe(false);
  });
});
