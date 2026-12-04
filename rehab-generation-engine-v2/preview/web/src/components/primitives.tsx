import { useId, useState, type ReactNode } from "react";
import type { Json, JsonObject } from "../fixtures";
import { useI18n, type Translate } from "../i18n";
import { isLocalKey } from "../lib/fields";

/** One rendered value of the engine's result. `data-fp` names the result path it shows (coverage test). */
export function V({ p, v, className = "" }: { p: string; v: Json | undefined; className?: string }) {
  const { t } = useI18n();
  // An absent key is not a field of the record: nothing is drawn for it.
  if (v === undefined) return null;
  let text: string;
  let kind = "text";
  if (v === null) {
    text = t("value.notStated");
    kind = "empty";
  } else if (typeof v === "boolean") {
    text = v ? t("value.yes") : t("value.no");
    kind = "bool";
  } else if (typeof v === "number") {
    text = String(v);
    kind = "number";
  } else if (typeof v === "string") {
    text = v === "" ? t("value.emptyText") : v;
    kind = v === "" ? "empty" : "text";
  } else if (Array.isArray(v) && v.length === 0) {
    text = t("value.none");
    kind = "empty";
  } else if (typeof v === "object" && Object.keys(v).length === 0) {
    text = t("value.none");
    kind = "empty";
  } else {
    return <Tree p={p} v={v} />;
  }
  return (
    <span className={`v v-${kind} ${className}`.trim()} data-fp={p}>
      {text}
    </span>
  );
}

/** A list of scalars (or anything): each item at `p.i`; an empty list is stated. */
export function List({ p, v, ordered = false }: { p: string; v: Json | undefined; ordered?: boolean }) {
  if (!Array.isArray(v) || v.length === 0) return <V p={p} v={Array.isArray(v) ? v : (v ?? null)} />;
  const items = v.map((item, index) => (
    <li key={index}>
      <V p={`${p}.${index}`} v={item} />
    </li>
  ));
  return ordered ? <ol className="vlist">{items}</ol> : <ul className="vlist">{items}</ul>;
}

/** Any JSON subtree, every leaf rendered with its path. Keys are the engine's field names. */
export function Tree({ p, v, skip = [] }: { p: string; v: Json | undefined; skip?: readonly string[] }) {
  if (Array.isArray(v)) {
    if (v.length === 0) return <V p={p} v={v} />;
    return (
      <ol className="tree-list">
        {v.map((item, index) => (
          <li key={index}>
            <Tree p={`${p}.${index}`} v={item} />
          </li>
        ))}
      </ol>
    );
  }
  if (v !== null && v !== undefined && typeof v === "object") {
    const keys = Object.keys(v).filter((key) => !isLocalKey(key) && !skip.includes(key));
    if (keys.length === 0) return skip.length ? null : <V p={p} v={v} />;
    return (
      <dl className="tree">
        {keys.map((key) => (
          <div className="tree-row" key={key}>
            <dt>
              <code>{key}</code>
            </dt>
            <dd>
              <Tree p={p ? `${p}.${key}` : key} v={(v as JsonObject)[key]} />
            </dd>
          </div>
        ))}
      </dl>
    );
  }
  return <V p={p} v={v ?? null} />;
}

/** Remaining keys of an object that a card did not lay out itself. */
export function Rest({ p, v, shown }: { p: string; v: Json | undefined; shown: readonly string[] }) {
  const { t } = useI18n();
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  const rest = Object.keys(v).filter((key) => !isLocalKey(key) && !shown.includes(key));
  if (rest.length === 0) return null;
  return (
    <details className="rest">
      <summary>{t("common.moreRecordedFields", { n: rest.length })}</summary>
      <Tree p={p} v={v} skip={shown} />
    </details>
  );
}

export function Field({ label, children, wide = false }: { label: string; children: ReactNode; wide?: boolean }) {
  return (
    <div className={`field${wide ? " field-wide" : ""}`}>
      <div className="field-label">{label}</div>
      <div className="field-value">{children}</div>
    </div>
  );
}

export function fieldLabel(t: Translate, has: (key: string) => boolean, key: string): string {
  return has(`field.${key}`) ? t(`field.${key}`) : key;
}

export function Badge({ tone = "neutral", children, title }: { tone?: "neutral" | "info" | "ok" | "warn" | "danger" | "local"; children: ReactNode; title?: string }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      {children}
    </span>
  );
}

export function Section({
  id,
  title,
  count,
  actions,
  intro,
  children,
}: {
  id: string;
  title: string;
  count?: number;
  actions?: ReactNode;
  intro?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="section" id={id} aria-labelledby={`${id}-title`} tabIndex={-1}>
      <header className="section-head">
        <h2 id={`${id}-title`}>
          {title}
          {count !== undefined ? <span className="count">{count}</span> : null}
        </h2>
        {actions ? <div className="section-actions">{actions}</div> : null}
      </header>
      {intro ? <p className="section-intro">{intro}</p> : null}
      <div className="section-body">{children}</div>
    </section>
  );
}

// ── item editor: Add / Edit on local state ──────────────────────────────────────────────────────

type Kind = "text" | "number" | "list" | "bool";

function kindOf(value: Json | undefined, key: string, numericKeys: readonly string[]): Kind | null {
  if (typeof value === "boolean") return "bool";
  if (typeof value === "number" || (value === null && numericKeys.includes(key))) return "number";
  if (typeof value === "string" || value === null || value === undefined) return "text";
  if (Array.isArray(value) && value.every((item) => typeof item === "string")) return "list";
  return null;
}

export function ItemEditor({
  item,
  numericKeys = [],
  longKeys = [],
  onSave,
  onCancel,
}: {
  item: JsonObject;
  numericKeys?: readonly string[];
  longKeys?: readonly string[];
  onSave: (next: JsonObject) => void;
  onCancel: () => void;
}) {
  const { t, has } = useI18n();
  const id = useId();
  const editable = Object.keys(item).filter((key) => !isLocalKey(key) && kindOf(item[key], key, numericKeys) !== null);
  const [draft, setDraft] = useState<Record<string, string | boolean>>(() =>
    Object.fromEntries(
      editable.map((key) => {
        const value = item[key];
        if (typeof value === "boolean") return [key, value];
        if (Array.isArray(value)) return [key, value.join("\n")];
        return [key, value === null || value === undefined ? "" : String(value)];
      }),
    ),
  );
  const save = () => {
    const next: JsonObject = { ...item };
    for (const key of editable) {
      const kind = kindOf(item[key], key, numericKeys);
      const raw = draft[key];
      if (kind === "bool") next[key] = Boolean(raw);
      else if (kind === "number") next[key] = String(raw).trim() === "" || Number.isNaN(Number(raw)) ? null : Number(raw);
      else if (kind === "list") next[key] = String(raw).split("\n").map((line) => line.trim()).filter(Boolean);
      else next[key] = String(raw);
    }
    onSave(next);
  };
  return (
    <form
      className="item-editor"
      onSubmit={(event) => {
        event.preventDefault();
        save();
      }}
    >
      {editable.map((key) => {
        const kind = kindOf(item[key], key, numericKeys);
        const inputId = `${id}-${key}`;
        const label = fieldLabel(t, has, key);
        if (kind === "bool") {
          return (
            <label key={key} className="editor-check" htmlFor={inputId}>
              <input id={inputId} type="checkbox" checked={Boolean(draft[key])} onChange={(e) => setDraft({ ...draft, [key]: e.target.checked })} />
              {label}
            </label>
          );
        }
        const long = kind === "list" || longKeys.includes(key) || String(draft[key]).length > 60;
        return (
          <div key={key} className="editor-field">
            <label htmlFor={inputId}>
              {label}
              {kind === "list" ? <span className="hint">{t("editor.onePerLine")}</span> : null}
            </label>
            {long ? (
              <textarea id={inputId} rows={kind === "list" ? 3 : 3} value={String(draft[key])} onChange={(e) => setDraft({ ...draft, [key]: e.target.value })} />
            ) : (
              <input
                id={inputId}
                type={kind === "number" ? "number" : "text"}
                value={String(draft[key])}
                onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
              />
            )}
          </div>
        );
      })}
      <div className="editor-actions">
        <button type="submit" className="btn btn-primary">
          {t("common.save")}
        </button>
        <button type="button" className="btn" onClick={onCancel}>
          {t("common.cancel")}
        </button>
      </div>
    </form>
  );
}

/** A blank item with the keys of an existing one (or of a declared key list): never invented content. */
export function blankLike(template: Json | undefined, keys: readonly string[] = []): JsonObject {
  const blank: JsonObject = {};
  const source = template && typeof template === "object" && !Array.isArray(template) ? (template as JsonObject) : null;
  const names = source ? Object.keys(source).filter((key) => !isLocalKey(key)) : keys;
  for (const key of names) {
    const value = source ? source[key] : null;
    if (typeof value === "number") blank[key] = null;
    else if (typeof value === "boolean") blank[key] = false;
    else if (Array.isArray(value)) blank[key] = [];
    else if (value !== null && typeof value === "object") continue;
    else blank[key] = "";
  }
  return blank;
}
