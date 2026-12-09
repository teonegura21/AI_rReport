// Vite builds the cockpit; Vitest tests it in a simulated DOM (jsdom).
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
  },
});
