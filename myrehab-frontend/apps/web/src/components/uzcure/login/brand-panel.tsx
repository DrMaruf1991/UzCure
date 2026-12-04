'use client';

import { useEffect, useRef } from 'react';

import { phaseAt, pqrst } from '@/components/uzcure/ecg-wave';
import type { UzcureCopy } from '@/lib/uzcure-copy';
import { WorkspaceRoleAccess } from './workspace-role-access';

/**
 * The navy panel beside the sign-in form.
 *
 * Its ECG is a second, calmer draw than the landing hero's: a 280 px cycle at
 * 210 px/s over a 28 px graph-paper grid, with a 70% trail and no R-peak ring.
 * `drawEcg()` in uzcure-static/js/login.js, measured from the wall clock rather
 * than from the last resize, so the sweep is continuous across a window resize
 * here where the hero's restarts.
 */
export function BrandPanel({ c }: { c: UzcureCopy['login'] }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let frame = 0;
    let cw = 0;
    let ch = 0;

    const tick = () => {
      frame = requestAnimationFrame(tick);
      const r = canvas.getBoundingClientRect();
      if (!r.width || !r.height) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      if (Math.abs(r.width - cw) > 2 || Math.abs(r.height - ch) > 2) {
        cw = r.width;
        ch = r.height;
        canvas.width = Math.round(r.width * dpr);
        canvas.height = Math.round(r.height * dpr);
      }
      const ctx = canvas.getContext('2d');
      if (!ctx) return;
      const w = cw;
      const h = ch;
      const t = Date.now() / 1000;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);

      const P = 280;
      const A = Math.min(h * 0.12, 60);
      const cy = h * 0.38;
      const trail = w * 0.7;
      const span = w + trail + 80;
      const head = ((t * 210) % span) - 40;
      const yAt = (x: number) => cy - pqrst(phaseAt(x, P)) * A;

      ctx.strokeStyle = 'rgba(255,255,255,.04)';
      ctx.lineWidth = 1;
      for (let gx = 0; gx < w; gx += 28) {
        ctx.beginPath();
        ctx.moveTo(gx, 0);
        ctx.lineTo(gx, h);
        ctx.stroke();
      }
      for (let gy = 0; gy < h; gy += 28) {
        ctx.beginPath();
        ctx.moveTo(0, gy);
        ctx.lineTo(w, gy);
        ctx.stroke();
      }

      ctx.strokeStyle = 'rgba(151,186,255,.08)';
      ctx.beginPath();
      for (let x = 0; x <= w; x += 3) {
        const y = yAt(x);
        if (!x) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();

      ctx.lineWidth = 2;
      ctx.lineCap = 'round';
      for (let x = Math.max(0, head - trail); x < Math.min(head, w); x += 3) {
        const k = (x - (head - trail)) / trail;
        const a = Math.pow(Math.max(0, k), 1.6) * 0.8;
        if (a < 0.01) continue;
        ctx.strokeStyle = `rgba(151,186,255,${a.toFixed(3)})`;
        ctx.beginPath();
        ctx.moveTo(x, yAt(x));
        ctx.lineTo(x + 3, yAt(x + 3));
        ctx.stroke();
      }

      if (head >= 0 && head <= w) {
        const hy = yAt(head);
        const g = ctx.createRadialGradient(head, hy, 0, head, hy, 30);
        g.addColorStop(0, 'rgba(200,214,255,.7)');
        g.addColorStop(1, 'rgba(200,214,255,0)');
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(head, hy, 30, 0, 6.283);
        ctx.fill();
        ctx.fillStyle = '#FFFFFF';
        ctx.beginPath();
        ctx.arc(head, hy, 2.6, 0, 6.283);
        ctx.fill();
      }
    };

    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, []);

  return (
    <aside
      data-screen-label="Brand panel"
      style={{
        position: 'relative',
        overflow: 'hidden',
        margin: '12px',
        borderRadius: '24px',
        background: '#0B1A33',
        color: '#FFFFFF',
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'flex-end',
        minHeight: '560px',
        isolation: 'isolate',
      }}
    >
      <div
        aria-hidden="true"
        style={{
          position: 'absolute',
          top: '-20%',
          right: '-20%',
          width: '80%',
          height: '80%',
          zIndex: -1,
          background: 'radial-gradient(circle,rgba(51,92,255,.45),rgba(51,92,255,0) 65%)',
          filter: 'blur(10px)',
        }}
      />
      <canvas
        id="uz-login-ecg"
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

      <div
        style={{
          position: 'absolute',
          top: '28px',
          left: '28px',
          right: '28px',
          display: 'flex',
          alignItems: 'center',
          gap: '10px',
        }}
      >
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '8px',
            padding: '6px 12px',
            borderRadius: '999px',
            background: 'rgba(255,255,255,.08)',
            border: '1px solid rgba(255,255,255,.14)',
            fontWeight: 500,
            fontSize: '12px',
            lineHeight: '16px',
          }}
        >
          <span
            style={{
              width: '6px',
              height: '6px',
              borderRadius: '50%',
              background: '#6895FF',
              animation: 'uzdot-login 2.4s ease-out infinite',
            }}
          />
          {c.asideBadge}
        </span>
      </div>

      <div style={{ padding: 'clamp(28px,4vw,48px)' }}>
        <h2
          style={{
            margin: 0,
            maxWidth: '18ch',
            fontFamily: 'var(--font-display)',
            fontWeight: 500,
            fontSize: 'clamp(28px,3vw,40px)',
            lineHeight: 1.12,
            letterSpacing: '-.02em',
            textWrap: 'balance',
          }}
        >
          {c.asideTitle}
        </h2>
        <p
          style={{
            margin: '14px 0 0',
            maxWidth: '44ch',
            fontSize: '15px',
            lineHeight: '23px',
            color: 'rgba(255,255,255,.72)',
            textWrap: 'pretty',
          }}
        >
          {c.asideBody}
        </p>
        <WorkspaceRoleAccess />
      </div>
    </aside>
  );
}
