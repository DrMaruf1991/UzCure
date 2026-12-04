"use client";

/**
 * Device-only display preferences: theme and text size. Both live on the
 * document element (the root layout's pre-paint script stamps them before
 * React runs) and in localStorage, and both are read through
 * useSyncExternalStore so every control on the page — the header's theme
 * switch, the Settings page's Appearance tab — stays in step.
 *
 *   theme      "light" | "dark" set data-theme; "system" removes it and the
 *              stylesheet follows prefers-color-scheme.
 *   text size  "" | "large" | "xlarge" set data-font-size, which scales the
 *              root font size, and with it every rem in the workspace.
 */
import { useSyncExternalStore } from "react";

import { STORAGE_KEYS, clearKey, readMigrated, writeKey } from "@/lib/storage-keys";

export type ThemePreference = "light" | "dark" | "system";
export type TextSize = "" | "large" | "xlarge";

const THEME_EVENT = "uzcure:theme";
const TEXT_EVENT = "uzcure:fontsize";

function listen(event: string) {
  return (onChange: () => void) => {
    window.addEventListener(event, onChange);
    window.addEventListener("storage", onChange);
    return () => {
      window.removeEventListener(event, onChange);
      window.removeEventListener("storage", onChange);
    };
  };
}

const subscribeText = listen(TEXT_EVENT);

/* "System" follows the device, so the device switching counts as a change. */
function subscribeTheme(onChange: () => void) {
  const stop = listen(THEME_EVENT)(onChange);
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  const systemChanged = () => {
    // The system palette changes through CSS, bypassing setThemePreference.
    // Apply its same repaint guard before consumers resolve the new palette.
    const explicit = document.documentElement.getAttribute("data-theme");
    if (explicit !== "light" && explicit !== "dark") holdTransitions();
    onChange();
  };
  media.addEventListener("change", systemChanged);
  return () => {
    stop();
    media.removeEventListener("change", systemChanged);
  };
}

/** The theme actually painted: data-theme, or the system's when unset. */
function readResolvedTheme(): "light" | "dark" {
  const attribute = document.documentElement.getAttribute("data-theme");
  if (attribute === "light" || attribute === "dark") return attribute;
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function readThemePreference(): ThemePreference {
  const stored = readMigrated(STORAGE_KEYS.theme);
  return stored === "light" || stored === "dark" ? stored : "system";
}

function readTextSize(): TextSize {
  const stored = readMigrated(STORAGE_KEYS.fontSize);
  return stored === "large" || stored === "xlarge" ? stored : "";
}

export function useResolvedTheme(): "light" | "dark" | null {
  return useSyncExternalStore(subscribeTheme, readResolvedTheme, () => null);
}

export function useThemePreference(): ThemePreference | null {
  return useSyncExternalStore(subscribeTheme, readThemePreference, () => null);
}

export function useTextSize(): TextSize | null {
  return useSyncExternalStore(subscribeText, readTextSize, () => null);
}

/** Returns false when the browser refused to store it (it still applies now). */
/* Colours change in one frame: transitions are held off while the switch
   paints (the `data-theme-switching` rule in uzcure-theme.css), otherwise
   parts with a colour transition fade across while the rest has switched. */
function holdTransitions() {
  const root = document.documentElement;
  root.setAttribute("data-theme-switching", "");
  requestAnimationFrame(() => requestAnimationFrame(() => root.removeAttribute("data-theme-switching")));
}

export function setThemePreference(next: ThemePreference): boolean {
  let stored = true;
  holdTransitions();
  if (next === "system") {
    document.documentElement.removeAttribute("data-theme");
    clearKey(STORAGE_KEYS.theme);
  } else {
    document.documentElement.setAttribute("data-theme", next);
    stored = writeKey(STORAGE_KEYS.theme, next);
  }
  window.dispatchEvent(new Event(THEME_EVENT));
  return stored;
}

export function setTextSize(next: TextSize): boolean {
  let stored = true;
  if (next) {
    document.documentElement.setAttribute("data-font-size", next);
    stored = writeKey(STORAGE_KEYS.fontSize, next);
  } else {
    document.documentElement.removeAttribute("data-font-size");
    clearKey(STORAGE_KEYS.fontSize);
  }
  window.dispatchEvent(new Event(TEXT_EVENT));
  return stored;
}
