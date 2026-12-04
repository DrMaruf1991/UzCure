"use client";

/**
 * Unsaved-change protection for a form the shell can navigate away from.
 *
 * While `dirty` is true: closing or reloading the tab raises the browser's own
 * prompt, and an in-app link click (sidebar, breadcrumb, row action) is held
 * behind an in-page dialog that names what would be lost and offers to stay or
 * leave. Nothing is intercepted once the form is saved or cleared. The MDT
 * "create case conference" form carried ten fields with no protection at all;
 * the composer already persists its draft, so it does not need this.
 */
import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { useRouter } from "next/navigation";

import { useLanguage } from "@/lib/i18n";
import { Button } from "./primitives";
import { Modal } from "./ui/modal";

export function UnsavedChangesGuard({ dirty, what }: { dirty: boolean; what: string }) {
  const { t } = useLanguage();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [pendingHref, setPendingHref] = useState<string | null>(null);
  const pendingElement = useRef<HTMLElement | null>(null);
  const armedRef = useRef(false);
  const dirtyRef = useRef(dirty);
  useEffect(() => {
    dirtyRef.current = dirty;
  }, [dirty]);

  useEffect(() => {
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (!dirtyRef.current) return;
      event.preventDefault();
      // Modern browsers ignore the text and show their own wording.
      event.returnValue = "";
    };
    const onClick = (event: MouseEvent) => {
      if (!dirtyRef.current || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const target = event.target as Element | null;
      // Controls that leave the page without an href (the shell's sign-out)
      // declare it; the guard holds them the same way and replays the click.
      const leaver = target?.closest?.("[data-leaves-page]") as HTMLElement | null;
      if (leaver && !leaver.closest("dialog")) {
        event.preventDefault();
        event.stopPropagation();
        pendingElement.current = leaver;
        setPendingHref(null);
        setOpen(true);
        return;
      }
      const anchor = target?.closest?.("a[href]") as HTMLAnchorElement | null;
      if (!anchor || anchor.target === "_blank" || anchor.hasAttribute("download")) return;
      const url = new URL(anchor.href, window.location.href);
      if (url.origin !== window.location.origin) return;
      if (url.pathname === window.location.pathname && url.search === window.location.search) return;
      event.preventDefault();
      event.stopPropagation();
      setPendingHref(url.pathname + url.search + url.hash);
      setOpen(true);
    };
    // The browser's Back button: while dirty, a sentinel history entry sits on
    // top of the page; popping it opens the dialog instead of leaving, and the
    // sentinel is put back until the user decides.
    const onPopState = () => {
      if (!dirtyRef.current) return;
      window.history.pushState({ uzUnsavedGuard: true }, "");
      pendingElement.current = null;
      setPendingHref("__back__");
      setOpen(true);
    };
    window.addEventListener("beforeunload", beforeUnload);
    document.addEventListener("click", onClick, true);
    window.addEventListener("popstate", onPopState);
    return () => {
      window.removeEventListener("beforeunload", beforeUnload);
      document.removeEventListener("click", onClick, true);
      window.removeEventListener("popstate", onPopState);
    };
  }, []);

  useEffect(() => {
    if (dirty && !armedRef.current) {
      window.history.pushState({ uzUnsavedGuard: true }, "");
      armedRef.current = true;
    }
  }, [dirty]);

  const stay = () => {
    setOpen(false);
    setPendingHref(null);
  };
  const leave = () => {
    const href = pendingHref;
    const element = pendingElement.current;
    // Closed synchronously, as the native close() was, so the page is no
    // longer inert when the held click or navigation is replayed below.
    flushSync(() => {
      setOpen(false);
      setPendingHref(null);
    });
    pendingElement.current = null;
    dirtyRef.current = false;
    armedRef.current = false;
    if (href === "__back__") {
      // Two entries back: past the sentinel and the page itself.
      window.history.go(-2);
      return;
    }
    if (element) {
      element.click();
      return;
    }
    if (href) router.push(href);
  };

  /* The kit Modal on the native <dialog>: Escape stays (onClose), the scrim
     does not dismiss — staying is only ever an explicit choice or Escape, as
     before — and there is no close icon beside the two named choices. No
     header icon disc: the title and the two choices say what is at stake. */
  return (
    <Modal
      open={open}
      onClose={stay}
      title={t("unsavedChangesTitle", "Leave without saving?")}
      titleId="unsaved-changes-title"
      describedBy="unsaved-changes-body"
      dismissOnBackdrop={false}
      hideClose
      footer={
        <>
          <Button size="sm" variant="secondary" onClick={leave}>
            {t("unsavedChangesLeave", "Leave and discard")}
          </Button>
          <Button size="sm" variant="primary" onClick={stay} data-autofocus="">
            {t("unsavedChangesStay", "Stay and keep editing")}
          </Button>
        </>
      }
    >
      <p id="unsaved-changes-body" className="text-paragraph-sm text-muted-foreground">
        {t("unsavedChangesBody", "{what} has not been saved. If you leave now, what you entered is lost.").replace("{what}", what)}
      </p>
    </Modal>
  );
}
