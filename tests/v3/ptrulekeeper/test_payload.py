"""
页面数据出口测试。

这一层是前后端唯一的数字来源，所以测的不是「字段有没有传过去」，
而是**口径有没有分叉**：

1. 顶部计数与下方分组的条目数必须来自同一份数据。历史上它们各算一次，
   结果顶部显示「缺档案站点 0」，下方却列出 5 个站点。
2. 分享率必须同时给数值与文本。零下载要显示 ∞，不能被 MP 存的 0.0 骗成 0。
3. 可信度必须是生效值。标了「已核对」但拿不出原文的规则要被降级。
4. None 不能变成 0——「没查到」和「查到了是 0」是两件不同的事。
"""

from __future__ import annotations

import pytest

from plugins.v3.ptrulekeeper import payload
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


def _rule(domain: str = "a.com", *, confidence=Confidence.UNVERIFIED,
          source=RuleSource.BUILTIN, traceable: bool = True, **kw) -> SiteRule:
    base = dict(
        domain=domain,
        name=domain.split(".")[0],
        source=source,
        confidence=confidence,
        rule_text="原文" if traceable else "",
        source_url="https://example.com/rules" if traceable else "",
    )
    base.update(kw)
    return SiteRule(**base)


def _view(domain: str = "a.com", *, in_mp: bool = True,
          rule: SiteRule | None = None, **kw) -> SiteView:
    return SiteView(domain=domain, in_mp=in_mp, rule=rule, **kw)


def _risk(kind: RiskKind = RiskKind.LOGIN_DUE,
          level: RiskLevel = RiskLevel.CRITICAL,
          domain: str = "a.com") -> Risk:
    return Risk(
        kind=kind, level=level, site_domain=domain,
        site_name=domain.split(".")[0], title="标题",
        detail="第一行\n第二行\n\n第三行", suggestion="建议",
    )


def _report(views=None, risks=None) -> Report:
    return Report(generated_at="2026-12-09 14:00:00",
                  views=views or [], risks=risks or [])


# ---------------------------------------------------------------- 口径一致性


def test_action_count_matches_group_list():
    """
    「需立即处理」的数字必须等于分组里的条目数。

    这两个值曾经各算一遍，导致顶部说 3、点开只有 2 条。
    """
    views = [_view("a.com", rule=_rule("a.com"))]
    risks = [
        _risk(RiskKind.LOGIN_DUE, RiskLevel.CRITICAL, "a.com"),
        _risk(RiskKind.SHARE_RATIO_LOW, RiskLevel.CRITICAL, "a.com"),
        _risk(RiskKind.RULE_INCOMPLETE, RiskLevel.WARNING, "a.com"),
    ]
    data = payload.report_payload(_report(views, risks), views)
    assert data["stats"]["action"] == len(data["groups"]["action"]) == 2


def test_without_rule_count_matches_group_list():
    """
    「缺档案站点」必须等于「已配 MP 但无规则」组的长度。

    这个数字以前从不存在的 stats 键里读，恒为 0，而下面明明列着一堆站点。
    """
    views = [
        _view("a.com", rule=_rule("a.com")),
        _view("b.com", rule=None),
        _view("c.com", rule=None),
        _view("d.com", in_mp=False, rule=_rule("d.com")),   # 只在规则库，不算缺档案
    ]
    data = payload.report_payload(_report(views), views)
    assert data["stats"]["without_rule"] == 2
    assert data["stats"]["without_rule"] == len(data["groups"]["mp_no_rule"])


def test_site_groups_partition_all_sites():
    """三个站点分组必须恰好划分全部站点，不重不漏。"""
    views = [
        _view("a.com", rule=_rule("a.com")),
        _view("b.com", rule=None),
        _view("c.com", in_mp=False, rule=_rule("c.com")),
    ]
    data = payload.report_payload(_report(views), views)
    grouped = (data["groups"]["mp_no_rule"] + data["groups"]["mp_with_rule"]
               + data["groups"]["rule_only"])
    assert sorted(grouped) == sorted(v.domain for v in views)
    assert data["stats"]["sites"] == len(grouped) == 3


def test_unknown_risk_kind_is_not_counted_as_action():
    """
    未知风险类型不得进「账号风险」。

    新增一种风险时最坏的结果是被归到「稍后再看」，而不是被这个集合漏掉后
    错误地算进「需立即处理」吓人一跳。
    """
    assert "brand_new_kind" not in payload.ACTION_KINDS


def test_action_kinds_cover_all_action_risk_kinds():
    """归入账号风险的类型必须齐全，漏一个就会少报一条严重问题。"""
    # 这几种都会直接影响账号存活，必须在 ACTION_KINDS 里
    for kind in (RiskKind.LOGIN_DUE, RiskKind.SHARE_RATIO_LOW,
                 RiskKind.CREDENTIAL_INVALID, RiskKind.HR_ACTIVE_NO_SEED):
        assert kind.value in payload.ACTION_KINDS, kind


# ---------------------------------------------------------------- 分享率


def test_ratio_gives_both_number_and_text():
    """数值与文本都要给，前端不该自己拼。"""
    view = _view("a.com", rule=_rule("a.com"), ratio=2.416, upload=8e12, download=3e12)
    data = payload.site_payload(view)
    assert data["ratio"] == 2.416          # 原值，供配色判断
    assert data["ratio_text"] == "2.42"    # 两位小数，供显示
    assert data["no_download"] is False


def test_zero_download_shows_infinity_not_zero():
    """
    下载量为 0 时展示 ∞。

    MoviePilot 的采集器在 download<=0 时会把 ratio 直接写成 0.0，
    照搬过来就是「分享率 0，即将封号」的误报。这个坑踩过两次。
    """
    view = _view("a.com", rule=_rule("a.com"), ratio=0.0, upload=5e11, download=0.0)
    data = payload.site_payload(view)
    assert data["no_download"] is True
    assert data["ratio_text"] == "∞"
    assert data["ratio"] == 0.0  # 原始值不改，前端配色要知道这是特殊情形


def test_missing_ratio_is_unknown_not_zero():
    """没读到数据时是 None，不能伪装成 0。"""
    view = _view("a.com", ratio=None)
    data = payload.site_payload(view)
    assert data["ratio"] is None
    assert data["ratio_text"] == "—"


# ---------------------------------------------------------------- 可信度


def test_confidence_is_effective_value_not_raw():
    """
    标了 VERIFIED 但拿不出原文的规则，对外必须是 UNVERIFIED。

    否则页面上会出现一个用户无从核实的「原文已核对」。
    """
    rule = _rule("a.com", confidence=Confidence.VERIFIED, traceable=False)
    data = payload.site_payload(_view("a.com", rule=rule))
    assert data["confidence"] == Confidence.UNVERIFIED.value
    assert data["confidence_downgraded"] is True


def test_no_downgrade_for_traceable_rule():
    """能溯源的规则不降级，也不该误报降级。"""
    rule = _rule("a.com", confidence=Confidence.VERIFIED, traceable=True)
    data = payload.site_payload(_view("a.com", rule=rule))
    assert data["confidence"] == Confidence.VERIFIED.value
    assert data["confidence_downgraded"] is False


def test_verified_ratio_reflects_effective_confidence():
    """
    可信度占比要用生效值算。

    两条「标为已核对但无原文」的规则不能把占比抬到 100%。
    """
    views = [
        _view("a.com", rule=_rule("a.com", confidence=Confidence.VERIFIED, traceable=False)),
        _view("b.com", rule=_rule("b.com", confidence=Confidence.VERIFIED, traceable=False)),
    ]
    data = payload.report_payload(_report(views), views)
    assert data["stats"]["verified_ratio"] == 0, "不可溯源的规则不能算已核对"
    assert data["stats"]["rules_unverified"] == 2


def test_empty_ruleset_ratio_is_zero():
    """规则库为空时占比是 0，而不是某个看起来正常的数。"""
    data = payload.report_payload(_report([]), [])
    assert data["stats"]["verified_ratio"] == 0
    assert data["stats"]["rules_total"] == 0


# ---------------------------------------------------------------- None 语义


def test_rule_payload_keeps_none_distinct_from_empty():
    """
    未查到的字段保持 None，不填 False / 0。

    ``hr_mode=None``（没查到）与 ``hr_mode="none"``（查到了，无 H&R）
    在页面上必须能区分，否则用户会以为站点真的没有 H&R。
    """
    rule = _rule("a.com")  # 什么都没填
    data = payload.rule_payload(rule)
    assert data["hr_mode"] is None
    assert data["hr_mode_label"] == ""
    assert data["box_allowed"] is None
    assert data["login_ban_days"] is None


def test_rule_payload_reports_false_as_false():
    """查到了「不允许」时是 False，不能被吞成 None。"""
    rule = _rule("a.com", box_allowed=False, brush_allowed=True)
    data = payload.rule_payload(rule)
    assert data["box_allowed"] is False
    assert data["brush_allowed"] is True


def test_rule_payload_lists_missing_fields():
    """缺关键信息的规则要把字段名列出来，用户才知道该补什么。"""
    rule = _rule("a.com")
    data = payload.rule_payload(rule)
    assert data["is_complete"] is False
    assert data["missing_fields"], "不完整的规则必须给出缺失字段"


def test_site_without_rule_has_null_confidence():
    """没有规则的站点，置信度是 None 而不是空字符串或 grey。"""
    data = payload.site_payload(_view("a.com", rule=None))
    assert data["has_rule"] is False
    assert data["confidence"] is None
    assert data["rule"] is None


# ---------------------------------------------------------------- 风险


def test_risk_detail_is_split_into_lines():
    """风险明细按行拆好，空行丢掉，前端直接 v-for。"""
    data = payload.risk_payload(_risk())
    assert data["detail_lines"] == ["第一行", "第二行", "第三行"]


def test_risk_level_label_is_chinese():
    """级别要有中文标签，前端不该自己映射。"""
    data = payload.risk_payload(_risk(level=RiskLevel.CRITICAL))
    assert data["level"] == "critical"
    assert data["level_label"] == "严重"


def test_risk_without_detail_gives_empty_list():
    """没有明细时给空列表，不是 [""]。"""
    risk = Risk(kind=RiskKind.RULE_INCOMPLETE, level=RiskLevel.WARNING,
                site_domain="a.com", title="t", detail="")
    assert payload.risk_payload(risk)["detail_lines"] == []


# ---------------------------------------------------------------- 序列化


def test_payload_is_json_serializable():
    """
    整个 payload 必须能直接 json.dumps。

    前端拿到的是 JSON，任何 datetime / Enum 泄漏进来都会在运行期炸掉，
    而这类错误在单测里不序列化就发现不了。
    """
    import json

    views = [_view("a.com", rule=_rule("a.com"), ratio=1.5, upload=1e9, download=1e9)]
    risks = [_risk()]
    data = payload.report_payload(_report(views, risks), views)
    json.dumps(data)  # 不抛异常即可


def test_ratio_is_zero_when_no_rules():
    """规则库为空时占比是 0，且不抛除零异常。"""
    data = payload.report_payload(_report([]), [])
    assert data["stats"]["verified_ratio"] == 0
    assert data["stats"]["rules_total"] == 0


def test_verified_ratio_rounds_to_nearest_int():
    """占比取整到最近整数，不做截断。"""
    views = [
        _view("a.com", rule=_rule("a.com", confidence=Confidence.VERIFIED)),
        _view("b.com", rule=_rule("b.com", confidence=Confidence.VERIFIED)),
        _view("c.com", rule=_rule("c.com", confidence=Confidence.VERIFIED)),
        _view("d.com", rule=_rule("d.com", confidence=Confidence.UNVERIFIED)),
        _view("e.com", rule=_rule("e.com", confidence=Confidence.UNVERIFIED)),
        _view("f.com", rule=_rule("f.com", confidence=Confidence.UNVERIFIED)),
        _view("g.com", rule=_rule("g.com", confidence=Confidence.UNVERIFIED)),
    ]
    data = payload.report_payload(_report(views), views)
    # 3/7 = 42.857… 四舍五入为 43
    assert data["stats"]["verified_ratio"] == 43
