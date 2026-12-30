import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Em desenvolvimento, /api vai para a API local (no Docker, quem faz isso é o nginx).
export default defineConfig({
  plugins: [react()],
  test: { environment: "jsdom" },
  server: {
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        rewrite: (caminho) => caminho.replace(/^\/api/, ""),
      },
    },
  },
});
