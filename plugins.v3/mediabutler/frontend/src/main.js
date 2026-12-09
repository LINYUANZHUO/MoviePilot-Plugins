/**
 * 联邦构建的模块入口占位。
 *
 * Vite 的生产构建必须有 HTML 入口，所以 dist 根目录会有一个 index.html。
 * 它只是构建系统的要求，宿主不会加载它——宿主加载的是
 * dist/assets/remoteEntry.js 里 exposed 的 ./Page 与 ./Config。
 *
 * 本地看真实界面请用 preview.html（npm run dev），那里有 mock 数据、
 * 主题切换与状态切换，比空壳入口有用得多。
 */
import { createApp, h } from 'vue'
import Page from './components/Page.vue'

// 没有宿主注入 api 时，页面会走「读取失败」分支并给出一条可读的提示，
// 这正是想让你在误开这个入口时看到的：请改用 preview.html。
const api = {
  get: async () => ({ success: false, message: '这是构建入口占位页，请用 preview.html 查看界面', data: null }),
  post: async () => ({ success: false, message: '这是构建入口占位页', data: null }),
}

createApp({ render: () => h(Page, { api, pluginId: 'MediaButler' }) }).mount('#app')
