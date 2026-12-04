import { WorkspaceShell } from "@/components/uz/app-shell";
import { DoctorVideoReviewGate } from "@/components/doctor-video-review-gate";
/* The route's own name for the browser tab and the route announcer; the
   heading itself is translated through titleI18nKey. */
export const metadata = { title: "Exercise video review | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      contentWidth="full"
      eyebrow="Exercise registry"
      eyebrowI18nKey="videoReviewEyebrow"
      role="doctor"
      title="Exercise video review"
      titleI18nKey="videoReviewTitle"
    >
      <DoctorVideoReviewGate />
    </WorkspaceShell>
  );
}
