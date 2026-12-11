import { federation } from '@module-federation/vite'
import vue from '@vitejs/plugin-vue'
import cssInjectedByJsPlugin from 'vite-plugin-css-injected-by-js'
import { defineConfig } from 'vite'

/**
 * 联邦构建配置。
 *
 * **每一项都是踩过坑之后的值，改动前先看注释**（历史见 0.0.7 回退、
 * MediaButler 0.0.9 的工具链迁移）。
 */
export default defineConfig({
  plugins: [
    vue(),
    /**
     * 把 CSS **内联进 JS**，不产出独立的 .css 文件。
     *
     * ## 为什么必须这样（0.0.30）
     *
     * 分成两个文件的代价是：样式和代码是**两条独立的加载路径**。只要其中
     * 一条走到了不同版本，就会出现「组件渲染出来了、插件样式一条都没生效、
     * 控制台一片干净」——0.0.29 上线后用户看到的就是这个。
     *
     * 实测过这种错配的表现（两个 hash 分别喂给同一份 CSS）：
     *
     *     data-v-da7b9194（匹配）→ padding=10px 18px 22px
     *     data-v-29874356（旧）  → padding=0px
     *     data-v-cc84afdb（更旧）→ padding=0px
     *
     * 也就是说 **scope 哈希不匹配时，一条规则都不生效，且不报错**。
     * 而宿主给 remoteEntry 的 URL 带 `?v=<版本>`（强缓存一年），
     * 里面引用的 CSS 却**不带版本号**，两者可以各自被缓存成不同版本。
     *
     * 内联之后样式跟着 JS 走：JS 与样式永远同源、同一次请求、同一次缓存，
     * 不再存在「一半到了一个没到」的状态。
     *
     * ## 为什么还能保持 scoped
     *
     * 内联的仍然是经过 vue 插件处理后的 scoped CSS（选择器带 `[data-v-xxx]`），
     * 所以插件样式依旧不会泄漏到宿主主文档。这一点由
     * ``test_artifact_inlines_css_into_js`` 守着。
     */
    cssInjectedByJsPlugin({
      /**
       * **必须开**。默认（false）是「把所有 CSS 塞进一个 entry 的 JS」——联邦
       * 构建里 `remoteEntry.js` 只是运行时清单，真正的组件在各自的 chunk 里，
       * 塞进 entry 等于塞进一个宿主可能根本不执行的模块。
       *
       * relativeCSSInjection 会按 `chunk.viteMetadata.importedCss` 把每份 CSS
       * 注入到**引用它的那个 chunk**，Page 的样式跟着 Page-*.js 走。
       * 它要求 `build.cssCodeSplit: true`（下面已经设了，插件也会自己兜底）。
       */
      relativeCSSInjection: true,
      // 注入的 <style> 带固定 id，便于在宿主里辨认、也便于测试断言
      styleId: 'ptrulekeeper-style',
    }),
    federation({
      name: 'PTRuleKeeper',
      // 必须带 assets/ 前缀：@module-federation/vite 的 filename 基准目录是
      // dist 根，宿主按 get_render_mode() 的 "dist/assets" 去找。
      // 照抄 OriginJS 时代的 'remoteEntry.js' 会 404，界面一片空白、不报错。
      filename: 'assets/remoteEntry.js',
      exposes: {
        './Page': './src/components/Page.vue',
        './Config': './src/components/Config.vue',
      },
      shared: {
        vue: {
          requiredVersion: false,
          // import:false = 不在产物里打一份副本，用宿主的实例。
          // 传 OriginJS 时代的 generate:false 会被静默忽略 → 双实例、
          // 响应式静默失效、界面看着正常，排查成本极高。
          import: false,
          singleton: true,
        },
        vuetify: {
          requiredVersion: false,
          import: false,
          singleton: true,
        },
        'vuetify/styles': {
          requiredVersion: false,
          import: false,
          singleton: true,
        },
      },
      // 不发布联邦类型声明
      dts: false,
    }),
  ],
  build: {
    target: 'esnext',
    // 保持压缩：更小的产物，且已验证不影响联邦运行时。
    minify: true,
    cssCodeSplit: true,
    outDir: '../dist',
    emptyOutDir: true,
  },
  css: {
    postcss: {
      plugins: [
        {
          postcssPlugin: 'internal:charset-removal',
          AtRule: {
            charset: atRule => {
              if (atRule.name === 'charset') atRule.remove()
            },
          },
        },
        {
          postcssPlugin: 'vuetify-filter',
          /**
           * 只删**Vuetify 自己拥有**的选择器，不按 `.v-` 子串粗筛。
           *
           * 粗筛会连 `.v-theme--dark .ptrk-root` 这类**我们自己的**暗色变量
           * 覆盖一起删掉——0.0.7 的产物里 `#14130f` 出现 0 次，结果就是
           * 暗色模式下白纸贴黑界面。判据要落在「这条规则的**全部**选择器
           * 是否都属于 Vuetify」上。
           */
          Root(root) {
            const isVuetifyOwned = selector => {
              // 把「后代/并列」拆开，逐段判断：任一段是我们的类名就保留整条
              const parts = selector.split(/[\s,>+~]+/).filter(Boolean)
              if (!parts.length) return false
              return parts.every(part => part.startsWith('.v-') || part.startsWith('.mdi-'))
            }
            root.walkRules(rule => {
              if (!rule.selector) return
              const selectors = rule.selector.split(',').map(s => s.trim()).filter(Boolean)
              if (selectors.length && selectors.every(isVuetifyOwned)) {
                rule.remove()
              }
            })
          },
        },
      ],
    },
  },
})
