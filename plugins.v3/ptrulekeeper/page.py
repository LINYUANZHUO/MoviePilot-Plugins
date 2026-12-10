"""
Vuetify JSON 页面：配置表单、规则详情页、仪表板。

## 当前状态：JSON 模式，本文件是全部界面

这次改版中途把详情页与设置页改成过 Vue 联邦组件，最终定在宿主默认的
JSON 模式。所以这里的三个构建函数**全部在用**：

- ``build_form()``  → ``get_form()`` 的设置表单
- ``build_page()``  → ``get_page()`` 的规则详情页
- ``build_dashboard()`` → ``get_dashboard()`` 的仪表盘卡片

``frontend/`` 与 ``dist/`` 已删除，不再需要任何前端构建产物。

### 为什么从 Vue 改回 JSON

这类界面本质是「读一份快照、画几个数字与表格」。Vue 换来的是构建工具链、
CSS 隔离、明暗主题判据三套要自己维护的机制——期间修的三个问题全是这一层
派生出来的（说明文字对比度、空态宽度塌陷、弹窗里暗色不生效），JSON 模式下
根本不存在：宿主把整棵 JSON 树渲染在自己的 Vuetify 上下文里，写
``text-medium-emphasis`` / ``color="error"`` 就自动跟随明暗。

改回后仍然有效的两条经验（都是 JSON 模式自己的坑，别踩回去）：

1. ``{"component": "style", "text": CSS}`` 会插入宿主主文档的 ``<head>``，
   **所有选择器必须限定在 ``.ptrk`` 根类下**。``test_page.py`` 有断言守着。
2. ``_page()`` 是详情页的**唯一出口**：style 节点必须和根节点一起返回。
   少写 style 不报错，只是整页无样式，hero 退化成裸文字流。

## 设计方向（改版时先读这一段）

这是一块**仪表盘式的风险控制台**，不是站点百科。所以视觉上只做一件事：
让「现在要不要动手」这件事一屏之内无可回避，其余数字退成参考值。

- **单一锚点**：整页只有一个放大的数字（需立即处理），其余指标格子等高等宽、
  字号小一档。六个数字一样大等于六个都不重要。
- **可信度可视化**：规则库的可信度用一条分段条直接表达比例，而不是让人去
  比「已核对 5 / 共 10」两个数。数据不可靠时，页面不允许出现绿色对勾。
- **秩序来自留白与规则线**：不堆装饰、不加渐变，靠 1px 分隔线、等宽数字
  （``font-variant-numeric: tabular-nums``）和统一的圆角半径建立秩序。
- **颜色只表达语义**：error / warning / success 三种语义色只用在"状态"上，
  不用在装饰上。主题色一律取宿主 CSS 变量，浅色与深色主题都成立。

## 宿主的页面渲染约束（都踩过）

1. ``get_form()`` 返回 ``[页面 JSON, 默认配置字典]``，字段用 ``props.model`` 绑定配置键。
2. 按钮事件是 ``"events": {"click": {...}}``，**不是** ``onClick``。宿主前端按
   ``api/method/params`` 直接发请求。
3. 条件显隐用 ``props.show``，值是针对配置模型的表达式字符串。
4. 表格用原生 ``VTable`` + ``thead/tbody/tr/td``；``VDataTable`` 需要额外的 headers
   绑定与插槽，宿主渲染器支持不稳。
5. 所有文本是纯字符串，不注入 HTML。
6. ``{"component": "style", "text": CSS}`` 是官方 V3 插件（siteuserdetail、
   autosignin、imdbsource）实际使用的写法，可以给页面挂一段样式。但它会插入
   宿主主文档的 ``<head>``，**所有选择器必须限定在 ``.ptrk`` 根类下**，否则会
   污染主程序界面。``test_page.py`` 里有断言守着这条线。
7. 自定义 CSS 只用于布局（网格、间距、字号），颜色一律 ``var(--v-theme-*)``。
   写死 ``#fff`` / ``#333`` 在深色主题下会瞎。
8. **不使用 ``VIcon``，也不传 ``prepend-icon``**。宿主发布包里 ``frontend-dist``
   是空的，无法验证图标集是否注册；而实测两种写法都不安全：``props.icon`` 只生成
   ``<i class="v-icon mdi-web">``（缺 ``mdi`` 基类，字形不显示），把图标名当 ``text``
   传进去则直接把 ``mdi-web`` 五个字画在页面上。图标失效是静默的，所以这里
   一律用文字、色块与 CSS 圆点表达状态——它们不依赖任何前端资源。

## 页面布局的核心意图

这个页面最容易做错的地方，是把规则当成"系统查询结果"平铺出来——用户会以为
"插件说了算"。所以布局上刻意做了三件事：

1. **每条规则旁必须显示来源与可信度**，未核对的用醒目色标出。
2. **顶部先说清"有几件事现在就得动手"**，再让人往下翻。
3. **缺失项显示"未查到"而不是空白或默认值**，并在下方给出"去录入"的引导。

宁可让页面显得"信息不全"，也不能让用户误以为查全了。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .models import (
    CheckinMode,
    Confidence,
    HrMode,
    LoginPolicy,
    Report,
    Risk,
    RiskLevel,
    RuleSource,
    SiteRule,
    SiteView,
)
from .ruleset import infer_confidence

# 详情页每张表最多列多少行
MAX_ROWS = 60
# 风险卡片最多渲染多少张。卡片比表格占地方，超过了就叠成一片
MAX_RISK_CARDS = 24
# 页面内按钮调用插件 API 时的默认插件 ID（虚拟分身会覆盖）
DEFAULT_PLUGIN_ID = "PTRuleKeeper"

# 页面根类名。所有自定义样式必须挂在这个前缀下，避免污染宿主主界面
ROOT_CLASS = "ptrk"

_LEVEL_COLORS = {
    RiskLevel.CRITICAL: "error",
    RiskLevel.WARNING: "warning",
    RiskLevel.INFO: "info",
}

_CONFIDENCE_COLORS = {
    Confidence.VERIFIED: "success",
    Confidence.UNVERIFIED: "warning",
    Confidence.STALE: "error",
}

_SOURCE_COLORS = {
    RuleSource.BUILTIN: "blue-grey",
    RuleSource.USER: "success",
    RuleSource.IMPORTED: "purple",
    RuleSource.SCRAPED: "teal",
}

# ---- 风险分组：按「要不要现在动手」分，而不是按类型分 ----
#
# 分类依据不是风险类型，而是用户此刻该做什么。这是页面能不能缩短的关键：
# 「XX 站还没有规则档案」和「XX 站分享率 0.3」在数据模型里都是 Risk，但前者是
# 资料待补（有空再补，不影响当前账号安全），后者是现在不处理就可能被封。
# 混在一张表里，用户会以为要处理 50 件事，实际只有 3 件真的紧急。
# 元组里不再带"默认展开"标记：宿主渲染器只透传静态 props，没有配套的
# v-model 绑定，写 model-value 不会生效。优先级只由**数组顺序**表达。
GROUP_ACTION = "action"      # 账号风险：可能直接导致封号
GROUP_DATA = "data"          # 资料待补：不影响当前账号
GROUP_OPTIONAL = "optional"  # 可选优化：锦上添花

_RISK_GROUPS = [
    (GROUP_ACTION, "账号风险", "现在就该处理，可能直接导致封号或限速", "error"),
    (GROUP_DATA, "规则待补充", "补上档案才能判断风险；不补不影响当前账号", "warning"),
    (GROUP_OPTIONAL, "可选优化", "不做也不会有事", "info"),
]

# 每种风险归到哪一组。刻意把「规则缺信息」「规则过时」「无档案」都放进资料组，
# 因为它们是同一件事的三个程度，分开摆只会让用户重复看到同类提示。
_RISK_GROUP_OF = {
    "login_due": GROUP_ACTION,
    "share_ratio_low": GROUP_ACTION,
    "credential_invalid": GROUP_ACTION,
    "hr_active_no_seed": GROUP_ACTION,
    "login_manual_remind": GROUP_DATA,
    "rule_incomplete": GROUP_DATA,
    "rule_stale": GROUP_DATA,
    "checkin_missing": GROUP_OPTIONAL,
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "notify": True,
    "cron": "0 9 * * *",
    "notify_digest": True,
    "digest_cron": "0 10 * * 1",
    "only_when_risky": True,
    "include_mp_only": True,
    "include_imported": True,
    "stale_months": 12,
    "login_warn_days": 7,
    "ratio_warn": 1.0,
    "warn_rule_incomplete": True,
    "warn_unverified": True,
    "warn_credential": True,
    "warn_ratio": True,
    "warn_hr": True,
    "warn_checkin": False,
    "rich_text": True,
}


# ---------------------------------------------------------------------- 样式

_PAGE_CSS = """
/* 全部规则限定在 .ptrk 下：这段 CSS 会被插进宿主主文档的 <head>，
   裸选择器（.v-card / html / body）会改到整个主程序。 */
.ptrk { display: flex; flex-direction: column; gap: 14px; }

/* ---- 顶部：单一锚点 + 参考指标 ---- */
.ptrk-hero { display: grid; grid-template-columns: minmax(200px, 0.9fr) 2.4fr; gap: 10px; }

.ptrk-anchor { position: relative; display: flex; flex-direction: column;
               padding: 14px 16px; border-radius: 12px; overflow: hidden;
               border: 1px solid rgba(var(--v-theme-error), .28);
               background: rgba(var(--v-theme-error), .06); }
.ptrk-anchor--clear { border-color: rgba(var(--v-theme-success), .28);
                      background: rgba(var(--v-theme-success), .06); }
.ptrk-anchor__label { display: flex; align-items: center; gap: 6px;
                      font-size: .75rem; font-weight: 600; letter-spacing: .03em;
                      color: rgba(var(--v-theme-on-surface), .62); }
.ptrk-anchor__value { margin-top: 4px; font-size: 2.75rem; font-weight: 700;
                      line-height: 1; letter-spacing: -.03em;
                      font-variant-numeric: tabular-nums;
                      color: rgb(var(--v-theme-error)); }
.ptrk-anchor--clear .ptrk-anchor__value { color: rgb(var(--v-theme-success)); }
.ptrk-anchor__hint { margin-top: auto; padding-top: 8px; font-size: .74rem;
                     line-height: 1.45; color: rgba(var(--v-theme-on-surface), .55); }

.ptrk-metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.ptrk-metric { display: flex; flex-direction: column; min-width: 0;
               padding: 10px 12px; border-radius: 12px;
               border: 1px solid rgba(var(--v-theme-on-surface), .10);
               background: rgba(var(--v-theme-on-surface), .035); }
.ptrk-metric__name { font-size: .72rem; font-weight: 600; letter-spacing: .02em;
                     color: rgba(var(--v-theme-on-surface), .6);
                     white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ptrk-metric__value { margin-top: 8px; font-size: 1.5rem; font-weight: 700;
                      line-height: 1.05; font-variant-numeric: tabular-nums;
                      color: rgb(var(--v-theme-on-surface)); }
.ptrk-metric--warn .ptrk-metric__value { color: rgb(var(--v-theme-warning)); }
.ptrk-metric--ok .ptrk-metric__value { color: rgb(var(--v-theme-success)); }
.ptrk-metric__meta { margin-top: auto; padding-top: 6px; font-size: .7rem;
                     line-height: 1.35; color: rgba(var(--v-theme-on-surface), .48);
                     /* 允许换行：窄屏两列布局下卡片只有约 190px，
                        「MP 内 34 · 仅规则库 8」实测 client=187 scroll=197，
                        不给换行机会就会顶出卡片。中文换行不破坏可读性，
                        因为这里每一段本身就是完整短语，断在「·」处也自然。 */
                     overflow-wrap: anywhere; }

/* ---- 规则库可信度：分段条，不依赖 VProgressLinear（宿主未实现） ---- */
.ptrk-meter { padding: 12px 14px; border-radius: 12px;
              border: 1px solid rgba(var(--v-theme-on-surface), .10);
              background: rgba(var(--v-theme-on-surface), .025); }
.ptrk-meter__head { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 8px; }
.ptrk-meter__title { font-size: .82rem; font-weight: 600; white-space: nowrap; }
.ptrk-meter__verdict { font-size: .74rem; font-weight: 600; white-space: nowrap; }
.ptrk-meter__verdict--ok { color: rgb(var(--v-theme-success)); }
.ptrk-meter__verdict--warn { color: rgb(var(--v-theme-warning)); }
.ptrk-meter__verdict--bad { color: rgb(var(--v-theme-error)); }
.ptrk-meter__verdict--idle { color: rgba(var(--v-theme-on-surface), .5); }
/* 比例靠右，但**窄屏下要能落到下一行**：margin-left:auto 在 flex-wrap 里
   会把这一项推到行尾，行内放不下时换行而不是溢出。 */
.ptrk-meter__ratio { margin-left: auto; font-size: .78rem; font-weight: 700;
                     font-variant-numeric: tabular-nums; white-space: nowrap;
                     color: rgba(var(--v-theme-on-surface), .75); }
.ptrk-meter__bar { display: flex; height: 8px; margin: 10px 0 9px;
                   border-radius: 999px; overflow: hidden;
                   background: rgba(var(--v-theme-on-surface), .09); }
.ptrk-meter__seg { height: 100%; }
.ptrk-meter__seg--ok { background: rgb(var(--v-theme-success)); }
.ptrk-meter__seg--warn { background: rgb(var(--v-theme-warning)); }
.ptrk-meter__seg--bad { background: rgb(var(--v-theme-error)); }
.ptrk-meter__legend { display: flex; flex-wrap: wrap; gap: 4px 14px;
                      font-size: .72rem; color: rgba(var(--v-theme-on-surface), .6); }
.ptrk-meter__legend b { font-weight: 700; font-variant-numeric: tabular-nums;
                        color: rgba(var(--v-theme-on-surface), .85); }
.ptrk-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%;
            margin-inline-end: 6px; vertical-align: middle; }
.ptrk-dot--ok { background: rgb(var(--v-theme-success)); }
.ptrk-dot--warn { background: rgb(var(--v-theme-warning)); }
.ptrk-dot--bad { background: rgb(var(--v-theme-error)); }
.ptrk-dot--idle { background: rgba(var(--v-theme-on-surface), .3); }

/* ---- 区块标题：竖线 + 标题 + 数量 + 一条延伸到右边的细线 ---- */
.ptrk-sec { display: flex; align-items: center; gap: 8px; margin-top: 2px; }
/* 配置表单里 VRow 之间没有 gap，分区标题必须自己撑开上方空白，
   否则会紧贴上一个输入框的说明文字，被读成那段说明的一部分。 */
.ptrk-sec--spaced { margin-top: 26px; margin-bottom: 4px; }
.ptrk-sec__bar { flex: none; width: 3px; height: 15px; border-radius: 2px;
                 background: rgb(var(--v-theme-primary)); }
.ptrk-sec__title { font-size: .92rem; font-weight: 700; letter-spacing: -.01em; }
.ptrk-sec__count { font-size: .72rem; font-weight: 600; font-variant-numeric: tabular-nums;
                   color: rgba(var(--v-theme-on-surface), .45); }
.ptrk-sec__rule { flex: 1 1 auto; height: 1px; min-width: 12px;
                  background: rgba(var(--v-theme-on-surface), .12); }

/* ---- 折叠面板：标题行高度与字重，让分组读起来像"分组" ---- */
.ptrk .v-expansion-panel { border-radius: 10px !important;
                           border: 1px solid rgba(var(--v-theme-on-surface), .08); }
.ptrk .v-expansion-panel + .v-expansion-panel { margin-top: 6px; }
.ptrk .v-expansion-panel-title { min-height: 46px !important; padding-inline: 12px !important; }
.ptrk .v-expansion-panel-title__overlay { border-radius: 10px; }
.ptrk .v-expansion-panel-text__wrapper { padding: 0 12px 12px !important; }
.ptrk-panel-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; width: 100%; }
.ptrk-panel-title__text { font-size: .84rem; font-weight: 600;
                          color: rgb(var(--v-theme-on-surface)); }

/* ---- 风险卡片：一条风险一张卡，逐行读，不做两列表格 ---- */
.ptrk-risk { padding: 10px 12px; border-radius: 8px; margin-bottom: 6px;
             border: 1px solid rgba(var(--v-theme-on-surface), .08);
             border-left-width: 3px;
             background: rgba(var(--v-theme-on-surface), .02); }
.ptrk-risk--critical { border-left-color: rgb(var(--v-theme-error)); }
.ptrk-risk--warning { border-left-color: rgb(var(--v-theme-warning)); }
.ptrk-risk--info { border-left-color: rgb(var(--v-theme-info)); }
.ptrk-risk__head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.ptrk-risk__title { font-size: .85rem; font-weight: 600; }
.ptrk-risk__site { font-size: .72rem; color: rgba(var(--v-theme-on-surface), .45); }
.ptrk-risk__line { margin-top: 5px; font-size: .78rem; line-height: 1.55;
                   color: rgba(var(--v-theme-on-surface), .68); }
.ptrk-risk__act { display: flex; align-items: flex-start; gap: 6px;
                  margin-top: 7px; font-size: .78rem; line-height: 1.5;
                  color: rgb(var(--v-theme-primary)); }

/* ---- 表格：只压高度与内边距，不改颜色 ---- */
.ptrk-table th { height: 34px !important; padding: 0 8px !important;
                 font-size: .72rem; font-weight: 600; white-space: nowrap;
                 color: rgba(var(--v-theme-on-surface), .58); }
.ptrk-table td { padding: 7px 8px !important; font-size: .8rem; vertical-align: middle; }
.ptrk-table td.ptrk-kv__k { width: 92px; font-size: .74rem; font-weight: 600;
                            white-space: nowrap;
                            color: rgba(var(--v-theme-on-surface), .55); }
.ptrk-table tbody tr:hover { background: rgba(var(--v-theme-on-surface), .03); }

/* ---- 站点总表：分配列宽，避免宽屏下各列被拉散到需要横向跳读 ---- */
/* 注意：class 挂在 ``VTable`` 根节点上，而该根节点是 ``div.v-table``，
   真正的 ``<table>`` 在它内部。``table-layout`` 必须写到内层 table 上，
   直接写 ``.ptrk-table { table-layout: fixed }`` 会落在 div 上，静默无效。 */
/* 六列都是短文本，让浏览器均分会把「站点」压窄、把空列撑宽。
   这里按内容量给一个稳定比例：站点最宽，H&R/封号次之，签到与两个标签列窄。 */
.ptrk-table--sites table { table-layout: fixed; width: 100%; }
.ptrk-table--sites table th:nth-child(1), .ptrk-table--sites table td:nth-child(1) { width: 22%; }
.ptrk-table--sites table th:nth-child(2), .ptrk-table--sites table td:nth-child(2) { width: 15%; }
.ptrk-table--sites table th:nth-child(3), .ptrk-table--sites table td:nth-child(3) { width: 15%; }
.ptrk-table--sites table th:nth-child(4), .ptrk-table--sites table td:nth-child(4) { width: 13%; }
.ptrk-table--sites table th:nth-child(5), .ptrk-table--sites table td:nth-child(5) { width: 21%; }
.ptrk-table--sites table th:nth-child(6), .ptrk-table--sites table td:nth-child(6) { width: 14%; }
/* 固定布局下 td 会按宽度换行，长文本必须允许断行而不是溢出单元格 */
.ptrk-table--sites table td { overflow-wrap: anywhere; }

/* ---- 窄屏：六列表格改回 auto 布局，交给 wrapper 横向滚动 ---- */
@media (max-width: 640px) {
  /* 宽屏那套「固定布局 + 百分比列宽」在窄屏是错的：
     容器实测只有 287px，按 22/15/15/13/21/14 分下去，最窄一列 37px，
     而「不登录封号」表头 nowrap 需要 66px、「MoviePilot」需要 71px。
     fixed 布局不会让 th 溢出，它直接把**文字裁掉**——用户看到的是
     「不登录封」和「MoviePil」，比横向滚动糟糕得多，而且看不出被裁了。

     这里改回 auto：各列按内容取宽，表格自然宽度约 373px，
     超出容器的部分由 Vuetify 自带的 .v-table__wrapper（overflow-x: auto）
     承接。宁可让用户横向滑一下，也不要给他看半截列名。
     min-width: 100% 保证内容很少时表格仍然撑满，不会缩成窄条。 */
  .ptrk-table--sites table { table-layout: auto; width: auto; min-width: 100%; }
  /* 百分比列宽必须显式清掉：auto 布局下它们退化成「建议宽度」，
     仍会把「站点」压到 22%，长域名被迫断成多行。 */
  .ptrk-table--sites table th:nth-child(1), .ptrk-table--sites table td:nth-child(1),
  .ptrk-table--sites table th:nth-child(2), .ptrk-table--sites table td:nth-child(2),
  .ptrk-table--sites table th:nth-child(3), .ptrk-table--sites table td:nth-child(3),
  .ptrk-table--sites table th:nth-child(4), .ptrk-table--sites table td:nth-child(4),
  .ptrk-table--sites table th:nth-child(5), .ptrk-table--sites table td:nth-child(5),
  .ptrk-table--sites table th:nth-child(6), .ptrk-table--sites table td:nth-child(6) {
    width: auto;
  }
  /* 「站点」列必须同时兜底和封顶。
     兜底最重要：auto 布局下这一列的最小内容宽度接近 0（域名带
     overflow-wrap: anywhere，处处可断），浏览器于是把**最窄**的宽度分给它——
     实测只剩 40px，pt1.example.com 被逐字断成 pt1/.ex/am/ple/co/m 六行，
     行高翻倍且完全读不出来。这比原来的「裁掉列名」更难读。
     min-width 取 128px：内容区 112px（128 - 左右各 8px padding），
     够放下 .75rem 的 pt13.example.com（实测 107px）。
     封顶：内容是站名 + 域名两行，不封顶会独占半张表。max-width 必须严格
     大于 min-width——两者相等时浏览器按 min-width 处理，封顶静默失效，
     浏览器还会按 min-content 语义把它当建议值，实测会跑成 460px。
     表格总宽随之变成约 462px，超出容器的部分照旧横向滚动。 */
  .ptrk-table--sites table td:nth-child(1) { min-width: 128px; max-width: 148px; }
}

/* ---- 规则原文 ---- */
.ptrk-quote { padding: 9px 12px; border-radius: 0 8px 8px 0;
              border-left: 3px solid rgba(var(--v-theme-on-surface), .18);
              background: rgba(var(--v-theme-on-surface), .025);
              font-size: .78rem; line-height: 1.7; white-space: pre-wrap;
              overflow-wrap: anywhere; }

/* ---- 操作栏 ---- */
.ptrk-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.ptrk-actions__note { flex: 1 1 240px; font-size: .72rem; line-height: 1.45;
                      color: rgba(var(--v-theme-on-surface), .5); }

/* ---- 站点详情：账号现状的一行指标 ---- */
.ptrk-account { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: .76rem;
                color: rgba(var(--v-theme-on-surface), .62); }
.ptrk-account b { font-weight: 700; font-variant-numeric: tabular-nums;
                  color: rgb(var(--v-theme-on-surface)); }

/* ---- 窄屏：锚点与指标各自独占整行 ---- */
@media (max-width: 820px) {
  /* 必须写 minmax(0, 1fr)，不能写 1fr。
     1fr 等价于 minmax(auto, 1fr)，下限是**内容的最小宽度**；而这里的内容
     最小宽度由 .ptrk-metrics 的四个指标卡决定，实测 453px，于是单列被撑到
     453px，在 403px 的容器里横向溢出 50px（实测 client=403 scroll=453）。
     只有显式把下限写成 0，列宽才会真正跟着容器收缩。 */
  .ptrk-hero { grid-template-columns: minmax(0, 1fr); }
  .ptrk-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .ptrk-anchor__value { font-size: 2.2rem; }
}
"""


# ---------------------------------------------------------------------- 通用组件


def _col(content: List[dict], **props: Any) -> dict:
    """生成栅格列。"""
    return {"component": "VCol", "props": props or {"cols": 12}, "content": content}


def _row(*cols: dict) -> dict:
    """生成栅格行。"""
    return {"component": "VRow", "content": list(cols)}


def _node(cls: str, text: str = "", content: Optional[List[dict]] = None,
          **props: Any) -> dict:
    """
    生成一个带类名的 ``div`` 节点。

    页面里大量使用「一个 div 挂一个语义类名」，逐个手写 dict 既啰嗦又容易漏掉
    ``props`` 结构，统一走这里。

    **不要在这里传标签名**。曾经写成 ``_node("span", "文字")`` 想要一个 span，
    实际得到的是 ``<div class="span">``——标签名被当成类名，div 是块级元素，
    于是本该横排的「● 需立即处理」被拆成了上下两行。要别的标签用 _span/_b/_tag。

    :param cls: 类名（必须是 ``ptrk-`` 前缀下的自有类）
    :param text: 纯文本内容
    :param content: 子组件列表
    """
    node: Dict[str, Any] = {"component": "div", "props": {"class": cls, **props}}
    if content is not None:
        node["content"] = content
    if text:
        node["text"] = text
    return node


def _tag(tag: str, text: str = "", content: Optional[List[dict]] = None,
         cls: str = "", **props: Any) -> dict:
    """
    生成任意原生标签。

    :param tag: 标签名，如 span / b / div
    :param text: 纯文本内容
    :param content: 子组件列表
    :param cls: 可选的类名
    """
    p: Dict[str, Any] = dict(props)
    if cls:
        p["class"] = cls
    node: Dict[str, Any] = {"component": tag, "props": p}
    if content is not None:
        node["content"] = content
    if text:
        node["text"] = text
    return node


def _span(text: str = "", content: Optional[List[dict]] = None, **props: Any) -> dict:
    """生成行内 ``span``。用于「标签 + 数值」这种必须横排的小结构。"""
    return _tag("span", text=text, content=content, **props)


def _b(text: str) -> dict:
    """生成加粗 ``b``。数值用它，配合 tabular-nums 对齐。"""
    return _tag("b", text=text)


def _section(title: str, count: Optional[int] = None,
             spaced: bool = False) -> dict:
    """
    区块标题。

    以前是一行 12px 灰字，视觉权重比它下面的折叠标题还低，读起来像说明文字
    而不是分组。现在用「3px 强调竖线 + 标题 + 数量 + 一条延伸到右边的细线」
    把"这是一个新区块"说清楚：竖线给位置，细线给边界，数量给规模。

    :param spaced: 上方留出较大间距。详情页各块本来就靠 flex gap 分开，
        不需要额外间距；配置表单里 ``VRow`` 之间没有 gap，分区标题会紧贴
        上一个输入框，读起来像那个输入框的附属文字，这时要传 True。
    """
    content: List[dict] = [_node("ptrk-sec__bar"), _node("ptrk-sec__title", title)]
    if count is not None:
        content.append(_node("ptrk-sec__count", str(count)))
    content.append(_node("ptrk-sec__rule"))
    return _node("ptrk-sec" + (" ptrk-sec--spaced" if spaced else ""),
                 content=content)


def _show_when(key: str) -> str:
    """
    生成宿主的条件显示表达式。

    宿主认的是 Vue 插值 ``{{ 表达式 }}``，表达式里**直接写 model 键名**——
    不是 ``model.xxx``，也没有 JS 的 ``!!``。官方 imdbsource 的写法可对照：
    字段 ``{"model": "mtype"}`` 配 ``{"show": "{{mtype == 'movies'}}"}``。

    0.0.7 之前这里写的是 ``"!!model.notify"``，宿主不认这种语法，结果是
    **该隐藏的没隐藏、该显示的一直显示**——不报错，只是条件失效。包成一个
    函数是为了让这种错法在类型上不可能出现：调用方只能传键名。
    """
    return "{{%s}}" % key


def _switch(model: str, label: str, hint: str = "", md: int = 6,
            show_when: Optional[str] = None) -> dict:
    """
    生成开关字段列。

    :param show_when: 另一个开关的 model 键名。给了就在那个开关为真时才显示
        本控件；传整个表达式请自行保证 ``{{ }}`` 语法。
    """
    props: Dict[str, Any] = {"model": model, "label": label}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show_when:
        props["show"] = _show_when(show_when)
    return _col([{"component": "VSwitch", "props": props}], cols=12, md=md)


def _text(model: str, label: str, hint: str = "", md: int = 6,
          show_when: Optional[str] = None, **extra: Any) -> dict:
    """生成文本输入列。``show_when`` 语义同 :func:`_switch`。"""
    props: Dict[str, Any] = {"model": model, "label": label, **extra}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show_when:
        props["show"] = _show_when(show_when)
    return _col([{"component": "VTextField", "props": props}], cols=12, md=md)


def _number(model: str, label: str, hint: str = "", md: int = 6,
            show_when: Optional[str] = None, **extra: Any) -> dict:
    """生成数字输入列。``show_when`` 语义同 :func:`_switch`。"""
    props: Dict[str, Any] = {"model": model, "label": label, "type": "number", **extra}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show_when:
        props["show"] = _show_when(show_when)
    return _col([{"component": "VTextField", "props": props}], cols=12, md=md)


def _chip(text: str, color: str = "grey", size: str = "x-small", **props: Any) -> dict:
    """生成标签。"""
    return {
        "component": "VChip",
        "props": {"size": size, "color": color, "variant": "tonal", **props},
        "text": text,
    }


def _muted(text: str, cls: str = "text-caption text-medium-emphasis") -> dict:
    """生成弱化文本。"""
    return {"component": "div", "props": {"class": cls}, "text": text}


def _metric(name: str, value: Any, meta: str = "", tone: str = "") -> dict:
    """
    参考指标格子。

    刻意不配图标：图标会抢走视觉权重，把注意力从"这个数字说明了什么"转到
    "这个图标真好看"上。整块只有「需立即处理」有权重，其余五格都只是参考值。

    :param name: 指标名
    :param value: 数值
    :param meta: 补充说明（口径必须写清，否则用户会去 MP 里数，然后对不上）
    :param tone: ``warn`` / ``ok``，用于给数值上语义色；空表示中性
    """
    cls = "ptrk-metric"
    if tone:
        cls += f" ptrk-metric--{tone}"
    content: List[dict] = [
        _node("ptrk-metric__name", name),
        _node("ptrk-metric__value", str(value)),
    ]
    if meta:
        content.append(_node("ptrk-metric__meta", meta))
    return _node(cls, content=content)


def _stats_row(stats: Dict[str, Any], report: Optional[Report]) -> dict:
    """
    顶部：单一锚点 + 四个参考指标。

    替代原来那张占满屏幕宽度的告警卡，也替代了六格等大数字条——六个数一样大
    等于六个都不重要，42 和 3 视觉权重相同时用户不知道该看哪个。现在左侧一格
    「需立即处理」独占一个色块，右侧四格退成参考值。

    「规则已核对 / 未核对」不再放这里：那是**规则库**的质量，归下面的可信度条
    表达。同一组数字在一屏里出现两次，用户会开始怀疑哪个是对的。
    """
    views = report.views if report else []
    sites = len(views)
    # views 既含 MoviePilot 里的站，也含"只在规则库里"的站。
    # 标签不能写成"MoviePilot 中的"，否则和站点数对不上——用户会去 MP 里数。
    in_mp_count = sum(1 for v in views if v.in_mp)

    risk_total = len(report.risks) if report else 0
    action_count = 0
    if report:
        action_count = sum(
            1 for r in report.risks
            if _RISK_GROUP_OF.get(r.kind.value, GROUP_DATA) == GROUP_ACTION
        )

    # 与 _site_panels() 同口径：已配进 MP 但规则库里没有这个站
    no_rule_count = sum(1 for v in views if v.in_mp and v.rule is None)
    total_rules = stats.get("total", 0)

    risky = action_count > 0
    anchor_content = [
        _node("ptrk-anchor__label", content=[
            _node(_dot_class("bad" if risky else "ok")),
            _span("需立即处理"),
        ]),
        _node("ptrk-anchor__value", str(action_count)),
        _node("ptrk-anchor__hint",
              "账号风险，点开下面「账号风险」看是哪些站点"
              if risky else "没有需要马上处理的事，剩余项目都是资料待补"),
    ]

    metrics = [
        _metric("站点", sites, f"MP 内 {in_mp_count} · 仅规则库 {sites - in_mp_count}"),
        _metric("待留意", max(risk_total - action_count, 0),
                "规则不完整 / 可选优化", "warn" if risk_total > action_count else ""),
        # 「缺档案」不能从 ruleset_stats 取：那个函数只统计**规则库**，
        # 里面没有"站点有没有配进 MoviePilot"的信息，键名也不存在，
        # 直接 .get("without_rule", 0) 会永远读到 0，和下面分组里的
        # 「已配 MP 但无规则档案 32」当场矛盾。改从 report.views 现算。
        _metric("缺档案站点", no_rule_count,
                "已配 MP 但没规则" if no_rule_count else "全部有档案",
                "warn" if no_rule_count else "ok"),
        _metric("规则库", total_rules, "见下方可信度" if total_rules else "还没有任何规则"),
    ]

    return _node(
        "ptrk-hero",
        content=[
            _node("ptrk-anchor" + ("" if risky else " ptrk-anchor--clear"),
                  content=anchor_content),
            _node("ptrk-metrics", content=metrics),
        ],
    )


def _dot_class(tone: str) -> str:
    """圆点色类名。"""
    return {"ok": "ptrk-dot ptrk-dot--ok", "warn": "ptrk-dot ptrk-dot--warn",
            "bad": "ptrk-dot ptrk-dot--bad"}.get(tone, "ptrk-dot ptrk-dot--idle")


def _trust_meter(stats: Dict[str, Any], report: Optional[Report]) -> dict:
    """
    规则库可信度条。

    这个模块的唯一目的是让用户看到"数据质量"，而不是"系统运行正常"。
    一个规则库有 80% 未核对时，页面绝不能给绿色对勾——所以判断结论和
    颜色都由「已核对占比」算出来，不能写死。

    比例用一条分段条表达，不用 VProgressLinear：宿主没有实现那个组件，
    写了不会报错，只会静默少一块。
    """
    total = stats.get("total", 0)
    by_conf = stats.get("by_confidence") or {}
    verified = by_conf.get("verified", 0)
    unverified = by_conf.get("unverified", 0)
    stale = by_conf.get("stale", 0)
    incomplete = stats.get("incomplete_count", 0)

    if total == 0:
        verdict, tone = "规则库为空", "idle"
    elif verified / total >= 0.6:
        verdict, tone = "可信度良好", "ok"
    elif verified / total >= 0.3:
        verdict, tone = "部分规则未核对", "warn"
    else:
        verdict, tone = "可靠性偏低，多数规则未核对", "bad"

    ratio = int(round(verified / total * 100)) if total else 0

    head: List[dict] = [
        _node("ptrk-meter__title", "规则库可信度"),
        _node(f"ptrk-meter__verdict ptrk-meter__verdict--{tone}", verdict),
        _node("ptrk-meter__ratio", f"{ratio}% 原文已核对" if total else "—"),
    ]

    bar: List[dict] = []
    if total:
        for count, seg in ((verified, "ok"), (unverified, "warn"), (stale, "bad")):
            if count <= 0:
                continue
            bar.append({
                "component": "div",
                "props": {"class": f"ptrk-meter__seg ptrk-meter__seg--{seg}",
                          "style": f"width:{count / total * 100:.4f}%"},
            })

    legend: List[dict] = [
        _node("ptrk-meter__legend-item", content=[
            _node("ptrk-dot ptrk-dot--ok"),
            _span("已核对 "), _b(str(verified)),
        ]),
        _node("ptrk-meter__legend-item", content=[
            _node("ptrk-dot ptrk-dot--warn"),
            _span("未核对 "), _b(str(unverified)),
        ]),
    ]
    if stale:
        legend.append(_node("ptrk-meter__legend-item", content=[
            _node("ptrk-dot ptrk-dot--bad"),
            _span("可能过时 "), _b(str(stale)),
        ]))
    if incomplete:
        legend.append(_node("ptrk-meter__legend-item", content=[
            _span("缺关键信息 "), _b(str(incomplete)),
        ]))
    legend.append(_node("ptrk-meter__legend-item",
                        content=[_span("共 "), _b(str(total)), _span(" 条")]))

    content: List[dict] = [
        _node("ptrk-meter__head", content=head),
        _node("ptrk-meter__bar", content=bar,
              role="img",
              **{"aria-label": f"规则库共 {total} 条，已核对 {verified} 条，未核对 {unverified} 条"}),
        _node("ptrk-meter__legend", content=legend),
    ]
    if total and verified / total < 0.6:
        content.append(_muted(
            "未核对的规则可能与你账号的适用条款不同。建议逐条对照站点规则页后标为「原文已核对」。",
            "text-caption text-medium-emphasis mt-2",
        ))
    if report is not None:
        content.append(_muted(f"上次检查：{report.generated_at}",
                              "text-caption text-disabled mt-1"))
    return _node("ptrk-meter", content=content)


def _expansion_panels(panels: List[dict]) -> dict:
    """把若干折叠面板组装成组。"""
    return {"component": "VExpansionPanels",
            "props": {"variant": "accordion", "multiple": True, "flat": True},
            "content": panels}


def _panel(title: str, count: int, color: str, body: List[dict]) -> dict:
    """
    单个折叠面板：标题带数量，点开才是明细。

    展开状态不通过 ``model-value`` 控制：宿主渲染器只透传静态 props，
    没有与之配套的 v-model 绑定，写了也不会生效（还会让人误以为能控制）。
    "默认展开"的意图因此体现在**排序**上——重要的组排在最前面，
    用户点开的第一组就是最该看的那一组。所有面板初始都是收起状态。

    标题里只放数量徽标，不再追加「N 项」的副文案：数量已经是扫读锚点，
    同一信息说两遍会让人以为标题和正文对不上。
    """
    # 数量为 0 时不要显示"0"徽标：0 是个需要解读的数字，而空组本来就要靠
    # 文案说明（比如"没有账号风险"）。这里给一个对勾替代，扫一眼就知道没事。
    if count:
        badge = _chip(str(count), color, size="small")
    else:
        badge = _chip("✓", "success", size="small")

    title_content: List[dict] = [
        badge,
        # 标题用 body-2 + medium：比 caption 明确，又不抢上面 section 标题的层级
        _node("ptrk-panel-title__text", title),
    ]

    return {
        "component": "VExpansionPanel",
        "content": [
            {
                "component": "VExpansionPanelTitle",
                "content": [_node("ptrk-panel-title", content=title_content)],
            },
            {"component": "VExpansionPanelText", "content": body},
        ],
    }


# ---------------------------------------------------------------------- 配置表单


def build_form() -> List[dict]:
    """
    返回配置表单页面 JSON。

    同样要带 style 节点：表单里用了 ``_section()`` 作分区标题，而它的竖线与
    延伸细线都来自 ``.ptrk-sec*`` 规则。不带样式时这些 div 会退化成几个紧挨的
    文字（「运行」「规则库」看起来像输入框的标签），分区感完全丢失。

    根类只包住表单内容，不包 ``VForm`` 本身：``VForm`` 需要占满宿主对话框宽度，
    套进 flex 容器后宽度由内容决定，输入框会缩成一列。
    """
    return [
        {"component": "style", "text": _PAGE_CSS},
        {
            "component": "VForm",
            "content": [
                _node(ROOT_CLASS, content=[
            _row(_col([{
                "component": "VAlert",
                "props": {
                    "type": "info",
                    "variant": "tonal",
                    "density": "compact",
                    "class": "mb-2",
                    "text": (
                        "本插件只读取 MoviePilot 已有的站点与账号数据，不会访问任何 PT 站点页面，"
                        "不签到、不刷流、不下种。规则数据来自内置预置与你的手动录入。"
                    ),
                },
            }], cols=12)),

            # ---- 运行 ----
            _section("运行", spaced=True),
            _row(
                _switch("enabled", "启用插件",
                        "关闭后不再定时检查，页面仍可手动查看", md=4),
                _switch("notify", "发送提醒通知",
                        "只在有需要处理的问题时才发送", md=4),
                _switch("only_when_risky", "仅在有风险时通知",
                        "关掉会每天收到一条「一切正常」", md=4,
                        show_when="notify"),
            ),
            _row(
                _text("cron", "检查周期（Cron）",
                      "默认每天早上 9 点。登录到期这类事情不需要更频繁",
                      md=4, placeholder="0 9 * * *"),
                _switch("notify_digest", "另发规则库摘要",
                        "定期告诉你规则库有多少条没核对、多少条缺信息", md=4),
                _text("digest_cron", "摘要周期（Cron）",
                      "默认每周一上午 10 点", md=4,
                      placeholder="0 10 * * 1", show_when="notify_digest"),
            ),

            # ---- 规则库 ----
            _section("规则库", spaced=True),
            _row(
                _switch("include_mp_only", "显示 MoviePilot 里的全部站点",
                        "包括还没有规则资料的站——它们更需要你去补录", md=6),
                _switch("include_imported", "纳入导入的规则包",
                        "关掉只显示内置预置与你手动录入的规则", md=6),
            ),
            _row(
                _number("stale_months", "规则过期判定（月）",
                        "超过这个时间未更新的规则会被标为「可能过时」", md=6, min=1, max=60),
            ),

            # ---- 提醒项目 ----
            _section("提醒哪些项目", spaced=True),
            _row(
                _switch("warn_hr", "H&R 风险",
                        "站点有 H&R 但你当前没有做种", md=4),
                _switch("warn_ratio", "分享率偏低",
                        "低于阈值时提醒", md=4),
                _switch("warn_credential", "凭据失效",
                        "Cookie 或 API Key 过期", md=4),
            ),
            _row(
                _number("ratio_warn", "分享率告警阈值",
                        "低于此值提醒。这是经验值，不是站点硬规则", md=4, step=0.1, min=0),
                _number("login_warn_days", "登录到期提前几天提醒",
                        "离封号还有几天时开始提醒", md=4, min=1, max=90),
                _switch("warn_checkin", "签到未配置",
                        "需要配合能判断签到状态的插件，判断不了时不提醒", md=4),
            ),
            _row(
                _switch("warn_rule_incomplete", "规则缺关键信息",
                        "提醒你补录 H&R、登录、签到等关键项", md=4),
                _switch("warn_unverified", "规则未核对",
                        "提醒你确认内置预置的规则是否适用于你的账号", md=4),
                _switch("rich_text", "使用富文本通知",
                        "部分渠道（如邮件、企业微信）支持排版更好的格式", md=4),
            ),

            # ---- 数据来源说明 ----
            _row(_col([{
                "component": "VAlert",
                "props": {
                    "type": "warning",
                    "variant": "tonal",
                    "density": "compact",
                    "class": "mt-4",
                    "text": (
                        "关于「上次手动登录日期」：MoviePilot 的站点数据更新时间是采集时间，"
                        "不是你的登录时间——签到脚本也会刷新它。所以本插件无法自动判断你多久没登录，"
                        "需要你在站点详情里手动填写，登录到期提醒才准确。"
                    ),
                },
            }], cols=12)),
                ]),
            ],
        },
    ]


# ---------------------------------------------------------------------- 按钮


def _button(label: str, path: str, plugin_id: str, color: str = "primary",
            params: Optional[Dict[str, Any]] = None, size: str = "small",
            variant: str = "tonal") -> dict:
    """
    生成调用插件 API 的按钮。

    不要凭猜给按钮加 ``loading`` / ``disabled``：宿主是否实现无法验证，
    失效是静默的。需要反馈就靠文字说明或后端状态。

    :param label: 按钮文字
    :param path: API 路径（不含 plugin/{id}/ 前缀）
    :param plugin_id: 运行实例 ID
    :param color: 颜色
    :param params: 请求参数
    :param size: 尺寸
    :param variant: 视觉样式
    """
    props: Dict[str, Any] = {"size": size, "class": "me-2", "color": color,
                             "variant": variant}
    return {
        "component": "VBtn",
        "props": props,
        "text": label,
        "events": {"click": {
            "api": f"plugin/{plugin_id}/{path}",
            "method": "post",
            "params": params or {},
        }},
    }


def _action_bar(plugin_id: str) -> dict:
    """
    生成顶部操作栏。

    三条说明都不是装饰，每一条都在回答「点了之后会怎样」——JSON 模式没有
    响应式，宿主代发完请求不会重渲染，用户很容易以为按钮没反应：

    - **检查完要关掉弹窗再打开才看得到新数字**。这是 JSON 模式的硬限制：
      组件树是打开弹窗那一刻算好的快照。不讲清的话，用户点完「立即检查」
      看到进度条转一圈、页面纹丝不动，只会认为它坏了。
    - **摘要设有 90 秒冷却**。冷却期内点按钮返回「刚刚已发送过，请 XX 秒后再试」，
      事先不知道有这个机制就会以为出故障。
    - **导出只含自己录入/导入的规则**。内置预置是随插件分发的，导出它等于
      把同一份数据再发一遍；不写清的话，空导出会被当成「我的规则丢了」。
    """
    return _node("ptrk-actions", content=[
        _button("立即检查", "check", plugin_id),
        _button("发送摘要", "digest", plugin_id, color="secondary"),
        _button("导出规则库", "export", plugin_id, color="grey"),
        _node("ptrk-actions__note",
              "点「立即检查」会真的跑一遍，但本页是打开时的快照，"
              "数字不会自己变——关掉本窗口再打开才能看到结果。"),
        _node("ptrk-actions__note",
              "摘要设有 90 秒冷却：连点或定时任务同时触发时只会发出一条，不会重复推送。"),
        _node("ptrk-actions__note",
              "导出只含你自己录入或导入的规则；内置预置随插件分发，不在导出范围内。"),
    ])


# ---------------------------------------------------------------------- 表格


def _table(headers: List[str], rows: List[dict], cls: str = "") -> dict:
    """
    生成紧凑表格。表头只给文字，样式全部由 .ptrk-table 控制。

    ``cls`` 用于附加版式修饰类（如 ``ptrk-table--sites`` 的列宽分配）。
    """
    return {
        "component": "VTable",
        "props": {"density": "compact", "hover": True,
                  "class": "ptrk-table" + (f" {cls}" if cls else "")},
        "content": [
            {
                "component": "thead",
                "content": [{
                    "component": "tr",
                    "content": [{"component": "th", "props": {"class": "text-start"},
                                 "text": h} for h in headers],
                }],
            },
            {"component": "tbody", "content": rows},
        ],
    }


def _rule_table(views: List[SiteView], limit: int = MAX_ROWS) -> dict:
    """
    规则总表。

    每一行都带来源与可信度标签，这是页面最重要的信息——比具体的数字还重要，
    因为它决定用户该不该信这些数字。
    """
    rows: List[dict] = []
    for view in views[:limit]:
        rule = view.rule
        site_cell = {"component": "td", "props": {"class": "text-start"}, "content": [
            {"component": "div", "props": {"class": "font-weight-medium"},
             "text": view.display_name()},
            _muted(view.domain),
        ]}

        if rule is None:
            rows.append({
                "component": "tr",
                "content": [
                    site_cell,
                    {"component": "td", "props": {"class": "text-caption"}, "text": "—"},
                    {"component": "td", "props": {"class": "text-caption"}, "text": "—"},
                    {"component": "td", "props": {"class": "text-caption"}, "text": "—"},
                    {"component": "td", "content": [_chip("无规则档案", "grey")],
                     "props": {"class": "text-start"}},
                    {"component": "td", "content": [
                        _chip("待补充", "warning") if view.in_mp else _chip("未加入 MP", "grey"),
                    ], "props": {"class": "text-start"}},
                ],
            })
            continue

        conf = rule.effective_confidence()
        rows.append({
            "component": "tr",
            "content": [
                site_cell,
                {"component": "td", "props": {"class": "text-caption text-no-wrap text-start"},
                 "text": _hr_summary(rule)},
                {"component": "td", "props": {"class": "text-caption text-no-wrap text-start"},
                 "text": _login_summary(rule)},
                {"component": "td", "props": {"class": "text-caption text-no-wrap text-start"},
                 "text": rule.checkin.label if rule.checkin is not None else "未查到"},
                {"component": "td", "props": {"class": "text-start"}, "content": [
                    _chip(conf.label, _CONFIDENCE_COLORS.get(conf, "grey")),
                    _chip(rule.source.label, _SOURCE_COLORS.get(rule.source, "grey"),
                          **{"class": "ms-1"}),
                ]},
                {"component": "td", "props": {"class": "text-start"}, "content": [
                    _chip("MP 已配置", "success") if view.in_mp else _chip("未加入 MP", "grey"),
                ]},
            ],
        })

    if not rows:
        rows = [{
            "component": "tr",
            "content": [{
                "component": "td",
                "props": {"colspan": 6, "class": "text-caption text-medium-emphasis text-center py-4"},
                "text": "规则库为空。先在 MoviePilot 添加站点，或点下方「录入规则」。",
            }],
        }]

    return _table(["站点", "H&R", "不登录封号", "签到", "数据可信度", "MoviePilot"],
                  rows, cls="ptrk-table--sites")


def _hr_summary(rule: SiteRule) -> str:
    """H&R 一栏的摘要文本。"""
    if rule.hr_mode is None:
        return "未查到"
    if rule.hr_mode is HrMode.NONE:
        return "无 H&R"
    text = rule.hr_mode.label
    if rule.hr_seed_hours is not None:
        text += f" {rule.hr_seed_hours:g}h"
    return text


def _login_summary(rule: SiteRule) -> str:
    """登录一栏的摘要文本。"""
    if rule.login_ban_days is not None:
        text = f"{rule.login_ban_days} 天"
    elif rule.login_ban_days_sealed is not None:
        text = f"封存 {rule.login_ban_days_sealed} 天"
    else:
        return "未查到"
    if rule.force_manual_login:
        text += "（仅手动）"
    return text


def _site_panels(views: List[SiteView]) -> List[dict]:
    """
    站点总表按状态分组折叠。

    分组不是为了好看，而是回答三个不同的问题：
    「哪些站我已经配好且查清楚了」→ 可以不用管
    「哪些站配了但没规则」→ 最该补的，因为风险未知
    「哪些站有规则但 MP 里没有」→ 要不要加进 MP

    中间那组排在最前面：它才是用户真正需要动手的部分。
    """
    ready = [v for v in views if v.in_mp and v.rule is not None]
    no_rule = [v for v in views if v.in_mp and v.rule is None]
    not_in_mp = [v for v in views if not v.in_mp]

    spec = [
        ("已配 MP 但无规则档案", no_rule, "warning",
         "这些站正在用，但插件不知道它们的规矩——风险未知比规则不完整更麻烦"),
        ("已配 MP 且有规则", ready, "success",
         "资料齐全，按规则校核即可"),
        ("有规则但未加入 MP", not_in_mp, "grey",
         "资料在库里，MoviePilot 里没配这个站"),
    ]

    panels: List[dict] = []
    for title, items, color, hint in spec:
        if not items:
            continue
        body: List[dict] = [_muted(hint), _rule_table(items)]
        if len(items) > MAX_ROWS:
            body.append(_muted(f"只显示前 {MAX_ROWS} 个，共 {len(items)} 个。"))
        panels.append(_panel(title, len(items), color, body))
    return panels


def _risk_card(risk: Risk) -> dict:
    """
    一条风险一张卡。

    以前是「级别 | 问题」两列表格，问题是明细和标题挤在同一格，一条风险占三行，
    十条就成一堵墙。改成卡片后：标题一行、明细每行一条、建议单独一行带箭头，
    扫读顺序是「哪严重 → 哪个站 → 发生了什么 → 我该做什么」。
    """
    content: List[dict] = [
        _node("ptrk-risk__head", content=[
            _chip(risk.level.label, _LEVEL_COLORS.get(risk.level, "grey"), size="x-small"),
            _node("ptrk-risk__title", risk.title),
            _node("ptrk-risk__site", risk.site_name or risk.site_domain),
        ]),
    ]
    for line in [x for x in (risk.detail or "").splitlines() if x.strip()][:4]:
        content.append(_node("ptrk-risk__line", line))
    if risk.suggestion:
        content.append(_node("ptrk-risk__act", content=[
            _span("→"), _span(risk.suggestion),
        ]))
    return _node(f"ptrk-risk ptrk-risk--{risk.level.value}", content=content)


def _risk_cards(risks: List[Risk]) -> List[dict]:
    """风险卡片列表，超量时给出截断说明。"""
    cards = [_risk_card(r) for r in risks[:MAX_RISK_CARDS]]
    if len(risks) > MAX_RISK_CARDS:
        cards.append(_muted(
            f"只显示前 {MAX_RISK_CARDS} 条，共 {len(risks)} 条。完整的结构化数据可通过插件 /report 接口获取。"
        ))
    return cards


def _group_risks(risks: List[Risk]) -> Dict[str, List[Risk]]:
    """
    把风险按「要不要现在动手」分组。

    未知类型归到资料组：新增一种风险时，最坏情况是被当成"稍后再看"，
    而不是被塞进"立即处理"吓人一跳。
    """
    groups: Dict[str, List[Risk]] = {key: [] for key, *_ in _RISK_GROUPS}
    for risk in risks:
        key = _RISK_GROUP_OF.get(risk.kind.value, GROUP_DATA)
        groups.setdefault(key, []).append(risk)
    return groups


def _risk_panels(risks: List[Risk]) -> List[dict]:
    """
    风险分组的折叠区。

    每组的标题带数量，展开后才是明细。只有「账号风险」在为空时也保留：
    如果直接隐藏，用户不知道是"真的没事"还是"插件没检查"。
    """
    grouped = _group_risks(risks)
    panels: List[dict] = []
    for key, title, hint, color in _RISK_GROUPS:
        items = grouped.get(key) or []
        if not items and key != GROUP_ACTION:
            # 空的次要分组直接不显示，避免页面被一堆「0」占满
            continue
        if items:
            body: List[dict] = [_muted(hint)] + _risk_cards(items)
        else:
            body = [{
                "component": "VAlert",
                "props": {"type": "success", "variant": "tonal",
                          "density": "compact", "class": "mb-2",
                          "text": "没有账号风险。"},
            }]
        panels.append(_panel(title, len(items),
                             color if items else "success", body))
    return panels


# ---------------------------------------------------------------------- 单站详情


def _site_panel(view: SiteView) -> dict:
    """
    单个站点的规则卡片。

    信息分组顺序按"会不会导致封号"排，不按数据模型顺序。
    最下面单列"规则原文"，让用户能自己核对。
    """
    rule = view.rule
    contents: List[dict] = []

    # ---- 标题行 ----
    header: List[dict] = [{
        "component": "span",
        "props": {"class": "text-subtitle-1 font-weight-bold me-2"},
        "text": view.display_name(),
    }]
    if rule is not None:
        conf = rule.effective_confidence()
        header.append(_chip(conf.label, _CONFIDENCE_COLORS.get(conf, "grey")))
        header.append(_chip(rule.source.label, _SOURCE_COLORS.get(rule.source, "grey"),
                            **{"class": "ms-1"}))
    else:
        header.append(_chip("无规则档案", "grey"))
    if view.in_mp:
        header.append(_chip("MP 已配置", "success", **{"class": "ms-1"}))
    else:
        header.append(_chip("未加入 MP", "grey", **{"class": "ms-1"}))
    contents.append(_node("d-flex flex-wrap align-center ga-2 mb-1", content=header))
    contents.append(_muted(view.domain))

    if rule is None:
        contents.append({
            "component": "VAlert",
            "props": {
                "type": "warning", "variant": "tonal", "density": "compact",
                "class": "mt-3",
                "text": (
                    "这个站还没有规则档案。不代表它没有 H&R 要求——只是本插件还不知道。"
                    "请到站点规则页确认后录入，或从规则包导入。"
                ),
            },
        })
    else:
        # 未核对警告放最前面，这是页面最重要的一句话
        if rule.confidence is not Confidence.VERIFIED:
            contents.append({
                "component": "VAlert",
                "props": {
                    "type": "warning" if rule.confidence is Confidence.UNVERIFIED else "error",
                    "variant": "tonal", "density": "compact", "class": "mt-3",
                    "text": (
                        "这条规则未经你核对，可能与你账号的适用条款不同"
                        "（例如高等级用户免疫 H&R）。请以站点规则页为准。"
                        if rule.confidence is Confidence.UNVERIFIED else
                        "这条规则超过一年未更新，站点规则可能已经调整，建议重新核对。"
                    ),
                },
            })
        elif rule.source is not RuleSource.USER:
            if infer_confidence(rule) is Confidence.VERIFIED:
                contents.append({
                    "component": "VAlert",
                    "props": {
                        "type": "info", "variant": "tonal", "density": "compact",
                        "class": "mt-3",
                        "text": "关键字段都已是你的录入值，可以核对站点原文后把这条标为「已核对」。",
                    },
                })

        contents.extend(_rule_detail_rows(rule))

    # ---- 账号现状 ----
    account: List[dict] = []
    if view.user_level:
        account.append(_span(content=[_span("等级 "), _b(view.user_level)]))
    if view.ratio is not None or view.has_no_download:
        # 下载量为 0 显示 ∞，与站点页面一致；照搬 MP 存的 0.00 会误导用户
        account.append(_span(content=[_span("分享率 "), _b(view.ratio_display())]))
    if view.seeding is not None:
        account.append(_span(content=[_span("做种 "), _b(f"{view.seeding:g}")]))
    if account:
        contents.append(_section("账号现状"))
        contents.append(_node("ptrk-account", content=account))
    if view.last_active:
        contents.append(_muted(
            f"数据采集于 {view.last_active}（这是采集时间，不是你的登录时间）",
            "text-caption text-disabled mt-1",
        ))
    if view.credential_error:
        contents.append(_muted(f"凭据问题：{view.credential_error}",
                              "text-caption text-error mt-1"))

    # ---- 规则原文 ----
    if rule is not None and rule.rule_text:
        contents.append(_section("规则原文"))
        contents.append(_node("ptrk-quote", rule.rule_text.strip()))
        if rule.source_url:
            contents.append(_muted(f"出处：{rule.source_url}",
                                   "text-caption mt-1 text-medium-emphasis"))

    return {
        "component": "VCard",
        "props": {"variant": "outlined", "class": "mb-3 rounded-lg"},
        "content": [{"component": "VCardText", "content": contents}],
    }


def _rule_detail_rows(rule: SiteRule) -> List[dict]:
    """把规则的各字段渲染成"标签 + 值"的紧凑行。"""
    items: List[tuple[str, str]] = []

    # H&R
    if rule.hr_mode is not None:
        text = rule.hr_mode.label
        details: List[str] = []
        if rule.hr_seed_hours is not None:
            details.append(f"保种 {rule.hr_seed_hours:g} 小时")
        if rule.hr_deadline_days is not None:
            details.append(f"{rule.hr_deadline_days:g} 天内完成")
        if rule.hr_ratio_escape is not None:
            details.append(f"分享率 {rule.hr_ratio_escape:g} 可豁免")
        if rule.hr_download_trigger is not None:
            details.append(f"下载达 {rule.hr_download_trigger:g}% 触发")
        if rule.hr_ban_threshold is not None:
            details.append(f"累计 {rule.hr_ban_threshold} 次封号")
        if details:
            text += "｜" + "，".join(details)
        items.append(("H&R", text))
    else:
        items.append(("H&R", "未查到 —— 需要你确认"))

    # 保种
    seeding: List[str] = []
    if rule.seed_min_hours is not None:
        seeding.append(f"最低 {rule.seed_min_hours:g} 小时")
    if rule.seed_min_ratio is not None:
        seeding.append(f"最低分享率 {rule.seed_min_ratio:g}")
    if seeding:
        items.append(("保种要求", "，".join(seeding)))

    # 签到
    if rule.checkin is not None:
        text = rule.checkin.label
        if rule.checkin_note:
            text += f"（{rule.checkin_note}）"
        items.append(("签到", text))
    else:
        items.append(("签到", "未查到"))

    # 登录
    login: List[str] = []
    if rule.login_ban_days is not None:
        login.append(f"{rule.login_ban_days} 天不登录封号")
    if rule.login_ban_days_sealed is not None:
        login.append(f"封存账号 {rule.login_ban_days_sealed} 天")
    if rule.login_policy is not None and rule.login_policy is not LoginPolicy.UNKNOWN:
        login.append(rule.login_policy.label)
    if login:
        items.append(("登录保号", "，".join(login)))
    else:
        items.append(("登录保号", "未查到 —— 需要你确认"))

    # 刷流与盒子
    if rule.brush_allowed is not None:
        items.append(("刷流", "允许" if rule.brush_allowed else "不允许"))
    if rule.box_allowed is not None:
        text = "允许" if rule.box_allowed else "不允许"
        if rule.box_note:
            text += f"（{rule.box_note}）"
        items.append(("盒子", text))
    elif rule.box_note:
        items.append(("盒子", rule.box_note))
    if rule.upload_limit_note:
        items.append(("上传限制", rule.upload_limit_note))

    # 其他红线
    if rule.multi_ip_note:
        items.append(("多 IP", rule.multi_ip_note))
    if rule.client_note:
        items.append(("客户端", rule.client_note))
    if rule.coalition_risk:
        items.append(("联盟连坐", "是 —— 本站违规可能波及其他联盟站"))
    if rule.special_note:
        items.append(("其他红线", rule.special_note))

    # 适用条件单独一行并高亮：用户很可能就是那个"不适用"的人
    if rule.applies_to_note:
        items.append(("适用条件", rule.applies_to_note))

    rows: List[dict] = []
    for label, value in items:
        cell_content: List[dict] = [{"component": "span", "text": value}]
        # 未查到的项用醒目色，避免用户以为是"没有要求"
        if value.startswith("未查到"):
            cell_content = [_chip("未查到", "warning"), {
                "component": "span",
                "props": {"class": "ms-2 text-caption text-medium-emphasis"},
                "text": "不代表站点没有此要求，只是本插件还没有这项资料",
            }]
        rows.append({
            "component": "tr",
            "content": [
                {"component": "td", "props": {"class": "text-start ptrk-kv__k"}, "text": label},
                {"component": "td", "props": {"class": "text-start"}, "content": cell_content},
            ],
        })

    return [_table(["项目", "要求"], rows)]


# ---------------------------------------------------------------------- 主页面


def _page(root: List[dict]) -> List[dict]:
    """
    把页面主体包成宿主可直接渲染的组件列表。

    **这是唯一的出口**：style 节点必须和根节点一起返回。少写 style 的后果是
    整页无样式——不报错，只是所有 .ptrk-* 规则都不生效，hero 退化成裸文字流。
    之前单站详情分支自己拼了一个 ``[_node(ROOT_CLASS, ...)]``，就漏掉了 style，
    主表页正常、详情页全裸，靠肉眼对比截图才发现。
    """
    return [{"component": "style", "text": _PAGE_CSS},
            _node(ROOT_CLASS, content=root)]


def _source_note() -> dict:
    """
    数据来源与「原文已核对」的释义，放在页面**最上方**。

    这段说明解释的是下面反复出现的那两个词。曾经放在页面最底部，结果是：
    用户先看到可信度条上的「0% 原文已核对」和表格里的「未核对」标签，自己
    形成了一个理解（多半是「插件觉得这规则不可信」），滚到底部才读到正确的
    释义（是「你还没亲自对照过站点原文」，与规则本身对不对无关）——第一印象
    已经形成，说明改变不了判断。

    **位置服从因果顺序：前提性说明必须排在它要解释的内容之前。** 排在后面
    等于先给结论再附免责声明。

    拆成两行而不是一整段长文本：单行超长时宿主对话框底部会把最后一行切掉
    （用户截图里「站点规...」就是被切掉的尾巴），拆行后每行都短，怎么折行
    都不会丢字。
    """
    return {
        "component": "VAlert",
        "props": {
            "type": "info", "variant": "tonal", "density": "compact",
        },
        "content": [
            _node("", "「原文已核对」表示你确认过这条规则与站点原文一致；"
                      "「未核对」是内置预置或他人分享的起点数据。"),
            _node("", "本插件不访问 PT 站点页面，规则数据不会自动更新——"
                      "站点规则变更需要你自己重新核对。"),
        ],
    }


def build_page(
    report: Optional[Report],
    ruleset_stats: Optional[Dict[str, Any]],
    views: Optional[List[SiteView]] = None,
    plugin_id: str = DEFAULT_PLUGIN_ID,
    errors: Optional[List[str]] = None,
    detail_domain: str = "",
) -> List[dict]:
    """
    构建详情页。

    :param report: 最近一次检查结果
    :param ruleset_stats: 规则库统计
    :param views: 站点视图
    :param plugin_id: 运行实例 ID
    :param errors: 采集过程中的错误
    :param detail_domain: 指定展示哪个站点的详情；空则展示总表
    :return: 页面组件列表
    """
    all_views = views or (report.views if report else [])
    stats = ruleset_stats or {}

    root: List[dict] = []

    # ---- 顶部：释义先行 ----
    #
    # 这段说明解释的是下面反复出现的「原文已核对 / 未核对」。它在最底部时，
    # 用户已经在可信度条和表格里见过这两个词并形成了自己的理解，读到释义
    # 也改不回来。前提排在结论之前，才可能起作用。
    root.append(_source_note())

    # ---- 顶部：数字条 + 可信度条 ----
    #
    # 原来这里是整张黄色告警卡，把所有说明摊开写，一屏看不到重点。
    # 现在先给数字与比例，说明收进折叠区：用户想深究才展开。
    root.append(_stats_row(stats, report))
    root.append(_trust_meter(stats, report))

    # ---- 采集错误 ----
    if errors:
        root.append({
            "component": "VAlert",
            "props": {
                "type": "warning", "variant": "tonal", "density": "compact",
                "text": "部分数据读取失败：" + "；".join(errors[:3]),
            },
        })

    root.append(_action_bar(plugin_id))

    # ---- 单站详情模式 ----
    #
    # 两个 return 必须走同一个出口 ``_page()``：之前这里直接
    # ``return [_node(ROOT_CLASS, ...)]``，漏掉了 style 节点，结果是详情页
    # 完全无样式——hero 退化成一行行裸文字，而主表页正常。这种"只有一个分支
    # 坏掉"的 bug 靠读代码很难发现，靠截图一眼就能看到。
    if detail_domain:
        target = next(
            (v for v in all_views if v.domain == detail_domain or v.display_name() == detail_domain),
            None,
        )
        if target is not None:
            root.append(_site_panel(target))
            # 必须包一层：VCardText 是 flex 列容器（align-items: stretch），
            # 直接放 VBtn 会被拉成整行宽的一条，看起来像分隔带而不是按钮。
            root.append(_node("ptrk-actions",
                              content=[_button("返回总表", "check", plugin_id,
                                               color="grey")]))
            return _page(root)
        root.append({
            "component": "VAlert",
            "props": {"type": "info", "variant": "tonal",
                      "text": f"没有找到站点「{detail_domain}」。"},
        })

    # ---- 待处理：按「要不要现在动手」分组折叠 ----
    if report is not None:
        if report.risks:
            root.append(_section("待处理", len(report.risks)))
            root.append(_expansion_panels(_risk_panels(report.risks)))
        else:
            # 无风险时不建空的分组：一组「0」既没有信息量，又让人以为页面没加载完
            root.append({
                "component": "VAlert",
                "props": {"type": "success", "variant": "tonal",
                          "text": "本次检查未发现需要处理的问题。"},
            })
    else:
        root.append({
            "component": "VAlert",
            "props": {
                "type": "info", "variant": "tonal",
                "text": "还没有检查过。点「立即检查」开始，或等定时任务自动运行。",
            },
        })

    # ---- 站点规则：按状态分组折叠 ----
    root.append(_section("站点规则", len(all_views)))
    site_panels = _site_panels(all_views)
    if site_panels:
        root.append(_expansion_panels(site_panels))
    else:
        root.append({
            "component": "VAlert",
            "props": {"type": "info", "variant": "tonal", "density": "compact",
                      "text": "规则库为空。先在 MoviePilot 添加站点，或点下方「录入规则」。"},
        })

    # ---- 数据来源说明已移到页面顶部 ----
    #
    # 它不是「补充材料」，而是读下面所有内容的**前提**：表格里每个
    # 「未核对」标签的含义都由它定义。放在最底部时，用户滚到那里
    # 已经形成了错误理解。见 _source_note()。

    return _page(root)


def build_dashboard(
    report: Optional[Report],
    ruleset_stats: Optional[Dict[str, Any]] = None,
) -> List[dict]:
    """
    仪表板卡片。

    仪表板上只放两类数字：**会封号的**（账号风险）和**不可靠的**（未核对规则）。
    其他指标放详情页——仪表板放太多数字，用户一个都不会看。

    仪表板不挂自定义样式：那段 CSS 会进主程序首页的 ``<head>``，
    而首页同时有十几个插件的卡片，样式越少越安全。这里只用 Vuetify 工具类。
    """
    stats = ruleset_stats or {}
    content: List[dict] = []

    if report is None:
        return [{
            "component": "div",
            "props": {"class": "text-caption text-medium-emphasis"},
            "text": "尚未检查。规则库 "
                    f"{stats.get('total', 0)} 条，"
                    f"{stats.get('by_confidence', {}).get('unverified', 0)} 条未核对。",
        }]

    action = sum(
        1 for r in report.risks
        if _RISK_GROUP_OF.get(r.kind.value, GROUP_DATA) == GROUP_ACTION
    )
    warning = report.warning_count()

    if action:
        color, headline = "error", f"{action} 项需立即处理"
    elif warning:
        color, headline = "warning", f"{warning} 项需留意"
    else:
        color, headline = "success", "无紧急问题"

    content.append({
        "component": "div",
        "props": {"class": f"text-h6 font-weight-bold text-{color} mb-1"},
        "text": headline,
    })

    total = stats.get("total", 0)
    verified = (stats.get("by_confidence") or {}).get("verified", 0)
    incomplete = stats.get("incomplete_count", 0)
    parts = [f"站点 {len(report.views)}", f"规则 {total} 条（已核对 {verified}）"]
    if incomplete:
        parts.append(f"缺信息 {incomplete}")
    # 明确说出"未核对"的数量：仪表板不能只显示好看的数字
    unverified = (stats.get("by_confidence") or {}).get("unverified", 0)
    if unverified:
        parts.append(f"未核对 {unverified}")
    content.append(_muted(" · ".join(parts)))

    for risk in [r for r in report.risks if r.level is not RiskLevel.INFO][:3]:
        content.append({
            "component": "div",
            "props": {"class": "text-caption mt-1 d-flex align-center"},
            "content": [
                _chip(risk.level.label, _LEVEL_COLORS.get(risk.level, "grey"),
                      **{"class": "me-1"}),
                {"component": "span", "text": risk.title},
            ],
        })
    return content
