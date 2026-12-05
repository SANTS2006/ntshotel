// Vite for the local demo (backend/demo.py): port 5183, API on 8011.
import { fileURLToPath } from "node:url";
import { createServer } from "vite";

process.env.BACKEND_URL = "http://127.0.0.1:8011";
const server = await createServer({ root: fileURLToPath(new URL(".", import.meta.url)), server: { port: 5183, strictPort: true } });
await server.listen();
server.printUrls();
