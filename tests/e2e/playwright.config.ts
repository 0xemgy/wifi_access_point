// End-to-end tests: real backend (mock hardware) serving the built frontend, driven by Chromium.
// Prerequisites: `npm run build` in frontend/, backend installed (`pip install -e backend`).
// E2E_PYTHON selects the Python interpreter (default: "python").
import { defineConfig, devices } from "@playwright/test";
import os from "node:os";
import path from "node:path";

const port = Number(process.env.E2E_PORT ?? 18080);
const dataDir = path.join(os.tmpdir(), `wap-e2e-${process.pid}-${Date.now()}`);
const python = process.env.E2E_PYTHON ?? "python";

export default defineConfig({
  testDir: "./specs",
  fullyParallel: false,
  workers: 1,
  retries: 0, // tests build on each other (serial); a retry would start from a modified state
  timeout: 60_000,
  reporter: [
    ["list"],
    ["junit", { outputFile: "test-results/junit-e2e.xml" }],
    ["html", { open: "never", outputFolder: "playwright-report" }],
  ],
  use: { baseURL: `http://127.0.0.1:${port}`, trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] }, grepInvert: /@mobile/ },
    { name: "mobile", use: { ...devices["Pixel 7"] }, grep: /@mobile/, dependencies: ["desktop"] },
  ],
  webServer: {
    command: `"${python}" -m wap.server`,
    cwd: path.resolve(import.meta.dirname, "../../backend"),
    url: `http://127.0.0.1:${port}/api/v1/healthz`,
    reuseExistingServer: false,
    timeout: 60_000,
    env: {
      WAP_MODE: "mock",
      WAP_DATA_DIR: dataDir,
      WAP_PORT: String(port),
      WAP_HOST: "127.0.0.1",
      WAP_CONFIG: path.join(dataDir, "none.toml"),
      WAP_FRONTEND_DIST: path.resolve(import.meta.dirname, "../../frontend/dist"),
    },
  },
});
