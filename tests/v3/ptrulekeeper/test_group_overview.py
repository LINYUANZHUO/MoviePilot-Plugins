"""
分类总览条（横向分类 + 纵向内容）的契约。

## 这组用例守什么

页面有两处「分类」：站点清单（无规则 / 已齐 / 未加入 MP）、待处理
（账号风险 / 规则待补充 / 可选优化）。改版把它们做成顶部一条等宽三格
（``.ptrk-ov``），下面内容仍纵向排。

横向化只做「分类」，不做「内容」——理由是数量极不均衡：通常一组十几个站、
另外两组各一两个，三列并排会让矮的两列下半截全空，且站点行被压窄到放不下
H&R 与分享率。风险卡更糟：卡里是完整句子，并排后每句折成三四行。

所以这里的断言集中在四件事：

1. 三格的结构与数量正确（含 0 的那格也在——它是「按处理顺序看规模」的一部分）。
2. **说明文字只出现一次**。总览条说了「现在就该处理，可能直接导致封号」，
   下面组标题再说一遍就是同一句话在 200px 内重复。
3. 站点清单的格子数等于**非空组数**（空组不占格：一个「0」占着位置会让人
   以为还没加载完）。
4. 待处理区**无风险时一个节点都不出**（三格全 0 是「伪造的导航」）。
"""

from __future__ import annotations

import pytest

from plugins.v3.ptrulekeeper import page
from plugins.v3.ptrulekeeper.models import (
    Confidence,
    HrMode,
    Report,
    Risk,
    RiskKind,
    RiskLevel,
    SiteRule,
    SiteView,
)


# ------------------------------------------------------------------ 辅助


def _risk(kind, level, domain="a.example", title="某问题"):
    return Risk(
        kind=kind, level=level, site_domain=domain, site_name=domain.split(".")[0],
        title=title, detail="明细一行", suggestion="做点什么",
        dedupe_key=f"{kind.value}:{domain}",
    )


def _view(domain, in_mp=True, has_rule=True):
    rule = None
    if has_rule:
        rule = SiteRule(domain=domain, name=domain.split(".")[0],
                        hr_mode=HrMode.FULL, hr_seed_hours=72,
                        confidence=Confidence.UNVERIFIED)
    return SiteView(domain=domain, rule=rule, in_mp=in_mp)


def _cells(node):
    """取出总览条里的格子：[(数字, 标题, 说明)]。"""
    out = []
    for cell in node.get("content") or []:
        num = title = hint = None
        for child in cell.get("content") or []:
            cls = (child.get("props") or {}).get("class", "")
            if "ptrk-ov__num" in cls:
                num = child.get("text")
            elif "ptrk-ov__title" in cls:
                title = child.get("text")
            elif "ptrk-ov__hint" in cls:
                hint = child.get("text")
        out.append((num, title, hint))
    return out


def _all_texts(blocks):
    """收集树里全部文本：顶层 text 与 props.text 都算。"""
    out = []
    stack = list(blocks)
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        for key in ("text",):
            value = node.get(key)
            if isinstance(value, str) and value:
                out.append(value)
        props = node.get("props") or {}
        if isinstance(props.get("text"), str) and props["text"]:
            out.append(props["text"])
        content = node.get("content")
        if isinstance(content, (list, dict)):
            stack.append(content)
    return out


# ------------------------------------------------------------------ 待处理区


def test_risk_overview_shows_all_three_groups_even_when_zero():
    """
    三格都显示，包括 0。

    与站点清单不同：这里的语义是「按什么顺序处理」。看的是「该动手的有 2 条、
    资料待补有 14 条」这个对比，少一格会被读成「这一类没检查」。
    """
    risks = [
        _risk(RiskKind.LOGIN_DUE, RiskLevel.CRITICAL),
        _risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO, domain="b.example"),
    ]
    node = page._risk_overview(risks)
    cells = _cells(node)

    assert len(cells) == 3, f"期望三格，实际 {len(cells)} 格"

    nums = [c[0] for c in cells]
    titles = [c[1] for c in cells]
    assert nums == ["1", "1", "0"], f"数量不对：{nums}"
    assert titles == ["账号风险", "规则待补充", "可选优化"], f"组名不对：{titles}"


def test_risk_group_hint_appears_exactly_once():
    """
    每句组说明在整页里只出现一次。

    总览条已经写了「补上档案才能判断风险；不补不影响当前账号」，
    下面组标题若再写一遍，用户在 200px 内会读到两句一模一样的话。
    """
    risks = [
        _risk(RiskKind.LOGIN_DUE, RiskLevel.CRITICAL),
        _risk(RiskKind.RULE_INCOMPLETE, RiskLevel.INFO, domain="b.example"),
    ]
    body = page._risk_section(risks)
    texts = "".join(_all_texts(body))

    for _, _, hint, _ in page._RISK_GROUPS:
        assert texts.count(hint) == 1, (
            f"组说明「{hint}」出现 {texts.count(hint)} 次，应当恰好 1 次"
        )


def test_empty_risk_section_has_no_overview():
    """
    无风险时不产出任何节点，包括总览条。

    三格全是「0」会被读成「这三类都没检查」，而这一轮其实是「什么都没问题」。
    上层会给出「本次检查未发现需要处理的问题」，那才是正确的话。
    """
    assert page._risk_section([]) == [], (
        "无风险时仍产出了节点；三格全 0 是伪造的导航"
    )


def test_risk_group_head_does_not_repeat_hint():
    """组标题只做清单锚点，不再带说明。"""
    risks = [_risk(RiskKind.LOGIN_DUE, RiskLevel.CRITICAL)]
    body = page._risk_section(risks)

    heads = [n for n in body
             if isinstance(n, dict)
             and "ptrk-risk-group" in ((n.get("props") or {}).get("class") or "")]
    assert heads, "没有找到风险组标题"
    for head in heads:
        classes = [
            (c.get("props") or {}).get("class", "")
            for c in head.get("content") or []
        ]
        assert not any("__hint" in c for c in classes), (
            "风险组标题里还带着 __hint；说明已移到上方总览条"
        )


# ------------------------------------------------------------------ 站点清单


def test_site_overview_cell_count_equals_non_empty_groups():
    """
    格子数等于非空组数。

    空组不占格：一个「0」占着位置会让人以为还没加载完；而三格里的
    「有规则但未加入 MP 0」尤其容易被读成「这功能没生效」。
    """
    views = [
        _view("a.example", in_mp=True, has_rule=False),
        _view("b.example", in_mp=True, has_rule=True),
        # 第三组（未加入 MP）刻意留空
    ]
    groups = page._site_groups(views)
    assert len(groups) == 2, f"期望两组非空，实际 {[g[0] for g in groups]}"

    node = page._site_group_overview(groups)
    cells = _cells(node)
    assert len(cells) == 2, f"格子数应为 2，实际 {len(cells)}"


def test_site_overview_numbers_match_group_sizes():
    """格子上的数字必须等于该组站点数。"""
    views = [
        _view("a.example", in_mp=True, has_rule=False),
        _view("b.example", in_mp=True, has_rule=True),
        _view("c.example", in_mp=True, has_rule=True),
        _view("d.example", in_mp=False),
    ]
    groups = page._site_groups(views)
    cells = _cells(page._site_group_overview(groups))

    counts = {title: len(items) for title, _, _, items in groups}
    for num, title, _ in cells:
        assert int(num) == counts[title], (
            f"{title} 格子写 {num}，实际 {counts[title]} 个"
        )


def test_both_overviews_share_the_same_class():
    """
    两处总览用同一套类名。

    站点清单与待处理区的分类条如果各写一套 CSS，两处的内边距、字号、
    颜色竖线迟早会不一致——而它们在页面上相距不到一屏，差异一眼可见。
    """
    site_groups = page._site_groups([_view("a.example")])
    site_node = page._site_group_overview(site_groups)
    risk_node = page._risk_overview([_risk(RiskKind.LOGIN_DUE, RiskLevel.CRITICAL)])

    assert (site_node.get("props") or {}).get("class") == \
           (risk_node.get("props") or {}).get("class"), "两处总览的外层类名不一致"

    site_cell = (site_node["content"][0].get("props") or {}).get("class")
    risk_cell = (risk_node["content"][0].get("props") or {}).get("class")
    # 允许颜色修饰不同（--grey vs --error），但基础类必须一致
    assert site_cell.split()[0] == risk_cell.split()[0], (
        f"格子的基础类名不一致：{site_cell} vs {risk_cell}"
    )


def test_overview_css_exists_for_every_class_used():
    """
    每个用到的 ``ptrk-ov__*`` 类名都要有 CSS 规则。

    CSS 是手写字符串，类名拼错不会报错——只会让那一块**退化成无样式文本**。
    这类缺陷只有对照类名清单才查得出。
    """
    from plugins.v3.ptrulekeeper.page import _PAGE_CSS

    used = {"ptrk-ov", "ptrk-ov__cell", "ptrk-ov__num", "ptrk-ov__title", "ptrk-ov__hint"}
    for name in used:
        assert f".{name}" in _PAGE_CSS, f"CSS 里没有 .{name} 的规则"
