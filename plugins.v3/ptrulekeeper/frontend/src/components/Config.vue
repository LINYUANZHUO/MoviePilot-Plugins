<script setup>
/**
 * 配置页。
 *
 * ## 为什么这一版是「最小可用」而不是重做设计
 *
 * 详情页要从 JSON 迁到 Vue 是因为 JSON 模式**做不到真 tabs**；配置页没有
 * 这个问题——它的字段原样搬过来就能用。所以这里的目标只有两个：
 * **字段一个不少**、**保存链路走通**。排版沿用宿主自己的 ``v-text-field``
 * 等组件，不自造样式（0.0.7 的对比度事故就是自造主题的产物）。
 *
 * ## 保存只有一条路
 *
 * 读 ``PluginConfigDialog.vue`` 确认：vue 模式下**没有**底部的原生「保存」
 * 按钮，唯一的入口是联邦组件自己 ``emit('save', config)`` →
 * 宿主 ``handleVueComponentSave()`` → ``api.put('plugin/{id}')`` →
 * ``PluginConfigCommand.update()`` → ``initialize`` → ``init_plugin``。
 *
 * 所以：
 * 1. **本组件必须自己放一个保存按钮**，否则用户改完无处可点。
 *    这也是配置页不能只做「原样显示」的原因——JSON 模式的保存按钮是宿主
 *    画的，vue 模式下没人画。
 * 2. **不要在组件里直接 ``api.put``**：宿主会在保存后自己刷新侧栏导航、
 *    弹 toast、通知父组件。绕过它去做，行为就分叉了。
 * 3. ``import_rules``（粘贴导入）**没有独立按钮**，它就是「保存即导入」。
 *    因为配置页到后端的唯一通道就是保存，``init_plugin`` 里会消费这个字段。
 *    导入成功后后端会把它清空并写回，所以这里要跟着宿主重新取到的值走。
 */
import { computed, ref, watch } from 'vue'

const props = defineProps({
  initialConfig: { type: Object, default: () => ({}) },
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'PTRuleKeeper' },
})

const emit = defineEmits(['save', 'layout', 'close', 'switch'])

/**
 * 本地副本。
 *
 * 必须深拷贝：``initialConfig`` 是宿主持有的对象，直接改它会让「取消」
 * 无法恢复，也会让宿主的脏检查逻辑看到凭空变化。JSON 往返是最省事的
 * 深拷贝——这份配置全是标量，没有 Date/函数。
 */
function clone(source) {
  try {
    return JSON.parse(JSON.stringify(source || {}))
  } catch {
    return { ...(source || {}) }
  }
}

const model = ref(clone(props.initialConfig))

// 宿主重新拉取配置后（比如导入清空了粘贴框）要跟着更新。
// deep 是必须的：宿主可能原地替换嵌套值。
watch(
  () => props.initialConfig,
  next => {
    model.value = clone(next)
  },
  { deep: true },
)

const dirty = ref(false)
watch(model, () => { dirty.value = true }, { deep: true })

const fields = computed(() => Object.keys(model.value).length)

function save() {
  emit('save', model.value)
  dirty.value = false
}

onMountedLayout()
function onMountedLayout() {
  // 配置项多，80rem 会让每个输入框宽到读不完一行
  emit('layout', { maxWidth: '60rem' })
}

/** 粘贴框的内容。空串表示没有待导入的规则包。 */
const pasteNonEmpty = computed(
  () => typeof model.value.import_rules === 'string' && model.value.import_rules.trim() !== '',
)

/**
 * 规则模板。
 *
 * 与后端 ``page.RULE_TEMPLATE`` **必须逐字一致**——它是「照抄就能跑」的
 * 底线。两边各写一份，模板里出现一个非法枚举用户就会卡在报错上，
 * 而那时他会以为是插件坏了。``test_rule_template.py`` 里有逐字段比对。
 */
const template = `{
  "example.org": {
    "name": "示例站",
    "hr_mode": "full",
    "hr_seed_hours": 72,
    "hr_deadline_days": 14,
    "hr_ratio_escape": 1.2,
    "seed_min_ratio": 1.0,
    "checkin": "scriptable",
    "login_policy": "any_visit",
    "login_ban_days": 90,
    "brush_allowed": false,
    "box_allowed": null,
    "rule_text": "从站点规则页原文摘录，供以后核对",
    "source_url": "https://example.org/rules.php"
  }
}`
</script>

<template>
  <div class="ptrk-conf-root">
    <v-alert
      type="info"
      variant="tonal"
      density="compact"
      class="mb-3"
    >
      本插件只读取 MoviePilot 已有的站点与账号数据，不会访问任何 PT 站点页面，
      不签到、不刷流、不下种。规则数据来自内置预置与你的手动录入。
    </v-alert>

    <!-- ---- 运行 ---- -->
    <h3 class="ptrk-conf-sec">运行</h3>
    <v-row dense>
      <v-col cols="12" md="4">
        <v-switch
          v-model="model.enabled"
          label="启用插件"
          density="compact"
          hide-details
          color="primary"
        />
        <p class="ptrk-conf-hint">关闭后不再定时检查，页面仍可手动查看</p>
      </v-col>
      <v-col cols="12" md="4">
        <v-switch
          v-model="model.notify"
          label="发送提醒通知"
          density="compact"
          hide-details
          color="primary"
        />
        <p class="ptrk-conf-hint">只在有需要处理的问题时才发送</p>
      </v-col>
      <v-col v-if="model.notify" cols="12" md="4">
        <v-switch
          v-model="model.only_when_risky"
          label="仅在有风险时通知"
          density="compact"
          hide-details
          color="primary"
        />
        <p class="ptrk-conf-hint">关掉会每天收到一条「一切正常」</p>
      </v-col>
    </v-row>

    <v-row dense>
      <v-col cols="12" md="4">
        <v-text-field
          v-model="model.cron"
          label="检查周期（Cron）"
          density="compact"
          placeholder="0 9 * * *"
        />
        <p class="ptrk-conf-hint">默认每天早上 9 点。登录到期不需要更频繁</p>
      </v-col>
      <v-col cols="12" md="4">
        <v-switch
          v-model="model.notify_digest"
          label="另发规则库摘要"
          density="compact"
          hide-details
          color="primary"
        />
        <p class="ptrk-conf-hint">定期告诉你有多少条没核对、多少条缺信息</p>
      </v-col>
      <v-col v-if="model.notify_digest" cols="12" md="4">
        <v-text-field
          v-model="model.digest_cron"
          label="摘要周期（Cron）"
          density="compact"
          placeholder="0 10 * * 1"
        />
        <p class="ptrk-conf-hint">默认每周一上午 10 点</p>
      </v-col>
    </v-row>

    <!-- ---- 规则库 ---- -->
    <h3 class="ptrk-conf-sec">规则库</h3>
    <v-row dense>
      <v-col cols="12" md="6">
        <v-switch
          v-model="model.include_mp_only"
          label="显示 MoviePilot 里的全部站点"
          density="compact"
          hide-details
          color="primary"
        />
        <p class="ptrk-conf-hint">包括还没有规则资料的站——它们更需要你去补录</p>
      </v-col>
      <v-col cols="12" md="6">
        <v-switch
          v-model="model.include_imported"
          label="纳入导入的规则包"
          density="compact"
          hide-details
          color="primary"
        />
        <p class="ptrk-conf-hint">关掉只显示内置预置与你手动录入的规则</p>
      </v-col>
    </v-row>
    <v-row dense>
      <v-col cols="12" md="6">
        <v-text-field
          v-model.number="model.stale_months"
          label="规则过期判定（月）"
          type="number"
          min="1"
          max="60"
          density="compact"
        />
        <p class="ptrk-conf-hint">超过这个时间未更新的规则会被标为「可能过时」</p>
      </v-col>
    </v-row>

    <!-- ---- 提醒项目 ---- -->
    <h3 class="ptrk-conf-sec">提醒哪些项目</h3>
    <v-row dense>
      <v-col cols="12" md="4">
        <v-switch v-model="model.warn_hr" label="H&amp;R 风险" density="compact" hide-details color="primary" />
        <p class="ptrk-conf-hint">站点有 H&amp;R 但你当前没有做种</p>
      </v-col>
      <v-col cols="12" md="4">
        <v-switch v-model="model.warn_ratio" label="分享率偏低" density="compact" hide-details color="primary" />
        <p class="ptrk-conf-hint">低于阈值时提醒</p>
      </v-col>
      <v-col cols="12" md="4">
        <v-switch v-model="model.warn_credential" label="凭据失效" density="compact" hide-details color="primary" />
        <p class="ptrk-conf-hint">Cookie 或 API Key 过期</p>
      </v-col>
    </v-row>
    <v-row dense>
      <v-col cols="12" md="4">
        <v-text-field
          v-model.number="model.ratio_warn"
          label="分享率告警阈值"
          type="number"
          step="0.1"
          min="0"
          density="compact"
        />
        <p class="ptrk-conf-hint">低于此值提醒。这是经验值，不是站点硬规则</p>
      </v-col>
      <v-col cols="12" md="4">
        <v-text-field
          v-model.number="model.login_warn_days"
          label="登录到期提前几天提醒"
          type="number"
          min="1"
          max="90"
          density="compact"
        />
        <p class="ptrk-conf-hint">离封号还有几天时开始提醒</p>
      </v-col>
      <v-col cols="12" md="4">
        <v-switch v-model="model.warn_checkin" label="签到未配置" density="compact" hide-details color="primary" />
        <p class="ptrk-conf-hint">需要配合能判断签到状态的插件</p>
      </v-col>
    </v-row>
    <v-row dense>
      <v-col cols="12" md="4">
        <v-switch
          v-model="model.warn_rule_incomplete"
          label="规则缺关键信息"
          density="compact"
          hide-details
          color="primary"
        />
        <p class="ptrk-conf-hint">提醒你补录 H&amp;R、登录、签到等关键项</p>
      </v-col>
      <v-col cols="12" md="4">
        <v-switch
          v-model="model.warn_unverified"
          label="规则未核对"
          density="compact"
          hide-details
          color="primary"
        />
        <p class="ptrk-conf-hint">提醒你确认内置预置是否适用于你的账号</p>
      </v-col>
      <v-col cols="12" md="4">
        <v-switch
          v-model="model.rich_text"
          label="使用富文本通知"
          density="compact"
          hide-details
          color="primary"
        />
        <p class="ptrk-conf-hint">部分渠道（邮件、企业微信）支持排版更好的格式</p>
      </v-col>
    </v-row>

    <!-- ---- 规则录入 ---- -->
    <h3 class="ptrk-conf-sec">录入规则</h3>

    <!-- 这里**不能**做成「导入按钮」：配置页到后端的唯一通道是保存
         （见文件头的说明）。所以是「粘贴 + 保存即导入」。 -->
    <v-textarea
      v-model="model.import_rules"
      label="粘贴规则包"
      rows="8"
      density="compact"
      clearable
      persistent-hint
      :hint="pasteNonEmpty
        ? '粘贴后点下方「保存」即导入，导入成功会自动清空这里。导入只补写你明确写了的字段，同站点已有的其他字段保持不变。'
        : '这是一个 JSON 规则包。点下方「保存」即导入；导入成功会自动清空这里，不会每次加载都重导一遍。'"
    />

    <v-expansion-panels variant="accordion" flat class="mt-2">
      <v-expansion-panel>
        <v-expansion-panel-title>字段怎么填？可复制下面的完整模板</v-expansion-panel-title>
        <v-expansion-panel-text>
          <p class="ptrk-conf-hint">
            hr_mode 填 full（全站）/ partial（部分种子）/ none（无）；
            checkin 填 scriptable（可脚本签到）/ manual（仅手动）/ none；
            login_policy 填 any_visit（任意访问即算活跃）/ auto_not_count（只认手动登录）/ none / unknown。
            布尔项填 true / false。不知道的一律不填或填 null，留空比猜一个数字安全。
          </p>
          <v-textarea
            :model-value="template"
            label="完整模板（可直接全选复制）"
            rows="14"
            readonly
            density="compact"
            persistent-hint
            hint="这是字段说明书，不是要保存的内容；复制后改成你自己的站点再粘到上面那一栏。"
          />
        </v-expansion-panel-text>
      </v-expansion-panel>
    </v-expansion-panels>

    <v-alert type="warning" variant="tonal" density="compact" class="mt-4">
      关于「上次手动登录日期」：MoviePilot 的站点数据更新时间是采集时间，不是你的登录时间
      ——签到脚本也会刷新它。所以本插件无法自动判断你多久没登录，需要你在站点详情里手动填写，
      登录到期提醒才准确。
    </v-alert>

    <!-- ---- 保存 ---- -->
    <!-- vue 模式下宿主不画保存按钮，这个必须由组件提供 -->
    <div class="ptrk-conf-actions">
      <v-btn color="primary" :disabled="!dirty" @click="save">
        保存
      </v-btn>
      <span v-if="dirty" class="ptrk-conf-hint ptrk-conf-actions__dirty">
        有未保存的修改
      </span>
      <span class="ptrk-conf-hint">
        共 {{ fields }} 项配置
      </span>
    </div>
  </div>
</template>

<script>
/**
 * 规则模板。
 *
 * 与后端 ``page.RULE_TEMPLATE`` **必须逐字一致**——它是「照抄就能跑」的
 * 底线。两边各写一份，模板里出现一个非法枚举用户就会卡在报错上，
 * 而那时他会以为是插件坏了。``test_rule_template.py`` 里有逐字段比对。
 */
const TEMPLATE = `{
  "example.org": {
    "name": "示例站",
    "hr_mode": "full",
    "hr_seed_hours": 72,
    "hr_deadline_days": 14,
    "hr_ratio_escape": 1.2,
    "seed_min_ratio": 1.0,
    "checkin": "scriptable",
    "login_policy": "any_visit",
    "login_ban_days": 90,
    "brush_allowed": false,
    "box_allowed": null,
    "rule_text": "从站点规则页原文摘录，供以后核对",
    "source_url": "https://example.org/rules.php"
  }
}`

export default {
  data() {
    return { template: TEMPLATE }
  },
}
</script>

<style scoped>
/* 全部选择器限定在 .ptrk-conf-root 下：插件 CSS 会进宿主主文档的 head，
   裸选择器会改到整个主程序（0.0.7 踩过）。 */
.ptrk-conf-root {
  /* 根节点是宿主的 flex item，不给 width 会塌陷 */
  width: 100%;
  padding: 12px 14px 20px;
  color: rgb(var(--v-theme-on-surface));
  font-size: .875rem;
}
.ptrk-conf-sec {
  margin: 18px 0 6px;
  padding-left: 8px;
  font-size: .82rem;
  font-weight: 700;
  line-height: 1.4;
  border-left: 3px solid rgb(var(--v-theme-primary));
}
.ptrk-conf-sec:first-of-type {
  margin-top: 4px;
}
.ptrk-conf-hint {
  margin: 2px 0 0;
  font-size: .72rem;
  line-height: 1.5;
  /* 用主题变量的透明度而不是写死灰值：写死的不跟随明暗 */
  color: rgba(var(--v-theme-on-surface), .56);
}
.ptrk-conf-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-top: 20px;
  padding-top: 14px;
  border-top: 1px solid rgba(var(--v-theme-on-surface), .1);
}
.ptrk-conf-actions__dirty {
  font-weight: 600;
  color: rgb(var(--v-theme-warning));
}
</style>
