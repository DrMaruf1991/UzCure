"use client";

/**
 * The generation dial: one ring segment per step the server reports, drawn on a
 * canvas around an HTML centre.
 *
 * Every mark is a projection of the record the caller read; nothing here
 * decides progress:
 *   - one segment per server step, in the order the pipeline runs them; the
 *     conditional repair step is dashed until the server reports it
 *   - a 60-tick scale with majors on the segment boundaries
 *   - an outer bracket over the clinical-validation steps, green once they
 *     are all done
 *   - a head orbiting the running segment: motion that says the run is live,
 *     never how far through the step it is
 *   - an expanding pulse each time a new record arrives (`beat` changes)
 *   - one sweep round the ring on the transition to `complete`
 *
 * Reduced motion: the pulse and the sweep are dropped. The orbit keeps
 * running, slower — the same call the workspace loader makes: a generation
 * takes minutes, and a ring that never moves reads as a hung one (Windows with
 * "Animation effects" off reports reduce to every browser).
 */
import { type ReactNode, useEffect, useRef, useState } from "react";

import { cn } from "@/lib/utils";

export type DialSegmentState = "done" | "current" | "todo" | "failed" | "blocked" | "optional" | "skipped";

export type GenerationDialSegment = {
  id: string;
  label: string;
  state: DialSegmentState;
  /** The state in words, for the hover tip. */
  stateLabel: string;
  /** A measured duration ("0:42"), or null. */
  time?: string | null;
};

type Palette = {
  primary: string;
  success: string;
  warning: string;
  danger: string;
  track: string;
  line: string;
  lineStrong: string;
  foreground: string;
  muted: string;
  surface: string;
  font: string;
};

const TAU = Math.PI * 2;
const GAP = 0.085;

/* The theme tokens are HSL triplets ("228 100% 60%"); canvas wants a colour. */
function readPalette(el: HTMLElement): Palette {
  const style = getComputedStyle(el);
  /* A token the theme does not define paints in this element's own text
     colour, never an invented literal (design-token census). */
  const hsl = (name: string) => {
    const raw = style.getPropertyValue(name).trim();
    return raw ? `hsl(${raw.split(/\s+/).join(", ")})` : style.color;
  };
  return {
    primary: hsl("--uz-primary"),
    success: hsl("--uz-success"),
    warning: hsl("--uz-warning"),
    danger: hsl("--uz-danger"),
    track: hsl("--uz-border-c"),
    line: hsl("--uz-border-c"),
    lineStrong: hsl("--uz-border-strong"),
    foreground: hsl("--uz-foreground"),
    muted: hsl("--uz-soft-foreground"),
    surface: hsl("--uz-surface-1"),
    font: style.fontFamily || "Inter, system-ui, sans-serif",
  };
}

function segArc(index: number, count: number): [number, number] {
  const span = TAU / count;
  const a0 = -Math.PI / 2 + index * span + GAP / 2;
  return [a0, a0 + span - GAP];
}

export function GenerationDial({
  segments,
  validationFrom,
  live,
  beat,
  complete,
  center,
  label,
  done,
  total,
  className,
}: {
  segments: readonly GenerationDialSegment[];
  /** Index of the first clinical-validation segment; the bracket runs from it to the end. */
  validationFrom: number;
  /** The run is being watched live: the running segment orbits. */
  live: boolean;
  /** Changes on every new record the poll reads; each change is one pulse. */
  beat: unknown;
  /** The run produced its plan: one sweep on the transition. */
  complete: boolean;
  /** The HTML over the ring's centre. */
  center: ReactNode;
  /** Accessible name of the dial. */
  label: string;
  done: number;
  total: number;
  className?: string;
}) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [tip, setTip] = useState<{ x: number; y: number; text: string } | null>(null);

  /* Everything the frame loop reads lives in one ref, so a new record never
     restarts the loop and the loop never re-renders React. */
  const state = useRef({
    segments,
    validationFrom,
    live,
    size: 0,
    dpr: 1,
    palette: null as Palette | null,
    pulses: [] as number[],
    sweepAt: null as number | null,
    raf: 0,
    reduced: false,
    kick: () => {},
  });

  useEffect(() => {
    const s = state.current;
    s.segments = segments;
    s.validationFrom = validationFrom;
    s.live = live;
    s.kick();
  }, [segments, validationFrom, live]);

  const firstBeat = useRef(true);
  useEffect(() => {
    if (firstBeat.current) {
      firstBeat.current = false;
      return;
    }
    const s = state.current;
    if (!s.live || s.reduced) return;
    s.pulses.push(performance.now());
    s.kick();
  }, [beat]);

  const wasComplete = useRef(complete);
  useEffect(() => {
    const s = state.current;
    if (complete && !wasComplete.current && !s.reduced) {
      s.sweepAt = performance.now();
      s.kick();
    }
    wasComplete.current = complete;
  }, [complete]);

  useEffect(() => {
    const wrap = wrapRef.current;
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!wrap || !canvas || !ctx) return;
    const s = state.current;

    const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const scheme = window.matchMedia("(prefers-color-scheme: dark)");
    s.reduced = motion.matches;
    wrap.dataset.motion = s.reduced ? "reduced" : "full";

    const fit = () => {
      const width = Math.round(wrap.getBoundingClientRect().width);
      if (!width) return;
      s.size = width;
      s.dpr = Math.min(2.5, window.devicePixelRatio || 1);
      canvas.width = Math.round(width * s.dpr);
      canvas.height = Math.round(width * s.dpr);
      s.palette = readPalette(wrap);
      s.kick();
    };

    const draw = (now: number) => {
      const c = s.palette;
      const size = s.size;
      if (!c || !size) return;
      const segs = s.segments;
      const count = Math.max(1, segs.length);
      ctx.setTransform(s.dpr, 0, 0, s.dpr, 0, 0);
      ctx.clearRect(0, 0, size, size);
      const cx = size / 2;
      const cy = size / 2;
      const R = size * 0.36;
      const W = size * 0.058;

      /* The tick scale: 60 hairlines, a major on every segment boundary. */
      const perSeg = 60 / count;
      for (let k = 0; k < 60; k += 1) {
        const angle = -Math.PI / 2 + (k / 60) * TAU;
        const major = Number.isInteger(perSeg) ? k % perSeg === 0 : false;
        const r1 = R + W * 0.95;
        const r2 = r1 + (major ? W * 0.45 : W * 0.22);
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(angle) * r1, cy + Math.sin(angle) * r1);
        ctx.lineTo(cx + Math.cos(angle) * r2, cy + Math.sin(angle) * r2);
        ctx.strokeStyle = major ? c.lineStrong : c.line;
        ctx.lineWidth = major ? 1.6 : 1;
        ctx.stroke();
      }

      /* The clinical-validation bracket. */
      /* A negative index means the record names no validation steps. */
      const from = Math.min(Math.max(0, s.validationFrom), count - 1);
      const validation = s.validationFrom < 0 ? [] : segs.slice(from).filter((seg) => seg.state !== "optional");
      if (validation.length) {
        const b0 = segArc(from, count)[0] - GAP / 4;
        const b1 = segArc(count - 1, count)[1] + GAP / 4;
        const allDone = validation.every((seg) => seg.state === "done");
        const touched = segs.slice(from).some((seg) => seg.state !== "todo" && seg.state !== "optional");
        ctx.beginPath();
        ctx.arc(cx, cy, R + W * 1.65, b0, b1);
        const failed = validation.some((seg) => seg.state === "failed");
        const blocked = validation.some((seg) => seg.state === "blocked");
        ctx.strokeStyle = failed ? c.danger : blocked ? c.warning : allDone ? c.success : touched ? c.primary : c.lineStrong;
        ctx.lineWidth = 2.2;
        ctx.lineCap = "round";
        ctx.stroke();
        ctx.lineCap = "butt";
      }

      /* A new record arrived: one ring expanding from the centre. */
      for (let i = s.pulses.length - 1; i >= 0; i -= 1) {
        const age = (now - s.pulses[i]) / 1100;
        if (age >= 1) {
          s.pulses.splice(i, 1);
          continue;
        }
        ctx.beginPath();
        ctx.arc(cx, cy, R * (0.5 + 0.46 * age), 0, TAU);
        ctx.strokeStyle = c.primary;
        ctx.globalAlpha = 0.2 * (1 - age);
        ctx.lineWidth = 1.4;
        ctx.stroke();
        ctx.globalAlpha = 1;
      }

      const phase = (now % (s.reduced ? 3400 : 1700)) / (s.reduced ? 3400 : 1700);

      segs.forEach((seg, i) => {
        const [a0, a1] = segArc(i, count);
        ctx.beginPath();
        ctx.arc(cx, cy, R, a0, a1);
        ctx.lineWidth = W;
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
        const running = seg.state === "current" && s.live;
        if (seg.state === "done") ctx.strokeStyle = c.primary;
        else if (seg.state === "failed") ctx.strokeStyle = c.danger;
        else if (seg.state === "blocked") ctx.strokeStyle = c.warning;
        else if (seg.state === "current") {
          ctx.strokeStyle = c.primary;
          ctx.globalAlpha = running ? 0.22 + 0.16 * (0.5 + 0.5 * Math.sin(phase * TAU)) : 0.32;
        } else if (seg.state === "optional" || seg.state === "skipped") {
          /* Conditional or never reached: a quiet dashed track, not a band. */
          ctx.strokeStyle = c.track;
          ctx.globalAlpha = 0.55;
          ctx.stroke();
          ctx.beginPath();
          ctx.arc(cx, cy, R, a0, a1);
          ctx.lineWidth = Math.max(1.5, W * 0.14);
          ctx.setLineDash([Math.max(3, W * 0.35), Math.max(4, W * 0.4)]);
          ctx.strokeStyle = c.lineStrong;
          ctx.globalAlpha = seg.state === "skipped" ? 0.6 : 0.95;
        } else ctx.strokeStyle = c.track;
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;

        /* A lighter inner edge on a resolved segment: a machined two-tone
           finish rather than a flat band. */
        if (seg.state === "done" || seg.state === "failed" || seg.state === "blocked") {
          ctx.beginPath();
          ctx.arc(cx, cy, R - W * 0.34, a0 + 0.012, a1 - 0.012);
          ctx.strokeStyle = c.surface;
          ctx.globalAlpha = 0.28;
          ctx.lineWidth = Math.max(1.4, W * 0.12);
          ctx.stroke();
          ctx.globalAlpha = 1;
        }

        /* The segment's number, matching the step list. */
        const mid = (a0 + a1) / 2;
        const nr = R - W * 1.3;
        const quiet = seg.state === "todo" || seg.state === "optional" || seg.state === "skipped";
        ctx.fillStyle = quiet ? c.muted : c.foreground;
        ctx.globalAlpha = seg.state === "skipped" ? 0.5 : 0.9;
        ctx.font = `600 ${Math.max(11, Math.round(size * 0.03))}px ${c.font}`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(String(i + 1), cx + Math.cos(mid) * nr, cy + Math.sin(mid) * nr);
        ctx.globalAlpha = 1;

        /* The head orbiting the running segment: liveness, not a fraction. */
        if (running) {
          const angle = a0 + (a1 - a0) * phase;
          const hx = cx + Math.cos(angle) * R;
          const hy = cy + Math.sin(angle) * R;
          ctx.save();
          ctx.shadowColor = c.primary;
          ctx.shadowBlur = W * 0.9;
          ctx.beginPath();
          ctx.arc(hx, hy, W * 0.5, 0, TAU);
          ctx.fillStyle = c.primary;
          ctx.fill();
          ctx.restore();
          ctx.beginPath();
          ctx.arc(hx, hy, W * 0.5, 0, TAU);
          ctx.strokeStyle = c.surface;
          ctx.lineWidth = 2;
          ctx.stroke();
        }
      });

      /* The plan was produced: one pass round the ring. */
      if (s.sweepAt !== null) {
        const t = (now - s.sweepAt) / 750;
        if (t <= 1) {
          const end = -Math.PI / 2 + t * TAU;
          ctx.beginPath();
          ctx.arc(cx, cy, R, Math.max(-Math.PI / 2, end - 0.9), end);
          ctx.strokeStyle = c.success;
          ctx.lineWidth = W * 0.5;
          ctx.lineCap = "round";
          ctx.globalAlpha = 0.85 * (1 - t * 0.4);
          ctx.stroke();
          ctx.globalAlpha = 1;
          ctx.lineCap = "butt";
        } else s.sweepAt = null;
      }
    };

    const frame = (now: number) => {
      s.raf = 0;
      draw(now);
      const moving = (s.live && s.segments.some((seg) => seg.state === "current")) || s.pulses.length > 0 || s.sweepAt !== null;
      if (moving && !document.hidden) s.raf = requestAnimationFrame(frame);
    };
    s.kick = () => {
      if (!s.raf) s.raf = requestAnimationFrame(frame);
    };

    const repaint = () => {
      s.palette = readPalette(wrap);
      s.kick();
    };
    const onMotion = () => {
      s.reduced = motion.matches;
      wrap.dataset.motion = s.reduced ? "reduced" : "full";
      s.kick();
    };
    const resize = new ResizeObserver(fit);
    resize.observe(wrap);
    /* The theme switches by attribute on <html>; the system scheme by media. */
    const themes = new MutationObserver(repaint);
    themes.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
    scheme.addEventListener("change", repaint);
    motion.addEventListener("change", onMotion);
    document.addEventListener("visibilitychange", s.kick);
    fit();

    return () => {
      resize.disconnect();
      themes.disconnect();
      scheme.removeEventListener("change", repaint);
      motion.removeEventListener("change", onMotion);
      document.removeEventListener("visibilitychange", s.kick);
      if (s.raf) cancelAnimationFrame(s.raf);
      s.raf = 0;
      s.kick = () => {};
    };
  }, []);

  const onHover = (event: React.MouseEvent<HTMLDivElement>) => {
    const wrap = wrapRef.current;
    const size = state.current.size;
    if (!wrap || !size || !segments.length) return;
    const box = wrap.getBoundingClientRect();
    const x = event.clientX - box.left - size / 2;
    const y = event.clientY - box.top - size / 2;
    const dist = Math.hypot(x, y);
    const R = size * 0.36;
    const W = size * 0.058;
    if (dist < R - W * 1.8 || dist > R + W * 2.2) {
      setTip(null);
      return;
    }
    let angle = Math.atan2(y, x) + Math.PI / 2;
    if (angle < 0) angle += TAU;
    const index = Math.floor(angle / (TAU / segments.length));
    const seg = segments[index];
    if (!seg) {
      setTip(null);
      return;
    }
    setTip({
      x: event.clientX - box.left,
      y: event.clientY - box.top,
      text: `${index + 1} · ${seg.label} — ${seg.stateLabel}${seg.time ? ` · ${seg.time}` : ""}`,
    });
  };

  return (
    <div
      aria-label={label}
      aria-valuemax={total}
      aria-valuemin={0}
      aria-valuenow={done}
      aria-valuetext={`${done}/${total}`}
      className={cn("@container relative mx-auto aspect-square w-full max-w-[26rem]", className)}
      data-generation-dial=""
      /* What the canvas draws, stated for the page and its tests: one state per
         segment, and whether the dial animates (data-motion, set from the
         reduced-motion preference wherever it is read). */
      data-segments={segments.map((segment) => segment.state).join(",")}
      onMouseLeave={() => setTip(null)}
      onMouseMove={onHover}
      ref={wrapRef}
      role="progressbar"
    >
      <canvas aria-hidden="true" className="absolute inset-0 size-full" ref={canvasRef} />
      <div className="pointer-events-none absolute inset-[27%] grid grid-cols-1 content-center text-center">{center}</div>
      {tip ? (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute z-[var(--uz-z-floating)] max-w-64 rounded-lg bg-strong px-3 py-1.5 text-paragraph-xs font-medium text-on-strong shadow-md"
          style={{ left: tip.x + 14, top: tip.y + 14 }}
        >
          {tip.text}
        </span>
      ) : null}
    </div>
  );
}
