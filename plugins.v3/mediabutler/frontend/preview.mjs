/**
 * 视觉验收页。
 *
 * 用途：在没有宿主前端的情况下，把编译后的联邦组件挂到浏览器里直接看效果。
 * 它复刻宿主的两种关键环境：
 *   1. Vuetify 的 `.v-theme--dark` 主题类（暗色模式切换靠它）
 *   2. 中文界面常见的窄屏宽度
 *
 * 用法：npm run preview 然后打开打印出来的地址
 * 支持 URL 参数 ?state=ready|empty|error|loading&theme=light|dark&incomplete=1
 */
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))

const server = await createServer({
  root: here,
  configFile: false,
  plugins: [vue()],
  server: { port: 5183, strictPort: true },
  css: { postcss: {} },
})

await server.listen()
const url = 'http://localhost:5183/preview.html'
console.log(`预览地址：${url}`)
console.log(`  ${url}?theme=dark`)
console.log(`  ${url}?incomplete=1`)
