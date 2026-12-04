'use client';

import { useEffect, useRef } from 'react';

import { pointer, usePointerTracking } from '@/components/uzcure/pointer';
import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * The closing call to action — a blue slab with 26 white waves drifting across
 * it and five light particles riding them.
 *
 * `tickCta()` in uzcure-static/js/landing.js composes each line from two sines
 * of different period and direction, so the field never repeats visibly. Where
 * the cursor is, a Gaussian 170 px wide pulls every line 38% of the way toward
 * it, ramped by `cm.a` so the bend arrives and leaves over about a second
 * instead of snapping. The particles are drawn in `lighter` composite, which is
 * what makes them read as light rather than as white dots.
 *
 * The early return for an off-screen canvas is kept: this section is at the
 * bottom of a long page and there is no reason to run it while nobody can see
 * it.
 */
export function CallToAction({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  usePointerTracking();

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let frame = 0;
    let ctaW = 0;
    let ctaH = 0;
    const cm = { x: 0, y: 0, a: 0 };
    let seeded = false;

    const tick = () => {
      frame = requestAnimationFrame(tick);
      const r = canvas.getBoundingClientRect();
      if (!r.width || !r.height || r.bottom < 0 || r.top > window.innerHeight) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      if (Math.abs(r.width - ctaW) > 2 || Math.abs(r.height - ctaH) > 2) {
        ctaW = r.width;
        ctaH = r.height;
        canvas.width = Math.round(r.width * dpr);
        canvas.height = Math.round(r.height * dpr);
      }
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      const w = ctaW;
      const h = ctaH;
      const t = Date.now() / 1000;
      const rx = pointer.x - r.left;
      const ry = pointer.y - r.top;
      const inside = rx >= 0 && ry >= 0 && rx <= w && ry <= h;
      if (!seeded) {
        cm.x = w / 2;
        cm.y = h / 2;
        seeded = true;
      }
      if (inside) {
        cm.x += (rx - cm.x) * 0.1;
        cm.y += (ry - cm.y) * 0.1;
      }
      cm.a += ((inside ? 1 : 0) - cm.a) * 0.06;

      ctx.clearRect(0, 0, w, h);
      const L = 26;
      const mid = (L - 1) / 2;
      const yAt = (x: number, j: number) => {
        const base = h * 0.5 + (j - mid) * (h * 0.011);
        let y =
          base +
          Math.sin(x * 0.0055 + t * 0.7 + j * 0.11) * h * 0.2 +
          Math.sin(x * 0.012 - t * 1.05 + j * 0.05) * h * 0.06;
        const g = Math.exp(-((x - cm.x) / 170) * ((x - cm.x) / 170));
        y += (cm.y - y) * g * 0.38 * cm.a;
        return y;
      };

      ctx.lineWidth = 1;
      for (let j = 0; j < L; j++) {
        const a = 0.05 + 0.16 * (1 - Math.abs(j - mid) / mid);
        ctx.strokeStyle = `rgba(255,255,255,${a.toFixed(3)})`;
        ctx.beginPath();
        for (let x = -10; x <= w + 10; x += 10) {
          const y = yAt(x, j);
          if (x === -10) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();
      }

      ctx.globalCompositeOperation = 'lighter';
      for (let k = 0; k < 5; k++) {
        const j = Math.round(mid + (k - 2) * 4.5);
        const x = ((t * (70 + k * 18) + k * 260) % (w + 80)) - 40;
        const y = yAt(x, j);
        const g = ctx.createRadialGradient(x, y, 0, x, y, 16);
        g.addColorStop(0, 'rgba(255,255,255,.85)');
        g.addColorStop(1, 'rgba(255,255,255,0)');
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(x, y, 16, 0, 6.283);
        ctx.fill();
      }
      if (cm.a > 0.02) {
        const g = ctx.createRadialGradient(cm.x, cm.y, 0, cm.x, cm.y, 180);
        g.addColorStop(0, `rgba(255,255,255,${(0.16 * cm.a).toFixed(3)})`);
        g.addColorStop(1, 'rgba(255,255,255,0)');
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(cm.x, cm.y, 180, 0, 6.283);
        ctx.fill();
      }
      ctx.globalCompositeOperation = 'source-over';
    };

    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, []);

  return (
    <section ref={fade} data-screen-label="CTA" style={{ background: 'var(--bg-white-0)' }}>
      <div style={{ maxWidth: '1120px', margin: '0 auto', padding: 'clamp(56px,7vw,88px) clamp(16px,4vw,32px)' }}>
        <div
          style={{
            position: 'relative',
            overflow: 'hidden',
            isolation: 'isolate',
            borderRadius: 'var(--radius-24)',
            background: 'var(--primary-base)',
            padding: 'clamp(36px,5vw,64px)',
            textAlign: 'center',
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.00s both',
          }}
        >
          <div
            aria-hidden="true"
            style={{
              position: 'absolute',
              top: '-40%',
              left: '-15%',
              width: '55%',
              height: '180%',
              zIndex: -1,
              pointerEvents: 'none',
              background: 'radial-gradient(circle at 50% 50%,rgba(151,186,255,.55),rgba(151,186,255,0) 62%)',
              filter: 'blur(20px)',
              animation: 'uzcloud 22s ease-in-out infinite',
            }}
          />
          <div
            aria-hidden="true"
            style={{
              position: 'absolute',
              bottom: '-50%',
              right: '-12%',
              width: '55%',
              height: '180%',
              zIndex: -1,
              pointerEvents: 'none',
              background: 'radial-gradient(circle at 50% 50%,rgba(31,59,173,.7),rgba(31,59,173,0) 62%)',
              filter: 'blur(24px)',
              animation: 'uzcloud 28s ease-in-out infinite reverse',
            }}
          />
          <canvas
            id="uz-cta"
            ref={canvasRef}
            aria-hidden="true"
            style={{
              position: 'absolute',
              inset: 0,
              width: '100%',
              height: '100%',
              zIndex: -1,
              pointerEvents: 'none',
            }}
          />
          <div>
            <span
              style={{
                display: 'inline-block',
                padding: '6px 12px',
                borderRadius: 'var(--radius-full)',
                background: 'var(--white-alpha-16)',
                color: 'var(--text-white-0)',
                fontWeight: 500,
                fontSize: '12px',
                lineHeight: '16px',
              }}
            >
              {c.cta.badge}
            </span>
            <h2
              style={{
                margin: '16px 0 0',
                fontFamily: 'var(--font-display)',
                fontWeight: 500,
                fontSize: 'clamp(28px,3.6vw,40px)',
                lineHeight: 1.15,
                letterSpacing: '-.015em',
                color: 'var(--text-white-0)',
                textWrap: 'balance',
              }}
            >
              {c.cta.title}
            </h2>
            <p
              style={{
                margin: '14px auto 0',
                maxWidth: '52ch',
                fontWeight: 400,
                fontSize: '16px',
                lineHeight: '24px',
                letterSpacing: '-.011em',
                color: 'rgba(255,255,255,.88)',
                textWrap: 'pretty',
              }}
            >
              {c.cta.body}
            </p>
            <div
              style={{ marginTop: '24px', display: 'flex', gap: '12px', flexWrap: 'wrap', justifyContent: 'center' }}
            >
              <a
                href="#top"
                className="l-h45"
                style={{
                  padding: '13px 20px',
                  borderRadius: 'var(--radius-10)',
                  background: 'var(--bg-white-0)',
                  color: 'var(--primary-base)',
                  fontWeight: 500,
                  fontSize: '15px',
                  lineHeight: '20px',
                  transition: 'background .15s ease',
                }}
              >
                {c.cta.primary}
              </a>
              <a
                href="#platforma"
                className="l-h46"
                style={{
                  padding: '13px 20px',
                  borderRadius: 'var(--radius-10)',
                  border: '1px solid var(--white-alpha-24)',
                  color: 'var(--text-white-0)',
                  fontWeight: 500,
                  fontSize: '15px',
                  lineHeight: '20px',
                  transition: 'background .15s ease',
                }}
              >
                {c.cta.secondary}
              </a>
            </div>
            <p
              style={{
                margin: '16px 0 0',
                fontWeight: 500,
                fontSize: '13px',
                lineHeight: '20px',
                color: 'rgba(255,255,255,.78)',
              }}
            >
              {c.cta.noteOne}
            </p>
            <p
              style={{
                margin: '10px 0 0',
                fontWeight: 500,
                fontSize: '13px',
                lineHeight: '20px',
                color: 'rgba(255,255,255,.78)',
              }}
            >
              {c.cta.noteTwo}
            </p>
          </div>
        </div>
      </div>
    </section>
  );
}
