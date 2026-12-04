import { useState, type ReactNode } from "react";
import type { Json, JsonObject } from "../../fixtures";
import { useI18n } from "../../i18n";
import { Badge, ItemEditor, V, blankLike } from "../primitives";
import { MARK_KEY, asArray, asObject, markOf, usePlan } from "./context";

/**
 * A plan list the doctor can Add to, Edit and Delete from — on local state only.
 * Items are objects (cards) or strings (lines). New items take the keys of the existing ones and
 * start empty: the preview never proposes clinical content.
 */
export function EditableList({
  arrayPath,
  render,
  itemNoun,
  numericKeys = [],
  longKeys = [],
  templateKeys = [],
  strings = false,
  ordered = false,
}: {
  arrayPath: string;
  render: (item: Json, path: string, index: number) => ReactNode;
  itemNoun: string;
  numericKeys?: readonly string[];
  longKeys?: readonly string[];
  templateKeys?: readonly string[];
  strings?: boolean;
  ordered?: boolean;
}) {
  const { t } = useI18n();
  const { plan, editable, update, remove, append } = usePlan();
  const items = asArray(arrayPath.split(".").reduce<Json | undefined>((node, key) => (node && typeof node === "object" ? (node as JsonObject)[key] : undefined), plan));
  const [editing, setEditing] = useState<number | null>(null);
  const [confirming, setConfirming] = useState<number | null>(null);
  const [adding, setAdding] = useState(false);

  const toStringItem = (next: JsonObject) => String(next.text ?? "");
  const Tag = ordered ? "ol" : "ul";

  return (
    <div className="editable">
      {items.length === 0 ? (
        <p className="muted">
          <V p={arrayPath} v={[]} />
        </p>
      ) : (
        <Tag className="items">
          {items.map((item, index) => {
            const path = `${arrayPath}.${index}`;
            const mark = strings ? null : markOf(item);
            return (
              <li key={index} className={`item${mark ? ` item-${mark}` : ""}`}>
                {editing === index ? (
                  <ItemEditor
                    item={strings ? { text: typeof item === "string" ? item : String(item ?? "") } : asObject(item)}
                    numericKeys={numericKeys}
                    longKeys={strings ? ["text"] : longKeys}
                    onCancel={() => setEditing(null)}
                    onSave={(next) => {
                      const value: Json = strings ? toStringItem(next) : { ...next, [MARK_KEY]: mark === "added" ? "added" : "edited" };
                      update(path, value, t("history.editedItem", { item: itemNoun, n: index + 1 }));
                      setEditing(null);
                    }}
                  />
                ) : (
                  <>
                    <div className="item-body">
                      {mark ? <Badge tone="local">{t(mark === "added" ? "edit.addedLocal" : "edit.editedLocal")}</Badge> : null}
                      {render(item, path, index)}
                    </div>
                    {editable ? (
                      <div className="item-actions">
                        {confirming === index ? (
                          <>
                            <span className="confirm-text">{t("edit.confirmDelete", { item: itemNoun })}</span>
                            <button
                              type="button"
                              className="btn btn-danger btn-small"
                              onClick={() => {
                                remove(path, t("history.deletedItem", { item: itemNoun, n: index + 1 }));
                                setConfirming(null);
                              }}
                            >
                              {t("edit.delete")}
                            </button>
                            <button type="button" className="btn btn-small" onClick={() => setConfirming(null)}>
                              {t("edit.keep")}
                            </button>
                          </>
                        ) : (
                          <>
                            <button type="button" className="btn btn-small" onClick={() => setEditing(index)} aria-label={t("edit.editItemAria", { item: itemNoun, n: index + 1 })}>
                              {t("edit.edit")}
                            </button>
                            <button type="button" className="btn btn-small btn-quiet-danger" onClick={() => setConfirming(index)} aria-label={t("edit.deleteItemAria", { item: itemNoun, n: index + 1 })}>
                              {t("edit.delete")}
                            </button>
                          </>
                        )}
                      </div>
                    ) : null}
                  </>
                )}
              </li>
            );
          })}
        </Tag>
      )}
      {editable ? (
        adding ? (
          <div className="item item-adding">
            <ItemEditor
              item={strings ? { text: "" } : blankLike(items[0], templateKeys)}
              numericKeys={numericKeys}
              longKeys={strings ? ["text"] : longKeys}
              onCancel={() => setAdding(false)}
              onSave={(next) => {
                append(arrayPath, strings ? toStringItem(next) : { ...next, [MARK_KEY]: "added" }, t("history.addedItem", { item: itemNoun }));
                setAdding(false);
              }}
            />
          </div>
        ) : (
          <button type="button" className="btn btn-add" onClick={() => setAdding(true)}>
            {t("edit.add", { item: itemNoun })}
          </button>
        )
      ) : null}
    </div>
  );
}
