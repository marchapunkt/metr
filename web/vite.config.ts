import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import pxSkala from "./dev/px-skala.mjs";

export default defineConfig({ plugins: [pxSkala(), react(), tailwindcss()], base: "./", build: { chunkSizeWarningLimit: 1500 },
  // Entwicklung: API und Live-Strom vom lokal laufenden Server (uvicorn app.api.main:app --port 8095)
  server: { proxy: { "/api": "http://127.0.0.1:8095" } } });
