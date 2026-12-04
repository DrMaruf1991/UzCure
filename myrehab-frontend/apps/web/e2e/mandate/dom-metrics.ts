/** Runs inside the page (page.evaluate). Kept as a plain function, not an
 *  arrow assigned across the evaluate boundary, so Playwright can serialize it. */
export function collectDomMetrics(englishStrings: string[]) {
  const doc = document;
  const docEl = doc.documentElement;

  const horizontalOverflow = docEl.scrollWidth > docEl.clientWidth + 1;

  // Vertical scroll owners: any element (besides the document scroller) whose
  // own box scrolls vertically because its content exceeds it.
  const scrollOwners: string[] = [];
  const all = doc.querySelectorAll<HTMLElement>("body *");
  all.forEach((el) => {
    const style = getComputedStyle(el);
    if ((style.overflowY === "auto" || style.overflowY === "scroll") && el.scrollHeight > el.clientHeight + 2) {
      const label = el.className ? `${el.tagName.toLowerCase()}.${String(el.className).toString().split(" ").slice(0, 2).join(".")}` : el.tagName.toLowerCase();
      scrollOwners.push(label);
    }
  });

  // Sticky/fixed elements overlapping main content.
  const main = doc.querySelector("main");
  const mainRect = main?.getBoundingClientRect();
  const overlaps: string[] = [];
  if (mainRect) {
    doc.querySelectorAll<HTMLElement>("body *").forEach((el) => {
      const style = getComputedStyle(el);
      if (style.position !== "sticky" && style.position !== "fixed") return;
      const rect = el.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      const overlapsMain = rect.top < mainRect.bottom && rect.bottom > mainRect.top && rect.left < mainRect.right && rect.right > mainRect.left;
      // A sticky header/rail intersecting main's box is expected; flag only
      // when it visually covers the first meaningful content (main's own top).
      if (overlapsMain && rect.top <= mainRect.top + 4 && rect.bottom > mainRect.top + 4 && el !== main && main && !el.contains(main) && !main.contains(el)) {
        overlaps.push(el.tagName.toLowerCase() + (el.className ? "." + String(el.className).split(" ")[0] : ""));
      }
    });
  }

  const header = doc.querySelector(".uz-workspace-topbar");
  const headerRect = header?.getBoundingClientRect();
  const headerBottom = headerRect?.bottom ?? null;
  const mainTop = mainRect?.top ?? null;
  const emptyVerticalSpace = headerBottom != null && mainTop != null ? Math.max(0, mainTop - headerBottom) : null;

  // Clipped text: scrollWidth > clientWidth with overflow hidden, on headings/labels/buttons/table cells.
  const clipped: string[] = [];
  doc.querySelectorAll<HTMLElement>("h1,h2,h3,h4,label,button,td,th,.badge,[class*='label']").forEach((el) => {
    const style = getComputedStyle(el);
    if (style.overflow === "hidden" && el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0) {
      clipped.push(`${el.tagName.toLowerCase()}:"${(el.textContent || "").trim().slice(0, 40)}"`);
    }
  });

  // Labels/buttons wrapping beyond 2 lines (approx via line-height).
  const overWrapped: string[] = [];
  doc.querySelectorAll<HTMLElement>("label,button,.badge").forEach((el) => {
    const style = getComputedStyle(el);
    const lineHeight = parseFloat(style.lineHeight) || parseFloat(style.fontSize) * 1.2;
    if (lineHeight > 0 && el.clientHeight > lineHeight * 2.5 && (el.textContent || "").trim().length > 0) {
      overWrapped.push(`${el.tagName.toLowerCase()}:"${(el.textContent || "").trim().slice(0, 40)}"`);
    }
  });

  // Raw i18n keys visible: heuristic camelCase/dotted identifier-looking tokens
  // that match no whitespace and look like keys (e.g. "menuAdminPatients" or "a.b.c").
  const bodyText = doc.body.innerText || "";
  const rawKeyMatches = Array.from(new Set((bodyText.match(/\b[a-zA-Z]+(?:[A-Z][a-z]+){2,}\b|\b[a-z]+(?:\.[a-z]+){2,}\b/g) || [])
    .filter((tok) => /^[a-zA-Z.]+$/.test(tok))));

  // Mixed-language: non-English locale page containing an exact English UI
  // string value from en.json (only multi-word phrases, to avoid noise from
  // shared brand/clinical terms).
  const htmlLang = docEl.getAttribute("lang") || "";
  const englishLeak: string[] = [];
  if (htmlLang && htmlLang !== "en") {
    for (const s of englishStrings) {
      if (s.length >= 6 && s.includes(" ") && bodyText.includes(s)) englishLeak.push(s);
      if (englishLeak.length >= 20) break;
    }
  }

  // Cyrillic in uz (should be Latin) / Latin (non-whitelisted) in uz-Cyrl.
  // Scoped to CHROME text (nav, header, headings, buttons, labels) rather than
  // full body.innerText: patient/clinical records (e.g. a patient's own name,
  // which may legitimately be in Cyrillic script regardless of UI language)
  // otherwise produce false positives. This is a known scoping limitation —
  // it will miss a genuine leak inside a translated sentence in a data card.
  const chromeSelectors = "nav, header, h1, h2, h3, button, label, [role='tab'], .uz-workspace-topbar, aside";
  const chromeText = Array.from(doc.querySelectorAll<HTMLElement>(chromeSelectors)).map((el) => el.textContent || "").join(" ");
  const hasCyrillic = /[Ѐ-ӿ]/.test(chromeText);
  const hasLatinLetters = /[A-Za-z]/.test(chromeText);

  // Heading outline.
  const headings = Array.from(doc.querySelectorAll("h1,h2,h3,h4,h5,h6")).map((h) => Number(h.tagName[1]));
  let skippedLevels = 0;
  for (let i = 1; i < headings.length; i++) if (headings[i] - headings[i - 1] > 1) skippedLevels++;
  const h1Count = headings.filter((l) => l === 1).length;

  // Smallest font size in main.
  let smallestFont = Infinity;
  main?.querySelectorAll<HTMLElement>("*").forEach((el) => {
    if ((el.textContent || "").trim().length === 0) return;
    const size = parseFloat(getComputedStyle(el).fontSize);
    if (size > 0 && size < smallestFont) smallestFont = size;
  });

  return {
    horizontalOverflow,
    scrollOwnerCount: scrollOwners.length,
    scrollOwners: scrollOwners.slice(0, 10),
    stickyOverlapCount: overlaps.length,
    stickyOverlaps: overlaps.slice(0, 10),
    headerBottom,
    mainTop,
    emptyVerticalSpace,
    clippedTextCount: clipped.length,
    clippedText: clipped.slice(0, 15),
    overWrappedCount: overWrapped.length,
    overWrapped: overWrapped.slice(0, 15),
    rawI18nKeyCandidates: rawKeyMatches.slice(0, 20),
    englishLeakCount: englishLeak.length,
    englishLeakSamples: englishLeak.slice(0, 5),
    hasCyrillic,
    hasLatinLetters,
    htmlLang,
    h1Count,
    skippedHeadingLevels: skippedLevels,
    smallestFontPx: Number.isFinite(smallestFont) ? smallestFont : null,
  };
}

export function installClsObserver() {
  (window as unknown as { __mandateCls: number }).__mandateCls = 0;
  try {
    const po = new PerformanceObserver((list) => {
      for (const entry of list.getEntries() as unknown as Array<{ value: number; hadRecentInput: boolean }>) {
        if (!entry.hadRecentInput) (window as unknown as { __mandateCls: number }).__mandateCls += entry.value;
      }
    });
    po.observe({ type: "layout-shift", buffered: true });
  } catch {
    /* layout-shift not supported */
  }
}

export function readCls() {
  return (window as unknown as { __mandateCls?: number }).__mandateCls ?? null;
}
