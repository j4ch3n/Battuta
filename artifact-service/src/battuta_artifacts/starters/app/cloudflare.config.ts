import type { CloudflareConfig } from "cf/config";

// battuta-artifact overrides the name, routes, domains, workers.dev, preview URLs and gateway bindings
// when it builds and deploys; keep only the author's own settings here.
export default {
  worker: {
    name: "app",
    compatibilityDate: "2025-09-02",
    compatibilityFlags: ["nodejs_compat"],
    entrypoint: "@tanstack/react-start/server-entry",
  },
} satisfies CloudflareConfig;
