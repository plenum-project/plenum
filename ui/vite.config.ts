import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Built files go into the Python package so `plenum web` serves them.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../src/plenum/ui_dist", emptyOutDir: true, sourcemap: true },
  server: { proxy: { "/api": "http://127.0.0.1:8420" } },
});
