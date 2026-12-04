/**
 * Zoom's ready-made video UI (Video SDK UI Toolkit), loaded from Zoom's CDN on
 * first use and pinned by Subresource Integrity.
 *
 * Not an npm dependency: the package declares React 18 peers and this app runs
 * React 19, but its dist bundle is self-contained (it carries its own React), so
 * the bundle is what is loaded. These bytes equal the npm tarball's
 * dist/videosdk-ui-toolkit.min.umd.js (sha384 compared 2026-09-24). A toolkit
 * already on the page is reused, never loaded twice.
 */
export const ZOOM_TOOLKIT_VERSION = "2.5.0-1";
const BASE = `https://source.zoom.us/uitoolkit/${ZOOM_TOOLKIT_VERSION}`;
const SCRIPT_INTEGRITY = "sha384-oJ0YTmt7ZfdobmkzlZ1q8A4hZz/1Kr9z6eEgNPI0LZv6Os3nxNPppvM6hmXW+Zqu";
const STYLE_INTEGRITY = "sha384-d5lsa3BkpSQPvJgoV4mG0sSA1TPBds4mlF1q11J+fCXhRcsoPghzq2Tu5sR6hzHB";

export type ZoomToolkitConfig = {
  videoSDKJWT: string;
  sessionName: string;
  userName: string;
  featuresOptions: Record<string, { enable: boolean } & Record<string, unknown>>;
};

export type ZoomToolkit = {
  joinSession(container: HTMLElement, config: ZoomToolkitConfig): Promise<void>;
  closeSession(container?: HTMLElement): Promise<void>;
  onSessionClosed(callback: () => void): void;
  offSessionClosed(callback: () => void): void;
};

declare global {
  interface Window {
    UIToolkit?: ZoomToolkit;
  }
}

let loading: Promise<ZoomToolkit> | null = null;

export function loadZoomToolkit(): Promise<ZoomToolkit> {
  if (window.UIToolkit) return Promise.resolve(window.UIToolkit);
  if (loading) return loading;
  loading = new Promise<ZoomToolkit>((resolve, reject) => {
    const style = document.createElement("link");
    style.rel = "stylesheet";
    style.href = `${BASE}/videosdk-ui-toolkit.css`;
    style.integrity = STYLE_INTEGRITY;
    style.crossOrigin = "anonymous";
    document.head.appendChild(style);

    const script = document.createElement("script");
    script.src = `${BASE}/videosdk-ui-toolkit.min.umd.js`;
    script.integrity = SCRIPT_INTEGRITY;
    script.crossOrigin = "anonymous";
    script.async = true;
    script.onload = () => (window.UIToolkit ? resolve(window.UIToolkit) : reject(new Error("zoom toolkit missing")));
    script.onerror = () => {
      script.remove();
      style.remove();
      loading = null; // the next Join retries instead of inheriting this failure
      reject(new Error("zoom toolkit failed to load"));
    };
    document.head.appendChild(script);
  });
  return loading;
}
