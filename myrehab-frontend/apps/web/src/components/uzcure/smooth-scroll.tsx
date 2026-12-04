'use client';

import { useEffect } from 'react';

/**
 * Inertial wheel scrolling for the landing page.
 *
 * A wheel notch adds its distance to a `target`; every frame `current` walks
 * `ease` of the remaining gap and the window is scrolled there. The result is
 * the weight a long marketing page wants, without a library: plain listeners,
 * one requestAnimationFrame loop, no dependency.
 *
 * WHAT IT DELIBERATELY DOES NOT TOUCH.
 *   Touch devices keep native momentum — `(pointer: coarse)` returns early, and
 *   nothing here ever runs on a phone.
 *   A wheel over anything that scrolls on its own (the mobile menu sheet, any
 *   dropdown or inner list) passes straight through, so a nested scroller is
 *   never hijacked by the page behind it.
 *   Ctrl+wheel is pinch-zoom and belongs to the browser.
 *   Keyboard, scrollbar dragging and find-in-page all move the page natively;
 *   the `scroll` listener re-seats `target` and `current` on each of them while
 *   the loop is idle, so the next wheel notch continues from where the reader
 *   actually is instead of snapping back.
 *
 * `prefers-reduced-motion` does NOT disable it. That is a product decision, not
 * an oversight: the brief asks for it always on for desktop.
 *
 * ANCHOR LINKS get a slower ease for 1.4s so a jump across the page reads as
 * travel rather than a cut, and land 72px short of the target because the
 * navbar is fixed over it. (Below 768px the bar is 73px and this component is
 * usually not running anyway — the CSS `scroll-margin-top` in
 * uzcure-redesign.css covers that path.)
 *
 * WITH THE >1440px PAGE ZOOM. `#uz-root` is scaled by `min(vw/1440, 2.67)`, and
 * both `window.scrollY` and `getBoundingClientRect()` already report the scaled
 * geometry, so the maths needs no correction — which is why it is expressed in
 * those two values and nothing else.
 */
const WHEEL_EASE = 0.085;
const ANCHOR_EASE = 0.06;
const ANCHOR_EASE_MS = 1400;
/** Height of the fixed navbar an anchored section must clear. */
const NAVBAR_OFFSET = 72;
/** Below half a pixel the loop has arrived; keeping it alive only burns frames. */
const SETTLED = 0.5;
/** A `deltaMode` of 1 counts lines; this is the line height browsers assume. */
const LINE_HEIGHT = 32;

/** True when the wheel is over something that scrolls on its own. */
function overNestedScroller(node: EventTarget | null): boolean {
  let element = node instanceof Element ? node : null;
  while (element && element !== document.body && element !== document.documentElement) {
    const overflowY = getComputedStyle(element).overflowY;
    if ((overflowY === 'auto' || overflowY === 'scroll') && element.scrollHeight > element.clientHeight) {
      return true;
    }
    element = element.parentElement;
  }
  return false;
}

export function SmoothScroll({ enabled = true }: { enabled?: boolean }) {
  useEffect(() => {
    if (!enabled) return;
    if (window.matchMedia('(pointer: coarse)').matches) return;

    const root = document.documentElement;
    const previousScrollBehavior = root.style.scrollBehavior;
    // CSS smooth scrolling and this loop would each animate the same property.
    root.style.scrollBehavior = 'auto';

    let target = window.scrollY;
    let current = window.scrollY;
    let ease = WHEEL_EASE;
    let frame = 0;
    let running = false;
    let easeReset: ReturnType<typeof setTimeout> | undefined;

    const clamp = (value: number) =>
      Math.min(Math.max(0, root.scrollHeight - window.innerHeight), Math.max(0, value));

    const tick = () => {
      current += (target - current) * ease;
      if (Math.abs(target - current) < SETTLED) {
        current = target;
        window.scrollTo(0, current);
        running = false;
        frame = 0;
        return;
      }
      window.scrollTo(0, current);
      frame = requestAnimationFrame(tick);
    };

    const start = () => {
      if (running) return;
      running = true;
      frame = requestAnimationFrame(tick);
    };

    const onWheel = (event: WheelEvent) => {
      if (event.ctrlKey || event.defaultPrevented) return;
      if (overNestedScroller(event.target)) return;
      event.preventDefault();
      const delta =
        event.deltaMode === 1
          ? event.deltaY * LINE_HEIGHT
          : event.deltaMode === 2
            ? event.deltaY * window.innerHeight
            : event.deltaY;
      target = clamp(target + delta);
      start();
    };

    const onClick = (event: MouseEvent) => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey) return;
      const link = (event.target instanceof Element ? event.target : null)?.closest('a[href^="#"]');
      if (!(link instanceof HTMLAnchorElement)) return;
      const href = link.getAttribute('href');
      if (!href) return;

      let destination = 0;
      if (href !== '#') {
        const section = document.getElementById(decodeURIComponent(href.slice(1)));
        if (!section) return;
        destination = section.getBoundingClientRect().top + window.scrollY - NAVBAR_OFFSET;
      }

      event.preventDefault();
      target = clamp(destination);
      ease = ANCHOR_EASE;
      clearTimeout(easeReset);
      easeReset = setTimeout(() => {
        ease = WHEEL_EASE;
      }, ANCHOR_EASE_MS);
      start();
    };

    // Everything that scrolls the page without going through this loop.
    const onScroll = () => {
      if (running) return;
      current = window.scrollY;
      target = current;
    };

    window.addEventListener('wheel', onWheel, { passive: false });
    document.addEventListener('click', onClick);
    window.addEventListener('scroll', onScroll, { passive: true });

    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(easeReset);
      window.removeEventListener('wheel', onWheel);
      document.removeEventListener('click', onClick);
      window.removeEventListener('scroll', onScroll);
      root.style.scrollBehavior = previousScrollBehavior;
    };
  }, [enabled]);

  return null;
}
