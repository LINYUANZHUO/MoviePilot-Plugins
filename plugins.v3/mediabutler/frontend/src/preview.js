/**
 * 视觉验收入口。
 *
 * 这个文件只服务 preview.html，不参与联邦构建。它做两件宿主才会做的事：
 *   1. 提供 api.get / api.post（宿主注入的 axios 实例的等价物）
 *   2. 复刻宿主的**主题结构**：主题名 plain / glass，明暗只改 dark 布尔值
 *
 * URL 参数：?state=ready|empty|error|loading  &theme=light|dark  &view=page|config|dashboard
 * 都支持，方便直接用 headless 浏览器截图。
 */
import { createApp, h, ref, watchEffect } from 'vue'
import { createVuetify, useTheme } from 'vuetify'
import * as components from 'vuetify/components'
import * as directives from 'vuetify/directives'
import { VApp, VCard, VCardItem } from 'vuetify/components'
import 'vuetify/styles'
import Page from './components/Page.vue'
import Config from './components/Config.vue'
import Dashboard from './components/Dashboard.vue'

/*
 * 宿主会注册 Vuetify，插件组件直接用 VSwitch / VTextField 这类全局组件。
 * 本地预览若不注册，这些标签会变成未识别的空元素——看起来像「组件坏了」，
 * 实际是预览环境缺东西。所以这里必须复刻宿主的注册行为。
 *
 * 详情页（Page.vue）不依赖 Vuetify，只有设置弹窗（Config.vue）依赖。
 */
const vuetify = createVuetify({
  components,
  directives,
  theme: {
    /*
     * 主题名必须与宿主一致：`plain` / `glass`。
     *
     * 这里踩过一个代价很高的坑。预览原本自建 `light` / `dark` 两套主题，
     * 看起来「明暗切换正常」，于是插件里写的 `.v-theme--dark .mb-root`
     * 在预览里全都能命中——但宿主的主题名叫 plain / glass
     * （`MoviePilot-Frontend/src/plugins/vuetify/theme.ts`），明暗是靠改
     * 主题对象的 `dark` 字段实现的，**类名永远是 .v-theme--plain**。
     *
     * 结果就是：预览一片正常，装到宿主里暗色变量从来没生效过。
     * 预览环境自己造的差异把真 bug 完全掩盖了。
     *
     * 现在两个主题名与宿主一致，明暗只由 `dark` 字段区分——
     * 这才是唯一能在预览里复现真机行为的配置。
     *
     * 注意只改 `dark` 布尔值还不够：宿主 `themePalette.ts` 是同时把
     * 整套 colors 也换掉的（`Object.assign(theme.colors, palette.colors)`
     * 之类）。只翻 dark 会让 VApp/VCard 这些宿主控件保持亮色底，
     * 而插件组件自己的文字已经转成浅色 → 白底白字。
     * 所以下面的 watchEffect 必须连 colors 一起改，见 PALETTES。
     */
    defaultTheme: 'plain',
    themes: {
      plain: { dark: false },
      glass: { dark: false },
    },
  },
})

/**
 * 两套最小配色，只列预览里真正会被用到的键。
 *
 * 取值对齐宿主 glass 主题的明暗两端（暗端就是插件 tokens 的底色，
 * 这样卡片和插件内容看起来是同一块界面）。不是要做完整主题，
 * 只为让「跟随明暗」这件事在预览里可见、可截图。
 */
const PALETTES = {
  light: {
    background: '#f7f5f2',
    surface: '#ffffff',
    'on-surface': '#1a1917',
    'on-background': '#1a1917',
  },
  dark: {
    background: '#14130f',
    surface: '#1c1a16',
    'on-surface': '#f2eee6',
    'on-background': '#f2eee6',
  },
}

const params = new URLSearchParams(location.search)
const state = ref(params.get('state') || 'ready')
const theme = ref(params.get('theme') === 'dark' ? 'dark' : 'light')
// ?view=config 渲染设置弹窗，?view=dashboard 渲染仪表盘卡片
const view = ref(
  params.get('view') === 'config'
    ? 'config'
    : params.get('view') === 'dashboard'
      ? 'dashboard'
      : 'page'
)

/** 正常态数据：完全照抄线上截图那一份，保证验收看到的是真实工况 */
const readyData = {
  success: true,
  message: '健康分 63（存在明显问题）',
  data: {
    score: 63,
    status: '存在明显问题',
    report: {
      summary: '',
      ai_summary:
        '整体运行基本正常，但存储空间已严重紧张。优先处理：一是立即清理或扩容已满的 qb_3；二是检查飞牛媒体服务器连接超时的原因；三是处理 3 条整理失败记录。',
      snapshot: {
        collected_at: '2026-12-09 13:41:03',
        subscribe_total: 42,
        subscribe_active: 6,
        subscribe_missing: 2,
        missing_episodes: 3,
        download_recent: 11,
        transfer_recent: 24,
        transfer_success_rate: 62.5,
        latest_transfer_at: '2026-12-08 08:12:00',
        idle_hours: 27.4,
        errors: [],
        mediaservers: [
          { name: 'amilys-emby', ok: true },
          { name: '飞牛', ok: false, detail: '连接超时' },
        ],
        downloaders: [
          { name: 'qb', ok: true },
          { name: 'tr', ok: true },
        ],
        storages: [
          { name: 'qb_3 / /qb_3/已刮削', percent: 100.0, free: 0.0, total: 926.9, low: true, device: '2049:3' },
          { name: 'qb_3 / /qb_3/下载', percent: 100.0, free: 0.0, total: 926.9, low: true, device: '2049:3' },
          { name: 'qb_1 / /qb_1/已刮削', percent: 99.7, free: 3.2, total: 931.5, low: true, device: '2049:1' },
          { name: 'qb_1 / /qb_1/下载', percent: 99.7, free: 3.2, total: 931.5, low: true, device: '2049:1' },
          { name: 'qb_2 / /qb_2/已刮削', percent: 68.0, free: 298.0, total: 931.5, low: false, device: '2049:2' },
        ],
      },
      alerts: [
        {
          kind: 'mediaserver_down',
          level: 'critical',
          title: '1 个媒体服务器不可用',
          detail: '飞牛：连接超时',
          dedupe_key: 'mediaserver_down',
          link: '#/setting?tab=mediaserver',
        },
        {
          kind: 'storage_low',
          level: 'critical',
          title: '2 块磁盘剩余空间不足',
          detail:
            'qb_3：已用 100.0%，剩余 0.0 GB / 926.9 GB（2 个目录）\nqb_1：已用 99.7%，剩余 3.2 GB / 931.5 GB（2 个目录）',
          dedupe_key: 'storage_low',
          link: '#/setting?tab=directory',
        },
        {
          kind: 'transfer_failed',
          level: 'warning',
          title: '有 3 条整理记录失败',
          detail: '【某剧】第 3 集：无法识别季集信息\n【另一部】S02E05：目标文件已存在',
          dedupe_key: 'transfer_failed',
          link: '#/history?tab=organize',
        },
        {
          kind: 'subscribe_missing',
          level: 'info',
          title: '2 个订阅共缺 3 集',
          detail: '订阅尚未补齐，可等自动检索或手动干预。',
          dedupe_key: 'subscribe_missing',
          link: '#/subscribe',
        },
      ],
    },
  },
}

/** 数据不全的那种工况：订阅/整理/下载全 0，最容易出现「提示条与 AI 互相矛盾」 */
const incompleteData = JSON.parse(JSON.stringify(readyData))
Object.assign(incompleteData.data.report.snapshot, {
  subscribe_total: 0,
  subscribe_active: 0,
  subscribe_missing: 0,
  missing_episodes: 0,
  transfer_recent: 0,
  download_recent: 0,
  latest_transfer_at: '2026-12-06 21:04:00',
  idle_hours: 41.2,
})
incompleteData.data.report.ai_summary =
  '本次采集的订阅、整理、下载三项均为 0，数据可能不完整，结论仅供参考。建议先确认 MoviePilot 的这类数据源是否可读。'
incompleteData.data.score = 45
incompleteData.data.status = '数据不完整'
incompleteData.data.message = '健康分 45（数据不完整）'

const apiFor = (s) => ({
  get: async (url) => {
    // Config 组件会用 /config 回填，单独给一份
    if (String(url).endsWith('/config')) {
      return {
        success: true,
        message: 'ok',
        data: {
          config: {
            enabled: true,
            notify: true,
            only_when_abnormal: true,
            cron: '0 9 * * *',
            window_hours: 24,
            stalled_days: 7,
            idle_hours: 0,
            repeat_failures: 3,
            storage_warn_percent: 90,
            warn_missing: true,
            warn_service: true,
            warn_storage: true,
            use_ai: true,
            rich_text: true,
            score_emoji: true,
          },
        },
      }
    }
    if (s === 'loading') return new Promise(() => {}) // 永远不 resolve，停在骨架
    if (s === 'empty') return { success: false, message: '尚无巡检记录', data: null }
    if (s === 'error') return { success: false, message: '无法连接 MoviePilot 数据库', data: null }
    return params.get('incomplete') === '1' ? incompleteData : readyData
  },
  post: async () => ({ success: true, message: '已触发巡检', data: null }),
})

const Root = {
  setup() {
    /*
     * 用真正的 VApp 而不是手搓一个带主题类的 div。
     *
     * VApp 会读 Vuetify 的主题状态自己挂 `.v-theme--plain` 并带上
     * `--v-theme-*` 变量，和宿主完全一致；手搓的容器只是外观上像，
     * useTheme() 拿到的仍是未初始化状态。
     */
    const vt = useTheme()
    watchEffect(() => {
      /*
       * 与宿主一样：主题名固定 plain，明暗只改主题对象本身。
       * 不要去改 global.name——宿主切明暗时不换主题名，
       * 换名字会让预览跑在一条真机上不存在的路径上。
       *
       * 两件事都要做：
       *   1. dark = true/false  ← 组件里的 useTheme().current.dark 靠这个
       *   2. colors 一起换      ← VApp/VCard 的底色靠这个
       * 只做第 1 件会出现「卡片白底 + 插件浅色字」的假故障。
       */
      const t = vt.themes.value.plain
      if (!t) return
      const dark = theme.value === 'dark'
      t.dark = dark
      Object.assign(t.colors, PALETTES[dark ? 'dark' : 'light'])
    })
    return () =>
      h(
        VApp,
        {
          style: {
            background: theme.value === 'dark' ? '#14130f' : '#f7f5f2',
            minHeight: '100vh',
          },
        },
        () => [
          view.value === 'config'
            ? h(Config, {
                key: `cfg-${theme.value}`,
                // 默认传空对象，走「拿不到 initialConfig 时用 /config 回填」这条路径，
                // 这是真机上最容易出问题的一条
                initialConfig: {},
                api: apiFor('ready'),
                pluginId: 'MediaButler',
              })
            : view.value === 'dashboard'
              /*
               * 仪表盘卡片：外面套一个 VCard，因为宿主就是这么放的——
               * DashboardElement.vue 在 vue 分支里把远程组件直接塞进
               * VCard/VCardText。不套这一层就看不出卡片内边距是否合适。
               */
              ? h('div', { style: { maxWidth: '360px', padding: '16px' } }, [
                  h(VCard, null, {
                    default: () => [
                      // 宿主会先画一层 VCardItem 放标题，组件本身不画
                      h(VCardItem, null, { default: () => '媒体健康' }),
                      h(Dashboard, {
                        key: `dash-${state.value}-${theme.value}`,
                        config: {
                          id: 'MediaButler',
                          key: 'main',
                          attrs: { refresh: 0, title: '媒体健康' },
                        },
                        allowRefresh: true,
                        api: apiFor(state.value),
                        pluginId: 'MediaButler',
                      }),
                    ],
                  }),
                ])
              : h(Page, {
                  key: `${state.value}-${theme.value}`,
                  api: apiFor(state.value),
                  pluginId: 'MediaButler',
                  sourcePluginId: 'MediaButler',
                }),
        ],
      )
  },
}
createApp(Root).use(vuetify).mount('#stage')

// ---- 验收工具条 ----
/*
 * 主题切换只改 `theme` 这个 ref。VApp 里挂的 watchEffect 把它写进
 * `vt.themes.value.plain.dark`，主题类由 Vuetify 自己挂（永远是
 * `.v-theme--plain`，只是变量值变了）。
 * 不要再往 body 上手动加 dark 类：那是两套并行状态，容易不一致。
 */

for (const btn of document.querySelectorAll('#bar button')) {
  btn.addEventListener('click', () => {
    const [kind, value] = Object.entries(btn.dataset)[0]
    if (kind === 'state') {
      state.value = value
      for (const b of document.querySelectorAll('#bar button[data-state]')) {
        b.classList.toggle('on', b.dataset.state === value)
      }
    } else if (kind === 'view') {
      view.value = value
      for (const b of document.querySelectorAll('#bar button[data-view]')) {
        b.classList.toggle('on', b.dataset.view === value)
      }
    } else {
      theme.value = value
      for (const b of document.querySelectorAll('#bar button[data-theme]')) {
        b.classList.toggle('on', b.dataset.theme === value)
      }
    }
  })
}

// ---- ?debug=1：实测溢出与指针位置，避免靠肉眼判断 ----
if (params.get('debug') === '1') {
  document.body.classList.add('debug')
  await new Promise((r) => setTimeout(r, 900))

  const root = document.querySelector('.mb-root')
  const track = document.querySelector('.mb-gauge__track')
  const needle = document.querySelector('.mb-gauge__needle')
  const lines = []

  if (root) {
    const vw = document.documentElement.clientWidth
    // 找出真正溢出的子元素，光说「溢出了」没有用
    const over = [...root.querySelectorAll('*')].filter((el) => {
      const r = el.getBoundingClientRect()
      return r.width > 0 && r.right > vw + 1
    }).slice(0, 6)
    lines.push(`视口 ${vw}px  root 宽 ${Math.round(root.getBoundingClientRect().width)}px`)
    lines.push(
      `root.scrollWidth ${root.scrollWidth}  clientWidth ${root.clientWidth}  ` +
      `${root.scrollWidth > root.clientWidth ? '← 横向溢出' : '无横向溢出'}`
    )
    if (over.length) {
      lines.push('溢出元素：')
      for (const el of over) {
        const r = el.getBoundingClientRect()
        lines.push(`  ${el.className || el.tagName}  right=${Math.round(r.right)}`)
      }
    }
  }
  if (track && needle) {
    const t = track.getBoundingClientRect()
    const n = needle.getBoundingClientRect()
    const horiz = t.width > t.height
    const ratio = horiz ? (n.left - t.left) / t.width : (n.top - t.top) / t.height
    lines.push(
      `尺子 ${Math.round(t.width)}×${Math.round(t.height)} ${horiz ? '横' : '竖'}向；` +
      `指针在 ${(ratio * 100).toFixed(1)}%（期望 ${horiz ? 63 : 37}%）`
    )
  }
  const box = document.getElementById('dbg')
  box.textContent = lines.join('\n')
  if (lines.some((l) => l.includes('溢出') && !l.includes('无横向'))) box.classList.add('bad')
}
