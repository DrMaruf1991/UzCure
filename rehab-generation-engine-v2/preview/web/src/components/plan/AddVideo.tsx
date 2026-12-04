import { useId, useReducer } from "react";
import { useI18n } from "../../i18n";
import { ADD_VIDEO_INITIAL, VIDEO_HOST_ALLOW_LIST, addVideoReducer } from "../../lib/media";
import { Badge } from "../primitives";
import { usePlan } from "./context";

/**
 * "+ Add video" for an exercise whose useful video is unavailable:
 * paste URL -> validate (format, host allow-list; reachability is not checked offline and the UI says so)
 * -> preview -> the doctor confirms the association -> save. Local state only.
 */
export function AddVideo({ exercisePath, exerciseName }: { exercisePath: string; exerciseName: string }) {
  const { t } = useI18n();
  const { videos, setVideo, editable } = usePlan();
  const saved = videos[exercisePath] ?? null;
  const [state, dispatch] = useReducer(addVideoReducer, { ...ADD_VIDEO_INITIAL, step: saved ? "saved" : "closed", savedUrl: saved });
  const id = useId();

  if (state.step === "saved" && state.savedUrl) {
    return (
      <div className="video-flow video-saved" data-testid="video-saved">
        <Badge tone="local">{t("video.savedLocal")}</Badge>
        <code className="url">{state.savedUrl}</code>
        {editable ? (
          <button
            type="button"
            className="btn btn-small btn-quiet-danger"
            onClick={() => {
              dispatch({ type: "remove" });
              setVideo(exercisePath, null);
            }}
          >
            {t("video.remove")}
          </button>
        ) : null}
      </div>
    );
  }
  if (!editable) return null;
  if (state.step === "closed") {
    return (
      <button type="button" className="btn btn-add btn-small" onClick={() => dispatch({ type: "open" })} aria-label={t("video.addAria", { name: exerciseName })}>
        {t("video.add")}
      </button>
    );
  }
  if (state.step === "entering") {
    const errors = state.check?.errors ?? [];
    return (
      <form
        className="video-flow"
        onSubmit={(event) => {
          event.preventDefault();
          dispatch({ type: "validate" });
        }}
      >
        <label htmlFor={`${id}-url`}>{t("video.urlLabel")}</label>
        <input
          id={`${id}-url`}
          type="url"
          inputMode="url"
          autoComplete="off"
          value={state.input}
          onChange={(event) => dispatch({ type: "input", value: event.target.value })}
          aria-invalid={errors.length > 0}
          aria-describedby={`${id}-hosts ${id}-errors`}
        />
        <p className="hint" id={`${id}-hosts`}>
          {t("video.allowedHosts", { hosts: VIDEO_HOST_ALLOW_LIST.join(", ") })}
        </p>
        <div id={`${id}-errors`} role="alert">
          {errors.map((error) => (
            <p className="error" key={error}>
              {t(`video.error.${error}`)}
            </p>
          ))}
        </div>
        <div className="editor-actions">
          <button type="submit" className="btn btn-primary btn-small">
            {t("video.validate")}
          </button>
          <button type="button" className="btn btn-small" onClick={() => dispatch({ type: "cancel" })}>
            {t("common.cancel")}
          </button>
        </div>
      </form>
    );
  }
  // previewing
  const check = state.check!;
  return (
    <div className="video-flow video-preview" data-testid="video-preview">
      <div className="video-card" aria-label={t("video.previewAria")}>
        <div className="video-thumb" aria-hidden="true">▶</div>
        <dl className="video-facts">
          <div>
            <dt>{t("video.provider")}</dt>
            <dd>{t(`video.providerName.${check.provider ?? "unknown"}`)}</dd>
          </div>
          <div>
            <dt>{t("video.host")}</dt>
            <dd>
              <code>{check.host}</code>
            </dd>
          </div>
          <div>
            <dt>{t("video.reference")}</dt>
            <dd>
              <code>{check.reference}</code>
            </dd>
          </div>
          <div>
            <dt>{t("video.url")}</dt>
            <dd>
              <code className="url">{check.url}</code>
            </dd>
          </div>
        </dl>
      </div>
      <p className="notice notice-info">
        <Badge tone="ok">{t("video.formatOk")}</Badge> <Badge tone="ok">{t("video.hostOk")}</Badge>{" "}
        <Badge tone="warn">{t("video.reachNotChecked")}</Badge> {t("video.reachOffline")}
      </p>
      <label className="editor-check">
        <input type="checkbox" checked={state.confirmed} onChange={(event) => dispatch({ type: "confirm", value: event.target.checked })} />
        {t("video.confirm", { name: exerciseName })}
      </label>
      <div className="editor-actions">
        <button
          type="button"
          className="btn btn-primary btn-small"
          disabled={!state.confirmed}
          onClick={() => {
            dispatch({ type: "save" });
            if (state.confirmed && check.url) setVideo(exercisePath, check.url);
          }}
        >
          {t("video.save")}
        </button>
        <button type="button" className="btn btn-small" onClick={() => dispatch({ type: "back" })}>
          {t("video.back")}
        </button>
        <button type="button" className="btn btn-small" onClick={() => dispatch({ type: "cancel" })}>
          {t("common.cancel")}
        </button>
      </div>
    </div>
  );
}
