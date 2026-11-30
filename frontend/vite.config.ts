import { readFileSync } from "node:fs";
import process from "node:process";
import tailwind from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const cert = process.env.SKIPQ_DEV_TLS_CERT;
const key = process.env.SKIPQ_DEV_TLS_KEY;
const apiTarget = process.env.SKIPQ_DEV_API_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), tailwind()],
  server: {
    https: cert && key ? { cert: readFileSync(cert), key: readFileSync(key) } : undefined,
    proxy: {
      "/api": apiTarget,
      "/ws": { target: apiTarget.replace(/^http/, "ws"), ws: true },
    },
  },
});
