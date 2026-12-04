"use client";

/**
 * Language and theme controls for the public routes (landing, sign-in).
 *
 * The legacy app carried a language dropdown on sign-in (`.login-langdd`) as
 * well as in the authenticated top bar, because the person choosing a language
 * usually needs to do so BEFORE they can read the sign-in form. Dropping it from
 * the React sign-in page made the product English-only up to the moment of
 * login. This restores it, and pairs it with the theme switch so both controls
 * sit in the same place on every screen in the system.
 */
import { LanguageMenu } from "./language-menu";
import { ThemeToggle } from "./theme-toggle";

export function PublicControls() {
  return (
    <div className="public-controls flex items-center gap-1">
      <LanguageMenu />
      <ThemeToggle />
    </div>
  );
}
