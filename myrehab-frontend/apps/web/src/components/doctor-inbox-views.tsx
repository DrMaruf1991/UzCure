"use client";

/**
 * The doctor's Inbox has two views of different things, kept apart
 * (PAGE-031): Conversations — the messenger with patients — and Alerts and
 * plans — the clinical feed, its severity strip and the plan review queues.
 *
 * The view lives in the URL: `?view=alerts` (or any `?severity=` deep link,
 * which only the alert feed reads) opens the feed; everything else, including
 * `?patient_id=`, opens the messenger. Each view loads only when shown, so
 * one failing never blanks the other.
 */
import { Suspense, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { BellRing, MessagesSquare } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { messengerCopy } from "@/lib/messenger-copy";
import { DoctorMessagesGate } from "@/components/doctor-messages-gate";
import { DoctorInboxGate } from "@/components/doctor-inbox-gate";
import { useInboxUnread } from "@/components/uz/shell/inbox-unread";
import { Tabs } from "@/components/uz/ui/tabs";

type View = "conversations" | "alerts";

function InboxViewsInner() {
  const { lang } = useLanguage();
  const copy = messengerCopy[lang];
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const unread = useInboxUnread();
  // Unread messages, as the messenger last read them (patients + MDT); null
  // until it has, and kept while the feed is shown so the tab does not blink.
  const [messagesUnread, setMessagesUnread] = useState<number | null>(null);
  const view: View = params.get("view") === "alerts" || params.has("severity") ? "alerts" : "conversations";

  const choose = (next: View) => {
    const query = new URLSearchParams();
    // The patient selection belongs to the messenger, the severity filter to
    // the feed; switching view drops the other view's selector.
    if (next === "alerts") query.set("view", "alerts");
    else if (params.get("patient_id")) query.set("patient_id", params.get("patient_id") as string);
    const search = query.toString();
    router.replace(search ? `${pathname}?${search}` : pathname, { scroll: false });
  };

  return (
    <div className="grid gap-section">
      <Tabs
        label={copy.viewsLabel}
        value={view}
        onValueChange={choose}
        items={[
          { value: "conversations", label: copy.viewConversations, icon: <MessagesSquare />, count: messagesUnread && messagesUnread > 0 ? messagesUnread : undefined },
          { value: "alerts", label: copy.viewAlerts, icon: <BellRing />, count: unread.unread && unread.unread > 0 ? unread.unread : undefined },
        ]}
      />
      {view === "conversations" ? <DoctorMessagesGate onUnreadChange={setMessagesUnread} /> : <DoctorInboxGate />}
    </div>
  );
}

export function DoctorInboxViews() {
  return (
    <Suspense fallback={<div className="min-h-24" role="status" aria-busy="true" />}>
      <InboxViewsInner />
    </Suspense>
  );
}
