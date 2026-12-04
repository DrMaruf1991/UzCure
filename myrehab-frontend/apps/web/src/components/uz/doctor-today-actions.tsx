"use client";

import { Plus } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { LinkButton } from "./primitives";

/** Today's route actions: the one committing action a doctor starts from here. */
export function DoctorTodayActions() {
  const { t } = useLanguage();
  return (
    <LinkButton href="/dashboard/composer" variant="primary">
      <Plus aria-hidden="true" className="size-5" />
      {t("mobComposer", "New plan")}
    </LinkButton>
  );
}
