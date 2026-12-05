import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In development the API and WebSocket are proxied to Django, so the browser stays on one origin.
const backend = process.env.BACKEND_URL ?? "http://localhost:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: {
      "/api": { target: backend },
      "/media": { target: backend },
      "/robots.txt": { target: backend },
      "/sitemap": { target: backend },
      "/ws": { target: backend, ws: true },
    },
  },
});
