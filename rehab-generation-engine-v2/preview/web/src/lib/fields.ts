import type { Json, JsonObject } from "../fixtures";

/** Keys the preview adds to its own local copy of the plan; never part of the engine's result. */
export const LOCAL_KEY_PREFIX = "__preview_";

export function isLocalKey(key: string): boolean {
  return key.startsWith(LOCAL_KEY_PREFIX);
}

export interface Leaf {
  path: string;
  value: Json;
}

/** Every leaf of a JSON value: scalars, and empty arrays/objects (an empty list is a stated fact). */
export function leafPaths(value: Json, prefix = ""): Leaf[] {
  const out: Leaf[] = [];
  const walk = (node: Json, path: string) => {
    if (Array.isArray(node)) {
      if (node.length === 0) out.push({ path, value: node });
      node.forEach((item, index) => walk(item, path ? `${path}.${index}` : String(index)));
      return;
    }
    if (node !== null && typeof node === "object") {
      const keys = Object.keys(node).filter((key) => !isLocalKey(key));
      if (keys.length === 0) out.push({ path, value: node });
      for (const key of keys) walk(node[key], path ? `${path}.${key}` : key);
      return;
    }
    out.push({ path, value: node });
  };
  walk(value, prefix);
  return out;
}

/** `*` matches one segment; a trailing `**` matches the rest (zero or more segments). */
export function matchesPattern(pattern: string, path: string): boolean {
  const p = pattern.split(".");
  const s = path.split(".");
  for (let i = 0; i < p.length; i += 1) {
    if (p[i] === "**" && i === p.length - 1) return s.length >= i;
    if (i >= s.length) return false;
    if (p[i] !== "*" && p[i] !== s[i]) return false;
  }
  return p.length === s.length;
}

export function matchesAny(patterns: readonly string[], path: string): boolean {
  return patterns.some((pattern) => matchesPattern(pattern, path));
}

// ── immutable path edits on the local copy ──────────────────────────────────────────────────────

function segments(path: string): (string | number)[] {
  return path === "" ? [] : path.split(".").map((part) => (/^\d+$/.test(part) ? Number(part) : part));
}

export function getAt(root: Json, path: string): Json | undefined {
  let node: Json | undefined = root;
  for (const key of segments(path)) {
    if (node === null || typeof node !== "object") return undefined;
    node = Array.isArray(node) ? node[key as number] : (node as JsonObject)[key as string];
  }
  return node;
}

export function setAt(root: Json, path: string, value: Json): Json {
  const keys = segments(path);
  const go = (node: Json, depth: number): Json => {
    if (depth === keys.length) return value;
    const key = keys[depth];
    if (Array.isArray(node)) {
      const copy = [...node];
      copy[key as number] = go(node[key as number], depth + 1);
      return copy;
    }
    const base = node !== null && typeof node === "object" ? node : {};
    return { ...base, [key]: go((base as JsonObject)[key as string] ?? null, depth + 1) };
  };
  return go(root, 0);
}

export function removeAt(root: Json, path: string): Json {
  const keys = segments(path);
  const last = keys[keys.length - 1];
  const parentPath = keys.slice(0, -1).join(".");
  const parent = getAt(root, parentPath);
  if (Array.isArray(parent)) return setAt(root, parentPath, parent.filter((_, index) => index !== last));
  if (parent !== null && typeof parent === "object" && parent !== undefined) {
    const copy = { ...(parent as JsonObject) };
    delete copy[last as string];
    return setAt(root, parentPath, copy);
  }
  return root;
}

export function appendAt(root: Json, arrayPath: string, item: Json): Json {
  const list = getAt(root, arrayPath);
  return setAt(root, arrayPath, [...(Array.isArray(list) ? list : []), item]);
}
