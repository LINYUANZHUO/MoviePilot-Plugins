<script setup>
/**
 * 影库体检 · 详情页
 *
 * 设计意图（详见 DESIGN.md）：这是一个**决策页**，不是浏览页。
 * 用户打开它只想回答一个问题——现在要不要动手。所以首屏只放
 * 分数、刻度尺、四项事实，说明性内容一律降级。
 *
 * 记忆点是左侧那条刻度尺：分数不是孤零零的数字，而是在 0-100 上
 * 的一个位置，60 分处有基线。用户离开后能记住「指针停在哪儿」。
 */
import { computed, onMounted, ref } from 'vue'
import { useTheme } from 'vuetify'
import {
  dataIsIncomplete,
  fmtGB,
  fmtNum,
  fmtPercent,
  groupByDisk,
  levelLabel,
  levelOf,
  scoreLevel,
  splitAiText,
} from '../utils/report'
import '../styles/tokens.css'
import '../styles/components.css'

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: '' },
  sourcePluginId: { type: String, default: '' },
})

// 运行实例 ID 优先用 pluginId，虚拟分身场景下才是 sourcePluginId
const pid = computed(() => props.pluginId || props.sourcePluginId || '')

/**
 * 明暗。
 *
 * 不用 `.v-theme--dark`：MoviePilot 的 Vuetify 主题名叫 `plain` / `glass`，
 * 明暗是主题对象的 `dark` 字段，类名不随明暗变。宿主 DOM 上不存在
 * `.v-theme--dark`，写它的规则在真机永远不命中（细节见 tokens.css 顶部）。
 *
 * 读 current.dark 后自己在根节点挂 `mb-dark`，用同元素选择器取暗色变量，
 * 不依赖祖先链——详情页也在 VDialog 里，会被 teleport 到 body。
 */
const theme = useTheme()
const isDark = computed(() => theme?.global?.current?.value?.dark === true)

const state = ref('loading') // loading | ready | empty | error
const errorText = ref('')
const payload = ref(null)
const openKeys = ref(new Set())
const aiOpen = ref(false)
const running = ref(false)

const score = computed(() => Number(payload.value?.score ?? 0))
const status = computed(() => payload.value?.status || '')
const level = computed(() => scoreLevel(score.value))
const report = computed(() => payload.value?.report || null)
const snapshot = computed(() => report.value?.snapshot || null)
const alerts = computed(() => report.value?.alerts || [])
const incomplete = computed(() => dataIsIncomplete(snapshot.value))
const disks = computed(() => groupByDisk(snapshot.value?.storages))
const ai = computed(() => splitAiText(report.value?.ai_summary))

/**
 * 指针位置：同时给出两个百分比，方向交给 CSS 决定。
 *
 * 桌面端是竖尺（分越低越靠下，用 top），移动端是横尺（分越高越靠右，用 left）。
 * 这里直接算好百分比字符串，不在 CSS 里做 `calc(100 - var(--x))`——
 * 自定义属性经过 Vue 的 style 绑定后是字符串，参与数学运算并不可靠。
 */
const needlePos = computed(() => {
  const v = Math.max(0, Math.min(100, score.value))
  return { '--mb-top': `${100 - v}%`, '--mb-left': `${v}%` }
})

/** 磁盘越线阈值，从后端配置读不到时按 90 */
const threshold = ref(90)

async function load() {
  state.value = 'loading'
  try {
    const res = await props.api.get(`plugin/${pid.value}/report`)
    // 宿主统一三键响应：success / message / data
    if (!res || res.success === false) {
      if (res && /尚无巡检/.test(res.message || '')) {
        state.value = 'empty'
        return
      }
      state.value = 'error'
      errorText.value = res?.message || '未能读取巡检结果'
      return
    }
    payload.value = res.data
    state.value = 'ready'
  } catch (err) {
    state.value = 'error'
    errorText.value = err?.message || '请求失败，请检查网络或插件状态'
  }
}

async function runNow() {
  if (running.value) return
  running.value = true
  try {
    const res = await props.api.post(`plugin/${pid.value}/run`)
    if (res && res.success === false) {
      errorText.value = res.message || '巡检未能完成'
    }
    await load()
  } catch (err) {
    errorText.value = err?.message || '巡检请求失败'
  } finally {
    running.value = false
  }
}

function toggleAlert(alert, index) {
  const key = alert.dedupe_key || `${alert.kind}-${index}`
  const next = new Set(openKeys.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  openKeys.value = next
}

function alertKey(alert, index) {
  return alert.dedupe_key || `${alert.kind}-${index}`
}

/** 磁盘告警的明细与下方表格重复，页面有表格时改用指路语 */
function alertLines(alert) {
  const detail = String(alert.detail || '').trim()
  if (alert.kind === 'storage_low' && disks.value.length) {
    return ['各盘使用率与剩余容量见下方「存储余量」表格。']
  }
  if (!detail) return [alert.title]
  return detail.split('\n').filter(Boolean)
}

function diskPctClass(disk) {
  if (disk.percent >= 95) return 'critical'
  if (disk.low) return 'warning'
  return 'ok'
}

onMounted(load)
</script>

<template>
  <div class="mb-root" :class="{ 'mb-dark': isDark }">
    <!-- 加载态：骨架，不是空白 -->
    <div v-if="state === 'loading'" class="mb-shell">
      <div class="mb-gauge" aria-hidden="true">
        <div class="mb-gauge__track" />
      </div>
      <div class="mb-body">
        <div class="mb-skel" style="width: 180px; height: 46px; margin-bottom: 12px" />
        <div class="mb-skel" style="width: 120px; height: 14px; margin-bottom: 24px" />
        <div class="mb-skel" style="width: 100%; height: 60px; margin-bottom: 10px" />
        <div class="mb-skel" style="width: 100%; height: 92px" />
      </div>
    </div>

    <!-- 空态：说清「怎么办」，不是只说「没有」 -->
    <div v-else-if="state === 'empty'" class="mb-shell">
      <div class="mb-gauge" aria-hidden="true">
        <div class="mb-gauge__track" />
      </div>
      <div class="mb-body">
        <div class="mb-empty">
          <div class="mb-empty__title">还没有巡检记录</div>
          <p>插件启用后会在设定时间自动巡检一次，也可以现在手动执行。</p>
          <button class="mb-btn mb-btn--primary" :disabled="running" @click="runNow">
            {{ running ? '正在巡检…' : '立即巡检' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 错误态：给出原因，不是笼统的「出错了」 -->
    <div v-else-if="state === 'error'" class="mb-shell">
      <div class="mb-gauge" aria-hidden="true">
        <div class="mb-gauge__track" />
      </div>
      <div class="mb-body">
        <div class="mb-note mb-note--error" role="alert">
          <div>
            <span class="mb-note__title">读取失败</span>
            {{ errorText || '未知原因' }}
          </div>
        </div>
        <button class="mb-btn" @click="load">重试</button>
      </div>
    </div>

    <!-- 正常态 -->
    <div v-else class="mb-shell">
      <!-- 记忆点：刻度尺 -->
      <div class="mb-gauge" role="img" :aria-label="`健康分 ${score}，满分 100`">
        <div class="mb-gauge__track">
          <div class="mb-gauge__threshold"><span class="mb-gauge__th">60</span></div>
          <div class="mb-gauge__needle" :style="needlePos" />
        </div>
        <div class="mb-gauge__cap">0 — 100</div>
      </div>

      <div class="mb-body">
        <!-- 结论区 -->
        <div class="mb-head mb-reveal">
          <div>
            <div class="mb-score" :style="{ color: `var(--mb-${level})` }">
              {{ score }}<span class="mb-score__of"> / 100</span>
            </div>
            <div class="mb-status">
              <span class="mb-dot" :class="`mb-dot--${level}`" />
              <span>{{ status }}</span>
            </div>
          </div>

          <div v-if="!incomplete" class="mb-facts">
            <span class="mb-fact" :class="{ 'mb-fact--zero': !snapshot.subscribe_total }">
              <b class="mb-fact__num">{{ fmtNum(snapshot.subscribe_total) }}</b>订阅
            </span>
            <span class="mb-fact" :class="{ 'mb-fact--zero': !snapshot.subscribe_active }">
              <b class="mb-fact__num">{{ fmtNum(snapshot.subscribe_active) }}</b>进行中
            </span>
            <span class="mb-fact" :class="{ 'mb-fact--zero': !snapshot.missing_episodes }">
              <b class="mb-fact__num">{{ fmtNum(snapshot.missing_episodes) }}</b>缺集
            </span>
            <span class="mb-fact" :class="{ 'mb-fact--zero': !snapshot.transfer_recent }">
              <b class="mb-fact__num">{{ fmtNum(snapshot.transfer_recent) }}</b>整理
            </span>
            <span class="mb-fact" :class="{ 'mb-fact--zero': !snapshot.download_recent }">
              <b class="mb-fact__num">{{ fmtNum(snapshot.download_recent) }}</b>下载
            </span>
          </div>
        </div>

        <div class="mb-stamp mb-reveal">
          <span>采集 {{ snapshot.collected_at }}</span>
          <span v-if="snapshot.latest_transfer_at">最近入库 {{ snapshot.latest_transfer_at }}</span>
          <span v-if="incomplete" style="color: var(--mb-warning)">
            订阅 / 整理 / 下载数据为空
          </span>
        </div>

        <!-- 数据可信度：警告必须留，但只留一条 -->
        <div v-if="incomplete" class="mb-note mb-note--warning mb-reveal" role="status">
          <div>
            <span class="mb-note__title">本次数据可能不完整</span>
            订阅、整理、下载三项均为 0，而最近入库时间较早，本次结论可能建立在缺失数据上。
            <template v-if="snapshot.idle_hours != null">
              距最近一次成功整理已 {{ Math.round(snapshot.idle_hours) }} 小时。
            </template>
          </div>
        </div>

        <div v-if="snapshot.errors?.length" class="mb-note mb-note--error mb-reveal" role="alert">
          <div>
            <span class="mb-note__title">部分数据未能读取</span>
            <div v-for="(e, i) in snapshot.errors.slice(0, 4)" :key="i">{{ e }}</div>
          </div>
        </div>

        <!-- AI 解读：默认收起，标题只放第一句 -->
        <div v-if="ai.head" class="mb-ai mb-reveal">
          <button
            class="mb-ai__head"
            :aria-expanded="aiOpen"
            @click="aiOpen = !aiOpen"
          >
            <span class="mb-ai__tag">AI</span>
            <span class="mb-ai__headline">{{ ai.head }}</span>
            <svg
              v-if="ai.rest"
              class="mb-alert__chevron"
              :class="{ 'mb-alert--open': aiOpen }"
              width="12" height="12" viewBox="0 0 12 12"
              fill="none" stroke="currentColor" stroke-width="1.6"
              aria-hidden="true"
              :style="{ transform: aiOpen ? 'rotate(90deg)' : 'none' }"
            >
              <path d="M4 2l4 4-4 4" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
          </button>
          <div v-if="aiOpen && ai.rest" class="mb-ai__body">{{ ai.rest }}</div>
        </div>

        <!-- 异常 -->
        <div class="mb-sec mb-reveal">
          <span class="mb-sec__label">异常</span>
          <span class="mb-sec__count">{{ alerts.length }}</span>
          <span class="mb-sec__rule" />
        </div>

        <div v-if="alerts.length" class="mb-alerts">
          <div
            v-for="(alert, i) in alerts"
            :key="alertKey(alert, i)"
            class="mb-alert"
            :class="[
              `mb-alert--${levelOf(alert)}`,
              { 'mb-alert--open': openKeys.has(alertKey(alert, i)) },
            ]"
          >
            <button
              class="mb-alert__head"
              :aria-expanded="openKeys.has(alertKey(alert, i))"
              @click="toggleAlert(alert, i)"
            >
              <span class="mb-alert__level">{{ levelLabel(alert) }}</span>
              <span class="mb-alert__title">{{ alert.title }}</span>
              <svg
                class="mb-alert__chevron"
                width="12" height="12" viewBox="0 0 12 12"
                fill="none" stroke="currentColor" stroke-width="1.6"
                aria-hidden="true"
              >
                <path d="M4 2l4 4-4 4" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
            </button>
            <div v-if="openKeys.has(alertKey(alert, i))" class="mb-alert__panel">
              <div v-for="(line, j) in alertLines(alert)" :key="j" class="mb-alert__line">
                {{ line }}
              </div>
            </div>
          </div>
        </div>
        <div v-else class="mb-alert" style="border-left-color: var(--mb-ok)">
          <div class="mb-alert__head" style="cursor: default">
            <span class="mb-alert__level" style="color: var(--mb-ok); background: var(--mb-ok-soft)">
              正常
            </span>
            <span class="mb-alert__title">本次巡检未发现异常</span>
          </div>
        </div>

        <!-- 存储 -->
        <template v-if="disks.length">
          <div class="mb-sec">
            <span class="mb-sec__label">存储余量</span>
            <span class="mb-sec__count">{{ disks.length }} 块盘</span>
            <span class="mb-sec__rule" />
          </div>
          <table class="mb-table">
            <thead>
              <tr>
                <th>磁盘</th>
                <th>使用率</th>
                <th class="mb-col-free">剩余 / 总量</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="disk in disks" :key="disk.key">
                <td>
                  <div class="mb-disk__name">{{ disk.disk }}</div>
                  <div v-if="disk.dirs.length" class="mb-disk__dirs">
                    {{ disk.dirs.join('、') }}
                  </div>
                </td>
                <td>
                  <span class="mb-pct" :class="`mb-pct--${diskPctClass(disk)}`">
                    {{ fmtPercent(disk.percent) }}%
                  </span>
                  <!-- 越线标记跟着使用率走：窄屏隐藏第四列后，它不能丢 -->
                  <span v-if="disk.percent >= threshold" class="mb-flag mb-flag--on">已越线</span>
                </td>
                <td class="mb-num mb-col-free" style="color: var(--mb-muted)">
                  {{ fmtGB(disk.free) }} / {{ fmtGB(disk.total) }} GB
                </td>
              </tr>
            </tbody>
          </table>
          <div class="mb-hint">
            同一磁盘上的多个目录共享容量，已按磁盘归并；使用率超过 {{ threshold }}% 记为越线。
          </div>
        </template>

        <!-- 服务与连接 -->
        <template v-if="snapshot.mediaservers?.length || snapshot.downloaders?.length">
          <div class="mb-sec">
            <span class="mb-sec__label">服务与连接</span>
            <span class="mb-sec__rule" />
          </div>
          <div v-if="snapshot.mediaservers?.length" class="mb-svc-row">
            <span class="mb-svc-label">媒体服务器</span>
            <span
              v-for="s in snapshot.mediaservers"
              :key="s.name"
              class="mb-svc"
              :class="{ 'mb-svc--down': !s.ok }"
            >
              <span class="mb-dot" :class="s.ok ? 'mb-dot--ok' : 'mb-dot--critical'" />
              {{ s.name }}
            </span>
          </div>
          <div v-if="snapshot.downloaders?.length" class="mb-svc-row">
            <span class="mb-svc-label">下载器</span>
            <span
              v-for="d in snapshot.downloaders"
              :key="d.name"
              class="mb-svc"
              :class="{ 'mb-svc--down': !d.ok }"
            >
              <span class="mb-dot" :class="d.ok ? 'mb-dot--ok' : 'mb-dot--critical'" />
              {{ d.name }}
            </span>
          </div>
        </template>

        <!-- 操作 -->
        <div class="mb-actions">
          <button class="mb-btn mb-btn--primary" :disabled="running" @click="runNow">
            {{ running ? '正在巡检…' : '立即巡检' }}
          </button>
          <button class="mb-btn" @click="load">刷新</button>
          <span class="mb-actions__note">只读取数据，不修改任何媒体文件</span>
        </div>
      </div>
    </div>
  </div>
</template>
