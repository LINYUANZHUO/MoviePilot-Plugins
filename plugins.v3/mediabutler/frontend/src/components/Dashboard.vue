<script setup>
/**
 * 影库体检 · 仪表盘卡片
 *
 * 这个组件不是可选项。插件声明了 `get_render_mode() -> ("vue", ...)` 之后，
 * 宿主前端 `DashboardElement.vue` 的分支是这样的：
 *
 *   pluginRenderMode === 'vue'     → loadRemoteComponent(id, 'Dashboard')
 *   pluginRenderMode === 'vuetify' → 才去渲染 get_dashboard() 的 elements
 *
 * 也就是说 Vue 模式下 `get_dashboard()` 返回的元素**一个都不会被渲染**，
 * 宿主只拿它的 attrs（标题、刷新间隔）和 cols。没暴露 `./Dashboard` 的话，
 * 首页那张卡片就是一片空白——而且控制台只会报一句「加载远程组件失败」，
 * 不装插件的人根本看不出来缺了什么。
 *
 * 卡片空间只有详情页的一小格，所以这里只回答「要不要点进去」：
 * 分数、一句话状态、最严重的一条异常。明细全部留在详情页。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useTheme } from 'vuetify'
import { fmtNum, scoreLevel } from '../utils/report'
import '../styles/tokens.css'
import '../styles/components.css'

const props = defineProps({
  // 宿主传入的仪表盘描述（含 id / key / attrs / render_mode）
  config: { type: Object, default: () => ({}) },
  // 宿主当前是否允许发起请求。卡片在屏幕外或页面切走时为 false，
  // 此时不该白打接口——首页可能同时挂十几个插件卡片。
  allowRefresh: { type: Boolean, default: true },
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: '' },
  sourcePluginId: { type: String, default: '' },
})

// 虚拟分身场景下取不到实例 ID 时退回源插件 ID
const pid = computed(() => props.pluginId || props.sourcePluginId || '')

/*
 * 明暗：读主题对象的 dark 字段，自己挂 `mb-dark`。
 * 不要用 `.v-theme--dark`——宿主主题名叫 plain / glass，类名不随明暗变，
 * 那条规则在真机永远不命中（详见 tokens.css 顶部说明）。
 */
const theme = useTheme()
const isDark = computed(() => theme?.global?.current?.value?.dark === true)

const state = ref('loading') // loading | ready | empty | error
const payload = ref(null)
const errorText = ref('')

const score = computed(() => Number(payload.value?.score ?? 0))
const status = computed(() => payload.value?.status || '')
const level = computed(() => scoreLevel(score.value))
const report = computed(() => payload.value?.report || null)
const snapshot = computed(() => report.value?.snapshot || null)
const alerts = computed(() => report.value?.alerts || [])

/**
 * 最该被看见的那一条。
 *
 * 后端已经把 alerts 按严重程度排过序（严重 → 注意 → 提示），
 * 所以取第一条就是最严重的，不需要前端再排一次。
 */
const topAlert = computed(() => alerts.value[0] || null)

// 防止组件销毁后迟到的响应改状态
let alive = true
let timer = null

/**
 * 拉取最近一次巡检结果。
 *
 * `allowRefresh` 为 false 且已有数据时直接返回：宿主在卡片不可见时会
 * 把它置为 false，这时候重复请求只是浪费。
 */
async function load() {
  if (!pid.value) {
    state.value = 'error'
    errorText.value = '缺少插件 ID'
    return
  }
  if (!props.allowRefresh && payload.value) return
  // 已有数据时不显示骨架，避免定时刷新让卡片闪一下
  if (!payload.value) state.value = 'loading'
  try {
    const res = await props.api.get(`plugin/${pid.value}/report`)
    if (!alive) return
    if (!res || res.success === false) {
      // 「尚无巡检记录」是正常状态，不是错误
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
    if (!alive) return
    state.value = 'error'
    errorText.value = err?.message || '请求失败'
  }
}

watch(() => props.allowRefresh, enabled => {
  if (enabled) load()
})

onMounted(() => {
  load()
  /*
   * 自己定时刷新，间隔取 get_dashboard 的 attrs.refresh。
   *
   * Vue 模式下宿主照样会按 attrs.refresh 重新请求 /plugin/dashboard/...，
   * 但那只是刷新 config 对象，组件不会重新挂载，数据还是得自己取。
   */
  const seconds = Number(props.config?.attrs?.refresh) || 0
  if (seconds > 0) timer = window.setInterval(load, seconds * 1000)
})

onBeforeUnmount(() => {
  alive = false
  if (timer) window.clearInterval(timer)
})
</script>

<template>
  <!--
    `mb-root` 不能省：tokens.css 把全部 CSS 变量定义在 .mb-root 上，
    少这个类，下面所有 var(--mb-*) 都会取空，颜色与字体全部失效。
    卡片里不套 .mb-shell（那是详情页的双栏骨架），只继承变量。
  -->
  <div class="mb-root mb-dash" :class="{ 'mb-dark': isDark }">
    <!-- 加载态：占位高度固定，避免数据到达时卡片跳高 -->
    <div v-if="state === 'loading'" class="mb-dash__loading">
      <div class="mb-skel" style="width: 64px; height: 32px" />
      <div class="mb-skel" style="width: 100%; height: 12px; margin-top: 10px" />
    </div>

    <div v-else-if="state === 'empty'" class="mb-dash__empty">
      还没有巡检记录，打开插件点「立即巡检」。
    </div>

    <div v-else-if="state === 'error'" class="mb-dash__empty" :style="{ color: 'var(--mb-critical)' }">
      {{ errorText }}
    </div>

    <template v-else>
      <!-- 分数是卡片里唯一需要被记住的东西，给足字号 -->
      <div class="mb-dash__head">
        <span class="mb-dash__score" :style="{ color: `var(--mb-${level})` }">{{ score }}</span>
        <div class="mb-dash__meta">
          <span class="mb-dash__status">
            <span class="mb-dot" :class="`mb-dot--${level}`" />
            {{ status }}
          </span>
          <span v-if="snapshot" class="mb-dash__facts">
            订阅 {{ fmtNum(snapshot.subscribe_total) }} · 缺 {{ fmtNum(snapshot.missing_episodes) }} 集
          </span>
        </div>
      </div>

      <!-- 异常只放一条。卡片放三条会变成第二个详情页 -->
      <div v-if="topAlert" class="mb-dash__alert" :class="`mb-dash__alert--${topAlert.level || 'info'}`">
        <span class="mb-dash__alert-level">{{ topAlert.level === 'critical' ? '严重' : topAlert.level === 'warning' ? '注意' : '提示' }}</span>
        <span class="mb-dash__alert-title">{{ topAlert.title }}</span>
      </div>
      <div v-else class="mb-dash__alert mb-dash__alert--ok">
        <span class="mb-dash__alert-level">正常</span>
        <span class="mb-dash__alert-title">本次巡检未发现异常</span>
      </div>

      <div v-if="alerts.length > 1" class="mb-dash__more">
        另有 {{ alerts.length - 1 }} 项，打开详情查看
      </div>
    </template>
  </div>
</template>

<style scoped>
/*
 * 仪表盘卡片的样式随组件 scoped 落地。
 *
 * 不复用 components.css 里的 .mb-shell：那是详情页的非对称双栏，卡片只有
 * 一格，套上去会撑出滚动条。这里只借用变量与 .mb-skel / .mb-dot 这几个
 * 与布局无关的基础件。
 */
.mb-dash {
  padding: 4px 16px 14px;
  /*
   * .mb-root 自带网点底纹、圆角与 overflow:hidden，那是给详情页整块面板用的。
   * 卡片外面已经有一层 Vuetify 的 VCard，再套一层会出来双重边框和一道
   * 与卡片内边距错位的裁切。这里只需要它带来的 CSS 变量，把外观清掉。
   */
  background-image: none;
  border-radius: 0;
  overflow: visible;
}

.mb-dash__loading {
  padding: 6px 0;
}

.mb-dash__empty {
  font-size: 13px;
  color: var(--mb-muted);
  padding: 10px 0 6px;
}

.mb-dash__head {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

.mb-dash__score {
  font-family: var(--mb-mono);
  font-size: 32px;
  line-height: 1;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  letter-spacing: -0.03em;
}

.mb-dash__meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.mb-dash__status {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
}

.mb-dash__facts {
  font-size: 11.5px;
  color: var(--mb-muted);
  font-variant-numeric: tabular-nums;
}

.mb-dash__alert {
  display: flex;
  align-items: baseline;
  gap: 7px;
  margin-top: 10px;
  padding: 7px 9px;
  border-radius: 3px;
  border-left: 2px solid var(--mb-info);
  background: var(--mb-info-soft);
  font-size: 12.5px;
  line-height: 1.5;
}

.mb-dash__alert--critical {
  border-left-color: var(--mb-critical);
  background: var(--mb-critical-soft);
}

.mb-dash__alert--warning {
  border-left-color: var(--mb-warning);
  background: var(--mb-warning-soft);
}

.mb-dash__alert--ok {
  border-left-color: var(--mb-ok);
  background: var(--mb-ok-soft);
}

.mb-dash__alert-level {
  flex: none;
  font-size: 10.5px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--mb-muted);
}

.mb-dash__alert--critical .mb-dash__alert-level {
  color: var(--mb-critical);
}

.mb-dash__alert--warning .mb-dash__alert-level {
  color: var(--mb-warning);
}

.mb-dash__alert--ok .mb-dash__alert-level {
  color: var(--mb-ok);
}

.mb-dash__alert-title {
  min-width: 0;
  /*
   * 最多两行，超出才省略。
   *
   * 一开始写的是单行 nowrap + ellipsis，看着干净，但中文标题经常带盘符，
   * 比如「2 块磁盘剩余空间不足（qb_1、qb_3）」——单行会把括号里的
   * 盘符裁掉，而那正是用户要的信息。两行是这个尺寸下的折中。
   */
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  line-height: 1.45;
}

.mb-dash__more {
  margin-top: 7px;
  font-size: 11.5px;
  color: var(--mb-faint);
}
</style>
