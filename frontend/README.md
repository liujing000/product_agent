# 上镜 AI — Frontend

Web UI for **上镜 AI**（电商商品图与带货视频创作）: chat-driven short-film creation, one-click pipelines and a sandbox workbench. Built with Next.js 16, React 19 and Tailwind CSS 4. It talks to the Python backend in `../backend`.

## Commands

```bash
npm install        # install dependencies
npm run dev        # dev server on http://localhost:3000
npm run lint       # ESLint
npm run build      # production build
npm start          # serve the production build (next start)
```

## Environment variables

Copy `.env.example` to `.env.local` and adjust. All of these are read at **build time** — rebuild after changing them.

| Variable | Default | Purpose |
| --- | --- | --- |
| `BACKEND_API_URL` | `http://127.0.0.1:8000` | Target of the `/api/*` and `/code/*` rewrites in `next.config.ts` |
| `NEXT_PUBLIC_API_URL` | `http://127.0.0.1:8000` | Base URL the browser uses for direct SSE streaming connections |
| `NEXT_PUBLIC_APP_NAME` | `上镜 AI` | Product name (page title, sidebar, top bar) |
| `NEXT_PUBLIC_APP_TAGLINE` | `电商商品图与带货视频创作` | Tagline / meta description |

## Branding

Branding lives in `config/brand.ts` (`brand.name`, `brand.tagline`, `brand.storagePrefix`). To re-skin:

- set the `NEXT_PUBLIC_APP_*` variables, or edit the defaults in `config/brand.ts`;
- theme styles use the `sfa-` class prefix in `app/globals.css`;
- localStorage keys are namespaced with `brand.storagePrefix` (default `sfa`).

The sidebar and browser tab share `public/brand-icon.svg`. Browser fallbacks are `public/favicon.ico` (16/32/48 px) and `public/apple-touch-icon.png` (180 px), declared globally in `app/layout.tsx`. Keep these assets when deploying; the Dockerfile already copies the complete `public/` directory. Regenerate the raster variants when changing the source icon.

## Docker

```bash
docker build -t shangjing-ai-frontend \
  --build-arg BACKEND_API_URL=http://backend:8000 \
  --build-arg NEXT_PUBLIC_API_URL=http://localhost:8000 \
  .
docker run -p 3000:3000 shangjing-ai-frontend
```
