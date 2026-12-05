import { defineConfig } from "@playwright/test";

// Real Google Chrome with its sandbox on (never the bundled Chromium, never --no-sandbox).
export default defineConfig({
  testDir: "test/browser",
  globalSetup: "./test/browser/global-setup.ts",
  // The mocks hold per-test state: one worker, tests in order.
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  timeout: 30_000,
  use: {
    channel: "chrome",
    headless: true,
    launchOptions: { chromiumSandbox: true },
    trace: "retain-on-failure",
  },
});
