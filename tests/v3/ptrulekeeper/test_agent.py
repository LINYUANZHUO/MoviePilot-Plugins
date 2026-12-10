"""
智能助手工具的行为测试。

## 为什么单独一个文件

``agent.py`` 740 多行、三套工具，此前在 ``tests/v3/`` 里**零引用**：
宿主契约测试（``tests/host/``）只有几条冒烟断言——工具能实例化、能返回
可解析的 JSON、名称不冲突。它们证明不了工具说的话是对的。

这一步很关键：工具的输出直接进模型上下文，模型再转述给用户。工具里
一处语义错，用户听到的就是一句听着很确定、实际没有依据的话，然后照此操作。

## 本文件守的是一条具体的底线

「不知道就说不知道」。具体表现为三个可断言的性质：

1. 未查到 → 返回 ``unknown``，不能是 ``None`` / ``False`` / ``[]``；
2. 汇总为空 → 必须解释这是"没资料"而不是"没要求"，否则模型会编；
3. 定位站点有歧义 → 说找不到，不能猜一个。

第 1 条此前在「盒子」「联盟连坐」上不成立，第 2 条在「分享率」上不成立，
都已修。用例按这些错误行为来写，不是泛泛地测"函数能跑"。
"""

from __future__ import annotations

import json

import pytest

from plugins.v3.ptrulekeeper import agent
from plugins.v3.ptrulekeeper.agent import (
    MAX_RESULTS,
    _concept_distribution,
    _concept_values,
    _fuzzy_concept,
    _pick_view,
    _RuleToolBase,
)
from plugins.v3.ptrulekeeper.models import (
    CheckinMode,
    Confidence,
    HrMode,
    RuleSource,
    SiteRule,
    SiteView,
)

# ---------------------------------------------------------------------- 夹具


def _empty_rule(domain: str = "new.com") -> SiteRule:
    """用户刚加进规则库、什么都没填的那条。"""
    return SiteRule(domain=domain, name="新站", source=RuleSource.USER)


def _full_rule(domain: str = "a.com", name: str = "A站") -> SiteRule:
    """各项都填了的规则，用于确认有值时不会误报 unknown。"""
    return SiteRule(
        domain=domain, name=name,
        hr_mode=HrMode.PARTIAL, hr_seed_hours=24.0,
        seed_min_ratio=1.2, hr_ratio_escape=1.5,
        box_allowed=False, box_note="禁公共代理",
        coalition_risk=True, special_note="连坐注意",
        checkin=CheckinMode.SCRIPTABLE, checkin_note="每日签到",
        login_ban_days=60.0,
        source=RuleSource.USER, confidence=Confidence.VERIFIED,
    )


def _view(rule: SiteRule, name: str = "") -> SiteView:
    return SiteView(domain=rule.domain, name=name or rule.name, rule=rule)


# ---------------------------------------------------------------------- 概念释义


class TestFuzzyConcept:
    """不在字典里的概念必须明确说"没有这个条目"。"""

    def test_mentions_missing_concept(self):
        text = _fuzzy_concept("灌水")
        assert "灌水" in text
        assert "没有" in text

    def test_tells_model_not_to_pass_off_as_plugin_data(self):
        """兜底文案必须要求模型标明这是通用解释。"""
        text = _fuzzy_concept("灌水")
        assert "通用" in text

    def test_all_dictionary_concepts_have_definitions(self):
        """概念字典里的每一条都要有实质内容，不能是空串。"""
        for key, value in agent._CONCEPTS.items():
            assert value.strip(), f"概念「{key}」的定义是空的"


# ---------------------------------------------------------------------- 单站取值


class TestConceptValues:
    """
    ``_concept_values`` 的「未查到」语义。

    核心约束：**每个概念在没资料时都必须返回 ``unknown``**，
    不能返回 ``None`` / ``{}`` / ``{"allowed": None}``。
    后者进模型上下文会被读成一个确定的结论。
    """

    # 「未查到」必须显式标注的概念。这是本文件的中心断言。
    CONCEPTS_REQUIRING_UNKNOWN = (
        "H&R", "封存", "保号", "手动登录", "分享率", "盒子", "联盟连坐", "签到",
    )

    @pytest.mark.parametrize("concept", CONCEPTS_REQUIRING_UNKNOWN)
    def test_empty_rule_yields_unknown(self, concept):
        got = _concept_values(_empty_rule(), concept)
        assert "unknown" in got, (
            f"概念「{concept}」在规则为空时返回了 {got}，"
            "没有 unknown 标记。模型会把它读成一个确定的结论"
        )

    @pytest.mark.parametrize("concept", CONCEPTS_REQUIRING_UNKNOWN)
    def test_unknown_does_not_leak_null_values(self, concept):
        """``unknown`` 之外不能同时带一个 None 值，否则两种信号打架。"""
        got = _concept_values(_empty_rule(), concept)
        if "unknown" not in got:
            pytest.skip("该概念未走 unknown 分支")
        assert len(got) == 1, f"概念「{concept}」返回了混合结果：{got}"

    def test_no_rule_at_all(self):
        """站点连规则都没有时，要说"该站没有规则资料"。"""
        got = _concept_values(None, "H&R")
        assert "unknown" in got

    def test_hr_with_value(self):
        got = _concept_values(_full_rule(), "H&R")
        assert "unknown" not in got
        assert got["mode"] == HrMode.PARTIAL.label
        assert got["seed_hours"] == 24.0

    def test_hr_alias_case_insensitive(self):
        """``hr`` / ``HR`` / ``H&R`` 是同一个概念。"""
        rule = _full_rule()
        base = _concept_values(rule, "H&R")
        assert _concept_values(rule, "hr") == base
        assert _concept_values(rule, "HR") == base

    def test_box_allowed_must_be_distinguishable_from_unknown(self):
        """
        「不允许盒子」与「未查到」必须是两种可区分的结果。

        原先两者都可能表现为 ``allowed=None``（未查到）和
        ``allowed=False``（不允许）——看起来能区分，但未查到那条还会
        带一个空 note，模型容易把整个对象读成"没限制"。现在未查到走
        unknown，语义只有一种读法。
        """
        unknown = _concept_values(_empty_rule(), "盒子")
        denied = _concept_values(_full_rule(), "盒子")
        assert "unknown" in unknown
        assert "unknown" not in denied
        assert denied["allowed"] is False

    def test_coalition_risk_unknown_vs_true(self):
        assert "unknown" in _concept_values(_empty_rule(), "联盟连坐")
        assert _concept_values(_full_rule(), "联盟连坐")["coalition_risk"] is True

    def test_coalition_risk_false_is_not_unknown(self):
        """
        ``False``（查到了，不参与连坐）不能被当成「未查到」。

        models.py 里这个字段是 ``Optional[bool]``，None 才是未查到。
        """
        rule = SiteRule(domain="a.com", coalition_risk=False)
        got = _concept_values(rule, "联盟连坐")
        assert "unknown" not in got
        assert got["coalition_risk"] is False

    def test_ratio_with_value(self):
        got = _concept_values(_full_rule(), "分享率")
        assert got["min_ratio"] == 1.2
        assert got["hr_exempt_ratio"] == 1.5

    def test_checkin_with_value(self):
        got = _concept_values(_full_rule(), "签到")
        assert got["mode"] == CheckinMode.SCRIPTABLE.label

    def test_unknown_concept_name(self):
        """概念本身不认识时，要说"本插件没有这个字段"。"""
        got = _concept_values(_full_rule(), "不存在的概念")
        assert "unknown" in got


# ---------------------------------------------------------------------- 汇总


class TestConceptDistribution:
    """
    ``_concept_distribution`` 必须覆盖概念字典里的每一项。

    原先「分享率」没有分支，落到 ``else: continue``，汇总恒为 ``[]``。
    用户问「哪些站要求分享率」，模型拿到空数组会回答"没有站点有这个要求"——
    插件只是没实现，模型却说成了一个结论。
    """

    def test_ratio_sites_are_listed(self):
        """这一条直接对应上面那个缺陷。"""
        views = [
            _view(SiteRule(domain="a.com", name="A站", seed_min_ratio=1.05)),
            _view(SiteRule(domain="b.com", name="B站", seed_min_ratio=0.8)),
            _view(SiteRule(domain="c.com", name="C站")),
        ]
        rows = _concept_distribution(views, "分享率")
        assert len(rows) == 2, f"分享率汇总没覆盖到站点：{rows}"
        assert {r["site"] for r in rows} == {"A站", "B站"}

    def test_ratio_keeps_both_fields(self):
        views = [_view(_full_rule())]
        rows = _concept_distribution(views, "分享率")
        assert rows[0]["min_ratio"] == 1.2
        assert rows[0]["hr_exempt_ratio"] == 1.5

    def test_ratio_skips_sites_without_data(self):
        """没填分享率的站点不该出现在结果里，否则读起来像"它是 0"。"""
        views = [_view(SiteRule(domain="c.com", name="C站"))]
        assert _concept_distribution(views, "分享率") == []

    def test_every_dictionary_concept_has_a_branch(self):
        """
        概念字典与汇总分支必须同步。

        这道守卫防的是"加了概念却忘了加汇总分支"——症状是静默返回 ``[]``，
        没有任何报错，只有用户问起来才发现答错了。
        """
        rule = _full_rule()
        covered = []
        for concept in agent._CONCEPTS:
            if _concept_distribution([_view(rule)], concept):
                covered.append(concept)
        missing = [c for c in agent._CONCEPTS if c not in covered]
        # 「手动登录」等与「封存」共用分支，_full_rule 没开 force_manual_login
        allowed_missing = {"手动登录"}
        assert set(missing) <= allowed_missing, (
            f"这些概念有定义但没有汇总分支，会静默返回空数组：{set(missing) - allowed_missing}"
        )

    def test_hr_distribution(self):
        views = [
            _view(SiteRule(domain="a.com", name="A站", hr_mode=HrMode.FULL)),
            _view(SiteRule(domain="b.com", name="B站")),
        ]
        rows = _concept_distribution(views, "H&R")
        assert len(rows) == 1
        assert rows[0]["hr_mode"] == HrMode.FULL.label

    def test_box_distribution(self):
        views = [_view(_full_rule())]
        rows = _concept_distribution(views, "盒子")
        assert rows[0]["allowed"] is False

    def test_skips_views_without_rule(self):
        views = [SiteView(domain="x.com", name="X站", rule=None)]
        assert _concept_distribution(views, "H&R") == []

    def test_capped_at_max_results(self):
        """太多行会挤爆模型上下文，模型反而看不清关键信息。"""
        views = [
            _view(SiteRule(domain=f"s{i}.com", name=f"S{i}", hr_mode=HrMode.NONE))
            for i in range(MAX_RESULTS + 10)
        ]
        rows = _concept_distribution(views, "H&R")
        assert len(rows) == MAX_RESULTS


# ---------------------------------------------------------------------- 站点定位


class TestPickView:
    """
    按关键词找站点。有歧义时必须返回 None，不能猜。

    原先的写法是子串命中就取第一个，于是「学校」在规则库同时有
    ``pt.btschool.club`` 和 ``btschool.club`` 时，拿到哪个取决于遍历顺序。
    """

    def _views(self) -> list:
        return [
            _view(SiteRule(domain="pt.btschool.club", name="学校")),
            _view(SiteRule(domain="btschool.club", name="学校备用")),
            _view(SiteRule(domain="m-team.io", name="馒头")),
        ]

    def test_exact_domain(self):
        assert _pick_view(self._views(), "btschool.club").name == "学校备用"

    def test_exact_name(self):
        assert _pick_view(self._views(), "学校").domain == "pt.btschool.club"

    def test_suffix_beats_substring(self):
        """整段后缀比裸子串更可信。"""
        got = _pick_view(self._views(), "btschool")
        assert got is not None

    def test_ambiguous_substring_returns_none(self):
        """
        只记得一部分、且命中多个站点时，宁可让用户说清楚。

        猜错站点的代价是报出一套不属于那个站的 H&R 要求。
        """
        views = [
            _view(SiteRule(domain="pt.a.com", name="学校甲")),
            _view(SiteRule(domain="pt.b.com", name="学校乙")),
        ]
        assert _pick_view(views, "学校") is None

    def test_not_found_returns_none(self):
        assert _pick_view(self._views(), "不存在的站") is None

    def test_empty_keyword_returns_none(self):
        assert _pick_view(self._views(), "  ") is None


# ---------------------------------------------------------------------- 数据质量


class TestQualityOf:
    """
    ``_quality_of`` 决定模型知不知道数据可不可信。

    模块文档写得很直白：模型如果不知道数据未核对，会用确定语气说出
    可能错误的信息，用户听了就去操作，然后被封号。
    """

    def test_no_rule_has_warning(self):
        got = _RuleToolBase._quality_of(None)
        assert got["has_rule"] is False
        assert "warning" in got

    def test_unverified_rule_warns(self):
        rule = SiteRule(domain="a.com", confidence=Confidence.UNVERIFIED)
        got = _RuleToolBase._quality_of(rule)
        assert got["has_rule"] is True
        assert "warning" in got

    def test_verified_rule_has_note_not_warning(self):
        """
        可溯源的「已核对」不再带警告。

        注意必须同时给 ``rule_text`` 和 ``source_url``：``effective_confidence``
        会把不可溯源的 VERIFIED 降级成 UNVERIFIED（README 里那条「标已核对
        必须有原文摘录和出处地址」）。只设 confidence 而不给溯源信息，
        拿到的就是降级后的警告——那是正确行为，不是缺陷。
        """
        rule = SiteRule(
            domain="a.com", confidence=Confidence.VERIFIED,
            updated_at="2026-12-01",
            rule_text="原文摘录", source_url="https://example.com/rules",
        )
        got = _RuleToolBase._quality_of(rule)
        assert "warning" not in got, f"可溯源规则不该有警告：{got}"
        assert "note" in got

    def test_untraceable_verified_is_downgraded(self):
        """
        标了「已核对」但没有原文与出处时，必须降级并带警告。

        这条守的是 README 那条硬约束：不可溯源的"已核对"是一句空话，
        用户无从验证。
        """
        rule = SiteRule(domain="a.com", confidence=Confidence.VERIFIED,
                        updated_at="2026-12-01")
        got = _RuleToolBase._quality_of(rule)
        assert got["confidence"] != Confidence.VERIFIED.label
        assert "warning" in got

    def test_always_reports_confidence(self):
        for conf in Confidence:
            rule = SiteRule(domain="a.com", confidence=conf, updated_at="2026-12-01")
            assert "confidence" in _RuleToolBase._quality_of(rule)


# ---------------------------------------------------------------------- 工具输出


class TestRuleToDict:
    """``_rule_to_dict`` 里未查到的项都要带 ``unknown``。"""

    def test_box_unknown_is_marked(self):
        """
        盒子的 ``allowed: null`` 必须配 ``unknown``。

        单独一个 null 在模型眼里可能是「否」，而真实含义是「没资料」。
        """
        data = _RuleToolBase._rule_to_dict(_empty_rule())
        assert data["box"].get("unknown"), f"盒子字段缺少 unknown：{data['box']}"

    def test_box_value_is_not_marked_unknown(self):
        data = _RuleToolBase._rule_to_dict(_full_rule())
        assert "unknown" not in data["box"]
        assert data["box"]["allowed"] is False

    def test_hr_unknown_is_marked(self):
        data = _RuleToolBase._rule_to_dict(_empty_rule())
        assert data["hr"]["mode"] is None
        assert data["hr"].get("unknown")

    def test_login_unknown_is_marked(self):
        data = _RuleToolBase._rule_to_dict(_empty_rule())
        assert data["login"].get("unknown")

    def test_raw_text_only_when_requested(self):
        rule = SiteRule(domain="a.com", rule_text="原文内容")
        assert "raw_text" not in _RuleToolBase._rule_to_dict(rule)
        assert _RuleToolBase._rule_to_dict(rule, include_raw=True)["raw_text"] == "原文内容"

    def test_data_quality_always_present(self):
        data = _RuleToolBase._rule_to_dict(_empty_rule())
        assert "data_quality" in data
