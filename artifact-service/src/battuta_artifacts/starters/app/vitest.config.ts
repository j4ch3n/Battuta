import { defineConfig } from "vitest/config";

// Tests run the app's server logic in Node, without the Workers runtime or the Vite app plugins.
export default defineConfig({ test: { include: ["test/**/*.test.ts"] } });
