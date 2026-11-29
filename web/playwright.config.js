import { defineConfig } from "@playwright/test";
import { fileURLToPath } from "node:url";

const python = process.env.HARNESS_PYTHON || "python";
const port = process.env.HARNESS_TEST_PORT || "8126";
const server = `http://127.0.0.1:${port}`;
export default defineConfig({
  testDir: "./tests",
  timeout: 90_000,
  expect: { timeout: 45_000 },
  use: {
    baseURL: server,
    browserName: "chromium",
    launchOptions: process.env.HARNESS_BROWSER_PATH ? { executablePath: process.env.HARNESS_BROWSER_PATH } : {},
  },
  webServer: process.env.HARNESS_EXTERNAL_TEST_SERVER ? undefined : {
    command: `"${python}" -m scripts.harness_test_server ${port}`,
    cwd: fileURLToPath(new URL("..", import.meta.url)),
    url: `${server}/health`,
    timeout: 25_000,
    reuseExistingServer: false,
  },
});
