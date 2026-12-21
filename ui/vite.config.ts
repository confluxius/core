/// <reference types="vitest/config" />
import vue from "@vitejs/plugin-vue";
import { resolve } from "node:path";
import { defineConfig } from "vite";
import { helpPlugin } from "./build/helpPages.ts";

// The build goes into the Python package; the platform serves it as static files.
export default defineConfig({
  plugins: [vue(), helpPlugin(resolve(import.meta.dirname, "../docs/admin"))],
  build: {
    outDir: "../src/confluxius/web/ui_dist",
    emptyOutDir: true,
    modulePreload: { polyfill: false }, // no inline script (strict content security policy)
    assetsInlineLimit: 0, // every asset is a file; nothing is inlined into scripts or styles
  },
  server: {
    proxy: { "/api": "http://127.0.0.1:8470" },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.ts", "build/**/*.test.ts"],
    setupFiles: ["src/__tests__/setup.ts"],
  },
});
