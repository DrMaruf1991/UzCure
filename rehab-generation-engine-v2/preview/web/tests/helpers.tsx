import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { I18nProvider, type UiLocale } from "../src/i18n";

export function renderIn(locale: UiLocale, node: ReactNode) {
  return render(<I18nProvider locale={locale}>{node}</I18nProvider>);
}
