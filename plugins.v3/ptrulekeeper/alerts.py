"""
风险判定：把「规则 + 账号数据 + 当前时间」变成一组可执行的提醒。

## 一条必须守住的边界：我们不知道用户上次手动登录是什么时候

MoviePilot 的 ``SiteUserData.updated_day`` 是**数据采集时间**，不是登录时间。
签到脚本、用户数据刷新都会更新它——恰恰是我们不能用来算"多久没登录"的那种访问。

猫站、北洋园这类"只认手动登录"的站，用采集时间当登录时间会得出完全错误的结论：
用户明明两个月没手动登录，采集时间却是今天，插件报告"状态良好"，然后号被封了。

所以本模块的登录提醒分两种，语义严格区分：

- ``LOGIN_DUE``：只在用户**自己填了**「上次手动登录日期」时才算。算出来的天数才可信。
- ``LOGIN_MANUAL_REMIND``：站点要求手动登录、但用户没填日期时给固定周期提醒，
  明确告知"不知道你上次什么时候登录的，请自己去确认"。

绝不把采集时间混进前者冒充登录时间。

## H&R 提醒同理

插件的 ``HR_ACTIVE_NO_SEED`` 只能判断"站点有 H&R 规则、但本地做种数看起来不足"，
不能判断"你当前有几个 H&R 记录"——那需要读站点的 H&R 列表，本插件不碰站点页面。
提示措辞必须留有余地。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from .models import (
    CheckinMode,
    Confidence,
    HrMode,
    LoginPolicy,
    Report,
    Risk,
    RiskKind,
    RiskLevel,
    SiteView,
    join_name,
)

# 分享率告警阈值。低于 1.0 给提醒（WARNING）；低于 0.6 判 CRITICAL。
# 这是经验值而非站点硬规则，但 0.6 以下在多数站确实会触发限流或降级，
# 值得占「需立即处理」的位置。真实分享率为 0 且账号数据可信时必然命中此档。
RATIO_WARN = 1.0
RATIO_CRITICAL = 0.6

# 登录到期前多少天开始提醒
LOGIN_WARN_DAYS = 7
# 「只认手动登录」站点在没填登录日期时的固定提醒周期
MANUAL_REMIND_DAYS = 30


def _today() -> datetime:
    """当前时间（无时区）。所有比较统一用这个，避免 tz-aware 与 naive 相减崩溃。"""
    return datetime.now()


def _parse_day(text: str) -> Optional[datetime]:
    """宽容解析日期，失败返回 None。"""
    if not text:
        return None
    raw = str(text).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%Y-%m-%dT%H:%M"):
        try:
            return datetime.strptime(raw[:19], fmt)
        except ValueError:
            continue
    return None


def _days_since(moment: datetime) -> int:
    """距今天数。负数（未来时间）按 0 处理。"""
    return max(0, (_today() - moment).days)


def _fmt_days(days: int) -> str:
    """把天数说成人话。"""
    if days <= 0:
        return "今天"
    if days < 30:
        return f"{days} 天"
    months = days // 30
    if months < 12:
        return f"{days} 天（约 {months} 个月）"
    return f"{days} 天（约 {months // 12} 年）"


def _fmt_size(size: Optional[float]) -> str:
    """
    把字节数说成人话。

    只用于通知正文里的旁证说明，精度到一位小数即可——用户在这里关心的是
    「我到底有没有下载过」，而不是精确字节。
    """
    if size is None:
        return "未知"
    try:
        value = float(size)
    except (TypeError, ValueError):
        return "未知"
    if value <= 0:
        return "0"
    for unit, base in (("TB", 1024 ** 4), ("GB", 1024 ** 3), ("MB", 1024 ** 2), ("KB", 1024)):
        if value >= base:
            return f"{value / base:.1f} {unit}"
    return f"{value:.0f} B"


# ---------------------------------------------------------------------- 单站检查


def check_login_risk(view: SiteView, last_manual_login: str = "") -> List[Risk]:
    """
    检查登录保号风险。

    :param view: 站点视图
    :param last_manual_login: 用户填写的「上次手动登录日期」，空表示未填
    :return: 风险列表
    """
    risks: List[Risk] = []
    rule = view.rule
    if rule is None:
        return risks

    # 有封存机制时按封存天数算——封存的号要求通常宽松得多，按未封存算会虚惊一场
    limit = rule.login_ban_days
    limit_label = "不登录"
    if limit is None and rule.login_ban_days_sealed is not None:
        limit = rule.login_ban_days_sealed
        limit_label = "封存状态下不登录"
    if limit is None or limit <= 0:
        return risks

    login_day = _parse_day(last_manual_login)

    if login_day is not None:
        elapsed = _days_since(login_day)
        remain = limit - elapsed
        if remain <= LOGIN_WARN_DAYS:
            level = RiskLevel.CRITICAL if remain <= 0 else RiskLevel.WARNING
            if remain <= 0:
                head = f"已超期 {_fmt_days(-remain)}"
                detail = (
                    f"你记录的登录日期是 {login_day.strftime('%Y-%m-%d')}，"
                    f"距今 {_fmt_days(elapsed)}，已超过站点 {limit} 天的{limit_label}限制。"
                )
            else:
                head = f"还剩 {_fmt_days(remain)}"
                detail = (
                    f"你记录的登录日期是 {login_day.strftime('%Y-%m-%d')}，"
                    f"距今 {_fmt_days(elapsed)}；站点要求 {limit} 天{limit_label}一次。"
                )
            risks.append(Risk(
                kind=RiskKind.LOGIN_DUE,
                level=level,
                site_domain=view.domain,
                site_name=view.display_name(),
                title=join_name(view.display_name(), head),
                detail=detail,
                suggestion=_login_suggestion(rule, view),
                dedupe_key=f"login:{view.domain}:{remain // 7}",
            ))
        return risks

    # 没记录登录日期。要求手动登录的站必须给提醒，否则用户以为插件在管，其实没人管。
    if rule.force_manual_login or rule.login_policy is LoginPolicy.AUTO_NOT_COUNT:
        risks.append(Risk(
            kind=RiskKind.LOGIN_MANUAL_REMIND,
            level=RiskLevel.WARNING,
            site_domain=view.domain,
            site_name=view.display_name(),
            title=join_name(view.display_name(), "要求手动登录，但未记录登录日期"),
            detail=(
                f"站点 {limit} 天{limit_label}会封号，且自动访问不算活跃。"
                "本插件无法得知你上次登录时间，请到站点确认后填写「上次手动登录日期」，"
                "之后才能给出准确的到期提醒。"
            ),
            suggestion="在规则里填写上次手动登录日期，或现在就登录一次站点。",
            dedupe_key=f"login_manual:{view.domain}",
        ))
    return risks


def _login_suggestion(rule: Any, view: SiteView) -> str:
    """按站点类型给出具体的登录建议。"""
    if rule.force_manual_login or rule.login_policy is LoginPolicy.AUTO_NOT_COUNT:
        return (
            "这个站只认手动登录：请在浏览器里打开站点并登录一次，"
            "签到脚本和工具访问都不计入活跃。"
        )
    if view.render:
        return "该站在 MP 里开了浏览器渲染，手动登录后记得同步更新 Cookie。"
    return f"打开 {view.mp_url or ('https://' + view.domain)} 登录一次即可。"


def check_hr_risk(view: SiteView, hr_required_seed_hours: Optional[float] = None) -> List[Risk]:
    """
    检查 H&R 相关风险。

    只做"站点有 H&R 但本地没在做种"这一类结构性提示。
    不做"你当前有几个 H&R 记录"的判断——那要读站点列表，本插件不碰。

    :param view: 站点视图
    :param hr_required_seed_hours: 用户在 HitAndRun 类插件里配置的保种时长，用于对照
    :return: 风险列表
    """
    risks: List[Risk] = []
    rule = view.rule
    if rule is None or rule.hr_mode is None:
        return risks
    if rule.hr_mode is HrMode.NONE:
        return risks

    seeding = view.seeding
    if seeding is None:
        # 拿不到做种数就不猜。宁可少报，不能误报。
        return risks
    if seeding > 0:
        return risks

    # 全站 H&R 且本地零做种，是明确的结构性风险
    level = RiskLevel.CRITICAL if rule.hr_mode is HrMode.FULL else RiskLevel.WARNING
    requirement = ""
    if rule.hr_seed_hours:
        requirement = f"要求保种 {rule.hr_seed_hours:g} 小时"
        if rule.hr_deadline_days:
            requirement += f"，且需在 {rule.hr_deadline_days:g} 天内完成"
        requirement += "。"

    detail = (
        f"站点为「{rule.hr_mode.label}」，你在这个站的做种数显示为 0。"
        f"{requirement}"
        "如果刚清空过种子，下载过的种子仍可能计入 H&R，建议到站点的 H&R 页面确认。"
    )
    if hr_required_seed_hours and rule.hr_seed_hours:
        if hr_required_seed_hours < rule.hr_seed_hours:
            detail += (
                f"\n注意：你本地保种配置是 {hr_required_seed_hours:g} 小时，"
                f"低于站点要求的 {rule.hr_seed_hours:g} 小时，存在被判 H&R 的风险。"
            )
            level = RiskLevel.CRITICAL

    risks.append(Risk(
        kind=RiskKind.HR_ACTIVE_NO_SEED,
        level=level,
        site_domain=view.domain,
        site_name=view.display_name(),
        title=join_name(view.display_name(), "有 H&R 规则但你当前没有做种"),
        detail=detail,
        suggestion="到站点 H&R 页面确认待完成记录；保种时长不足的种子先别删。",
        dedupe_key=f"hr:{view.domain}",
    ))
    return risks


def _account_data_unusable(view: SiteView) -> bool:
    """
    判断这个站的账号数字是否可信到能用来下结论。

    两类不可信：

    1. MP 明确报告了采集错误（``credential_error`` 非空）
    2. 整行账号数据都是空的——等级、做种数、做种体积全无，只有数据库默认的 0。
       这种情况说明这一行从未被成功采集过，``ratio=0`` 只是建行默认值。

    第 2 条刻意不用 ``ratio`` 本身判断：``ratio=0`` 正是要甄别的疑点，
    拿它当证据会自相矛盾。用「同行的其他字段有没有值」来判断更可靠——
    真采集成功过的账号，等级或做种数几乎不可能同时为空。

    ``upload`` / ``download`` 也算有效数据：它们和 ``ratio`` 来自同一次采集，
    有值就说明这一行确实被成功写入过。
    """
    if view.credential_error:
        return True
    has_other_data = (
        bool(view.user_level)
        or view.seeding is not None
        or view.seeding_size is not None
        or view.upload is not None
        or view.download is not None
    )
    return not has_other_data


def check_ratio_risk(view: SiteView) -> List[Risk]:
    """
    检查分享率。低于阈值给提醒。

    ## 为什么 0.0 不能当真实分享率

    MP 的 ``SiteUserData.ratio`` 数据库默认值是 ``0``（见
    ``app/db/models/siteuserdata.py``：*显式 None 必须写入 NULL；仅省略分享率时
    使用默认零值*）。也就是说 ``0.0`` 有三种完全不同的含义：

    - 这一行根本没采集成功过，``0`` 只是建行时的默认值（假警报）
    - 采集成功了，但这个账号**没有任何下载量**——此时真实分享率是 ``∞``，
      不是 0（假警报，且是最容易骗过"数据可信度"校验的一类）
    - 真的上传比例太低（真实风险）

    只有 ``None`` 才明确表示"没数据"，但采集失败时并不会写成 NULL。
    所以这里必须依次排除三类情况：

    1. ``credential_error`` 非空：MP 自己都说这次采集失败了，数字不可信
    2. 账号数据一个都没采到（等级、做种、上下行全空）：这一行从未被成功写入
    3. ``download <= 0 且 upload > 0``：无下载量，分享率无穷大

    第 3 条是 MoviePilot 采集器的既有行为导致的：``gazelle.py``、``nexus_php.py``、
    ``nexus_hhanclub.py`` 里都写着
    ``0.0 if self.download <= 0.0 else round(self.upload / self.download, 3)``，
    ``small_horse.py`` 与 ``torrent_leech.py`` 更是直接把页面上的 ``∞`` 替换成 ``0``。
    这些站的等级和做种数都有值，能顺利通过前两道校验，最终被误报成"分享率 0.00、
    可能限流封号"，还配上"下载免费种子补分享率"这种完全用不上的建议。

    真正分享率为 0 的账号（下载过、上传极少）不受这三条影响，仍会正常告警。
    """
    if _account_data_unusable(view):
        return []

    ratio = view.ratio
    if ratio is None:
        return []

    # 没有下载量时分享率是 ∞，不是 0。这一条必须在阈值比较之前拦掉：
    # MoviePilot 已经把 ratio 写成 0.0 了，落到下面任何一步都会误报。
    if view.has_no_download:
        return []

    try:
        value = float(ratio)
    except (TypeError, ValueError):
        return []
    if value >= RATIO_WARN:
        return []

    level = RiskLevel.CRITICAL if value < RATIO_CRITICAL else RiskLevel.WARNING
    rule = view.rule
    target = ""
    if rule is not None and rule.seed_min_ratio is not None:
        target = f"站点明确要求分享率不低于 {rule.seed_min_ratio:g}。"

    # 「下载过但上传太少」与「完全没有下载」在处置上完全不同：前者要补上传，
    # 后者什么都不用做。把这层区分写进正文，用户才不会照搬错误建议。
    scale = f"当前上传 {_fmt_size(view.upload)}、下载 {_fmt_size(view.download)}。"

    return [Risk(
        kind=RiskKind.SHARE_RATIO_LOW,
        level=level,
        site_domain=view.domain,
        site_name=view.display_name(),
        title=join_name(view.display_name(), f"分享率 {value:.2f}"),
        detail=(
            f"当前分享率 {value:.2f}，低于 {RATIO_WARN:g}。{target}{scale}"
            "持续低于 1.0 在多数站点会被降级或警告，低到 0.6 以下常见于限流甚至封号。"
        ),
        suggestion="优先下载免费种子补分享率；确认没有需要保种的种子可删。",
        dedupe_key=f"ratio:{view.domain}:{int(value * 10)}",
    )]


def check_credential_risk(view: SiteView) -> List[Risk]:
    """
    检查凭据有效性。

    MP 采集失败时会把错误写进 ``err_msg``，这是最可靠的失效信号——
    不用自己再去请求站点验证一遍。
    """
    risks: List[Risk] = []
    if view.credential_error:
        risks.append(Risk(
            kind=RiskKind.CREDENTIAL_INVALID,
            level=RiskLevel.WARNING,
            site_domain=view.domain,
            site_name=view.display_name(),
            title=join_name(view.display_name(), "凭据可能已失效"),
            detail=f"MoviePilot 报告：{view.credential_error}",
            suggestion="重新登录站点并更新 Cookie。开了浏览器渲染的站需在 MP 里刷新 Cookie。",
            dedupe_key=f"cred:{view.domain}",
        ))
    elif view.in_mp and not view.has_credential:
        risks.append(Risk(
            kind=RiskKind.CREDENTIAL_INVALID,
            level=RiskLevel.INFO,
            site_domain=view.domain,
            site_name=view.display_name(),
            title=join_name(view.display_name(), "未配置任何凭据"),
            detail="站点在 MoviePilot 里已添加，但没有 Cookie / API Key / Token，任何自动化都用不了。",
            suggestion="补充 Cookie 或 API Key；本插件不依赖凭据，但其他功能会。",
            dedupe_key=f"nocred:{view.domain}",
        ))
    return risks


def check_rule_risk(view: SiteView) -> List[Risk]:
    """
    检查规则档案本身的完整性与时效性。

    这两类提醒的存在意义：本插件的产出价值完全取决于规则数据质量，
    而规则数据靠不住时用户必须知道，不能用"看起来有数据"安慰自己。
    """
    risks: List[Risk] = []
    rule = view.rule

    if rule is None:
        if view.in_mp:
            risks.append(Risk(
                kind=RiskKind.RULE_INCOMPLETE,
                level=RiskLevel.INFO,
                site_domain=view.domain,
                site_name=view.display_name(),
                title=join_name(view.display_name(), "还没有规则档案"),
                detail=(
                    "这个站在 MoviePilot 里已配置，但本插件没有它的规则资料。"
                    "不代表它没有 H&R——只是不知道。"
                ),
                suggestion="到插件设置页的「录入规则」粘贴它的规则包并保存，即可补上 H&R、保种与登录要求。",
                dedupe_key=f"norule:{view.domain}",
            ))
        return risks

    missing = rule.missing_fields()
    if missing:
        risks.append(Risk(
            kind=RiskKind.RULE_INCOMPLETE,
            level=RiskLevel.INFO,
            site_domain=view.domain,
            site_name=view.display_name(),
            title=join_name(view.display_name(), f"规则缺 {len(missing)} 项"),
            detail="缺：" + "、".join(missing),
            suggestion="对照站点规则页补齐，再在插件设置页的「录入规则」粘贴保存；"
                       "不确认的项宁可留空，不要猜。",
            dedupe_key=f"incomplete:{view.domain}:{len(missing)}",
        ))

    conf = rule.effective_confidence()
    if conf is Confidence.STALE:
        risks.append(Risk(
            kind=RiskKind.RULE_STALE,
            level=RiskLevel.WARNING,
            site_domain=view.domain,
            site_name=view.display_name(),
            title=join_name(view.display_name(), "的规则可能已过时"),
            detail=f"最后更新于 {rule.updated_at}，已超过一年。站点规则常有调整。",
            suggestion="到站点规则页核对一遍，确认后把规则标为「原文已核对」。",
            dedupe_key=f"stale:{view.domain}",
        ))
    elif conf is Confidence.UNVERIFIED and rule.source.value == "builtin":
        risks.append(Risk(
            kind=RiskKind.RULE_INCOMPLETE,
            level=RiskLevel.INFO,
            site_domain=view.domain,
            site_name=view.display_name(),
            title=join_name(view.display_name(), "的规则来自预置，原文未经核对"),
            detail=(
                "内置预置只是起点。核对规则原文不等于规则适用于你——"
                "很多站对高等级用户豁免 H&R（如 GGN 的 Elite）。"
                # 这一句是 0.0.24 加的：预置里有几条的出处是转载站或第三方整理，
                # 不是站点自己的规则页。用户有权知道「这条的数字是从哪来的」，
                # 否则他会以为「预置＝官方数据」。
                # 外层已经判断了 source == "builtin"，这里只需判断有没有出处。
                + (
                    f"这条的出处是 {rule.source_url}，不是站点自己的规则页，"
                    "数字可能已被转述过。"
                    if rule.source_url
                    else "这条连出处链接都没有，不建议直接采信。"
                )
            ),
            suggestion="对照站点规则页确认原文，再确认适用等级，然后标为「原文已核对」。",
            dedupe_key=f"unverified:{view.domain}",
        ))

    # 有适用条件时必须提醒：用户很可能就是那个"不适用"的人
    if rule.applies_to_note:
        risks.append(Risk(
            kind=RiskKind.RULE_INCOMPLETE,
            level=RiskLevel.INFO,
            site_domain=view.domain,
            site_name=view.display_name(),
            title=join_name(view.display_name(), "的规则带适用条件"),
            detail=rule.applies_to_note,
            suggestion="确认你的账号等级是否满足上述条件，不满足时按更严格的要求执行。",
            dedupe_key=f"applies:{view.domain}",
        ))

    return risks


def check_checkin_risk(view: SiteView, checkin_configured: Optional[bool] = None) -> List[Risk]:
    """
    检查签到配置。

    :param view: 站点视图
    :param checkin_configured: 该站是否已配置签到；None 表示无法判断（不提醒）
    """
    rule = view.rule
    if rule is None or rule.checkin is None:
        return []
    if checkin_configured is not None and not checkin_configured:
        return [Risk(
            kind=RiskKind.CHECKIN_MISSING,
            level=RiskLevel.INFO,
            site_domain=view.domain,
            site_name=view.display_name(),
            title=join_name(view.display_name(), "有签到但未配置"),
            detail=f"站点支持{rule.checkin.label}，你还没为该站配置签到。",
            suggestion="用 AutoSignIn 等插件配置签到；本插件只做提示，不代签。",
            dedupe_key=f"checkin:{view.domain}",
        )]
    return []


# ---------------------------------------------------------------------- 总量检查


def evaluate(
    views: List[SiteView],
    last_manual_logins: Optional[Dict[str, str]] = None,
    checkin_configured: Optional[Dict[str, bool]] = None,
    hr_seed_hours: Optional[Dict[str, float]] = None,
) -> Report:
    """
    对全部站点做一次风险判定。

    ## 账号风险只对"我确实有账号"的站点检查

    ``in_mp`` 为假、也没有任何账号数据的站点，只检查规则质量，不检查账号风险。

    理由：内置预置库里有猫站、北洋园这类"只认手动登录"的站。如果对它们
    无条件发登录提醒，没在 MP 里配过猫站的用户会被推一条"请手动登录猫站"——
    他可能根本没有猫站账号。这种噪音会让用户关掉整个通知渠道，
    然后真正的封号提醒也看不到了。

    判断依据是 ``in_mp`` 或有账号数据（``user_level``/``ratio`` 非空）。
    规则质量的提醒仍然对所有站点生效，因为"你的规则库缺信息"与有没有账号无关。

    :param views: 站点视图列表
    :param last_manual_logins: 域名 → 上次手动登录日期
    :param checkin_configured: 域名 → 是否已配置签到
    :param hr_seed_hours: 域名 → 本地配置的保种小时数
    :return: 盘点报告
    """
    logins = last_manual_logins or {}
    checkins = checkin_configured or {}
    hr_hours = hr_seed_hours or {}

    risks: List[Risk] = []
    for view in views:
        domain = view.domain

        # 规则质量提醒：所有站点都要查
        risks.extend(check_rule_risk(view))

        # 账号风险：只对确实有账号的站点查
        if not _has_account(view):
            continue

        risks.extend(check_credential_risk(view))
        risks.extend(check_login_risk(view, logins.get(domain, "")))
        risks.extend(check_hr_risk(view, hr_hours.get(domain)))
        risks.extend(check_ratio_risk(view))
        risks.extend(check_checkin_risk(view, checkins.get(domain)))

    risks = _dedupe(risks)
    risks.sort(key=_risk_sort_key)

    return Report(
        generated_at=_today().strftime("%Y-%m-%d %H:%M:%S"),
        views=views,
        risks=risks,
        summary=summarize(views, risks),
        stats=build_stats(views, risks),
    )


def _has_account(view: SiteView) -> bool:
    """
    判断用户在这个站是否确实有账号。

    只看 ``in_mp`` 不够：用户可能删了 MP 里的站点配置，但账号还在。
    所以再检查有没有账号数据——有等级、分享率或上下行量，说明 MP 采集过这个号。
    上下行量必须算进来：只有它们能证明「一行零下载的账号确实存在」，
    否则那类站会被误判成「没有账号」而漏掉后续所有检查。
    """
    if view.in_mp:
        return True
    if view.user_level:
        return True
    if view.ratio is not None or view.seeding is not None:
        return True
    if view.upload is not None or view.download is not None:
        return True
    return False


def _dedupe(risks: List[Risk]) -> List[Risk]:
    """
    按 dedupe_key 去重，保留等级最高的那条。

    同一条风险可能被多个检查命中（比如凭据失效同时导致做种数读不到），
    去重避免通知里同一件事说两遍。
    """
    best: Dict[str, Risk] = {}
    order = {RiskLevel.CRITICAL: 0, RiskLevel.WARNING: 1, RiskLevel.INFO: 2}
    for risk in risks:
        key = risk.dedupe_key or f"{risk.kind.value}:{risk.site_domain}"
        current = best.get(key)
        if current is None or order.get(risk.level, 9) < order.get(current.level, 9):
            best[key] = risk
    return list(best.values())


def _risk_sort_key(risk: Risk) -> Tuple[int, str, str]:
    """排序：严重程度优先，同级别按站点名。"""
    order = {RiskLevel.CRITICAL: 0, RiskLevel.WARNING: 1, RiskLevel.INFO: 2}
    return (order.get(risk.level, 9), risk.site_name or risk.site_domain, risk.title)


def build_stats(views: List[SiteView], risks: List[Risk]) -> Dict[str, Any]:
    """
    汇总统计数字。

    ``risk_by_kind`` 计的是**条目数**，``risk_sites_by_kind`` 计的是**涉及站点数**。
    两者必须都给出：同一个站可能同时命中"缺字段 / 预置未核对 / 带适用条件"
    三条 ``RULE_INCOMPLETE``，只报条目数会让用户以为有 46 个站缺信息，
    而全站总数可能只有 42 个。
    """
    by_kind: Dict[str, int] = {}
    by_level: Dict[str, int] = {}
    sites_by_kind: Dict[str, set] = {}
    for risk in risks:
        by_kind[risk.kind.value] = by_kind.get(risk.kind.value, 0) + 1
        by_level[risk.level.value] = by_level.get(risk.level.value, 0) + 1
        sites_by_kind.setdefault(risk.kind.value, set()).add(risk.site_domain)

    in_mp = sum(1 for v in views if v.in_mp)
    with_rule = sum(1 for v in views if v.rule is not None)
    return {
        "sites": len(views),
        "in_mp": in_mp,
        "not_in_mp": len(views) - in_mp,
        "with_rule": with_rule,
        "without_rule": len(views) - with_rule,
        "risk_total": len(risks),
        "risk_by_kind": by_kind,
        "risk_by_level": by_level,
        "risk_sites_by_kind": {kind: len(domains) for kind, domains in sites_by_kind.items()},
    }


def summarize(views: List[SiteView], risks: List[Risk]) -> str:
    """
    生成一段人话摘要，用于通知正文开头。

    摘要只陈述事实和数量，不做"整体健康"之类的评价——本插件的数据
    本来就是不完整的，给结论会让人误以为已经查清了。
    """
    if not views:
        return ("规则库里还没有站点。先在 MoviePilot 里添加站点，"
                "再到插件设置页的「录入规则」粘贴规则包并保存。")

    critical = sum(1 for r in risks if r.level is RiskLevel.CRITICAL)
    warning = sum(1 for r in risks if r.level is RiskLevel.WARNING)

    parts: List[str] = [f"共 {len(views)} 个站点"]
    in_mp = sum(1 for v in views if v.in_mp)
    parts.append(f"其中 {in_mp} 个已配置到 MoviePilot")
    with_rule = sum(1 for v in views if v.rule is not None)
    if len(views) > with_rule:
        parts.append(f"{len(views) - with_rule} 个还没有规则档案")

    head = "，".join(parts) + "。"

    if critical:
        head += f"\n有 {critical} 项需要立即处理"
        if warning:
            head += f"，另有 {warning} 项需要留意。"
        else:
            head += "。"
    elif warning:
        head += f"\n有 {warning} 项需要留意，没有紧急项。"
    elif risks:
        head += f"\n有 {len(risks)} 条提示，没有紧急项。"
    else:
        head += "\n未发现需要处理的问题。"
    return head
