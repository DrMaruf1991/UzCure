import { expect, test } from "@playwright/test";

import { apiFetch } from "../src/lib/api";

test("a fresh workspace tab stores the session-context CSRF token before mutation", async ({ page }) => {
/* Intercepted by PATH, never by origin: `NEXT_PUBLIC_API_BASE_URL` lives in the
   dev server's env and not in the Playwright process, so an origin-bound
   pattern registers against the fallback host, no mock ever fires, the page
   makes real unauthenticated requests and renders "Sign in to continue" - the
   assertions below are then never reached rather than failing. */
  let mutationCsrf: string | null = null;
  await page.route('**/api/**', async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^\/api/, "");
    const json = (body: unknown) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    if (path === "/auth/session-context") {
      return json({
        role: "doctor",
        user_id: 1,
        current_clinic_slug: "qa",
        workspace_read_only: false,
        csrf_token: "fresh-tab-token",
      });
    }
    if (path === "/doctor-patient/my") return json([{ patient_id: 42, name: "Existing Patient" }]);
    if (path === "/plans/jobs") return json({ items: [] });
    if (path === "/patients") {
      mutationCsrf = route.request().headers()["x-csrf-token"] ?? null;
      return json({ patient_id: 171 });
    }
    return route.fulfill({ status: 404, body: "{}" });
  });

  await page.goto("/dashboard/composer", { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: "Register new patient" }).click();
  await page.getByRole("textbox", { name: "Full name" }).fill("Fresh Tab Patient");
  await page.getByRole("button", { name: "Register and assign" }).click();

  await expect.poll(() => mutationCsrf).toBe("fresh-tab-token");
});

test("a same-origin deployment can echo the readable CSRF cookie on mutations", async () => {
  const descriptors = {
    document: Object.getOwnPropertyDescriptor(globalThis, "document"),
    fetch: Object.getOwnPropertyDescriptor(globalThis, "fetch"),
    window: Object.getOwnPropertyDescriptor(globalThis, "window"),
  };
  let capturedHeaders: Headers | undefined;

  Object.defineProperty(globalThis, "window", {
    configurable: true,
    value: {
      clearTimeout: () => undefined,
      localStorage: { getItem: () => null, removeItem: () => undefined, setItem: () => undefined },
      sessionStorage: { getItem: () => null, removeItem: () => undefined, setItem: () => undefined },
      setTimeout: () => 1,
    },
  });
  Object.defineProperty(globalThis, "document", {
    configurable: true,
    /* What apiFetch reads from the page: the readable CSRF cookie, and the
       rendered locale on <html lang> (api.ts Accept-Language). */
    value: { cookie: "mr_csrf=signed-cookie-token", documentElement: { lang: "ru" } },
  });
  Object.defineProperty(globalThis, "fetch", {
    configurable: true,
    value: async (_url: string, init?: RequestInit) => {
      capturedHeaders = new Headers(init?.headers);
      return new Response("{}", { status: 200 });
    },
  });

  try {
    await apiFetch("/patients", { method: "POST" });
    expect(capturedHeaders?.get("X-CSRF-Token")).toBe("signed-cookie-token");
    // The request asks for the language the page is rendered in.
    expect(capturedHeaders?.get("Accept-Language")).toBe("ru");
  } finally {
    for (const [key, descriptor] of Object.entries(descriptors)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else Reflect.deleteProperty(globalThis, key);
    }
  }
});
