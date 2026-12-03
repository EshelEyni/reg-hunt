import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The browser talks to one address. In development, Vite forwards each /api/<service>
// path to that service. In Docker (step 17), nginx does the same job.
const services = { world: 8001, knowledge: 8002, hunter: 8003 };

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5180,
    proxy: Object.fromEntries(
      Object.entries(services).map(([name, port]) => [
        `/api/${name}`,
        {
          target: `http://127.0.0.1:${port}`,
          rewrite: (path: string) => path.replace(`/api/${name}`, ""),
        },
      ]),
    ),
  },
});
