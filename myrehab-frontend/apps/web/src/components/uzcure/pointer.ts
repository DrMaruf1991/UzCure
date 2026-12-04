'use client';

import { useEffect } from 'react';

/**
 * One pointer position, shared by everything on the landing page that reacts
 * to the cursor.
 *
 * uzcure-static/js/landing.js keeps `this.mouse` on the single page component
 * and updates it from one `pointermove` listener, and every cursor-reactive
 * piece reads the same pair of numbers. Splitting that across React components
 * must not become one listener each writing its own copy, so the position stays
 * module-level and the hook only reference-counts the listeners. Only the CTA
 * wave canvas subscribes today — the hero's glass card, which leaned toward the
 * cursor, is gone — but the counting is what keeps a second reader cheap.
 *
 * It is a plain mutable object rather than state on purpose: the canvases read
 * it once per animation frame, and turning 60 pointer events a second into 60
 * renders would be the most expensive thing on the page.
 *
 * `-9999` is the source's "cursor is nowhere" value, which puts it far outside
 * every element's bounds so every proximity test reads as "away".
 */
export const pointer = { x: -9999, y: -9999 };

let listeners = 0;

function onMove(event: PointerEvent) {
  pointer.x = event.clientX;
  pointer.y = event.clientY;
}

function onLeave() {
  pointer.x = -9999;
  pointer.y = -9999;
}

/** Track the pointer for as long as at least one component asks for it. */
export function usePointerTracking() {
  useEffect(() => {
    if (listeners === 0) {
      window.addEventListener('pointermove', onMove, { passive: true });
      window.addEventListener('pointerleave', onLeave);
    }
    listeners += 1;
    return () => {
      listeners -= 1;
      if (listeners === 0) {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerleave', onLeave);
        onLeave();
      }
    };
  }, []);
}
