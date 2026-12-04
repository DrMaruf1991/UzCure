// The only source of clinical content in the preview: the four exported engine fixtures.
import en from "../../fixtures/en.json";
import ru from "../../fixtures/ru.json";
import uz from "../../fixtures/uz.json";
import uzCyrl from "../../fixtures/uz-cyrl.json";

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type JsonObject = { [key: string]: Json };

export const PLAN_LANGUAGES = ["en", "ru", "uz", "uz-cyrl"] as const;
export type PlanLanguage = (typeof PLAN_LANGUAGES)[number];

export interface TimelineEntry {
  seq: number;
  kind: "lifecycle" | "step" | "call_start" | "call_end";
  step?: string;
  stage?: string;
  call_no?: number;
  source?: string;
  at_ms: number;
  duration_ms?: number;
  timing: string;
}

export interface CallRecord {
  call_no: number;
  stage: string;
  attempt_no: number | null;
  outcome: string | null;
  provider: string | null;
  model: string | null;
  routing_tier: string | null;
  reasoning_effort: string | null;
  input_tokens: number | null;
  cached_tokens: number | null;
  output_tokens: number | null;
  reasoning_tokens: number | null;
  latency_ms: number | null;
  estimated_cost_usd: number | null;
}

export interface EvidenceArticle {
  pmid: string;
  title: string | null;
  year: string | null;
  url: string | null;
  source: string | null;
  domain: string | null;
  publication_types: string[] | null;
  is_guideline: boolean | null;
  is_systematic_review: boolean | null;
  is_meta_analysis: boolean | null;
  is_rct: boolean | null;
  retraction_status: string | null;
  cited_by_plan: boolean;
}

export interface Fixture {
  fixture_version: number;
  language: PlanLanguage;
  provenance: JsonObject;
  case: { text: string; source_ids: string[]; word_count: number };
  progression: {
    time_base: string;
    total_ms: number;
    segment_seconds: Record<string, number>;
    pipeline_wall_seconds: number | null;
    timeline: TimelineEntry[];
  };
  engine_steps: string[];
  accounting: {
    physical_calls: number;
    logical_calls: number;
    calls: CallRecord[];
    totals: Record<string, number>;
  };
  replay_fidelity: JsonObject;
  poll: JsonObject & { result: JsonObject; status: string; output_language: string };
  patient_preview: JsonObject;
  evidence_pack: { source: string; cited_pmids: string[]; articles: EvidenceArticle[]; named_without_record: string[] };
}

export const FIXTURES: Record<PlanLanguage, Fixture> = {
  en: en as unknown as Fixture,
  ru: ru as unknown as Fixture,
  uz: uz as unknown as Fixture,
  "uz-cyrl": uzCyrl as unknown as Fixture,
};

export function isPlanLanguage(value: string | null | undefined): value is PlanLanguage {
  return (PLAN_LANGUAGES as readonly string[]).includes(String(value));
}
