"""
页面渲染测试。

这里验证的不是"页面好不好看"，而是**结构有没有说谎**：

1. 风险必须按「要不要现在动手」分组，不能把"还没有规则档案"和"分享率 0.00"
   混在一张表里——那样用户会以为有 50 件事要处理。
2. 站点总表必须按状态分开，"配了 MP 但没规则"要排在最前面，因为那才是风险未知的。
3. 每个折叠组标题上的数字必须和组内实际条数一致。
4. 自定义 CSS 必须全部限定在根类下，否则会污染宿主主界面。

判断这些的前提是：页面结构是数据的一部分，可以被断言。
把它当成"渲染细节"不去测，就会在某次重构后悄悄退化成一个大列表。
"""

from __future__ import annotations

import ast
import re

import pytest

from plugins.v3.ptrulekeeper import page
from plugins.v3.ptrulekeeper.models import (
    CheckinMode,
    Confidence,
    HrMode,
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


def _by_class(blocks: list, cls: str) -> list:
    """
    按类名找节点。

    改版后数字条与标题都改成「原生标签 + 语义类名」而不是 VRow/VCol 嵌套，
    所以按类名定位比按组件名定位稳——类名是这套页面的显式契约。
    """
    found = []
    flat: list = []
    _walk(blocks, flat)
    for node in flat:
        classes = str((node.get("props") or {}).get("class") or "").split()
        if cls in classes:
            found.append(node)
    return found


def _text_of(node: dict) -> str:
    """取节点自身文本（含 props.text）。"""
    for value in (node.get("text"), (node.get("props") or {}).get("text")):
        if isinstance(value, str) and value:
            return value
    return ""


def _panel_titles(blocks: list) -> list:
    """
    取出所有折叠面板的（数量, 标题）。

    标题结构固定为 div.ptrk-panel-title 内含 [数量 chip, 标题文本, 可选 hint]，
    所以按这个形状提取。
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
                classes = str((item.get("props") or {}).get("class") or "").split()
                if "ptrk-panel-title__text" in classes and item.get("text"):
                    texts.append(item.get("text"))
        if chips and texts:
            result.append((chips[0], texts[0]))
    return result


def _risk_group_titles(blocks: list) -> list:
    """
    取出风险分组的（数量, 标题）。

    待处理改成直排后不再有 VExpansionPanelTitle，组头是 div.ptrk-risk-group，
    内含 [标题文本, 数量 chip, hint]。按这个形状提取，与视觉结构一一对应。
    """
    result = []
    for node in _components(blocks):
        cls = str((node.get("props") or {}).get("class") or "").split()
        if "ptrk-risk-group" not in cls:
            continue
        chips, texts = [], []
        for child in node.get("content") or []:
            inner: list = []
            _walk(child, inner)
            for item in inner:
                if item.get("component") == "VChip":
                    chips.append(item.get("text"))
                c = str((item.get("props") or {}).get("class") or "").split()
                if "ptrk-risk-group__title" in c and item.get("text"):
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
    out: list = []
    for node in _components(blocks):
        value = _text_of(node)
        if value:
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
    titles = [t for _, t in _risk_group_titles(page._risk_section(risks))]

    assert "账号风险" in titles
    assert "可选优化" not in titles


def test_empty_action_group_is_not_rendered_but_says_so():
    """
    没有账号风险时，这一组不再渲染（直排后不存在「空面板说明」）。

    **但「没事」必须由别处说出来**：原来靠一个写着「没有账号风险」的空面板，
    那个面板的 46px 标题就是为了放这句话。直排之后这句话没有了落点，
    所以改由顶部锚点的 hint 承担——`_stats_row` 在 action_count 为 0 时
    输出「没有需要马上处理的事」。这条断言守的就是那个替代关系，
    否则「真的没事」会变成「页面上什么都没有」，用户分不清两者。
    """
    risks = [_risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO)]
    blocks = page._risk_section(risks)
    titles = [t for _, t in _risk_group_titles(blocks)]
    assert "账号风险" not in titles

    # 替代落点：锚点 hint 必须在无账号风险时明确说没事
    report = Report(generated_at="2026-12-11 10:00:00",
                    views=[_view("a.com")], risks=risks)
    hero = page._stats_row({"total": 1}, report)
    hints = [n.get("text", "") for n in _by_class(hero, "ptrk-anchor__hint")]
    assert hints and "没有需要马上处理的事" in hints[0]


def test_risk_group_count_matches_actual_cards():
    """
    组头的数字必须等于组内实际卡片数，不能是估算。

    直排后判据比原来强：卡片是页面的直接子节点，可以精确数清，
    不再需要「行数 <= n」这种容忍写法。
    """
    risks = (
        [_risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL, f"c{i}.com") for i in range(3)]
        + [_risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO, f"r{i}.com") for i in range(5)]
    )
    blocks = page._risk_section(risks)
    # 按组头位置切段，数每段里的卡片
    idx = [i for i, n in enumerate(blocks)
           if "ptrk-risk-group" in str((n.get("props") or {}).get("class"))]
    assert len(idx) == 2
    for k, start in enumerate(idx):
        end = idx[k + 1] if k + 1 < len(idx) else len(blocks)
        cards = [n for n in blocks[start:end]
                 if "ptrk-risk" in str((n.get("props") or {}).get("class")).split()]
        count = int(_risk_group_titles([blocks[start]])[0][0])
        assert count == len(cards), f"组头写 {count}，实际 {len(cards)} 张卡"


def test_risk_rendered_as_cards_not_one_big_table():
    """
    风险必须渲染成一条一张卡，不能挤进「级别 | 问题」两列表格。

    两列表格里明细和标题同格，一条风险占三行，十条就成一堵墙；
    卡片版把「哪严重 / 哪个站 / 发生了什么 / 该做什么」拆成四层，
    扫读顺序才是稳定的。
    """
    risks = [_risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL, "x.com")]
    panels = page._risk_section(risks)
    cards = _by_class(panels, "ptrk-risk")
    assert len(cards) == 1
    # 严重级别必须有对应修饰类，颜色才挂得上
    assert "ptrk-risk--critical" in str(cards[0]["props"]["class"])
    # 建议单独一行带箭头
    assert _by_class(cards, "ptrk-risk__act")


def test_risk_cards_are_capped():
    """
    风险卡超过上限时截断并说明。

    直排之后截断比折叠时更要紧：折叠态至少有外壳挡着，直排就是一路铺到底。
    说明文字也必须改口径——原来是「只显示前 N 条」，现在是
    「这一组另有 N 条未列出，共 M 条」，用户才知道自己漏了多少。
    """
    n = page.MAX_RISK_CARDS + 5
    risks = [_risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO, f"r{i}.com")
             for i in range(n)]
    blocks = page._risk_section(risks)
    cards = [x for x in _by_class(blocks, "ptrk-risk")]
    assert len(cards) == page.MAX_RISK_CARDS
    texts = _texts(blocks)
    assert any("另有" in t and str(n - page.MAX_RISK_CARDS) in t for t in texts), (
        f"缺少「另有 N 条」说明，实际文本：{[t[:40] for t in texts]}")


def test_risk_section_has_no_expansion_shell():
    """
    待处理不再套折叠外壳。

    折叠在这里只做了一件事——把最该被读到的内容默认藏起来。守据是
    「待处理区不能出现 VExpansionPanels」：一旦有人为了整齐把风险又包回
    折叠面板，页面高度会立刻涨回 46px/组，而且风险重新变成「要点一下才看得见」。
    """
    risks = [_risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL, "x.com")]
    blocks = page._risk_section(risks)
    kinds = {n.get("component") for n in _components(blocks)}
    assert "VExpansionPanels" not in kinds
    assert "VExpansionPanel" not in kinds


# ---------------------------------------------------------------- 站点分组


def test_sites_split_by_state():
    """站点清单按「已配且有规则 / 已配但无规则 / 未加入 MP」三段分开。"""
    views = [
        _view("ready1.com", in_mp=True, with_rule=True),
        _view("ready2.com", in_mp=True, with_rule=True),
        _view("norule1.com", in_mp=True, with_rule=False),
        _view("notin1.com", in_mp=False, with_rule=True),
    ]
    groups = {title: items for title, _, _, items in page._site_groups(views)}

    assert len(groups["已配 MP 但无规则档案"]) == 1
    assert len(groups["已配 MP 且有规则"]) == 2
    assert len(groups["有规则但未加入 MP"]) == 1


def test_missing_rule_group_comes_first():
    """
    「无规则档案」组排最前面。

    因为它是风险未知——比"规则已核对"更需要用户动手。
    顺序即优先级，页面上第一个看到的就是最该看的。
    """
    views = [
        _view("ready.com", in_mp=True, with_rule=True),
        _view("norule.com", in_mp=True, with_rule=False),
    ]
    titles = [title for title, _, _, _ in page._site_groups(views)]
    assert titles[0] == "已配 MP 但无规则档案"


def test_empty_site_groups_are_skipped():
    """某一类站点为 0 时不渲染那一组。"""
    views = [_view("ready.com", in_mp=True, with_rule=True)]
    titles = [title for title, _, _, _ in page._site_groups(views)]

    assert titles == ["已配 MP 且有规则"]


def test_site_list_is_one_row_per_site():
    """
    站点区必须「一行一站」，不能退回六列大表。

    改版前的样子：三个分组各一张 6 列表（站点/H&R/不登录封号/签到/数据可信度/
    MoviePilot）。20 个站就是 20 行 × 6 列，每列都被压到刚够塞下最长的值，
    眼睛要在列之间来回跳；手机上一行放不下六列，只能横向滑。用户的原话是
    「分类点开都是一大堆站点、查阅观感不方便」。

    现在一行只放「哪个站 / 三条硬要求 / 数据可不可信」，一屏能扫 12~14 个站。
    这条断言挡的是**回退**：以后有人觉得"表格更整齐"又改回去时立即失败。
    """
    views = [
        _view("ready.com", in_mp=True, with_rule=True),
        _view("norule.com", in_mp=True, with_rule=False),
    ]
    blocks = page.build_page(None, {"total": 1}, views)

    # 站点区不能再出现表头为「站点」的表格
    for table in _components(blocks):
        if table.get("component") != "VTable":
            continue
        headers = [th.get("text") for th in _components([table])
                   if th.get("component") == "th"]
        assert "站点" not in headers, \
            f"站点区又退回多列表格了，表头是 {headers}"

    # 每个站一个折叠面板，标题行是 .ptrk-row
    rows = _by_class(blocks, "ptrk-row")
    assert len(rows) == len(views), \
        f"应有 {len(views)} 行站点（一站一个折叠面板），实际 {len(rows)}"


def test_site_list_panels_open_one_at_a_time():
    """
    站点清单一次只展开一个（``multiple: False``）。

    这是「点开一个看一个」的关键：展开另一个时前一个自动收起，用户不会被
    十几块同时摊开的内容淹掉。风险分组仍然允许同时展开多个——那里需要并排
    比对两组，性质不同。
    """
    views = [_view(f"a{i}.com") for i in range(3)]
    blocks = page.build_page(None, {"total": 3}, views)

    panels = [n for n in _components(blocks) if n.get("component") == "VExpansionPanels"]
    # 三个站点、无风险 → 只有站点那一个面板组
    site_groups = [p for p in panels if _by_class([p], "ptrk-row")]
    assert site_groups, "站点清单没有用折叠面板组"
    assert site_groups[0]["props"]["multiple"] is False, \
        "站点清单必须 multiple=False，否则一次摊开一大堆"


def test_no_label_repeated_inside_its_own_value():
    """
    标签里已有的词，值里不能再出现一遍。

    这是**截图核对时才发现**的问题：行内显示成「H&R 全站 H&R 72h」——
    标签是「H&R」，值取自 ``rule.hr_mode.label``，而那个 label 本身就叫
    「全站 H&R」。两边各自都正确，拼在一起才重复；纯读代码看不出来。

    同一行的「封号 90 天」就没有这个问题，因为值里不含「封号」二字。
    这类缺陷的特征是：**只有在最终排版里才成立**，所以判据必须落在拼好的
    字符串上，而不是各自的数据来源上。
    """
    view = _view("dup.com")
    rule = view.rule
    rule.hr_mode = HrMode.FULL
    rule.hr_seed_hours = 72
    rule.login_ban_days = 90

    keys = _by_class(page._site_row(view), "ptrk-row__key")
    pairs = [(k["content"][0]["text"], k["content"][1]["text"]) for k in keys]

    for label, value in pairs:
        assert label not in value, (
            f"标签「{label}」在它自己的值「{value}」里又出现了一遍；"
            f"拼起来是「{label} {value}」，同一个词说了两次"
        )

    # 具体值也要对：全站 H&R 72h，不是「全站 H&R」四个字
    hr = dict(pairs)["H&R"]
    assert "全站" in hr and "72" in hr


def test_open_panel_does_not_repeat_site_name():
    """
    展开后的内容不能重复标题里已有的站名与域名。

    面板展开时标题仍在视野里（它是折叠面板的头，不是被替换掉的）。原来展开区
    第一行又写了一遍域名，叠在标题下面显得像两条互不相干的信息——同样是截图
    才看出来的。判据按索引取位：直接看展开区（VExpansionPanelText）里的文本。
    """
    view = _view("repeat.com")
    panel = page._site_panel(view)

    title, body = panel["content"][0], panel["content"][1]
    assert title["component"] == "VExpansionPanelTitle"
    assert body["component"] == "VExpansionPanelText"

    texts = _texts(body["content"])
    assert "repeat.com" not in texts, (
        "展开区又写了一遍域名；标题行已经显示过，重复会让人以为是另一个字段"
    )
    assert "repeat" not in texts, "展开区又写了一遍站名"


def test_rule_without_profile_does_not_render_empty_requirement_cells():
    """
    无规则档案的站，展开后不画「未查到」空格子。

    原来 ``_reqs(None)`` 会产出三个虚线框，每个都写着「未查到」——而上方
    那条警示（「这个站还没有规则档案」）已经把同一件事说清了。同一句话说四遍，
    占掉半屏，真正的重点（那句话本身）反而被稀释。

    **缺资料不是缺格子，是缺那句解释。**
    """
    view = _view("norule.com", with_rule=False)
    panel = page._site_panel(view)
    body = panel["content"][1]["content"]

    assert not _by_class(body, "ptrk-req"), \
        "无规则档案时不该画硬要求格子，警示条已经说明了"
    assert not _by_class(body, "ptrk-reqs"), "连容器都不该出现"

    # 但警示条必须在——否则这一屏就真的是空的
    alerts = [n for n in _components(body) if n.get("component") == "VAlert"]
    assert alerts, "无规则档案时必须给出解释，不能只是一片空白"
    assert any("还没有规则档案" in (a.get("props") or {}).get("text", "")
               or any("还没有规则档案" in t for t in _texts([a]))
               for a in alerts)


def test_site_row_shows_three_hard_requirements():
    """
    行内摘要只放会直接导致封号或限速的三项：H&R、不登录封号、签到。

    盒子只在站点确有规定时才出现——「没查到盒子规则」不是风险，摆进每一行
    只会让所有站看起来都有问题，真正有规定的那条反而被淹掉。
    """
    view = _view("plain.com")
    view.rule.hr_mode = HrMode.FULL
    view.rule.hr_seed_hours = 72
    view.rule.login_ban_days = 30
    view.rule.checkin = CheckinMode.SCRIPTABLE
    # 盒子没资料：不应该占一格
    view.rule.box_allowed = None

    keys = _by_class(page._site_row(view), "ptrk-row__key")
    labels = [k["content"][0]["text"] for k in keys]
    assert labels == ["H&R", "封号", "签到"], f"行内摘要项目不对：{labels}"

    # 有盒子规定时多一格
    view.rule.box_allowed = False
    keys = _by_class(page._site_row(view), "ptrk-row__key")
    labels = [k["content"][0]["text"] for k in keys]
    assert labels == ["H&R", "封号", "签到", "盒子"]


def test_site_row_marks_missing_as_missing():
    """
    「未查到」必须在行内就标出来，不能显示成空白或「无」。

    空白读起来像「没有要求」，而真实含义是「插件没有这项资料」——两者的后果
    完全相反。所以缺资料的格必须带 ``--missing`` 修饰类，颜色上就能区分。
    """
    view = _view("unknown.com")
    view.rule.hr_mode = None
    view.rule.login_ban_days = None
    view.rule.login_ban_days_sealed = None
    view.rule.login_policy = None
    view.rule.checkin = None

    keys = _by_class(page._site_row(view), "ptrk-row__key")
    missing = [k for k in keys if "ptrk-row__key--missing" in str(k["props"]["class"])]
    assert len(missing) == 3, "三项都没资料，三格都应标成 missing"
    for key in missing:
        assert key["content"][1]["text"] == "未查到"


# ---------------------------------------------------------------- 整页结构


def test_page_puts_numbers_before_details():
    """
    页面前两块必须是数字条与可信度条，不能一上来就是问题列表。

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

    iv = [b for b in blocks if b.get("component") == "div" and "ptrk" in str(b.get("props"))]
    assert iv, "整页必须有一个 .ptrk 根容器"
    root_children = iv[0]["content"]
    assert _by_class(root_children, "ptrk-hero"), "第一块应是数字条"
    hero = _by_class(root_children, "ptrk-hero")[0]
    assert _by_class([hero], "ptrk-metrics"), "数字条里应有四格指标"

    # 判据必须落到**右列内部**，不能是「整页里有 ptrk-trust」，也不能只到
    # 「hero 里有」。_by_class 会递归走整棵树，只要节点还在这页里就找得到；
    # 而 hero 本身是两列网格，把可信度从右列挪成 hero 的第三个子项，它仍然
    # 「在 hero 里」，却会占满一整行、把右侧那一栏顶下去——正是这次想避免的
    # 「可信度自成一整块」。所以要断言的是它挂在 ptrk-hero__right 下面。
    right = _by_class([hero], "ptrk-hero__right")
    assert right, "数字条没有右列容器 ptrk-hero__right"
    assert _by_class(right, "ptrk-trust"), (
        "可信度不在数字条的右列里，又变回了独立的一块"
    )
    direct = {
        cls for b in root_children
        for cls in str((b.get("props") or {}).get("class") or "").split()
    }
    assert "ptrk-trust" not in direct, (
        "可信度跑到了顶层，成了数字条之后的独立一块（原来 131px 那块又回来了）"
    )

    # 明细区在数字之后
    kinds = [b.get("component") for b in root_children]
    assert "VExpansionPanels" in kinds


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


def test_action_bar_explains_rerender_and_cooldown():
    """
    操作栏要讲清「点了之后会发生什么」。

    **本条改版过一次，原因是我此前写错了一个事实。** 原来这条断言要求页面写
    「关掉本窗口再打开才能看到结果」，依据是「JSON 模式没有响应式，宿主代发完
    请求不会重渲染」。实际读宿主前端源码后确认这是错的：
    ``PluginDataDialog.handleAction()`` 在 Vuetify 模式下会重调
    ``loadPluginUIData()``，也就是再发一次 ``GET plugin/page/{id}``，整棵组件树
    重建、数字随之更新。

    错误说明的代价是具体的：用户照着「关窗重开」做了一轮多余操作，看不到变化
    时还会以为插件没生效。所以现在断言的是**正确**的那句话——跑完会刷新，
    进度框转一会儿是正常的。

    另两条说明（摘要冷却、导出范围）不变：它们各自挡掉一轮没必要的排查。
    """
    bar = page._action_bar("PTRuleKeeper")
    notes = [
        n["text"] for n in bar["content"]
        if isinstance(n, dict)
        and (n.get("props") or {}).get("class") == "ptrk-actions__note"
    ]
    assert len(notes) == 3, f"应有 3 条说明，实际 {len(notes)} 条：{notes}"

    joined = " ".join(notes)
    assert "重新拉取本页" in joined, "要说清跑完会自动刷新，用户才不会以为没生效"
    assert "关掉本窗口再打开" not in joined, \
        "这句话是错的：宿主在 action 之后会重拉页面，写它会让用户白做一轮"
    assert "90 秒冷却" in joined, "冷却机制要提前讲清，否则会被当成故障"
    assert "内置预置" in joined and "导出" in joined, "要说明导出不含预置"

    # 纯文本不解析 Markdown，写了 ** 只会露出星号
    assert "**" not in joined, "纯文本里不要用 Markdown 粗体标记"


def test_action_bar_notes_stack_vertically():
    """
    操作栏的三条说明必须**各占整行**，不能并成三列。

    它们讲的是三件不同的事（检查要跑几十秒、摘要 90 秒冷却、导出范围），
    读者是依次读的。并成三列时每列只有 329px、各折 2~3 行（1280px 实测），
    看起来像三张互不相干的卡片，横着扫还容易读串行。

    判据是 ``flex-basis: 100%`` 而不是 ``flex-wrap: wrap``：后者能不能换行
    取决于剩余宽度，是碰运气——宽度足够时三条又并回一行，而且没有任何提示。
    """
    wide = _css_without_media()
    rules = re.findall(r"\.ptrk-actions__note\s*\{([^}]*)\}", wide)
    assert rules, "没有 .ptrk-actions__note 规则"
    body = rules[0]
    assert re.search(r"flex:\s*1\s+1\s+100%", body), (
        f"说明项没有 flex: 1 1 100%，会被挤成多列：{rules[0]!r}"
    )
    assert "min-width:0" in body.replace(" ", ""), (
        "可伸缩块缺 min-width: 0；flex 子项默认 auto，会被内容最小宽度撑开"
    )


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

    anchor = _by_class(row, "ptrk-anchor__value")
    assert anchor and anchor[0]["text"] == "1", "锚点只数账号风险"

    metrics = {m["content"][0]["text"]: m["content"][1]["text"]
               for m in _by_class(row, "ptrk-metric")}
    assert metrics["站点"] == "1"
    assert metrics["待留意"] == "2"
    # 六格等大是旧版的毛病：参考指标只能是四格，不能又铺开成六格
    assert len(metrics) == 4


def test_no_component_outside_host_whitelist():
    """
    页面只使用宿主管线支持过的组件。

    宿主渲染器对未实现组件是静默丢弃的——用了不会报错，只会少一块。
    白名单取自官方 V3 插件（MoviePilot-Plugins/plugins.v3）实际出现过的组件名。
    """
    allowed = {
        # 布局与文本
        "VRow", "VCol", "VForm", "VSwitch", "VTextField", "VTextarea", "VSelect",
        "VLabel", "VIcon", "VSpacer", "VSheet", "VDivider",
        # 容器与反馈
        "VAlert", "VBtn", "VChip", "VCard", "VCardText", "VCardTitle", "VCardItem",
        # 折叠
        "VExpansionPanels", "VExpansionPanel", "VExpansionPanelTitle", "VExpansionPanelText",
        # 表格
        "VTable", "thead", "tbody", "tr", "th", "td",
        # 原生标签与样式
        "div", "span", "b", "style",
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


def test_no_progress_linear():
    """宿主未实现 VProgressLinear，比例只能用分段条自己画。"""
    report = Report(generated_at="2026-12-09 11:00:00", views=[_view("a.com")], risks=[])
    used = {n["component"] for n in _components(
        page.build_page(report, {"total": 2}, report.views))}
    assert "VProgressLinear" not in used


def test_form_conditional_show_uses_host_syntax():
    """
    条件显示必须写成宿主的 Vue 插值语法。

    宿主认的是 ``"show": "{{key}}"``，表达式里直接写 model 键名。0.0.7 之前
    写的是 ``"!!model.notify"``——宿主不认，后果是**条件静默失效**：该隐藏的
    控件一直在，用户填了不生效的配置还以为生效了。

    这不是样式问题，是功能问题，所以按硬门禁钉住：任何 ``show`` 值都必须
    匹配 ``{{...}}``，且里面不能出现 ``model.`` 前缀或 JS 的 ``!!``。
    """
    form = page.build_form()
    checked = 0
    for node in _components(form):
        props = node.get("props") or {}
        if "show" not in props:
            continue
        checked += 1
        expr = props["show"]
        assert re.fullmatch(r"\{\{\s*[^{}]+\s*\}\}", expr), (
            f"show 值必须包在 {{{{ }}}} 里，当前是 {expr!r}"
        )
        inner = expr.strip("{} ").strip()
        assert "model." not in inner, (
            f"表达式里应直接写 model 键名，不要加 model. 前缀：{expr!r}"
        )
        assert "!!" not in inner, f"宿主不支持 JS 的 !! 取反：{expr!r}"

    assert checked >= 2, "表单里应至少有两处条件显示（仅在有风险时通知、摘要周期）"


def test_conditional_show_references_existing_model():
    """条件显示引用的键必须真的在表单里，否则条件永远为假。"""
    form = page.build_form()
    models = {n["props"]["model"] for n in _components(form)
              if isinstance(n.get("props"), dict) and n["props"].get("model")}
    checked = 0
    for node in _components(form):
        expr = (node.get("props") or {}).get("show")
        if not expr:
            continue
        checked += 1
        key = expr.strip("{} ").strip()
        assert key in models, f"show 引用了表单里不存在的键：{key}"

    assert checked >= 2


# ---------------------------------------------------------------- 样式作用域


def test_css_is_scoped_under_root_class():
    """
    页面注入的 CSS 必须全部限定在 .ptrk 下。

    这段样式是 ``{"component": "style"}``，会被插进宿主主文档的 ``<head>``。
    裸选择器（``.v-card`` / ``html`` / ``body`` / ``:root``）一旦出现，就会改到
    整个主程序界面，而且关掉插件对话框后仍然生效。

    这条断言是硬门禁：改样式时如果想让某个规则全局生效，必须先想清楚后果。
    """
    css = page._PAGE_CSS
    # 去掉注释再检查，避免注释里的示例被误判
    body = re.sub(r"/\*.*?\*/", "", css, flags=re.S)

    for selector in re.findall(r"(^|\})\s*([^{}@]+?)\s*\{", body):
        head = selector[1].strip()
        for part in head.split(","):
            part = part.strip()
            if not part:
                continue
            assert part.startswith(".ptrk"), f"裸露选择器会污染主程序：{part}"
            # .ptrk 与其派生类都必须落在根类之下，不能只写 .ptrk-hero
            assert part == ".ptrk" or part.startswith(".ptrk ") \
                or part.startswith(".ptrk-") or part.startswith(".ptrk."), part


def test_css_uses_theme_variables_for_colors():
    """
    颜色必须取宿主 CSS 变量，不能写死色值。

    写死 ``#fff`` / ``#333`` 在深色主题下会瞎（浅底黑字叠在黑底上）。
    RGB 三元组形式 ``rgb(var(--v-theme-error))`` 才能跟着主题走。
    """
    css = page._PAGE_CSS
    hardcoded = re.findall(r"(?<![-#\w])(#[0-9a-fA-F]{3,8})\b", css)
    assert not hardcoded, f"样式里出现写死的色值：{hardcoded}"


def test_style_node_is_first():
    """style 必须排在最前，否则首帧会先闪一下无样式内容。"""
    blocks = page.build_page(None, {}, [])
    assert blocks[0]["component"] == "style"


def test_css_lives_in_styles_module():
    """
    CSS 本体放在 ``styles.py``，``page.py`` 只做转出。

    214 行样式混在组件树代码里时，改样式要在几百行 dict 之间翻找，而且
    看不出「这段 CSS 管哪些类」。搬出去之后 ``page._PAGE_CSS`` 仍然是
    同一份内容（转出别名），所以调用方与既有断言都不受影响。

    这条守卫防的是**回退**：以后往 ``page.py`` 里再写一段几百行的
    样式字符串常量时，这里会失败。
    """
    import inspect

    from plugins.v3.ptrulekeeper import page as page_module
    from plugins.v3.ptrulekeeper import styles as styles_module

    # 页面用的就是 styles 里那份，不是副本
    assert page_module._PAGE_CSS is styles_module.PAGE_CSS, (
        "page._PAGE_CSS 应当是 styles.PAGE_CSS 的别名，而不是另一份拷贝"
    )

    # page.py 里不该再出现超过 60 行的样式字符串常量
    page_src = inspect.getsource(page_module)
    long_strings = [
        node for node in ast.walk(ast.parse(page_src))
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.strip().startswith("/*")
        and node.value.count("\n") > 60
    ]
    assert not long_strings, (
        f"page.py 里又出现了长 CSS 常量（{len(long_strings)} 段），"
        "请放进 styles.py"
    )

    # styles.py 自己也要有实质内容
    assert styles_module.PAGE_CSS.count("\n") > 100, "styles.PAGE_CSS 看起来不完整"


# ---------------------------------------------------------------- 窄屏布局


def _media_blocks() -> list:
    """取出 ``_PAGE_CSS`` 里每个 ``@media`` 块的（条件, 块内 CSS）。

    这里不做通用的 CSS 解析，只按花括号配平切块——够用，且改坏了会立刻
    在下面的断言里露出来。
    """
    css = re.sub(r"/\*.*?\*/", "", page._PAGE_CSS, flags=re.S)
    blocks: list = []
    for match in re.finditer(r"@media([^{]+)\{", css):
        depth, start = 1, match.end()
        i = start
        while i < len(css) and depth:
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
            i += 1
        blocks.append((match.group(1).strip(), css[start:i - 1]))
    return blocks


def test_narrow_screen_media_query_exists():
    """必须有窄屏分支：宿主弹窗在 <960px 时全屏单列，宽屏那套排布必须让位。"""
    conditions = [cond for cond, _ in _media_blocks()]
    assert any("max-width" in cond for cond in conditions), \
        "没有窄屏媒体查询，手机宽度下站点行会被挤成一字一行"


def _css_without_media() -> str:
    """取出 ``_PAGE_CSS`` 里所有 ``@media`` 块**之外**的部分。

    「宽屏写了什么」不能用全局 ``re.findall`` 判断：媒体查询里的同名规则
    会一起被抓出来，于是「宽屏压到 34、窄屏还给 44」两条互相冒名，
    改坏任意一边都可能被另一边掩盖。
    """
    css = re.sub(r"/\*.*?\*/", "", page._PAGE_CSS, flags=re.S)
    parts: list = []
    pos = 0
    for match in re.finditer(r"@media[^{]+\{", css):
        parts.append(css[pos:match.start()])
        depth, i = 1, match.end()
        while i < len(css) and depth:
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
            i += 1
        pos = i
    parts.append(css[pos:])
    return "\n".join(parts)


def _panel_title_min_height(body: str):
    """从一段 CSS 里取 ``.ptrk .v-expansion-panel-title`` 的 min-height 数值。

    取不到返回 ``None``——让断言自己决定「没写」算不算失败，而不是在这里
    抛异常把失败伪装成错误。
    """
    rules = re.findall(r"\.ptrk\s+\.v-expansion-panel-title\s*\{([^}]*)\}", body)
    for rule in rules:
        hit = re.search(r"min-height:\s*(\d+)px", rule)
        if hit:
            return int(hit.group(1))
    return None


def test_narrow_screen_panel_keeps_touch_target():
    """
    宽屏面板标题压到 34px，窄屏必须还给触摸下限。

    这是本轮改动里**最容易顺手改坏**的一处。宽屏把 46px 压到 34px，是为了把
    20 个站从 1080px 压到 800px —— 鼠标点击不吃 44px 的触摸标准，压得有理。
    但同一份 CSS 也服务手机：34px 高的行，手指很容易点开相邻的站。

    判据只能落在 CSS 上。组件树里宽窄两档**完全一样**（都是同一个
    ``VExpansionPanelTitle``），树上看不出区别，唯一的区别是媒体查询——所以
    这类回归在树断言里永远绿，只有截图或这条断言能抓到。

    「一样」也要防：两边都写 34px 时窄屏等于没恢复，所以除了要求窄屏是 44，
    还要求它**不等于**宽屏那个值。
    """
    wide = _css_without_media()
    narrow = "\n".join(body for cond, body in _media_blocks() if "max-width" in cond)
    assert narrow, "没有窄屏媒体查询"

    wide_h = _panel_title_min_height(wide)
    narrow_h = _panel_title_min_height(narrow)

    assert wide_h == 34, (
        f"宽屏面板标题 min-height 是 {wide_h}，应为 34；"
        "46px 是 Vuetify 默认值，占页面高度 57%，不压下来就没法把清单缩到一屏"
    )
    assert narrow_h is not None, (
        "窄屏没给 .ptrk .v-expansion-panel-title 写 min-height，"
        "34px 会一路继承到手机上——手指点击与鼠标点击不是一个标准"
    )
    assert narrow_h >= 44, (
        f"窄屏面板标题 min-height 是 {narrow_h}px，低于 44px 的触摸下限，"
        "手机上容易点开相邻的站"
    )
    assert narrow_h != wide_h, (
        f"宽窄两档都是 {narrow_h}px，窄屏等于没恢复触摸下限"
    )


def test_narrow_screen_keys_wrap_to_own_line():
    """
    窄屏下三条硬要求必须整块换到下一行。

    宽屏那套是「硬要求靠右」。在 287px 的容器里放不下：站名 ``nowrap`` 要
    约 90px，三条硬要求加起来约 210px，留给它们的不到 100px，标签会被压成
    一字一行（CJK 最小内容宽度就是 1 个汉字）。换行后每段拿到整行宽度，
    读起来是「站名 / 要求」两行，正是手机上的扫读习惯。

    判据必须是 ``flex-basis: 100%``：只写 ``flex-wrap: wrap`` 不够——能不能
    换行取决于具体剩余宽度，是「碰运气」；``flex-basis: 100%`` 才是确定让它
    独占一行。
    """
    narrow = [body for cond, body in _media_blocks() if "max-width" in cond]
    assert narrow, "没有窄屏媒体查询"
    joined = "\n".join(narrow)

    rules = re.findall(r"\.ptrk-row__keys\s*\{([^}]*)\}", joined)
    assert rules, "窄屏下没给 .ptrk-row__keys 任何规则，硬要求会被挤成一字一行"
    body = rules[0].replace(" ", "")
    assert "flex-basis:100%" in body, (
        f"窄屏下 .ptrk-row__keys 没有 flex-basis: 100%，实际声明是 {rules[0]!r}；"
        "只靠 flex-wrap 能不能换行要看剩余宽度，不可靠"
    )
    # 靠右的 margin 必须清掉，否则换行后这一块仍然右对齐，左边空一大截
    assert "margin-left:0" in body, \
        "窄屏下没清掉 margin-left: auto，换行后硬要求会贴右边缘"


def test_narrow_screen_domain_is_not_truncated():
    """
    窄屏下域名必须允许换行，不能被省略号截掉。

    宽屏给域名加了 ``text-overflow: ellipsis``：它和站名挤在同一行，截断是
    必要的取舍。窄屏下域名与站名同一行但仍可折行，此时**截断只会丢信息**——
    ``pt.example.com`` 和 ``pt.example.co`` 看起来一样，而这个站的域名恰恰
    是用户去 MP 里找它的唯一依据。

    注意本条**只要求「可以换行」，不要求「强行换行」**。早先窄屏写的是
    ``flex-basis: 100%``，于是域名独占一整行——而站名通常只有 3~8 个字符
    （pt / hdsky / lemonhd），373px 的容器里「站名 + 域名」完全放得下。
    那一行是白占的：20 个站 20 行、约 500px，实测窄屏总高从 2906 涨到 3343。
    """
    narrow = [body for cond, body in _media_blocks() if "max-width" in cond]
    joined = "\n".join(narrow)

    rules = re.findall(r"\.ptrk-row__domain\s*\{([^}]*)\}", joined)
    assert rules, "窄屏下没给 .ptrk-row__domain 规则，长域名会被省略号截掉"
    body = rules[0].replace(" ", "")
    assert "text-overflow:clip" in body or "text-overflow:initial" in body, (
        f"窄屏下域名仍然用省略号截断（声明：{rules[0]!r}），"
        "截断后两个不同的域名看起来一样，而它是用户去 MP 里找站的唯一依据"
    )
    assert "white-space:normal" in body, \
        "窄屏下域名仍然 nowrap，长域名会顶出容器"

    # 但不能反过来强行让它独占一行：flex-basis:100% 会让每站多一行
    assert "flex-basis:100%" not in body, (
        "窄屏下域名被强行推到独立一行；站名只有 3~8 个字符，"
        "这一行是白占的（20 个站 = 约 500px）"
    )
    # 断言用正则而不是 replace(" ","") 后的字面量：多值简写（flex: 0 1 auto）
    # 里的三个值之间是空格，去掉所有空格后会粘成 01auto，读的人很难看出
    # 这条断言到底在找什么。
    assert re.search(r"flex:\s*0\s+1\s+auto", rules[0]), (
        f"窄屏下域名应可伸缩（flex: 0 1 auto），实际声明是 {rules[0]!r}"
    )


def test_site_list_does_not_overflow_narrow():
    """
    站点清单在窄屏下不能出现横向溢出源。

    ``.ptrk-row`` 是 ``display: flex`` + ``flex-wrap: wrap``，它的子项
    ``min-width`` 默认是 ``auto``——**内容的最小宽度**。中文标签的最小宽度是
    1 个汉字，域名的最小宽度是整个域名（不换行时）。所以只要有一个子项没把
    ``min-width`` 放开，整行就会被撑到比容器宽，页面上表现为一条横向滚动条。

    这里断言的是「最小宽度已被放开」这一件事，而不是去猜具体数值：数值会随
    字号与内容变，语义不会。
    """
    css = re.sub(r"/\*.*?\*/", "", page._PAGE_CSS, flags=re.S)

    # 行容器本身不能禁止换行
    row = re.findall(r"\.ptrk-row\s*\{([^}]*)\}", css)
    assert row, "没有 .ptrk-row 规则"
    assert "flex-wrap:wrap" in row[0].replace(" ", ""), \
        ".ptrk-row 必须允许换行，否则窄屏下会被子项顶宽"

    # 可伸缩的文字块必须显式把 min-width 设成 0
    for cls in ("ptrk-row__domain", "ptrk-row__none"):
        rules = re.findall(r"\." + cls + r"\s*\{([^}]*)\}", css)
        assert rules, f"没有 .{cls} 规则"
        joined = " ".join(r.replace(" ", "") for r in rules)
        assert "min-width:0" in joined, (
            f".{cls} 没设 min-width: 0；flex 子项默认 min-width: auto，"
            "会被内容最小宽度（一个汉字或整个域名）撑开"
        )


def test_narrow_screen_hero_uses_minmax_zero():
    """
    窄屏单列必须写 ``minmax(0, 1fr)``，不能写 ``1fr``。

    ``1fr`` 等价于 ``minmax(auto, 1fr)``，下限是**内容的最小宽度**。
    这里的内容最小宽度由四个指标卡决定，实测 453px，于是单列被撑到 453px，
    在 403px 的容器里横向溢出 50px——页面上就是一条横向滚动条。
    只有把下限显式写成 0，列宽才会真正跟着容器收缩。
    """
    narrow = [body for cond, body in _media_blocks() if "max-width" in cond]
    joined = "\n".join(narrow)
    hero = re.findall(r"\.ptrk-hero\s*\{([^}]*)\}", joined)
    assert hero, "窄屏分支里没有管 .ptrk-hero 的规则"
    assert "minmax(0,1fr)" in hero[0].replace(" ", ""), \
        "窄屏 hero 用了 1fr，会被内容最小宽度撑出横向滚动"


def test_build_page_has_single_exit():
    """
    ``build_page()`` 必须只有一个出口，且走 ``_page()``。

    这是一条**真实回归**留下的守卫：曾经有一个「单站详情模式」分支自己拼了
    ``[_node(ROOT_CLASS, ...)]``，漏掉 style 节点，于是主表页正常、点进单站后
    整页无样式（hero 退化成裸文字流）。因为不报错、也不影响其它页面，只能靠
    对比截图发现。

    那个分支后来被查出是**死代码**——``__init__.py`` 调 ``build_page()`` 时
    从来没传 ``detail_domain``，所以 ``if detail_domain:`` 永远不成立。折叠清单
    方案里也不再有「跳转到一个独立详情页」这回事（展开就是详情）。所以这次
    连同参数一起删掉了；这条守卫改成防止**第二个出口**再次出现。

    用 AST 而不是文本匹配：``return _page(root)`` 在源码里出现一次还是两次，
    正则很容易被注释和字符串骗过。
    """
    import inspect

    tree = ast.parse(inspect.getsource(page.build_page))
    returns = [n for n in ast.walk(tree) if isinstance(n, ast.Return)]
    assert len(returns) == 1, (
        f"build_page() 有 {len(returns)} 个 return；多出口时很容易有一个漏掉 "
        f"style 节点，结果是那个分支的页面完全没有样式"
    )
    call = returns[0].value
    assert isinstance(call, ast.Call) and getattr(call.func, "id", "") == "_page", \
        "唯一的 return 必须走 _page()（它会带上 style 节点）"

    # 参数也不能留着：留着就会有人以为它能用，而它从来没有被传过
    assert "detail_domain" not in inspect.signature(page.build_page).parameters, \
        "detail_domain 是死参数（宿主从不传它），不要把「跳详情页」那套再加回来"


# ---------------------------------------------------------------- 数字一致性


def _stat_values(blocks: list) -> dict:
    """
    从顶部数字条里取出「标签 -> 数值」。

    数字条的结构是 .ptrk-metric 内 [名称, 数值, 可选说明]，
    锚点单独一个 .ptrk-anchor__value。
    """
    result = {}
    for node in _by_class(blocks, "ptrk-metric"):
        items = node.get("content") or []
        if len(items) >= 2:
            result[items[0].get("text")] = items[1].get("text")
    anchor = _by_class(blocks, "ptrk-anchor__value")
    if anchor:
        result["需立即处理"] = anchor[0]["text"]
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
    groups = page._site_groups(views)
    counts = {title: len(items) for title, _, _, items in groups}
    assert counts["已配 MP 但无规则档案"] == 4


def test_header_site_count_splits_mp_and_library():
    """
    「站点」这一格要交代清楚有多少在 MP、多少只在规则库。

    原来 hint 写死"MoviePilot 中的"，但这个数其实把"有规则但未入 MP"
    也算了进去。用户去 MP 里数会对不上，然后开始不信这一页。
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
    主锚点必须是「需立即处理」，并且是整页唯一被放大的数字。

    六个数字一样大等于六个都不重要。现在锚点独立成一个色块，
    参考指标四格统一字号，层级差由布局而不是字号硬撑。
    """
    risks = [_risk(RiskKind.LOGIN_DUE, RiskLevel.CRITICAL, f"a{i}.com") for i in range(3)]
    report = Report(generated_at="2026-12-09 11:00:00",
                    views=[_view("a.com")], risks=risks)
    blocks = page.build_page(report, {"total": 1}, report.views)

    hero = _by_class(blocks, "ptrk-hero")
    assert hero, "顶部必须是锚点 + 指标的二维布局"
    anchor = _by_class(hero, "ptrk-anchor__value")[0]
    assert anchor["text"] == "3"
    # 有账号风险时不能挂"没事"的修饰类，否则色块会变绿
    assert "ptrk-anchor--clear" not in str(_by_class(hero, "ptrk-anchor")[0]["props"]["class"])


def test_hero_turns_clear_when_no_action_risk():
    """没有账号风险时锚点转绿并明说"没有需要马上处理的"，不能只显示 0。"""
    report = Report(generated_at="2026-12-09 11:00:00", views=[_view("a.com")],
                    risks=[_risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO)])
    blocks = page.build_page(report, {"total": 1}, report.views)

    hero = _by_class(blocks, "ptrk-hero")
    anchor_box = _by_class(hero, "ptrk-anchor")[0]
    assert "ptrk-anchor--clear" in str(anchor_box["props"]["class"])
    assert any("没有需要马上处理的" in t for t in _texts(anchor_box))


def test_empty_risk_section_is_empty_list():
    """
    完全没有风险时不产出任何组头（直排后不存在「空组徽标」这回事）。

    改版前空组用一个 ✓ 徽标的空面板表示「没事」，那是对的——否则用户
    分不清「真的没事」和「插件没检查」。直排后那个面板连同 46px 标题一起
    消失了，所以「没事」改由 build_page 的整块提示与锚点 hint 承担，
    这里只守「不产出伪造的组头」。
    """
    assert page._risk_section([]) == []


# ---------------------------------------------------------------- 可信度条


def test_trust_meter_reports_ratio_not_just_counts():
    """
    可信度条必须直接给出比例，而不是让人自己比两个数。

    「已核对 5 / 共 10」需要心算；「50% 原文已核对」一眼就知道。
    """
    stats = {"total": 10, "by_confidence": {"verified": 5, "unverified": 5}}
    strip = page._trust_strip(stats)

    texts = _walk_texts(strip) + [strip["props"].get("aria-label", "")]
    assert any("50%" in t for t in texts), texts


def test_trust_segments_match_counts():
    """分段条的宽度之和必须等于 100%，否则比例是错的。"""
    stats = {"total": 10, "by_confidence": {"verified": 6, "unverified": 3, "stale": 1}}
    strip = page._trust_strip(stats)

    segs = [n for n in _components([strip])
            if "ptrk-trust__seg" in str((n.get("props") or {}).get("class"))]
    widths = [float(re.search(r"width:([\d.]+)%", s["props"]["style"]).group(1)) for s in segs]
    assert len(widths) == 3
    assert abs(sum(widths) - 100.0) < 0.01


def test_trust_meter_never_green_when_mostly_unverified():
    """
    绝大多数规则未核对时，页面不允许给"可信度良好"。

    一个 80% 未核对的规则库如果显示绿色结论，用户会以为数据靠得住，
    这比不显示更危险。
    """
    stats = {"total": 10, "by_confidence": {"verified": 1, "unverified": 9}}
    strip = page._trust_strip(stats)
    verdicts = [n for n in _walk_texts(strip) if "可信度良好" in n]
    assert not verdicts
    assert any("多数未核对" in t for t in _walk_texts(strip))


def test_trust_strip_empty_library_is_idle_not_success():
    """规则库为空时不能显示绿色：没有数据不等于数据很好。"""
    strip = page._trust_strip({"total": 0})
    assert any("还没有任何规则" in t for t in _walk_texts(strip))
    assert not any("良好" in t for t in _walk_texts(strip))


def test_trust_strip_incomplete_is_not_a_third_slice():
    """
    「缺关键信息」不能混进比例条那几个数字里。

    ``incomplete_count`` 数的是「规则文本缺字段」，它与「已核对 / 未核对」
    **正交**：一条未核对的规则同样可能是完整的。但原来它和那两个数字并排、
    字号字重一模一样，读起来就是「已核对 17 + 未核对 7 + 缺信息 6」——
    17+7+6=30 而总数是 24，用户会开始怀疑哪一组数字是错的。

    判据落在**类名**上：它必须是 aside 而不是 item。类名决定了它是
    「图例的一项」还是「一句补充」，也就是用户会不会拿它去参与加法。
    """
    strip = page._trust_strip({
        "total": 24,
        "by_confidence": {"verified": 17, "unverified": 7},
        "incomplete_count": 6,
    })
    asides = _by_class([strip], "ptrk-trust__aside")
    assert asides, "「缺关键信息」没有独立的类名，会被当成比例条的一项"
    text = _text_of(asides[0])
    assert "6" in text
    # 「另有」是让它读起来像补充而不是一项的关键词
    assert "另有" in text, f"读起来仍像并列的一项：{text!r}"

    # 而且它不能同时出现在 item 里
    items = _by_class([strip], "ptrk-trust__item")
    assert not any("缺" in _text_of(i) or "缺" in str(_walk_texts(i))
                   for i in items), "同一个数字既在 aside 又在 item 里"


def test_site_row_state_chip_has_single_auto_margin():
    """
    站点行里**只能有一个** ``margin-left: auto``。

    这是截图才发现的一处：``.ptrk-row__keys`` 和 ``.ptrk-row__state``
    曾经各带一个 auto，两个 auto 会平分剩余空间 —— 硬要求被推到行中间、
    状态码贴到行尾，中间空出半行宽（1280px 下实测 470px）。页面看起来像
    「右边掉了一块」。

    更麻烦的是**两种行落点不一致**：无规则的行只有一句话 + 状态码，
    状态码停在 x≈354；有规则的行停在 x≈1259。同一张清单里两个落点，
    扫读时视线每行都要重找一次。

    判据用 CSS 原文：``auto`` 出现在几个类上就数几个。组件树上看不出
    任何区别——两边都是「一句话 + 一个 chip」。
    """
    css = re.sub(r"/\*.*?\*/", "", page._PAGE_CSS, flags=re.S)
    wide = _css_without_media()

    def has_auto(cls: str) -> bool:
        for rule in re.findall(r"\." + cls + r"\s*\{([^}]*)\}", wide):
            if re.search(r"margin-left:\s*auto", rule):
                return True
        return False

    # keys 与 none 是**互斥的两个分支**：有规则的行放 keys，没规则的行放
    # none。同一行只会出现其中一个，所以各带一个 auto 是对的——它俩是同一个
    # 位置的两个候选。真正不能同时出现的是「候选位置」与「状态码」。
    filler = [c for c in ("ptrk-row__keys", "ptrk-row__none") if has_auto(c)]
    assert filler, "内容块没吃剩余空间，状态码不会贴到行尾"
    assert not has_auto("ptrk-row__state"), (
        "状态码自己也写了 margin-left: auto；它和内容块的 auto 会平分剩余空间，"
        "状态码落点随内容长度漂移，同一张清单里两种行尾"
    )

    # 两种行必须共用同一套机制：只有一个 auto 来源，而且都能顶到行尾。
    # 少一个（比如只有 keys 有 auto、none 没有），无规则的行状态码就停在
    # 中间——实测两条行尾相差 835px。
    for cls in ("ptrk-row__keys", "ptrk-row__none"):
        assert has_auto(cls), (
            f".{cls} 没写 margin-left: auto；这一支的行尾会和另一支对不齐"
        )


def test_page_vertical_gap_is_not_uniform():
    """
    ``.ptrk`` 的 ``gap`` 不能是旧那个 14px。

    这一页有 16~20 个子项，统一 14px 就是 15~19 段、合计 210~266px 纯空白，
    比整个顶部数字条（129px）还高。而真正需要「隔开」的只有区块之间那两三处；
    组头与它自己的卡片之间、面板与面板之间本来就该贴紧。

    改法是把大间距交给区块标题自己（``.ptrk-sec`` 的 margin-top），
    根容器只留一点呼吸感。判据只能落在数值上：组件树里间距是 CSS 的事。
    """
    wide = _css_without_media()
    root = re.findall(r"\.ptrk\s*\{([^}]*)\}", wide)
    assert root, "没有 .ptrk 根容器规则"
    body = root[0].replace(" ", "")
    hit = re.search(r"gap:(\d+)px", body)
    assert hit, f"根容器没写 px 间距：{body!r}"
    gap = int(hit.group(1))
    assert gap <= 8, (
        f"根容器 gap 是 {gap}px；16 个子项会累积出 {gap * 15}px 纯空白，"
        "大间距应该交给 .ptrk-sec 自己"
    )

    sec = re.findall(r"\.ptrk-sec\s*\{([^}]*)\}", wide)
    assert sec, "没有 .ptrk-sec 规则"
    top = re.search(r"margin-top:(\d+)px", sec[0].replace(" ", ""))
    assert top, "区块标题没写 margin-top，换话题的信号就没了"
    assert int(top.group(1)) > gap, (
        f"区块间距（{top.group(1)}px）没有大于组内间距（{gap}px），"
        "区块之间反而不如组内元素之间松"
    )


def _walk_texts(node) -> list:
    """递归收集文本，供可信度条这类局部断言使用。"""
    out: list = []
    flat: list = []
    _walk(node, flat)
    for item in flat:
        value = _text_of(item)
        if value:
            out.append(value)
    return out


# ---------------------------------------------------------------- 提示文案


def test_source_explanation_is_one_short_line():
    """
    数据来源说明压成一行，且长度受控。

    改版前它是一个 VAlert，两行共 59px，占据首屏近十分之一的高度，
    只为解释两个词。现在并进数字条作为脚注，仍是独立节点（.ptrk-hero-note），
    所以「会不会被对话框底部切掉」的旧风险变成「单行是否过长」：
    超过约 60 字在窄屏会折成三行，反而不如原来的两行。
    """
    note = page._source_note()
    assert isinstance(note, str), "说明应当是纯字符串，不再拼组件树"
    assert "原文已核对" in note
    assert len(note) <= 70, f"单行过长会折成多行：{len(note)} 字"

    blocks = page.build_page(None, {}, [])
    notes = _by_class(blocks, "ptrk-hero-note")
    assert notes, "说明必须以 .ptrk-hero-note 存在，否则被静默丢掉"


def test_source_explanation_is_at_the_top():
    """
    数据来源说明必须排在页面**最前面**，紧跟 style 节点。

    这条不是排版偏好，是因果顺序：这段说明解释的是「原文已核对 / 未核对」，
    而这两个词在紧接着的可信度条和站点规则表里反复出现。放在页面底部时，
    用户先读到的是「0% 原文已核对」和一个「未核对」标签，自己形成一个理解
    （多半是「插件觉得这规则不可信」），滚到底部才看到正确释义（是「你还没
    亲自对照过站点原文」，与规则本身对不对无关）——第一印象已经形成，
    说明改变不了判断。

    **判据必须按位置取，不能查「树里存在这个节点」**。原有那条
    ``test_source_explanation_is_split_into_short_lines`` 用
    ``next(a for a in alerts if "原文已核对" in str(a))``，位置挪到底部
    照样通过——移动前我特意跑了一遍全量测试，702 项一条都没失败，
    正说明这类存在性断言对位置改动完全无感。
    """
    blocks = page.build_page(None, {}, [])
    assert blocks[0]["component"] == "style", "style 必须最先"

    # 页面外面还套着一层 .ptrk 根节点（_page() 的固定结构），所以「最上方」
    # 指的是**根节点的前几个子节点**，不是 blocks[1]。这里连根节点结构一起
    # 断言，避免判据自己写错层级还以为在验插件。
    body = blocks[1]
    assert body.get("component") == "div" and (
        (body.get("props") or {}).get("class") == page.ROOT_CLASS), (
        f"第二个节点应当是 .ptrk 根容器，实际是 {body.get('component')!r}"
    )
    children = body.get("content") or []

    # 顺序：hero（数字+可信度） → hero-note（释义） → 其余。
    # **释义必须排在「待处理」与「站点清单」之前**，这是因果顺序：
    # 它解释的那两个词出现在后面每一块里。
    idx_hero = next(i for i, n in enumerate(children)
                    if "ptrk-hero" in str((n.get("props") or {}).get("class")).split())
    idx_note = next(i for i, n in enumerate(children)
                    if "ptrk-hero-note" in str((n.get("props") or {}).get("class")).split())
    assert idx_note == idx_hero + 1, (
        f"释义应紧跟数字条，实际 hero 在 {idx_hero}、释义在 {idx_note}")

    text = _text_of(children[idx_note])
    assert "原文已核对" in text, "紧跟数字条的那行不是来源说明"

    # 还要确认它排在可信度条之前。只断言「第一个是它」不够：将来在它前面
    # 插一个别的东西（比如采集错误提示）时，那条断言会失败但问题未必是
    # 位置错误；而可信度条是个稳定的锚点，两者相对顺序才是真正在意的。
    #
    # 改版后这条相对顺序**在组件树里已经不存在了**：释义不再是独立一段，
    # 它就是数字条下面那一行，而可信度条现在长在数字条右侧——两者是
    # 「上下相邻」而不是「先后出现」。所以判据换成「释义紧跟在数字条之后」，
    # 那才是现在唯一还成立的因果顺序说法（见上一条断言）。
    # 保留这个函数名，是因为它守的东西没变：释义必须让用户在看到
    # 「已核对 71%」的**同一眼**里读到，而不是滚到别处才补上。
    order: list = []
    _walk(blocks, order)
    note_text_idx = next(
        i for i, n in enumerate(order)
        if n.get("props", {}).get("class") == "ptrk-hero-note")
    trust_idx = next(
        i for i, n in enumerate(order) if n.get("props", {}).get("class") == "ptrk-trust")
    assert note_text_idx > trust_idx, (
        "释义应当排在可信度图例之后（同一个视觉块里，紧贴在图例下方），"
        "而不是插在数字与图例之间把它们割开"
    )
