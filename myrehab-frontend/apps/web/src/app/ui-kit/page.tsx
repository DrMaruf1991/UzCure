import type { Metadata } from "next";

import { CorpusPage } from "@/components/corpus-page";

import { KitGallery } from "./kit-gallery";

export const metadata: Metadata = {
  title: "UzCure | Component kit",
  robots: { index: false, follow: false },
};

/** The Align UI component kit reference (see kit-gallery.tsx). No session, no data. */
export default function UiKitPage() {
  return (
    <div className="uz-app">
      <CorpusPage>
        <KitGallery />
      </CorpusPage>
    </div>
  );
}
