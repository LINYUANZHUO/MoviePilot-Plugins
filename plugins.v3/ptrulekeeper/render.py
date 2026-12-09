"""
通知内容渲染。

## 为什么通知只包含"要行动的"内容

用户装这个插件是为了不被封号，不是为了每天读一份站点百科。所以通知分两种：

- **动作型通知**（``render_alerts``）：只含需要用户动手的风险项，按严重程度排序。
  每天推送也不烦，因为"没什么事"的日子不会推。
- **摘要通知**（``render_digest``）：按周期推一次规则库整体状况，供用户知道自己漏了什么。

## 渠道差异靠 MoviePilot，插件不重复实现

宿主 ``post_message()`` 已经把内容投递到微信/企业微信/飞书/Telegram/邮箱等 20+ 渠道。
插件只需要生成**渠道无关的纯文本**——不同渠道对 Markdown 支持不一，
发 HTML 到邮件能看、发到 Telegram 就成乱码。所以这里输出纯文本加少量缩进，
在最差的渠道里也能读。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from .models import Confidence, Report, Risk, RiskLevel, SiteView

# 单条通知最多列多少项。再多用户就不看了，而且部分渠道有消息长度限制。
MAX_RISK_LINES = 20
# 标题长度上限，超长的站名会把标题挤爆
MAX_TITLE = 60


def _clip(text: str, limit: int = MAX_TITLE) -> str:
    """截断过长文本。"""
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _risk_block(risk: Risk, index: int) -> str:
    """渲染一条风险。"""
    lines = [f"{index}. {risk.level.emoji} [{risk.level.label}] {risk.title}"]
    if risk.detail:
        # 多行 detail 逐行缩进，渠道里也能看出层级
        for line in risk.detail.split("\n"):
            lines.append(f"   {line}")
    if risk.suggestion:
        lines.append(f"   → {risk.suggestion}")
    return "\n".join(lines)


def render_alerts(report: Report, max_items: int = MAX_RISK_LINES) -> str:
    """
    渲染动作型通知：只有需要处理的风险。

    :param report: 盘点报告
    :param max_items: 最多列几条
    :return: 通知正文
    """
    critical = [r for r in report.risks if r.level is RiskLevel.CRITICAL]
    warning = [r for r in report.risks if r.level is RiskLevel.WARNING]

    if not critical and not warning:
        return ""

    parts: List[str] = [report.summary, ""]

    if critical:
        parts.append(f"【需要立即处理】{len(critical)} 项")
        parts.append("")
        for index, risk in enumerate(critical[:max_items], start=1):
            parts.append(_risk_block(risk, index))
            parts.append("")

    remaining = max_items - min(len(critical), max_items)
    if warning and remaining > 0:
        parts.append(f"【需要留意】{len(warning)} 项")
        parts.append("")
        for index, risk in enumerate(warning[:remaining], start=1):
            parts.append(_risk_block(risk, index))
            parts.append("")

    shown = min(len(critical), max_items) + max(0, remaining)
    hidden = len(report.risks) - len([r for r in report.risks if r.level is RiskLevel.INFO]) - shown
    if hidden > 0:
        parts.append(f"另有 {hidden} 项未列出，请在插件页面查看。")

    parts.append(f"\n生成时间：{report.generated_at}")
    return "\n".join(parts).strip()


def render_digest(report: Report, ruleset_stats: Optional[Dict[str, Any]] = None) -> str:
    """
    渲染摘要通知：规则库整体状况。

    这个通知的价值不在于"有事没事"，而在于定期提醒用户
    「你的规则库有 N 条没核对、M 条缺关键信息」——数据质量是会腐烂的。

    :param report: 盘点报告
    :param ruleset_stats: 规则库统计（来自 ruleset.ruleset_stats）
    :return: 通知正文
    """
    parts: List[str] = [report.summary, ""]

    stats = ruleset_stats or {}
    if stats:
        parts.append("【规则库】")
        parts.append(f"共 {stats.get('total', 0)} 条规则")
        if stats.get("hr_partial"):
            parts.append(f"  部分种子 H&R：{stats['hr_partial']} 站")
        if stats.get("hr_full"):
            parts.append(f"  全站 H&R：{stats['hr_full']} 站")
        if stats.get("checkin_available"):
            parts.append(f"  有签到：{stats['checkin_available']} 站")
        force_manual = stats.get("force_manual_login") or []
        if force_manual:
            parts.append(f"  只认手动登录：{len(force_manual)} 站（{', '.join(force_manual[:5])}）")
        if stats.get("incomplete_count"):
            parts.append(f"  缺关键信息：{stats['incomplete_count']} 条，建议补齐")
        by_conf = stats.get("by_confidence") or {}
        unverified = by_conf.get("unverified", 0) + by_conf.get("stale", 0)
        if unverified:
            parts.append(f"  未经核对或可能过时：{unverified} 条")
        parts.append("")

    by_kind = (report.stats or {}).get("risk_by_kind") or {}
    sites_by_kind = (report.stats or {}).get("risk_sites_by_kind") or {}
    if by_kind:
        parts.append("【本次提醒】")
        from .models import RiskKind

        for kind in RiskKind:
            count = by_kind.get(kind.value, 0)
            if not count:
                continue
            # 一个站可能同时命中同类风险的多条（如缺字段 + 未核对 + 带适用条件），
            # 只报条目数会让人以为站数更多，所以两项都给。数量相同时不重复写。
            site_count = sites_by_kind.get(kind.value, count)
            if site_count != count:
                parts.append(f"  {kind.label}：{count} 条（涉及 {site_count} 站）")
            else:
                parts.append(f"  {kind.label}：{count} 站")
        # 这一节把不同级别的条目混在一起，明确标出纯提示项有多少，
        # 避免读者以为所有条目都要马上动手
        info_count = (report.stats or {}).get("risk_by_level", {}).get("info", 0)
        if info_count and (report.critical_count() or report.warning_count()):
            parts.append(f"  （其中 {info_count} 条为提示项，不计入上方的紧急与留意数量）")
        parts.append("")

    if report.risks:
        top = [r for r in report.risks if r.level is not RiskLevel.INFO][:5]
        if top:
            parts.append("【优先看这几条】")
            for index, risk in enumerate(top, start=1):
                parts.append(_risk_block(risk, index))
            parts.append("")

    parts.append(f"生成时间：{report.generated_at}")
    return "\n".join(parts).strip()


def render_reply_card(report: Report) -> str:
    """
    渲染一个短版本，用于即时回复（点按钮后立刻看到的反馈）。

    只给数量和最关键的一条，细节让用户去页面看。
    """
    critical = [r for r in report.risks if r.level is RiskLevel.CRITICAL]
    warning = [r for r in report.risks if r.level is RiskLevel.WARNING]

    lines = [report.summary]
    if critical:
        lines.append("")
        lines.append(f"最紧急：{critical[0].title}")
        if critical[0].suggestion:
            lines.append(f"→ {critical[0].suggestion}")
    elif warning:
        lines.append("")
        lines.append(f"最先看：{warning[0].title}")
    return "\n".join(lines)


# ---------------------------------------------------------------------- 单站详情


def render_site_detail(view: SiteView) -> str:
    """
    渲染单个站点的规则详情文本。

    用途：用户在页面上点某个站点、或在智能助手里问"XX 站规则是什么"时回复。
    字段顺序按"会不会导致封号"排列，不按数据模型顺序——用户先关心 H&R 和登录。
    """
    rule = view.rule
    lines: List[str] = [f"【{view.display_name()}】{view.domain}"]

    if rule is None:
        lines.append("暂无规则档案。这不代表该站没有 H&R 要求，只是本插件还没有它的资料。")
        if view.in_mp:
            lines.append(f"MoviePilot 中已配置（ID {view.mp_site_id}）。")
        return "\n".join(lines)

    # 来源与可信度放最前面，用户才知道后面这些数字该信几分
    conf = rule.effective_confidence()
    lines.append(f"数据来源：{rule.source.label}｜{conf.label}｜更新于 {rule.updated_at}")
    if conf is not Confidence.VERIFIED:
        lines.append("⚠ 这条规则未经人工核对，请以站点规则页为准。")
    lines.append("")

    # H&R
    if rule.hr_mode is not None:
        hr_line = f"H&R：{rule.hr_mode.label}"
        if rule.hr_seed_hours is not None:
            hr_line += f"，保种 {rule.hr_seed_hours:g} 小时"
        if rule.hr_deadline_days is not None:
            hr_line += f"，需在 {rule.hr_deadline_days:g} 天内完成"
        lines.append(hr_line)
        if rule.hr_ratio_escape is not None:
            lines.append(f"  分享率达到 {rule.hr_ratio_escape:g} 可豁免")
        if rule.hr_download_trigger is not None:
            lines.append(f"  下载量达种子 {rule.hr_download_trigger:g}% 才触发计算")
        if rule.hr_ban_threshold is not None:
            lines.append(f"  累计 {rule.hr_ban_threshold} 个 H&R 记录将封号")

    # 保种
    if rule.seed_min_hours is not None or rule.seed_min_ratio is not None:
        seeding = []
        if rule.seed_min_hours is not None:
            seeding.append(f"最低保种 {rule.seed_min_hours:g} 小时")
        if rule.seed_min_ratio is not None:
            seeding.append(f"最低分享率 {rule.seed_min_ratio:g}")
        lines.append("保种：" + "，".join(seeding))

    # 签到
    if rule.checkin is not None:
        line = f"签到：{rule.checkin.label}"
        if rule.checkin_note:
            line += f"（{rule.checkin_note}）"
        lines.append(line)

    # 登录保号 —— 用户最关心的一项
    if rule.login_ban_days is not None or rule.login_ban_days_sealed is not None:
        login = "登录："
        if rule.login_ban_days is not None:
            login += f"{rule.login_ban_days} 天不登录封号"
        if rule.login_ban_days_sealed is not None:
            if rule.login_ban_days is not None:
                login += f"，封存账号 {rule.login_ban_days_sealed} 天"
            else:
                login = f"登录：封存账号 {rule.login_ban_days_sealed} 天不登录封号"
        lines.append(login)
    if rule.force_manual_login:
        lines.append("  ⚠ 只认手动登录：自动签到、工具访问都不计入活跃")

    # 刷流与盒子
    if rule.brush_allowed is not None:
        lines.append(f"刷流：{'允许' if rule.brush_allowed else '不允许'}")
    if rule.box_allowed is not None:
        lines.append(f"盒子：{'允许' if rule.box_allowed else '不允许'}")
    if rule.box_note:
        lines.append(f"  盒子限制：{rule.box_note}")
    if rule.upload_limit_note:
        lines.append(f"  上传限制：{rule.upload_limit_note}")

    # 其他红线
    for label, value in (
        ("多 IP", rule.multi_ip_note),
        ("客户端", rule.client_note),
        ("其他红线", rule.special_note),
    ):
        if value:
            lines.append(f"{label}：{value}")
    if rule.coalition_risk:
        lines.append("⚠ 联盟连坐：本站违规可能波及其他联盟站")
    if rule.applies_to_note:
        lines.append(f"⚠ 适用条件：{rule.applies_to_note}")

    # 账号侧现状
    account: List[str] = []
    if view.user_level:
        account.append(f"等级 {view.user_level}")
    if view.ratio is not None or view.has_no_download:
        # 下载量为 0 时显示 ∞：MoviePilot 把这种情况存成了 0.0，
        # 照搬会把「零下载」说成「分享率 0」，用户看了只会白紧张。
        account.append(f"分享率 {view.ratio_display()}")
    if view.seeding is not None:
        account.append(f"做种 {view.seeding:g}")
    if account:
        lines.append("")
        lines.append("当前账号：" + "｜".join(account))
    if view.last_active:
        lines.append(f"数据更新于 {view.last_active}（这是采集时间，不是你的登录时间）")

    # 原文
    if rule.rule_text:
        lines.append("")
        lines.append("规则原文：")
        for line in rule.rule_text.strip().split("\n"):
            lines.append(f"  {line}")
    if rule.source_url:
        lines.append(f"出处：{rule.source_url}")

    return "\n".join(lines)


def render_rule_table(views: List[SiteView], max_rows: int = 40) -> str:
    """
    渲染一张规则对照表，用于"把这个站的规则发我看看"这类请求。

    用等宽对齐的纯文本表，因为通知渠道普遍不支持 Markdown 表格。
    """
    rows: List[List[str]] = []
    for view in views[:max_rows]:
        rule = view.rule
        if rule is None:
            rows.append([view.display_name()[:12], "—", "—", "—", "无档案"])
            continue
        hr = "—"
        if rule.hr_mode is not None:
            hr = rule.hr_mode.label
            if rule.hr_seed_hours is not None:
                hr += f" {rule.hr_seed_hours:g}h"
        login = "—"
        if rule.login_ban_days is not None:
            login = f"{rule.login_ban_days}天"
        elif rule.login_ban_days_sealed is not None:
            login = f"封存{rule.login_ban_days_sealed}天"
        if rule.force_manual_login:
            login = "手动" + (f" {login}" if login != "—" else "")
        checkin = rule.checkin.label if rule.checkin is not None else "—"
        rows.append([
            view.display_name()[:12],
            hr[:16],
            login[:12],
            checkin[:8],
            rule.effective_confidence().label,
        ])

    if not rows:
        return "规则库里还没有站点。"

    headers = ["站点", "H&R", "不登录封号", "签到", "可信度"]
    widths = [max(_width(headers[i]), *( _width(r[i]) for r in rows)) for i in range(len(headers))]

    def fmt(cells: List[str]) -> str:
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(cells))

    lines = [fmt(headers), "  ".join("-" * w for w in widths)]
    lines.extend(fmt(r) for r in rows)
    if len(views) > max_rows:
        lines.append(f"…共 {len(views)} 站，只列前 {max_rows} 站")
    return "\n".join(lines)


def _width(text: str) -> int:
    """
    算显示宽度：中文字符占两格。

    不对齐的话表格在等宽字体里会歪——这是纯文本表格唯一的排版手段。
    """
    return sum(2 if ord(ch) > 0x2E80 else 1 for ch in text)


# ---------------------------------------------------------------------- 通知标题


def build_title(report: Report, prefix: str = "PT 规则助手") -> str:
    """
    生成通知标题。

    标题里带数字很重要：用户扫一眼就知道要不要点开。
    """
    critical = report.critical_count()
    warning = report.warning_count()
    if critical:
        return _clip(f"{prefix}｜{critical} 项需立即处理", 100)
    if warning:
        return _clip(f"{prefix}｜{warning} 项需留意", 100)
    return _clip(f"{prefix}｜检查完成", 100)
