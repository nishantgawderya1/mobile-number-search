import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const target = env.SEARCH_API_URL || "http://127.0.0.1:8025";
  const proxy = Object.fromEntries(
    ["/search", "/sessions", "/numbers/", "/health"].map((path) => [path, { target }]),
  );
  return { plugins: [react()], server: { proxy }, preview: { proxy } };
});
