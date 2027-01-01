import { defineConfig, devices } from "@playwright/test";
export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60000,
  expect: { timeout: 15000 },
  grepInvert:
    /real local QAOA|real no-feasible-sample and timeout|real cancellation releases|fixture reference follows current input/,
  reporter: [
    ["list"],
    ["junit", { outputFile: `${process.env.QWS_EVIDENCE_DIR}/browser.xml` }],
  ],
  outputDir: process.env.QWS_BROWSER_OUTPUT,
  use: { baseURL: "http://127.0.0.1:5173", trace: "retain-on-failure" },
  projects: [
    {
      name: "chromium-local",
      use: {
        ...devices["Desktop Chrome"],
        launchOptions: { executablePath: process.env.QWS_BROWSER_EXECUTABLE },
      },
    },
  ],
  webServer: [
    {
      command: `${process.env.QWS_PYTHON ?? "python"} -m uvicorn browser_app:app --host 127.0.0.1 --port 8000 --workers 1`,
      url: "http://127.0.0.1:8000/api/health",
      reuseExistingServer: false,
      timeout: 30000,
    },
    {
      command:
        "node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5173 --strictPort --configLoader native",
      url: "http://127.0.0.1:5173",
      reuseExistingServer: false,
      timeout: 30000,
    },
  ],
});
