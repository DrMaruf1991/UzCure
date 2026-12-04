'use client';

import { useEffect } from 'react';

/**
 * The `>1440px` page zoom.
 *
 * `fitScreen()` in uzcure-static/js/landing.js scales the whole landing page by
 * `min(vw / 1440, 2.67)` once the viewport is wider than 1440 px, so an FHD, 2K
 * or 4K display gets the 1440-wide composition filling the screen rather than
 * the same 1120 px column stranded in the middle of it. At or below 1440 px the
 * property is removed entirely, not set to 1, so the page is laid out normally.
 *
 * `zoom` rather than `transform: scale()` on purpose: zoom re-lays-out at the
 * new size, so the page keeps flowing, scrolling and hit-testing correctly.
 * It is set through `setProperty` because the typed CSSOM surface for `zoom`
 * is not uniform across the TypeScript DOM lib versions this repo builds with.
 */
export function PageZoom({ targetId }: { targetId: string }) {
  useEffect(() => {
    const el = document.getElementById(targetId);
    if (!el) return;

    const fit = () => {
      const vw = window.innerWidth;
      const z = vw <= 1440 ? 1 : Math.min(vw / 1440, 2.67);
      if (z === 1) el.style.removeProperty('zoom');
      else el.style.setProperty('zoom', z.toFixed(4));
    };

    fit();
    window.addEventListener('resize', fit);
    return () => {
      window.removeEventListener('resize', fit);
      el.style.removeProperty('zoom');
    };
  }, [targetId]);

  return null;
}
