'use client';

import { useEffect, useRef } from 'react';

/**
 * Fade a landing section in the first time it reaches the viewport.
 *
 * Opacity is the only property that moves — no translate, no scale, no blur.
 * The section's own contents keep the entrance choreography the approved design
 * gave them (the `uzrise` animations in uzcure-static); this is a separate,
 * slower arrival for the section as a whole.
 *
 * It plays once. The observer unobserves on the first intersection, so
 * scrolling back up does not replay it and a reader who scrolls the page twice
 * sees it settle rather than breathe.
 *
 * THE SERVER RENDERS EVERY SECTION VISIBLE, AND THAT IS THE POINT. The hidden
 * state is applied here, after hydration, so a reader with no JavaScript gets
 * the whole page and nobody ever sees a blank document waiting for a bundle.
 *
 * A section that is ALREADY on screen when this runs is left alone entirely —
 * not hidden, not observed. Hiding content the browser has already painted and
 * fading it back is precisely the flash that rendering it visible exists to
 * avoid, and the end state is identical.
 */
const THRESHOLD = 0.08;
const ROOT_MARGIN = '0px 0px -8% 0px';
/** The fraction of the viewport the rootMargin above trims from the bottom. */
const ROOT_BOTTOM = 1 - 0.08;
const REVEAL_TRANSITION = 'opacity 1.1s ease';
/** `will-change` is a promise to the compositor, not a decoration: release it. */
const WILL_CHANGE_RESET_MS = 1200;

export function useFadeIn<T extends HTMLElement>() {
  const ref = useRef<T>(null);

  useEffect(() => {
    const element = ref.current;
    if (!element || typeof IntersectionObserver === 'undefined') return;

    const box = element.getBoundingClientRect();
    const rootBottom = window.innerHeight * ROOT_BOTTOM;
    const visible = Math.max(0, Math.min(box.bottom, rootBottom) - Math.max(box.top, 0));
    if (box.height > 0 && visible / box.height >= THRESHOLD) return;

    element.style.opacity = '0';
    element.style.willChange = 'opacity';

    let release: ReturnType<typeof setTimeout> | undefined;
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          observer.unobserve(entry.target);
          element.style.transition = REVEAL_TRANSITION;
          element.style.opacity = '1';
          release = setTimeout(() => {
            element.style.willChange = 'auto';
          }, WILL_CHANGE_RESET_MS);
        }
      },
      { threshold: THRESHOLD, rootMargin: ROOT_MARGIN },
    );
    observer.observe(element);

    return () => {
      observer.disconnect();
      clearTimeout(release);
      element.style.opacity = '';
      element.style.transition = '';
      element.style.willChange = '';
    };
  }, []);

  return ref;
}
