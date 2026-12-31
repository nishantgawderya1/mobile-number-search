import { defineConfig } from "@playwright/test";

const url = "http://127.0.0.1:8137";
export default defineConfig({
  testDir: "./tests",
  fullyParallel: false,
  workers: 1,
  use: {
    baseURL: url,
    channel: process.env.E2E_BROWSER || undefined,
    trace: "retain-on-failure",
  },
  webServer: {
    command: `"${process.env.E2E_PYTHON || "python"}" -m frontend.tests.serve`,
    cwd: "..",
    url: url + "/health",
    reuseExistingServer: false,
    timeout: 30_000,
  },
});
