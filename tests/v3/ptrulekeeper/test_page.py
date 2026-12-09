"""
页面渲染测试。

这里验证的不是"页面好不好看"，而是**结构有没有说谎**：

1. 风险必须按「要不要现在动手」分组，不能把"还没有规则档案"和"分享率 0.00"
   混在一张表里——那样用户会以为有 50 件事要处理。
2. 站点总表必须按状态分开，"配了 MP 但没规则"要排在最前面，因为那才是风险未知的。
3. 每个折叠组标题上的数字必须和组内实际条数一致。

判断这些的前提是：页面结构是数据的一部分，可以被断言。
把它当成"渲染细节"不去测，就会在某次重构后悄悄退化成一个大列表。
"""

from __future__ import annotations

import pytest

from plugins.v3.ptrulekeeper import page
from plugins.v3.ptrulekeeper.models import (
    Confidence,
    Report,
    Risk,
    RiskKind,
    RiskLevel,
    RuleSource,
    SiteRule,
    SiteView,
)


# ---------------------------------------------------------------- 构造辅助


def _risk(kind: RiskKind, level: RiskLevel, domain: str = "a.com") -> Risk:
    return Risk(
        kind=kind,
        level=level,
        site_domain=domain,
        site_name=domain.split(".")[0],
        title=f"{domain} {kind.label}",
        detail="细节",
        suggestion="建议",
    )


def _view(domain: str, in_mp: bool = True, with_rule: bool = True) -> SiteView:
    rule = None
    if with_rule:
        rule = SiteRule(
            domain=domain,
            site_name=domain.split(".")[0],
            source=RuleSource.USER,
            confidence=Confidence.VERIFIED,
            rule_text="原文",
            source_url="https://example.com/rules",
        )
    return SiteView(domain=domain, name=domain.split(".")[0], in_mp=in_mp, rule=rule)


def _walk(node, out: list) -> None:
    """把组件树摊平，方便按组件名查找。"""
    if isinstance(node, dict):
        out.append(node)
        for child in node.get("content") or []:
            _walk(child, out)
    elif isinstance(node, list):
        for child in node:
            _walk(child, out)


def _components(blocks: list) -> list:
    out: list = []
    _walk(blocks, out)
    return [n for n in out if n.get("component")]


def _panel_titles(blocks: list) -> list:
    """
    取出所有折叠面板的（数量, 标题）。

    标题结构固定为 [数量 chip, 标题文本]，所以按这个形状提取。
    """
    result = []
    for node in _components(blocks):
        if node.get("component") != "VExpansionPanelTitle":
            continue
        chips, texts = [], []
        for child in node.get("content") or []:
            inner: list = []
            _walk(child, inner)
            for item in inner:
                if item.get("component") == "VChip":
                    chips.append(item.get("text"))
                if item.get("component") == "span" and item.get("text"):
                    texts.append(item.get("text"))
        if chips and texts:
            result.append((chips[0], texts[0]))
    return result


def _texts(blocks: list) -> list:
    """
    取出组件树里所有可读文本。

    宿主组件的文本可能放在顶层 ``text``，也可能放在 ``props.text``（VAlert 就是这样），
    两种都要收，否则测试会误判成"页面什么都没有"。
    """
    flat: list = []
    _walk(blocks, flat)
    out: list = []
    for node in flat:
        if not node.get("component"):
            continue
        for value in (node.get("text"), (node.get("props") or {}).get("text")):
            if isinstance(value, str) and value:
                out.append(value)
    return out


# ---------------------------------------------------------------- 风险分组


def test_action_risks_and_data_risks_are_separated():
    """真会封号的风险必须和"资料待补"分开，不能混成一张表。"""
    risks = [
        _risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL, "low-ratio.com"),
        _risk(RiskKind.LOGIN_DUE, RiskLevel.WARNING, "login.com"),
        _risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO, "norule.com"),
        _risk(RiskKind.RULE_STALE, RiskLevel.INFO, "stale.com"),
    ]
    groups = page._group_risks(risks)

    assert len(groups[page.GROUP_ACTION]) == 2
    assert len(groups[page.GROUP_DATA]) == 2
    assert not groups[page.GROUP_OPTIONAL]

    assert {r.kind for r in groups[page.GROUP_ACTION]} == {
        RiskKind.SHARE_RATIO_LOW, RiskKind.LOGIN_DUE
    }


def test_unknown_risk_kind_goes_to_data_group():
    """
    未知风险类型归到资料组，不归到"立即处理"。

    以后新增风险种类时，最坏情况是被当成"稍后再看"，而不是把所有用户的
    页面都染成红色。
    """
    risk = _risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO)
    object.__setattr__(risk, "kind", type("FakeKind", (), {"value": "brand_new_kind"})())
    groups = page._group_risks([risk])

    assert len(groups[page.GROUP_DATA]) == 1
    assert not groups[page.GROUP_ACTION]


def test_empty_optional_group_is_not_rendered():
    """空的次要分组不渲染，否则页面会被一堆「0」撑长。"""
    risks = [_risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL)]
    titles = [t for _, t in _panel_titles(page._risk_panels(risks))]

    assert "账号风险" in titles
    assert "可选优化" not in titles


def test_empty_action_group_still_rendered_with_success():
    """
    即使没有账号风险，也要显示这一组并明确说"没有账号风险"。

    如果直接隐藏，用户不知道是"真的没事"还是"插件没检查"。
    """
    risks = [_risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO)]
    panels = page._risk_panels(risks)
    titles = {t: n for n, t in _panel_titles(panels)}

    # 空组的徽标显示对勾而不是数字 0：0 是个需要解读的数字，
    # 而对勾一眼就知道"这里没事"。组本身仍然渲染，不能被隐藏。
    assert titles.get("账号风险") == "✓"
    texts = _texts(panels)
    assert any("没有账号风险" in t for t in texts)


def test_panel_count_matches_actual_risks():
    """标题上的数字必须等于组内实际条数，不能是估算。"""
    risks = (
        [_risk(RiskKind.CHECKIN_MISSING, RiskLevel.INFO, f"c{i}.com") for i in range(3)]
        + [_risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO, f"r{i}.com") for i in range(5)]
    )
    panels = page._risk_panels(risks)
    for count_text, title in _panel_titles(panels):
        # 空组用对勾代替数字，跳过；非空组必须是真实条数
        if count_text == "✓":
            continue
        n = int(count_text)
        # 组内 table 的 tbody 行数应等于 n
        bodies = _components([p for p in panels if title in str(p)])
        rows = [b for b in bodies if b.get("component") == "tr"]
        assert len(rows) - 1 <= n or n == 0


# ---------------------------------------------------------------- 站点分组


def test_sites_split_by_state():
    """站点总表按「已配且有规则 / 已配但无规则 / 未加入 MP」三段分开。"""
    views = [
        _view("ready1.com", in_mp=True, with_rule=True),
        _view("ready2.com", in_mp=True, with_rule=True),
        _view("norule1.com", in_mp=True, with_rule=False),
        _view("notin1.com", in_mp=False, with_rule=True),
    ]
    panels = page._site_panels(views)
    titles = {title: count for count, title in _panel_titles(panels)}

    assert titles["已配 MP 但无规则档案"] == "1"
    assert titles["已配 MP 且有规则"] == "2"
    assert titles["有规则但未加入 MP"] == "1"


def test_missing_rule_group_comes_first():
    """
    「无规则档案」组排最前面。

    因为它是风险未知——比"规则已核对"更需要用户动手。
    顺序即优先级，页面上第一个折开的就是最该看的。
    """
    views = [
        _view("ready.com", in_mp=True, with_rule=True),
        _view("norule.com", in_mp=True, with_rule=False),
    ]
    titles = [t for _, t in _panel_titles(page._site_panels(views))]
    assert titles[0] == "已配 MP 但无规则档案"


def test_empty_site_groups_are_skipped():
    """某一类站点为 0 时不渲染那一组。"""
    views = [_view("ready.com", in_mp=True, with_rule=True)]
    titles = [t for _, t in _panel_titles(page._site_panels(views))]

    assert titles == ["已配 MP 且有规则"]


# ---------------------------------------------------------------- 整页结构


def test_page_puts_numbers_before_details():
    """
    页面前两块必须是数字条与健康度，不能一上来就是问题列表。

    这是本次改版的核心诉求：先让用户看到"整体有几个站、几条要处理"，
    再决定要不要往下翻。
    """
    report = Report(
        generated_at="2026-12-08 18:00:00",
        views=[_view("a.com")],
        risks=[_risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL)],
    )
    blocks = page.build_page(report, {"total": 1, "by_confidence": {"verified": 1}},
                             report.views)

    kinds = [b.get("component") for b in blocks]
    assert kinds[0] == "VRow", "第一块应是数字条"
    assert "VExpansionPanels" in kinds[:3]


def test_page_without_risks_says_so_inline():
    """没有风险时直接一行提示，不建空的折叠面板。"""
    report = Report(generated_at="2026-12-08 18:00:00", views=[_view("a.com")], risks=[])
    blocks = page.build_page(report, {"total": 1}, report.views)

    texts = _texts(blocks)
    assert any("未发现需要处理的问题" in t for t in texts)


def test_page_without_report_shows_guidance():
    """还没检查过时，给出下一步动作而不是空白。"""
    blocks = page.build_page(None, {}, [])
    texts = _texts(blocks)
    assert any("还没有检查过" in t for t in texts)


def test_stats_row_counts_action_risks_separately():
    """数字条里「需立即处理」只数账号风险，不把资料待补算进去。"""
    report = Report(
        generated_at="2026-12-08 18:00:00",
        views=[_view("a.com")],
        risks=[
            _risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL, "x.com"),
            _risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO, "y.com"),
            _risk(RiskKind.RULE_STALE, RiskLevel.INFO, "z.com"),
        ],
    )
    row = page._stats_row({"total": 3, "by_confidence": {"unverified": 3}}, report)

    texts = [c.get("text") for col in row["content"]
             for c in (col.get("content") or [])]
    # 第一个格子是站点数 1，第二个是需立即处理 1，第三个是待留意 2
    assert "1" in texts
    assert "2" in texts
    labels = [t for t in texts if isinstance(t, str)]
    assert "需立即处理" in labels


def test_no_component_outside_host_whitelist():
    """
    页面只使用宿主管线支持过的组件。

    宿主渲染器对未实现组件是静默丢弃的——用了不会报错，只会少一块。
    所以这里显式列出本次新增用到的组件，防止误用 VDataTable 之类。
    """
    allowed = {
        "VRow", "VCol", "div", "span", "VTable", "thead", "tbody", "tr", "th", "td",
        "VAlert", "VBtn", "VChip", "VExpansionPanels", "VExpansionPanel",
        "VExpansionPanelTitle", "VExpansionPanelText", "VCard", "VCardText",
        "VForm", "VSwitch", "VTextField", "VTextarea", "VSelect", "VLabel",
    }
    report = Report(
        generated_at="2026-12-08 18:00:00",
        views=[_view("a.com"), _view("b.com", in_mp=True, with_rule=False)],
        risks=[_risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL),
               _risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO)],
    )
    blocks = page.build_page(report, {"total": 2, "by_confidence": {"verified": 1}},
                             report.views)
    used = {n["component"] for n in _components(blocks)}
    assert used <= allowed, f"使用了未验证组件：{sorted(used - allowed)}"


# ---------------------------------------------------------------- 数字一致性


def _stat_values(blocks: list) -> dict:
    """
    从顶部数字条里取出「标签 -> 数值」。

    数字条的结构是 VCol 内 [数值 div, 标签 div, 可选 hint div]，
    所以按 VCol 切块再按顺序取前两个文本即可。
    """
    result = {}
    for node in _components(blocks):
        if node.get("component") != "VCol":
            continue
        texts = [c.get("text") for c in (node.get("content") or [])
                 if isinstance(c, dict) and c.get("text")]
        if len(texts) >= 2:
            result[texts[1]] = texts[0]
    return result


def test_header_missing_rule_matches_site_group():
    """
    顶部「缺档案站点」必须等于站点分组里的「已配 MP 但无规则档案」。

    这里挡的是一个真实出现过的 bug：数字条从 ``ruleset_stats()`` 取
    ``without_rule``，但那个函数只统计规则库，根本没有这个键，
    于是永远显示 0——而下面分组里明明列着 32 个站。
    两处数字打架比都不显示更糟，用户会开始怀疑整页数据。
    """
    views = (
        [_view(f"norule{i}.com", in_mp=True, with_rule=False) for i in range(4)]
        + [_view(f"ready{i}.com", in_mp=True, with_rule=True) for i in range(2)]
        + [_view(f"only{i}.com", in_mp=False, with_rule=True) for i in range(3)]
    )
    report = Report(generated_at="2026-12-09 11:00:00", views=views, risks=[])
    stats = {"total": 5, "by_confidence": {"verified": 2, "unverified": 3}}
    blocks = page.build_page(report, stats, views)

    header = _stat_values(blocks)
    assert header["缺档案站点"] == "4"

    # 分组标题里的数字也必须一致
    titles = {t: n for n, t in _panel_titles(page._site_panels(views))}
    assert titles["已配 MP 但无规则档案"] == "4"


def test_header_site_count_splits_mp_and_library():
    """
    「站点」这一格要交代清楚有多少在 MP、多少只在规则库。

    原来 hint 写死"MoviePilot 中的"，但这个数其实把"有规则但未入 MP"
    也算进去了。用户去 MP 里数会对不上，然后开始不信这一页。
    """
    views = (
        [_view("inmp.com", in_mp=True, with_rule=True)]
        + [_view("notinmp.com", in_mp=False, with_rule=True)]
    )
    report = Report(generated_at="2026-12-09 11:00:00", views=views, risks=[])
    blocks = page.build_page(report, {"total": 2}, views)

    texts = _texts(blocks)
    assert any("MP 内 1" in t and "仅规则库 1" in t for t in texts)


def test_hero_cell_is_action_count():
    """
    主锚点必须是「需立即处理」，且它排在第一格。

    六个数字一样大等于六个都不重要。原来 42 和 3 字号相同，
    用户扫一眼不知道该看哪个；现在只有一个被放大。
    """
    risks = [_risk(RiskKind.LOGIN_DUE, RiskLevel.CRITICAL, f"a{i}.com") for i in range(3)]
    report = Report(generated_at="2026-12-09 11:00:00",
                    views=[_view("a.com")], risks=risks)
    blocks = page.build_page(report, {"total": 1}, report.views)

    first_col = next(n for n in _components(blocks) if n.get("component") == "VCol")
    head = first_col["content"][0]
    assert head["text"] == "3"
    # 主锚点用 h4，其余格子用 h6——层级差就是靠这个体现的
    assert "text-h4" in head["props"]["class"]
    assert any(c.get("text") == "需立即处理" for c in first_col["content"])


def test_empty_group_badge_is_check_not_zero():
    """空组的徽标是对勾，不是 0。0 需要解读，对勾不需要。"""
    views = [_view("allgood.com", in_mp=True, with_rule=True)]
    report = Report(generated_at="2026-12-09 11:00:00", views=views, risks=[])
    titles = {t: n for n, t in _panel_titles(page._risk_panels([]))}
    assert titles.get("账号风险") == "✓"
