import { describe, expect, it } from "vitest";
import { act, fireEvent, screen, within } from "@testing-library/react";
import { FIXTURES } from "../src/fixtures";
import { ADD_VIDEO_INITIAL, addVideoReducer, checkReachable, mediaStateOf, validateVideoUrl } from "../src/lib/media";
import { PlanWorkstation } from "../src/screens/PlanWorkstation";
import { renderIn } from "./helpers";

describe("media state mapping", () => {
  it("maps the engine's delivered vocabulary onto the review screen's states", () => {
    expect(mediaStateOf("available", false)).toBe("INTERNAL_VIDEO_AVAILABLE");
    expect(mediaStateOf("not_required", false)).toBe("VIDEO_NOT_REQUIRED");
    expect(mediaStateOf("unavailable", false)).toBe("USEFUL_VIDEO_UNAVAILABLE");
    expect(mediaStateOf("unavailable", true)).toBe("DOCTOR_LINKED_VIDEO");
    expect(mediaStateOf("something_new", false)).toBe("UNKNOWN");
  });
});

describe("video address validation", () => {
  it("accepts allow-listed hosts with a specific video", () => {
    expect(validateVideoUrl("https://www.youtube.com/watch?v=dQw4w9WgXcQ")).toMatchObject({ ok: true, provider: "youtube", reference: "dQw4w9WgXcQ" });
    expect(validateVideoUrl("https://youtu.be/dQw4w9WgXcQ")).toMatchObject({ ok: true, provider: "youtube" });
    expect(validateVideoUrl("https://vimeo.com/76979871")).toMatchObject({ ok: true, provider: "vimeo", reference: "76979871" });
    expect(validateVideoUrl("https://staging.uzcure.com/media/exercise-videos/a/a.mp4")).toMatchObject({ ok: true, provider: "uzcure" });
  });

  it("names every reason a link is refused", () => {
    expect(validateVideoUrl("  ").errors).toEqual(["empty"]);
    expect(validateVideoUrl("not a link").errors).toEqual(["not_url"]);
    expect(validateVideoUrl("http://www.youtube.com/watch?v=dQw4w9WgXcQ").errors).toEqual(["not_https"]);
    expect(validateVideoUrl("https://example.com/video.mp4").errors).toEqual(["host_not_allowed"]);
    expect(validateVideoUrl("https://www.youtube.com/").errors).toEqual(["no_video_reference"]);
    expect(validateVideoUrl("https://www.youtube.com/watch?v=short").errors).toEqual(["no_video_reference"]);
  });

  it("never checks reachability offline, and says so", () => {
    expect(checkReachable("https://youtu.be/dQw4w9WgXcQ")).toEqual({ checked: false, reason: "offline_preview" });
  });

  it("cannot save before the doctor confirms the association", () => {
    let state = addVideoReducer(ADD_VIDEO_INITIAL, { type: "open" });
    state = addVideoReducer(state, { type: "input", value: "https://youtu.be/dQw4w9WgXcQ" });
    state = addVideoReducer(state, { type: "validate" });
    expect(state.step).toBe("previewing");
    expect(addVideoReducer(state, { type: "save" }).step).toBe("previewing");
    state = addVideoReducer(state, { type: "confirm", value: true });
    state = addVideoReducer(state, { type: "save" });
    expect(state).toMatchObject({ step: "saved", savedUrl: "https://youtu.be/dQw4w9WgXcQ" });
  });
});

describe("+ Add video on the workstation", () => {
  it("paste -> validate -> preview -> confirm -> save, on local state", () => {
    const fixture = FIXTURES.en;
    const { container } = renderIn("en", <PlanWorkstation fixture={fixture} />);
    const exercise = container.querySelector("#exercises article.exercise")!;
    const name = exercise.querySelector("h4")!.textContent!;
    expect(within(exercise as HTMLElement).getByText("Useful video unavailable")).toBeTruthy();
    expect(screen.getByTestId("plan-version").textContent).toBe("v1");

    act(() => within(exercise as HTMLElement).getByRole("button", { name: `Add a video for ${name}` }).click());
    const input = within(exercise as HTMLElement).getByLabelText("Video address (paste a link)");
    fireEvent.change(input, { target: { value: "https://example.com/clip.mp4" } });
    act(() => within(exercise as HTMLElement).getByRole("button", { name: "Validate" }).click());
    expect(within(exercise as HTMLElement).getByText("This host is not on the allow-list.")).toBeTruthy();

    fireEvent.change(input, { target: { value: "https://www.youtube.com/watch?v=dQw4w9WgXcQ" } });
    act(() => within(exercise as HTMLElement).getByRole("button", { name: "Validate" }).click());
    const preview = within(exercise as HTMLElement).getByTestId("video-preview");
    expect(within(preview).getByText("Reachability not checked")).toBeTruthy();
    const save = within(preview).getByRole("button", { name: "Save association" });
    expect(save.hasAttribute("disabled")).toBe(true);
    act(() => within(preview).getByRole("checkbox").click());
    expect(save.hasAttribute("disabled")).toBe(false);
    act(() => save.click());

    const saved = within(exercise as HTMLElement).getByTestId("video-saved");
    expect(saved.textContent).toContain("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
    expect(within(exercise as HTMLElement).getByText("Doctor-linked video (local)")).toBeTruthy();
    expect(screen.getByTestId("plan-version").textContent).toBe("v2");
    // the media ledger shows the doctor's link next to the engine's record
    expect(container.querySelector("#media")!.textContent).toContain("https://www.youtube.com/watch?v=dQw4w9WgXcQ");
  });
});
