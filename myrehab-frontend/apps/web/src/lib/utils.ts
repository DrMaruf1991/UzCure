import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/*
 * tailwind-merge only knows Tailwind's default scale. The workspace's own
 * type roles (text-kpi, text-label-sm, …) and spacing tokens (p-panel,
 * px-gutter, …) are theme values it has never seen, so it read `text-kpi` as a
 * COLOUR and dropped it the moment a real colour followed: measured,
 * cn("text-kpi text-foreground") returned "text-foreground" — every KPI figure
 * that went through cn() silently lost its size. Registering the names puts
 * them in the right groups: text-<role> conflicts only with other font sizes,
 * p-panel only with other padding.
 */
const TYPE_ROLES = [
  "page-title",
  "section",
  "subsection",
  "body-clinical",
  "body-patient",
  "label",
  "meta",
  "th",
  "td",
  "kpi",
  "caption",
  "status",
  "title-h4",
  "title-h5",
  "title-h6",
  "label-lg",
  "label-md",
  "label-sm",
  "label-xs",
  "paragraph-lg",
  "paragraph-md",
  "paragraph-sm",
  "paragraph-xs",
  "subheading-sm",
  "subheading-xs",
];

const SPACING_TOKENS = ["gutter", "section", "panel", "stack"];

const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      text: TYPE_ROLES,
      spacing: SPACING_TOKENS,
    },
  },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
