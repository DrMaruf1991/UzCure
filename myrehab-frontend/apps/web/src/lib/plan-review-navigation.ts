/** Document anchors remain stable; the index follows the doctor's tasks. */
export function primaryPlanSection(id: string): string {
  if (["context", "goals", "assessments", "diet"].includes(id)) return "overview";
  if (id === "interactions") return "meds";
  if (id === "references") return "claims";
  /* The rail's Evidence link (f2d8d5d1) targets the reading group that holds
     claims, references and history, not a section. Going there is the demand
     that opens the per-statement evidence, as every other link opens its own
     section (jumpToSection); otherwise it landed on a closed heading. */
  if (id === "plan-evidence-section") return "claims";
  return id;
}

export function primaryPlanSections(ids: readonly string[]): string[] {
  return [...new Set(ids.filter(id => id !== "history").map(primaryPlanSection))];
}

/**
 * WHICH SECTION IS BEING READ, from where each one IS — never from the order
 * the ids are listed in. `tops[i]` is the top edge of section i in the pane's
 * coordinates, or null when it is not rendered (inside a closed disclosure,
 * display:none): such an element keeps a stale box and must not be chosen.
 * The current section is the rendered one whose top passed the reading line
 * most recently (the greatest top at or above `line`); before any has passed
 * it, the one nearest the top of the pane.
 *
 * THE DEFECT THIS REPLACES (LIVE, preview, 2026-10-09): the spy took the LAST
 * id in navigation order whose top was above the line. Navigation lists
 * overview, phases, meds, safety, findings, claims, but the review sections
 * (safety, findings, claims) are rendered ABOVE the prescription. Once they had
 * scrolled past, the highlighted tab and the strip's switcher said "Evidence"
 * while the doctor was reading Phases, and "Safety" while reading Medications.
 */
export function sectionAtReadingLine(tops: ReadonlyArray<number | null>, line: number): number {
  let current = -1;
  let currentTop = Number.NEGATIVE_INFINITY;
  let nearest = -1;
  let nearestTop = Number.POSITIVE_INFINITY;
  tops.forEach((top, index) => {
    if (top === null || !Number.isFinite(top)) return;
    if (top <= line && top >= currentTop) {
      current = index;
      currentTop = top;
    }
    if (top < nearestTop) {
      nearest = index;
      nearestTop = top;
    }
  });
  return current >= 0 ? current : Math.max(nearest, 0);
}

/* NO CLIENT GROUPING OF REVIEW FINDINGS (UI-R1, 2026-10-11). The server
   groups findings into decision_queue tasks (task.finding_ids) and the screen
   draws each task once. `groupReviewFindings` and `uniqueFindingLocations`
   built a second list of the same records with its own grouping, radios and
   count; they are deleted, and scripts/test-plan-review-navigation.mjs
   asserts they do not come back. */
