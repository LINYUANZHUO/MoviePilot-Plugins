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
 * 4. postcss 里那段过滤是必须的：如果不剔除 `.v-*` 与 `.mdi-*` 选择器，
 *    插件的 CSS 会覆盖宿主全局主题，把整个 MoviePilot 界面改掉。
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
        // 来自 node_modules 的 vuetify / mdi 样式整块丢弃，宿主已经有了
        if (sourcePath.includes('/node_modules/vuetify/') || sourcePath.includes('/node_modules/@mdi/')) {
          root.nodes = []
          return
        }
        // 自己写的样式里若出现 .v- / .mdi- 选择器也剔除，避免污染宿主
        root.walkRules(rule => {
          if (rule.selector && (rule.selector.includes('.v-') || rule.selector.includes('.mdi-'))) rule.remove()
        })
      },
    },
      ],
    },
  },
})
