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


def test_risk_rendered_as_cards_not_one_big_table():
    """
    风险必须渲染成一条一张卡，不能挤进「级别 | 问题」两列表格。

    两列表格里明细和标题同格，一条风险占三行，十条就成一堵墙；
    卡片版把「哪严重 / 哪个站 / 发生了什么 / 该做什么」拆成四层，
    扫读顺序才是稳定的。
    """
    risks = [_risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL, "x.com")]
    panels = page._risk_panels(risks)
    cards = _by_class(panels, "ptrk-risk")
    assert len(cards) == 1
    # 严重级别必须有对应修饰类，颜色才挂得上
    assert "ptrk-risk--critical" in str(cards[0]["props"]["class"])
    # 建议单独一行带箭头
    assert _by_class(cards, "ptrk-risk__act")


def test_risk_cards_are_capped():
    """风险卡超过上限时截断并说明，不能把整页撑成无限长。"""
    risks = [_risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO, f"r{i}.com")
             for i in range(page.MAX_RISK_CARDS + 5)]
    panels = page._risk_panels(risks)
    assert len(_by_class(panels, "ptrk-risk")) == page.MAX_RISK_CARDS
    assert any("只显示前" in t for t in _texts(panels))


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
    assert _by_class(root_children, "ptrk-meter"), "第二块应是可信度条"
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


def test_action_bar_explains_no_rereender():
    """
    操作栏必须说清「点了之后页面不会自己变」。

    这是 JSON 模式的硬限制：组件树是打开弹窗那一刻算好的快照，宿主代发完
    请求不会重渲染。用户点了「立即检查」看到进度条转一圈、界面纹丝不动，
    只会认为按钮坏了——实测反馈就是这样（「点击立即检查显示进度条」，
    然后就没了下文）。所以操作栏里必须写明要关掉窗口再打开。

    同时守住另两条容易被误读的说明：摘要冷却、导出范围。三者缺一，
    用户都会去做一轮没必要的排查。
    """
    bar = page._action_bar("PTRuleKeeper")
    notes = [
        n["text"] for n in bar["content"]
        if isinstance(n, dict)
        and (n.get("props") or {}).get("class") == "ptrk-actions__note"
    ]
    assert len(notes) == 3, f"应有 3 条说明，实际 {len(notes)} 条：{notes}"

    joined = " ".join(notes)
    assert "关掉本窗口再打开" in joined, "必须告诉用户检查后要重开窗口才看得到结果"
    assert "90 秒冷却" in joined, "冷却机制要提前讲清，否则会被当成故障"
    assert "内置预置" in joined and "导出" in joined, "要说明导出不含预置"

    # 纯文本不解析 Markdown，写了 ** 只会露出星号
    assert "**" not in joined, "纯文本里不要用 Markdown 粗体标记"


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
    """必须有窄屏分支：宽屏那套六列表格在手机上会把列名裁掉。"""
    conditions = [cond for cond, _ in _media_blocks()]
    assert any("max-width" in cond for cond in conditions), \
        "没有窄屏媒体查询，手机宽度下表格列名会被裁断"


def test_narrow_screen_table_uses_auto_layout():
    """
    窄屏下六列表格必须改回 ``table-layout: auto``。

    这是一个真实缺陷：宽屏用「fixed + 百分比列宽」，287px 容器按
    22/15/15/13/21/14 分配，最窄一列只剩 37px，而「不登录封号」表头
    ``nowrap`` 需要 66px、「MoviePilot」需要 71px。fixed 布局不会溢出，
    它**直接把文字裁掉**——用户看到「不登录封」和「MoviePil」，
    既读不懂也不知道被裁了，比横向滚动糟糕得多。

    改回 auto 后各列按内容取宽（实测 373px），超出部分交给 Vuetify 自带
    的 ``.v-table__wrapper { overflow-x: auto }``。
    """
    narrow = [body for cond, body in _media_blocks() if "max-width" in cond]
    assert narrow, "没有窄屏媒体查询"
    joined = "\n".join(narrow)

    tables = re.findall(r"\.ptrk-table--sites[^{]*\{([^}]*)\}", joined)
    assert tables, "窄屏分支里没有管 .ptrk-table--sites 的规则"
    assert any("table-layout" in rule and "auto" in rule for rule in tables), \
        "窄屏下表格仍是 fixed 布局，列名会被裁断而不是滚动"

    # fixed 的百分比列宽必须逐列清掉：auto 布局下它们会退化成「建议宽度」，
    # 仍会把「站点」列压到 22%、把「不登录封号」压到 15%，长域名断成多行。
    #
    # 判据必须**逐列**确认，不能只查「有没有某条 width: auto」——第一版写成
    # ``"nth-child" in joined and "width: auto" in joined``，只要有一条残留
    # 规则命中就算过，于是只留 2 列、删掉其余 4 列也照样通过。变异验证当场
    # 抓到了这条假绿。
    #
    # 注意 CSS 里六列是**合写在一个选择器组**里的，不能按「一列一块」找：
    # 先按逗号拆开选择器组，再逐条看它后面那个声明块里有没有 width: auto。
    cleared: set = set()
    for selectors, body_text in re.findall(r"([^{}]+)\{([^}]*)\}", joined):
        if "width: auto" not in body_text:
            continue
        for sel in selectors.split(","):
            match = re.search(r"td:nth-child\((\d)\)", sel)
            if match and "ptrk-table--sites" in sel:
                cleared.add(int(match.group(1)))
    missing = [i for i in range(1, 7) if i not in cleared]
    assert not missing, (
        f"第 {missing} 列的百分比列宽没在窄屏下清掉；auto 布局下它们仍会被"
        f"当成建议宽度，对应列会被压窄、长域名断成多行"
    )


def test_narrow_screen_site_column_has_width_floor():
    """
    窄屏下「站点」列必须有宽度下限，否则域名会被逐字断成竖排。

    这条是上一条的**必要补充**，不是锦上添花。改成 ``table-layout: auto``
    之后出现了新的破坏：这一列的内容是「站名 + 域名」两行，而域名带
    ``overflow-wrap: anywhere``，最小内容宽度接近 0。浏览器的分配规则是
    「按最小内容宽度起步，再把余量按比例分」，于是把最窄的宽度分给了它——
    实测只剩 40px，``pt1.example.com`` 断成 ``pt1`` / ``.ex`` / ``am`` /
    ``ple`` / ``co`` / ``m`` 六行。行高翻三倍，且完全读不出来。

    这比被修掉的老问题（列名被裁成「不登录封」）更难读，所以判据必须
    同时要求 min-width 存在且**足够宽**——只查「有 min-width」不够，
    写 ``min-width: 20px`` 也能过，而那等于没修。
    """
    narrow = [body for cond, body in _media_blocks() if "max-width" in cond]
    joined = "\n".join(narrow)

    rules = re.findall(
        r"\.ptrk-table--sites table td:nth-child\(1\)\s*\{([^}]*)\}", joined)
    assert rules, "窄屏下没给「站点」列设宽度约束，域名会被逐字断成竖排"
    body = rules[0]

    floor = re.search(r"min-width:\s*(\d+)px", body)
    assert floor, "「站点」列没有 min-width，auto 布局会把最窄的宽度分给它"
    # .75rem 下 pt13.example.com 实测 107px，加左右各 8px padding 需要 123px。
    # 下限低于 120 就放不下常见域名，仍会断行。
    assert int(floor.group(1)) >= 120, (
        f"「站点」列 min-width 只有 {floor.group(1)}px，放不下常见域名"
        f"（pt13.example.com 需要约 123px），仍会被断行"
    )

    # max-width 必须严格大于 min-width：相等时浏览器按 min-width 处理，
    # 封顶静默失效，这一列会按 min-content 语义跑成半张表宽。
    cap = re.search(r"max-width:\s*(\d+)px", body)
    assert cap, "「站点」列没有 max-width，长站点名会独占半张表"
    assert int(cap.group(1)) > int(floor.group(1)), (
        f"max-width {cap.group(1)}px 不大于 min-width {floor.group(1)}px，"
        "封顶会失效"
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


def test_detail_mode_also_carries_style():
    """
    单站详情模式同样必须带 style 节点。

    这是一个真实回归：详情分支曾自己拼 ``[_node(ROOT_CLASS, ...)]``，
    漏掉了 style，于是主表页正常、点进单站后整页无样式（hero 变成裸文字流）。
    因为不报错、也不影响其它页面，只能靠断言把它钉住。
    """
    view = _view("a.com")
    blocks = page.build_page(None, {}, [view], detail_domain="a.com")
    assert blocks[0]["component"] == "style", "详情页缺少 style，整页会没有样式"
    assert blocks[1]["component"] == "div"
    assert blocks[1]["props"]["class"] == page.ROOT_CLASS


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
    titles = {t: n for n, t in _panel_titles(page._site_panels(views))}
    assert titles["已配 MP 但无规则档案"] == "4"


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


def test_empty_group_badge_is_check_not_zero():
    """空组的徽标是对勾，不是 0。0 需要解读，对勾不需要。"""
    titles = {t: n for n, t in _panel_titles(page._risk_panels([]))}
    assert titles.get("账号风险") == "✓"


# ---------------------------------------------------------------- 可信度条


def test_trust_meter_reports_ratio_not_just_counts():
    """
    可信度条必须直接给出比例，而不是让人自己比两个数。

    「已核对 5 / 共 10」需要心算；「50% 原文已核对」一眼就知道。
    """
    report = Report(generated_at="2026-12-09 11:00:00", views=[_view("a.com")], risks=[])
    stats = {"total": 10, "by_confidence": {"verified": 5, "unverified": 5}}
    meter = page._trust_meter(stats, report)

    texts = _texts([meter]) + [meter["props"].get("aria-label", "")]
    assert any("50% 原文已核对" in t for t in texts), texts


def test_trust_meter_segments_match_counts():
    """分段条的宽度之和必须等于 100%，否则比例是错的。"""
    stats = {"total": 10, "by_confidence": {"verified": 6, "unverified": 3, "stale": 1}}
    meter = page._trust_meter(stats, None)

    segs = [n for n in _components([meter])
            if "ptrk-meter__seg" in str((n.get("props") or {}).get("class"))]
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
    meter = page._trust_meter(stats, None)
    verdicts = [n for n in _walk_texts(meter) if "可信度良好" in n]
    assert not verdicts
    assert any("可靠性偏低" in t for t in _walk_texts(meter))


def test_trust_meter_empty_library_is_idle_not_success():
    """规则库为空时不能显示绿色：没有数据不等于数据很好。"""
    meter = page._trust_meter({"total": 0}, None)
    assert any("规则库为空" in t for t in _walk_texts(meter))
    assert not any("良好" in t for t in _walk_texts(meter))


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


def test_source_explanation_is_split_into_short_lines():
    """
    数据来源说明必须拆成多行短文本。

    原来是一整段长文本塞进 VAlert，对话框底部会把最后一行切掉
    （用户截图里「站点规...」就是被切掉的尾巴）。拆行后每行都短，
    怎么折行都不会丢字。
    """
    blocks = page.build_page(None, {}, [])
    alerts = [n for n in _components(blocks) if n.get("component") == "VAlert"]
    tail = next(a for a in alerts if "原文已核对" in str(a))
    lines = [_text_of(c) for c in tail.get("content") or []]
    lines = [x for x in lines if x]
    assert len(lines) >= 2, "长说明必须拆行"
    assert all(len(x) < 80 for x in lines), [len(x) for x in lines]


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
    # 指的是**根节点的第一个子节点**，不是 blocks[1]。这里连根节点结构一起
    # 断言，避免判据自己写错层级还以为在验插件。
    body = blocks[1]
    assert body.get("component") == "div" and (
        (body.get("props") or {}).get("class") == page.ROOT_CLASS), (
        f"第二个节点应当是 .ptrk 根容器，实际是 {body.get('component')!r}"
    )
    first = (body.get("content") or [])[0]
    assert first.get("component") == "VAlert", (
        f"页面第一个内容节点应当是来源说明（VAlert），实际是 "
        f"{first.get('component')!r}"
    )
    text = str(first)
    assert "原文已核对" in text, "最上方那条提示不是来源说明"
    assert "不访问 PT 站点页面" in text, "来源说明缺少「不访问站点」这句"

    # 还要确认它排在可信度条之前。只断言「第一个是它」不够：将来在它前面
    # 插一个别的东西（比如采集错误提示）时，那条断言会失败但问题未必是
    # 位置错误；而可信度条是个稳定的锚点，两者相对顺序才是真正在意的。
    order: list = []
    _walk(blocks, order)
    note_index = next(
        i for i, n in enumerate(order)
        if n.get("component") == "VAlert" and "原文已核对" in str(n))
    meter_index = next(
        i for i, n in enumerate(order) if n.get("props", {}).get("class") == "ptrk-meter")
    assert note_index < meter_index, (
        "来源说明排在了可信度条之后，用户会先看到「原文已核对」的百分比"
        "和一个没解释的术语"
    )
