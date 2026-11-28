import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  // FastAPI dev server (`server/scripts/dev_server.py`) that the dev server proxies `/api` to, WebSocket included.
  const apiProxyTarget =
    loadEnv(mode, process.cwd(), 'DEV_').DEV_API_PROXY_TARGET ?? 'http://127.0.0.1:8765';

  return {
    server: {
      host: '127.0.0.1',
      port: 8766,
      strictPort: true,
      proxy: { '/api': { target: apiProxyTarget, changeOrigin: true, ws: true } },
    },
    preview: {
      host: '127.0.0.1',
      port: 4173,
      strictPort: true,
      proxy: { '/api': { target: apiProxyTarget, changeOrigin: true, ws: true } },
    },
    build: {
      outDir: 'dist',
      emptyOutDir: true,
      target: 'es2024',
      // Fonts and the mark are always separate files, never data: URIs.
      assetsInlineLimit: 0,
      // The minifier rewrites values (`0% 0%` to `0px 0px`, `to right` to `90deg`) and so the computed styles the snapshot test pins; the stylesheet is small.
      cssMinify: false,
    },
  };
});
