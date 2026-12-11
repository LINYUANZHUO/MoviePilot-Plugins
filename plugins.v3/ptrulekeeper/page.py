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

from typing import Any, Dict, List, Optional, Tuple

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
# CSS 本体在 styles.py；这里转出为 _PAGE_CSS，``page._PAGE_CSS``
# 这个访问路径保持可用（测试按这个名字读样式）。
from .styles import PAGE_CSS as _PAGE_CSS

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

# ---- 站点清单分组：按「这个站在 MP 里有没有、规则库里有没有」分 ----
#
# 顺序即优先级，不是按字母或数量排。「配了 MP 但没规则」排第一：它正在用，
# 但插件不知道它的规矩——风险未知比规则不完整更麻烦。
_SITE_GROUPS = [
    ("已配 MP 但无规则档案", "warning",
     "这些站正在用，但插件不知道它们的规矩——风险未知比规则不完整更麻烦"),
    ("已配 MP 且有规则", "success", "资料齐全，按规则校核即可"),
    ("有规则但未加入 MP", "grey", "资料在库里，MoviePilot 里没配这个站"),
]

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
    # 粘贴导入的暂存字段。导入成功后会被清空（写回配置），
    # 所以默认值必须是空字符串，否则每次加载都会试着导一遍。
    "import_rules": "",
}


# 粘进粘贴框就能用的规则模板。
#
# 为什么要有模板：粘贴框的 placeholder 只能显示前两行，而 ``SiteRule`` 有二十多个
# 字段，用户根本不知道能填什么、哪些是枚举、枚举有哪几个值。结果是要么不敢填，
# 要么填了非法值（``"hr_mode": "yes"``）被 pydantic 挡掉而看不懂报错。
#
# 为什么写在配置页说明里而不是页面上的按钮：配置页发不出请求（见下面
# ``build_form`` 里「录入规则」分区的注释），没法做「插入模板」这种动作。
# 唯一能让用户拿到模板的通道是**他手边就能复制的一段文本**。
#
# 原则：模板里的每一项都带注释说明「填什么、可不填」，且**只用合法枚举值**。
# 一个照抄就会报错的模板，比没有模板更糟。
RULE_TEMPLATE = """{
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
}"""

# 每个字段能填什么。
#
# 这不是文档，是**校验依据**——模板里的值必须与这里一致，否则照抄模板反而报错。
# 测试 ``test_rule_template_matches_schema`` 会把它与 ``SiteRule`` 的字段和枚举
# 逐个比对，任何一边改了而另一边没跟上都会失败。
RULE_TEMPLATE_HINT = (
    "hr_mode 填 full（全站）/ partial（部分种子）/ none（无）；"
    "checkin 填 scriptable（可脚本签到）/ manual（仅手动）/ none；"
    "login_policy 填 any_visit（任意访问即算活跃）/ auto_not_count（只认手动登录）/ "
    "none / unknown。布尔项填 true / false。不知道的一律不填或填 null，"
    "留空比猜一个数字安全。"
)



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


def _metric_pair(label: str, value: str) -> dict:
    """
    「标签 + 值」一对，做成一个行内块。

    详情页账号区从三项扩到七项之后，原来那种「一段空格分隔的文字」
    （``等级 Power User 分享率 2.34 做种 102 …``）就彻底读不了了：
    标签和数值同样大小、同样颜色，一眼扫过去是一串词，用户没法快速
    定位自己想看的那一项。成对包成一个块之后，每块里只有**一个**数字
    要看，标签退成小号灰字只做说明。

    包成一个 span 而不是直接拼字符串，是为了让每对能整体换行——拼成
    一个长字符串的话，换行会落在「标签」和「值」中间，出现「上传
    49.8 TB」被拆成两行的读法错误。

    :param label: 字段名，如「上传」
    :param value: 已格式化好的显示值，如 ``49.82T``
    """
    return _span(cls="ptrk-account__item", content=[
        _span(label, cls="ptrk-account__k"),
        _b(value),
    ])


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


# ---------------------------------------------------------------------- 容量显示
#
# 为什么不复用 ``alerts._fmt_size``
#
# 两者服务不同场景，硬统一会有一边不合适：
#
# - ``alerts._fmt_size`` 写的是通知正文（``当前上传 49.8 TB``），**带空格、带 B**，
#   因为它在句子里，`49.8TB` 挤在中文里会黏连。
# - 页面上的数字是**表格列**，几十行竖排对齐。这时 `TB` 比 `TB` 多余，
#   而固定两位小数能让小数点对齐、数量级一眼可比（截图里的 `49.82T` / `163.41G`）。
#
# 两处格式不同不是不一致，是各为其用。但**量级必须相同**——都用 1024 进制，
# 否则「49T」在页面、通知里指的不是同一个数。


_SIZE_UNITS = (
    ("T", 1024 ** 4),
    ("G", 1024 ** 3),
    ("M", 1024 ** 2),
    ("K", 1024),
)


def _size_compact(size: Optional[float], digits: int = 2) -> str:
    """
    把字节数压成表格里能对齐的短格式：``49.82T`` / ``163.41G`` / ``0``。

    :param size: 字节数；None 或非法值返回 ``"—"``（缺数据不能显示成 0）
    :param digits: 小数位
    """
    if size is None:
        return "—"
    try:
        value = float(size)
    except (TypeError, ValueError):
        return "—"
    if value <= 0:
        return "0"
    for unit, base in _SIZE_UNITS:
        if value >= base:
            return f"{value / base:.{digits}f}{unit}"
    return f"{value:.0f}B"


def _bonus_compact(bonus: Optional[float]) -> str:
    """
    魔力值格式化成带千分位的整数。

    魔力值没有单位换算（各站定义不同，有的叫魔力有的叫积分），
    所以只加千分位让人能读位数，不做任何折算——折算会造出一个
    站点之间不可比的数字。
    """
    if bonus is None:
        return "—"
    try:
        return f"{float(bonus):,.0f}"
    except (TypeError, ValueError):
        return "—"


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

    # 与 _site_groups() 同口径：已配进 MP 但规则库里没有这个站
    no_rule_count = sum(1 for v in views if v.in_mp and v.rule is None)
    total_rules = stats.get("total", 0)

    risky = action_count > 0
    anchor_content = [
        _node("ptrk-anchor__label", content=[
            _node(_dot_class("bad" if risky else "ok")),
            _span("需立即处理"),
        ]),
        _node("ptrk-anchor__value", str(action_count)),
        # 这里原本写「账号风险，点开下面「账号风险」看是哪些站点」——
        # label 已经说了「需立即处理」，引号里又重复一次同样的分类名，
        # 拼起来读是「账号风险，…「账号风险」…」。而且 0.0.22 起待处理区
        # 顶部有三格总览，用户一眼就能看到分了几类、各几条。
        # 所以这句只留「往下看」这一个动作指引。
        _node("ptrk-anchor__hint",
              "需要现在动手，下面按紧急程度列出来了"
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
        _metric("规则库", total_rules, "含未核对与过期" if total_rules else "还没有任何规则"),
    ]

    return _node(
        "ptrk-hero",
        content=[
            _node("ptrk-anchor" + ("" if risky else " ptrk-anchor--clear"),
                  content=anchor_content),
            _node("ptrk-hero__right", content=[
                _node("ptrk-metrics", content=metrics),
                _trust_strip(stats),
            ]),
        ],
    )


def _hero_note() -> dict:
    """顶部那句释义。单独成函数是为了让 build_page 里能一眼看出它的位置。"""
    return _node("ptrk-hero-note", _source_note())


# ---------------------------------------------------------------------- 账号存量汇总


def account_totals(views: List[SiteView]) -> Dict[str, Any]:
    """
    汇总所有站点的账号数据。**只统计真正有数据的站点。**

    ## 为什么「没有数据的站」不能按 0 计入

    一个刚加进 MoviePilot、还没跑过采集的站，``upload`` 是 ``None``。如果把它
    当 0 累加，页面会显示「总上传量 148T」而实际覆盖了 12 个站而不是 19 个——
    用户会拿这个数字和站点上看到的比对，然后发现对不上，进而怀疑整个插件。

    所以这里返回的每个总量都附带 ``count``：**参与统计的站点数**。
    页面上要把它写出来（「12 个站有数据」），否则数字看着精确、口径却是谜。

    ## 为什么缺失值跳过而不是中断

    只统计这一项有值的站点，各项的 ``count`` 可以不同——某站可能采集到了上传量
    但宿主没给做种数。逐项独立计数，比「取交集」更贴近事实：上传量确实能加，
    做种数确实缺一个。页面上各自标出站点数，比强行统一口径诚实。

    :param views: 站点视图列表
    :return: ``{"upload": {"value": 字节, "count": n}, "download": {...},
              "seeding": {"value": 个, "count": n}, "seeding_size": {...},
              "bonus": {...}, "in_mp": 已配 MP 站数}``
    """
    totals: Dict[str, Any] = {
        key: {"value": 0.0, "count": 0}
        for key in ("upload", "download", "seeding", "seeding_size", "bonus")
    }
    in_mp = 0
    for view in views:
        if view.in_mp:
            in_mp += 1
        for key in totals:
            raw = getattr(view, key, None)
            if raw is None:
                continue
            try:
                value = float(raw)
            except (TypeError, ValueError):
                continue
            # 负值不可能出现，真出现说明采集有问题，不要把它加进总量
            if value < 0:
                continue
            totals[key]["value"] += value
            totals[key]["count"] += 1
    totals["in_mp"] = in_mp
    return totals


def _account_overview(views: List[SiteView]) -> Optional[dict]:
    """
    账号存量四格：总上传 / 总下载 / 总做种数 / 总做种体积。

    ## 为什么单独立一块，不并进顶部那四格

    顶部四格讲的是**规则库健康度**（站点数、待留意、缺档案、规则条数），
    这一块讲的是**账号存量**（我把多少数据搬了多少）。两类数字性质不同，
    混在同一排里，用户会以为「总上传量」也是某种健康指标。

    ## 一格都没有数据时整块不出

    四格里全是「—」只是把「插件没采到数据」这件事排成四个方块，
    用户还得自己推出结论。这时什么都不显示，比显示四个破折号干净。
    有任何一个数据项存在，就把四格都画出来（缺的那格显示「—」）——
    这样「上传有了但做种数没有」能被看见，而不是被藏成一个不存在的问题。

    ## 为什么写「N 个站」而不是「全部站点」

    见 :func:`account_totals` 的说明：分母不同会让用户拿去和站点页面比对，
    对不上就怀疑插件。宁可数字旁边多个括号。
    """
    totals = account_totals(views)
    if not any(totals[key]["count"] for key in
               ("upload", "download", "seeding", "seeding_size")):
        return None

    def _cell_value(key: str, formatter) -> str:
        """
        没有站参与统计的项显示「—」，**不是 0**。

        ``totals[key]["value"]`` 在没人参与时是初始值 ``0.0``，直接格式化就成了
        「0」——用户读到的是「统计过了，总量是零」，而事实是「一个站都没采到」。
        两句话指向的下一步动作相反：一个去查为什么是零，一个去查为什么没采到。
        写测试时才看出来（``assert '—' == '0'`` 直接失败），读代码逐项检查
        每一处都"对"：``_size_compact`` 对 0 确实该返回 0，错的是把「没有」
        喂成了「零」。
        """
        if not totals[key]["count"]:
            return "—"
        return formatter(totals[key]["value"])

    # 四格用四个不同颜色的左侧竖线。全是同一色时，「上传」和「做种数」
    # 在视觉上没有任何区分，用户要逐格读标题才知道哪个是哪个。
    # 颜色只作为辅助识别，文字仍然是唯一准确的信息来源（不靠颜色区分语义）。
    cells = [
        ("上传", _cell_value("upload", _size_compact),
         _count_note(totals["upload"]["count"]), "info"),
        ("下载", _cell_value("download", _size_compact),
         _count_note(totals["download"]["count"]), "warning"),
        ("做种数", _cell_value("seeding", lambda v: f"{v:,.0f}"),
         _count_note(totals["seeding"]["count"]), "success"),
        ("做种体积", _cell_value("seeding_size", _size_compact),
         _count_note(totals["seeding_size"]["count"]), "grey"),
    ]

    nodes = []
    for title, value, note, color in cells:
        nodes.append(_node(f"ptrk-ov__cell ptrk-ov__cell--{color}", content=[
            _node("ptrk-ov__num", value),
            _node("ptrk-ov__title", title),
            _node("ptrk-ov__hint", note),
        ]))

    return _node("ptrk-ov-wrap", content=[
        _node("ptrk-ov-head", content=[
            _node("ptrk-ov-head__title", "账号存量"),
            _node("ptrk-ov-head__hint",
                  f"来自 MoviePilot 已采集的 {totals['in_mp']} 个站，"
                  "各格括号里是这一项有数据的站数"),
        ]),
        _node("ptrk-ov", content=nodes),
    ])


def _count_note(count: int) -> str:
    """
    每格下面的口径说明。

    ``0`` 时说「还没有数据」而不是「0 个站有数据」——后者读起来像
    「统计过了，结果为零」，而事实是压根没采到。
    """
    if not count:
        return "还没有数据"
    return f"{count} 个站有数据"


def _dot_class(tone: str) -> str:
    """圆点色类名。"""
    return {"ok": "ptrk-dot ptrk-dot--ok", "warn": "ptrk-dot ptrk-dot--warn",
            "bad": "ptrk-dot ptrk-dot--bad"}.get(tone, "ptrk-dot ptrk-dot--idle")


def _trust_strip(stats: Dict[str, Any]) -> dict:
    """
    可信度：一条分段比例 + 一行图例，嵌在数字条右侧的下沿。

    它原本是独立一段 131px 高的模块，讲的和数字条是同一件事（规则库有多可信），
    却占掉一整个横条。并进数字条后，「规则 14 条」这个数字旁边紧跟着就是
    「已核对 8 / 未核对 4 / 过期 2」，读的人不用在屏幕上下找一个解释。

    **比例条不能换成 VProgressLinear**：宿主没有实现那个组件，写了不报错，
    只会静默少一块。分段条用 ``width`` 百分比自己画。

    「规则库为空」时不给 0%：0/0 没有意义，说「还没有任何规则」更准确。
    """
    total = stats.get("total", 0)
    by_conf = stats.get("by_confidence") or {}
    verified = by_conf.get("verified", 0)
    unverified = by_conf.get("unverified", 0)
    stale = by_conf.get("stale", 0)
    incomplete = stats.get("incomplete_count", 0)

    if total == 0:
        verdict, tone = "还没有任何规则", "idle"
    elif verified / total >= 0.6:
        verdict, tone = "可信度良好", "ok"
    elif verified / total >= 0.3:
        verdict, tone = "部分未核对", "warn"
    else:
        verdict, tone = "多数未核对", "bad"

    bar: List[dict] = []
    if total:
        for count, seg in ((verified, "ok"), (unverified, "warn"), (stale, "bad")):
            if count <= 0:
                continue
            bar.append({
                "component": "div",
                "props": {"class": f"ptrk-trust__seg ptrk-trust__seg--{seg}",
                          "style": f"width:{count / total * 100:.4f}%"},
            })

    legend: List[dict] = [
        _node(f"ptrk-trust__verdict ptrk-trust__verdict--{tone}", verdict),
    ]
    if total:
        ratio = int(round(verified / total * 100))
        legend.append(_node("ptrk-trust__item", content=[
            _node("ptrk-dot ptrk-dot--ok"), _span(f"已核对 {verified} · {ratio}%"),
        ]))
        legend.append(_node("ptrk-trust__item", content=[
            _node("ptrk-dot ptrk-dot--warn"), _span(f"未核对 {unverified}"),
        ]))
        if stale:
            legend.append(_node("ptrk-trust__item", content=[
                _node("ptrk-dot ptrk-dot--bad"), _span(f"可能过时 {stale}"),
            ]))
        if incomplete:
            # 「缺关键信息」必须明确标成**不在上面这个比例里**。
            # 它数的是「规则文本缺字段」，和「已核对/未核对」是两个正交的维度：
            # 一条未核对的规则同样可能是完整的，反之亦然。原来它和图例里那几项
            # 并排、字号字重一模一样，读起来就是「已核对 17 + 未核对 7 + 缺信息 6」，
            # 而 17+7+6=30 与总数 24 差 6 —— 用户会开始怀疑哪一组数字是错的。
            # 加「另有」并降一档颜色，把它从「分段的一格」改成「一句补充」。
            legend.append(_node(
                "ptrk-trust__aside",
                f"另有 {incomplete} 条规则缺字段",
            ))

    content: List[dict] = [
        _node("ptrk-trust__bar", content=bar, role="img",
              **{"aria-label": (f"规则库共 {total} 条，已核对 {verified} 条，"
                                f"未核对 {unverified} 条") if total else "规则库为空"}),
        _node("ptrk-trust__legend", content=legend),
    ]
    return _node("ptrk-trust", content=content)


def _expansion_panels(panels: List[dict], multiple: bool = True) -> dict:
    """
    把若干折叠面板组装成组。

    :param multiple: 是否允许同时展开多个。风险分组要能并排比对，所以默认
        允许；站点清单一次只看一个，传 ``False`` —— 展开另一个时前一个自动
        收起，正是「点开一个看一个」。这个开关由 Vuetify 的 ``multiple`` 决定，
        不需要后端记住哪个是展开的。
    """
    return {"component": "VExpansionPanels",
            "props": {"variant": "accordion", "multiple": multiple, "flat": True},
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

            # ---- 规则录入 ----
            #
            # 这里为什么是「粘贴 + 保存」而不是一个导入按钮：
            #
            # 配置页的 ``onxxx`` 事件只接受一段 JS 函数字符串（见
            # ``src/components/render/FormRender.vue`` 的 ``parseProps``），
            # 不认 ``{api, method}`` 那种写法——那是详情页
            # ``PageRender.vue`` 的 ``commonAction`` 才有的东西。而且
            # ``PluginConfigDialog.vue`` 只把 ``:api`` 传给 Vue 联邦组件，
            # 配置页拿不到 API 客户端，发不出请求。
            #
            # 配置页唯一的请求路径就是底部「保存」
            # （``api.put('plugin/{id}')`` → 宿主 ``initialize`` → ``init_plugin``）。
            # 所以这里做成「保存即导入」，导入成功后把内容清空写回，
            # 避免每次加载都重导一遍。
            _section("录入规则", spaced=True),
            _row(_col([{
                "component": "VTextarea",
                "props": {
                    "model": "import_rules",
                    "label": "粘贴规则包",
                    "rows": 8,
                    "placeholder": RULE_TEMPLATE,
                    # 这句话必须与 ``merge_imported_rule`` 的实际行为一致。
                    # 原先它只写「粘贴后点保存即导入」，而当时的实现是整条替换
                    # ——用户按提示贴一个只写了一个字段的片段，就会把自己已核对
                    # 过的其余字段清空，界面还看不出来发生过什么。
                    "hint": "粘贴后点下方「保存」即导入，导入成功会自动清空这里。"
                            "导入只补写你明确写了的字段，同站点已有的其他字段保持不变。",
                    "persistent-hint": True,
                    "clearable": True,
                },
            }], cols=12)),
            _row(_col([{
                "component": "VExpansionPanels",
                # 官方 v3 插件（imdbsource、autosubv2）的写法：面板标题用
                # ``VExpansionPanelTitle`` 子组件，不是 ``props.title``。
                # 后者在 JSON 模式下不会报错，只是标题渲染成空——正是那种
                # 「不报错、界面也不坏，只是没显示」的坑。
                "props": {"variant": "accordion", "flat": True, "class": "mb-4"},
                "content": [{
                    "component": "VExpansionPanel",
                    "content": [
                        {
                            "component": "VExpansionPanelTitle",
                            "text": "字段怎么填？可复制下面的完整模板",
                        },
                        {
                            "component": "VExpansionPanelText",
                            "content": [
                                _muted(RULE_TEMPLATE_HINT),
                                # 模板单独放一个只读 textarea：用户能全选、一键复制，
                                # 而写在 Alert 或纯文本里的 JSON 在手机上没法整段选中。
                                #
                                # **不能写 model**：``FormRender.parseProps`` 只在遇到
                                # ``model``/``v-model`` 键时才建立双向绑定。这里一旦绑上
                                # ``import_rules``，它就会和上面那个输入框共用同一份状态
                                # ——改一个另一个跟着变，保存时还会把模板当成导入内容。
                                # 用 ``value`` 直接给字面量即可（模板是多行 JSON，
                                # 不会命中「值正好是 model 键名」那条替换规则）。
                                _row(_col([{
                                    "component": "VTextarea",
                                    "props": {
                                        "label": "完整模板（可直接全选复制）",
                                        "value": RULE_TEMPLATE,
                                        "rows": 14,
                                        "readonly": True,
                                        "persistent-hint": True,
                                        "hint": "这是字段说明书，不是要保存的内容；"
                                                "复制后改成你自己的站点再粘到上面那一栏。",
                                    },
                                }], cols=12)),
                            ],
                        },
                    ],
                }],
            }], cols=12)),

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

    - **检查跑完后宿主会重新拉取本页**。``PluginDataDialog.handleAction()``
      在 Vuetify 模式下会重调 ``loadPluginUIData()``，也就是再发一次
      ``GET plugin/page/{id}``，整棵组件树重建、数字随之更新。**此前这里写的
      是「关掉本窗口再打开才看得到结果」，那是错的**——用户照着做了一轮
      多余操作，还会以为插件没生效。真要提醒的只有一件事：检查本身要跑几十秒，
      期间进度框一直转，那是正常现象，不是卡死。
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
              "点「立即检查」会真的跑一遍，跑完宿主会重新拉取本页，数字随之更新；"
              "中途进度框一直转是正常的，检查本身就要几十秒。"),
        _node("ptrk-actions__note",
              "摘要设有 90 秒冷却：连点或定时任务同时触发时只会发出一条，不会重复推送。"),
        _node("ptrk-actions__note",
              "导出只含你自己录入或导入的规则；内置预置随插件分发，不在导出范围内。"),
    ])


# ---------------------------------------------------------------------- 表格


def _table(headers: List[str], rows: List[dict]) -> dict:
    """
    生成紧凑表格。表头只给文字，样式全部由 .ptrk-table 控制。

    现在只剩两列的「项目 / 要求」小表：多列大表已经改成一行一站的折叠清单，
    列宽分配那一套（``table-layout: fixed`` + 百分比列宽）也随之删掉了。
    """
    return {
        "component": "VTable",
        "props": {"density": "compact", "hover": True, "class": "ptrk-table"},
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


def _hr_summary(rule: SiteRule) -> str:
    """
    H&R 一栏的摘要文本。

    **不能直接用 ``rule.hr_mode.label``**：它的值是「全站 H&R」「部分种子 H&R」，
    而这一项的标签本身已经写了「H&R」，拼起来是「H&R 全站 H&R 72h」——同一行
    里说了两遍 H&R。这是截图核对时才发现的，纯读代码看不出来（各自都正确）。
    """
    if rule.hr_mode is None:
        return "未查到"
    if rule.hr_mode is HrMode.NONE:
        return "无"
    text = "全站" if rule.hr_mode is HrMode.FULL else "部分种子"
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


def _site_groups(views: List[SiteView]) -> List[Tuple[str, str, str, List[SiteView]]]:
    """
    按状态把站点分成三组，空组不返回。

    返回 ``[(标题, 配色, 说明, 站点列表)]``，**元组的顺序就是优先级**。
    分组不是为了好看，而是回答三个不同的问题：
    「哪些站配了但没规则」→ 最该补的，因为风险未知
    「哪些站配好且查清楚了」→ 可以不用管
    「哪些站有规则但 MP 里没有」→ 要不要加进 MP
    """
    buckets: Dict[str, List[SiteView]] = {
        "已配 MP 但无规则档案": [v for v in views if v.in_mp and v.rule is None],
        "已配 MP 且有规则": [v for v in views if v.in_mp and v.rule is not None],
        "有规则但未加入 MP": [v for v in views if not v.in_mp],
    }
    return [(title, color, hint, buckets[title])
            for title, color, hint in _SITE_GROUPS if buckets[title]]


def _site_group_overview(groups: List[Tuple[str, str, str, List[SiteView]]]) -> dict:
    """
    站点清单顶部的三格总览：分类横着看，内容仍竖着排。

    ## 为什么不做成三列并排的内容

    三组的数量在真实数据里**极不均衡**：通常「已配 MP 且有规则」十几个，
    另外两组各一两个。三列并排后高的那列决定整块高度，矮的两列下半截全是空白；
    而每组内部的站点行会窄到只能放下站名，H&R、分享率、可信度全挤成一团。

    所以这里把「分类」横向摆成三个方块（一眼看到各组规模与优先级），
    内容仍然纵向一组一组排下去，每个站点行都有完整宽度。

    空组不占格——``groups`` 已经过滤过了，所以这里的格子数等于真实组数，
    不会出现一个「0」占着位置让人以为还没加载完。

    ## 为什么用自定义 div 而不是 VRow/VCol

    这三格是等宽的，且需要在窄屏保持一行（只是缩字号）。``VCol`` 走的是
    断点栅格，窄屏会换行变成三行——那正好把「一眼看全」这个目的抵消了。
    自己用 flex 控制换行阈值更可控，也和页面其它自定义块一套写法。
    """
    cells: List[dict] = []
    for title, color, hint, items in groups:
        cells.append(_node(f"ptrk-ov__cell ptrk-ov__cell--{color}", content=[
            _node("ptrk-ov__num", str(len(items))),
            _node("ptrk-ov__title", title),
            _node("ptrk-ov__hint", hint),
        ]))
    return _node("ptrk-ov", content=cells)


def _login_missing(rule: SiteRule) -> bool:
    """
    「不登录封号」这一项是否属于「插件根本没有这项资料」。

    ``LoginPolicy.NONE`` 是站点明说没有登录要求，那时这项是有资料的；
    只有封号天数、封存天数、登录策略三样都空着才算没资料。
    """
    if rule.login_ban_days is not None or rule.login_ban_days_sealed is not None:
        return False
    return rule.login_policy in (None, LoginPolicy.UNKNOWN)


def _key_items(rule: SiteRule) -> List[dict]:
    """
    行内的硬要求摘要。

    只放会直接导致封号或限速的三项：H&R、不登录封号、签到。
    盒子只在站点确实有规定时才出现——「没查到盒子规则」不是风险，
    摆进每一行只会让所有站看起来都有问题，真正有规定的那条反而被淹掉。
    """
    pairs: List[Tuple[str, str, bool]] = [
        ("H&R", _hr_summary(rule), rule.hr_mode is None),
        ("封号", _login_summary(rule), _login_missing(rule)),
        ("签到", rule.checkin.label if rule.checkin is not None else "未查到",
         rule.checkin is None),
    ]
    if rule.box_allowed is not None:
        pairs.append(("盒子", "允许" if rule.box_allowed else "不允许", False))

    items: List[dict] = []
    for label, value, missing in pairs:
        cls = "ptrk-row__key" + (" ptrk-row__key--missing" if missing else "")
        items.append(_node(cls, content=[_span(label), _b(value)]))
    return items


def _site_row(view: SiteView) -> List[dict]:
    """
    站点清单里的一行。

    **一行只放「哪个站、三条硬要求、数据可不可信」**——这三样决定用户是否
    需要点开它。域名跟在站名后面而不是另起一行：它是唯一标识，但扫读靠的是
    站名；站名与域名相同时不重复显示。
    """
    row: List[dict] = [_node("ptrk-row__name", view.display_name())]
    if view.domain and view.domain != view.display_name():
        row.append(_node("ptrk-row__domain", view.domain))

    rule = view.rule
    if rule is None:
        # 这一句讲**事实**（没有档案、因此不知道要求），右侧状态码讲**动作**
        # （去补上）。两者互补，不是同一句话说两遍——所以句子里不要再塞
        # 「待补充」之类的字样。
        row.append(_node("ptrk-row__none", "没有规则档案——不知道它的要求"))
        row.append(_chip("待补充", "warning", **{"class": "ptrk-row__state"}))
        return row
    row.append(_node("ptrk-row__keys", content=_key_items(rule)))
    conf = rule.effective_confidence()
    row.append(_chip(conf.label, _CONFIDENCE_COLORS.get(conf, "grey"),
                     **{"class": "ptrk-row__state"}))
    return row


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


def _risk_overview(risks: List[Risk]) -> dict:
    """
    待处理区的三格总览：分类横着看，风险卡仍竖着排。

    ## 为什么卡片不能并排

    风险卡里是完整句子（「登录将超期：上次登录 82 天前，90 天不登录封号」
    「→ 建议：打开站点手动登录一次」）。三列并排后每格只有 1/3 宽度，
    这两句会各折成三行，一张卡从 3 行变成 8 行——总数没少，高度反而涨了。
    文字类内容并排是纯粹的损失。

    所以横向只摆「分类 + 数量 + 一句这是什么」，卡片纵向铺开。

    ## 三格都显示，包括 0

    与站点清单不同，这里**零条也显示**：三组的语义是「按什么顺序处理」，
    看的是「该动手的有 2 条、资料待补有 14 条」这个对比。少一格会让人
    以为这一轮没检查这一类。而且这个区块只在「本次有风险」时出现，
    三格至少有一个非零（否则上层就不渲染了）。

    :param risks: 本次全部风险
    :return: 三格总览节点
    """
    grouped = _group_risks(risks)
    cells: List[dict] = []
    for key, title, hint, color in _RISK_GROUPS:
        items = grouped.get(key) or []
        cells.append(_node(f"ptrk-ov__cell ptrk-ov__cell--{color}", content=[
            _node("ptrk-ov__num", str(len(items))),
            _node("ptrk-ov__title", title),
            _node("ptrk-ov__hint", hint),
        ]))
    return _node("ptrk-ov", content=cells)


def _risk_section(risks: List[Risk]) -> List[dict]:
    """
    待处理：按「要不要现在动手」分组，**不再套折叠外壳**。

    折叠外壳在这里只做了一件事：把三条风险藏起来。代价是一个 46px 的标题行
    加一圈边框——而展开后要看的本来就只有三五行。风险是页面上**最该被读到**
    的内容，默认藏起来需要用户先点一次，等于让它排在站点清单之后。

    直排时每组的说明文字仍然保留：分组名（「账号风险」）本身不解释什么叫
    「账号风险」，少了那一句，用户得自己猜哪条该现在动手。

    超过 ``MAX_RISK_CARDS`` 条时给一行「另有 N 条」而不是全部铺开：
    十几条风险直排会让页面长得看不到头，而真正需要处理的一般就在前面几条。
    """
    grouped = _group_risks(risks)
    # 无风险时一个节点都不产出。总览条也不能出：三格全是「0」会被读成
    # 「这三类都没检查」，而实际上这一轮什么都没问题——上层会给出
    # 「本次检查未发现需要处理的问题」，那才是正确的话。
    if not risks:
        return []
    out: List[dict] = [_risk_overview(risks)]
    for key, title, hint, color in _RISK_GROUPS:
        items = grouped.get(key) or []
        if not items:
            # 空的次要分组不铺卡片，避免页面被一堆空标题占满。
            # 但它在上面那三格里已经以「0」出现过——那是刻意的：
            # 三格的用途是「按处理顺序看规模」，少一格会被读成「这类没检查」。
            continue
        # 组标题只做「清单锚点」：说明那句已经在上方总览格里，这里再写一遍
        # 就是同一句话在 200px 内出现两次。
        out.append(_node("ptrk-risk-group", content=[
            _node("ptrk-risk-group__title", title),
            _chip(str(len(items)), color),
        ]))
        for risk in items[:MAX_RISK_CARDS]:
            out.append(_risk_card(risk))
        if len(items) > MAX_RISK_CARDS:
            out.append(_muted(
                f"这一组另有 {len(items) - MAX_RISK_CARDS} 条未列出，"
                f"共 {len(items)} 条。完整的结构化数据可通过插件 /report 接口获取。"
            ))
    return out


# ---------------------------------------------------------------------- 单站详情


def _site_panel(view: SiteView) -> dict:
    """
    一个站点的折叠面板：标题一行，展开是明细。

    **内容顺序按「先能不能信、再是什么、最后才是原文」排。**
    未核对警告必须排在四个数字**之前**：它解释的正是「下面这些数字可不可信」。
    排到后面就成了先给结论再附免责声明——用户已经拿这些数字做过判断了。

    面板不写 ``model-value``：宿主只透传静态 props，没有配套的 v-model 绑定，
    写了不会生效，还会让人误以为能控制展开状态。
    """
    rule = view.rule
    body: List[dict] = []

    # ---- 归属与来源 ----
    #
    # **这里不再重复域名**：标题行已经把「站名 + 域名」写全了，展开后紧跟一行
    # 同样的域名是纯冗余——截图核对时才看出来（读代码时"脱开面板单独看"没问题，
    # 展开后叠在标题下面就很明显）。面板展开时标题仍在视野里，不必再给一次。
    tags: List[dict] = []
    if rule is not None:
        tags.append(_chip(rule.source.label, _SOURCE_COLORS.get(rule.source, "grey")))
    tags.append(_chip("MP 已配置", "success") if view.in_mp
                else _chip("未加入 MP", "grey"))
    body.append(_node("ptrk-tagline", content=tags))

    # ---- 能不能信 ----
    if rule is None:
        body.append({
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
    elif rule.confidence is not Confidence.VERIFIED:
        body.append({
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
    elif rule.source is not RuleSource.USER and infer_confidence(rule) is Confidence.VERIFIED:
        body.append({
            "component": "VAlert",
            "props": {
                "type": "info", "variant": "tonal", "density": "compact",
                "class": "mt-3",
                "text": "关键字段都已是你的录入值，可以核对站点原文后把这条标为「已核对」。",
            },
        })

    # ---- 四个硬要求 ----
    #
    # 无规则档案时不画这四个格子。上面那条警示已经把话说清了（「插件还不知道
    # 这个站的规矩」），再摆三到四个写着「未查到」的虚线框，等于把同一句话说
    # 四遍，占掉半屏还看不出任何区别。**缺资料不是缺格子，是缺那句解释。**
    if rule is not None:
        body.append(_reqs(rule))

    # ---- 其余条款 ----
    if rule is not None:
        others = _other_terms_rows(rule)
        if others is not None:
            body.append(_section("其余条款"))
            body.append(others)

    # ---- 账号现状 ----
    #
    # 0.0.25 从三项扩到七项。原因很实在：这些数据**本来就在手上**——
    # 采集器一直读着宿主的 upload/download/seeding_size/bonus，模型也有字段，
    # 只是页面没展示。用户问「为什么官方那个站点统计插件能看这么多」，
    # 答案不是「读不到」，是「读到了没显示」。
    #
    # 排布用「标签 + 值」成对放进格子，而不是原来的「一段空格分隔的文字」：
    # 七项横排时，`等级 Power User 分享率 2.34 做种 102 …` 会连成一片，
    # 用户没法快速定位某一项。成对分格之后每格只有一个数字要看。
    account: List[dict] = []
    if view.user_level:
        account.append(_metric_pair("等级", view.user_level))
    # 上传 / 下载：两个都要有才显示（只看一个没有意义，且缺失时显示 0 会误导）
    if view.upload is not None:
        account.append(_metric_pair("上传", _size_compact(view.upload)))
    if view.download is not None:
        account.append(_metric_pair("下载", _size_compact(view.download)))
    if view.ratio is not None or view.has_no_download:
        # 下载量为 0 显示 ∞，与站点页面一致；照搬 MP 存的 0.00 会误导用户
        account.append(_metric_pair("分享率", view.ratio_display()))
    if view.seeding is not None:
        account.append(_metric_pair("做种数", f"{view.seeding:g}"))
    if view.seeding_size is not None:
        account.append(_metric_pair("做种体积", _size_compact(view.seeding_size)))
    if view.bonus is not None:
        account.append(_metric_pair("魔力值", _bonus_compact(view.bonus)))
    if account:
        body.append(_section("账号现状"))
        body.append(_node("ptrk-account", content=account))
    # 数据日期。截图里那一列很显眼是有道理的：**不同站点的数据新旧可能差很多**
    # （宿主的采集任务按站点轮询，有的站一周没更新过）。不写日期，用户会把
    # 一个月前的分享率当成现在的。
    if view.last_active:
        body.append(_muted(
            f"数据采集于 {view.last_active}（这是采集时间，不是你的登录时间）",
            "text-caption text-disabled mt-1",
        ))
    if view.credential_error:
        body.append(_muted(f"凭据问题：{view.credential_error}",
                           "text-caption text-error mt-1"))

    # ---- 规则原文 ----
    #
    # 原文长度不可控（有的站一整页规则），这里给一个**高度上限 + 内部滚动**，
    # 而不是再套一层折叠面板：面板套面板要点三次才看到原文，而且内层点击会
    # 冒泡到外层把整块收起来。滚动条一眼就能看出「还有内容」。
    if rule is not None and rule.rule_text:
        body.append(_section("规则原文"))
        body.append(_node("ptrk-quote ptrk-quote--scroll", rule.rule_text.strip()))
        if rule.source_url:
            body.append(_muted(f"出处：{rule.source_url}",
                               "text-caption mt-1 text-medium-emphasis"))

    return {
        "component": "VExpansionPanel",
        "content": [
            {
                "component": "VExpansionPanelTitle",
                "content": [_node("ptrk-row", content=_site_row(view))],
            },
            {"component": "VExpansionPanelText", "content": body},
        ],
    }


def _req(name: str, value: str, note: str = "", missing: bool = False) -> dict:
    """
    一个硬要求格子。

    :param missing: 插件没有这项资料。**必须显式标出**——显示成空白或「无」
        等于把「不知道」说成「没有要求」，而这两件事的后果完全相反。
    """
    cls = "ptrk-req" + (" ptrk-req--missing" if missing else "")
    content: List[dict] = [_node("ptrk-req__name", name),
                           _node("ptrk-req__value", value)]
    if note:
        content.append(_node("ptrk-req__note", note))
    return _node(cls, content=content)


def _hr_note(rule: SiteRule) -> str:
    """H&R 的补充条件，压成一行。"""
    parts: List[str] = []
    if rule.hr_seed_hours is not None:
        parts.append(f"保种 {rule.hr_seed_hours:g} 小时")
    if rule.hr_deadline_days is not None:
        parts.append(f"{rule.hr_deadline_days:g} 天内完成")
    if rule.hr_ratio_escape is not None:
        parts.append(f"分享率 {rule.hr_ratio_escape:g} 可豁免")
    if rule.hr_download_trigger is not None:
        parts.append(f"下载达 {rule.hr_download_trigger:g}% 触发")
    if rule.hr_ban_threshold is not None:
        parts.append(f"累计 {rule.hr_ban_threshold} 次封号")
    return "，".join(parts)


def _login_note(rule: SiteRule) -> str:
    """封号期限的补充条件。"""
    parts: List[str] = []
    policy = rule.login_policy
    if policy is not None and policy not in (LoginPolicy.UNKNOWN, LoginPolicy.NONE):
        parts.append(policy.label)
    # 与上面重复时不再说一遍：同一句话在格子里出现两次会让人以为是两件事
    if rule.force_manual_login and policy is not LoginPolicy.AUTO_NOT_COUNT:
        parts.append("只认手动登录，自动探测不算")
    return "，".join(parts)


def _reqs(rule: SiteRule) -> dict:
    """
    四个硬要求的数字格。

    这一块是展开后的第一眼内容：H&R、不登录封号、签到、盒子。四项都直接决定
    「会不会被封号」或「要不要每天动手」；其余条款（保种、刷流、多 IP、
    客户端、连坐）放在下面的表格里。

    参数只接受 ``SiteRule``，不再兼容 ``None``：**无规则档案的站根本不画这一块**。
    原来 ``rule is None`` 会产出三个写着「未查到」的虚线框，而上面那条警示
    （「这个站还没有规则档案」）已经把同一件事说清了——同一句话说四遍，
    占掉半屏，反而看不出重点。缺资料不是缺格子。
    """
    cells: List[dict] = []

    # H&R
    if rule.hr_mode is None:
        cells.append(_req("H&R", "未查到", "不代表没有 H&R 要求", missing=True))
    elif rule.hr_mode is HrMode.NONE:
        cells.append(_req("H&R", "无", "站点没有 H&R 要求"))
    else:
        value = "全站" if rule.hr_mode is HrMode.FULL else "部分种子"
        cells.append(_req("H&R", value, _hr_note(rule)))

    # 不登录封号
    if rule.login_ban_days is not None:
        cells.append(_req("不登录封号", f"{rule.login_ban_days} 天", _login_note(rule)))
    elif rule.login_ban_days_sealed is not None:
        cells.append(_req("不登录封号",
                          f"封存 {rule.login_ban_days_sealed} 天", _login_note(rule)))
    elif rule.login_policy is LoginPolicy.NONE:
        cells.append(_req("不登录封号", "无要求", ""))
    else:
        cells.append(_req("不登录封号", "未查到", "不代表可以长期不登录", missing=True))

    # 签到
    if rule.checkin is None:
        cells.append(_req("签到", "未查到", "不代表站点没有签到", missing=True))
    else:
        value = {
            CheckinMode.NONE: "无",
            CheckinMode.MANUAL: "手动",
            CheckinMode.SCRIPTABLE: "可脚本",
        }[rule.checkin]
        cells.append(_req("签到", value, rule.checkin_note))

    # 盒子（仅在站点确有规定时出现）
    if rule.box_allowed is not None:
        cells.append(_req("盒子", "允许" if rule.box_allowed else "不允许", rule.box_note))

    return _node("ptrk-reqs", content=cells)


def _other_terms_rows(rule: SiteRule) -> Optional[dict]:
    """
    其余条款：两列小表，一行一条，没有内容时返回 ``None``。

    **不含 H&R / 不登录封号 / 签到 / 盒子**——那四项已经在上面的数字格里。
    同一件事在一屏里出现两遍，用户会开始怀疑哪个才是准的。
    """
    items: List[Tuple[str, str, bool]] = []

    seeding: List[str] = []
    if rule.seed_min_hours is not None:
        seeding.append(f"最低 {rule.seed_min_hours:g} 小时")
    if rule.seed_min_ratio is not None:
        seeding.append(f"最低分享率 {rule.seed_min_ratio:g}")
    if seeding:
        items.append(("保种要求", "，".join(seeding), False))

    if rule.brush_allowed is not None:
        items.append(("刷流", "允许" if rule.brush_allowed else "不允许", False))
    if rule.upload_limit_note:
        items.append(("上传限制", rule.upload_limit_note, False))
    if rule.multi_ip_note:
        items.append(("多 IP", rule.multi_ip_note, False))
    if rule.client_note:
        items.append(("客户端", rule.client_note, False))
    if rule.coalition_risk:
        items.append(("联盟连坐", "是 —— 本站违规可能波及其他联盟站", False))
    if rule.special_note:
        items.append(("其他红线", rule.special_note, False))
    # 适用条件放最后并高亮：用户很可能就是那个「不适用」的人
    if rule.applies_to_note:
        items.append(("适用条件", rule.applies_to_note, True))

    if not items:
        return None

    rows: List[dict] = []
    for label, value, emph in items:
        key_cls = "text-start ptrk-kv__k" + (" ptrk-kv__k--emph" if emph else "")
        rows.append({
            "component": "tr",
            "content": [
                {"component": "td", "props": {"class": key_cls}, "text": label},
                {"component": "td", "props": {"class": "text-start"},
                 "content": [{"component": "span", "text": value}]},
            ],
        })
    return _table(["项目", "要求"], rows)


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


def _source_note() -> str:
    """
    数据来源与「原文已核对」的释义，**压成一行**放进顶部数字条。

    这段说明解释的是页面里反复出现的那两个词。它单独占一条 59px 的 VAlert 时，
    读起来像「免责声明」——用户会跳过；而跳过之后，「已核对 / 未核对」
    全靠自己猜。并进数字条后，它紧贴着「已核对 8 · 71%」这一行，
    成为那个标签的注解，而不是一段可以无视的声明。

    只保留「是什么」，删掉「不会自动更新」那半句：它属于使用说明，
    已经写在操作栏与 README 里，在首屏重复第三遍只是占用高度。
    """
    return ("「原文已核对」= 你确认过这条规则与站点原文一致；"
            "「未核对」= 内置预置或他人分享的起点数据，请对照站点原文后自行核对。")


def build_page(
    report: Optional[Report],
    ruleset_stats: Optional[Dict[str, Any]],
    views: Optional[List[SiteView]] = None,
    plugin_id: str = DEFAULT_PLUGIN_ID,
    errors: Optional[List[str]] = None,
    notice: Optional[str] = None,
) -> List[dict]:
    """
    构建详情页。

    :param report: 最近一次检查结果
    :param ruleset_stats: 规则库统计
    :param views: 站点视图
    :param plugin_id: 运行实例 ID
    :param errors: 采集过程中的错误
    :param notice: 一次性操作结果（如配置页粘贴导入的结果）。
        只在这一轮显示，不落盘——导入成功的那种是好消息，没必要长期留在首屏。
    :return: 页面组件列表
    """
    all_views = views or (report.views if report else [])
    stats = ruleset_stats or {}

    root: List[dict] = []

    # ---- 顶部：数字条（含释义与可信度） ----
    #
    # 原来这里是四块：说明条 59 + 锚点 122 + 可信度条 131 + 操作栏 33，中间还
    # 夹着 50px 间距，合计 395px —— 700px 高的弹窗里，用户要滚过半屏才看到
    # 第一个站点。四块讲的其实是同一件事（现在什么状态、这些数字可不可信），
    # 拆成四段只是让每一段都长着一张「另一个话题」的脸。
    #
    # 现在是一块：数字 + 比例条 + 一句释义。释义仍在**数字之前**读不到，
    # 但它紧跟在本页所有标签的第一次出现处，因果顺序没有颠倒。
    root.append(_stats_row(stats, report))
    root.append(_hero_note())

    # ---- 账号存量四格 ----
    #
    # 紧跟在 hero 之后、采集错误之前：它和 hero 一样是「页面一打开就该看到的
    # 现状」，但性质不同（hero 讲规则库健康度，这里讲账号存量），所以要另起一块、
    # 不能并进 hero 那四格。
    #
    # 没有任何账号数据时函数返回 None，整块不出——见 _account_overview 的说明。
    overview = _account_overview(all_views)
    if overview is not None:
        root.append(overview)

    # ---- 采集错误 ----
    if errors:
        root.append({
            "component": "VAlert",
            "props": {
                "type": "warning", "variant": "tonal", "density": "compact",
                "text": "部分数据读取失败：" + "；".join(errors[:3]),
            },
        })

    # ---- 一次性操作结果（粘贴导入） ----
    #
    # 放在错误之后、风险之前：它是「你刚才那个动作的结果」，比风险清单更即时。
    # 用 success 还是 warning 由结果本身决定——导入成功不该伪装成警告，
    # 失败也不该混在一堆绿条里被划过去。
    if notice:
        failed = "失败" in notice or "没有导入" in notice or "解析失败" in notice
        root.append({
            "component": "VAlert",
            "props": {
                "type": "warning" if failed else "success",
                "variant": "tonal",
                "density": "compact",
                "text": notice,
            },
        })

    # ---- 待处理：按「要不要现在动手」分组直排 ----
    if report is not None:
        if report.risks:
            root.append(_section("待处理", len(report.risks)))
            root.extend(_risk_section(report.risks))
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

    # ---- 站点清单：一行一站，默认全部收起 ----
    #
    # 改版前这里是「三个分组 × 一张 6 列表格」。20 个站就是 20 行 × 6 列，
    # 每列都被压到刚好塞下最长的那个值，扫读时眼睛要在列之间来回跳；手机上一行
    # 放不下六列，只能横向滑。
    # 现在一行只放「哪个站 / 三条硬要求 / 数据可不可信」——一屏能扫完 12~14 个站，
    # 决定要看的那个点开就是完整内容。
    #
    # 展开状态是 Vuetify 组件自己的前端状态：后端不需要记「当前选中哪个站」，
    # 所以这里不写 model-value，面板初始全部收起；``multiple=False`` 让一次只开
    # 一个，符合「点开一个看一个」。
    root.append(_section("站点清单", len(all_views)))
    groups = _site_groups(all_views)
    if not groups:
        root.append({
            "component": "VAlert",
            "props": {"type": "info", "variant": "tonal", "density": "compact",
                      "text": "规则库为空。先在 MoviePilot 添加站点，"
                              "再到插件设置页的「录入规则」粘贴规则包并保存。"},
        })
    else:
        # 三格总览：把「分类」横向摆出来，一眼看到各组规模与优先级。
        # 内容仍纵向排（理由见 _site_group_overview 的注释）。
        root.append(_site_group_overview(groups))
    for title, color, hint, items in groups:
        # 这里**不再重复那句 hint**：总览条上已经说过了。组标题退化成
        # 「清单锚点」——只回答「下面这一串属于哪一组」，多一个字的解释都是重复。
        root.append(_node("ptrk-group", content=[
            _node("ptrk-group__title", title),
            _chip(str(len(items)), color, size="x-small"),
        ]))
        root.append(_expansion_panels(
            [_site_panel(v) for v in items[:MAX_ROWS]], multiple=False))
        if len(items) > MAX_ROWS:
            root.append(_muted(f"这一组只列出前 {MAX_ROWS} 个，共 {len(items)} 个。"))

    # ---- 操作栏放最后 ----
    #
    # 三个按钮是「看完之后再决定做什么」的动作，不是入口。原来放在顶部时，
    # 首屏 700px 里有近 50px 被按钮与三行说明占掉，而这 50px 换来的只是
    # 「我现在就能点」——用户连页面里有什么都还没看到，点了也不知道结果意味着什么。
    # 放到清单之后，滚到底部的人正好是已经看完的人。
    root.append(_action_bar(plugin_id))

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
