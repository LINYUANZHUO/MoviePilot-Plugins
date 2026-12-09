<script setup>
/**
 * 影库体检 · 设置弹窗
 *
 * 官方规范要求：Vue 模式下 get_form() 返回空 schema，宿主改为加载本组件。
 * 因此所有配置项必须在这里出现——漏一项，用户就再也改不了那一项。
 *
 * 组件契约（见 MoviePilot skills/create-moviepilot-plugin）：
 *   入参 initialConfig / api，事件 save / close / switch
 *
 * 表单控件用 Vuetify，与宿主保持一致的交互手感；但配色与分组沿用
 * 详情页的工业风 tokens，让两个界面看起来是同一个插件。
 */
import { computed, onMounted, ref, watch } from 'vue'

const DEFAULTS = {
  enabled: false,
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
}

const props = defineProps({
  initialConfig: { type: Object, default: () => ({}) },
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'MediaButler' },
})

const emit = defineEmits(['save', 'close', 'switch'])

const local = ref({ ...DEFAULTS })
const saving = ref(false)
const message = ref({ type: '', text: '' })

/**
 * cron 表达式校验。
 *
 * 后端的 CronTrigger.from_crontab 会在表达式非法时直接放弃注册定时任务，
 * 用户不会收到任何提示——插件看起来启用了，但永远不会自动巡检。
 * 所以必须在这里先把明显写错的表达式拦下来。
 */
const cronError = computed(() => {
  const text = String(local.value.cron || '').trim()
  if (!text) return '巡检周期不能为空'
  const parts = text.split(/\s+/)
  if (parts.length !== 5) return '需要 5 段，用空格分隔'
  return ''
})

const base = computed(() => `plugin/${props.pluginId || 'MediaButler'}`)

/** 常用周期预设。cron 手写容易错，给几个能直接用的 */
const CRON_PRESETS = [
  { title: '每天早上 9 点', value: '0 9 * * *' },
  { title: '每天中午 12 点', value: '0 12 * * *' },
  { title: '每天晚上 21 点', value: '0 21 * * *' },
  { title: '每 6 小时一次', value: '0 */6 * * *' },
  { title: '每周一早上 9 点', value: '0 9 * * 1' },
]

/**
 * 把后端可能的字符串/数字统一成表单需要的类型。
 *
 * 后端 normalize_config 已做过归一化，但宿主合并配置时可能塞进字符串
 * （"false"、"24"），直接绑到开关上会让「假」显示成开。
 */
function applyConfig(source) {
  const merged = { ...DEFAULTS }
  for (const key of Object.keys(DEFAULTS)) {
    const raw = source?.[key]
    if (raw === undefined || raw === null || raw === '') continue
    if (typeof DEFAULTS[key] === 'boolean') {
      merged[key] = raw === true || raw === 'true' || raw === 1 || raw === '1'
    } else if (typeof DEFAULTS[key] === 'number') {
      const num = Number(raw)
      merged[key] = Number.isFinite(num) ? num : DEFAULTS[key]
    } else {
      merged[key] = String(raw)
    }
  }
  local.value = merged
}

/**
 * initialConfig 为空时回退到后端接口取值。
 *
 * 不能直接渲染 DEFAULTS 就收工：那会让用户看到一份「看起来是自己的、
 * 其实全是默认值」的表单，一保存就把真实配置覆盖掉了。
 */
async function loadConfig() {
  if (Object.keys(props.initialConfig || {}).length) return
  try {
    const res = await props.api.get(`${base.value}/config`)
    if (res && res.success !== false && res.data?.config) {
      applyConfig(res.data.config)
    }
  } catch (err) {
    message.value = { type: 'warning', text: '读取当前配置失败，下方显示的是默认值，保存会覆盖原配置。' }
  }
}

/** 校验：不合格的值不该被静默保存，用户会以为设成了 */
function validate() {
  const cfg = local.value
  if (cronError.value) {
    return cronError.value
  }
  if (Number(cfg.window_hours) < 1) {
    return '统计窗口至少 1 小时'
  }
  if (Number(cfg.stalled_days) < 1) {
    return '订阅停滞阈值至少 1 天'
  }
  if (Number(cfg.storage_warn_percent) < 1 || Number(cfg.storage_warn_percent) > 100) {
    return '磁盘告警阈值需在 1-100 之间'
  }
  return ''
}

function save() {
  const error = validate()
  if (error) {
    message.value = { type: 'error', text: error }
    return
  }
  message.value = { type: '', text: '' }
  saving.value = true
  // 交给宿主保存，不自己发请求：宿主负责写库与重载插件
  emit('save', { ...local.value })
  window.setTimeout(() => {
    saving.value = false
  }, 600)
}

watch(
  () => props.initialConfig,
  (value) => {
    if (value && Object.keys(value).length) applyConfig(value)
  },
  { immediate: true, deep: true },
)

onMounted(loadConfig)
</script>

<template>
  <div class="mb-config">
    <div class="mb-config__title">影库体检设置</div>

    <VAlert v-if="message.text" :type="message.type || 'info'" variant="tonal" density="compact" class="mb-config__alert">
      {{ message.text }}
    </VAlert>

    <!-- 总开关 -->
    <section class="mb-config__sec">
      <VSwitch
        v-model="local.enabled"
        label="启用插件"
        color="primary"
        hide-details
      />
      <div class="mb-config__hint">
        启用后才会按下方周期巡检；关闭状态下手动巡检接口也会拒绝执行。
      </div>
    </section>

    <!-- 巡检周期 -->
    <section class="mb-config__sec">
      <div class="mb-config__label">巡检节奏</div>
      <!--
        用普通文本框而不是宿主私有的 cron 组件：那类组件是宿主 JSON 表单
        专用的自定义控件，组件级联邦加载时是否已注册无从验证，一旦宿主
        改版就会静默变成空白。文本框加预设标签在任何宿主版本上都能工作。
      -->
      <VTextField
        v-model="local.cron"
        label="巡检周期"
        placeholder="5 位 cron 表达式，如 0 9 * * *"
        density="comfortable"
        persistent-hint
        hint="默认每天早上 9 点巡检一次；也可点下方预设快速填入"
        :error-messages="cronError ? [cronError] : []"
      />
      <div class="mb-config__presets">
        <VChip
          v-for="preset in CRON_PRESETS"
          :key="preset.value"
          size="x-small"
          variant="outlined"
          class="mb-config__chip"
          :color="local.cron === preset.value ? 'primary' : undefined"
          @click="local.cron = preset.value"
        >
          {{ preset.title }}
        </VChip>
      </div>
      <VRow dense class="mt-2">
        <VCol cols="12" md="6">
          <VTextField
            v-model.number="local.window_hours"
            type="number"
            label="统计窗口（小时）"
            density="comfortable"
            persistent-hint
            hint="整理成功率、下载量按此窗口统计"
          />
        </VCol>
        <VCol cols="12" md="6">
          <VTextField
            v-model.number="local.stalled_days"
            type="number"
            label="订阅停滞阈值（天）"
            density="comfortable"
            persistent-hint
            hint="超过该天数无更新即告警"
          />
        </VCol>
      </VRow>
    </section>

    <!-- 异常判定 -->
    <section class="mb-config__sec">
      <div class="mb-config__label">异常判定</div>
      <VRow dense>
        <VCol cols="12" md="4">
          <VTextField
            v-model.number="local.idle_hours"
            type="number"
            label="入库停滞阈值（小时）"
            density="comfortable"
            persistent-hint
            hint="填 0 关闭该检查"
          />
        </VCol>
        <VCol cols="12" md="4">
          <VTextField
            v-model.number="local.repeat_failures"
            type="number"
            label="反复失败次数"
            density="comfortable"
            persistent-hint
            hint="达到该次数升级为严重，填 0 关闭"
          />
        </VCol>
        <VCol cols="12" md="4">
          <VTextField
            v-model.number="local.storage_warn_percent"
            type="number"
            label="磁盘告警阈值（%）"
            density="comfortable"
            persistent-hint
            hint="使用率超过该值即告警"
          />
        </VCol>
      </VRow>
      <VSwitch v-model="local.warn_missing" label="提示订阅缺集" color="primary" hide-details class="mt-2" />
      <VSwitch
        v-model="local.warn_service"
        label="检查服务连通性"
        color="primary"
        hide-details
        persistent-hint
        hint="媒体服务器与下载器不可用时告警"
      />
      <VSwitch
        v-model="local.warn_storage"
        label="检查磁盘余量"
        color="primary"
        hide-details
        persistent-hint
        hint="仅统计 MoviePilot 配置的本地目录"
      />
    </section>

    <!-- 通知 -->
    <section class="mb-config__sec">
      <div class="mb-config__label">通知推送</div>
      <VSwitch v-model="local.notify" label="发送通知" color="primary" hide-details />
      <VSwitch
        v-model="local.only_when_abnormal"
        label="仅异常时通知"
        color="primary"
        hide-details
        persistent-hint
        hint="全部正常时不发消息，减少打扰"
        :disabled="!local.notify"
      />
      <VSwitch
        v-model="local.rich_text"
        label="使用结构化通知"
        color="primary"
        hide-details
        persistent-hint
        hint="支持富文本的渠道显示为卡片，不支持时自动回退纯文本"
        :disabled="!local.notify"
      />
      <VSwitch
        v-model="local.score_emoji"
        label="标题显示状态图标"
        color="primary"
        hide-details
        persistent-hint
        hint="在通知标题前加 ✅ / ⚠️ / ❌"
        :disabled="!local.notify"
      />
    </section>

    <!-- AI -->
    <section class="mb-config__sec">
      <div class="mb-config__label">AI 解读</div>
      <VSwitch
        v-model="local.use_ai"
        label="启用 AI 解读"
        color="primary"
        hide-details
        persistent-hint
        hint="需要系统已开启智能助手并配置模型；不可用时自动回退为纯数据结论"
      />
      <div class="mb-config__hint mt-2">
        插件只读取 MoviePilot 已有的订阅、下载、整理与目录数据，不修改任何媒体文件、不触发下载。
      </div>
    </section>

    <div class="mb-config__actions">
      <VBtn variant="text" min-width="88" @click="emit('close')">取消</VBtn>
      <VBtn color="primary" min-width="108" :loading="saving" @click="save">保存</VBtn>
    </div>
  </div>
</template>

<style scoped>
/*
 * 与详情页共用同一套工业风 tokens。颜色写死在这里而不跨文件引用，
 * 是因为联邦构建时各组件独立成 chunk，依赖顺序不保证；
 * 这三个值必须与 tokens.css 的明色版保持一致。
 */
.mb-config {
  min-width: 0;
  padding: 4px 0 12px;
  font-family: 'Noto Sans SC', -apple-system, 'Microsoft YaHei', sans-serif;
  color: #1a1917;
}

.mb-config__title {
  position: sticky;
  top: 0;
  z-index: 2;
  padding: 12px 16px 8px;
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.02em;
  background: inherit;
}

.mb-config__alert {
  margin: 0 16px 8px;
}

.mb-config__sec {
  padding: 8px 16px 14px;
}

.mb-config__label {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.14em;
  color: #6b655c;
  margin-bottom: 10px;
}

.mb-config__hint {
  font-size: 11.5px;
  line-height: 1.6;
  color: #948d82;
  padding-left: 10px;
  border-left: 1px solid rgba(26, 25, 23, 0.12);
}

.mb-config__presets {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.mb-config__chip {
  cursor: pointer;
}

.mb-config__actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 8px 16px 0;
  border-top: 1px solid rgba(26, 25, 23, 0.1);
  margin-top: 6px;
  padding-top: 14px;
}
</style>
