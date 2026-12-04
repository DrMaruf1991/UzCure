import { ShieldCheck } from "lucide-react";

import { DashboardGate } from "@/components/dashboard-gate";
import { DashboardRouteBody, DashboardRouteEyebrow, DashboardRouteTitle } from "@/components/dashboard-route-heading";
import { Doorway } from "@/components/uz/doorway";

// The route is the role dispatcher, so it wears the Doorway frame (brand bar,
// one centred card on the workspace ground): the route heading in the card's
// header, then the gate's state in its body. Doorway mounts `uz-app` —
// REQUIRED, not cosmetic: DashboardGate renders token-styled workspace
// states, and outside `.uz-app` they took the dark foreground over the light
// ground (measured 1.07:1 in dark mode on production before `uz-app` was
// added here).
export default function DashboardPage() {
  return (
    <Doorway
      titleId="dashboard-title"
      icon={<ShieldCheck />}
      eyebrow={<DashboardRouteEyebrow />}
      title={<DashboardRouteTitle />}
      description={<DashboardRouteBody />}
    >
      <section aria-labelledby="dashboard-title" className="grid gap-4">
        <DashboardGate />
      </section>
    </Doorway>
  );
}
