import { useEffect, useMemo, useRef, useState } from "react";
import type { Fixture } from "../fixtures";
import { useI18n } from "../i18n";
import { CALL_LABEL, REPLAY_SPEEDS, buildProgression, callState, formatMs, rowState } from "../lib/progression";

/**
 * The live progression, replayed on the recorded time base. Only the states the engine passed through,
 * in its order; no percentages, no estimate of time remaining. Call cards reveal tokens and latency
 * only once the recorded call has ended.
 */
export function Progression({
  fixture,
  onOpenPlan,
  initialElapsedMs = 0,
}: {
  fixture: Fixture;
  onOpenPlan: () => void;
  initialElapsedMs?: number;
}) {
  const { t, locale } = useI18n();
  const progression = useMemo(() => buildProgression(fixture), [fixture]);
  const [elapsed, setElapsed] = useState(Math.min(initialElapsedMs, progression.totalMs));
  const [speed, setSpeed] = useState<number>(1);
  const [playing, setPlaying] = useState(initialElapsedMs < progression.totalMs);
  const last = useRef<number | null>(null);
  const finished = elapsed >= progression.totalMs;

  useEffect(() => {
    if (!playing || finished) {
      last.current = null;
      return;
    }
    let frame = 0;
    const tick = (now: number) => {
      if (last.current !== null) {
        const delta = (now - last.current) * speed;
        setElapsed((value) => Math.min(progression.totalMs, value + delta));
      }
      last.current = now;
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, finished, speed, progression.totalMs]);

  const number = (value: number | null | undefined) => (value === null || value === undefined ? "—" : new Intl.NumberFormat(locale === "uz-Cyrl" ? "uz-Cyrl" : locale).format(value));

  return (
    <div className="progression" data-testid="progression" data-finished={finished ? "true" : "false"}>
      <div className="replay-bar" role="group" aria-label={t("progress.controls")}>
        <button type="button" className="btn" onClick={() => setPlaying((value) => !value)} disabled={finished}>
          {playing && !finished ? t("progress.pause") : t("progress.play")}
        </button>
        <label className="speed">
          {t("progress.replaySpeed")}
          <select value={speed} onChange={(event) => setSpeed(Number(event.target.value))}>
            {REPLAY_SPEEDS.map((value) => (
              <option key={value} value={value}>
                {t("progress.speed", { n: value })}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="btn"
          onClick={() => {
            setElapsed(0);
            setPlaying(true);
          }}
        >
          {t("progress.restart")}
        </button>
        <button type="button" className="btn" onClick={() => setElapsed(progression.totalMs)} disabled={finished}>
          {t("progress.skipToEnd")}
        </button>
        <div className="elapsed" aria-live="off">
          {t("progress.recordedElapsed")} <strong data-testid="elapsed">{formatMs(elapsed)}</strong>
          <span className="badge badge-info">{t("progress.speedBadge", { n: speed })}</span>
        </div>
      </div>
      <p className="hint">{t("progress.recordedNote")}</p>

      <div className="progress-grid">
        <ol className="steps" aria-label={t("progress.stepsLabel")}>
          {progression.rows.map((row) => {
            const state = rowState(row, elapsed, progression.totalMs);
            const duration = row.endMs - row.startMs;
            return (
              <li key={row.key} className={`step step-${state}${row.lifecycle ? " step-lifecycle" : ""}`} data-state={state} data-steps={row.steps.join(" ")} aria-current={state === "active" ? "step" : undefined}>
                <span className="step-dot" aria-hidden="true" />
                <div className="step-body">
                  <div className="step-title">{row.labelKey ? t(row.labelKey) : row.steps.join(", ")}</div>
                  <div className="step-meta">
                    <span className="step-state">{t(`progress.state.${state}`)}</span>
                    {state === "done" && !row.lifecycle && duration > 0 ? <span>· {t("progress.took", { d: formatMs(duration) })}</span> : null}
                    <code className="engine-steps">{row.steps.join(" → ")}</code>
                  </div>
                  <details className="timing">
                    <summary>{t("progress.timingSource")}</summary>
                    <ul>
                      {row.timings.map((timing, index) => (
                        <li key={index}>
                          <code>{timing}</code>
                        </li>
                      ))}
                    </ul>
                  </details>
                </div>
              </li>
            );
          })}
        </ol>

        <div className="calls" aria-label={t("progress.callsLabel")}>
          <h3 className="sub">{t("progress.calls", { n: progression.calls.length })}</h3>
          {progression.calls.map((call) => {
            const state = callState(call, elapsed);
            const record = call.record;
            return (
              <article key={call.callNo} className={`call call-${state}`} data-state={state}>
                <header>
                  <span className="call-no">{t("progress.callN", { n: call.callNo })}</span>
                  <strong>{t(CALL_LABEL[call.stage] ?? "progress.call.other")}</strong>
                  <span className="step-state">{t(`progress.callState.${state}`)}</span>
                </header>
                <code className="engine-steps">{call.stage}</code>
                {state === "done" && record ? (
                  <dl className="call-facts">
                    <div>
                      <dt>{t("progress.model")}</dt>
                      <dd>
                        <code>{record.model}</code>
                      </dd>
                    </div>
                    <div>
                      <dt>{t("progress.latency")}</dt>
                      <dd>{formatMs(record.latency_ms ?? 0)}</dd>
                    </div>
                    <div>
                      <dt>{t("progress.inputTokens")}</dt>
                      <dd>{number(record.input_tokens)}</dd>
                    </div>
                    <div>
                      <dt>{t("progress.cachedTokens")}</dt>
                      <dd>{number(record.cached_tokens)}</dd>
                    </div>
                    <div>
                      <dt>{t("progress.outputTokens")}</dt>
                      <dd>{number(record.output_tokens)}</dd>
                    </div>
                    <div>
                      <dt>{t("progress.reasoningTokens")}</dt>
                      <dd>{number(record.reasoning_tokens)}</dd>
                    </div>
                    <div>
                      <dt>{t("progress.cost")}</dt>
                      <dd>{record.estimated_cost_usd === null ? "—" : `$${record.estimated_cost_usd.toFixed(4)}`}</dd>
                    </div>
                    <div>
                      <dt>{t("progress.effort")}</dt>
                      <dd>{record.reasoning_effort ?? "—"}</dd>
                    </div>
                  </dl>
                ) : state === "active" ? (
                  <p className="muted">{t("progress.callRunning")}</p>
                ) : (
                  <p className="muted">{t("progress.callWaiting")}</p>
                )}
              </article>
            );
          })}
          {finished ? (
            <div className="totals">
              <div>
                {t("progress.totalWall")}: <strong>{formatMs(fixture.accounting.totals.wall_ms)}</strong>
              </div>
              <div>
                {t("progress.totalCost")}: <strong>${fixture.accounting.totals.estimated_cost_usd.toFixed(4)}</strong>
              </div>
              <div>
                {t("progress.physicalLogical", { physical: fixture.accounting.physical_calls, logical: fixture.accounting.logical_calls })}
              </div>
            </div>
          ) : null}
        </div>
      </div>
      <div className="screen-actions">
        <button type="button" className="btn btn-primary" disabled={!finished} onClick={onOpenPlan}>
          {t("progress.openPlan")}
        </button>
      </div>
    </div>
  );
}
