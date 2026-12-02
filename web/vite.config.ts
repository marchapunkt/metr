import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import pxScale from "./dev/px-scale.mjs";

export default defineConfig({ plugins: [pxScale(), react(), tailwindcss()], base: "./", build: { chunkSizeWarningLimit: 1500 },
  // development: API and live stream from the locally running server (uvicorn app.api.main:app --port 8095)
  server: { proxy: { "/api": "http://127.0.0.1:8095" } } });
