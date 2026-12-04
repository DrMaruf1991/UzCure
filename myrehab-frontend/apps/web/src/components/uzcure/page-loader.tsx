'use client';

import { useCallback, useEffect, useRef, useState, type CSSProperties } from 'react';

/**
 * The full-screen UzCure page loader — a port of uzcure-static/js/loader.js.
 *
 * A blurred backdrop over the page, the word "Yuklanmoqda" with three blinking
 * dots, and an ECG trace that runs a bright 80-unit dash along a 420-unit
 * stroke. The static file mounts it into every `[data-uz-loader]` element and
 * reads `data-theme`; here it is a component with the same two themes.
 *
 * THE TIMING IS THE POINT, AND IT IS COPIED EXACTLY.
 *
 * It stays up for at least `minDuration` (600 ms) after `window.load`, so a
 * fast page does not flash a loader for 40 ms, and it gives up unconditionally
 * after `maxDuration` (8 s), so a stalled asset cannot leave a visitor staring
 * at a blurred screen. The fade out is 0.5 s of opacity with pointer events
 * dropped immediately, and the element is removed from the tree 520 ms later —
 * 20 ms after the transition ends, as in the source.
 *
 * `ready` lets a page name what it is waiting for besides `window.load` — the
 * clinical workspace waits for its session decision — with the same minimum
 * and the same unconditional cap. `theme="auto"` follows the workspace theme
 * from the first paint: both palettes are written onto the element and CSS
 * (uzcure-redesign.css, `.uzl-root`) picks one from `data-theme` and the OS
 * preference, which the pre-paint script has already settled, so a dark-mode
 * reader never sees the light loader flash before hydration.
 */
type PageLoaderProps = {
  /** `dark` over the navy hero, `light` over the white sign-in page, `auto`
   *  follows the workspace's own light/dark theme. */
  theme?: 'dark' | 'light' | 'auto';
  /** The visible word before the blinking dots. */
  label: string;
  /** Accessible name for the live region. Defaults to `label`. */
  ariaLabel?: string;
  /** Run the window.load / min / max cycle. False holds it up indefinitely. */
  auto?: boolean;
  /** Render at all. */
  show?: boolean;
  /** Also wait for this before hiding (after `window.load`). Omitted = ready. */
  ready?: boolean;
  /** Wait for `window.load` as well. The landing page does (its hero images
   *  are the page); the clinical workspace does NOT: `load` on a plan screen
   *  arrives after every video poster and font, seconds after the plan has
   *  painted and is readable, and until then this overlay blurred a painted
   *  clinical document (measured 2026-09-29: the plan under a 16px blur with
   *  pointer-events on). Hydration plus `ready` is the honest gate there. */
  waitForLoad?: boolean;
  minDuration?: number;
  maxDuration?: number;
};

/* Both palettes, once each. The element carries them as custom properties and
   `.uzl-root` chooses (uzcure-redesign.css). */
const PALETTE = {
  light: { bg: 'rgba(255,255,255,.62)', text: '#525866', track: '#EBEBEB' },
  dark: { bg: 'rgba(11,26,51,.62)', text: 'rgba(255,255,255,.72)', track: 'rgba(255,255,255,.1)' },
};

const PALETTE_VARS = {
  '--uzl-bg-light': PALETTE.light.bg,
  '--uzl-text-light': PALETTE.light.text,
  '--uzl-track-light': PALETTE.light.track,
  '--uzl-bg-dark': PALETTE.dark.bg,
  '--uzl-text-dark': PALETTE.dark.text,
  '--uzl-track-dark': PALETTE.dark.track,
} as CSSProperties;

const ECG_PATH =
  'M0 30 L50 30 L58 30 L64 22 L70 30 L80 30 L86 36 L94 6 L102 52 L108 30 L124 30 L136 21 L148 30 L220 30';

export function PageLoader({
  theme = 'dark',
  label,
  ariaLabel,
  auto = true,
  show = true,
  minDuration = 600,
  maxDuration = 8000,
  ready = true,
  waitForLoad = true,
}: PageLoaderProps) {
  const [hiding, setHiding] = useState(false);
  const [gone, setGone] = useState(false);
  // Read at first render, not in the effect: a page that finished loading
  // before hydration never gets a `load` event to wait for.
  const [loaded, setLoaded] = useState(() => !waitForLoad || (typeof document !== 'undefined' && document.readyState === 'complete'));
  // `hiding` is read inside timers that must not re-arm when it changes, so the
  // guard against a double hide lives in a ref rather than in the dependency
  // list — the same `if(this.state.hiding) return` the source opens hide() with.
  const hidingRef = useRef(false);
  const goneTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  // The minimum is measured from the loader's first mount, never from when a
  // later `ready` arrived.
  const shownAt = useRef(0);

  const hide = useCallback(() => {
    if (hidingRef.current) return;
    hidingRef.current = true;
    setHiding(true);
    goneTimer.current = setTimeout(() => setGone(true), 520);
  }, []);

  // window.load, and the unconditional cap — armed once.
  useEffect(() => {
    if (!auto) return;
    shownAt.current = Date.now();
    const safety = setTimeout(hide, maxDuration);
    const onLoad = () => setLoaded(true);
    // Without `waitForLoad` the initial state already reads loaded.
    if (waitForLoad) window.addEventListener('load', onLoad);
    return () => {
      clearTimeout(safety);
      clearTimeout(goneTimer.current);
      window.removeEventListener('load', onLoad);
    };
  }, [auto, maxDuration, hide, waitForLoad]);

  // Loaded and ready: hide once the minimum has run.
  useEffect(() => {
    if (!auto || !loaded || !ready) return;
    const hideTimer = setTimeout(hide, Math.max(0, minDuration - (Date.now() - shownAt.current)));
    return () => clearTimeout(hideTimer);
  }, [auto, loaded, ready, minDuration, hide]);

  const visible = !gone && show;
  if (!visible) return null;

  const palette = theme === 'light' ? PALETTE.light : PALETTE.dark;
  const colours: CSSProperties =
    theme === 'auto'
      ? { ...PALETTE_VARS, background: 'var(--uzl-bg)' }
      : { background: palette.bg };
  const text = theme === 'auto' ? 'var(--uzl-text)' : palette.text;
  const track = theme === 'auto' ? 'var(--uzl-track)' : palette.track;

  return (
    <div
      role="status"
      aria-live="polite"
      aria-label={ariaLabel ?? label}
      // Keeps the blanket reduced-motion freeze (globals.css) off the loader,
      // on the workspace as on the landing page: the trace must keep running.
      data-uz-loader=""
      className={theme === 'auto' ? 'uzl-root' : undefined}
      style={{
        ...colours,
        position: 'fixed',
        inset: 0,
        zIndex: 9999,
        display: 'grid',
        placeItems: 'center',
        backdropFilter: 'blur(16px) saturate(140%)',
        WebkitBackdropFilter: 'blur(16px) saturate(140%)',
        opacity: hiding ? 0 : 1,
        transition: 'opacity .5s ease',
        pointerEvents: hiding ? 'none' : 'auto',
      }}
    >
      <div
        aria-hidden="true"
        style={{
          position: 'absolute',
          inset: 0,
          pointerEvents: 'none',
          background:
            'radial-gradient(40% 40% at 50% 50%,rgba(51,92,255,.22),rgba(51,92,255,0) 70%)',
        }}
      />
      <div
        style={{
          position: 'relative',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          animation: 'uzl-in .45s cubic-bezier(.16,1,.3,1) both',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '2px',
            fontWeight: 500,
            fontSize: '14px',
            lineHeight: '20px',
            color: text,
          }}
        >
          <span>{label}</span>
          <span style={{ animation: 'uzl-dot 1.2s ease-in-out infinite' }}>.</span>
          <span style={{ animation: 'uzl-dot 1.2s ease-in-out .15s infinite' }}>.</span>
          <span style={{ animation: 'uzl-dot 1.2s ease-in-out .3s infinite' }}>.</span>
        </div>
        <div style={{ position: 'relative', marginTop: '20px', width: '220px', height: '60px' }}>
          <svg
            viewBox="0 0 220 60"
            width="220"
            height="60"
            style={{ display: 'block', overflow: 'visible' }}
          >
            <path
              d={ECG_PATH}
              fill="none"
              strokeWidth="2"
              strokeLinejoin="round"
              strokeLinecap="round"
              stroke={track}
            />
            <path
              d={ECG_PATH}
              fill="none"
              stroke="#335CFF"
              strokeWidth="2.5"
              strokeLinejoin="round"
              strokeLinecap="round"
              style={{
                strokeDasharray: '80 340',
                animation: 'uzl-trace 1.5s linear infinite',
                filter: 'drop-shadow(0 0 6px rgba(104,149,255,.9))',
              }}
            />
          </svg>
          <span
            style={{
              position: 'absolute',
              left: '94px',
              top: '6px',
              width: '10px',
              height: '10px',
              margin: '-5px 0 0 -5px',
              borderRadius: '50%',
              border: '1.5px solid #6895FF',
              animation: 'uzl-pulse 1.5s ease-out infinite',
            }}
          />
        </div>
      </div>
    </div>
  );
}
