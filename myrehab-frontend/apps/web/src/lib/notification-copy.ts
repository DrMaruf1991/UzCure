/**
 * Notification types the interface words itself, from the locale files.
 *
 * The inbox row carries the server's `type` (notification_type) and its
 * `template_params`. For the types listed here the title and body are read from
 * the locale files in the reader's language, with the server's parameters
 * filled in, so a notice is worded the same in all four languages whichever
 * backend rendered (or failed to render) its template.
 *
 *   generation_daily_budget_reached  RC-5 (v2 engine 1b4c74d): a clinic's
 *     24-hour plan-generation spend reached its daily budget. Sent to the
 *     clinic's administrators; generation is not refused (owner NEVER-FAIL).
 *     Parameter: budget_usd.
 */

type Translate = (key: string, fallback?: string) => string;

const TYPED: Readonly<Record<string, { title: [string, string]; body: [string, string] }>> = {
  generation_daily_budget_reached: {
    title: ["notif.generationDailyBudgetReached.title", "Daily plan-generation budget reached"],
    body: [
      "notif.generationDailyBudgetReached.body",
      "The clinic's plan-generation spend in the last 24 hours has reached its daily budget of {budget_usd} USD. Plans continue to be generated; review the clinic's usage.",
    ],
  },
};

export const LOCALE_WORDED_NOTIFICATION_TYPES: readonly string[] = Object.keys(TYPED);

function fillParams(text: string, params: Record<string, unknown>): string {
  return text.replace(/\{([a-z_]+)\}/g, (whole, name: string) => {
    const value = params[name];
    return typeof value === "string" || typeof value === "number" ? String(value) : whole;
  });
}

/** The title and body the interface states for a typed notice, or null when the type is not locale-worded. */
export function localeWordedNotice(
  item: { type?: unknown; template_key?: unknown; template_params?: unknown },
  t: Translate,
): { title: string; body: string } | null {
  const type = typeof item.type === "string" && item.type ? item.type : typeof item.template_key === "string" ? item.template_key : "";
  const entry = TYPED[type];
  if (!entry) return null;
  const params = item.template_params && typeof item.template_params === "object" ? (item.template_params as Record<string, unknown>) : {};
  return { title: fillParams(t(...entry.title), params), body: fillParams(t(...entry.body), params) };
}
