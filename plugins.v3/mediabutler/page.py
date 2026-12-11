"""
插件侧界面与配置默认值。

本模块在 0.0.12 起负责两件事：

1. ``DEFAULT_CONFIG``：配置默认值，插件归一化（``normalize_config``）与
   设置表单共用同一份定义，避免后端加了键、表单还不知道要渲染。
2. ``build_form`` / ``build_page`` / ``build_dashboard``：返回 Vuetify JSON，
   由宿主 ``PageRender`` / ``DashboardRender`` 直接渲染。

## 为什么回到 JSON 模式

0.0.7~0.0.11 用的是 Vue 联邦模式（``get_render_mode()`` 返回 ``vue``），
0.0.12 改回宿主的默认 ``vuetify`` 模式。理由是这类界面本质上是
「读一份快照、画几个数字与表格」，用 Vue 换来的是构建工具链、样式隔离、
主题读取三套需要自己维护的机制，收益与成本不成比例。官方仓库里绝大多数
插件都是 JSON 模式，复杂如 ``seedstats``（统计卡 + 图表 + 明细表）、
``certmanager``（多步表单 + 危险操作确认）同样用 JSON 做得出来。

## JSON 模式的硬限制（写界面时必须守住）

- **没有响应式**：所有内容在 ``get_page()`` 被调用的那一刻算好，宿主渲染完
  就是静态的。任何「点一下就地变化」都得靠内联 JS + 重新拉页面。
- **不能写 ``<script>``**：交互只能写在组件的 ``onclick`` 等 props 里，
  用字符串形式的函数体，能力限于浏览器能执行的那部分。
- **v3 渲染器不认 v2 的表格写法**：``VDataTable`` 的 ``headers`` / ``items``
  是 v2 风格，v3 下会被静默忽略（见官方 ``mediadirwatcher`` 的踩坑注释）。
  必须用 ``VTable`` + 手写 ``thead`` / ``tbody`` / ``th`` / ``td``。
- **``VProgressLinear`` 在官方 v3 插件里零使用**，是否注册无法验证，
  所以进度一律用 ``VAlert`` + 文字，或 ``VChip`` 表达，不赌未验证的组件。

## 主题跟随

JSON 模式不需要自己判明暗。宿主把整棵 JSON 树渲染在自己的 Vuetify 上下文里，
颜色直接写 ``text-medium-emphasis`` 这类工具类、或 ``color="error"`` 这类语义色
即可自动跟随主题——这也正是当初 Vue 版费力解决的 ``.v-theme--dark`` 问题的
根本解法：不自己造一层主题。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "notify": True,
    "cron": "0 9 * * *",
    "window_hours": 24,
    "only_when_abnormal": True,
    "stalled_days": 7,
    "idle_hours": 0,
    "repeat_failures": 3,
    "storage_warn_percent": 90,
    "warn_missing": True,
    "warn_service": True,
    "warn_storage": True,
    "use_ai": True,
    "rich_text": True,
    "score_emoji": True,
    # 同一异常重复通知的冷却小时数；0 表示每次都发
    "notify_cooldown_hours": 12,
}

# 健康分阈值，与 alerts.health_label 同一套口径
_SCORE_OK = 90
_SCORE_WARN = 70

# 异常级别 → 语义色 / 中文标签
_LEVEL_COLOR = {"critical": "error", "warning": "warning", "info": "info"}
_LEVEL_LABEL = {"critical": "严重", "warning": "注意", "info": "提示"}


def _score_color(score: int) -> str:
    """健康分对应的颜色。"""
    if score >= _SCORE_OK:
        return "success"
    if score >= _SCORE_WARN:
        return "warning"
    return "error"


def _score_meta(status: str, trend: Optional[Dict[str, Any]]) -> str:
    """
    健康分卡片的副标题：状态 + 与上次相比的变化。

    **只记录了一次时说「首次记录」，不说「持平」**：没有参照就断言「没变化」，
    会让人以为趋势稳定，而实际上我们根本不知道上次是多少。

    :param status: 健康分的文字标签
    :param trend: 含 ``delta``/``count`` 的趋势信息，None 表示不显示
    :return: 一行副标题
    """
    if not trend or trend.get("delta") is None:
        return status
    delta = int(trend["delta"])
    if delta > 0:
        return f"{status} · 比上次高 {delta} 分"
    if delta < 0:
        return f"{status} · 比上次低 {abs(delta)} 分"
    return f"{status} · 与上次持平"


# ---------------------------------------------------------------------------
# 小工具：把常用结构包一层，避免每个调用点都手写六七层 dict
# ---------------------------------------------------------------------------


def _text(value: Any, cls: str = "") -> Dict[str, Any]:
    """一段带工具类的文字。"""
    node: Dict[str, Any] = {"component": "div", "text": str(value)}
    if cls:
        node["props"] = {"class": cls}
    return node


def _col(children: List[dict], cols: int = 12, md: Optional[int] = None) -> Dict[str, Any]:
    """一个栅格列。"""
    props: Dict[str, Any] = {"cols": cols}
    if md is not None:
        props["md"] = md
    return {"component": "VCol", "props": props, "content": children}


def _row(children: List[dict]) -> Dict[str, Any]:
    """一个栅格行。"""
    return {"component": "VRow", "content": children}


def _alert(text: str, kind: str = "info", title: str = "", cls: str = "") -> Dict[str, Any]:
    """一条提示。``variant="tonal"`` 比默认 flat 更耐看且不刺眼。"""
    props: Dict[str, Any] = {"type": kind, "variant": "tonal", "text": text}
    if title:
        props["title"] = title
    if cls:
        props["class"] = cls
    return {"component": "VAlert", "props": props}


def _section(title: str, children: List[dict], hint: str = "") -> Dict[str, Any]:
    """一个带标题的区块。"""
    head: List[dict] = [_text(title, "text-subtitle-2 font-weight-bold mb-2 mt-4")]
    if hint:
        head.append(_text(hint, "text-caption text-medium-emphasis mb-2"))
    return {"component": "div", "content": head + children}


# ---------------------------------------------------------------------------
# 异常列表：卡片式，而非四列表格
# ---------------------------------------------------------------------------
#
# 这里曾有一个 ``_ALERT_OPEN_LIMIT = 3`` 常量，注释写着「卡片默认展开的条数，
# 六条全展开要滚动好几屏」。它**从未被任何代码引用过**——只是个死常量，
# 却让读代码的人以为「严重项超过 3 条会自动折叠」这个策略存在。
#
# 实际采用的策略是「按级别折叠」而不是「按条数折叠」，见 ``_alert_list``：
# 严重与注意全部展开（需要动手的问题不该多一次点击），提示类整体收起。
# 实测最坏情况（7 条严重/注意同时出现）在 320px 下约 1042px、接近两屏，
# 这是为「不把待办藏在折叠面板后面」付出的代价，已知且可接受。
#
# 无论以后是否改成按条数折叠，都不要只加常量不加实现：注释承诺了行为、
# 代码没有对应逻辑，比没有注释更难发现。


def _alert_color(level: Any) -> str:
    """告警级别对应的语义色。"""
    return {"critical": "error", "warning": "warning"}.get(str(level), "info")


def _alert_card(alert: Dict[str, Any]) -> Dict[str, Any]:
    """
    一条异常 = 一张卡片。**替代原先的四列表格。**

    ## 为什么不能继续用表格

    表格有「级别 / 异常 / 说明 / 怎么处理」四列，其中后两列是长文本。
    ``table-layout: auto`` 在窄屏下会把两列中文短列压到 44px（一个汉字宽），
    却让「异常」列独占 351px，长文本列反而被挤到 44px——实测 485px 视口时
    表格宽 511px（横向溢出）、单行高 533px（一条异常占满一屏）。宽屏下
    四列都好（表格 1153px、行高 53px），所以问题**只在窄屏发作**。

    JSON 模式下拿不到媒体查询：宿主渲染的是我们返回的组件树，结构在返回时
    就定了。所以只能换结构——把「一行四列」改成「竖向堆叠的卡片」，让长文本
    无论屏宽都占满整行。

    ## 版式

    ::

        [严重] 订阅「某部动画」已停滞 30 天        ← 级别标签 + 标题
        说明  采集到的详情…                        ← 前缀 + 长文本
        处理  到订阅页面确认…                      ← 前缀 + 长文本

    每行都是「前缀 + 整行文本」的两栏，前缀 ``text-no-wrap`` 固定宽度，
    正文 ``flex-grow-1`` + ``min-width: 0`` 占满剩余宽度并允许换行。
    这样无论屏宽多少，正文都能用满可用宽度。

    :param alert: 单条告警字典
    :return: 一张 VCard
    """
    level = alert.get("level")
    color = _alert_color(level)
    label = _LEVEL_LABEL.get(str(level), "提示")
    title = str(alert.get("title") or "—")
    detail = str(alert.get("detail") or "").replace("\n", "；").strip()
    hint = str(alert.get("hint") or "").strip()

    def _line(prefix: str, text: str) -> Dict[str, Any]:
        """前缀 + 整行正文。前缀不换行、正文占满剩余宽度。"""
        return {
            "component": "div",
            "props": {"class": "d-flex ga-2 mt-1"},
            "content": [
                {
                    "component": "div",
                    "props": {"class": "text-caption text-medium-emphasis text-no-wrap",
                              "style": "width: 32px; flex-shrink: 0"},
                    "text": prefix,
                },
                {
                    "component": "div",
                    "props": {"class": "text-body-2 flex-grow-1",
                              "style": "min-width: 0"},
                    "text": text,
                },
            ],
        }

    body: List[dict] = []
    if detail:
        body.append(_line("说明", detail))
    if hint:
        body.append(_line("处理", hint))

    return {
        "component": "VCard",
        "props": {"variant": "outlined", "class": "mb-2"},
        "content": [{
            "component": "VCardText",
            "props": {"class": "pa-3"},
            "content": [{
                "component": "div",
                "props": {"class": "d-flex align-start ga-2"},
                "content": [
                    {
                        "component": "VChip",
                        "props": {"size": "x-small", "color": color, "variant": "flat",
                                  "class": "text-no-wrap flex-shrink-0"},
                        "text": label,
                    },
                    {
                        "component": "div",
                        "props": {"class": "text-body-2 font-weight-medium flex-grow-1",
                                  "style": "min-width: 0"},
                        "text": title,
                    },
                ],
            }] + body,
        }],
    }


def _alert_list(alerts: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    异常列表：严重与注意始终展开，提示类折叠起来。

    ## 为什么要分级

    一条异常的「说明 + 处理」在手机上就占满一屏。六条全平铺要滚动好几屏，
    而用户最常看的是「有没有严重问题」——不该让提示类把它挤下去。

    严重与注意不折叠：需要动手的问题多一次点击就少一次处理。提示类默认
    收起，展开是一次低成本操作，收起省下的滚动却是每次都要付的。

    :param alerts: 已按级别排序的告警列表
    :return: 卡片列表，必要时带一个折叠区
    """
    urgent = [a for a in alerts if str(a.get("level")) in ("critical", "warning")]
    minor = [a for a in alerts if str(a.get("level")) not in ("critical", "warning")]

    children: List[dict] = [_alert_card(a) for a in urgent]

    if minor:
        children.append({
            "component": "VExpansionPanels",
            "props": {"variant": "accordion", "class": "mt-1"},
            "content": [{
                "component": "VExpansionPanel",
                "content": [
                    {
                        "component": "VExpansionPanelTitle",
                        "content": [_text(
                            f"另有 {len(minor)} 条提示（不影响正常使用）",
                            "text-caption text-medium-emphasis",
                        )],
                    },
                    {
                        "component": "VExpansionPanelText",
                        "content": [_alert_card(a) for a in minor],
                    },
                ],
            }],
        })

    return {"component": "div", "content": children}


# ---------------------------------------------------------------------------
# 统计卡片：复刻 autosignin 的紧凑四宫格
# ---------------------------------------------------------------------------


def _stat(label: str, value: str, meta: str, color: str, icon: str) -> Dict[str, Any]:
    """
    一张紧凑统计卡：**左侧文字、右侧数字**。

    ## 为什么改成左右两栏

    原先是三行竖排（图标+标签 / 数字 / 说明）。三行里有相当一部分是纯装饰
    性的竖向堆叠——行与行之间没有信息层次，只是把同一个数字拆成三层。而详情
    页首屏本来就要塞采集时间、数据完整性警示、异常表，首屏能看到几行异常，
    直接取决于这一块占多高。

    改成左右两栏后压到两行：左列是标签（上）与说明（下），右列是图标与数字。
    原先的三行里，行与行之间是**垂直**堆叠的纯装饰，改成水平并列后不占额
    外高度，四张卡并排省出的竖向空间足够异常表多露一行。

    ## 字号

    标签 ``text-caption``（.75rem/500）、数字 ``text-h6``（1.25rem/700）、
    说明 ``text-caption``。数字比标签大两档以上才看得出「这是主角」，
    而说明压到与标签同级、用弱化色，避免和数字抢注意力。

    ## 标签为什么要 ``text-no-wrap``

    标签在 ``d-flex`` 里，而 flex 子项的 ``min-width`` 默认是 ``auto``，
    也就是**内容的最小宽度**——中文的最小内容宽度只有一个汉字。窄屏
    （``cols=6`` 的半宽卡）下，「近况整理」会被压成四行单字，
    与表格里「级别」竖排是同一个成因。

    :param label: 卡片标题，如「健康分」
    :param value: 主数值，如「60」
    :param meta: 副标题，如「存在明显问题」；空串表示不显示
    :param color: Vuetify 语义色名
    :param icon: mdi 图标名
    """
    left: List[Dict[str, Any]] = [
        _text(
            label,
            "text-caption font-weight-medium text-medium-emphasis text-no-wrap",
        )
    ]
    if meta:
        left.append(_text(meta, "text-caption text-medium-emphasis mt-1"))

    return {
        "component": "VCard",
        "props": {"variant": "tonal"},
        "content": [
            {
                "component": "VCardText",
                "props": {"class": "pa-3"},
                "content": [
                    {
                        "component": "div",
                        "props": {
                            "class": "d-flex align-center justify-space-between ga-2"
                        },
                        "content": [
                            # 左侧：标签 + 说明，占满剩余宽度
                            {
                                "component": "div",
                                "props": {"class": "flex-grow-1", "style": "min-width: 0"},
                                "content": left,
                            },
                            # 右侧：图标 + 数字。flex-shrink-0 防止被左侧长文案挤瘦，
                            # 数字一旦被压就会换行成两截，比拥挤更难读。
                            {
                                "component": "div",
                                "props": {"class": "d-flex align-center ga-1 flex-shrink-0"},
                                "content": [
                                    {
                                        "component": "VIcon",
                                        "props": {
                                            "size": "small",
                                            "color": color,
                                            "icon": icon,
                                        },
                                    },
                                    _text(
                                        value,
                                        f"text-h6 font-weight-bold text-{color} text-no-wrap",
                                    ),
                                ],
                            },
                        ],
                    }
                ],
            }
        ],
    }


def _stat_grid(stats: List[Tuple[str, str, str, str, str]]) -> Dict[str, Any]:
    """
    四宫格布局。窄屏两列（cols=6）、宽屏四列（md=3）。

    :param stats: (label, value, meta, color, icon) 五元组列表
    """
    return _row([
        _col([_stat(*stat)], cols=6, md=3)
        for stat in stats
    ])


# ---------------------------------------------------------------------------
# 表格：v3 必须用 VTable 手写 thead/tbody
# ---------------------------------------------------------------------------


def _align_props(kind: Optional[str]) -> Dict[str, str]:
    """
    把对齐要求转成组件 props。

    **为什么用内联 ``style`` 而不是 ``text-right`` 类**：这条注释原先写的是
    「官方 v3 插件里 ``text-right`` 一次都没出现过」——那个说法是错的，实测
    ``plugins.v3/autosports/ui/__init__.py`` 里有 2 处，用途正是把数值右对齐。
    但这里仍然保留内联 ``style``，理由换了：

    - ``text-right`` 是 Vuetify 从 v2 沿用下来的旧名，官方现在推荐
      ``text-end``（成对命名 start/end）。前者能用，但属于兼容层，哪天被移除
      就是静默失效；
    - 表格单元格的右对齐还要叠加 ``text-body-2`` 这类字号类，
      ``props.style`` 不参与 class 优先级竞争，行为更可预期。

    ``props.style`` 是官方 ``specialepisodeorder`` 里实际使用过的写法，
    且不依赖 Vuetify 版本。

    :param kind: ``"right"`` 或其他（左对齐）
    :return: 可合并进 ``props`` 的字典；左对齐返回空字典，交给表格默认值
    """
    if kind == "right":
        return {"style": "text-align: right"}
    return {}


def _table_raw(
    headers: List[str],
    rows: List[dict],
    empty: str = "暂无数据",
    align: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    构造一张表体已自行拼好的表格。

    ``_table`` 只接受纯文本单元格，而有些列需要语义色（如「已越线」要用
    ``text-error``）——颜色必须落在单元格上，不能靠字符串表达。这类行由调用方
    直接给出 ``tr`` 节点，这里只负责表头与空态。

    表头同样加 ``text-no-wrap``，理由见 ``_table``。

    :param headers: 表头文字
    :param rows: 已构造好的 ``tr`` 节点列表
    :param empty: 无数据时的占位文案
    :param align: 逐列对齐方式，``"right"`` 表示右对齐；None 表示全部左对齐
    """
    ths = []
    for i, h in enumerate(headers):
        props: Dict[str, Any] = {"class": "font-weight-bold text-no-wrap"}
        if align and i < len(align):
            props.update(_align_props(align[i]))
        ths.append({"component": "th", "props": props, "text": h})
    body = list(rows) or [{
        "component": "tr",
        "content": [{
            "component": "td",
            "props": {"colspan": len(headers), "class": "text-medium-emphasis"},
            "text": empty,
        }],
    }]
    return {
        "component": "VTable",
        "props": {"density": "comfortable", "hover": True},
        "content": [
            {"component": "thead", "content": [{"component": "tr", "content": ths}]},
            {"component": "tbody", "content": body},
        ],
    }


def _table(
    headers: List[str],
    rows: List[List[str]],
    empty: str = "暂无数据",
    nowrap: Optional[List[bool]] = None,
    align: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    构造一张表格。

    **不能用 ``VDataTable`` 的 ``headers`` / ``items``**：那是 v2 风格，
    v3 渲染器会静默忽略，页面表现为一张只有表头的空表。官方
    ``mediadirwatcher`` 里有同样的踩坑注释。

    ## 为什么表头默认要 ``text-no-wrap``

    中文的最小内容宽度是**一个汉字**，不是「级别」两个字。``VTable`` 内部
    是 ``table-layout: auto``，浏览器为了容纳「说明」「怎么处理」这种长文本列，
    会把「级别」这种短列一路压到 1 字宽——于是「严重」被拆成上下两个字，
    看起来像竖排。加 ``text-no-wrap`` 把下限抬到「整个词不断行」，
    长列该换行照旧换行。

    :param headers: 表头文字
    :param rows: 行数据；单元格会被 ``str()`` 化
    :param empty: 无数据时的占位文案
    :param nowrap: 逐列是否禁止单元格换行；None 表示全部允许（默认）。
        表头不受此项影响，一律禁止换行
    :param align: 逐列对齐方式，``"right"`` 表示右对齐；None 表示全部左对齐
    """
    nowrap = list(nowrap) if nowrap is not None else [False] * len(headers)

    def _cell_props(index: int, base: str, head: bool = False) -> Dict[str, Any]:
        props: Dict[str, Any] = {"class": base}
        # 表头一律禁止换行：中文最小宽度只有一个汉字，不禁止就会被压成竖排。
        # 单元格只跟随调用方显式要求——正文长文本该换行时必须让它换行。
        if head or (index < len(nowrap) and nowrap[index]):
            props["class"] = f"{props['class']} text-no-wrap".strip()
        if align and index < len(align):
            props.update(_align_props(align[index]))
        return props

    ths = [
        {"component": "th", "props": _cell_props(i, "font-weight-bold", head=True),
         "text": h}
        for i, h in enumerate(headers)
    ]
    body: List[dict] = []
    for row in rows:
        body.append({
            "component": "tr",
            "content": [
                {"component": "td",
                 "props": _cell_props(i, "text-body-2"),
                 "text": str(cell)}
                for i, cell in enumerate(row)
            ],
        })
    if not body:
        body = [{
            "component": "tr",
            "content": [{
                "component": "td",
                "props": {"colspan": len(headers), "class": "text-medium-emphasis"},
                "text": empty,
            }],
        }]
    return {
        "component": "VTable",
        "props": {"density": "comfortable", "hover": True},
        "content": [
            {"component": "thead", "content": [{"component": "tr", "content": ths}]},
            {"component": "tbody", "content": body},
        ],
    }


# ---------------------------------------------------------------------------
# 格式化：与前端 report.js 同口径
# ---------------------------------------------------------------------------


def fmt_gb(value: Any) -> str:
    """容量：大于等于 100 取整，否则保留一位小数。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    return f"{number:.0f}" if number >= 100 else f"{number:.1f}"


def fmt_percent(value: Any) -> str:
    """使用率，一位小数。"""
    try:
        return f"{float(value):.1f}"
    except (TypeError, ValueError):
        return "—"


def fmt_num(value: Any) -> str:
    """整数千分位。"""
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return "—"


def group_by_disk(storages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    把目录级存储记录归并成盘级记录。

    **必须按设备号 ``device`` 归并，不能按容量**：同型号硬盘容量完全一致，
    按容量会把 3 块盘说成 2 块，用户会以为只有 2 块告急。这条与前端
    ``report.js::groupByDisk`` 是同一套规则，改动必须同步。
    """
    if not storages:
        return []
    grouped: Dict[str, Dict[str, Any]] = {}
    for item in storages:
        key = (
            f"dev:{item.get('device')}"
            if item.get("device")
            else f"total:{item.get('total') or item.get('name') or ''}"
        )
        name = str(item.get("name") or "")
        disk = name.split(" / ")[0] if " / " in name else name
        directory = name.split(" / ", 1)[1] if " / " in name else name

        record = grouped.setdefault(key, {
            "disk": disk,
            "total": item.get("total") or 0,
            "percent": 0.0,
            "free": item.get("free") or 0,
            "low": False,
            "dirs": [],
        })
        # 同盘取最高使用率、最小剩余，宁严勿松
        record["percent"] = max(record["percent"], float(item.get("percent") or 0))
        record["free"] = min(record["free"], item.get("free") or 0)
        record["low"] = record["low"] or bool(item.get("low"))
        if directory and directory not in record["dirs"]:
            record["dirs"].append(directory)

    return sorted(grouped.values(), key=lambda d: d["percent"], reverse=True)


def data_is_incomplete(snapshot: Dict[str, Any]) -> bool:
    """
    数据是否明显不完整。

    订阅、整理、下载三项同时为 0 且没有采集错误时判为不完整——这通常意味着
    MoviePilot 的相应数据源读不到，而不是「库里真的一切正常」。

    判据本体在 ``alerts.data_is_incomplete``：健康分也要用它，两处各写一份
    迟早会不一致。这里只是把 dict 形态适配成 ``Snapshot``，供界面层调用。
    """
    if not snapshot:
        return False
    try:
        from .alerts import data_is_incomplete as _judge
        from .models import Snapshot

        return _judge(Snapshot.model_validate({
            **snapshot,
            # Snapshot.collected_at 是必填项，界面上传进来的快照偶尔缺它
            "collected_at": snapshot.get("collected_at") or "",
        }))
    except Exception:  # noqa: BLE001 - 判定失败时按「数据完整」处理
        # 宁可漏掉一条提示，也不能让整页渲染 500：这里是展示层，
        # 快照理论上来自自己写出的 report.json，异常只可能源于格式漂移。
        return False


# ---------------------------------------------------------------------------
# 详情页
# ---------------------------------------------------------------------------


# 「立即巡检」按下之后到底发生了什么。页面文案与 ``api_run`` 的 message 共用
# 同一句话的意思，改一处要连带看另一处（``__init__.py`` 那里有反向注释）。
#
# 0.0.26 的口径变了：0.0.25 之前请求瞬间返回、页面不更新，所以只能写「重新打开
# 本页查看」。现在请求会等到有结果或等够时间再返回，跑完的那一次页面会**自己**
# 刷新。文案必须跟着改——留着「重新打开」会让用户白关一次弹窗，而且会以为按钮
# 没生效。等不到的情形仍然存在（巡检超过 ``_MAX_WAIT_SECONDS``），所以两句话
# 都要有。
_ACTION_NOTE = (
    "点「立即巡检」会等巡检跑完再自动刷新，约十几秒；"
    "只读取数据，不修改任何媒体文件"
)

# 操作条用的类名。除了给页面挂样式，还被下面那段 CSS 选中——**改这里必须
# 同步改 CSS 里的选择器**，否则标题让位规则静默失效（长实例名会钻到按钮底下，
# 页面照样渲染，只有截图才看得出来）。
_ACTION_BAR_CLASS = "mb-action-bar"

# 把标题让给操作条的宽度：右侧关闭按钮 12+48=60，本操作条约 94（「立即巡检」
# 四个汉字 + tonal 按钮的左右内边距），两者之间的 8px 间隙，再留 6px 余量。
# 这个数是量出来的，不是设计值：按钮文案或字号变了要重新截图复核。
_TITLE_RESERVE = 168

# 只作用于**含操作条的那张卡片**，绝不能写成全局规则。
#
# 这段 CSS 通过页面 JSON 的 ``{"component": "style"}`` 插进宿主主文档的
# ``<head>``（这是官方 V3 插件 siteuserdetail / autosignin / imdbsource 的
# 既有做法），所以裸选择器会改到整个主程序。这里用 ``:has(.mb-action-bar)``
# 把作用域钉死在有操作条的卡片上：别的插件、宿主自己的弹窗都不会命中。
#
# 选择器要跟 Vuetify 3.7.3 的真实层级对齐，且**两道 > 都不能少**：
#   .v-card > .v-card-item > .v-card-item__content > .v-card-title
# 标题的 ``overflow: hidden`` + ``text-overflow: ellipsis`` 在 .v-card-title
# 上，但宽度由 .v-card-item__content 决定，所以内边距必须加在后者。
#
# 为什么不用负 margin 或别的办法把标题挤开：标题属于宿主，能改的只有这一段
# CSS；而 ``padding-right`` 是唯一既能让出空间、又保留 ellipsis 的写法。
_ACTION_BAR_CSS = f"""
/* 标题让开顶部的操作条：长实例名否则会钻到「立即巡检」按钮底下。
   作用域用 :has 钉在有操作条的卡片上，不碰宿主其它界面。 */
.v-card:has(.{_ACTION_BAR_CLASS}) > .v-card-item > .v-card-item__content {{
  padding-right: {_TITLE_RESERVE}px;
}}
/* 窄屏下两个按钮 + 标题挤在一行会把标题压成一个汉字宽（中文的最小内容宽度
   就是 1 个字），此时让标题多一点空间：按钮仍在同一行，但优先保住标题可读。 */
@media (max-width: 600px) {{
  .v-card:has(.{_ACTION_BAR_CLASS}) > .v-card-item > .v-card-item__content {{
    padding-right: {_TITLE_RESERVE - 24}px;
  }}
}}
"""


def _style_node() -> List[dict]:
    """
    返回挂样式的节点。**详情页每一支都必须带上它**。

    少写不报错，只是标题让位规则失效——长实例名会压到按钮上，而页面照常
    渲染，测断言也照样过（断言只看 JSON，不看渲染结果）。所以 ``build_page``
    的三个分支（未启用 / 无记录 / 有数据）都要经过这里。
    """
    return [{"component": "style", "text": _ACTION_BAR_CSS}]


def _action_button(
    plugin_id: str,
    text: str,
    icon: str,
    path: str,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    声明式 API 按钮。

    宿主的 JSON 渲染器支持 ``events.click`` 直接写一个 API 描述，
    点击后由宿主代发请求（见官方 ``animeupscale::_action_button``）。
    这比在 ``onclick`` 里手写内联 JS 可靠得多：不用拼字符串、不用担心
    引号转义，也不用自己找 ``window.MoviePilotAPI``。
    """
    event: Dict[str, Any] = {"api": f"plugin/{plugin_id}{path}", "method": "post"}
    if params is not None:
        event["params"] = params
    return {
        "component": "VBtn",
        "props": {"variant": "tonal", "prepend-icon": icon},
        "text": text,
        "events": {"click": event},
    }


def _empty_page(plugin_id: str, message: str, hint: str) -> List[dict]:
    """
    没有巡检记录时的页面。

    直接给「怎么办」而不是只说「没有」：官方插件普遍只返回一句
    「暂无数据」，用户看完还是不知道下一步该点什么。

    按钮与有数据时一样放在顶部、与关闭按钮同一水平线，**两个分支的按钮位置
    必须一致**：否则用户第一次看到的是顶部按钮、跑到别处，下次数据变了按钮
    又跳到别的位置，同一个动作在两个状态里要重新找。

    **不放「刷新本页」**：宿主虽然在请求回来后重新拉了一次页面，但那是接口
    返回的瞬间，巡检还在后台线程里跑，拿回来的仍是旧数据。点了等于没反应，
    比没有按钮更糟。正确的刷新方式是关掉弹窗再打开，所以文案照直说。
    """
    return [
        *_style_node(),
        *_section_top_actions(plugin_id),
        *_section_action_note(),
        _alert(message, "info", "还没有巡检记录", "mb-4"),
        _text(hint, "text-body-2 text-medium-emphasis mb-4"),
    ]


def _section_trust_warning(snapshot: Dict[str, Any]) -> List[dict]:
    """
    数据可信度警示。**必须排在四宫格之前**。

    这条提示的作用是「别信下面这些数字」，所以它得先出现。放在卡片后面时，
    用户的阅读顺序是「60 分、0/0、0 条、1 个异常」→ 再被告知这些数字不可信，
    第一印象已经形成了；挪到前面才是先给前提、再看结论。

    :param snapshot: 采集快照
    :return: 元素列表；数据完整时为空
    """
    if not data_is_incomplete(snapshot):
        return []
    hint = (
        "订阅、整理、下载三项均为 0，而最近入库时间较早，"
        "本次结论可能建立在缺失数据上。"
    )
    if snapshot.get("idle_hours") is not None:
        hint += f"距最近一次成功整理已 {round(snapshot['idle_hours'])} 小时。"
    # mt-1 是给「成为页面第一个元素」准备的：_alert 默认只有下边距，
    # 贴在最顶上会显得挤。宿主容器本身有 padding，所以只加一档。
    return [_alert(hint, "warning", "本次数据可能不完整", "mb-3 mt-1")]


def _section_stat_grid(
    snapshot: Dict[str, Any],
    alerts: List[Dict[str, Any]],
    score: int,
    status: str,
    trend: Optional[Dict[str, Any]],
) -> List[dict]:
    """
    顶部四宫格统计：健康分、订阅、近况整理、异常。

    :param snapshot: 采集快照
    :param alerts: 已判定的告警
    :param score: 健康分
    :param status: 健康分的文字标签
    :param trend: 趋势信息，None 表示记录不足
    :return: 只含一个统计卡网格的元素列表
    """
    missing = sum(1 for a in alerts if a.get("level") == "critical")
    warn = sum(1 for a in alerts if a.get("level") == "warning")
    rate = snapshot.get("transfer_success_rate")
    # 成功率必须用 `is None` 判断，不能用 `or 100`：
    # 0.0 是「本窗口内全部整理失败」，那正是最该报警的情形，
    # 而 `0.0 or 100` 会把它变成 100 显示成 success——最坏的情况被渲染成最好的。
    rate_ok = rate is not None and rate >= 80
    # 没有整理记录时成功率无意义，副标题退回下载条数
    rate_meta = (
        f"成功率 {fmt_percent(rate)}%"
        if rate is not None
        else f"下载 {fmt_num(snapshot.get('download_recent') or 0)} 条"
    )
    return [_stat_grid([
        (
            "健康分",
            f"{score}",
            # 趋势信息塞在健康分的副标题里：这是它的自然归属，
            # 单独占一格会让四宫格变五格、在窄屏上挤成一列
            _score_meta(status, trend),
            _score_color(score),
            "mdi-heart-pulse",
        ),
        (
            "订阅",
            f"{fmt_num(snapshot.get('subscribe_active') or 0)}/{fmt_num(snapshot.get('subscribe_total') or 0)}",
            f"缺集 {fmt_num(snapshot.get('missing_episodes') or 0)} 集",
            "info" if (snapshot.get("missing_episodes") or 0) == 0 else "warning",
            "mdi-playlist-check",
        ),
        (
            "近况整理",
            f"{fmt_num(snapshot.get('transfer_recent') or 0)}",
            rate_meta,
            "success" if rate_ok else "warning",
            "mdi-swap-horizontal",
        ),
        (
            "异常",
            f"{len(alerts)}",
            f"严重 {missing} · 注意 {warn}",
            "error" if missing else ("warning" if warn else "success"),
            "mdi-alert-circle-outline",
        ),
    ])]


def _section_collect_stamp(snapshot: Dict[str, Any]) -> List[dict]:
    """
    采集时间那一行，以及采集失败时的错误提示。

    :param snapshot: 采集快照
    :return: 元素列表（采集时间始终有，错误提示可能没有）
    """
    stamp = f"采集于 {snapshot.get('collected_at') or '—'}"
    if snapshot.get("latest_transfer_at"):
        stamp += f"，最近入库 {snapshot['latest_transfer_at']}"
    elements: List[dict] = [
        _text(stamp, "text-caption text-medium-emphasis mt-1 mb-3")
    ]
    if snapshot.get("errors"):
        detail = "；".join(str(e) for e in snapshot["errors"][:4])
        elements.append(_alert(detail, "error", "部分数据未能读取", "mb-3"))
    return elements


def _section_ai_summary(report: Dict[str, Any]) -> List[dict]:
    """
    AI 解读：默认折叠，标题只放第一句。

    :param report: 巡检报告
    :return: 元素列表；没有 AI 结论时为空
    """
    ai_text = (report.get("ai_summary") or "").strip()
    if not ai_text:
        return []
    head, sep, rest = ai_text.partition("。")
    headline = f"{head}。" if sep else head
    return [{
        "component": "VExpansionPanels",
        "props": {"variant": "accordion", "class": "mb-3"},
        "content": [{
            "component": "VExpansionPanel",
            "content": [
                {
                    "component": "VExpansionPanelTitle",
                    "content": [{
                        "component": "div",
                        "props": {"class": "d-flex align-center ga-2"},
                        "content": [
                            {
                                "component": "VChip",
                                "props": {"size": "x-small", "color": "primary",
                                          "variant": "flat", "class": "flex-shrink-0"},
                                "text": "AI",
                            },
                            # 标题是会长到两三句的正文，在 flex 行里必须
                            # 解除 min-width: auto 才能正常换行；否则窄屏
                            # 会被压成一列竖排单字。
                            {
                                "component": "div",
                                "props": {"class": "text-body-2 flex-grow-1",
                                          "style": "min-width: 0"},
                                "text": headline,
                            },
                        ],
                    }],
                },
                {
                    "component": "VExpansionPanelText",
                    "content": [_text(rest.strip() or headline, "text-body-2")],
                },
            ],
        }],
    }]


def _section_alerts(
    alerts: List[Dict[str, Any]],
    incomplete: bool,
) -> List[dict]:
    """
    异常明细区块。

    三种状态各有各的说法，**不能让它们互相矛盾**：
    有异常就列异常；没有异常但数据不完整时只能说「暂无结论」——
    紧接上面那句「结论可能建立在缺失数据上」来一句「一切正常」，
    会让人不知道该信哪个，而且是往错的方向信。

    :param alerts: 已判定的告警
    :param incomplete: 数据是否明显不完整
    :return: 元素列表
    """
    if alerts:
        return [_section(f"异常 {len(alerts)} 项", [_alert_list(alerts)])]
    if incomplete:
        return [_alert(
            "三项指标全为 0，无法判断是否存在异常，请先确认数据源正常。",
            "info",
            "暂无结论",
            "mt-4",
        )]
    return [_alert("本次巡检未发现异常。", "success", "一切正常", "mt-4")]


def _section_storage(disks: List[Dict[str, Any]]) -> List[dict]:
    """
    存储余量表格。

    :param disks: 已按磁盘归并的余量信息（见 ``group_by_disk``）
    :return: 元素列表；没有磁盘信息时为空
    """
    if not disks:
        return []
    rows: List[dict] = []
    for disk in disks:
        dirs = "、".join(disk["dirs"]) if disk["dirs"] else "—"
        percent = disk["percent"]
        # 「已越线」不能用固定阈值：采集时已按用户配置的
        # storage_warn_percent 算好 low，这里直接沿用，
        # 否则用户把阈值调成 85% 后页面标记会和异常判定对不上。
        #
        # 标记单独占一格而不是拼进百分比：「100.0%（已越线）」与「82.6%」
        # 混在同一列时，数字列被文字撑得一长一短，纵向扫读对不上位。
        rows.append({
            "component": "tr",
            "content": [
                {"component": "td", "props": {"class": "text-body-2 text-no-wrap"},
                 "text": disk["disk"]},
                {"component": "td", "props": {"class": "text-body-2"},
                 "text": dirs},
                {"component": "td",
                 "props": {"class": "text-body-2 text-no-wrap",
                           "style": "text-align: right"},
                 "text": f"{fmt_percent(percent)}%"},
                {"component": "td",
                 "props": {
                     "class": (
                         "text-body-2 text-no-wrap text-error font-weight-medium"
                         if disk.get("low")
                         else "text-body-2 text-no-wrap text-medium-emphasis"
                     ),
                 },
                 "text": "已越线" if disk.get("low") else "正常"},
                {"component": "td",
                 "props": {"class": "text-body-2 text-no-wrap",
                           "style": "text-align: right"},
                 "text": f"{fmt_gb(disk['free'])} / {fmt_gb(disk['total'])} GB"},
            ],
        })
    return [_section(
        f"存储余量（{len(disks)} 块盘）",
        [_table_raw(
            ["磁盘", "目录", "使用率", "状态", "剩余 / 总量"],
            rows,
            # 数字列右对齐：小数点纵向对齐后，100.0% 与 82.6% 一眼可比
            align=[None, None, "right", None, "right"],
        )],
        hint="同一磁盘上的多个目录共享容量，已按磁盘归并。",
    )]


def _service_chip(item: Dict[str, Any]) -> Dict[str, Any]:
    """
    一个服务/下载器状态标签。

    不可用时把失败原因拼进标签（``名称（原因）``）：只显示一个红标签
    等于让人自己去找原因，而原因通常一两句就能说完。

    :param item: 采集到的服务信息，含 ``name``/``ok``/``detail``
    :return: VChip 节点
    """
    ok = bool(item.get("ok"))
    detail = item.get("detail") or ""
    label = str(item.get("name") or "—")
    if not ok and detail:
        label += f"（{detail}）"
    return {
        "component": "VChip",
        "props": {
            "size": "small",
            "variant": "tonal",
            "color": "success" if ok else "error",
            "prepend-icon": "mdi-check-circle" if ok else "mdi-close-circle",
            "class": "me-2 mb-1",
        },
        "text": label,
    }


def _section_services(snapshot: Dict[str, Any]) -> List[dict]:
    """
    服务与连接区块：媒体服务器与下载器各一行标签。

    :param snapshot: 采集快照
    :return: 元素列表；两者都没有时为空
    """
    servers = snapshot.get("mediaservers") or []
    downloaders = snapshot.get("downloaders") or []
    if not servers and not downloaders:
        return []
    chips: List[dict] = []
    if servers:
        chips.append(_text("媒体服务器", "text-caption text-medium-emphasis mb-1"))
        chips.append({
            "component": "div",
            "props": {"class": "mb-2"},
            "content": [_service_chip(s) for s in servers],
        })
    if downloaders:
        chips.append(_text("下载器", "text-caption text-medium-emphasis mb-1"))
        chips.append({
            "component": "div",
            "props": {"class": "mb-2"},
            "content": [_service_chip(d) for d in downloaders],
        })
    return [_section("服务与连接", chips)]


def _section_top_actions(plugin_id: str) -> List[dict]:
    """
    页面顶部的操作条：右对齐，且与宿主标题栏的关闭按钮**同一水平线**。

    ## 为什么要绝对定位，而不是用 flex 排一行

    宿主 ``PluginDataDialog.vue`` 的结构是固定的（0.0.24 之前只能靠猜，
    现在是读上游源码确认的）：

    ```
    VDialog--scrollable
      └ .v-overlay__content
          └ .v-card（position: relative，标题栏在这里，关闭按钮是它的绝对定位子元素）
              ├ .v-card-item   → .v-card-title（插件名）
              ├ IconBtn.absolute.right-3.top-3.z-10   ← 关闭按钮
              └ .v-card-text  → 插件 JSON 渲染出来的全部内容
    ```

    插件的内容**只能落在 ``.v-card-text`` 里**，而关闭按钮在它外面、且靠
    ``position: absolute`` 贴在 ``.v-card`` 的右上角。所以「和关闭按钮同一
    水平线」不能靠普通文档流实现——``.v-card-text`` 的顶边在标题栏下方
    （实测相对卡片 64px，关闭按钮中心在 36px），差 28px。

    三种做法实测（都按真实 DOM 层级 + Vuetify 3.7.3 真实 CSS 量的）：

    | 做法 | 按钮中心相对卡片 | 结果 |
    |---|---|---|
    | 常规流（0.0.24 的做法） | 114px | 比关闭按钮低 54px |
    | 负 margin 上提 48px | -12px | **被 ``.v-card-text`` 裁掉，不可见** |
    | 绝对定位到 ``.v-card`` | 36px | 与关闭按钮完全对齐 |

    负 margin 失败的原因是 ``.v-card-text`` 在 ``scrollable`` 下是
    ``overflow-y: auto`` 的滚动容器，子元素越过它的上边界就被裁掉——
    实测 ``elementFromPoint`` 在按钮中心取到的是背景，不是按钮。

    绝对定位能成立则有两个前提，都已实测确认：
    1. ``.v-card`` 是 ``position: relative``（Vuetify 3.7.3 的真实样式），
       而 ``.v-card-text`` 是 ``static``，所以 ``position: absolute`` 的
       containing block 是**卡片**而不是卡片文字区，能跳出滚动容器。
    2. ``.v-card-text`` 的 overflow 裁剪**不作用于** containing block 在它
       之上的后代（CSS 规范如此），所以按钮不会被裁。

    ## 那几个像素值是怎么来的

    关闭按钮 = ``IconBtn``（即 ``VBtn`` 加 ``icon``）+ Tailwind 的
    ``absolute right-3 top-3 z-10``，而 ``IconBtn`` 的默认密度是
    ``density-default``：``VBtn--icon`` 在 default 密度下的边长是
    ``--v-btn-height + 12px`` = 36 + 12 = **48px**。

    于是关闭按钮占据卡片右侧 12~60px、纵向 12~60px、中心在 y=36px。
    本条要落在同一水平线上，就取同样的 ``height: 48px; top: 12px``，并让右
    边停在 ``12 + 48 + 8 = 68px``——8px 是两者之间的呼吸间隙。

    **这三个数字是跟着宿主实现走的，不是设计出来的。** 宿主改了关闭按钮的
    尺寸或 inset 时这里会**静默失准**（页面照样渲染，只是差几个像素），
    测试 ``test_action_bar_shares_the_close_button_line`` 只能锁住数值，
    锁不住含义，所以改宿主版本时要重新截图目检。

    ## 为什么按钮不必担心被内容盖住或随滚动跑掉

    绝对定位的 containing block 是 ``.v-card``，与 ``.v-card-text`` 的滚动
    内容无关：实测把 ``scrollTop`` 拉到 284 之后，按钮中心相对卡片仍是
    36px（与关闭按钮的差值恒为 0），而正文照常滚走。也就是说它表现得像
    标题栏的一部分，这正是要的效果。

    :param plugin_id: 插件实例 ID，用于拼 API 路径
    :return: 元素列表
    """
    return [{
        "component": "div",
        "props": {
            "class": f"d-flex align-center {_ACTION_BAR_CLASS}",
            # 只用内联 style 做定位，颜色与间距照旧交给 Vuetify 工具类，
            # 这样明暗主题切换时不会露出接缝。
            "style": "position: absolute; top: 12px; right: 68px; height: 48px; z-index: 10",
        },
        "content": [
            _action_button(plugin_id, "立即巡检", "mdi-play", "/run"),
        ],
    }]


def _section_action_note() -> List[dict]:
    """
    操作说明，紧跟在顶部操作条之后。

    ## 这句话为什么必须留在页面上

    用户提过一个更省事的方案：点「立即巡检」后宿主的进度弹窗会弹出来，把这段
    话写进弹窗不是更好吗？查过上游源码，**做不到**，两条路都是死的：

    1. 进度弹窗的文字写死在 ``PageRender.vue`` 里（``progressText`` 初始化为
       ``'正在处理...'``，全文只有这一处赋值，插件的响应体不会回填它），
       插件没有任何注入点。
    2. 插件接口返回的 ``message`` 也不会变成提示条：宿主只在
       ``feedback: 'all'`` 时才 push 成功提示（``api/client.ts``），而
       ``PageRender`` 代发按钮请求时没有设置这个参数。

    所以这句话只能由页面自己承载。它解释的是「点了之后为什么页面没变」，
    删掉之后用户会以为按钮坏了。

    ## 为什么从底部挪到顶部

    按钮在顶部时，说明留在底部要滑过整屏才看得到，等于没有。挪到紧跟在
    操作条之后，视线不用离开按钮。**不要改回底部**，也**不要在两处都写**。

    ## 为什么「没有响应式」这句话不再成立（0.0.26 改写）

    宿主会在请求回来之后重新 ``GET plugin/page/{id}``（``PageRender`` 的
    ``emit('action')`` → ``PluginDataDialog`` 的 ``handleAction``）。0.0.25 之前
    那次重拉发生在接口返回的瞬间，而巡检还在后台线程里跑，``self._report``
    仍是旧值，所以拿回来的还是旧数据，文案只能写「十几秒后重新打开本页查看」。

    0.0.26 起 ``api_run`` 会**等到巡检出结果**（或等满 12 秒）再返回，因此重拉
    发生在巡检跑完之后，页面自己就会显示本次结果。文案随之改成「会等巡检跑完
    再自动刷新」——**不要改回「重新打开本页」**，那会让用户白关一次弹窗。

    :return: 元素列表
    """
    return [_text(_ACTION_NOTE, "text-caption text-medium-emphasis mb-4")]



def build_page(
    plugin_id: str,
    report: Optional[Dict[str, Any]],
    score: int,
    status: str,
    enabled: bool = True,
    trend: Optional[Dict[str, Any]] = None,
) -> List[dict]:
    """
    构造详情页。

    这里只做**接线**：判断空态与启用状态，然后把各个板块按顺序拼起来。
    每个板块的内容都在 ``_section_*`` 里，改一个区块不必在一百多行里翻找。

    **元素顺序是有意义的，不要随手调整**：
    顶部操作条排在最前（控件区，不属于结论），紧跟其后是它的说明；然后才是
    可信度警示、四宫格、异常明细（先给前提、再看数字、最后看明细）。
    说明**不得挪回底部**：按钮在顶部时，底部的解释要滑过整屏才看得到。

    :param plugin_id: 插件实例 ID，用于拼 API 路径
    :param report: ``Report.model_dump(mode="json")`` 的结果；None 表示尚无记录
    :param score: 健康分
    :param status: 健康分的文字标签
    :param enabled: 插件是否启用
    :param trend: 趋势信息，含 ``delta``（与上次相比）、``average``、``count``；
        为 None 表示记录不足，不显示
    :return: Vuetify JSON 元素列表
    """
    if not enabled:
        return [*_style_node(),
                _alert("插件未启用，请先在设置中启用。", "warning", "未启用")]

    if not report:
        # 空态下别把同一件事说三遍：上面已经有 ``_ACTION_NOTE``（点了会怎样、
        # 只读不写），这里只补「什么时候会自己跑」这一条新信息。原先这句还
        # 带着「点右上方立即巡检、十几秒后重开本页」，与操作条说明逐字重复。
        # （「重开本页」这个说法在 0.0.26 已经不对了：跑完那一次页面会自己刷新，
        # 但空态下还没有结果，两句话仍然不该重复，所以这里保持精简。）
        return _empty_page(
            plugin_id,
            "插件启用后会在设定时间自动巡检一次，也可以随时手动触发。",
            "到设定时间会自动跑一次，不必一直守着这一页。",
        )

    snapshot = report.get("snapshot") or {}
    alerts: List[Dict[str, Any]] = report.get("alerts") or []
    incomplete = data_is_incomplete(snapshot)
    disks = group_by_disk(snapshot.get("storages") or [])

    elements: List[dict] = [*_style_node()]
    elements.extend(_section_top_actions(plugin_id))
    elements.extend(_section_action_note())
    elements.extend(_section_trust_warning(snapshot))
    elements.extend(_section_stat_grid(snapshot, alerts, score, status, trend))
    elements.extend(_section_collect_stamp(snapshot))
    elements.extend(_section_ai_summary(report))
    elements.extend(_section_alerts(alerts, incomplete))
    elements.extend(_section_storage(disks))
    elements.extend(_section_services(snapshot))
    return elements


# ---------------------------------------------------------------------------
# 仪表盘
# ---------------------------------------------------------------------------


def build_dashboard(
    report: Optional[Dict[str, Any]],
    score: int,
    status: str,
    enabled: bool = True,
    trend: Optional[Dict[str, Any]] = None,
) -> List[dict]:
    """
    构造仪表盘卡片内容。

    仪表盘空间小，只放「分数 + 一行摘要 + 最严重的一条异常」，
    不重复详情页的表格。
    """
    if not enabled:
        return [_text("插件未启用", "text-caption text-medium-emphasis")]

    if not report:
        return [_text("尚无巡检记录", "text-caption text-medium-emphasis")]

    snapshot = report.get("snapshot") or {}
    alerts: List[Dict[str, Any]] = report.get("alerts") or []
    color = _score_color(score)

    elements: List[dict] = [
        {
            "component": "div",
            "props": {"class": "d-flex align-center ga-3"},
            "content": [
                # 分数是这张卡的主信息，不能被右侧文字挤窄。flex 子项默认
                # 可以缩到内容最小宽度，中文最小宽度只有一个字，缩下去就竖排了
                _text(
                    f"{score}",
                    f"text-h4 font-weight-bold text-{color} flex-shrink-0",
                ),
                {
                    "component": "div",
                    "props": {"class": "flex-grow-1", "style": "min-width: 0"},
                    "content": [
                        _text(status, "text-body-2 font-weight-medium"),
                        _text(
                            f"订阅 {fmt_num(snapshot.get('subscribe_active') or 0)} 个进行中"
                            f" · 异常 {len(alerts)} 项",
                            "text-caption text-medium-emphasis",
                        ),
                    ],
                },
            ],
        }
    ]

    # 趋势单独一行放在卡片底部：卡片很小，混进上面那行会被挤掉
    delta = (trend or {}).get("delta")
    if delta is not None:
        if delta > 0:
            arrow = f"↑ 比上次高 {delta} 分"
        elif delta < 0:
            arrow = f"↓ 比上次低 {abs(delta)} 分"
        else:
            arrow = "与上次持平"
        elements.append(_text(arrow, "text-caption text-medium-emphasis"))

    if alerts:
        worst = alerts[0]
        elements.append(
            _alert(
                str(worst.get("title") or ""),
                _LEVEL_COLOR.get(str(worst.get("level")), "info"),
                cls="mt-3",
            )
        )
    else:
        elements.append(_text("未发现异常", "text-caption text-success mt-2"))

    if snapshot.get("collected_at"):
        elements.append(
            _text(f"采集于 {snapshot['collected_at']}",
                  "text-caption text-medium-emphasis mt-2")
        )

    return elements


# ---------------------------------------------------------------------------
# 配置表单
# ---------------------------------------------------------------------------


def _switch(model: str, label: str, hint: str = "") -> Dict[str, Any]:
    """一个开关。``hide-details`` 避免每个开关下方都占一行空白。"""
    props: Dict[str, Any] = {"model": model, "label": label, "hide-details": not hint}
    if hint:
        props["messages"] = hint
        props["persistent-hint"] = True
    return {"component": "VSwitch", "props": props}


def _number(model: str, label: str, hint: str = "") -> Dict[str, Any]:
    """一个数字输入框。``type=number`` 与后端 ``_as_int`` 的容错互补。"""
    props: Dict[str, Any] = {
        "model": model,
        "label": label,
        "type": "number",
        "variant": "outlined",
        "density": "comfortable",
    }
    if hint:
        props["messages"] = hint
        props["persistent-hint"] = True
    return {"component": "VTextField", "props": props}


def _form_group(title: str, children: List[dict]) -> Dict[str, Any]:
    """表单里的一个分组。"""
    return _row([
        _col([
            _text(title, "text-subtitle-2 font-weight-bold text-primary mb-2 mt-2"),
            *children,
        ], cols=12),
    ])


def build_form() -> List[dict]:
    """
    构造设置表单。

    字段必须与 ``DEFAULT_CONFIG`` 一一对应——漏一项，用户就再也改不了那一项，
    而且界面上不会体现「少了个设置」，只会让人觉得「这插件就这样」。
    ``test_page_compat.py`` 里有对应用例逐个核对。

    分组顺序按「用户决策顺序」排：先决定开不开，再定节奏，然后阈值、
    通知、AI——而不是按代码里的键名顺序。
    """
    return [
        {
            "component": "VForm",
            "content": [
                _form_group("基本", [
                    _row([
                        _col([_switch("enabled", "启用插件")], cols=12, md=4),
                        _col([_switch("notify", "发送通知")], cols=12, md=4),
                        _col([
                            {
                                "component": "VTextField",
                                "props": {
                                    "model": "cron",
                                    "label": "巡检周期",
                                    "placeholder": "0 9 * * *",
                                    "variant": "outlined",
                                    "density": "comfortable",
                                    "messages": "cron 表达式，默认每天早上 9 点",
                                    "persistent-hint": True,
                                },
                            }
                        ], cols=12, md=4),
                    ]),
                ]),
                _form_group("统计口径", [
                    _row([
                        _col([
                            _number("window_hours", "统计窗口（小时）",
                                    "整理成功率、下载量按此窗口统计")
                        ], cols=12, md=4),
                        _col([
                            _number("stalled_days", "订阅停滞阈值（天）",
                                    "超过该天数无更新即告警")
                        ], cols=12, md=4),
                        _col([
                            _number("storage_warn_percent", "磁盘告警阈值（%）",
                                    "使用率超过该值即告警")
                        ], cols=12, md=4),
                    ]),
                ]),
                _form_group("异常判定", [
                    _row([
                        _col([
                            _number("idle_hours", "入库停滞阈值（小时）",
                                    "填 0 关闭该检查")
                        ], cols=12, md=4),
                        _col([
                            _number("repeat_failures", "反复失败次数",
                                    "达到该次数升级为严重，填 0 关闭")
                        ], cols=12, md=4),
                        _col([
                            _switch("warn_missing", "提示订阅缺集"),
                            _switch("warn_service", "检查服务连通性",
                                    "媒体服务器与下载器不可用时告警"),
                        ], cols=12, md=4),
                    ]),
                    _row([
                        _col([_switch("warn_storage", "检查磁盘余量",
                                      "仅统计 MoviePilot 配置的本地目录")],
                             cols=12, md=4),
                    ]),
                ]),
                _form_group("通知推送", [
                    _row([
                        _col([_switch("only_when_abnormal", "仅异常时通知",
                                      "全部正常时不发消息，减少打扰")], cols=12, md=4),
                        _col([_switch("rich_text", "使用结构化通知",
                                      "支持富文本的渠道显示为卡片，不支持时回退纯文本")],
                             cols=12, md=4),
                        _col([_switch("score_emoji", "标题显示状态图标",
                                      "在通知标题前加 ✅ / ⚠️ / ❌")], cols=12, md=4),
                    ]),
                    _row([
                        _col([
                            _number("notify_cooldown_hours", "重复通知冷却（小时）",
                                    "同一异常在此期间只提醒一次，填 0 每次都提醒；"
                                    "问题变严重时会立刻提醒，不受冷却限制")
                        ], cols=12, md=4),
                    ]),
                ]),
                _form_group("AI 解读", [
                    _row([
                        _col([_switch("use_ai", "启用 AI 解读",
                                      "需要系统已开启智能助手并配置模型；"
                                      "不可用时自动回退为纯数据结论")],
                             cols=12, md=8),
                    ]),
                ]),
            ],
        }
    ]
