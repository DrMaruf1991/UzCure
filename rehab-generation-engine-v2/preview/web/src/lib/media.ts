// Media state of an exercise, and the doctor's "+ Add video" flow (local state only).

/** The delivered vocabulary (candidate_pipeline._DELIVERED_MEDIA_STATE) -> the review screen's names. */
export const MEDIA_STATE: Readonly<Record<string, MediaState>> = {
  available: "INTERNAL_VIDEO_AVAILABLE",
  not_required: "VIDEO_NOT_REQUIRED",
  unavailable: "USEFUL_VIDEO_UNAVAILABLE",
};

export type MediaState =
  | "INTERNAL_VIDEO_AVAILABLE"
  | "VIDEO_NOT_REQUIRED"
  | "USEFUL_VIDEO_UNAVAILABLE"
  | "DOCTOR_LINKED_VIDEO"
  | "UNKNOWN";

export function mediaStateOf(engineState: unknown, doctorLinked: boolean): MediaState {
  if (doctorLinked) return "DOCTOR_LINKED_VIDEO";
  return MEDIA_STATE[String(engineState ?? "")] ?? "UNKNOWN";
}

/** Hosts a doctor may link a demonstration from. Interface configuration, not clinical content. */
export const VIDEO_HOST_ALLOW_LIST: readonly string[] = [
  "youtube.com",
  "www.youtube.com",
  "m.youtube.com",
  "youtu.be",
  "vimeo.com",
  "player.vimeo.com",
  "uzcure.com",
  "staging.uzcure.com",
];

export type VideoUrlError = "empty" | "not_url" | "not_https" | "host_not_allowed" | "no_video_reference";

export interface VideoUrlCheck {
  ok: boolean;
  errors: VideoUrlError[];
  url?: string;
  host?: string;
  provider?: "youtube" | "vimeo" | "uzcure";
  reference?: string;
}

const YOUTUBE_ID = /^[A-Za-z0-9_-]{11}$/;

export function validateVideoUrl(raw: string): VideoUrlCheck {
  const text = raw.trim();
  if (!text) return { ok: false, errors: ["empty"] };
  let parsed: URL;
  try {
    parsed = new URL(text);
  } catch {
    return { ok: false, errors: ["not_url"] };
  }
  const errors: VideoUrlError[] = [];
  if (parsed.protocol !== "https:") errors.push("not_https");
  const host = parsed.hostname.toLowerCase();
  if (!VIDEO_HOST_ALLOW_LIST.includes(host)) errors.push("host_not_allowed");
  let provider: VideoUrlCheck["provider"];
  let reference: string | undefined;
  if (host === "youtu.be") {
    provider = "youtube";
    reference = parsed.pathname.slice(1).split("/")[0];
  } else if (host.endsWith("youtube.com")) {
    provider = "youtube";
    reference = parsed.searchParams.get("v") ?? (parsed.pathname.match(/^\/(?:embed|shorts)\/([^/]+)/)?.[1] ?? undefined);
  } else if (host.endsWith("vimeo.com")) {
    provider = "vimeo";
    reference = parsed.pathname.match(/\/(\d{5,})(?:\/|$)/)?.[1];
  } else if (host.endsWith("uzcure.com")) {
    provider = "uzcure";
    reference = /\.(mp4|webm|m3u8)$/i.test(parsed.pathname) ? parsed.pathname.split("/").pop() : undefined;
  }
  const referenceOk = provider === "youtube" ? Boolean(reference && YOUTUBE_ID.test(reference)) : Boolean(reference);
  if (!errors.includes("host_not_allowed") && !referenceOk) errors.push("no_video_reference");
  return { ok: errors.length === 0, errors, url: parsed.toString(), host, provider, reference };
}

/** The reachability check needs the network; this preview never calls it, and says so. */
export interface ReachabilityResult {
  checked: false;
  reason: "offline_preview";
}

export function checkReachable(_url: string): ReachabilityResult {
  return { checked: false, reason: "offline_preview" };
}

// ── the flow: enter -> validate -> preview -> doctor confirms -> save ─────────────────────────────

export type AddVideoStep = "closed" | "entering" | "previewing" | "saved";

export interface AddVideoState {
  step: AddVideoStep;
  input: string;
  check: VideoUrlCheck | null;
  reachability: ReachabilityResult | null;
  confirmed: boolean;
  savedUrl: string | null;
}

export type AddVideoAction =
  | { type: "open" }
  | { type: "input"; value: string }
  | { type: "validate" }
  | { type: "confirm"; value: boolean }
  | { type: "save" }
  | { type: "back" }
  | { type: "cancel" }
  | { type: "remove" };

export const ADD_VIDEO_INITIAL: AddVideoState = {
  step: "closed",
  input: "",
  check: null,
  reachability: null,
  confirmed: false,
  savedUrl: null,
};

export function addVideoReducer(state: AddVideoState, action: AddVideoAction): AddVideoState {
  switch (action.type) {
    case "open":
      return { ...state, step: "entering", input: "", check: null, reachability: null, confirmed: false };
    case "input":
      return state.step === "entering" ? { ...state, input: action.value, check: null } : state;
    case "validate": {
      if (state.step !== "entering") return state;
      const check = validateVideoUrl(state.input);
      if (!check.ok) return { ...state, check };
      return { ...state, check, reachability: checkReachable(check.url ?? ""), step: "previewing", confirmed: false };
    }
    case "confirm":
      return state.step === "previewing" ? { ...state, confirmed: action.value } : state;
    case "save":
      if (state.step !== "previewing" || !state.confirmed || !state.check?.ok) return state;
      return { ...state, step: "saved", savedUrl: state.check.url ?? null };
    case "back":
      return state.step === "previewing" ? { ...state, step: "entering", confirmed: false } : state;
    case "cancel":
      return state.savedUrl ? { ...state, step: "saved" } : { ...ADD_VIDEO_INITIAL };
    case "remove":
      return { ...ADD_VIDEO_INITIAL };
    default:
      return state;
  }
}
