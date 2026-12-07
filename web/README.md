# Web front end

React + TypeScript + Tailwind, built with Vite. The Python API (`api/server.py`) serves the built files from `dist/`.

```bash
npm install
npm run build   # after any change; the API serves web/dist
npm run dev     # optional hot-reload dev server (proxy /api to 127.0.0.1:8600)
```
