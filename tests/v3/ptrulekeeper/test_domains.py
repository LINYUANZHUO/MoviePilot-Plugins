"""
域名归属判定测试。

这一组用例守的是一个具体承诺：**同一个输入，永远得到同一个答案；拿不准的时候
宁可说不认识，也不要猜。**

原先的实现在这两点上都不成立：

1. 后缀匹配按字典顺序取第一个命中的，于是 ``a.pt.example.com`` 归属谁
   取决于用户先录了哪个站；
2. 允许反向匹配，于是 ``pt.btschool.club`` 的规则会去回答 ``btschool.club``
   的查询——把更具体的结论套到范围更大的名字上。

两者都直接产出错误的 H&R 数据。本文件的每条断言都对应一个已知的错误行为，
不是泛泛的"应该怎么样"。
"""

from __future__ import annotations

import pytest

from plugins.v3.ptrulekeeper import collector, domains, ruleset
from plugins.v3.ptrulekeeper.models import HrMode, RuleSource, SiteRule

# ---------------------------------------------------------------------- 基础判定


class TestDomainRelation:
    """``is_subdomain`` 与 ``same_or_subdomain`` 的方向性。"""

    def test_subdomain_detected(self):
        assert domains.is_subdomain("pt.example.com", "example.com")

    def test_deeper_subdomain_detected(self):
        assert domains.is_subdomain("a.pt.example.com", "example.com")

    def test_equal_is_not_subdomain(self):
        """全等不算子域。混在一起会让调用方把"同一个站"和"它下面的站"搞混。"""
        assert not domains.is_subdomain("example.com", "example.com")

    def test_parent_is_not_child_of_its_own_subdomain(self):
        """
        反方向必须为假。

        这一条是整个缺陷族的核心：``known.endswith("." + domain)`` 那半句
        让父域被当成子域的子域，于是内置的 ``pt.btschool.club`` 会去回答
        ``btschool.club`` 的查询。
        """
        assert not domains.is_subdomain("example.com", "pt.example.com")

    def test_partial_label_does_not_match(self):
        """``myteam.io`` 不能被 ``team.io`` 匹配上。点号前缀就是为了挡这个。"""
        assert not domains.is_subdomain("myteam.io", "team.io")

    def test_bare_substring_does_not_match(self):
        """
        裸子串包含不是域名关系。

        原先 ``builtin.match_builtin`` 里有一句 ``if known in target``，
        于是 ``hdhomedepot.com``、``notm-team.iox.com`` 都被认成内置站点。
        """
        assert not domains.is_subdomain("hdhomedepot.com", "hdhome")
        assert not domains.is_subdomain("notm-team.iox.com", "m-team.io")

    def test_same_or_subdomain_covers_exact(self):
        assert domains.same_or_subdomain("example.com", "example.com")
        assert domains.same_or_subdomain("pt.example.com", "example.com")
        assert not domains.same_or_subdomain("example.com", "pt.example.com")

    def test_empty_inputs_are_false(self):
        assert not domains.is_subdomain("", "example.com")
        assert not domains.is_subdomain("example.com", "")


# ---------------------------------------------------------------------- 最长优先


class TestLongestParent:
    """库里有父子两条规则时，取最具体的那条。"""

    def test_picks_longest_match(self):
        got = domains.longest_parent(
            "a.pt.example.com", ["example.com", "pt.example.com"]
        )
        assert got == "pt.example.com"

    def test_result_independent_of_order(self):
        """
        结果不能取决于候选的遍历顺序。

        原先 ``_find_suffix`` 是 ``for known in rules: return 第一个命中``，
        于是同一份数据、只把两条规则换个录入顺序，答案就从母站变成子站。
        用户先录哪个站，插件就给出不同的 H&R 结论——这比"选错"更糟，
        因为现象看起来像随机。
        """
        candidates = ["example.com", "pt.example.com"]
        forward = domains.longest_parent("a.pt.example.com", candidates)
        backward = domains.longest_parent("a.pt.example.com", list(reversed(candidates)))
        assert forward == backward == "pt.example.com"

    def test_exact_domain_is_not_returned_as_parent(self):
        """全等不算父域——调用方应当先用 dict 取，再退到后缀。"""
        assert domains.longest_parent("example.com", ["example.com"]) is None

    def test_no_match_returns_none(self):
        assert domains.longest_parent("other.net", ["example.com"]) is None


class TestSoleChild:
    """已知父域，去认领子域。"""

    def test_single_candidate_claimed(self):
        assert domains.sole_child("example.com", ["pt.example.com"]) == "pt.example.com"

    def test_two_candidates_claim_nothing(self):
        """
        两个候选时放弃，不挑一个。

        早先的写法是「取最长、同长取字典序最小」，于是 ``bt.example.com``
        被认领（b 在 p 前面），页面把母站标成已接入，而真正相关的
        ``pt.example.com`` 另起一行写着「该补录规则」——结论恰好反了。
        猜错比不猜更糟。
        """
        got = domains.sole_child(
            "example.com", ["pt.example.com", "bt.example.com"]
        )
        assert got is None

    def test_no_candidate_returns_none(self):
        assert domains.sole_child("example.com", ["other.net"]) is None


# ---------------------------------------------------------------------- 规则库查找


def _rule(domain: str, name: str, mode: HrMode = HrMode.NONE, seed=None) -> SiteRule:
    return SiteRule(
        domain=domain, name=name, hr_mode=mode, hr_seed_hours=seed,
        source=RuleSource.USER,
    )


class TestFindSuffix:
    """``ruleset._find_suffix`` 的行为约束。"""

    def test_longest_suffix_wins_regardless_of_insertion_order(self):
        mother = _rule("example.com", "母站", HrMode.FULL, 72)
        child = _rule("pt.example.com", "子站", HrMode.NONE)

        forward = ruleset._find_suffix(
            {"example.com": mother, "pt.example.com": child}, "a.pt.example.com"
        )
        backward = ruleset._find_suffix(
            {"pt.example.com": child, "example.com": mother}, "a.pt.example.com"
        )
        assert forward.domain == backward.domain == "pt.example.com"

    def test_does_not_answer_parent_query_with_child_rule(self):
        """
        只有子站规则时，查询母域必须返回 None。

        ``pt.btschool.club`` 是学校，``btschool.club`` 不一定是。拿前者的
        336 小时保种去回答后者，用户会按错误时长操作。
        """
        child = _rule("pt.example.com", "子站", HrMode.PARTIAL, 336)
        assert ruleset._find_suffix({"pt.example.com": child}, "example.com") is None

    def test_exact_domain_handled_by_caller_not_here(self):
        """全等由 ``find_rule`` 先用 dict 取，这里只负责后缀。"""
        rule = _rule("a.com", "A站")
        assert ruleset._find_suffix({"a.com": rule}, "a.com") is None

    def test_find_rule_still_matches_exact(self):
        """``find_rule`` 的全等分支不受影响。"""
        rule = _rule("a.com", "A站")
        assert ruleset.find_rule({"a.com": rule}, "a.com") is rule


# ---------------------------------------------------------------------- 合并


class TestBuildRulesetSuffix:
    """``build_ruleset`` 在父子站共存时的行为。"""

    def test_child_rule_does_not_inherit_parent_hr(self):
        """
        用户录入一个独立子站，不能继承母站的 H&R。

        实测过的场景：内置有 ``example.com``（FULL / 72h），用户录入
        ``pt.example.com`` 作为**另一个站**（NONE）。合并后 72h 仍在，
        且 ``field_sources`` 标成 builtin——界面上看起来是一个用户确认过的
        独立站，实际带着母站的保种要求。
        """
        mother = _rule("example.com", "母站", HrMode.FULL, 72)
        child = SiteRule(
            domain="pt.example.com", name="子站", hr_mode=HrMode.NONE,
            source=RuleSource.USER,
        )
        out = ruleset.build_ruleset({"example.com": mother, "pt.example.com": child})
        assert out["pt.example.com"].hr_seed_hours is None, (
            "子站继承了母站的保种小时数"
        )

    def test_parent_rule_not_deleted_by_child_entry(self):
        """
        录入子站不能把母站的规则从结果里删掉。

        原先 ``build_ruleset`` 在「后缀命中」后会把 ``base`` 的 key 删掉，
        于是内置的 ``pt.btschool.club`` 会因为用户录了 ``btschool.club``
        而整条消失——用户看到的规则库比实际少了一条，且不知道为什么。
        """
        mother = _rule("example.com", "母站", HrMode.PARTIAL, 24)
        child = SiteRule(
            domain="pt.example.com", name="子站", hr_mode=HrMode.NONE,
            source=RuleSource.USER,
        )
        out = ruleset.build_ruleset({"example.com": mother, "pt.example.com": child})
        assert "example.com" in out


# ---------------------------------------------------------------------- 内置库


class TestBuiltinMatching:
    """``builtin.match_builtin`` 不能靠裸子串认亲。"""

    def test_subdomain_matches(self):
        assert builtin_match_name("pt.m-team.io") == "馒头"

    @pytest.mark.parametrize("bogus", [
        "notm-team.iox.com",
        "m-team.io.evil.cn",
        "hdhomedepot.com",
        "my-hdhome-clone.net",
    ])
    def test_lookalike_domain_does_not_match(self, bogus):
        """
        名字里带内置关键词的陌生域名不能命中。

        这是"把别人的规则安到一个不相干的站上"，比查不到危险得多。
        """
        assert builtin_match_name(bogus) is None

    def test_builtin_domains_are_fqdns(self):
        """
        内置规则的域名必须是完整域名。

        实测：``hdhome`` 写成了裸标签（无点），于是
        ``find_rule("hdhome.org")`` 走后缀匹配永远命中不了——
        观众看到的是一条「高清家园」规则说没接入，另一行 ``hdhome.org``
        说没规则资料，同一个站在页面上重复两行。
        """
        from plugins.v3.ptrulekeeper import builtin

        bare = [r.domain for r in builtin.BUILTIN_RULES if "." not in r.domain]
        assert not bare, f"内置规则域名不是完整域名：{bare}"


def builtin_match_name(domain: str):
    """取 ``match_builtin`` 结果的站点名，便于断言。"""
    from plugins.v3.ptrulekeeper import builtin

    rule = builtin.match_builtin(domain)
    return rule.name if rule else None


# ---------------------------------------------------------------------- 视图装配


class TestBuildViewsDomains:
    """``collector.build_views`` 的三类站点都要出现，且不能串。"""

    def test_single_child_is_claimed(self):
        rule = _rule("example.com", "母站")
        views = collector.build_views(
            {"example.com": rule}, [{"id": 1, "domain": "pt.example.com"}], {}
        )
        assert len(views) == 1
        assert views[0].in_mp is True
        assert views[0].mp_site_id == 1

    def test_ambiguous_children_are_all_listed(self):
        """
        多个候选时谁都不认领，但**每个 MP 站点都必须出现在页面上**。

        原先第二段用 ``any(domain.endswith("." + s) for s in seen)`` 判断
        「已有规则」，于是两个子域都被当作已被覆盖而跳过——页面上母站一行，
        两个真实配置的站凭空消失。
        """
        rule = _rule("example.com", "母站")
        mp = [
            {"id": 1, "domain": "pt.example.com"},
            {"id": 2, "domain": "bt.example.com"},
        ]
        views = collector.build_views({"example.com": rule}, mp, {})
        assert len(views) == 3, f"站点被吞并了，实际只有 {[v.domain for v in views]}"
        assert {v.mp_site_id for v in views if v.in_mp} == {1, 2}

    def test_parent_query_not_claimed_by_child_rule(self):
        """
        规则库只有子站时，MP 里的母站必须作为「该补录」单独出现。

        原先反向后缀让母站被当成"已有规则资料"，于是最该提示补录的那个站
        反而被标成已有资料。
        """
        rule = _rule("pt.example.com", "子站")
        views = collector.build_views(
            {"pt.example.com": rule}, [{"id": 3, "domain": "example.com"}], {}
        )
        domains_in_views = {v.domain for v in views}
        assert "example.com" in domains_in_views
        mother_view = next(v for v in views if v.domain == "example.com")
        assert mother_view.rule is None, "母站被套上了子站的规则"

    def test_user_data_not_attached_across_direction(self):
        """
        账号数据不能跨方向挂载。

        ``example.com`` 的分享率和做种数挂到 ``pt.example.com`` 这一行上，
        用户看到的是一个站的数字配另一个站的名字。
        """
        rule = _rule("pt.example.com", "子站")
        user_data = {"example.com": {"seeding": 42, "ratio": 1.8, "user_level": "PU",
                                     "err_msg": "", "updated_day": "", "updated_time": ""}}
        views = collector.build_views(
            {"pt.example.com": rule}, [{"id": 1, "domain": "pt.example.com"}], user_data
        )
        child = next(v for v in views if v.domain == "pt.example.com")
        assert child.seeding is None, "子站挂上了母站的做种数"

    def test_user_data_attached_forward(self):
        """正向仍然可以挂：数据记在子域、规则记在父域。"""
        rule = _rule("example.com", "母站")
        user_data = {"pt.example.com": {"seeding": 7, "ratio": 1.2, "user_level": "PU",
                                        "err_msg": "", "updated_day": "", "updated_time": ""}}
        views = collector.build_views(
            {"example.com": rule}, [{"id": 1, "domain": "pt.example.com"}], user_data
        )
        assert views[0].seeding == 7
