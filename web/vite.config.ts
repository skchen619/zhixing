import { mkdirSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'

import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// Windows 上系统 %TEMP% 偶尔不允许 esbuild 删除临时文件（[vite:esbuild-transpile] remove ... Access is denied）。
// 把 esbuild 临时目录固定到项目内，构建可复现；目录被 .gitignore 忽略。
const localTmp = fileURLToPath(new URL('./.tmp', import.meta.url))
if (!process.env.ESBUILD_TMPDIR) {
  mkdirSync(localTmp, { recursive: true })
  process.env.ESBUILD_TMPDIR = localTmp
}

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      // 开发时前端跑 5173、后端跑 8000：/api 走代理，免 CORS
      '/api': { target: 'http://127.0.0.1:8000' },
      '/health': { target: 'http://127.0.0.1:8000' },
    },
  },
})
