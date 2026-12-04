'use client';

import { useEffect, useRef } from 'react';

import { phaseAt, pqrst } from '@/components/uzcure/ecg-wave';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * The hero — a navy band with an ECG trace running across it, carrying one
 * centred block of copy: badge, headline, paragraph, two buttons.
 *
 * The block is centred on both axes at every width, so there is no wide/narrow
 * arrangement to keep in step. The source's glass "Shifokor kabineti" card,
 * which was pinned to the right of the band above 1100 px and leaned toward the
 * cursor, has been removed along with the pointer maths that drove it.
 *
 * THE TRACE. `drawEcg` in uzcure-static/js/landing.js draws one PQRST cycle as
 * five Gaussian bumps, repeated every 300 px, and runs a head along it at
 * 230 px/s. Behind the head trails 60% of the canvas width, fading as
 * `k^1.6`; ahead of it the same curve is drawn once at 6% opacity so the line
 * is implied before the head reaches it. `fade()` dims the middle of the band
 * so the centred headline stays readable and leaves both edges at full
 * strength, and under 900 px the canvas drops to 40% opacity instead. Each R
 * peak leaves a ring that expands for 1.4 s.
 *
 * The source drives this from a 16 ms `setInterval`; here it is
 * requestAnimationFrame, which is the same 60 Hz while visible and stops
 * costing anything in a background tab. Time is still measured from the last
 * canvas rebuild, so a resize restarts the sweep exactly as it does there.
 *
 * WHAT IS NOT PORTED. `landing.js` also carries `drawDna2`, `drawDna3` and a
 * ~1,000-point particle network for the `Molekula`, `Super` and default
 * `dnaStyle` values. The page mounts with `dnaStyle:'Ritm'`, so none of that
 * code can run, and none of it is here.
 */
export function Hero({ c }: { c: UzcureCopy['landing'] }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let frame = 0;
    // Canvas size in CSS pixels, and the moment this size was adopted: `t`
    // restarts on every rebuild, as it does in the source.
    let netW = 0;
    let netH = 0;
    let netT0 = Date.now();
    let beat: { x: number; y: number; t: number } | null = null;

    const tick = () => {
      frame = requestAnimationFrame(tick);
      const narrow = window.innerWidth < 900;
      canvas.style.opacity = narrow ? '.4' : '1';
      const r = canvas.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      if (Math.abs(r.width - netW) > 2 || Math.abs(r.height - netH) > 2) {
        canvas.width = Math.round(r.width * dpr);
        canvas.height = Math.round(r.height * dpr);
        netW = r.width;
        netH = r.height;
        netT0 = Date.now();
        // The clock restarts with the canvas, so a beat recorded against the
        // old one is in the future: `k` goes negative and `10 + k*120` asks
        // arc() for a negative radius, which throws once per frame for two
        // seconds. The source has the same latent bug — it only never resized
        // mid-beat. Dropping the stale beat is what restarting the clock means.
        beat = null;
      }
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      const w = netW;
      const h = netH;
      const t = (Date.now() - netT0) / 1000;

      ctx.clearRect(0, 0, w, h);
      const P = 300;
      const speed = 230;
      const A = Math.min(h * 0.13, 64);
      const cy = h * (narrow ? 0.7 : 0.78);
      const trail = w * 0.6;
      const span = w + trail + 80;
      const head = ((t * speed) % span) - 40;

      const yAt = (x: number) => cy - pqrst(phaseAt(x, P)) * A;
      // The source dimmed the left end, under a left-aligned headline. The
      // headline is centred now, so the dip is centred with it and both edges
      // run at full strength.
      const fade = (x: number) =>
        narrow ? 1 : Math.max(0.3, Math.min(1, (Math.abs(x / w - 0.5) - 0.12) / 0.26));

      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      ctx.strokeStyle = 'rgba(151,186,255,.06)';
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 0; x <= w; x += 3) {
        const y = yAt(x);
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();

      const step = 3;
      const x0 = Math.max(0, head - trail);
      ctx.lineWidth = 1.8;
      for (let x = x0; x < Math.min(head, w); x += step) {
        const k = (x - (head - trail)) / trail;
        const a = Math.pow(Math.max(0, k), 1.6) * 0.55 * fade(x);
        if (a < 0.01) continue;
        ctx.strokeStyle = `rgba(151,186,255,${a.toFixed(3)})`;
        ctx.beginPath();
        ctx.moveTo(x, yAt(x));
        ctx.lineTo(x + step, yAt(x + step));
        ctx.stroke();
      }

      if (head >= 0 && head <= w) {
        const hy = yAt(head);
        const fa = fade(head);
        const g = ctx.createRadialGradient(head, hy, 0, head, hy, 26);
        g.addColorStop(0, `rgba(200,214,255,${(0.55 * fa).toFixed(3)})`);
        g.addColorStop(1, 'rgba(200,214,255,0)');
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(head, hy, 26, 0, 6.283);
        ctx.fill();
        ctx.fillStyle = `rgba(255,255,255,${(0.85 * fa).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(head, hy, 2.4, 0, 6.283);
        ctx.fill();
        const ph = ((((head % P) + P) % P) / P);
        if (ph > 0.3 && ph < 0.33 && (!beat || t - beat.t > 0.5)) beat = { x: head, y: cy - A, t };
      }

      if (beat) {
        const k = (t - beat.t) / 1.4;
        if (k < 1) {
          const rr = 10 + k * 120;
          const fa = fade(beat.x);
          ctx.strokeStyle = `rgba(151,186,255,${((1 - k) * 0.28 * fa).toFixed(3)})`;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.arc(beat.x, beat.y, rr, 0, 6.283);
          ctx.stroke();
        }
      }
    };

    frame = requestAnimationFrame(tick);
    /* The trace states that its sweep is running (e2e hook). */
    canvas.dataset.ecgRunning = '';
    return () => {
      cancelAnimationFrame(frame);
      delete canvas.dataset.ecgRunning;
    };
  }, []);

  return (
    <header
      id="top"
      style={{
        position: 'relative',
        overflow: 'hidden',
        minHeight: 'clamp(520px,78vh,720px)',
        display: 'flex',
        alignItems: 'stretch',
        background: '#0B1A33',
      }}
    >
      <div
        aria-hidden="true"
        style={{
          position: 'absolute',
          top: '-10%',
          left: '50%',
          transform: 'translateX(-50%)',
          width: '82%',
          height: '120%',
          pointerEvents: 'none',
          background: 'radial-gradient(50% 50% at 50% 50%,rgba(51,92,255,.28),rgba(51,92,255,0) 70%)',
        }}
      />
      <canvas
        id="uz-dna"
        data-ecg-trace=""
        ref={canvasRef}
        aria-hidden="true"
        style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', pointerEvents: 'none' }}
      />
      <div
        aria-hidden="true"
        style={{
          position: 'absolute',
          inset: 0,
          pointerEvents: 'none',
          background:
            'linear-gradient(180deg,rgba(11,26,51,.55) 0%,rgba(11,26,51,0) 22%,rgba(11,26,51,0) 78%,rgba(11,26,51,.5) 100%)',
        }}
      />

      <div
        style={{
          position: 'relative',
          width: '100%',
          maxWidth: '1120px',
          margin: '0 auto',
          padding: 'clamp(112px,12vw,148px) clamp(16px,4vw,32px) clamp(40px,5vw,56px)',
          display: 'flex',
          flexDirection: 'column',
          // Centred on both axes at every width. The band is taller than the
          // copy, so `justifyContent` decides the vertical placement inside the
          // padding — the top pad still clears the fixed navbar.
          justifyContent: 'center',
          alignItems: 'center',
          textAlign: 'center',
        }}
      >
        <div
          style={{
            maxWidth: '760px',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
          }}
        >
          <div
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '10px',
              padding: '5px 14px 5px 5px',
              borderRadius: 'var(--radius-full)',
              border: '1px solid rgba(255,255,255,.22)',
              background: 'rgba(255,255,255,.08)',
              backdropFilter: 'blur(8px)',
              animation: 'uzrise .5s cubic-bezier(.16,1,.3,1) 0s both',
            }}
          >
            <span
              style={{
                padding: '3px 10px',
                borderRadius: 'var(--radius-full)',
                background: 'var(--primary-base)',
                color: '#FFFFFF',
                fontWeight: 600,
                fontSize: '11px',
                lineHeight: '16px',
              }}
            >
              {c.hero.badgeNew}
            </span>
            <span style={{ fontWeight: 500, fontSize: '12.5px', lineHeight: '16px', color: 'rgba(255,255,255,.9)' }}>
              {c.hero.badgeText}
            </span>
          </div>

          <h1
            style={{
              margin: '24px 0 0',
              fontFamily: 'var(--font-display)',
              fontWeight: 600,
              fontSize: 'clamp(40px,6vw,72px)',
              lineHeight: 1.02,
              letterSpacing: '-.03em',
              color: '#FFFFFF',
              textWrap: 'balance',
              animation: 'uzrise .5s cubic-bezier(.16,1,.3,1) .06s both',
            }}
          >
            {c.hero.titleLead}
            <span style={{ color: '#7C9CFF' }}>{c.hero.titleAccent}</span>
            {c.hero.titleTail}
          </h1>

          <p
            style={{
              margin: '22px 0 0',
              maxWidth: '48ch',
              fontWeight: 400,
              fontSize: '17px',
              lineHeight: '27px',
              letterSpacing: '-.012em',
              color: 'rgba(255,255,255,.8)',
              textWrap: 'pretty',
              animation: 'uzrise .5s cubic-bezier(.16,1,.3,1) .12s both',
            }}
          >
            {c.hero.body}
          </p>

          <div
            style={{
              marginTop: '32px',
              display: 'flex',
              gap: '12px',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'center',
              animation: 'uzrise .5s cubic-bezier(.16,1,.3,1) .18s both',
            }}
          >
            <a
              href="#platforma"
              className="l-h9"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '14px',
                padding: '6px 6px 6px 22px',
                borderRadius: 'var(--radius-full)',
                background: 'var(--primary-base)',
                color: '#FFFFFF',
                fontWeight: 600,
                fontSize: '15px',
                lineHeight: '20px',
                boxShadow: '0 14px 34px -14px rgba(124,156,255,.8)',
                transition: 'background .15s ease,transform .15s ease',
              }}
            >
              {c.hero.primary}
              <span
                style={{
                  width: '38px',
                  height: '38px',
                  borderRadius: 'var(--radius-full)',
                  display: 'grid',
                  placeItems: 'center',
                  background: '#FFFFFF',
                  color: 'var(--primary-base)',
                  fontSize: '18px',
                }}
              >
                <i className="ri-arrow-right-up-line" aria-hidden="true" />
              </span>
            </a>
            <a
              href="#imkoniyatlar"
              className="l-h10"
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                padding: '14px 22px',
                borderRadius: 'var(--radius-full)',
                border: '1px solid rgba(255,255,255,.3)',
                background: 'rgba(255,255,255,.06)',
                backdropFilter: 'blur(8px)',
                color: '#FFFFFF',
                fontWeight: 500,
                fontSize: '15px',
                lineHeight: '20px',
                transition: 'background .15s ease,transform .15s ease',
              }}
            >
              {c.hero.secondary}
            </a>
          </div>
        </div>
      </div>
    </header>
  );
}
