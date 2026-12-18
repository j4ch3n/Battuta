import { readFileSync } from "node:fs";
import { cloudflare } from "@cloudflare/vite-plugin";
import tailwindcss from "@tailwindcss/vite";
import { tanstackStart } from "@tanstack/react-start/plugin/vite";
import viteReact from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// battuta-artifact sets these; keep them wired as they are.
const generated = process.env.BATTUTA_CLOUDFLARE_CONFIG;
const auxiliary = process.env.BATTUTA_AUXILIARY_WORKERS;
const base = process.env.BATTUTA_BASE_PATH ?? "/";

export default defineConfig({
  base,
  plugins: [
    cloudflare({
      viteEnvironment: { name: "ssr" },
      config: (loaded) =>
        generated
          ? {
              ...loaded,
              worker: { ...loaded.worker, ...JSON.parse(readFileSync(generated, "utf8")) },
            }
          : loaded,
      auxiliaryWorkers: auxiliary ? JSON.parse(readFileSync(auxiliary, "utf8")) : [],
    }),
    tailwindcss(),
    // The SPA shell is written as index.html; the index route is client-only (ssr: false) so the shell holds no route content.
    tanstackStart({ spa: { enabled: true, prerender: { outputPath: "/index.html" } } }),
    viteReact(),
  ],
});
