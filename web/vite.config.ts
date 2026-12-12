import { execSync } from "child_process";
import { readFileSync } from "fs";
import { resolve } from "path";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

function getVersion(): string {
  if (process.env.VITE_VERSION) return process.env.VITE_VERSION;
  try {
    // Only the tags of yubal-sec itself: not ext-v… of the extension
    return execSync('git describe --tags --match "v[0-9]*" --always', {
      encoding: "utf-8",
      stdio: ["ignore", "pipe", "ignore"],
    }).trim();
  } catch {
    // No git, as in the builds of Docker Compose: the version of yubal the
    // source is based on, the way the releases of yubal-sec show it
    const pkg = JSON.parse(
      readFileSync(resolve(import.meta.dirname, "package.json"), "utf-8"),
    ) as { version: string };
    return `v${pkg.version}-sec`;
  }
}

function getCommitSha(): string {
  if (process.env.VITE_COMMIT_SHA) return process.env.VITE_COMMIT_SHA;
  try {
    return execSync("git rev-parse --short HEAD", {
      encoding: "utf-8",
    }).trim();
  } catch {
    return "dev";
  }
}

function isRelease(): boolean {
  if (process.env.VITE_IS_RELEASE !== undefined) {
    return process.env.VITE_IS_RELEASE === "true";
  }
  try {
    execSync('git describe --tags --match "v[0-9]*" --exact-match HEAD', {
      stdio: "ignore",
    });
    return true;
  } catch {
    return false;
  }
}

export default defineConfig({
  base: "./",
  resolve: {
    alias: {
      "@": resolve(import.meta.dirname, "src"),
    },
  },
  define: {
    __VERSION__: JSON.stringify(getVersion()),
    __COMMIT_SHA__: JSON.stringify(getCommitSha()),
    __IS_RELEASE__: isRelease(),
  },
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: `http://localhost:${process.env.YUBAL_API_PORT ?? "8000"}`,
        // Keep the Host header of the browser: the API only takes requests
        // whose Origin matches it (see OriginGuardMiddleware).
        changeOrigin: false,
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: true,
    chunkSizeWarningLimit: 800,
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: "vendor-react",
              test: /node_modules[\\/]react/,
              priority: 20,
            },
            {
              name: "vendor-heroui",
              test: /node_modules[\\/]@heroui/,
              priority: 15,
            },
            {
              name: "vendor-icons",
              test: /node_modules[\\/]lucide-react/,
              priority: 10,
            },
          ],
        },
      },
    },
  },
});
