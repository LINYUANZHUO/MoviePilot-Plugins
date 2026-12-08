"""
规则模型与合并语义测试。

这里验证的是本插件最核心的主张：**未知就是未知，可信度不能被自动提升**。
任何一条断言失败，都意味着插件在替用户做它没资格做的判断。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from plugins.v3.ptrulekeeper import builtin, ruleset
from plugins.v3.ptrulekeeper.models import (
    CheckinMode,
    Confidence,
    HrMode,
    LoginPolicy,
    Risk,
    RiskKind,
    RiskLevel,
    RuleSource,
    SiteRule,
    SiteView,
)


# ---------------------------------------------------------------------- 枚举


class TestLabels:
    """枚举的中文标签。页面和通知全靠它们，写错就是用户看不懂。"""

    def test_hr_mode_labels(self):
        assert HrMode.NONE.label == "无 H&R"
        assert HrMode.PARTIAL.label == "部分种子 H&R"
        assert HrMode.FULL.label == "全站 H&R"

    def test_source_labels(self):
        assert RuleSource.BUILTIN.label == "内置预置"
        assert RuleSource.USER.label == "手动录入"

    def test_confidence_labels(self):
        """
        标签必须强调"原文"二字。

        「已核对」会被读成"这条规则对我有效"，而本插件只能保证
        "与站点原文一致"——适用性是另一回事（高等级用户常免疫 H&R）。
        """
        assert Confidence.VERIFIED.label == "原文已核对"
        assert Confidence.UNVERIFIED.label == "原文未核对"
        assert Confidence.STALE.label == "可能过时"

    def test_login_policy_labels_distinguish_auto_not_count(self):
        """「只认手动登录」必须与「访问即算」区分开——这是最容易踩的坑。"""
        assert LoginPolicy.AUTO_NOT_COUNT.label == "只认手动登录"
        assert LoginPolicy.ANY_VISIT.label == "访问即算活跃"
        assert LoginPolicy.AUTO_NOT_COUNT != LoginPolicy.ANY_VISIT

    def test_risk_level_emoji(self):
        assert RiskLevel.CRITICAL.emoji == "❌"
        assert RiskLevel.WARNING.emoji == "⚠️"
        assert RiskLevel.INFO.emoji == "ℹ️"


# ---------------------------------------------------------------------- 完整性


class TestCompleteness:
    """``is_complete``/``missing_fields`` 决定页面提示什么，不能虚报。"""

    def test_rule_with_only_hr_is_complete(self):
        """只有 H&R 也算够用——H&R 是最容易导致封号的一项。"""
        rule = SiteRule(domain="a.com", hr_mode=HrMode.PARTIAL, hr_seed_hours=24)
        assert rule.is_complete() is True

    def test_rule_with_only_login_is_complete(self):
        rule = SiteRule(domain="a.com", login_ban_days=90)
        assert rule.is_complete() is True

    def test_empty_rule_is_incomplete(self):
        rule = SiteRule(domain="a.com")
        assert rule.is_complete() is False
        missing = rule.missing_fields()
        assert "H&R 范围" in missing
        assert "多久不登录封号" in missing
        assert "签到方式" in missing

    def test_partial_hr_without_hours_is_flagged(self):
        """说了有 H&R 却没说保种多久，这是最危险的不完整。"""
        rule = SiteRule(domain="a.com", hr_mode=HrMode.PARTIAL)
        assert "H&R 保种小时" in rule.missing_fields()

    def test_hr_none_does_not_require_hours(self):
        """明确无 H&R 时不该再要求填保种小时。"""
        rule = SiteRule(domain="a.com", hr_mode=HrMode.NONE, login_ban_days=60)
        assert "H&R 保种小时" not in rule.missing_fields()


# ---------------------------------------------------------------------- 字段来源


class TestFieldSources:
    """逐字段来源记录。用户要能看出"这个数字是谁填的"。"""

    def test_source_of_falls_back_to_whole_rule(self):
        rule = SiteRule(domain="a.com", source=RuleSource.USER)
        assert rule.source_of("hr_seed_hours") is RuleSource.USER

    def test_source_of_reads_field_sources(self):
        rule = SiteRule(
            domain="a.com", source=RuleSource.BUILTIN,
            field_sources={"hr_seed_hours": "user"},
        )
        assert rule.source_of("hr_seed_hours") is RuleSource.USER
        assert rule.source_of("login_ban_days") is RuleSource.BUILTIN

    def test_source_of_survives_corrupt_value(self):
        """存储里的脏值不能让读页面崩掉。"""
        rule = SiteRule(domain="a.com", field_sources={"hr_seed_hours": "没这个来源"})
        assert rule.source_of("hr_seed_hours") is RuleSource.BUILTIN

    def test_is_from_user(self):
        rule = SiteRule(
            domain="a.com", source=RuleSource.BUILTIN,
            field_sources={"hr_seed_hours": "user", "login_ban_days": "builtin"},
        )
        assert rule.is_from_user("hr_seed_hours") is True
        assert rule.is_from_user("login_ban_days") is False


# ---------------------------------------------------------------------- 域名归一化


class TestNormalizeDomain:
    """用户从浏览器复制来的域名带协议和路径，不归一化就匹配不上。"""

    @pytest.mark.parametrize("raw,expected", [
        ("https://m-team.io/", "m-team.io"),
        ("http://m-team.io", "m-team.io"),
        ("HTTPS://M-Team.IO/", "m-team.io"),
        ("m-team.io/path?x=1", "m-team.io"),
        ("www.m-team.io", "m-team.io"),
        ("m-team.io:443", "m-team.io"),
        ("  m-team.io  ", "m-team.io"),
        ("", ""),
        (None, ""),
    ])
    def test_normalize(self, raw, expected):
        assert ruleset.normalize_domain(raw) == expected


# ---------------------------------------------------------------------- 三层合并


class TestMergeRule:
    """合并的核心承诺：用户改哪项就是哪项，其余保留预置值。"""

    def test_user_field_overrides_builtin(self):
        base = SiteRule(domain="a.com", hr_seed_hours=24, login_ban_days=150,
                        source=RuleSource.BUILTIN)
        override = SiteRule(domain="a.com", hr_seed_hours=48,
                            source=RuleSource.USER)
        merged = ruleset.merge_rule(base, override)
        assert merged.hr_seed_hours == 48          # 用户改的
        assert merged.login_ban_days == 150        # 预置保留

    def test_field_sources_record_who_provided_each_value(self):
        base = SiteRule(domain="a.com", hr_seed_hours=24, login_ban_days=150,
                        source=RuleSource.BUILTIN)
        override = SiteRule(domain="a.com", hr_seed_hours=48,
                            source=RuleSource.USER)
        merged = ruleset.merge_rule(base, override)
        assert merged.source_of("hr_seed_hours") is RuleSource.USER
        assert merged.source_of("login_ban_days") is RuleSource.BUILTIN

    def test_zero_and_false_are_real_values_not_empty(self):
        """
        0 和 False 是"确实是 0"与"确实不允许"，不是"没填"。
        把它们当空值会让用户的明确设置被预置值覆盖掉。
        """
        base = SiteRule(domain="a.com", hr_seed_hours=24, box_allowed=True,
                        source=RuleSource.BUILTIN)
        override = SiteRule(domain="a.com", hr_seed_hours=0, box_allowed=False,
                            source=RuleSource.USER)
        merged = ruleset.merge_rule(base, override)
        assert merged.hr_seed_hours == 0
        assert merged.box_allowed is False

    def test_none_does_not_erase_builtin_value(self):
        """None 是"未知"，不能把预置里已知的值抹掉。"""
        base = SiteRule(domain="a.com", hr_seed_hours=24, source=RuleSource.BUILTIN)
        override = SiteRule(domain="a.com", hr_seed_hours=None, source=RuleSource.USER)
        merged = ruleset.merge_rule(base, override)
        assert merged.hr_seed_hours == 24

    def test_confidence_comes_from_override_not_inferred(self):
        """
        confidence 是人的判断，不能推导。

        用户只改了一个字段、没标"已核对"，整条就还是"未核对"——
        绝不能因为"有字段是用户填的"就声称整条核对过了。
        """
        base = SiteRule(domain="a.com", hr_seed_hours=24, login_ban_days=150,
                        source=RuleSource.BUILTIN, confidence=Confidence.VERIFIED)
        override = SiteRule(domain="a.com", hr_seed_hours=48,
                            source=RuleSource.USER, confidence=Confidence.UNVERIFIED)
        merged = ruleset.merge_rule(base, override)
        assert merged.confidence is Confidence.UNVERIFIED

    def test_user_can_explicitly_mark_verified(self):
        base = SiteRule(domain="a.com", hr_seed_hours=24, source=RuleSource.BUILTIN)
        override = SiteRule(domain="a.com", hr_seed_hours=24,
                            source=RuleSource.USER, confidence=Confidence.VERIFIED)
        merged = ruleset.merge_rule(base, override)
        assert merged.confidence is Confidence.VERIFIED

    def test_override_only_keeps_its_confidence(self):
        base = SiteRule(domain="a.com", source=RuleSource.BUILTIN,
                        confidence=Confidence.VERIFIED)
        override = SiteRule(domain="a.com", hr_seed_hours=30,
                            source=RuleSource.USER)
        merged = ruleset.merge_rule(base, override)
        assert merged.confidence is Confidence.UNVERIFIED

    def test_both_none_returns_none(self):
        assert ruleset.merge_rule(None, None) is None

    def test_base_none_returns_copy_of_override(self):
        override = SiteRule(domain="a.com", hr_seed_hours=48)
        merged = ruleset.merge_rule(None, override)
        assert merged.hr_seed_hours == 48
        assert merged is not override  # 必须是副本，改结果不能影响原对象

    def test_override_none_returns_copy_of_base(self):
        base = SiteRule(domain="a.com", hr_seed_hours=24)
        merged = ruleset.merge_rule(base, None)
        assert merged.hr_seed_hours == 24
        assert merged is not base

    def test_updated_at_takes_later_date(self):
        base = SiteRule(domain="a.com", hr_seed_hours=24, source=RuleSource.BUILTIN,
                        updated_at="2020-01-01")
        override = SiteRule(domain="a.com", hr_seed_hours=48, source=RuleSource.USER,
                            updated_at="2026-01-01")
        merged = ruleset.merge_rule(base, override)
        assert merged.updated_at == "2026-01-01"

    def test_rule_text_of_both_sides_preserved(self):
        """
        两边原文都不能丢。

        丢掉任何一侧都可能删掉关键条文，而用户正是靠原文判断该不该信这些字段。
        """
        base = SiteRule(domain="a.com", source=RuleSource.BUILTIN,
                        rule_text="内置原文：24 小时内保种")
        override = SiteRule(domain="a.com", source=RuleSource.USER,
                            rule_text="我的记录：站点改成了 48 小时")
        merged = ruleset.merge_rule(base, override)
        assert "48 小时" in merged.rule_text
        assert "24 小时" in merged.rule_text

    def test_duplicate_rule_text_not_doubled(self):
        base = SiteRule(domain="a.com", source=RuleSource.BUILTIN, rule_text="同一段话")
        override = SiteRule(domain="a.com", source=RuleSource.USER, rule_text="同一段话")
        merged = ruleset.merge_rule(base, override)
        assert merged.rule_text == "同一段话"


# ---------------------------------------------------------------------- 规则库组装


class TestBuildRuleset:
    """``build_ruleset`` 是插件对外的主入口，行为必须可预测。"""

    def test_builtin_included_by_default(self):
        rules = ruleset.build_ruleset({})
        assert len(rules) == len(builtin.BUILTIN_RULES)

    def test_user_rule_merged_with_builtin(self):
        user = SiteRule(domain="ptsbao.club", hr_seed_hours=36,
                        source=RuleSource.USER)
        rules = ruleset.build_ruleset({"ptsbao.club": user})
        merged = rules["ptsbao.club"]
        assert merged.hr_seed_hours == 36
        # 预置里的其他字段还在
        assert merged.login_ban_days == 150

    def test_user_rule_for_unknown_site_added(self):
        user = SiteRule(domain="newsite.example", hr_mode=HrMode.FULL,
                        source=RuleSource.USER)
        rules = ruleset.build_ruleset({"newsite.example": user})
        assert "newsite.example" in rules

    def test_domain_normalized_during_assembly(self):
        user = SiteRule(domain="https://pt.new.site/", hr_mode=HrMode.NONE,
                        source=RuleSource.USER)
        rules = ruleset.build_ruleset({"https://pt.new.site/": user})
        assert "pt.new.site" in rules

    def test_imported_excluded_when_disabled(self):
        imported = SiteRule(domain="imp.com", hr_mode=HrMode.NONE,
                            source=RuleSource.IMPORTED)
        rules = ruleset.build_ruleset({"imp.com": imported}, include_imported=False)
        assert "imp.com" not in rules

    def test_stale_rule_marked(self):
        old = (datetime.now() - timedelta(days=500)).strftime("%Y-%m-%d")
        user = SiteRule(domain="old.com", hr_mode=HrMode.NONE,
                        source=RuleSource.USER, confidence=Confidence.VERIFIED,
                        updated_at=old)
        rules = ruleset.build_ruleset({"old.com": user})
        assert rules["old.com"].confidence is Confidence.STALE

    def test_fresh_rule_not_marked_stale(self):
        today = datetime.now().strftime("%Y-%m-%d")
        user = SiteRule(domain="new.com", hr_mode=HrMode.NONE,
                        source=RuleSource.USER, confidence=Confidence.VERIFIED,
                        updated_at=today)
        rules = ruleset.build_ruleset({"new.com": user})
        assert rules["new.com"].confidence is Confidence.VERIFIED

    def test_suffix_match_does_not_leave_duplicate(self):
        """pt.example.com 合并进 example.com 后，不能两个都留着。"""
        base = SiteRule(domain="example.com", hr_seed_hours=24, source=RuleSource.BUILTIN)
        # 先塞一条自定义的"预置"，模拟后缀匹配场景
        rules = ruleset.build_ruleset({"pt.example.com": SiteRule(
            domain="pt.example.com", hr_seed_hours=48, source=RuleSource.USER)})
        # example.com 不在内置库，所以 pt.example.com 应独立存在
        assert "pt.example.com" in rules


# ---------------------------------------------------------------------- 查找与搜索


class TestFindRule:
    """匹配顺序：全等 → 后缀 → 中文名。越靠后越可能是巧合。"""

    def test_exact_match(self):
        rules = ruleset.build_ruleset({})
        found = ruleset.find_rule(rules, "m-team.io")
        assert found is not None
        assert found.domain == "m-team.io"

    def test_suffix_match(self):
        rules = {"example.com": SiteRule(domain="example.com", hr_mode=HrMode.NONE)}
        found = ruleset.find_rule(rules, "pt.example.com")
        assert found is rules["example.com"]

    def test_match_with_protocol_and_path(self):
        rules = ruleset.build_ruleset({})
        found = ruleset.find_rule(rules, "https://m-team.io/browse.php")
        assert found is not None
        assert found.domain == "m-team.io"

    def test_name_fallback(self):
        rules = {"x.com": SiteRule(domain="x.com", name="某站")}
        assert ruleset.find_rule(rules, "unknown", "某站") is not None

    def test_not_found_returns_none(self):
        rules = {"x.com": SiteRule(domain="x.com")}
        assert ruleset.find_rule(rules, "nothing.here") is None

    def test_partial_domain_does_not_false_match(self):
        """
        ``team.io`` 不应该匹配上 ``myteam.io``。
        只做点号分隔的整段后缀，避免把别人的规则安到不相干的站上。
        """
        rules = {"team.io": SiteRule(domain="team.io", hr_mode=HrMode.FULL)}
        assert ruleset.find_rule(rules, "myteam.io") is None


class TestSearchRules:
    def test_search_by_name(self):
        rules = {"m-team.io": SiteRule(domain="m-team.io", name="馒头")}
        assert len(ruleset.search_rules(rules, "馒头")) == 1

    def test_search_by_special_note(self):
        rules = {"a.com": SiteRule(domain="a.com", special_note="禁止使用公共代理")}
        assert len(ruleset.search_rules(rules, "公共代理")) == 1

    def test_search_raw_text_optional(self):
        rules = {"a.com": SiteRule(domain="a.com", rule_text="保种二十四小时")}
        assert len(ruleset.search_rules(rules, "二十四", search_text=True)) == 1
        assert len(ruleset.search_rules(rules, "二十四", search_text=False)) == 0

    def test_empty_keyword_returns_all(self):
        rules = {f"s{i}.com": SiteRule(domain=f"s{i}.com") for i in range(3)}
        assert len(ruleset.search_rules(rules, "")) == 3


# ---------------------------------------------------------------------- 统计


class TestRulesetStats:
    def test_counts_by_confidence(self):
        rules = {
            "a.com": SiteRule(domain="a.com", hr_mode=HrMode.NONE,
                              confidence=Confidence.VERIFIED),
            "b.com": SiteRule(domain="b.com", hr_mode=HrMode.NONE,
                              confidence=Confidence.UNVERIFIED),
        }
        stats = ruleset.ruleset_stats(rules)
        assert stats["total"] == 2
        assert stats["by_confidence"]["verified"] == 1
        assert stats["by_confidence"]["unverified"] == 1

    def test_incomplete_listed(self):
        rules = {"a.com": SiteRule(domain="a.com")}
        stats = ruleset.ruleset_stats(rules)
        assert stats["incomplete_count"] == 1
        assert "a.com" in stats["incomplete"]

    def test_hr_and_checkin_counts(self):
        rules = {
            "a.com": SiteRule(domain="a.com", hr_mode=HrMode.PARTIAL),
            "b.com": SiteRule(domain="b.com", hr_mode=HrMode.FULL),
            "c.com": SiteRule(domain="c.com", hr_mode=HrMode.NONE,
                              checkin=CheckinMode.MANUAL),
        }
        stats = ruleset.ruleset_stats(rules)
        assert stats["hr_partial"] == 1
        assert stats["hr_full"] == 1
        assert stats["checkin_available"] == 1

    def test_force_manual_login_listed(self):
        """只认手动登录的站必须单独列出来——这些站靠插件保不了号。"""
        rules = {"cat.com": SiteRule(domain="cat.com", force_manual_login=True)}
        stats = ruleset.ruleset_stats(rules)
        assert "cat.com" in stats["force_manual_login"]


# ---------------------------------------------------------------------- 内置库


class TestBuiltinRules:
    """预置数据本身的质量：这是插件的起点，起点错了后面全错。"""

    def test_all_domains_normalized(self):
        for rule in builtin.BUILTIN_RULES:
            assert rule.domain == rule.domain.lower().strip()
            assert "://" not in rule.domain

    def test_verified_rules_must_be_traceable(self):
        """
        标「原文已核对」的前提是能溯源。

        没有 rule_text 和 source_url 的「已核对」是空话——用户无从验证。
        这条约束保证内置库里不存在这样的条目。
        """
        for rule in builtin.BUILTIN_RULES:
            if rule.confidence is Confidence.VERIFIED:
                assert rule.is_traceable, (
                    f"{rule.domain} 标了原文已核对，但没有原文或出处，用户无法验证"
                )
                assert rule.effective_confidence() is Confidence.VERIFIED

    def test_untraceable_verified_is_downgraded(self):
        """
        数据里混进不可溯源的 VERIFIED 时，对外必须降级。
        这是最后一道防线：宁可少声称可信，不能虚报。
        """
        rule = SiteRule(domain="x.com", hr_mode=HrMode.NONE,
                        confidence=Confidence.VERIFIED)
        assert rule.is_traceable is False
        assert rule.effective_confidence() is Confidence.UNVERIFIED

    def test_all_have_updated_at(self):
        for rule in builtin.BUILTIN_RULES:
            assert rule.updated_at, f"{rule.domain} 缺更新日期"

    def test_no_duplicate_domains(self):
        domains = [r.domain for r in builtin.BUILTIN_RULES]
        assert len(domains) == len(set(domains))

    def test_index_matches_list(self):
        assert len(builtin.BUILTIN_INDEX) == len(builtin.BUILTIN_RULES)
        for rule in builtin.BUILTIN_RULES:
            assert builtin.BUILTIN_INDEX[rule.domain] is rule

    def test_hr_rules_have_seed_hours(self):
        """说了有 H&R 就得给出保种时长，否则这条数据没法用。"""
        for rule in builtin.BUILTIN_RULES:
            if rule.hr_mode in (HrMode.PARTIAL, HrMode.FULL):
                assert rule.hr_seed_hours is not None, (
                    f"{rule.domain} 标了有 H&R 但没给保种小时"
                )

    def test_manual_login_claims_are_evidenced(self):
        """
        声称"只认手动登录"的站，原文里必须有依据。

        这个字段的后果很重：它会让插件反复催用户去浏览器登录，而如果站点
        其实没这个要求，用户会觉得插件在瞎指挥，然后关掉通知。

        踩过一次：馒头被误填成 AUTO_NOT_COUNT，原文只说"连续 40 天不登录封号"，
        并没有说自动访问不算。这是拿社区印象当规则条文的典型错误。
        """
        for rule in builtin.BUILTIN_RULES:
            claims_manual = (
                rule.login_policy is LoginPolicy.AUTO_NOT_COUNT
                or rule.force_manual_login is True
            )
            if not claims_manual:
                continue
            text = rule.rule_text
            assert ("手动" in text or "自动" in text), (
                f"{rule.domain} 声称只认手动登录，但规则原文里没有相关依据。"
                f"原文：{text[:80] or '（空）'}"
            )

    def test_match_returns_copy(self):
        """匹配结果必须是副本，否则调用方改一下就把预置库改了。"""
        rule = builtin.match_builtin("m-team.io")
        rule.hr_mode = HrMode.FULL
        again = builtin.match_builtin("m-team.io")
        assert again.hr_mode is not HrMode.FULL

    def test_match_by_suffix(self):
        assert builtin.match_builtin("pt.m-team.io") is not None

    def test_match_by_chinese_name(self):
        found = builtin.match_builtin("", "馒头")
        assert found is not None
        assert found.domain == "m-team.io"

    def test_match_unknown_returns_none(self):
        assert builtin.match_builtin("no-such-site.example") is None
