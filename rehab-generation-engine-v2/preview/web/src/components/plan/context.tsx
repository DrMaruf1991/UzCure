import { createContext, useContext } from "react";
import type { Fixture, Json, JsonObject } from "../../fixtures";
import type { ReviewAction, ReviewState } from "../../lib/review";

export type Mark = "added" | "edited";
export const MARK_KEY = "__preview_mark";

export interface PlanEdit {
  fixture: Fixture;
  plan: JsonObject;
  editable: boolean;
  review: ReviewState;
  dispatchReview: (action: ReviewAction) => void;
  /** Replace the value at `path` (an item is marked edited). */
  update: (path: string, value: Json, detail: string) => void;
  remove: (path: string, detail: string) => void;
  append: (arrayPath: string, item: Json, detail: string) => void;
  videos: Record<string, string>;
  setVideo: (exercisePath: string, url: string | null) => void;
}

export const PlanEditContext = createContext<PlanEdit | null>(null);

export function usePlan(): PlanEdit {
  const value = useContext(PlanEditContext);
  if (!value) throw new Error("PlanEditContext missing");
  return value;
}

export function markOf(item: Json | undefined): Mark | null {
  if (item && typeof item === "object" && !Array.isArray(item)) {
    const mark = (item as JsonObject)[MARK_KEY];
    return mark === "added" || mark === "edited" ? mark : null;
  }
  return null;
}

export function asObject(value: Json | undefined): JsonObject {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as JsonObject) : {};
}

export function asArray(value: Json | undefined): Json[] {
  return Array.isArray(value) ? value : [];
}

export function asText(value: Json | undefined): string {
  return typeof value === "string" ? value : value === null || value === undefined ? "" : String(value);
}
