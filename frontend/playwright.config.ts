import { defineConfig } from "@playwright/test";
const live = process.env.ATLAS_LIVE === "1";
export default defineConfig({
  testDir: "tests",
  testMatch: live ? "live.spec.ts" : "browser.spec.ts",
  timeout: 120000,
  reporter: "line",
  use: {
    baseURL: live ? "http://127.0.0.1:18473" : "http://127.0.0.1:4173",
    channel: process.platform === "win32" ? "msedge" : undefined,
  },
  webServer: live
    ? undefined
    : {
        command: "vite preview --host 127.0.0.1 --strictPort",
        url: "http://127.0.0.1:4173/workspace/",
      },
});
