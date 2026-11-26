/// <reference types="vitest" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` proxies /api to a running `jobpilot dashboard` (127.0.0.1:8765).
export default defineConfig({
  plugins: [react()],
  // Inline (empty) PostCSS config: never pick up a postcss.config.* from a parent folder.
  css: { postcss: { plugins: [] } },
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: { "/api": "http://127.0.0.1:8765" },
  },
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false },
  test: { environment: "jsdom", globals: true },
});
