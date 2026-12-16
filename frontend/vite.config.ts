import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In dev, the UI runs on Vite and talks to marqueed on :8765. In production marqueed serves dist/.
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8765", ws: true },
    },
  },
});
