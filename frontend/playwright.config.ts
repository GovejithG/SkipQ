import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const frontend = "http://127.0.0.1:5177";
const backend = "http://127.0.0.1:8017";
process.env.SKIPQ_E2E_DB ??= join(mkdtempSync(join(tmpdir(), "skipq-e2e-")), "skipq.db");
const python = process.platform === "win32" ? "../.venv/Scripts/python.exe" : "../.venv/bin/python";

export default defineConfig({
  testDir: "./e2e",
  testMatch: "**/*.e2e.ts",
  workers: 1,
  timeout: 60_000,
  use: {
    baseURL: frontend,
    channel: process.env.SKIPQ_E2E_BROWSER_CHANNEL,
    launchOptions: { args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"] },
  },
  webServer: [
    { command: `"${python}" e2e_backend.py`, cwd: "../backend", url: `${backend}/healthz`, reuseExistingServer: false },
    { command: "node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5177 --strictPort", url: frontend,
      env: { SKIPQ_DEV_API_URL: backend, SKIPQ_DEV_TLS_CERT: "", SKIPQ_DEV_TLS_KEY: "" }, reuseExistingServer: false },
  ],
});
