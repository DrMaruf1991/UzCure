/**
 * The desktop acceptance profiles of the FINAL frontend ledger, Section 13
 * (and Section 40, PRES-002) — the ONE list every spec and the Playwright
 * projects read. They are validation viewports, not CSS breakpoints.
 *
 * Before this file the only named desktop projects were `large-desktop`
 * 1440x1000 and `small-laptop` 1024x820 (ledger finding F11): neither is a P0
 * profile, so a green run under those names proved nothing at 1366x768,
 * 1280x800, 1365x768 or 1180x720. Browser zoom and OS scaling are recorded
 * separately from the CSS viewport (LAY-008); `zoom` below is a CSS-viewport
 * equivalent of browser zoom on a 1366x768 screen, never proof of Windows
 * display scaling.
 */
export type ViewportProfile = {
  /** Playwright project name. */
  project: string;
  priority: "P0" | "P1";
  purpose: string;
  width: number;
  height: number;
};

export const DESKTOP_PROFILES: readonly ViewportProfile[] = [
  { project: "p0-office-1440x900", priority: "P0", purpose: "Office desktop", width: 1440, height: 900 },
  { project: "p0-common-1366x768", priority: "P0", purpose: "Common office PC", width: 1366, height: 768 },
  { project: "p0-laptop-1280x800", priority: "P0", purpose: "Laptop", width: 1280, height: 800 },
  { project: "p0-chromebook-1365x768", priority: "P0", purpose: "Chromebook-class viewport (hardware separately verified)", width: 1365, height: 768 },
  { project: "p0-compact-1180x720", priority: "P0", purpose: "Compact laptop", width: 1180, height: 720 },
  { project: "p0-wide-1920x1080", priority: "P0", purpose: "Large office display", width: 1920, height: 1080 },
  { project: "p1-medium-1536x864", priority: "P1", purpose: "Additional desktop profile", width: 1536, height: 864 },
  { project: "p1-medium-1600x900", priority: "P1", purpose: "Additional desktop profile", width: 1600, height: 900 },
  { project: "p1-tablet-web-1024x768", priority: "P1", purpose: "Tablet-width web", width: 1024, height: 768 },
  { project: "p1-narrow-web-768x1024", priority: "P1", purpose: "Narrow responsive web (~768 wide)", width: 768, height: 1024 },
];

/** Browser zoom on a 1366x768 office screen expressed as the CSS viewport Chrome lays out. */
export const ZOOM_PROFILES = [
  { label: "1366x768 at 125% browser zoom", zoom: 1.25, width: 1093, height: 614 },
  { label: "1366x768 at 150% browser zoom", zoom: 1.5, width: 911, height: 512 },
] as const;
