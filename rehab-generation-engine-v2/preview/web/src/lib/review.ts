// Version / review / approval, on local state only. Nothing here is sent anywhere.
//
//   ai_draft --(any review action)--> in_review --approve--> approved
//                                         |  ^
//                                  reject |  | reopen
//                                         v  |
//                                       rejected
//
// Approval waits until every Doctor Attention item is acknowledged (the engine's approval gates read
// the same records: approval_use_case *_awaiting_doctor). An approved or rejected plan is read-only.

export type ReviewStatus = "ai_draft" | "in_review" | "approved" | "rejected";

export interface HistoryEntry {
  seq: number;
  version: number;
  kind: "generated" | "review_started" | "edit" | "acknowledged" | "unacknowledged" | "approved" | "rejected" | "reopened";
  detail: string;
}

export interface ReviewState {
  status: ReviewStatus;
  version: number;
  acknowledged: string[];
  rejectReason: string;
  history: HistoryEntry[];
}

export type ReviewAction =
  | { type: "edit"; detail: string }
  | { type: "acknowledge"; id: string; value: boolean }
  | { type: "approve"; required: readonly string[] }
  | { type: "reject"; reason: string }
  | { type: "reopen" };

export function initialReview(): ReviewState {
  return {
    status: "ai_draft",
    version: 1,
    acknowledged: [],
    rejectReason: "",
    history: [{ seq: 1, version: 1, kind: "generated", detail: "" }],
  };
}

function log(state: ReviewState, kind: HistoryEntry["kind"], detail: string, version = state.version): HistoryEntry[] {
  return [...state.history, { seq: state.history.length + 1, version, kind, detail }];
}

function started(state: ReviewState): ReviewState {
  return state.status === "ai_draft" ? { ...state, status: "in_review", history: log(state, "review_started", "") } : state;
}

export function canEdit(state: ReviewState): boolean {
  return state.status === "ai_draft" || state.status === "in_review";
}

export function missingAcknowledgements(state: ReviewState, required: readonly string[]): string[] {
  return required.filter((id) => !state.acknowledged.includes(id));
}

export function canApprove(state: ReviewState, required: readonly string[]): boolean {
  return canEdit(state) && missingAcknowledgements(state, required).length === 0;
}

export function reviewReducer(state: ReviewState, action: ReviewAction): ReviewState {
  switch (action.type) {
    case "edit": {
      if (!canEdit(state)) return state;
      const next = started(state);
      const version = next.version + 1;
      return { ...next, version, history: log(next, "edit", action.detail, version) };
    }
    case "acknowledge": {
      if (!canEdit(state)) return state;
      const next = started(state);
      const has = next.acknowledged.includes(action.id);
      if (action.value === has) return next;
      return {
        ...next,
        acknowledged: action.value ? [...next.acknowledged, action.id] : next.acknowledged.filter((id) => id !== action.id),
        history: log(next, action.value ? "acknowledged" : "unacknowledged", action.id),
      };
    }
    case "approve": {
      if (!canApprove(state, action.required)) return state;
      const next = started(state);
      return { ...next, status: "approved", history: log(next, "approved", "") };
    }
    case "reject": {
      if (!canEdit(state) || !action.reason.trim()) return state;
      const next = started(state);
      return { ...next, status: "rejected", rejectReason: action.reason.trim(), history: log(next, "rejected", action.reason.trim()) };
    }
    case "reopen":
      return state.status === "rejected" ? { ...state, status: "in_review", rejectReason: "", history: log(state, "reopened", "") } : state;
    default:
      return state;
  }
}
