"use client";

import { useEffect, useRef, useState } from "react";
import { PhoneOff } from "lucide-react";

import { Button } from "@/components/uz/primitives";
import { WbCard, WbHeader } from "@/components/uz/workbench";
import { useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { loadZoomToolkit, type ZoomToolkit } from "@/lib/zoom-toolkit";

export type MdtCall = { token: string; sessionName: string; displayName: string };

/** One doctor's seat in a case's Zoom call; unmounting it leaves the call. */
export function MdtVideoCall({ call, onLeave }: { call: MdtCall; onLeave: () => void }) {
  const { t } = useLanguage();
  const container = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<"loading" | "live" | "failed">("loading");

  useEffect(() => {
    let cancelled = false;
    let listening = false;
    let toolkit: ZoomToolkit | null = null;
    const element = container.current;
    const closed = () => onLeave();
    loadZoomToolkit()
      .then(async (loaded) => {
        if (cancelled || !element) return;
        toolkit = loaded;
        await loaded.joinSession(element, {
          videoSDKJWT: call.token,
          sessionName: call.sessionName,
          userName: call.displayName,
          featuresOptions: {
            // No preview screen: joinSession waits for it and rejects ("Timed out waiting for
            // session to join") while a doctor is still on it. Devices are chosen in-call.
            preview: { enable: false },
            video: { enable: true },
            audio: { enable: true },
            share: { enable: true },
            users: { enable: true },
            settings: { enable: true },
            leave: { enable: true },
            chat: { enable: false, enableEmoji: false },
            invite: { enable: false },
            recording: { enable: false },
            phone: { enable: false },
            feedback: { enable: false },
          },
        });
        // Unmounted while the join was still connecting: the cleanup's close ran before
        // there was a session to close, so leave now or the doctor stays in the call unseen.
        if (cancelled) {
          await loaded.closeSession(element);
          return;
        }
        // Only now: the toolkit throws "UIToolkit config is required" for a listener
        // registered before joinSession, which is how every staging call failed to open.
        loaded.onSessionClosed(closed);
        listening = true;
        setState("live");
      })
      .catch(() => {
        if (!cancelled) setState("failed");
      });
    return () => {
      cancelled = true;
      if (toolkit) {
        if (listening) toolkit.offSessionClosed(closed);
        void toolkit.closeSession(element ?? undefined).catch(() => undefined);
      }
    };
  }, [call.token, call.sessionName, call.displayName, onLeave]);

  return (
    <WbCard aria-label={t("mdtCallTitle", "Consilium call")} data-testid="mdt-video-call">
      <WbHeader
        actions={
          <Button onClick={onLeave} size="sm" variant="danger-outline">
            <PhoneOff aria-hidden="true" className="size-4" />
            {t("mdtCallLeave", "Leave the call")}
          </Button>
        }
        description={
          state === "loading" ? (
            t("mdtCallLoading", "Loading the video…")
          ) : state === "failed" ? (
            <span className="text-danger" role="alert">
              {t("mdtCallLoadFailed", "The video could not load in this browser.")}
            </span>
          ) : undefined
        }
        leading={<span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", state === "live" ? "bg-success-solid" : state === "failed" ? "bg-danger-solid" : "bg-warning-solid")} />}
        title={t("mdtCallTitle", "Consilium call")}
      />
      {/* The toolkit draws the whole call into this box; it stays mounted while
          the join connects so the SDK has somewhere to render. */}
      <div className="p-panel" hidden={state === "failed"}>
        <div className="h-[min(35rem,70dvh)] w-full overflow-hidden rounded-lg bg-strong" ref={container} />
      </div>
    </WbCard>
  );
}
