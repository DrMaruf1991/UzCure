"use client";

/**
 * Light/dark switch, shared by the workspace shell and the public routes.
 *
 * The document element is the source of truth: the pre-paint script in the root
 * layout stamps `data-theme` before React runs. lib/device-preferences reads
 * it through useSyncExternalStore, so this switch and the Settings page's
 * theme choice never disagree.
 */
import { Moon, Sun } from "lucide-react";

import { cn } from "@/lib/utils";
import { useLanguage } from "@/lib/i18n";
import { setThemePreference, useResolvedTheme } from "@/lib/device-preferences";

export function ThemeToggle({ className }: { className?: string }) {
  const theme = useResolvedTheme();
  const { t } = useLanguage();
  const isDark = theme === "dark";
  const label = isDark ? t("settingsThemeLight", "Light mode") : t("settingsThemeDark", "Dark mode");
  return (
    <button
      type="button"
      onClick={() => setThemePreference(isDark ? "light" : "dark")}
      aria-label={label}
      title={label}
      className={cn(
        "grid size-10 place-content-center rounded-[10px] text-muted-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground",
        className,
      )}
    >
      {isDark ? <Sun aria-hidden="true" className="size-5" /> : <Moon aria-hidden="true" className="size-5" />}
    </button>
  );
}
