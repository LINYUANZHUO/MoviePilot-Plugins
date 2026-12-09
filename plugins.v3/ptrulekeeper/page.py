"""
Vuetify JSON 页面：配置表单、规则详情页、仪表板。

## 宿主的页面渲染约束（都踩过）

1. ``get_form()`` 返回 ``[页面 JSON, 默认配置字典]``，字段用 ``props.model`` 绑定配置键。
2. 按钮事件是 ``"events": {"click": {...}}``，**不是** ``onClick``。宿主前端按
   ``api/method/params`` 直接发请求。
3. 条件显隐用 ``props.show``，值是针对配置模型的表达式字符串。
4. 表格用原生 ``VTable`` + ``thead/tbody/tr/td``；``VDataTable`` 需要额外的 headers
   绑定与插槽，宿主渲染器支持不稳。
5. 所有文本是纯字符串，不注入 HTML。

## 页面布局的核心意图

这个页面最容易做错的地方，是把规则当成"系统查询结果"平铺出来——用户会以为
"插件说了算"。所以布局上刻意做了三件事：

1. **每条规则旁必须显示来源与可信度**，未核对的用醒目色标出。
2. **顶部有"规则库健康度"卡片**，直接说清有多少条没核对、多少条缺信息。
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
# 页面内按钮调用插件 API 时的默认插件 ID（虚拟分身会覆盖）
DEFAULT_PLUGIN_ID = "PTRuleKeeper"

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


# ---------------------------------------------------------------------- 通用组件


def _col(content: List[dict], **props: Any) -> dict:
    """生成栅格列。"""
    return {"component": "VCol", "props": props or {"cols": 12}, "content": content}


def _row(*cols: dict) -> dict:
    """生成栅格行。"""
    return {"component": "VRow", "content": list(cols)}


def _section(title: str) -> dict:
    """
    区块小标题。

    原来只是一行灰字，视觉权重比它下面的折叠标题还低，看起来像说明文字
    而不是分组。加一条左侧竖线（4px 强调色）把"这是一个新区块"这件事
    说清楚，同时把上间距拉到 mt-6，和上一组明确断开。
    """
    return {
        "component": "div",
        "props": {"class": "d-flex align-center mt-6 mb-2"},
        "content": [
            {"component": "div",
             "props": {"class": "bg-primary rounded",
                       "style": "width:3px;height:16px;margin-right:8px;flex:none"},
             "text": ""},
            {"component": "div",
             "props": {"class": "text-subtitle-2 font-weight-bold"},
             "text": title},
        ],
    }


def _switch(model: str, label: str, hint: str = "", md: int = 6,
            show: Optional[str] = None) -> dict:
    """生成开关字段列。"""
    props: Dict[str, Any] = {"model": model, "label": label}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show:
        props["show"] = show
    return _col([{"component": "VSwitch", "props": props}], cols=12, md=md)


def _text(model: str, label: str, hint: str = "", md: int = 6,
          show: Optional[str] = None, **extra: Any) -> dict:
    """生成文本输入列。"""
    props: Dict[str, Any] = {"model": model, "label": label, **extra}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show:
        props["show"] = show
    return _col([{"component": "VTextField", "props": props}], cols=12, md=md)


def _number(model: str, label: str, hint: str = "", md: int = 6,
            show: Optional[str] = None, **extra: Any) -> dict:
    """生成数字输入列。"""
    props: Dict[str, Any] = {"model": model, "label": label, "type": "number", **extra}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show:
        props["show"] = show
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


def _stat(label: str, value: Any, color: str = "grey", hint: str = "",
          hero: bool = False) -> dict:
    """
    数字条里的一个格子。

    刻意不配图标。图标会抢走视觉权重，把注意力从"这个数字说明了什么"
    转移到"这个图标真好看"上。本页最重要的是「有几件事现在就得动手」，
    它必须比任何装饰都突出。

    ``hero=True`` 的格子用大一号字重与字号，并且**只有它一个**会被放大。
    六个数字一样大等于六个都不重要——这是原来那版的毛病：42 和 3 视觉权重
    相同，用户扫一眼不知道该看哪个。现在「需立即处理」是唯一的锚点，
    其余五个退成参考值。
    """
    if hero:
        content: List[dict] = [
            {"component": "div",
             "props": {"class": f"text-h4 font-weight-bold text-{color}",
                       "style": "line-height:1.1;letter-spacing:-0.02em"},
             "text": str(value)},
            {"component": "div",
             "props": {"class": "text-body-2 font-weight-medium mt-1"},
             "text": label},
        ]
        if hint:
            content.append({"component": "div",
                            "props": {"class": "text-caption text-medium-emphasis"},
                            "text": hint})
        return _col(content, cols=12, sm=6, md=3)

    content = [
        {"component": "div",
         "props": {"class": f"text-h6 font-weight-medium text-{color}",
                   "style": "line-height:1.2"},
         "text": str(value)},
        {"component": "div",
         "props": {"class": "text-caption text-medium-emphasis"},
         "text": label},
    ]
    if hint:
        content.append({"component": "div",
                        "props": {"class": "text-caption text-disabled"},
                        "text": hint})
    return _col(content, cols=6, sm=4, md=3)


def _stats_row(stats: Dict[str, Any], report: Optional[Report]) -> dict:
    """
    顶部数字条。

    替代原来那张占满屏幕宽度的黄色告警卡。原来那张卡把所有说明都摊开写，
    用户第一眼看不出"到底有几个站、几条要处理"。改成横排数字后，一屏之内
    就能判断整体状况，详细说明收进下面的折叠区。
    """
    total = stats.get("total", 0)
    by_conf = stats.get("by_confidence") or {}
    verified = by_conf.get("verified", 0)
    unverified = by_conf.get("unverified", 0) + by_conf.get("stale", 0)
    sites = len(report.views) if report else 0
    # views 既含 MoviePilot 里的站，也含"只在规则库里"的站。
    # 标签不能写成"MoviePilot 中的"，否则和 42 这个数对不上——
    # 用户会去 MP 里数，发现少几个。
    in_mp_count = sum(1 for v in (report.views if report else []) if v.in_mp)

    risk_total = len(report.risks) if report else 0
    action_count = 0
    if report:
        action_count = sum(
            1 for r in report.risks
            if _RISK_GROUP_OF.get(r.kind.value, GROUP_DATA) == GROUP_ACTION
        )

    # 与 _site_panels() 同口径：已配进 MP 但规则库里没有这个站
    no_rule_count = sum(1 for v in (report.views if report else []) if v.in_mp and v.rule is None)

    # 主锚点：这一格回答"我现在要不要动手"，字号与其他格拉开差距
    hero = _stat(
        "需立即处理", action_count,
        "error" if action_count else "success",
        "账号风险，点开看是哪些" if action_count else "没有需要马上处理的",
        hero=True,
    )
    cells = [
        _stat("站点", sites, "grey", f"MP 内 {in_mp_count} · 仅规则库 {sites - in_mp_count}"),
        _stat("待留意", max(risk_total - action_count, 0), "warning",
              "规则不完整 / 可选优化"),
        _stat("规则已核对", verified, "success", f"共 {total} 条"),
        _stat("规则未核对", unverified, "warning" if unverified else "success",
              "待对照原文确认"),
        # 「缺档案」不能从 ruleset_stats 取：那个函数只统计**规则库**，
        # 里面没有"站点有没有配进 MoviePilot"的信息，键名也不存在，
        # 直接 .get("without_rule", 0) 会永远读到 0，和下面分组里的
        # 「已配 MP 但无规则档案 32」当场矛盾。改从 report.views 现算，
        # 与 _site_panels() 用同一个口径，两处数字必然一致。
        _stat("缺档案站点", no_rule_count,
              "warning" if no_rule_count else "success",
              "已配 MP 但没规则" if no_rule_count else "全部有档案"),
    ]

    # 主锚点排第一、字号最大；其余五个数字跟在后面作为参考值。
    # 移动端（cols=12）会自然堆叠，主锚点仍在最上面。
    return {"component": "VRow",
            "props": {"class": "mb-3 align-end"},
            "content": [hero] + cells}


def _expansion_panels(panels: List[dict]) -> dict:
    """把若干折叠面板组装成组。"""
    return {"component": "VExpansionPanels",
            "props": {"multiple": True, "flat": True},
            "content": panels}


def _panel(title: str, count: int, color: str, body: List[dict]) -> dict:
    """
    单个折叠面板：标题带数量，点开才是明细。

    展开状态不通过 ``model-value`` 控制：宿主渲染器只透传静态 props，
    没有与之配套的 v-model 绑定，写了也不会生效（还会让人误以为能控制）。
    "默认展开"的意图因此体现在**排序**上——重要的组排在最前面，
    用户点开的第一组就是最该看的那一组。所有面板初始都是收起状态。
    """
    # 数量为 0 时不要显示"0"徽标：0 是个需要解读的数字，而空组本来就要靠
    # 文案说明（比如"没有账号风险"）。这里给一个对勾替代，扫一眼就知道没事。
    if count:
        badge = _chip(str(count), color, size="small")
    else:
        badge = _chip("✓", "success", size="small")

    return {
        "component": "VExpansionPanel",
        "content": [
            {
                "component": "VExpansionPanelTitle",
                "content": [{
                    "component": "div",
                    "props": {"class": "d-flex align-center flex-wrap ga-2 py-1"},
                    "content": [
                        badge,
                        # 标题用 body-1 + medium：比 caption 明确，又不抢
                        # 上面 section 标题（subtitle-2 bold）的层级
                        {"component": "span",
                         "props": {"class": "text-body-2 font-weight-medium"},
                         "text": title},
                    ],
                }],
            },
            {"component": "VExpansionPanelText", "content": body},
        ],
    }


# ---------------------------------------------------------------------- 配置表单


def build_form() -> List[dict]:
    """返回配置表单页面 JSON。"""
    return [{
        "component": "VForm",
        "content": [
            # ---- 运行 ----
            _row(
                _switch("enabled", "启用插件",
                        "关闭后不再定时检查，页面仍可手动查看", md=4),
                _switch("notify", "发送提醒通知",
                        "只在有需要处理的问题时才发送", md=4),
                _switch("only_when_risky", "仅在有风险时通知",
                        "关掉会每天收到一条「一切正常」", md=4,
                        show="!!model.notify"),
            ),
            _row(
                _text("cron", "检查周期（Cron）",
                      "默认每天早上 9 点。登录到期这类事情不需要更频繁",
                      md=4, placeholder="0 9 * * *"),
                _switch("notify_digest", "另发规则库摘要",
                        "定期告诉你规则库有多少条没核对、多少条缺信息", md=4),
                _text("digest_cron", "摘要周期（Cron）",
                      "默认每周一上午 10 点", md=4,
                      placeholder="0 10 * * 1", show="!!model.notify_digest"),
            ),
            _row(_col([{
                "component": "VAlert",
                "props": {
                    "type": "info",
                    "variant": "tonal",
                    "density": "compact",
                    "text": (
                        "本插件只读取 MoviePilot 已有的站点与账号数据，不会访问任何 PT 站点页面，"
                        "不签到、不刷流、不下种。规则数据来自内置预置与你的手动录入。"
                    ),
                },
            }], cols=12)),

            # ---- 规则库 ----
            _section("规则库"),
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
            _section("提醒哪些项目"),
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
        ],
    }]


# ---------------------------------------------------------------------- 按钮


def _button(label: str, path: str, plugin_id: str, color: str = "primary",
            params: Optional[Dict[str, Any]] = None, size: str = "small") -> dict:
    """
    生成调用插件 API 的按钮。

    :param label: 按钮文字
    :param path: API 路径（不含 plugin/{id}/ 前缀）
    :param plugin_id: 运行实例 ID
    :param color: 颜色
    :param params: 请求参数
    :param size: 尺寸
    """
    return {
        "component": "VBtn",
        "props": {"size": size, "class": "me-2", "color": color, "variant": "tonal"},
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

    摘要按钮下面附一行冷却说明。这不是装饰：冷却期内点按钮会返回
    「刚刚已发送过摘要，请 XX 秒后再试」，用户看到这句提示如果事先不知道
    有这个机制，很容易以为是按钮坏了或插件出故障。提前写清能省掉一轮排查。
    """
    return {
        "component": "div",
        "props": {"class": "my-3"},
        "content": [
            {
                "component": "div",
                "props": {"class": "d-flex flex-wrap align-center"},
                "content": [
                    _button("立即检查", "check", plugin_id),
                    _button("发送摘要", "digest", plugin_id, color="secondary"),
                    _button("导出规则库", "export", plugin_id, color="grey"),
                ],
            },
            _muted("摘要设有 90 秒冷却：连点或定时任务同时触发时只会发出一条，不会重复推送。"),
        ],
    }


# ---------------------------------------------------------------------- 表格


def _rule_table(views: List[SiteView], limit: int = MAX_ROWS) -> dict:
    """
    规则总表。

    每一行都带来源与可信度标签，这是页面最重要的信息——比具体的数字还重要，
    因为它决定用户该不该信这些数字。
    """
    rows: List[dict] = []
    for view in views[:limit]:
        rule = view.rule
        if rule is None:
            rows.append({
                "component": "tr",
                "content": [
                    {"component": "td", "content": [
                        {"component": "div", "props": {"class": "font-weight-medium"}, "text": view.display_name()},
                        _muted(view.domain),
                    ]},
                    {"component": "td", "props": {"class": "text-caption"}, "text": "—"},
                    {"component": "td", "props": {"class": "text-caption"}, "text": "—"},
                    {"component": "td", "props": {"class": "text-caption"}, "text": "—"},
                    {"component": "td", "content": [_chip("无规则档案", "grey")]},
                    {"component": "td", "content": [
                        _chip("待补充", "warning") if view.in_mp else _chip("未加入 MP", "grey"),
                    ]},
                ],
            })
            continue

        hr_cell = _hr_summary(rule)
        login_cell = _login_summary(rule)
        checkin_cell = rule.checkin.label if rule.checkin is not None else "未查到"

        rows.append({
            "component": "tr",
            "content": [
                {"component": "td", "content": [
                    {"component": "div", "props": {"class": "font-weight-medium"}, "text": view.display_name()},
                    _muted(view.domain),
                ]},
                {"component": "td", "props": {"class": "text-caption text-no-wrap"}, "text": hr_cell},
                {"component": "td", "props": {"class": "text-caption text-no-wrap"}, "text": login_cell},
                {"component": "td", "props": {"class": "text-caption text-no-wrap"}, "text": checkin_cell},
                {"component": "td", "content": [
                    _chip(rule.effective_confidence().label,
                          _CONFIDENCE_COLORS.get(rule.effective_confidence(), "grey")),
                    _chip(rule.source.label, _SOURCE_COLORS.get(rule.source, "grey"),
                          **{"class": "ms-1"}),
                ]},
                {"component": "td", "content": [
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

    return {
        "component": "VTable",
        "props": {"density": "compact", "hover": True},
        "content": [
            {
                "component": "thead",
                "content": [{
                    "component": "tr",
                    "content": [
                        {"component": "th", "text": "站点"},
                        {"component": "th", "text": "H&R"},
                        {"component": "th", "text": "不登录封号"},
                        {"component": "th", "text": "签到"},
                        {"component": "th", "text": "数据可信度"},
                        {"component": "th", "text": "MoviePilot"},
                    ],
                }],
            },
            {"component": "tbody", "content": rows},
        ],
    }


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


def _risk_table(risks: List[Risk]) -> dict:
    """风险列表。"""
    rows = [{
        "component": "tr",
        "content": [
            {
                "component": "td",
                "props": {"class": "text-no-wrap"},
                "content": [_chip(r.level.label, _LEVEL_COLORS.get(r.level, "grey"))],
            },
            {
                "component": "td",
                "content": [
                    {"component": "div", "props": {"class": "font-weight-medium"}, "text": r.title},
                    *[_muted(line) for line in (r.detail or "").splitlines() if line][:4],
                    *([{"component": "div",
                        "props": {"class": "text-caption text-primary mt-1"},
                        "text": f"→ {r.suggestion}"}] if r.suggestion else []),
                ],
            },
        ],
    } for r in risks[:MAX_ROWS]]

    if not rows:
        return {
            "component": "VAlert",
            "props": {"type": "success", "variant": "tonal", "class": "my-3",
                      "text": "本次检查未发现需要处理的问题。"},
        }

    return {
        "component": "VTable",
        "props": {"density": "compact", "hover": True},
        "content": [
            {
                "component": "thead",
                "content": [{
                    "component": "tr",
                    "content": [
                        {"component": "th", "text": "级别", "props": {"class": "text-no-wrap"}},
                        {"component": "th", "text": "问题"},
                    ],
                }],
            },
            {"component": "tbody", "content": rows},
        ],
    }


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

    每组的标题带数量，展开后才是明细。只有「账号风险」默认展开——如果这一组
    是空的，标题上会显示 0，用户一眼就知道没有紧急事项，不必展开任何东西。
    """
    grouped = _group_risks(risks)
    panels: List[dict] = []
    for key, title, hint, color in _RISK_GROUPS:
        items = grouped.get(key) or []
        if not items and key != GROUP_ACTION:
            # 空的次要分组直接不显示，避免页面被一堆「0」占满
            continue
        if items:
            body: List[dict] = [_muted(hint), _risk_table(items)]
            if len(items) > MAX_ROWS:
                body.append(_muted(f"只显示前 {MAX_ROWS} 条，共 {len(items)} 条。"))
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

    # 标题行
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
    contents.append({"component": "div", "props": {"class": "d-flex flex-wrap align-center mb-2"},
                     "content": header})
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
            suggestion = infer_confidence(rule)
            if suggestion is Confidence.VERIFIED:
                contents.append({
                    "component": "VAlert",
                    "props": {
                        "type": "info", "variant": "tonal", "density": "compact",
                        "class": "mt-3",
                        "text": "关键字段都已是你的录入值，可以核对站点原文后把这条标为「已核对」。",
                    },
                })

        contents.extend(_rule_detail_rows(rule))

    # 账号现状
    account: List[dict] = []
    if view.user_level:
        account.append(_muted(f"等级：{view.user_level}"))
    if view.ratio is not None or view.has_no_download:
        # 下载量为 0 显示 ∞，与站点页面一致；照搬 MP 存的 0.00 会误导用户
        account.append(_muted(f"分享率：{view.ratio_display()}"))
    if view.seeding is not None:
        account.append(_muted(f"做种数：{view.seeding:g}"))
    if view.last_active:
        account.append(_muted(f"数据采集于 {view.last_active}（这是采集时间，不是你的登录时间）"))
    if view.credential_error:
        account.append(_muted(f"凭据问题：{view.credential_error}"))
    if account:
        contents.append(_section("账号现状"))
        contents.extend(account)

    # 规则原文
    if rule is not None and rule.rule_text:
        contents.append(_section("规则原文"))
        contents.append({
            "component": "div",
            "props": {"class": "text-caption pa-2", "style": "white-space: pre-wrap; background: rgba(0,0,0,0.03); border-radius: 4px;"},
            "text": rule.rule_text.strip(),
        })
        if rule.source_url:
            contents.append(_muted(f"出处：{rule.source_url}", "text-caption mt-1 text-medium-emphasis"))

    return {
        "component": "VCard",
        "props": {"variant": "outlined", "class": "mb-3"},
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
                {
                    "component": "td",
                    "props": {"class": "text-caption text-no-wrap font-weight-medium",
                              "style": "width: 100px;"},
                    "text": label,
                },
                {"component": "td", "props": {"class": "text-caption"}, "content": cell_content},
            ],
        })

    return [{
        "component": "VTable",
        "props": {"density": "compact", "class": "mt-2"},
        "content": [{"component": "tbody", "content": rows}],
    }]


# ---------------------------------------------------------------------- 主页面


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
    blocks: List[dict] = []
    all_views = views or (report.views if report else [])
    stats = ruleset_stats or {}

    # ---- 顶部：数字条 + 可收起的说明 ----
    #
    # 原来这里是整张黄色告警卡，把所有说明摊开写，一屏看不到重点。
    # 现在先给数字，说明收进折叠区：用户想深究才展开。
    blocks.append(_stats_row(stats, report))
    blocks.append(_health_card(stats, report))

    # ---- 采集错误 ----
    if errors:
        blocks.append({
            "component": "VAlert",
            "props": {
                "type": "warning", "variant": "tonal", "density": "compact",
                "class": "my-3",
                "text": "部分数据读取失败：" + "；".join(errors[:3]),
            },
        })

    blocks.append(_action_bar(plugin_id))

    # ---- 单站详情模式 ----
    if detail_domain:
        target = next(
            (v for v in all_views if v.domain == detail_domain or v.display_name() == detail_domain),
            None,
        )
        if target is not None:
            blocks.append(_site_panel(target))
            blocks.append(_button("返回总表", "check", plugin_id, color="grey"))
            return blocks
        blocks.append({
            "component": "VAlert",
            "props": {"type": "info", "variant": "tonal",
                      "text": f"没有找到站点「{detail_domain}」。"},
        })

    # ---- 待处理：按「要不要现在动手」分组折叠 ----
    if report is not None:
        if report.risks:
            blocks.append(_section(f"待处理（{len(report.risks)}）"))
            blocks.append(_expansion_panels(_risk_panels(report.risks)))
        else:
            # 无风险时不建空的分组：一组「0」既没有信息量，又让人以为页面没加载完
            blocks.append({
                "component": "VAlert",
                "props": {"type": "success", "variant": "tonal", "class": "my-3",
                          "text": "本次检查未发现需要处理的问题。"},
            })
    else:
        blocks.append({
            "component": "VAlert",
            "props": {
                "type": "info", "variant": "tonal", "class": "my-3",
                "text": "还没有检查过。点「立即检查」开始，或等定时任务自动运行。",
            },
        })

    # ---- 站点规则：按状态分组折叠 ----
    site_panels = _site_panels(all_views)
    blocks.append(_section(f"站点规则（{len(all_views)}）"))
    if site_panels:
        blocks.append(_expansion_panels(site_panels))
    else:
        blocks.append({
            "component": "VAlert",
            "props": {"type": "info", "variant": "tonal", "density": "compact",
                      "text": "规则库为空。先在 MoviePilot 添加站点，或点下方「录入规则」。"},
        })

    # ---- 数据来源说明 ----
    blocks.append({
        "component": "VAlert",
        "props": {
            "type": "info", "variant": "tonal", "density": "compact", "class": "mt-4",
            "text": (
                "「已核对」表示你确认过这条规则与站点原文一致；「未核对」是内置预置或他人分享的起点数据。"
                "本插件不访问 PT 站点页面，规则数据不会自动更新——站点规则变更需要你自己重新核对。"
            ),
        },
    })
    return blocks


def _health_card(stats: Dict[str, Any], report: Optional[Report]) -> dict:
    """
    规则库健康度卡片。

    这个卡片的唯一目的是让用户看到"数据质量"，而不是"系统运行正常"。
    一个规则库有 80% 未核对时，页面绝不能给绿色对勾。
    """
    total = stats.get("total", 0)
    incomplete = stats.get("incomplete_count", 0)
    by_conf = stats.get("by_confidence") or {}
    unverified = by_conf.get("unverified", 0)
    stale = by_conf.get("stale", 0)
    verified = by_conf.get("verified", 0)

    # 可信比例决定颜色：一半以上已核对才算健康
    if total == 0:
        color, headline = "grey", "规则库为空"
    elif verified / total >= 0.6:
        color, headline = "success", "规则库覆盖较好"
    elif verified / total >= 0.3:
        color, headline = "warning", "规则库部分未核对"
    else:
        color, headline = "error", "规则的可靠性偏低"

    numbers: List[dict] = [
        _chip(f"共 {total} 条", "grey"),
        _chip(f"已核对 {verified}", "success"),
        _chip(f"未核对 {unverified}", "warning"),
    ]
    if stale:
        numbers.append(_chip(f"可能过时 {stale}", "error"))
    if incomplete:
        numbers.append(_chip(f"缺关键信息 {incomplete}", "warning"))

    detail: List[dict] = []
    if total and verified / total < 0.6:
        detail.append(_muted(
            "未核对的规则可能与你账号的适用条款不同。建议逐条对照站点规则页后标为「已核对」。"
        ))
    if report is not None:
        detail.append(_muted(f"上次检查：{report.generated_at}"))

    return {
        "component": "VExpansionPanels",
        "props": {"multiple": True, "flat": True, "class": "mb-3"},
        "content": [{
            "component": "VExpansionPanel",
            "content": [
                {
                    "component": "VExpansionPanelTitle",
                    "content": [{
                        "component": "div",
                        "props": {"class": "d-flex align-center flex-wrap ga-2"},
                        "content": [
                            {"component": "span",
                             "props": {"class": f"text-subtitle-2 font-weight-medium text-{color}"},
                             "text": headline},
                            *numbers,
                        ],
                    }],
                },
                {"component": "VExpansionPanelText", "content": detail or [_muted("没有更多说明。")]},
            ],
        }],
    }


def build_dashboard(
    report: Optional[Report],
    ruleset_stats: Optional[Dict[str, Any]] = None,
) -> List[dict]:
    """
    仪表板卡片。

    仪表板上只放两类数字：**会封号的**（严重风险）和**不可靠的**（未核对规则）。
    其他指标放详情页——仪表板放太多数字，用户一个都不会看。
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

    critical = report.critical_count()
    warning = report.warning_count()

    if critical:
        color, headline = "error", f"{critical} 项需立即处理"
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
            "props": {"class": "text-caption mt-1"},
            "content": [
                _chip(risk.level.label, _LEVEL_COLORS.get(risk.level, "grey"), **{"class": "me-1"}),
                {"component": "span", "text": risk.title},
            ],
        })
    return content
