/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The fixtures live one level up (preview/fixtures); they are imported, never fetched.
export default defineConfig({
  plugins: [react()],
  server: { port: 5199, strictPort: true, fs: { allow: [".."] } },
  preview: { port: 5199, strictPort: true },
  // The four engine fixtures (~380 kB of recorded output) are bundled on purpose: nothing is fetched.
  build: { chunkSizeWarningLimit: 1200 },
  test: {
    environment: "jsdom",
    include: ["tests/**/*.test.ts", "tests/**/*.test.tsx"],
    setupFiles: ["tests/setup.ts"],
    pool: "forks",
    maxWorkers: 1,
  },
});
