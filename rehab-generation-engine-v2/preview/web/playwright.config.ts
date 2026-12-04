import { defineConfig } from "@playwright/test";

// Google Chrome (channel "chrome"), one worker, the preview's own Vite server. Playwright launches and
// closes its own browser instance with a temporary profile; the user's Chrome is never touched.
const port = Number(process.env.PREVIEW_PORT ?? 5199);

export default defineConfig({
  testDir: "e2e",
  workers: 1,
  fullyParallel: false,
  timeout: 120_000,
  reporter: [["list"]],
  use: {
    channel: "chrome",
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    headless: true,
  },
  webServer: {
    command: `npx vite --host 127.0.0.1 --port ${port} --strictPort`,
    url: `http://127.0.0.1:${port}`,
    reuseExistingServer: false,
    timeout: 120_000,
  },
});
