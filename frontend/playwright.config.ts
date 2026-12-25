import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { defineConfig } from "@playwright/test";

const backend = resolve(import.meta.dirname, "../backend");
// CI has no .venv, so it sets E2E_PYTHON.
const python = process.env.E2E_PYTHON ?? resolve(backend, ".venv/bin/python");

// Playwright loads this file again in each worker, which inherits these: create them only once.
process.env.E2E_PORT ??= execFileSync(python, [
  "-c",
  "import socket; s = socket.socket(); s.bind(('127.0.0.1', 0)); print(s.getsockname()[1])",
]).toString().trim();
process.env.E2E_PASSWORD ??= `E2e!${randomUUID()}`;
if (!process.env.E2E_DB_DIR) {
  const dir = mkdtempSync(join(tmpdir(), "surge-e2e-"));
  process.env.E2E_DB_DIR = dir;
  process.on("exit", () => rmSync(dir, { recursive: true, force: true }));
}
const url = `http://127.0.0.1:${process.env.E2E_PORT}`;

export default defineConfig({
  testDir: "./e2e",
  workers: 1,
  use: {
    baseURL: url,
    trace: "retain-on-failure",
    // Only the local server: a slow answer from Google Fonts once held a page load for 30 seconds.
    launchOptions: { args: ["--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"] },
  },
  webServer: {
    command: `"${python}" -m uvicorn app.main:app --host 127.0.0.1 --port ${process.env.E2E_PORT}`,
    cwd: backend,
    url: `${url}/api/health`,
    reuseExistingServer: false,
    env: {
      ENVIRONMENT: "development",
      DATABASE_URL: `sqlite:///${process.env.E2E_DB_DIR}/e2e.db`,
      SEED_DEMO_DATA: "true",
      DEMO_SEED_PASSWORD: process.env.E2E_PASSWORD,
      FRONTEND_DIST_DIR: resolve(import.meta.dirname, "dist"),
      COOKIE_SECURE: "false",
    },
  },
});
