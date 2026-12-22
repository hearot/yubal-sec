import { defineConfig } from "@playwright/test";
import path from "path";
import os from "node:os";
import { mkdtempSync } from "node:fs";

const ROOT = path.resolve(__dirname, "..");

function serverEnv(name: string, extra: Record<string, string> = {}) {
  const root = mkdtempSync(path.join(os.tmpdir(), "yubal-e2e-" + name + "-"));
  return {
    YUBAL_AUTH: "off",
    YUBAL_ROOT: ROOT,
    YUBAL_DATA: path.join(root, "data"),
    YUBAL_CONFIG: path.join(root, "config"),
    YUBAL_TEMP: path.join(root, "temp"),
    YUBAL_SCHEDULER_ENABLED: "false",
    YUBAL_LOG_LEVEL: "WARNING",
    ...extra,
  };
}

export default defineConfig({
  testDir: "./tests",
  timeout: 15_000,
  retries: 0,
  fullyParallel: false,
  use: {
    headless: true,
    channel: process.env.YUBAL_E2E_CHANNEL,
  },
  projects: [
    {
      name: "default",
      use: { baseURL: "http://127.0.0.1:8900" },
    },
    {
      name: "subfolder",
      use: { baseURL: "http://127.0.0.1:8901/yubal/" },
    },
  ],
  webServer: [
    {
      command: `uv run --package yubal-api uvicorn yubal_api.api.app:app --host 127.0.0.1 --port 8900`,
      url: "http://127.0.0.1:8900/api/health",
      reuseExistingServer: false,
      timeout: 30_000,
      env: serverEnv("default"),
    },
    {
      command: `uv run --package yubal-api uvicorn yubal_api.api.app:app --host 127.0.0.1 --port 8901`,
      url: "http://127.0.0.1:8901/yubal/api/health",
      reuseExistingServer: false,
      timeout: 30_000,
      env: serverEnv("subfolder", { YUBAL_BASE_PATH: "/yubal" }),
    },
  ],
});
