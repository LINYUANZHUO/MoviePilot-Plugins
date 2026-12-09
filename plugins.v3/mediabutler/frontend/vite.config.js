import federation from '@originjs/vite-plugin-federation'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

/**
 * Vue 联邦构建配置。
 *
 * 关键点（照官方 musiclibrarymanager 的写法，这是经过验证的）：
 *
 * 1. `shared` 里的 vue 与 vuetify 必须 `generate: false`。它们由宿主提供，
 *    插件只引用。一旦让插件自己打进去，页面里会出现两个 Vue 实例，
 *    响应式失效但界面看起来正常，排查成本极高。
 * 2. `vuetify/styles` 同样要共享，否则插件的 Vuetify 样式和宿主版本冲突。
 * 3. cssCodeSplit 打开，让每个 expose 有自己的 css 文件，未打开的页面不必加载。
 * 4. postcss 里那段过滤是必须的：如果不剔除宿主自己的 `.v-*` 与 `.mdi-*`
 *    规则，插件的 CSS 会覆盖宿主全局主题，把整个 MoviePilot 界面改掉。
 *    但判据只看选择器**主体**，不能只看「出现过 .v-」——否则会把
 *    `.v-theme--dark .mb-root` 这类暗色变量覆盖一并删掉。
 */
/**
 * 构建时丢掉 index.html。
 *
 * 插件产物只需要 remoteEntry.js 与它引用的 JS/CSS。本地看效果走
 * preview.html（vite dev），产物里多一个入口页只是垃圾文件，
 * 还容易让人误以为要从那里打开界面。
 *
 * 注意：删掉 index.html 会让 vite 找不到构建入口，所以入口本身仍要保留，
 * 只是在 generateBundle 阶段把它从产物里摘掉。
 */
/**
 * 判断一条选择器是否在「动 Vuetify 自己的类」。
 *
 * 只看选择器的**目标元素**，也就是最后一段复合选择器——那才是样式
 * 真正落到的东西。祖先部分无论写了什么，改的都是自己元素的外观。
 *
 * 先把主题类（`.v-theme--dark` / `.v-theme--light`）从目标里剥掉：
 * 它们是宿主的主题开关，用来做条件判断是合法写法，不算「改宿主样式」。
 *
 * | 选择器                              | 目标（剥主题类后） | 判定 |
 * | ----------------------------------- | ------------------ | ---- |
 * | `.v-btn`                            | `.v-btn`           | 剔除 |
 * | `.mb-root .v-btn`                   | `.v-btn`           | 剔除 |
 * | `.v-theme--dark .mb-root`           | `.mb-root`         | 保留 |
 * | `.mb-root.v-theme--dark`            | `.mb-root`         | 保留 |
 * | `.v-theme--dark .mb-btn--primary`   | `.mb-btn--primary` | 保留 |
 * | `.v-btn .mb-root`                   | `.mb-root`         | 保留 |
 *
 * 早先写成 `selector.includes('.v-')` 是错的：它会把
 * `.v-theme--dark .mb-root { --mb-bg: ... }` 整条删掉，暗色模式下插件
 * 仍是亮色底，白纸贴在黑界面上。构建不报错，产物里只是静静少一段。
 *
 * @param {string} selector 规则的选择器文本
 * @returns {boolean} 是否需要剔除
 */
function isVuetifyOwnedSelector(selector) {
  return selector
    .split(',')
    .map(part => part.trim())
    .filter(Boolean)
    .some(part => {
      // 目标元素 = 最后一段复合选择器
      const target = part.split(/\s+/).pop() || ''
      // 剥掉主题类，它们只是条件，不是被改的对象
      const stripped = target.replace(/\.v-theme--(dark|light)/g, '')
      // 剥完还剩宿主类 → 判定为在改写宿主样式
      return /\.(v-|mdi-)/.test(stripped)
    })
}

const dropIndexHtml = {
  name: 'drop-index-html',
  apply: 'build',
  enforce: 'post',
  generateBundle(_options, bundle) {
    for (const name of Object.keys(bundle)) {
      if (/^index\.html$/.test(name)) delete bundle[name]
    }
  },
}

export default defineConfig({
  plugins: [
    vue(),
    dropIndexHtml,
    federation({
      name: 'MediaButler',
      filename: 'remoteEntry.js',
      exposes: {
        // 详情页
        './Page': './src/components/Page.vue',
        // 设置弹窗。必须暴露：Vue 模式下 get_form() 返回空 schema，
        // 宿主会改为加载 './Config'，缺了它设置页就是一片空白。
        './Config': './src/components/Config.vue',
        // 仪表盘卡片。同样必须暴露：Vue 模式下宿主 DashboardElement.vue
        // 直接 loadRemoteComponent(id, 'Dashboard')，压根不看
        // get_dashboard() 返回的 elements。缺了它就是首页一张空白卡片。
        './Dashboard': './src/components/Dashboard.vue',
      },
      shared: {
        vue: { requiredVersion: false, generate: false, singleton: true },
        vuetify: { requiredVersion: false, generate: false, singleton: true },
        'vuetify/styles': { requiredVersion: false, generate: false, singleton: true },
      },
      format: 'esm',
    }),
  ],
  build: {
    target: 'esnext',
    minify: true,
    cssCodeSplit: true,
    /*
     * 产物直接写到插件根目录的 dist/，而不是 frontend/dist/。
     *
     * get_render_mode() 返回的是相对**插件目录**的 "dist/assets"，
     * 宿主据此去找 dist/assets/remoteEntry.js。如果留在 frontend/dist，
     * 宿主会拿到 404，界面表现为一片空白而不是报错。
     * 官方插件也是把产物放在插件根目录（frontend 项目只是源）。
     */
    outDir: '../dist',
    emptyOutDir: true,
  },
  css: {
    postcss: {
      plugins: [
        {
          postcssPlugin: 'internal:charset-removal',
          AtRule: { charset: atRule => atRule.name === 'charset' && atRule.remove() },
        },
    {
      postcssPlugin: 'vuetify-filter',
      Root(root) {
        const sourcePath = (root.source?.input?.file || '').replaceAll('\\', '/')
        // 来自 node_modules 的 vuetify / mdi 样式整块丢弃，宿主已经有了。
        // 这是真正需要过滤的东西：宿主已经加载了完整的 Vuetify 样式表，
        // 插件再打一份进来就会重复定义组件样式。
        if (sourcePath.includes('/node_modules/vuetify/') || sourcePath.includes('/node_modules/@mdi/')) {
          root.nodes = []
          return
        }

        /*
         * 自己写的样式里，只有「在定义/覆盖 Vuetify 自己的类」才需要剔除。
         * 判据必须是选择器**主体**是 .v-* / .mdi-*，不能是「选择器里出现过」。
         *
         * 这里踩过坑：早先写成 selector.includes('.v-')，把暗色主题规则
         *   .v-theme--dark .mb-root { --mb-bg: ... }
         * 整条删掉了——它确实含 .v-，但主体是自己的 .mb-root，
         * 删掉的结果是暗色模式下插件仍是亮色底，白纸贴在黑界面上。
         * 而且构建不报错，产物里只是静静少了一段。
         */
        root.walkRules(rule => {
          const selector = rule.selector || ''
          if (!selector.includes('.v-') && !selector.includes('.mdi-')) return
          if (isVuetifyOwnedSelector(selector)) rule.remove()
        })
      },
    },
      ],
    },
  },
})
