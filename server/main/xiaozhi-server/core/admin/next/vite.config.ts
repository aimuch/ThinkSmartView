// 小麦网关的新后台（React + Tailwind + shadcn/ui）。构建到 ../static/next，网关在 /admin/next 提供；
// 开发时 pnpm dev，接口转给 ADMIN_TARGET（默认本机 26700：ssh -L 26700:127.0.0.1:16688 网关）。
import path from 'node:path'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const target = process.env.ADMIN_TARGET || 'http://127.0.0.1:26700'

export default defineConfig({
  base: '/admin/next/',
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': path.resolve(__dirname, './src') } },
  build: { outDir: '../static/next', emptyOutDir: true, chunkSizeWarningLimit: 900 },
  server: {
    port: 5173,
    proxy: Object.fromEntries(['/admin/api', '/admin/logos', '/admin/favicon', '/admin/ui'].map((p) => [p, { target, changeOrigin: true }])),
  },
})
