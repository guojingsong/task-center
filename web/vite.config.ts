import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// 生产：构建到 dist/，由 FastAPI（8900）同源托管，见 backend/taskcenter/app.py。
// base 用相对路径 "./"：既支持根路径部署，也支持 V2 公网网关 /p/taskcenter/ 子路径。
// 开发：vite 5174，/api 代理到 8900（SSE 经代理不缓冲）。
export default defineConfig({
  base: "./",
  plugins: [vue()],
  build: { outDir: "dist", emptyOutDir: true, chunkSizeWarningLimit: 1200 },
  server: {
    port: 5174,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8900",
        changeOrigin: true,
      },
    },
  },
});
