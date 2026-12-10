import { federation } from '@module-federation/vite'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

/**
 * Vue 联邦构建配置。
 *
 * 按 MoviePilot 官方《前端远程模块开发指南》第 4 节「配置 vite.config.ts」的写法：
 * 用 `@module-federation/vite` 而不是 `@originjs/vite-plugin-federation`。
 *
 * 四个不能改的点：
 *
 * 1. `filename: 'assets/remoteEntry.js'`。文档原话：「入口保持在
 *    dist/assets/remoteEntry.js，与 get_render_mode() 返回的产物目录一致」。
 *    这不是多写了 `assets/` 的等价写法——两个包的落盘位置本来就不同：
 *      OriginJS + `filename: 'remoteEntry.js'`             → dist/assets/remoteEntry.js
 *      @module-federation/vite + `filename: 'remoteEntry.js'` → dist/remoteEntry.js
 *    少写 `assets/` 前缀，产物就跑到 dist/ 根上，宿主按 `dist/assets` 找会 404。
 *
 * 2. `shared` 用 `import: false`。意思是插件不打包这些依赖的副本，运行时始终用
 *    主应用提供的实例。OriginJS 对应的字段叫 `generate: false`——两个包不通用，
 *    写错了会被**静默忽略**，结果是插件自己打一份 Vue 进去，页面里出现两个
 *    Vue 实例，响应式失效而界面看着正常，排查成本极高。
 *    （迁移指南 Step 5 明确提醒：`generate: false` 没有直接对应项，别想当然照搬。）
 *
 * 3. `dts: false`。我们不发布联邦类型，关掉可以省去构建时查找 tsconfig 生成类型。
 *    这是文档示例里的写法。
 *
 * 4. `cssCodeSplit: true`。让每个 expose 有自己的 css 文件，未打开的页面不必加载。
 *    postcss 里那段过滤是必须的：不剔除宿主自己的 `.v-*` 与 `.mdi-*` 规则，
 *    插件的 CSS 会覆盖宿主全局主题，把整个 MoviePilot 界面改掉。
 *
 * 关于 `format: 'esm'`：那是 OriginJS 的字段，这个包没有。产物格式由
 * `@module-federation/vite` 固定为 ESM，不需要也不能再声明。
 */

/**
 * 判断一条选择器是否在「动 Vuetify 自己的类」。
 *
 * 只看选择器的**目标元素**，也就是最后一段复合选择器——那才是样式
 * 真正落到的东西。祖先部分无论写了什么，改的都是自己元素的外观。
 *
 * | 选择器                        | 目标      | 判定 |
 * | ----------------------------- | --------- | ---- |
 * | `.v-btn`                      | `.v-btn`  | 剔除 |
 * | `.mb-root .v-btn`             | `.v-btn`  | 剔除 |
 * | `.v-theme--plain .mb-root`    | `.mb-root`| 保留 |
 * | `.mb-root.mb-dark`            | `.mb-root`| 保留 |
 * | `.mb-root.mb-dark .mb-btn`    | `.mb-btn` | 剔除（宿主类在主体） |
 * | `.v-btn .mb-root`             | `.mb-root`| 保留 |
 *
 * 文档第 4 节给的判据是 `rule.selector.includes('.v-')`，我们**没有**照抄，
 * 因为那是错的：它会把 `.mb-root .v-btn { color: var(--v-theme-on-surface) }`
 * 这种「给宿主按钮换配色」的规则也一并删掉（未必是想要的），
 * 更早的 0.0.7 更是把整段暗色变量删没了，`#14130f` 在 dist 里出现 0 次，
 * 暗色宿主上插件仍是白纸。这是实测结论，不是风格偏好；
 * `test_dark_theme_variables_survive_build` 是这条的守门员。
 *
 * 顺带说明为什么还要剥主题类：`.v-theme--plain` / `.v-theme--glass` 这类
 * 前缀是宿主的主题名，用来做条件判断合法，不算「改宿主样式」。
 * 注意宿主主题名随版本可能变，**任何依赖具体主题名的选择器都不要写**，
 * 明暗判据见 tokens.css 顶部（用组件自己挂的 `.mb-dark`）。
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
      // 剥掉主题类：`.v-theme--` 后面跟什么名字都不该算「改宿主样式」，
      // 宿主主题名会变（当前是 plain / glass），所以不写死 dark|light
      const stripped = target.replace(/\.v-theme--[\w-]+/g, '')
      // 剥完还剩宿主类 → 判定为在改写宿主样式
      return /\.(v-|mdi-)/.test(stripped)
    })
}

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
      // 必须是 'assets/remoteEntry.js'，不是 'remoteEntry.js'。
      // 见文件顶部第 1 条：这个包的 filename 从 outputDir 根算起，
      // 加上 outDir 已在下面改到 ../dist，最终落盘 = dist/assets/remoteEntry.js，
      // 正是 get_render_mode() 返回的 "dist/assets"。
      filename: 'assets/remoteEntry.js',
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
      // 插件不发布联邦类型，关掉省去构建时查找 tsconfig。
      dts: false,
      // import: false = 不打包这些依赖的副本，运行时一律用主应用的实例。
      shared: {
        vue: { requiredVersion: false, import: false },
        vuetify: { requiredVersion: false, import: false, singleton: true },
        'vuetify/styles': { requiredVersion: false, import: false, singleton: true },
      },
    }),
  ],
  build: {
    // 必须 esnext：联邦运行时用到顶层 await。
    target: 'esnext',
    // 文档示例这里是 `minify: false`，但注释写明「开发阶段建议关闭混淆」。
    // 这里出的是发布产物，保持混淆。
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
            if (
              sourcePath.includes('/node_modules/vuetify/') ||
              sourcePath.includes('/node_modules/@mdi/')
            ) {
              root.nodes = []
              return
            }

            /*
             * 自己写的样式里，只有「在定义/覆盖 Vuetify 自己的类」才需要剔除。
             * 判据必须是选择器**主体**是 .v-* / .mdi-*，不能是「选择器里出现过」。
             * 详见 isVuetifyOwnedSelector 的注释。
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
