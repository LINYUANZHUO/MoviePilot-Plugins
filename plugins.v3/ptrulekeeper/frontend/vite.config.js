import { federation } from '@module-federation/vite'
import vue from '@vitejs/plugin-vue'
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
