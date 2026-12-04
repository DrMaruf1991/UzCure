import { expect, test } from "@playwright/test";
import { chooseOption } from "./support/kit-select";
import { enterWorkspace } from "./support/workspace-entry";
import { FACT_CATEGORY_CODES, namesMedicineTaken, readCaseFact } from "../src/lib/fact-categories";
import type { PlanCondition } from "../src/lib/plan-condition";
import en from "../src/locales/en.json";
import ru from "../src/locales/ru.json";
import uz from "../src/locales/uz.json";
import uzCyrl from "../src/locales/uz-Cyrl.json";

/* REHAB GENERATION, LIVE, IN THE FOUR LANGUAGES, THROUGH THE SCREEN.
 *
 * A doctor on the deployed staging site writes a case in their own language,
 * picks that language for the plan, presses Generate and waits for the review
 * screen: the whole loop on the real engine, in Google Chrome. Each run is
 * checked against what the server stored and against what the review screen
 * states about itself (data-plan-condition), never against a mock.
 *
 * It runs only when pointed at staging (PLAYWRIGHT_BASE_URL=https://staging.
 * uzcure.com); it creates real jobs, so it never runs against production and
 * is skipped in the local gate. */
const base = process.env.PLAYWRIGHT_BASE_URL ?? "";
const api = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").replace(/\/$/, "");
const onStaging = /^https:\/\/staging\.uzcure\.com\/?$/.test(base) && api === "https://api-staging.uzcure.com/api";

/* Case histories of 20-900 words, one per language, written as a doctor
 * writes them: each names a current medication. */
const CASES = [
  {
    ui: "en", plan: "en", copy: en,
    text: "Male, 67, right total hip replacement five weeks ago for osteoarthritis. Walks 150 m with a rollator, pain 4/10 on stairs, hip flexion 90 degrees. Type 2 diabetes on metformin. Lives alone in a second-floor flat. Goal: walk to the shop 400 m away without an aid.",
  },
  {
    ui: "ru", plan: "ru", copy: ru,
    text: "Женщина 58 лет, ишемический инсульт в бассейне левой средней мозговой артерии четыре недели назад. Правосторонний гемипарез, сила в правой руке 3 балла, в ноге 4 балла. Ходит с четырёхопорной тростью 50 метров. Артериальная гипертензия, принимает амлодипин и аспирин. Цель: самостоятельно одеваться и готовить еду дома.",
  },
  {
    ui: "uz", plan: "uz", copy: uz,
    text: "55 yoshli ayol, uch hafta oldin o'ng yelka suyagining proksimal qismi sinishi, konservativ davolangan. Yelkani oldinga ko'tarish 70 daraja, og'riq 6 ball. Gipertoniya, lozartan qabul qiladi. Uy ishlarini o'zi bajaradi, lekin sochini tarashga qiynaladi. Maqsad: olti haftada kiyinish va soch tarashni mustaqil bajarish.",
  },
  {
    ui: "uz-Cyrl", plan: "uz-cyrl", copy: uzCyrl,
    text: "62 ёшли эркак, олти ҳафта олдин чап тизза бўғимини тўлиқ алмаштириш операцияси ўтказилган. Ҳозир тизза букилиши 85 градус, ёзилиши минус 10 градус. Ҳасса билан 200 метр юради, зинадан чиқишда оғриқ 5 балл. Қандли диабет 2 тип, метформин қабул қилади. Мақсад: невараларини кўриш учун учинчи қаватга мустақил чиқиш.",
  },
] as const;

type Fact = {
  category?: string;
  value?: string;
  source_quote?: string;
  presence?: string;
  annotation_authority?: string;
  assessment_annotations?: Record<string, string>;
};
type Job = {
  status?: string;
  output_language?: string;
  created_at?: string;
  completed_at?: string;
  verdict?: string;
  result?: { case_facts?: Fact[] };
};

const VISIT = { en: "Visit", ru: "Визит", uz: "Tashrif", "uz-cyrl": "Ташриф" } as const;
const visitLine = (plan: keyof typeof VISIT) => `${VISIT[plan]} ${new Date().toISOString().slice(0, 16).replace("T", " ")}.`;

for (const [index, run] of CASES.entries()) {
  test(`live generation on staging in ${run.ui}`, async ({ page }) => {
    test.skip(!onStaging, "runs only against staging.uzcure.com with its API");
    test.setTimeout(8 * 60_000);
    const words = run.text.split(/\s+/).filter(Boolean).length;
    expect(words, "the case is inside the product's 20-900 word range").toBeGreaterThanOrEqual(20);

    await page.addInitScript((lang) => localStorage.setItem("uzcure.lang", lang), run.ui);
    await enterWorkspace(page, "doctor", /\/dashboard/);

    /* One patient per language from this doctor's own roster. The server runs
       one generation per patient at a time (C6): a second Generate for the
       same patient joins the running job instead of starting its own, so the
       four languages must never share a patient. */
    const patientId = await page.evaluate(async ({ api, index }) => {
      const response = await fetch(`${api}/doctor-patient/my`, { credentials: "include" });
      const body = (await response.json()) as unknown;
      const rows = (Array.isArray(body) ? body : ((body as { items?: unknown[] }).items ?? [])) as Array<{ patient_id?: number; id?: number }>;
      return rows[index]?.patient_id ?? rows[index]?.id ?? null;
    }, { api, index });
    expect(patientId, `the doctor has a distinct roster patient for run ${index + 1}`).toEqual(expect.any(Number));

    await page.goto(`/dashboard/composer?patient_id=${patientId}`);
    await expect(page.locator("#composer-patient")).not.toHaveValue("", { timeout: 30_000 });
    await chooseOption(page.locator("#composer-language"), run.plan);
    /* STAGING 2026-10-16: an identical case already answered by a plan is reused by
       the server (request_receipts same-input reuse, 200 not 202), so a re-run of
       this spec never generated. A dated visit line makes every run its own input
       without changing the clinical content. */
    await page.locator("#composer-history").fill(`${run.text} ${visitLine(run.plan)}`);
    // The job id is the one the server answered Generate with.
    const created = page.waitForResponse((response) => response.request().method() === "POST" && /\/plans\/jobs$/.test(new URL(response.url()).pathname));
    await page.getByTestId("composer-generate").click();
    const reply = await created;
    expect(reply.status(), "Generate starts a new job (202)").toBe(202);
    const accepted = (await reply.json()) as { job_id?: string; joined?: boolean };
    expect(accepted.joined, "this Generate started its own job, not joined another").not.toBe(true);
    const jobId = accepted.job_id ?? "";
    expect(jobId).toMatch(/^[0-9a-f]{32}$/);
    await page.goto(`/dashboard/composer?job_id=${jobId}`);

    /* Wait on the server's record, then say how the run ended in its own words.
       This spec's own reads are rate limited like the page's (per user, and four
       runs share one demo doctor): a refused read is "not known yet", never a
       finished job, and the reads are spaced so the spec does not starve the
       page it is watching. */
    const read = () =>
      page.evaluate(async ({ api, jobId }) => {
        const response = await fetch(`${api}/plans/jobs/${jobId}`, { credentials: "include" });
        return response.ok ? ((await response.json()) as Job & { error_code?: string | null }) : null;
      }, { api, jobId });
    await expect
      .poll(async () => (await read())?.status ?? "unknown", { timeout: 6 * 60_000, intervals: [10_000] })
      .not.toMatch(/^(unknown|queued|running|waiting_for_capacity|awaiting_restart|resuming)$/);
    let found = await read();
    for (let tries = 1; found === null && tries < 12; tries += 1) {
      await page.waitForTimeout(5_000);
      found = await read();
    }
    if (found === null) throw new Error(`job ${jobId}: its record could not be read for 60 s`);
    const job = found;
    test.info().annotations.push({ type: "job", description: `${jobId} ${job.status} ${job.verdict ?? ""} ${job.error_code ?? ""}` });
    expect(job.status, `job ${jobId} ended ${job.status} ${job.error_code ?? ""}`).toBe("succeeded");

    // The review screen replaces the progress screen when the run settles.
    const workspace = page.getByTestId("plan-workspace");
    await expect(workspace).toBeVisible({ timeout: 60_000 });
    expect(job.output_language).toBe(run.plan);
    // A technical stop stored as a "succeeded" draft must fail this test: read the
    // outcome, not the status. The server's vocabulary is completed_four_language |
    // draft_incomplete | stopped_technical (lib/job-contract.ts); the former "completed"
    // matched nothing, so this test of record could never pass.
    expect((job as { outcome?: string }).outcome, `job ${jobId} outcome`).toBe("completed_four_language");
    /* THE SYSTEM STATES ITS OWN CONDITION; THIS TEST ASSERTS ON IT (owner, 2026-10-16).
       Every locale the server promised must be READY by its own record, and the plan's
       own self-check must pass: on cf20b230 every non-English job reported
       language_inconsistent (persisted body judged as the English master) and "mmol"
       as foreign prose, and nothing asserted on it. */
    const completion = (job as { generation_completion?: { locale_states?: Record<string, string>; required_languages?: string[] } }).generation_completion;
    expect(completion?.locale_states, "the server states each locale").toBeTruthy();
    for (const lang of completion?.required_languages ?? ["en", "ru", "uz", "uz-cyrl"]) {
      expect(completion?.locale_states?.[lang], `locale ${lang} READY by the server's own record`).toBe("READY");
    }
    const selfCheck = (job.result as { __meta?: { self_check?: { ok?: boolean; violations?: unknown[] } } } | undefined)?.__meta?.self_check;
    expect(selfCheck, "the plan carries its self-check").toBeTruthy();
    expect(selfCheck?.ok, `self-check passes: ${JSON.stringify(selfCheck?.violations ?? []).slice(0, 400)}`).toBe(true);
    const seconds = (Date.parse(job.completed_at ?? "") - Date.parse(job.created_at ?? "")) / 1000;
    test.info().annotations.push({ type: "seconds", description: String(seconds) });
    // Owner 2026-10-13: 240 s is the SLO (measured, every miss recorded), 360 s the hard
    // execution guardrail. A complete plan after 240 s is an SLO miss the server must STATE,
    // never a hidden one and never a crash of this test.
    expect(seconds, "the run ends inside the 360 s execution guardrail").toBeLessThanOrEqual(360);
    const timing = (job as { timing?: { slo_objective_seconds?: number; slo_exceeded?: boolean | null;
      four_language_slo_met?: boolean | null; end_to_end_seconds?: number } }).timing;
    expect(timing, "the server states its own timing").toBeTruthy();
    expect(timing?.slo_objective_seconds, "the SLO is 240 s").toBe(240);
    const total = timing?.end_to_end_seconds ?? seconds;
    expect(timing?.slo_exceeded, "slo_exceeded agrees with the measured time").toBe(total > 240);
    expect(timing?.four_language_slo_met, "four_language_slo_met agrees with the measured time").toBe(total <= 240);
    if (total > 240) test.info().annotations.push({ type: "slo_miss", description: `${total.toFixed(1)} s > 240 s (recorded by the server)` });

    const facts = job.result?.case_facts ?? [];
    expect(facts.length).toBeGreaterThan(0);
    const codes = new Set<string>(FACT_CATEGORY_CODES);
    /* Since backend 59eb4abf an extracted fact arrives as a source excerpt
       whose code is the case assessment's unverified reading, under
       assessment_annotations; an accepted record carries its own code. The
       code is read where the engine puts it (lib/fact-categories readCaseFact),
       the same reading the review screen groups by. */
    const readings = facts.map((fact) => readCaseFact(fact));
    expect(readings.map((reading) => reading.code).filter((code) => !codes.has(code)), "every fact is filed under a code").toEqual([]);
    expect(readings.filter((reading) => reading.code === "identifier"), "identifier facts never reach the plan").toEqual([]);

    // Unopened disclosures are explicitly unmeasured. Inspect all sections
    // before asserting complete coverage, as the saved-plan regression does.
    await page.locator('[data-expand-all]').click();
    await expect.poll(async () => (JSON.parse((await workspace.getAttribute("data-plan-condition")) ?? "null") as PlanCondition | null)?.folded ?? ["unstated"]).toEqual([]);
    // The screen states it lost nothing of the stored plan.
    await expect
      .poll(async () => (JSON.parse((await workspace.getAttribute("data-plan-condition")) ?? "null") as PlanCondition | null)?.lost ?? ["unstated"])
      .toEqual([]);

    /* A medicine the case records is stated to the doctor, never denied.
       Asserted positively: an absence check against the new wording would
       pass on a screen that still showed the old denial. */
    /* A negated medicine (presence "negated", the engine's word) is not one the
       patient takes (FE-1). */
    const medicines = facts.filter((fact) => namesMedicineTaken(fact));
    const scheduled = ((job.result as { medication_schedule?: unknown[] } | undefined)?.medication_schedule ?? []).length;
    if (medicines.length && scheduled) {
      // A scheduled plan still lists what the case names, to compare (FE-1).
      const compare = workspace.locator("[data-med-compare]");
      await expect(compare, "the doctor is asked to compare the case's medicines with the schedule").toHaveCount(1);
      for (const fact of medicines) await expect(compare).toContainText((readCaseFact(fact).accepted ? fact.value || fact.source_quote : fact.source_quote) ?? "");
    }
    if (medicines.length && !scheduled) {
      const missing = workspace.locator("[data-med-missing]");
      await expect(missing, "the doctor is told the case names a medicine with no schedule").toHaveCount(1);
      // An accepted record is named by its value; an excerpt by the doctor's own words.
      for (const fact of medicines) await expect(missing).toContainText((readCaseFact(fact).accepted ? fact.value || fact.source_quote : fact.source_quote) ?? "");
      // If the summary line is shown, it speaks of the plan, in the plan-scoped words.
      const note = workspace.locator("[data-plan-zero-note]");
      if (await note.count()) expect([run.copy.planZeroMeds, run.copy.planZeroMedsInteractionsNotChecked]).toContain((await note.innerText()).trim());
    }
  });
}
