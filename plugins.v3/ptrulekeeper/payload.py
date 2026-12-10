"""
页面数据出口。

Vue 前端不直接读 Python 对象，所有数据都要在这里转成 JSON-safe 的字典。
把这个转换单独放一层，是为了三件事：

1. **可测**。转换规则（哪个字段用 effective 值、分享率怎么显示、null 怎么处理）
   全部集中在这里，能脱离宿主直接断言，不用起插件。
2. **前后端口径唯一**。JSON 模式页面和 Vue 页面曾经各算一套数字，出现过
   「顶部说缺档案站点 0、下面分组列出 5 个」这种自相矛盾。现在两边都从这里取。
3. **前端不做业务判断**。置信度是否降级、分享率该显示 ∞ 还是数字，
   都由后端算好。前端只负责排版，这样换界面不会改变结论。

设计约束（沿用 models.py 的原则）：

- 未知就是 ``None``，不填 0、不填 False。``None``（没查到）和 ``False``
  （查到了，不允许）在页面上是完全不同的两件事，混用会误导用户做决策。
- 每条规则都带**生效后**的可信度 ``confidence``，而不是原始值。标了 VERIFIED
  但缺原文摘录的历史数据会被降级为 UNVERIFIED——不能让页面上出现一个
  用户无从核实的「已核对」。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .models import Confidence, Report, Risk, RiskLevel, SiteRule, SiteView
from .ruleset import ruleset_stats


def _conf(rule: Optional[SiteRule]) -> Optional[Confidence]:
    """规则生效后的可信度。缺规则时为 None。"""
    return rule.effective_confidence() if rule is not None else None


def site_payload(view: SiteView) -> Dict[str, Any]:
    """
    单个站点的展示数据。

    ``ratio`` 与 ``ratio_text`` 同时给出：前者是数值，供前端做配色判断；
    后者是展示文本，已经把「零下载 → ∞」这条规则算进去了。前端若自己
    从 ``ratio`` 推文本，会把 ``0.0`` 直接显示成「0」，正是踩过两次的坑。
    """
    rule = view.rule
    conf = _conf(rule)
    return {
        "domain": view.domain,
        "name": view.display_name(),
        "in_mp": view.in_mp,
        "mp_active": view.mp_active,
        "has_credential": view.has_credential,
        "credential_type": view.credential_type,
        "credential_error": view.credential_error,
        "user_level": view.user_level,
        # 数值与文本分开给：前端拿 ratio 做配色，拿 ratio_text 显示
        "ratio": view.ratio,
        "ratio_text": view.ratio_display(),
        "no_download": view.has_no_download,
        "seeding": view.seeding,
        "seeding_size": view.seeding_size,
        "upload": view.upload,
        "download": view.download,
        "last_active": view.last_active,
        "has_rule": rule is not None,
        "confidence": conf.value if conf else None,
        "confidence_label": conf.label if conf else "",
        # 原始 confidence 与生效值可能不同，降级时要让用户看得出来
        "confidence_downgraded": bool(
            rule is not None and rule.confidence is not conf
        ),
        "source": rule.source.value if rule else None,
        "source_label": rule.source.label if rule else "",
        "rule": rule_payload(rule) if rule is not None else None,
    }


def rule_payload(rule: SiteRule) -> Dict[str, Any]:
    """
    规则档案的明细，供单站详情渲染。

    字段平铺而不是分组嵌套：前端要按「会不会封号」重排顺序，分组结构会
    把它锁死在后端的排列里。值为 None 的一律原样传 None，由前端决定
    「未查到」怎么显示。
    """
    return {
        "domain": rule.domain,
        "name": rule.name,
        "hr_mode": rule.hr_mode.value if rule.hr_mode is not None else None,
        "hr_mode_label": rule.hr_mode.label if rule.hr_mode is not None else "",
        "hr_seed_hours": rule.hr_seed_hours,
        "hr_deadline_days": rule.hr_deadline_days,
        "hr_ratio_escape": rule.hr_ratio_escape,
        "hr_download_trigger": rule.hr_download_trigger,
        "hr_ban_threshold": rule.hr_ban_threshold,
        "seed_min_hours": rule.seed_min_hours,
        "seed_min_ratio": rule.seed_min_ratio,
        "checkin": rule.checkin.value if rule.checkin is not None else None,
        "checkin_label": rule.checkin.label if rule.checkin is not None else "",
        "checkin_note": rule.checkin_note,
        "login_policy": (
            rule.login_policy.value if rule.login_policy is not None else None
        ),
        "login_ban_days": rule.login_ban_days,
        "login_ban_days_sealed": rule.login_ban_days_sealed,
        "force_manual_login": rule.force_manual_login,
        "brush_allowed": rule.brush_allowed,
        "box_allowed": rule.box_allowed,
        "box_note": rule.box_note,
        "upload_limit_note": rule.upload_limit_note,
        "multi_ip_note": rule.multi_ip_note,
        "client_note": rule.client_note,
        "coalition_risk": rule.coalition_risk,
        "special_note": rule.special_note,
        "applies_to_note": rule.applies_to_note,
        "rule_text": rule.rule_text,
        "source_url": rule.source_url,
        "updated_at": rule.updated_at,
        "is_complete": rule.is_complete(),
        # 缺哪些关键字段，详情页直接列出，省得用户自己对
        "missing_fields": rule.missing_fields(),
        "is_traceable": rule.is_traceable,
    }


def risk_payload(risk: Risk) -> Dict[str, Any]:
    """一条风险的展示数据。"""
    return {
        "kind": risk.kind.value,
        "kind_label": risk.kind.label,
        "level": risk.level.value,
        "level_label": risk.level.label,
        "domain": risk.site_domain,
        "site": risk.site_name or risk.site_domain,
        "title": risk.title,
        # detail 按行拆好：前端直接 v-for，不用自己在模板里 split
        "detail_lines": [
            x.strip() for x in (risk.detail or "").splitlines() if x.strip()
        ],
        "suggestion": risk.suggestion,
    }


def report_payload(
    report: Report,
    views: Optional[List[SiteView]],
    rules: Optional[Dict[str, SiteRule]] = None,
) -> Dict[str, Any]:
    """
    详情页所需的完整数据。

    :param report: 最近一次检查结果
    :param views: 站点视图（含 MP 侧账号数据）。``report.views`` 可能为空，
        这里单独接收是为了兼容「报告已生成但视图还没刷新」的时刻。
    :param rules: 规则库，用于统计。不传则按 views 反推。
    :return: 前端可直接渲染的字典
    """
    all_views = views if views is not None else list(report.views or [])
    if rules is None:
        rules = {v.domain: v.rule for v in all_views if v.rule is not None}

    stats = ruleset_stats(rules)

    # 分组口径与分组本身必须同源，否则会出现「顶部 0 个、下面 5 个」。
    # 这里统一按「已配进 MP 但没有规则」算，正是页面中间那组的定义。
    without_rule = [v for v in all_views if v.in_mp and v.rule is None]
    action = [
        r for r in report.risks
        if r.kind.value in ACTION_KINDS
    ]

    # 可信度统计必须按**生效值**重算，不能直接用 ruleset_stats 的 by_confidence：
    # 后者数的是 rule.confidence 原始字段，而页面展示的是 effective_confidence()。
    # 两者对「标了已核对但拿不出原文」的历史数据不一致——直接用会让占比虚高，
    # 页面出现「100% 原文已核对」而每条都点不开原文。这正是这条测试抓到的。
    by_conf: Dict[str, int] = {}
    for rule in rules.values():
        conf = rule.effective_confidence()
        by_conf[conf.value] = by_conf.get(conf.value, 0) + 1
    effective_ratio = (
        int(round(by_conf.get(Confidence.VERIFIED.value, 0) / len(rules) * 100))
        if rules else 0
    )

    return {
        "generated_at": report.generated_at,
        "summary": report.summary,
        "stats": {
            "sites": len(all_views),
            "in_mp": sum(1 for v in all_views if v.in_mp),
            "without_rule": len(without_rule),
            "action": len(action),
            "risks": len(report.risks),
            "critical": report.critical_count(),
            "warning": report.warning_count(),
            "rules_total": len(rules),
            "rules_verified": by_conf.get(Confidence.VERIFIED.value, 0),
            "rules_unverified": by_conf.get(Confidence.UNVERIFIED.value, 0),
            "rules_stale": by_conf.get(Confidence.STALE.value, 0),
            "rules_incomplete": stats.get("incomplete_count", 0),
            "verified_ratio": effective_ratio,
            "data_version": stats.get("data_version", ""),
            "data_updated_at": stats.get("data_updated_at", ""),
        },
        "risks": [risk_payload(r) for r in report.risks],
        "sites": [site_payload(v) for v in all_views],
        "groups": {
            "action": [r.kind.value for r in action],
            # 站点三组，与页面分组顺序一致：无规则在前，因为风险未知最要紧
            "mp_no_rule": [v.domain for v in all_views if v.in_mp and v.rule is None],
            "mp_with_rule": [
                v.domain for v in all_views if v.in_mp and v.rule is not None
            ],
            "rule_only": [v.domain for v in all_views if not v.in_mp],
        },
    }


#: 归入「账号风险」组的风险类型——会直接影响账号存活，必须马上处理。
#:
#: 与 page.py 的 ``_RISK_GROUP_OF`` 必须保持一致：页面分组和顶部「需立即处理」
#: 是同一个数字的两种呈现，口径一旦分叉，用户就会看到两个互相矛盾的计数。
ACTION_KINDS = frozenset({
    "login_due",
    "share_ratio_low",
    "credential_invalid",
    "hr_active_no_seed",
})


def confidence_groups(report: Report) -> Dict[str, int]:
    """
    按可信度统计风险里涉及的站点数，供前端画可信度说明。

    单独成函数是因为它要覆盖「规则库为空但站点很多」这种状态：
    此时 ruleset_stats 全是 0，容易被误读成「规则都核对过了」。
    """
    groups: Dict[str, int] = {
        Confidence.VERIFIED.value: 0,
        Confidence.UNVERIFIED.value: 0,
        Confidence.STALE.value: 0,
    }
    for view in report.views or []:
        conf = _conf(view.rule)
        if conf is not None:
            groups[conf.value] = groups.get(conf.value, 0) + 1
    return groups
