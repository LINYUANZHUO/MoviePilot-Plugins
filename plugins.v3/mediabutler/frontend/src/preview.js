/**
 * 视觉验收入口。
 *
 * 这个文件只服务 preview.html，不参与联邦构建。它做两件宿主才会做的事：
 *   1. 提供 api.get / api.post（宿主注入的 axios 实例的等价物）
 *   2. 在根节点挂 `.v-theme--dark`，让组件能像在真实宿主里一样切换明暗
 *
 * URL 参数：?state=ready|empty|error|loading  &theme=light|dark
 * 两个参数都支持，方便直接用 headless 浏览器截图。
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
    defaultTheme: 'light',
    /*
     * 明暗两套都要显式声明。
     *
     * 宿主用 `app.use(vuetify)` 全局切主题，`useTheme().global.name.value`
     * 一变，Vuetify 就给 VApp 换主题类，并让所有 useTheme() 的消费者跟着变。
     * 预览只给 document.body 加个 dark 类是不够的——那不会改 Vuetify 的主题
     * 状态，组件里 useTheme() 读到的永远是 light，暗色下自己挂的主题类
     * 就不会出现，看起来像「组件没跟随主题」。
     */
    themes: {
      light: { dark: false },
      dark: { dark: true },
    },
  },
})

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
     * VApp 会读 Vuetify 的主题状态自己挂 `v-theme--dark`，和宿主完全一致；
     * 手搓的容器只是在外观上像，useTheme() 拿到的仍是 light。
     */
    const vt = useTheme()
    watchEffect(() => {
      vt.global.name.value = theme.value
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
 * 主题切换只改 `theme` 这个 ref。VApp 里挂了 watchEffect 把它写进
 * Vuetify 的 `global.name`，主题类由 Vuetify 自己挂。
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
