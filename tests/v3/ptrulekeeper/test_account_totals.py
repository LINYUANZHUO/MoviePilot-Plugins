"""
账号存量（全站四格 + 详情页指标格）的契约。

## 这组用例守什么

用户拿着官方的「站点数据统计」插件来问：「它怎么读到这么多信息？」
答案是本插件的采集器**一直读着**那些字段（``upload``/``download``/
``seeding_size``/``bonus``），只是模型里没有、页面也不展示。0.0.25 把它们
补上之后，风险从「读不到」变成了「算错了没人发现」——所以这里守四件事：

1. **缺失值不能按 0 累加**。一个刚加进 MP、还没采过的站 ``upload`` 是
   ``None``。当 0 累加会让「总上传量」少算一个站的分母，用户拿去和站点页面
   比对发现对不上，进而怀疑整个插件。所以每项都要带 ``count``。
2. **一格数据都没有时整块不出**。四格全是「—」只是把「没采到数据」这件事
   排成四个方块，用户还得自己推结论。这与「无规则站不摆三个未查到虚线框」
   是同一条判据：**缺资料不是缺格子，是缺那句解释。**
3. **格式化不能把量级写错**。``_size_compact`` 与通知正文用的 ``_fmt_size``
   刻意不同（前者 ``49.82T`` 紧贴表格列，后者 ``49.8 TB`` 带空格防句子粘连），
   但**量级必须相同**：都用 1024 进制。写成 1000 进制的话同一个站在两个地方
   显示的量级会差 10%，用户对不上账。
4. **详情页每项一个格子，标签与值不拆行**。七项拼成一段空格分隔的文字时，
   换行会落在「标签」和「值」中间，出现「上传 / 49.8 TB」被读成两行的错法。
"""

from __future__ import annotations

import re

import pytest

from plugins.v3.ptrulekeeper import page
from plugins.v3.ptrulekeeper.models import (
    Confidence,
    HrMode,
    SiteRule,
    SiteView,
)


# ------------------------------------------------------------------ 辅助

_TB = 1024 ** 4
_GB = 1024 ** 3


def _view(domain: str = "a.example", **kwargs) -> SiteView:
    """造一个站点视图，只填用例关心的字段。"""
    kwargs.setdefault("in_mp", True)
    return SiteView(domain=domain, **kwargs)


def _walk(node, out: list) -> None:
    """摊平组件树。**只沿 content 递归**——把 props 也当子节点会重复收集。"""
    if isinstance(node, dict):
        out.append(node)
        for child in node.get("content") or []:
            _walk(child, out)
    elif isinstance(node, list):
        for child in node:
            _walk(child, out)


def _by_class(blocks, cls: str) -> list:
    flat: list = []
    _walk(blocks, flat)
    out = []
    for node in flat:
        classes = str((node.get("props") or {}).get("class") or "").split()
        if cls in classes:
            out.append(node)
    return out


def _overview_cells(node) -> list:
    """
    取出账号存量四格的 (值, 标题, 口径说明)。

    先定位内层 ``.ptrk-ov`` 再取格：外层是 ``.ptrk-ov-wrap``，里面还有标题行
    ``.ptrk-ov-head``。直接遍历外层 content 会把标题行也当格子数进去，而按
    类名定位在「以后加一格」时也不会静默错位。
    """
    bars = _by_class(node, "ptrk-ov")
    assert bars, "总览块里找不到 .ptrk-ov；结构变了"
    out = []
    for cell in bars[0].get("content") or []:
        value = title = hint = None
        for child in cell.get("content") or []:
            cls = (child.get("props") or {}).get("class", "")
            if "ptrk-ov__num" in cls:
                value = child.get("text")
            elif "ptrk-ov__title" in cls:
                title = child.get("text")
            elif "ptrk-ov__hint" in cls:
                hint = child.get("text")
        if title is not None:
            out.append((value, title, hint))
    return out


# ------------------------------------------------------------------ 汇总口径


def test_missing_values_are_not_summed_as_zero():
    """
    没有数据的站不计入总量，也不计入 count。

    这是本组最重要的一条：``None`` 当 0 累加时，数字看着精确、口径却是错的。
    用例刻意让「有数据的两站」与「没数据的站」并存，断言的是**和**与**个数**，
    因为只断言「总量等于 63T」的话，把 count 写成 3 也能过。
    """
    views = [
        _view("a.example", upload=40 * _TB, download=2 * _TB),
        _view("b.example", upload=23 * _TB, download=1 * _TB),
        _view("c.example"),  # 刚加进 MP，还没采集过
    ]
    totals = page.account_totals(views)

    assert totals["upload"]["value"] == 63 * _TB
    assert totals["upload"]["count"] == 2, (
        f"上传量应由 2 个站贡献，实际算了 {totals['upload']['count']} 个"
    )
    assert totals["download"]["count"] == 2


def test_each_metric_counts_independently():
    """
    各格独立计数，不取交集。

    真实情况里「采到了上传量但宿主没给做种数」很常见。逐项独立计数比取交集
    更贴近事实：上传量确实能加，做种数确实缺一个。强制统一口径会让上传量的
    个数也变成 1，那是把问题藏起来。
    """
    views = [
        _view("a.example", upload=10 * _TB, seeding=120, seeding_size=30 * _TB),
        _view("b.example", upload=5 * _TB),  # 有上传，没有做种数据
    ]
    totals = page.account_totals(views)

    assert totals["upload"]["count"] == 2
    assert totals["seeding"]["count"] == 1, (
        "做种数只有 1 个站有数据，不该被上传量的 2 拉平"
    )
    assert totals["seeding"]["value"] == 120


def test_negative_values_are_dropped():
    """
    负值不进总量。

    字节量出现负值只可能是采集出错。加进去会把总量算小，而页面上看不出来
    ——用户看到的仍然是「一个精确到小数点后两位的数字」。
    """
    totals = page.account_totals([
        _view("a.example", upload=10 * _TB),
        _view("b.example", upload=-5 * _TB),
    ])
    assert totals["upload"]["value"] == 10 * _TB
    assert totals["upload"]["count"] == 1


def test_in_mp_count_is_independent_of_account_data():
    """``in_mp`` 数的是「配了 MP 的站」，不是「有数据的站」，两者不能混。"""
    views = [
        _view("a.example", in_mp=True, upload=1 * _TB),
        _view("b.example", in_mp=True),          # 配了 MP，没数据
        _view("c.example", in_mp=False, upload=1 * _TB),  # 有数据，没配 MP
    ]
    totals = page.account_totals(views)
    assert totals["in_mp"] == 2


# ------------------------------------------------------------------ 四格何时出现


def test_overview_is_hidden_when_every_metric_is_missing():
    """
    一格数据都没有时整块不出。

    四格全是「—」= 把「没采到数据」排成四个方块，用户还得自己推结论。
    空列表比四格破折号干净——上层本就有「本次检查未发现…」之类的话。
    """
    assert page._account_overview([_view("a.example")]) is None, (
        "四格全空时仍产出了总览块；应返回 None"
    )
    assert page._account_overview([]) is None


def test_overview_appears_when_only_one_metric_has_data():
    """
    只要有一项有数据就把四格都画出来，缺的显示「—」。

    反过来「只画有数据的那几格」会让格数随数据变化——今天三格、明天四格，
    用户会以为功能不稳定。而且「上传有了但做种数没有」这个事实需要被看见。
    """
    node = page._account_overview([_view("a.example", upload=10 * _TB)])
    assert node is not None
    cells = _overview_cells(node)
    assert len(cells) == 4, f"有数据时应固定四格，实际 {len(cells)} 格"

    values = {title: value for value, title, _ in cells}
    assert values["上传"] == "10.00T"
    assert values["做种体积"] == "—", "缺失项应显示破折号而不是 0"


def test_zero_count_says_no_data_instead_of_zero_sites():
    """
    没有数据的格写「还没有数据」，不写「0 个站有数据」。

    后者读起来像「统计过了，结果为零」，而事实是压根没采到——两句话指向的
    下一步动作相反：一个去查为什么是零，一个去查为什么没采到。
    """
    cells = _overview_cells(
        page._account_overview([_view("a.example", upload=10 * _TB)])
    )
    hints = {title: hint for _, title, hint in cells}
    assert hints["上传"] == "1 个站有数据"
    assert hints["做种数"] == "还没有数据", (
        f"缺失格的口径写成了 {hints['做种数']!r}，应说「还没有数据」"
    )


def test_overview_head_states_the_denominator():
    """
    标题旁必须写清两件事：分母是多少、每格自己也有分母。

    只写「来自 N 个站」还不够。四格的 ``count`` 可以各不相同（某站采到了上传量
    但宿主没给做种数），而数字下面那行小字「N 个站有数据」很容易被当成装饰忽略。
    所以标题旁要明说「各格括号里是这一项有数据的站数」——把两处分母的关系讲清。

    断言落在**两个子串都在**：只查「1 个站」的话，把后半句删掉仍然通过
    （前半句里就有「1 个站」）。这是变异验证时暴露的：改掉后半句，测试没红。
    """
    node = page._account_overview([
        _view("a.example", upload=1 * _TB),
        _view("b.example", in_mp=False),
    ])
    texts = [n.get("text") for n in _by_class(node, "ptrk-ov-head__hint")]
    assert texts, "标题旁没有口径说明"
    hint = texts[0]

    assert "1 个站" in hint, f"分母写错：{hint!r}"
    assert "站数" in hint, (
        f"没解释每格自己的分母从哪来：{hint!r}——四格的覆盖站数可以不同，"
        "不讲清用户会以为它们都等于总站数"
    )


# ------------------------------------------------------------------ 格式化


@pytest.mark.parametrize("raw,expected", [
    (54765534986240, "49.81T"),
    (1024 ** 4, "1.00T"),
    (1024 ** 3, "1.00G"),
    (1024 ** 2, "1.00M"),
    (1024, "1.00K"),
    (512, "512B"),
    (0, "0"),
    (None, "—"),
])
def test_size_compact_units(raw, expected):
    """字节量的量级与写法。"""
    assert page._size_compact(raw) == expected


def test_size_compact_uses_1024_not_1000():
    """
    必须用 1024 进制，和通知正文的 ``_fmt_size`` 一致。

    两处格式（``49.82T`` / ``49.8 TB``）刻意不同是各为其用：表格列要窄、要数字
    对齐，句子里要防粘连。但**量级不能不同**——写成 1000 进制，同一个站在通知里
    和在页面上会差 10%，用户对不上账只会怀疑插件算错了。

    判据用两个互相印证的值：``1024^4`` 字节必须正好是 ``1.00T``（1000 进制下
    会是 1.10T）；而 ``1000^4`` 字节按 1024 进制只有 ``931.32G``，够不到 1T。
    """
    assert page._size_compact(_TB) == "1.00T"
    assert page._size_compact(1000 ** 4) == "931.32G", (
        "1000^4 字节按 1024 进制应是 931.32G；若得到 1.00T 说明用了 1000 进制"
    )


def test_size_compact_and_fmt_size_agree_on_magnitude():
    """
    两个格式化函数对同一个值给出同一个量级单位。

    它们服务于不同场景，所以**不要求文本相同**；要守的是「别一个按 1024 算、
    另一个按 1000 算」。这是唯一能让两处数字对不上账的错法。

    **取样点必须包含 1000^4 这个边界值**：它按 1024 进制是 ``931.32G``、
    按 1000 进制是 ``1.00T``——正好跨过单位边界，两处才不会都给出同一个字母。
    我最初只取了 500G / 3T / 40T，这三个值在两种进制下恰好落在同一单位
    （500G 与 536.87G 都是 G），于是这条用例对「改成 1000 进制」这个变异
    **完全无效**——变异验证时才发现。
    """
    from plugins.v3.ptrulekeeper.alerts import _fmt_size

    for size in (500 * _GB, 1000 ** 4, 3 * _TB, 40 * _TB):
        compact = page._size_compact(size)
        verbose = _fmt_size(size)
        # 取单位字母：``500.00G`` → G，``500.0 GB`` → G
        unit_compact = compact[-1]
        unit_verbose = verbose.split()[-1][0]
        assert unit_compact == unit_verbose, (
            f"{size} 字节：表格写 {compact}、通知写 {verbose}，量级单位不一致"
        )


@pytest.mark.parametrize("raw,expected", [
    (12345.6, "12,346"),
    (0, "0"),
    (999, "999"),
    (None, "—"),
])
def test_bonus_compact(raw, expected):
    """
    魔力值带千分位。

    魔力值动辄五位数，不加分隔符时 1234567 和 12345670 扫一眼分不出来。
    这里不显示小数：魔力值本身是个不断变化的积分，小数点后的位没有意义。
    """
    assert page._bonus_compact(raw) == expected


# ------------------------------------------------------------------ 详情页


def _detail_account(view: SiteView) -> list:
    """取出详情页面板里的账号格节点文本，形如 [('等级','Power User'), ...]。"""
    panel = page._site_panel(view)
    flat: list = []
    _walk(panel, flat)
    items = []
    for node in flat:
        cls = str((node.get("props") or {}).get("class") or "").split()
        if "ptrk-account__item" not in cls:
            continue
        label = value = None
        for child in node.get("content") or []:
            c = str((child.get("props") or {}).get("class") or "").split()
            if "ptrk-account__k" in c:
                label = child.get("text")
            elif child.get("component") == "b":
                value = child.get("text")
        items.append((label, value))
    return items


def test_detail_shows_all_seven_account_metrics():
    """
    详情页账号区七项齐全：等级、上传、下载、分享率、做种数、做种体积、魔力值。

    用户看官方那个插件时的原话是「可以读取到这么多信息」。这些数据采集器
    一直在读，缺的只是展示。少于七项就说明有一项又被漏掉了。
    """
    view = _view(
        "a.example",
        user_level="Power User",
        upload=40 * _TB, download=2 * _TB, ratio=20.0,
        seeding=120, seeding_size=30 * _TB, bonus=123456.0,
    )
    items = _detail_account(view)
    labels = [label for label, _ in items]

    assert labels == ["等级", "上传", "下载", "分享率", "做种数", "做种体积", "魔力值"], (
        f"账号区项目不全或顺序不对：{labels}"
    )


def test_detail_metric_pair_keeps_label_and_value_together():
    """
    标签与值必须包在**同一个**块里。

    拼成一个长字符串的话，换行会落在「标签」和「值」中间——出现
    「上传 / 49.81T」被读成两行的错法，而宽度一变化就复现，测不出来。
    包成一个 span 才能整体换行。
    """
    node = page._metric_pair("上传", "49.81T")
    assert node["component"] == "span"
    children = node.get("content") or []
    assert len(children) == 2, f"一对应该正好两个子节点，实际 {len(children)}"
    assert children[0].get("text") == "上传"
    assert children[1].get("text") == "49.81T"


def test_detail_hides_metrics_without_data():
    """
    没有数据的项不出现，而不是显示 0 或「—」。

    详情页是「这个站现在什么情况」，摆一行「魔力值 —」等于说「我查了但没有」,
    而实际是没采到。缺失就不提，用户不会以为它是零。
    """
    items = _detail_account(_view("a.example", upload=10 * _TB))
    labels = [label for label, _ in items]
    assert "魔力值" not in labels, "没有魔力值时不该出现这一项"
    assert "上传" in labels


def test_account_css_covers_every_class_used():
    """
    详情页账号区用到的每个类名都要有 CSS 规则。

    类名拼错不报错，只让那块**退化成无样式文本**——读者看到的是「上传49.81T」
    连在一起，没有任何迹象说明这是 bug。这类缺陷只有对照清单才查得出。
    """
    from plugins.v3.ptrulekeeper.page import _PAGE_CSS

    for name in ("ptrk-account", "ptrk-account__item", "ptrk-account__k"):
        assert f".{name}" in _PAGE_CSS, f"CSS 里没有 .{name} 的规则"


def test_account_items_do_not_wrap_inside_a_pair():
    """
    一对之内的标签与值不许各自折行。

    中文在 flex 里的最小内容宽度是「一个字」，容器一窄就把「做种体积」
    压成四行单字——用户看到的是一列竖排的汉字。修法是标签 nowrap +
    可伸缩块 min-width:0，两处都要在 CSS 里。
    """
    from plugins.v3.ptrulekeeper.page import _PAGE_CSS

    block = re.search(r"\.ptrk-account__k\s*\{[^}]*\}", _PAGE_CSS)
    assert block, "找不到 .ptrk-account__k 规则"
    assert "nowrap" in block.group(0), "标签没设 nowrap，窄屏会被压成竖排"

    item = re.search(r"\.ptrk-account__item\s*\{[^}]*\}", _PAGE_CSS)
    assert item, "找不到 .ptrk-account__item 规则"
    assert "min-width: 0" in item.group(0) or "min-width:0" in item.group(0), (
        "成对块没设 min-width:0，flex 默认 auto 会顶成竖排"
    )
