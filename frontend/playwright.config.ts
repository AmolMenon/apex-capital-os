import { defineConfig, devices } from "@playwright/test";

/**
 * Phase 0 smoke test: real browser, real backend (APP_ENV=test so the LLM is the
 * deterministic test provider), real Next.js production build.
 * Start both servers first (see .github/workflows/ci.yml), or set E2E_BASE_URL.
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL || "http://localhost:3000",
    trace: "off",
    ...devices["Desktop Chrome"],
    // Optional: use a pre-installed Chromium instead of `npx playwright install`.
    launchOptions: process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH } : {},
  },
});
