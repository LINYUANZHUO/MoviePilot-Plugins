<script setup>
/**
 * 详情页。
 *
 * ## 为什么这个页面值得上 Vue
 *
 * JSON 模式**没有响应式**：``PageRender.vue`` 每次把整棵 JSON 树静态渲染
 * 一遍，点 tab 只换 ``modelValue``，内容区不跟着变。所以三个分区必须靠
 * Vue 自己的状态切换——这是本次迁移唯一的硬理由。
 * （提交 13fc50b 曾整体回退过一版 Vue，理由是「信息量差不多，却要多维护
 * 三套机制」。这次要真 tabs，理由成立；但那三个坑仍然要避，见下。）
 *
 * ## 数据只有一个来源
 *
 * 全部走 ``plugin/PTRuleKeeper/report``。不要在组件里重算业务口径
 * （分享率、缺失值、分组顺序）——后端 ``payload.py`` 已经按「缺失不是 0」
 * 「分组顺序即优先级」算好了。前端重算一遍，两处口径迟早漂，而且漂了不报错。
 *
 * ## 三个必须避开的 0.0.7 遗留坑
 *
 * 1. **不自造主题。** 只写 ``rgb(var(--v-theme-*))``。0.0.7 自建了一套色值，
 *    说明文字对比度只有 3.06:1，暗色下白纸贴黑界面。
 * 2. **根节点必须 ``width:100%``。** 插件根节点是宿主的 flex item，不给宽度
 *    会塌陷（0.0.7 空态塌成 471px）。
 * 3. **``layout`` 在 onMounted 里发。** 用于声明更适合本页的弹窗宽度，
 *    宿主默认 80rem。
 */
import { computed, onMounted, ref, watch } from 'vue'

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'PTRuleKeeper' },
})

const emit = defineEmits(['action', 'layout', 'switch', 'close'])

// ---- 状态 ----
const loading = ref(true)
const failing = ref('')
const data = ref(null)
// 三个分区。用 v-model 绑 VTabs 是唯一能让内容区跟着切换的方式
const tab = ref('overview')

/** 拉一次全量数据。宿主每次 mount 都会走这里。 */
async function load() {
  loading.value = true
  failing.value = ''
  try {
    // 用 pluginId 而不是写死类名：虚拟分身与同名实例都要能取到自己的数据
    const res = await props.api.get(`plugin/${props.pluginId}/report`)
    if (res?.success === false) {
      // 检查前的失败信封是有意义的业务状态（「还没有检查过」），
      // 不是异常。所以照常展示，不要当成崩溃。
      failing.value = res.message || '数据不可用'
      data.value = null
      return
    }
    data.value = res?.data ?? res
  } catch (err) {
    failing.value = err instanceof Error ? err.message : String(err)
    data.value = null
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  emit('layout', { maxWidth: '80rem' })
  void load()
})

// ---- 派生 ----
const stats = computed(() => data.value?.stats ?? {})
const risks = computed(() => data.value?.risks ?? [])
const sites = computed(() => data.value?.sites ?? [])
const account = computed(() => data.value?.account ?? { cells: [], available: false })
const riskGroups = computed(() => data.value?.risk_groups ?? [])
const siteGroups = computed(() => data.value?.site_groups ?? [])
const notice = computed(() => data.value?.notice || '')
const errors = computed(() => data.value?.errors ?? [])

const hasData = computed(() => Boolean(data.value))

/**
 * 站点分组里的折叠面板状态。
 *
 * ``VExpansionPanels`` 的展开态是组件自己的前端状态，后端不必记
 * 「当前展开哪个」——这正是折叠清单优于「左列表 + 右详情」的理由：
 * 后者需要会话状态，而这里的每个 tab 都是幂等的。
 */
const openSite = ref(null)

/** 按域名找站点，供展开时取明细。 */
function siteOf(domain) {
  return sites.value.find(item => item.domain === domain) || null
}

/** 可信度配色。与后端 confidence 值对应。 */
const CONF_COLOR = {
  verified: 'success',
  unverified: 'warning',
  stale: 'error',
}
function confColor(value) {
  return CONF_COLOR[value] || 'grey'
}

/** 风险级别的色。故意与可信度用不同的色系：两者含义无关。 */
const LEVEL_COLOR = {
  critical: 'error',
  warning: 'warning',
  info: 'info',
}
function levelColor(value) {
  return LEVEL_COLOR[value] || 'grey'
}

/** 数字条。每个数字都要带口径，否则用户会去 MoviePilot 里数然后对不上。 */
const heroNumbers = computed(() => {
  const s = stats.value
  const ratio = s.verified_ratio
  return [
    {
      key: 'sites',
      label: '站点',
      value: s.sites ?? 0,
      note: `MP 内 ${s.in_mp ?? 0} · 仅规则库 ${(s.sites ?? 0) - (s.in_mp ?? 0)}`,
      tone: '',
    },
    {
      key: 'action',
      label: '需立即处理',
      value: s.action ?? 0,
      note: (s.action ?? 0) > 0 ? '账号风险，现在就该看' : '没有马上要处理的事',
      tone: (s.action ?? 0) > 0 ? 'bad' : 'ok',
    },
    {
      key: 'without_rule',
      label: '缺档案站点',
      value: s.without_rule ?? 0,
      note: '正在用但不知道规矩',
      tone: (s.without_rule ?? 0) > 0 ? 'warn' : 'ok',
    },
    {
      key: 'rules',
      label: '规则条数',
      value: s.rules_total ?? 0,
      note: `已核对 ${s.rules_verified ?? 0} · ${ratio ?? 0}%`,
      tone: '',
    },
  ]
})

/** 可信度三段。并列的两个数字必须能相加，所以这里是互补的三段。 */
const confSegments = computed(() => {
  const s = stats.value
  const total = s.rules_total ?? 0
  if (!total) return []
  return [
    { key: 'verified', label: '已核对', value: s.rules_verified ?? 0, color: 'success' },
    { key: 'unverified', label: '未核对', value: s.rules_unverified ?? 0, color: 'warning' },
    { key: 'stale', label: '已过时', value: s.rules_stale ?? 0, color: 'error' },
  ]
})

/** 某一段占总体的百分比，供进度条宽度。 */
function pct(value) {
  const total = stats.value.rules_total || 0
  if (!total) return 0
  return Math.round((value / total) * 100)
}

/** 展开某站时的明细行。字段顺序按「先能不能信、再是什么」。 */
function detailRows(site) {
  const rule = site.rule
  if (!rule) return []
  const rows = []
  const push = (label, value) => {
    if (value === null || value === undefined || value === '') return
    rows.push({ label, value: String(value) })
  }
  push('H&R 模式', rule.hr_mode_label || '未查到')
  push('H&R 做种时长', rule.hr_seed_hours != null ? `${rule.hr_seed_hours} 小时` : '')
  push('H&R 截止天数', rule.hr_deadline_days != null ? `${rule.hr_deadline_days} 天` : '')
  push('不登录封号', rule.login_ban_days != null ? `${rule.login_ban_days} 天` : '')
  push('封存天数', rule.login_ban_days_sealed != null ? `${rule.login_ban_days_sealed} 天` : '')
  push('必须手动登录', rule.force_manual_login ? '是' : '')
  push('签到', rule.checkin_label || '未查到')
  push('魔力值', site.bonus_text && site.bonus_text !== '—' ? site.bonus_text : '')
  push('最近活跃', site.last_active)
  push('原文链接', rule.source_url)
  return rows
}

/** 缺哪些字段。这是「要不要去补录」的直接依据，必须显式列。 */
function missingFields(site) {
  return site.rule?.missing_fields ?? []
}

function refresh() {
  emit('action')
  void load()
}

// 宿主切换插件实例时组件会被复用，需重新取数
watch(() => props.pluginId, () => void load())
</script>

<template>
  <div class="ptrk-root">
    <!-- 加载中：用宿主自己的进度条，不自造骨架屏 -->
    <div v-if="loading" class="ptrk-loading">
      <v-progress-linear indeterminate color="primary" />
      <p class="ptrk-muted">正在读取检查结果…</p>
    </div>

    <template v-else>
      <!-- 失败：检查前是有意义的业务状态，不是崩溃 -->
      <v-alert
        v-if="failing"
        type="info"
        variant="tonal"
        density="compact"
        class="mb-3 ptrk-alert"
      >
        {{ failing }}
      </v-alert>

      <!-- 一次性回执（导入结果）。出现一次就消失，由后端 take 语义保证 -->
      <v-alert
        v-if="notice"
        type="success"
        variant="tonal"
        density="compact"
        class="mb-3 ptrk-alert"
      >
        {{ notice }}
      </v-alert>

      <!-- 采集错误：这是「还没做完」的状态，会一直留着 -->
      <v-alert
        v-for="(line, index) in errors"
        :key="index"
        type="warning"
        variant="tonal"
        density="compact"
        class="mb-2 ptrk-alert"
      >
        {{ line }}
      </v-alert>

      <template v-if="hasData">
        <!-- 数字条：四个数字 + 可信度比例 + 一句释义 -->
        <section class="ptrk-stats">
          <div class="ptrk-stats__row">
            <div
              v-for="item in heroNumbers"
              :key="item.key"
              class="ptrk-metric"
              :class="item.tone ? `ptrk-metric--${item.tone}` : ''"
            >
              <div class="ptrk-metric__value">{{ item.value }}</div>
              <div class="ptrk-metric__name">{{ item.label }}</div>
              <div class="ptrk-metric__note">{{ item.note }}</div>
            </div>
          </div>

          <div v-if="confSegments.length" class="ptrk-conf">
            <div class="ptrk-conf__bar">
              <div
                v-for="seg in confSegments"
                :key="seg.key"
                class="ptrk-conf__seg"
                :style="{ width: `${pct(seg.value)}%` }"
                :class="`ptrk-conf__seg--${seg.key}`"
              />
            </div>
            <div class="ptrk-conf__legend">
              <span v-for="seg in confSegments" :key="seg.key" class="ptrk-conf__item">
                <i class="ptrk-dot" :class="`ptrk-dot--${seg.key}`" />
                {{ seg.label }} {{ seg.value }}
              </span>
              <span v-if="(stats.rules_incomplete ?? 0) > 0" class="ptrk-conf__aside">
                另有 {{ stats.rules_incomplete }} 条缺字段
              </span>
            </div>
          </div>

          <p class="ptrk-note">
            「已核对」= 你确认过这条规则与站点原文一致；「未核对」= 内置预置或他人分享的起点数据。
          </p>
        </section>

        <!-- 三个 tab。这是整个迁移的目的：内容区真的跟着切换 -->
        <v-tabs v-model="tab" density="compact" class="ptrk-tabs">
          <v-tab value="overview" class="ptrk-tab">概览</v-tab>
          <v-tab value="risks" class="ptrk-tab">
            待处理
            <span v-if="risks.length" class="ptrk-tab-count">{{ risks.length }}</span>
          </v-tab>
          <v-tab value="sites" class="ptrk-tab">
            站点
            <span class="ptrk-tab-count">{{ sites.length }}</span>
          </v-tab>
        </v-tabs>

        <v-tabs-window v-model="tab">
          <!-- ============ 概览 ============ -->
          <v-tabs-window-item value="overview">
            <!-- 账号存量。四格全无数据时整块不出：
                 四个「—」只是把「没采到数据」排成四个方块，
                 用户还得自己推出结论

                 **刻意不用 .ptrk-cell 那套卡片**（有边框 + 彩色左边条）：
                 那一套是「待办事项」的形状，而这里是「已采到的存量」——
                 只读、不可点、没有下一步动作。用同一种外形会让扫视分不清
                 「哪些是要我处理的」，而且会和上面的三个标签抢注意力
                 （0.0.27 第一版就是这个毛病：四张带彩条的卡片比标签显眼，
                 用户压根没注意到上面还有导航）。 -->
            <section v-if="account.available" class="ptrk-section">
              <div class="ptrk-section__head">
                <h3 class="ptrk-section__title">账号存量</h3>
                <p class="ptrk-section__hint">
                  来自 MoviePilot 已采集的 {{ account.in_mp }} 个站，括号里是这一项有数据的站数
                </p>
              </div>
              <div class="ptrk-figures">
                <div
                  v-for="cell in account.cells"
                  :key="cell.key"
                  class="ptrk-figure"
                >
                  <div class="ptrk-figure__value">{{ cell.value }}</div>
                  <div class="ptrk-figure__title">{{ cell.title }}</div>
                  <div class="ptrk-figure__note">{{ cell.note }}</div>
                </div>
              </div>
            </section>

            <!-- 需要处理的规模：三格零条也显示。
                 语义是「按处理顺序看规模」，少一格会被读成「这一类没检查」。
                 这与上面账号四格「全空不出」是**刻意不同**的规则。 -->
            <section class="ptrk-section">
              <div class="ptrk-section__head">
                <h3 class="ptrk-section__title">待处理规模</h3>
                <p class="ptrk-section__hint">按处理顺序排列，先看账号风险</p>
              </div>
              <div v-if="riskGroups.length" class="ptrk-grid">
                <div
                  v-for="group in riskGroups"
                  :key="group.key"
                  class="ptrk-cell"
                  :class="`ptrk-cell--${group.color}`"
                >
                  <div class="ptrk-cell__value">{{ group.risks.length }}</div>
                  <div class="ptrk-cell__title">{{ group.title }}</div>
                  <div class="ptrk-cell__note">{{ group.hint }}</div>
                </div>
              </div>
              <p v-else class="ptrk-muted">
                没有需要处理的项目。规则库与账号都正常。
              </p>
            </section>

            <div class="ptrk-actions">
              <v-btn size="small" variant="tonal" color="primary" @click="refresh">
                重新检查
              </v-btn>
              <v-btn size="small" variant="text" @click="emit('switch')">
                修改设置
              </v-btn>
            </div>
          </v-tabs-window-item>

          <!-- ============ 待处理 ============ -->
          <v-tabs-window-item value="risks">
            <p v-if="!risks.length" class="ptrk-empty">
              没有需要处理的项目。
            </p>
            <section
              v-for="group in riskGroups"
              :key="group.key"
              class="ptrk-section"
            >
              <div class="ptrk-section__head">
                <h3 class="ptrk-section__title">
                  {{ group.title }}
                  <span class="ptrk-badge" :class="`ptrk-badge--${group.color}`">
                    {{ group.risks.length }}
                  </span>
                </h3>
                <!-- 说明只出现在这里一次。总览格里已经有一句，但那格是
                     「看规模」；这里是「看具体是哪条」，重复一句会显得啰嗦 -->
              </div>

              <div class="ptrk-risks">
                <article
                  v-for="(risk, index) in group.risks"
                  :key="`${group.key}-${index}`"
                  class="ptrk-risk"
                  :class="`ptrk-risk--${risk.level}`"
                >
                  <header class="ptrk-risk__head">
                    <span class="ptrk-chip" :class="`ptrk-chip--${risk.level}`">
                      {{ risk.level_label }}
                    </span>
                    <span class="ptrk-risk__title">{{ risk.title }}</span>
                    <!-- 站点域名贴行尾。一行里只能有一个抢剩余空间的元素，
                         两个 margin-left:auto 会变成平分（0.0.25 踩过：
                         1280px 下空出 470px） -->
                    <span class="ptrk-risk__site">{{ risk.site }}</span>
                  </header>
                  <p
                    v-for="(line, lineIndex) in risk.detail_lines"
                    :key="lineIndex"
                    class="ptrk-risk__line"
                  >
                    {{ line }}
                  </p>
                  <p v-if="risk.suggestion" class="ptrk-risk__act">
                    <span class="ptrk-arrow">→</span>{{ risk.suggestion }}
                  </p>
                </article>
              </div>
            </section>
          </v-tabs-window-item>

          <!-- ============ 站点 ============ -->
          <v-tabs-window-item value="sites">
            <p v-if="!sites.length" class="ptrk-empty">
              还没有读取到任何站点。
            </p>

            <section
              v-for="group in siteGroups"
              :key="group.title"
              class="ptrk-section"
            >
              <div class="ptrk-section__head">
                <h3 class="ptrk-section__title">
                  {{ group.title }}
                  <span class="ptrk-badge" :class="`ptrk-badge--${group.color}`">
                    {{ group.sites.length }}
                  </span>
                </h3>
                <p class="ptrk-section__hint">{{ group.hint }}</p>
              </div>

              <!-- 折叠清单而不是「左列表 + 右详情」：后者需要记「当前选中
                   哪个」，而每个 tab 都该是幂等的；折叠面板的展开态是组件
                   自己的前端状态，刷新后回到收起，没有会话状态要维护 -->
              <div class="ptrk-sites">
                <div
                  v-for="site in group.sites"
                  :key="site.domain"
                  class="ptrk-site"
                  :class="{ 'ptrk-site--open': openSite === site.domain }"
                >
                  <button
                    type="button"
                    class="ptrk-site__row"
                    @click="openSite = openSite === site.domain ? null : site.domain"
                  >
                    <span class="ptrk-site__name">{{ site.name }}</span>
                    <!-- 域名槽位**始终占位**（没有域名时留空）：
                         这一行是固定四列的网格，少一个子元素会让后面三列的
                         起点整体左移，于是每行的「H&R」都从不同的 x 开始，
                         整片清单看起来像没对齐的表格 -->
                    <span class="ptrk-site__domain">{{
                      site.domain !== site.name ? site.domain : ''
                    }}</span>

                    <!-- 三条硬要求。missing 的淡化成「未查到」——
                         缺资料不是缺格子，而是缺那句解释 -->
                    <span class="ptrk-site__keys">
                      <span
                        v-for="item in site.key_items"
                        :key="item.label"
                        class="ptrk-key"
                        :class="{ 'ptrk-key--missing': item.missing }"
                      >
                        {{ item.label }} <b>{{ item.value }}</b>
                      </span>
                    </span>

                    <span
                      class="ptrk-chip ptrk-site__state"
                      :class="`ptrk-chip--${site.confidence || 'none'}`"
                    >
                      {{ site.has_rule ? (site.confidence_label || '未核对') : '待补充' }}
                    </span>
                  </button>

                  <div v-if="openSite === site.domain" class="ptrk-site__body">
                    <!-- 降级要明说：标了「已核对」但拿不出原文，与真的核对过
                         是两件事，静默降级会让用户以为自己的核对丢了 -->
                    <p v-if="site.confidence_downgraded" class="ptrk-warn">
                      这条规则标着「已核对」，但缺原文摘录或链接，已按「未核对」显示。
                    </p>

                    <p v-if="!site.has_rule" class="ptrk-muted">
                      这个站没有规则档案——插件不知道它的 H&amp;R、登录与签到要求。
                      补一份档案后才会参与风险判断。
                    </p>

                    <template v-else>
                      <div v-if="detailRows(site).length" class="ptrk-detail">
                        <div
                          v-for="row in detailRows(site)"
                          :key="row.label"
                          class="ptrk-detail__row"
                        >
                          <span class="ptrk-detail__k">{{ row.label }}</span>
                          <span class="ptrk-detail__v">{{ row.value }}</span>
                        </div>
                      </div>

                      <p v-if="missingFields(site).length" class="ptrk-warn">
                        还缺这些关键项：{{ missingFields(site).join('、') }}
                      </p>

                      <div class="ptrk-detail__meta">
                        <span v-if="site.source_label">来源：{{ site.source_label }}</span>
                        <span v-if="site.last_active">最近活跃：{{ site.last_active }}</span>
                        <span v-if="site.upload_text !== '—'">
                          上传 {{ site.upload_text }} / 下载 {{ site.download_text }}
                        </span>
                        <span v-if="site.ratio_text">分享率 {{ site.ratio_text }}</span>
                      </div>

                      <a
                        v-if="site.rule.source_url"
                        class="ptrk-link"
                        :href="site.rule.source_url"
                        target="_blank"
                        rel="noopener noreferrer"
                      >查看站点规则原文</a>
                    </template>
                  </div>
                </div>
              </div>
            </section>
          </v-tabs-window-item>
        </v-tabs-window>
      </template>
    </template>
  </div>
</template>

<style scoped>
/* ============================================================================
 * 全部选择器都限定在 .ptrk-root 下。
 *
 * 插件 CSS 会被注入宿主主文档的 <head>，裸选择器（.v-card / html / body）
 * 会改到整个主程序——0.0.7 踩过一次，整个 MoviePilot 的卡片都变了样。
 * ========================================================================= */

.ptrk-root {
  /* 根节点是宿主的 flex item，不给 width 会塌陷（0.0.7 空态塌成 471px）。
     这不是防御性写法，是必须的。 */
  width: 100%;
  /* 左右 18px 是给内容与弹窗边框之间的呼吸位。宿主弹窗自己**没有**内边距，
     原来的 2px 让数字条的边框几乎贴着弹窗边缘，看起来像被裁掉了。
     上下留得比左右小：上方已经紧接标题栏，下方要接下一个区块。 */
  padding: 10px 18px 22px;
  /* 只读宿主主题变量，不自建色值：自写的 tokens 不跟随明暗，
     0.0.7 的说明文字对比度只有 3.06:1。 */
  color: rgb(var(--v-theme-on-surface));
  font-size: .875rem;
  line-height: 1.55;
}

.ptrk-muted {
  margin: 8px 0;
  font-size: .8rem;
  color: rgba(var(--v-theme-on-surface), .6);
}
.ptrk-note {
  margin: 8px 0 0;
  font-size: .74rem;
  line-height: 1.6;
  color: rgba(var(--v-theme-on-surface), .58);
}
.ptrk-empty {
  padding: 24px 0;
  text-align: center;
  color: rgba(var(--v-theme-on-surface), .6);
}
.ptrk-warn {
  margin: 8px 0;
  padding: 6px 10px;
  border-radius: 6px;
  font-size: .76rem;
  color: rgb(var(--v-theme-on-surface));
  background: rgba(var(--v-theme-warning), .12);
}
.ptrk-alert {
  margin-bottom: 8px;
}

/* ---- 数字条 ---- */
.ptrk-stats {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid rgba(var(--v-theme-on-surface), .1);
  background: rgba(var(--v-theme-on-surface), .02);
}
.ptrk-stats__row {
  display: flex;
  flex-wrap: wrap;
  /* 大间距交给各块自己的 padding，不用统一 gap：
     .ptrk{gap:14px} × 16 子项会凭空多出 224px 纯空白（踩过） */
  gap: 4px 0;
}
.ptrk-metric {
  flex: 1 1 0;
  /* 116px 是「四个字标签 + 三位数字」不折行的下限 */
  min-width: 116px;
  padding-right: 12px;
}
.ptrk-metric__value {
  font-size: 1.5rem;
  font-weight: 700;
  line-height: 1.15;
  /* 等宽数字，竖排时小数点能对齐 */
  font-variant-numeric: tabular-nums;
}
.ptrk-metric__name {
  font-size: .76rem;
  font-weight: 600;
  color: rgba(var(--v-theme-on-surface), .78);
}
.ptrk-metric__note {
  font-size: .7rem;
  color: rgba(var(--v-theme-on-surface), .52);
}
.ptrk-metric--bad .ptrk-metric__value {
  color: rgb(var(--v-theme-error));
}
.ptrk-metric--warn .ptrk-metric__value {
  color: rgb(var(--v-theme-warning));
}

/* ---- 可信度比例条 ---- */
.ptrk-conf {
  margin-top: 12px;
}
.ptrk-conf__bar {
  display: flex;
  height: 6px;
  border-radius: 3px;
  overflow: hidden;
  background: rgba(var(--v-theme-on-surface), .08);
}
.ptrk-conf__seg--verified {
  background: rgb(var(--v-theme-success));
}
.ptrk-conf__seg--unverified {
  background: rgb(var(--v-theme-warning));
}
.ptrk-conf__seg--stale {
  background: rgb(var(--v-theme-error));
}
.ptrk-conf__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin-top: 6px;
  font-size: .72rem;
  color: rgba(var(--v-theme-on-surface), .66);
}
.ptrk-conf__item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}
/* 「另有 N 条缺字段」与上面三段**正交**，不能排进比例里：
   并排放会被读成 17+7+6=30 vs 总数 24。所以用「另有」并靠边。 */
.ptrk-conf__aside {
  margin-left: auto;
  white-space: nowrap;
  color: rgba(var(--v-theme-on-surface), .52);
}
.ptrk-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
}
.ptrk-dot--verified {
  background: rgb(var(--v-theme-success));
}
.ptrk-dot--unverified {
  background: rgb(var(--v-theme-warning));
}
.ptrk-dot--stale {
  background: rgb(var(--v-theme-error));
}

/* ---- tab ---- */
/**
 * 三个分区入口必须**一眼看出是「换页的控件」**，不能被下面的内容压过去。
 *
 * 0.0.27 第一版只留了 Vuetify 默认样式（一行文字 + 2px 下划线），之后的实测：
 * 上面是数字条，下面是四张「白底 + 边框 + 彩色左边条」的格子，三个标签夹在
 * 中间既没有底色也没有形状，扫视时最先跳出来的是那些卡片，**标签本身被跳过**
 * ——用户的原话是「第一眼看到的是下面的卡片样式」。
 *
 * 只给选中项加一层淡底也**不够**（试过）：剩下两个仍是纯文字，整组看起来
 * 还是「一段说明文字里的几个词」。判据不是「选中项有没有颜色」，而是
 * **整组是不是一个独立的控件**——所以做成分段控件：一条浅底轨道 + 胶囊，
 * 选中的那颗填实色。
 *
 * `.v-tab.v-tab` 是刻意重复的：Vuetify 自己的 `.v-tab.v-tab.v-btn` 是三段
 * 类名（含 `border-radius: 0`），单写 `.v-tab` 压不过它，改了不生效也不报错。
 */
.ptrk-tabs {
  margin-top: 18px;
  margin-bottom: 12px;
  /* 宽度跟着内容，不拉满：拉满会变成一条横幅，像标题栏而不像控件 */
  width: fit-content;
  /* 轨道高度必须比胶囊高出一圈——否则胶囊底边会被裁掉。
   *
   * `.v-tabs` 是 border-box，`height: var(--v-tabs-height)`，padding 从里面扣；
   * 而 `.v-slide-group__container` 带 `overflow-y: hidden`。density=compact
   * 给的是 36px，扣掉上下各 4px padding 只剩 28px，胶囊设 32px 就超出 4px，
   * **底边连同圆角一起被裁**——表现是文字看起来贴着下边缘、胶囊下方是平角，
   * 上方却空出一截。改了不报错，只有截图能看出来（0.0.28 就是这样）。
   *
   * 40 = 32（胶囊高度）+ 4×2（轨道 padding）。**改胶囊高度必须同步改这里**，
   * 守卫在 tests/v3/ptrulekeeper/test_page_layout.py。
   */
  --v-tabs-height: 40px;
  padding: 4px;
  border-radius: 10px;
  background: rgba(var(--v-theme-on-surface), .06);
}
.ptrk-tabs :deep(.v-tab.v-tab) {
  min-width: auto;
  height: 32px;
  margin: 0;
  padding: 0 14px;
  border-radius: 7px;
  font-size: .82rem;
  font-weight: 600;
  letter-spacing: 0;
  /* `.v-btn` 自带 `text-indent: 0.0893em`（≈1.2px），用来补偿它自己的
     letter-spacing。上面已经把 letter-spacing 归零，这个缩进就成了纯偏移：
     实测左右留白 15.2 : 14.0，文字整体偏右一个像素级。要一起归零，
     否则「差不多居中」会在每个标签上重复一次。 */
  text-indent: 0;
  text-transform: none;
  color: rgba(var(--v-theme-on-surface), .7);
}
/* 选中态靠**填实色 + 反白字**：淡底在浅色主题下几乎看不出，
   而这里需要与下面卡片的「白底 + 彩条」形成完全不同的形状 */
.ptrk-tabs :deep(.v-tab--selected.v-tab) {
  color: rgb(var(--v-theme-on-primary));
  background: rgb(var(--v-theme-primary));
}
/* 默认的 2px 下划线在胶囊里会横穿圆角，且与填色重复 */
.ptrk-tabs :deep(.v-tab__slider) {
  opacity: 0;
}
.ptrk-tab-count {
  margin-left: 6px;
  padding: 0 6px;
  border-radius: 999px;
  font-size: .66rem;
  font-variant-numeric: tabular-nums;
  /* 未选中时是「标签的一部分」，选中后要能在实色底上读出来 */
  background: rgba(var(--v-theme-on-surface), .12);
}
.ptrk-tabs :deep(.v-tab--selected .ptrk-tab-count) {
  color: rgb(var(--v-theme-primary));
  background: rgb(var(--v-theme-on-primary));
}

/* ---- 区块 ---- */
.ptrk-section {
  /* 大间距由区块自己给，不用父级 gap：见 .ptrk-stats__row 的说明 */
  margin-top: 14px;
}
.ptrk-section__head {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin-bottom: 8px;
}
.ptrk-section__title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  font-size: .9rem;
  font-weight: 700;
}
.ptrk-section__hint {
  margin: 0;
  font-size: .74rem;
  color: rgba(var(--v-theme-on-surface), .56);
}

/* ---- 存量数字（只读，不是卡片）----
 *
 * 与 .ptrk-cell 的区别在这里，**不要把两者合并**：
 *
 * | | 存量（本节） | 待办（.ptrk-cell） |
 * |---|---|---|
 * | 语义 | 已经采到的数据 | 等我处理的事项 |
 * | 可点 | 否 | 概念上是一条待办 |
 * | 外形 | 无边框、无彩条、数字为主 | 有边框 + 左侧 3px 彩条 |
 *
 * 两者都是「一行几个数字」，很容易被写成同一套样式，但外观一样之后
 * 用户扫视时**分不出哪块需要动手**。而且带彩条的方块比一行文字更像
 * 可点的东西，会把上面的标签压过去。 */
.ptrk-figures {
  display: flex;
  flex-wrap: wrap;
  /* 列之间用竖线分隔，不用边框：竖线是「同一组的几项」，
     边框是「一张卡片」，后者会与待办格子混淆 */
  gap: 0;
}
.ptrk-figure {
  flex: 1 1 0;
  min-width: 116px;
  padding: 2px 14px;
}
.ptrk-figure:first-child {
  padding-left: 0;
}
.ptrk-figure + .ptrk-figure {
  border-left: 1px solid rgba(var(--v-theme-on-surface), .12);
}
.ptrk-figure__value {
  font-size: 1.28rem;
  font-weight: 700;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}
.ptrk-figure__title {
  font-size: .76rem;
  font-weight: 600;
  color: rgba(var(--v-theme-on-surface), .78);
}
.ptrk-figure__note {
  font-size: .7rem;
  color: rgba(var(--v-theme-on-surface), .52);
}

/* ---- 待办格子（原来的 .ptrk-cell）---- */
.ptrk-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.ptrk-cell {
  flex: 1 1 0;
  min-width: 116px;
  /* 上限是为了「只有一个格子」的情形：flex:1 会让它撑满整行，
     变成一条 1244px 宽、右边全空的横条——既不像摘要也不像按钮，
     而且比上面的标签更抢眼。四格时每格约 305px，碰不到这个上限。 */
  max-width: 360px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid rgba(var(--v-theme-on-surface), .1);
  border-left: 3px solid rgba(var(--v-theme-on-surface), .2);
}
.ptrk-cell--info {
  border-left-color: rgb(var(--v-theme-info));
}
.ptrk-cell--warning {
  border-left-color: rgb(var(--v-theme-warning));
}
.ptrk-cell--success {
  border-left-color: rgb(var(--v-theme-success));
}
.ptrk-cell--error {
  border-left-color: rgb(var(--v-theme-error));
}
.ptrk-cell--grey {
  border-left-color: rgba(var(--v-theme-on-surface), .3);
}
.ptrk-cell--optional {
  border-left-color: rgb(var(--v-theme-info));
}
.ptrk-cell--data {
  border-left-color: rgb(var(--v-theme-warning));
}
.ptrk-cell--action {
  border-left-color: rgb(var(--v-theme-error));
}
.ptrk-cell__value {
  font-size: 1.15rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.ptrk-cell__title {
  font-size: .76rem;
  font-weight: 600;
}
.ptrk-cell__note {
  font-size: .7rem;
  color: rgba(var(--v-theme-on-surface), .52);
}

/* ---- 风险卡片 ---- */
.ptrk-risks {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ptrk-risk {
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid rgba(var(--v-theme-on-surface), .1);
  border-left: 3px solid rgba(var(--v-theme-on-surface), .2);
}
.ptrk-risk--critical {
  border-left-color: rgb(var(--v-theme-error));
}
.ptrk-risk--warning {
  border-left-color: rgb(var(--v-theme-warning));
}
.ptrk-risk--info {
  border-left-color: rgb(var(--v-theme-info));
}
.ptrk-risk__head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.ptrk-risk__title {
  font-size: .82rem;
  font-weight: 600;
}
.ptrk-risk__site {
  /* 行尾元素：一行里只能有这一个 margin-left:auto */
  margin-left: auto;
  font-size: .72rem;
  white-space: nowrap;
  color: rgba(var(--v-theme-on-surface), .52);
}
.ptrk-risk__line {
  margin: 3px 0 0;
  font-size: .76rem;
  color: rgba(var(--v-theme-on-surface), .74);
}
.ptrk-risk__act {
  margin: 5px 0 0;
  font-size: .76rem;
  color: rgba(var(--v-theme-on-surface), .82);
}
.ptrk-arrow {
  margin-right: 4px;
  color: rgb(var(--v-theme-primary));
}

/* ---- chip ---- */
.ptrk-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 9px;
  font-size: .68rem;
  font-weight: 600;
  white-space: nowrap;
}
.ptrk-chip--critical,
.ptrk-chip--stale {
  color: rgb(var(--v-theme-error));
  background: rgba(var(--v-theme-error), .14);
}
.ptrk-chip--warning,
.ptrk-chip--unverified {
  color: rgb(var(--v-theme-warning));
  background: rgba(var(--v-theme-warning), .14);
}
.ptrk-chip--info {
  color: rgb(var(--v-theme-info));
  background: rgba(var(--v-theme-info), .14);
}
.ptrk-chip--success,
.ptrk-chip--verified {
  color: rgb(var(--v-theme-success));
  background: rgba(var(--v-theme-success), .14);
}
.ptrk-chip--grey,
.ptrk-chip--none {
  color: rgba(var(--v-theme-on-surface), .7);
  background: rgba(var(--v-theme-on-surface), .1);
}
.ptrk-badge {
  padding: 0 6px;
  border-radius: 8px;
  font-size: .68rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  background: rgba(var(--v-theme-on-surface), .1);
}
.ptrk-badge--error {
  color: rgb(var(--v-theme-error));
  background: rgba(var(--v-theme-error), .14);
}
.ptrk-badge--warning {
  color: rgb(var(--v-theme-warning));
  background: rgba(var(--v-theme-warning), .14);
}
.ptrk-badge--info {
  color: rgb(var(--v-theme-info));
  background: rgba(var(--v-theme-info), .14);
}
.ptrk-badge--success {
  color: rgb(var(--v-theme-success));
  background: rgba(var(--v-theme-success), .14);
}
.ptrk-badge--grey {
  color: rgba(var(--v-theme-on-surface), .7);
}

/* ---- 站点折叠清单 ---- */
.ptrk-sites {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ptrk-site {
  border-radius: 8px;
  border: 1px solid rgba(var(--v-theme-on-surface), .1);
}
.ptrk-site--open {
  background: rgba(var(--v-theme-on-surface), .03);
}
.ptrk-site__row {
  display: flex;
  align-items: baseline;
  /* 不换行 + 固定列宽：20 行以上时，参差不齐比拥挤更影响扫视。
     窄屏退化见下面的 media 查询。 */
  flex-wrap: nowrap;
  gap: 4px 10px;
  width: 100%;
  padding: 7px 10px;
  /* 按钮重置：用 <button> 而不是 div，键盘能 tab 到（宿主的 Vuetify
     按钮组件在这里太重，一行内 20 个会让 DOM 变厚） */
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.ptrk-site__row:hover {
  background: rgba(var(--v-theme-on-surface), .04);
}
.ptrk-site__name {
  /* 站名列固定宽：中文 3~8 字符、英文名长短差很多，不固定的话
     下面三列的起点会一行一个位置。88px 能放下 6 个汉字 */
  flex: 0 0 auto;
  width: 88px;
  font-size: .82rem;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ptrk-site__domain {
  flex: 0 0 auto;
  /* 112px ≈ 14 个等宽字符，够放 site123.com / hdhome.org 这类；
     再宽就在站名与关键项之间留出一条空洞（第一版给到 150px，
     实测 20 行连成一片空白带）。长域名走省略号。 */
  width: 112px;
  font-size: .72rem;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: rgba(var(--v-theme-on-surface), .5);
}
.ptrk-site__keys {
  display: inline-flex;
  /* 三条关键项**各自固定宽**：内容长短差很多（「全站 72h」/「未查到」/
     「封存 30 天」），不固定的话每行的下一项起点都不一样。
     min-width 而不是 width：极端长值（「部分种子 168h」）要能撑开，
     撑开时只有它自己那一行不齐，不会挤掉后面的项。 */
  flex-wrap: nowrap;
  gap: 3px 0;
  font-size: .72rem;
  color: rgba(var(--v-theme-on-surface), .6);
}
.ptrk-key {
  flex: 0 0 auto;
  min-width: 106px;
  white-space: nowrap;
}
.ptrk-key--wide {
  min-width: 128px;
}
/* 窄屏：固定列宽会挤掉关键项，退回可换行。**判据是「各列固定宽度之和
 * 是否超过容器」**：88+112+106×3+徽标 ≈ 520px，加内边距与滚动条取 680px
 * 为界。低于此值时「长得像表格」的收益小于「内容被截断」的代价。 */
@media (max-width: 680px) {
  .ptrk-site__row {
    flex-wrap: wrap;
  }
  .ptrk-site__name,
  .ptrk-site__domain,
  .ptrk-key,
  .ptrk-key--wide {
    width: auto;
    min-width: 0;
  }
  .ptrk-site__domain {
    max-width: 55%;
  }
  .ptrk-site__keys {
    flex-wrap: wrap;
    gap: 3px 10px;
  }
}
.ptrk-key {
  white-space: nowrap;
}
.ptrk-key b {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: rgb(var(--v-theme-on-surface));
}
.ptrk-key--missing b {
  font-weight: 400;
  color: rgba(var(--v-theme-on-surface), .45);
}
.ptrk-site__state {
  /* 状态贴在行尾。**整行只有这一个 margin-left:auto** */
  margin-left: auto;
}
.ptrk-site__body {
  padding: 2px 10px 10px;
  border-top: 1px solid rgba(var(--v-theme-on-surface), .08);
}
.ptrk-detail {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin-top: 8px;
}
.ptrk-detail__row {
  display: flex;
  gap: 8px;
  font-size: .76rem;
}
.ptrk-detail__k {
  flex: 0 0 92px;
  /* 标签不折行：CJK 最小内容宽度是 1 个汉字，不 nowrap 会被压成一字一行 */
  white-space: nowrap;
  color: rgba(var(--v-theme-on-surface), .55);
}
.ptrk-detail__v {
  /* 可伸缩块必须 min-width:0，否则 flex 子项的 min-width:auto
     会让长域名把整行撑爆 */
  min-width: 0;
  word-break: break-all;
}
.ptrk-detail__meta {
  display: flex;
  flex-wrap: wrap;
  gap: 3px 12px;
  margin-top: 8px;
  font-size: .72rem;
  color: rgba(var(--v-theme-on-surface), .55);
}
.ptrk-link {
  display: inline-block;
  margin-top: 8px;
  font-size: .74rem;
  color: rgb(var(--v-theme-primary));
  text-decoration: none;
}
.ptrk-link:hover {
  text-decoration: underline;
}
.ptrk-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 16px;
}
.ptrk-loading {
  padding: 20px 0;
}
</style>
