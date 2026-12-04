import { describe, expect, it } from "vitest";
import { act, fireEvent, screen, within } from "@testing-library/react";
import { FIXTURES } from "../src/fixtures";
import { attentionItems } from "../src/lib/attention";
import { canApprove, initialReview, reviewReducer } from "../src/lib/review";
import { PlanWorkstation } from "../src/screens/PlanWorkstation";
import { renderIn } from "./helpers";

describe("version / review / approval state machine", () => {
  it("approval waits for every attention item", () => {
    const required = ["a", "b"];
    let state = initialReview();
    expect(canApprove(state, required)).toBe(false);
    state = reviewReducer(state, { type: "approve", required });
    expect(state.status).toBe("ai_draft");
    state = reviewReducer(state, { type: "acknowledge", id: "a", value: true });
    expect(state.status).toBe("in_review");
    state = reviewReducer(state, { type: "approve", required });
    expect(state.status).toBe("in_review");
    state = reviewReducer(state, { type: "acknowledge", id: "b", value: true });
    state = reviewReducer(state, { type: "approve", required });
    expect(state.status).toBe("approved");
    // read-only once approved
    expect(reviewReducer(state, { type: "edit", detail: "x" })).toBe(state);
  });

  it("edits bump the version; rejection needs a reason; reopen returns to review", () => {
    let state = reviewReducer(initialReview(), { type: "edit", detail: "edited goal 1" });
    expect(state.version).toBe(2);
    expect(reviewReducer(state, { type: "reject", reason: "  " }).status).toBe("in_review");
    state = reviewReducer(state, { type: "reject", reason: "dose unclear" });
    expect(state).toMatchObject({ status: "rejected", rejectReason: "dose unclear" });
    state = reviewReducer(state, { type: "reopen" });
    expect(state.status).toBe("in_review");
  });
});

describe("Add / Edit / Delete on the workstation (local state)", () => {
  it("adds, edits and deletes a goal, versioning each change", () => {
    const fixture = FIXTURES.en;
    const { container } = renderIn("en", <PlanWorkstation fixture={fixture} />);
    const goals = container.querySelector("#goals") as HTMLElement;
    const before = goals.querySelectorAll(".items > li").length;

    act(() => within(goals).getByRole("button", { name: "+ Add goal" }).click());
    const textField = within(goals).getByLabelText("Text");
    expect((textField as HTMLTextAreaElement).value).toBe(""); // never pre-filled with clinical content
    fireEvent.change(textField, { target: { value: "Doctor goal" } });
    act(() => within(goals).getByRole("button", { name: "Save" }).click());
    expect(goals.querySelectorAll(".items > li").length).toBe(before + 1);
    expect(within(goals).getByText("Added by doctor")).toBeTruthy();
    expect(screen.getByTestId("plan-version").textContent).toBe("v2");

    act(() => within(goals).getByRole("button", { name: "Edit goal 1" }).click());
    const edit = within(goals).getByLabelText("Text");
    fireEvent.change(edit, { target: { value: "Edited first goal" } });
    act(() => within(goals).getByRole("button", { name: "Save" }).click());
    expect(within(goals).getByText("Edited first goal")).toBeTruthy();
    expect(within(goals).getByText("Edited by doctor")).toBeTruthy();

    act(() => within(goals).getByRole("button", { name: "Delete goal 1" }).click());
    act(() => within(goals).getByRole("button", { name: "Delete" }).click());
    expect(within(goals).queryByText("Edited first goal")).toBeNull();
    expect(screen.getByTestId("plan-version").textContent).toBe("v4");
  });

  it("approve is blocked until every attention item is reviewed, then the plan is read-only", () => {
    const fixture = FIXTURES.uz;
    const { container } = renderIn("en", <PlanWorkstation fixture={fixture} />);
    const required = attentionItems(fixture.poll.result).length;
    expect(required).toBeGreaterThan(0);
    const approve = screen.getByRole("button", { name: "Approve plan" });
    expect(approve.hasAttribute("disabled")).toBe(true);
    const boxes = [...container.querySelectorAll("#attention .ack input")] as HTMLInputElement[];
    expect(boxes.length).toBe(required);
    for (const box of boxes) act(() => box.click());
    expect(approve.hasAttribute("disabled")).toBe(false);
    act(() => approve.click());
    expect(container.querySelector("[data-review-status]")!.getAttribute("data-review-status")).toBe("approved");
    expect(within(container.querySelector("#goals") as HTMLElement).queryByRole("button", { name: "+ Add goal" })).toBeNull();
  });
});
