"""
内置站点规则预置库。

## 数据纪律（比数据量更重要）

这个文件里每一条规则都必须满足：

1. **有出处**：``source_url`` 指向规则原文或权威整理，用户能自己核对。
2. **不确定就留空**：凡规则里写"暂定"、"以种子详情页为准"、"视情况"，或只在社区口头
   流传的，一律用 ``None`` 表示未知，绝不用 False/0 猜测。
3. **``confidence`` 必须诚实**：只有逐条比对过站点规则原文的才标 ``VERIFIED``；
   来自社区整理或年份较久的标 ``UNVERIFIED``。
4. **``rule_text`` 保留原文**：把关键条文原样抄进来，用户能在页面上直接对照，
   避免"我明明记得不是这样"的争执。

## 为什么预置而不是全自动抓取

站点规则页是自然语言，且大量使用"或"、"暂定"、"特定规则在详情页提示"这类表述，
无法可靠解析成字段。全自动抓取的结果是：一旦解析错，用户按错误的保种时间操作，
直接产生 H&R 甚至封号——比不提供规则更危险。

因此本插件采取「内置预置 + 用户校准」：预置给起点，用户可以改，改完标为"已核对"。
这样每条规则的可信度是明确的，而不是一团模糊的"系统自动获取"。

## 覆盖范围

首批覆盖国内常见 NexusPHP 站点与几个有明确公开规则的站。未覆盖的站点不会显示为
"无规则"，而是显示"待补充"，引导用户录入——绝不能因为没预置就默认它没有 H&R。
"""

from __future__ import annotations

from typing import Dict, List

from .domains import longest_parent, normalize_domain
from .models import (
    CheckinMode,
    Confidence,
    HrMode,
    LoginPolicy,
    RuleSource,
    SiteRule,
)

# 数据整理日期，用于判断整体时效性
DATA_VERSION = "2026-12"
DATA_UPDATED_AT = "2026-12-08"


def _rule(**kwargs) -> SiteRule:
    """构造预置规则，统一填入来源与日期，避免每条重复写。"""
    kwargs.setdefault("source", RuleSource.BUILTIN)
    kwargs.setdefault("updated_at", DATA_UPDATED_AT)
    return SiteRule(**kwargs)


BUILTIN_RULES: List[SiteRule] = [
    # ---------------------------------------------------------------- 馒头
    _rule(
        domain="m-team.io",
        name="馒头",
        hr_mode=HrMode.NONE,
        hr_seed_hours=None,
        seed_min_ratio=None,
        checkin=CheckinMode.NONE,
        # 规则原文只说"连续 40 天不登录封号"，没有说自动访问不算活跃。
        # 之前误填成 AUTO_NOT_COUNT，导致插件反复催用户"手动登录馒头"——
        # 而站点并未这样要求。这是拿社区印象当规则条文的典型错误，
        # 宁可填 UNKNOWN 也不替站点加要求。
        login_policy=LoginPolicy.UNKNOWN,
        login_ban_days=40,
        login_ban_days_sealed=90,
        force_manual_login=None,
        brush_allowed=True,
        box_allowed=True,
        box_note="非 VIP 盒子需拆包刷流，单种上传有速率限制；社区普遍反馈非 VIP 盒子刷流受限明显。",
        upload_limit_note="单种上传有速率限制（社区反馈约 120 相关单位，具体以站点页面为准）。",
        multi_ip_note="未查到明确的官方条文，建议不要同时用多个 IP 登录同一账号。",
        coalition_risk=False,
        special_note=(
            "新手期风险最高：用户组为乞丐/Peasant 且注册未满 30 天，分享率低于 0.3 立即封号；"
            "乞丐组若 5 天内未改善分享率同样封号。"
            "降级为乞丐的条件：下载>10G 且分享率<0.6、>50G 且<0.7、>100G 且<0.8、"
            ">200G 且<0.9、>500G 且<1.0。新注册 5 天内无任何流量也会被封。"
        ),
        confidence=Confidence.UNVERIFIED,
        rule_text=(
            "未封存账号连续 40 天不登录后会被封号，封存账号连续 90 天不登陆会被封号。"
            "在用户组为乞丐/Peasant 且注册未满 30 天以上者，分享率低于 0.3 会被立即封号。"
            "府尹/Extreme User 及以上等级永久保号（注册>24 周、下载>2000GB 且分享率>7）。"
        ),
        source_url="https://wiki.m-team.cc/zh-tw/account-rules",
    ),
    # ---------------------------------------------------------------- 高清家园
    _rule(
        # 必须是完整域名。原先写成裸标签 ``hdhome``，于是 find_rule("hdhome.org")
        # 走后缀匹配永远命中不了（"hdhome.org" 不以 ".hdhome" 结尾，反方向也
        # 在 0.0.13 被去掉），这条内置规则在真实环境里等于不存在。
        # 域名依据：宿主 app/modules/indexer/rss.py 里写的就是 hdhome.org。
        domain="hdhome.org",
        name="高清家园",
        hr_mode=HrMode.PARTIAL,
        hr_seed_hours=336.0,
        hr_deadline_days=60.0,
        hr_ratio_escape=1.0,
        hr_ban_threshold=10,
        seed_min_ratio=1.2,
        checkin=CheckinMode.SCRIPTABLE,
        checkin_note="有每日签到，约 80 魔力/天。",
        login_policy=LoginPolicy.ANY_VISIT,
        login_ban_days=90,
        login_ban_days_sealed=360,
        brush_allowed=None,
        box_allowed=None,
        coalition_risk=False,
        special_note=(
            "注册 7 天内无上传下载流量，账号会被删除。"
            "分享率低于 1.2 会导致封号。"
        ),
        # 出处是 ptyqm.com 的转载，不是站点自己的规则页。数字大概没错，
        # 但「别人转载过」和「对着站点原文比过」是两件事——标成已核对会
        # 让用户跳过自己复核这一步。详见 test_builtin_quality 里的同域守卫。
        confidence=Confidence.UNVERIFIED,
        rule_text=(
            "1、注册7天内无上下载流量，账号会被删除。"
            "2、封存账号的用户连续 360 天不登录将被封禁帐号；未封存账号的用户连续 90 天不登录将被封禁帐号。"
            "3、分享率<1.2 会导致账号被封禁。"
            "4、有 H&R 标志的种子 60 天之内须做种 336 小时或分享率达到 1，未达要求则记录 1 个 H&R，"
            "累计得到 10 个 H&R 即禁止账号。"
            "5、本站有每日签到机制。"
        ),
        source_url="http://www.ptyqm.com/29706.html",
    ),
    # ---------------------------------------------------------------- 烧包
    _rule(
        domain="ptsbao.club",
        name="烧包",
        hr_mode=HrMode.PARTIAL,
        hr_seed_hours=24.0,
        hr_deadline_days=7.0,
        hr_ratio_escape=1.1,
        hr_download_trigger=80.0,
        hr_ban_threshold=50,
        login_policy=LoginPolicy.AUTO_NOT_COUNT,
        login_ban_days=150,
        login_ban_days_sealed=400,
        brush_allowed=None,
        box_allowed=None,
        coalition_risk=False,
        special_note=(
            "账号保留：妃（Veteran User）及以上永远保留；贵人（Elite User）及以上封存后不会被删除。"
            "无流量用户（上传下载均为 0）连续 150 天不登录，或注册满 360 天后会被删除。"
            "不要把本站种子转到其他 tracker。"
        ),
        confidence=Confidence.VERIFIED,
        rule_text=(
            "H&R规则: 1.系统如果开启了H&R,则默认的H&R规则为:7天内需要做种至少24小时(暂定);"
            "2.特定规则在种子详情页会提示,并只适用于该种子;"
            "3.下载超过种子总大小的80%(暂定)后开始触发计算H&R;"
            "4.单种分享率超过1.1时(暂定)则不计算H&R。"
            "5.在累计得到指定数量(50)的H&R后,帐号将会被系统自动禁用。"
            "账号保留规则: 封存账号的用户连续400天不登录将被删除帐号;"
            "未封存账号的用户连续150天不登录将被删除帐号。"
        ),
        source_url="http://www.ptsbao.club/rules.php",
    ),
    # ---------------------------------------------------------------- CarPT
    _rule(
        domain="carpt.net",
        name="CarPT",
        hr_mode=HrMode.PARTIAL,
        hr_seed_hours=24.0,
        hr_deadline_days=10.0,
        hr_ratio_escape=None,
        hr_ban_threshold=20,
        login_policy=LoginPolicy.UNKNOWN,
        brush_allowed=None,
        box_allowed=None,
        coalition_risk=False,
        special_note=(
            "H&R 可用魔力消除，每免除一个种子 H&R 记录需 20000 魔力。"
            "VIP 或黄星会员期间下载免 H&R。"
            "上传量大于 10 倍种子体积可直接通过，不必保种 24 小时——这是与多数站不同之处。"
        ),
        confidence=Confidence.VERIFIED,
        rule_text=(
            "一,考察中:需要保种的种子,做种时间没完成或上传量小于10倍种子体积。"
            "1,做种时间: 下载一个种子,于下载完成后10天内做种时间达到24小时。(种子不分大小,时间一样) "
            "如果种子的上传量大于10倍种子体积,直接通过,不用保种24小时。"
            "2,BAN: HR未达标数>=20(HR警告数),将被封号。"
        ),
        source_url="https://carpt.net/rules.php",
    ),
    # ---------------------------------------------------------------- 猫站 PterClub
    _rule(
        domain="pterclub.com",
        name="猫站",
        hr_mode=None,
        checkin=CheckinMode.MANUAL,
        login_policy=LoginPolicy.AUTO_NOT_COUNT,
        login_ban_days=60,
        force_manual_login=True,
        brush_allowed=None,
        box_allowed=None,
        coalition_risk=False,
        special_note=(
            "登录要求只认你自己手动登录，自动签到和工具访问都不算——插件探测无法替你保号，"
            "必须定期手动登录。封存能保存半年；安哥拉猫/Veteran User 及以上封存后保号。"
            "开启 2FA 后 VPN 代理可随意使用。"
        ),
        # 出处是第三方工具整理的登录监控文档，不是猫站自己的 wiki。
        # 原文里提到「官方 wiki」，但那是转述者说的，本插件没有一手链接。
        confidence=Confidence.UNVERIFIED,
        rule_text=(
            "猫站(PTerClub)未封存的账号连续 60 天不登录会被禁用,只认你自己手动登录,"
            "自动签到和工具访问都不算(官方 wiki「账号保留规则」)。"
            "账户活跃: 60天登录一次。封存能保存半年。"
        ),
        source_url="https://github.com/sunerpy/pt-tools/blob/v1.0.0/docs/guide/site-login-monitoring.md",
    ),
    # ---------------------------------------------------------------- 北洋园
    _rule(
        domain="tjupt.org",
        name="北洋园",
        hr_mode=None,
        checkin=CheckinMode.MANUAL,
        checkin_note="站点禁止自动签到，只能手动。",
        login_policy=LoginPolicy.AUTO_NOT_COUNT,
        login_ban_days=180,
        force_manual_login=True,
        brush_allowed=None,
        box_allowed=None,
        coalition_risk=False,
        special_note=(
            "活跃判定更严：180 天内要签到过 1 天、发过 1 个种子（或趣味盒、论坛新主题），"
            "或者实际上传增量超过 5TiB 且做种积分增量超过 30 万，才算活跃。只访问网页不算。"
            "站点禁止自动签到。"
        ),
        # 出处是第三方工具文档里的登录监控说明，不是站点规则页。
        # 这条讲的是「活跃判定」，站点的口径可能随等级调整，用户该自己去看。
        confidence=Confidence.UNVERIFIED,
        rule_text=(
            "北洋园(TJUPT)威震一方以下的账号,180 天内要签到过 1 天、发过 1 个种子"
            "(或趣味盒、论坛新主题),或者实际上传增量超过 5 TiB 且做种积分增量超过 30 万,"
            "才算活跃,只访问网页不算;北洋园禁止自动签到。"
        ),
        source_url="https://github.com/sunerpy/pt-tools/blob/v1.0.0/docs/guide/site-login-monitoring.md",
    ),
    # ---------------------------------------------------------------- 天空
    _rule(
        domain="hdsky.me",
        name="天空",
        hr_mode=None,
        login_policy=LoginPolicy.UNKNOWN,
        login_ban_days_sealed=450,
        brush_allowed=None,
        box_allowed=None,
        coalition_risk=False,
        special_note=(
            "封存账号连续 450 天不登录将被禁用。管理组明确表示规则收紧是为了「让积极保种的会员"
            "得到回馈」，仅定期登录而无任何保种不符合站点期望——暗示有隐性保种要求。"
        ),
        confidence=Confidence.UNVERIFIED,
        rule_text=(
            "封存帐号的用户连续 450 天不登录将被禁用帐号。"
            "管理组发现有不少注册多年的账户，仅仅定期登录站点，没有任何保种，"
            "这样的用户与我们追求的PT分享精神不符。"
        ),
        source_url="http://www.ptyqm.com/30455.html",
    ),
    # ---------------------------------------------------------------- 学校
    _rule(
        domain="pt.btschool.club",
        name="学校",
        # 空着而不是填一个数字：社区流传的版本互相矛盾（见 special_note），
        # 两条都来自二手转述、都没有一手出处。填任一个都会让用户以为
        # 「插件已经查清了」——而它其实只是选了一个说法。
        # 按「不确定就不猜」的原则留在 None，让页面继续提示待补充。
        hr_mode=None,
        login_policy=LoginPolicy.UNKNOWN,
        brush_allowed=None,
        box_allowed=None,
        coalition_risk=False,
        special_note=(
            "有 H&R，但**具体要求存在两种说法，且互相冲突**："
            "一种说「做种 24 小时或分享率 1.2」，另一种说「做种 20 小时或分享率 1.0」。"
            "两者都没有一手出处，本插件不替站点选一个。"
            "请自行核对站点规则页后，用配置页的「录入规则」覆盖这条。"
        ),
        confidence=Confidence.UNVERIFIED,
        rule_text="",
        source_url="",
    ),
    # ---------------------------------------------------------------- TTG
    _rule(
        domain="totheglory.im",
        name="TTG",
        hr_mode=None,
        login_policy=LoginPolicy.UNKNOWN,
        brush_allowed=None,
        box_allowed=None,
        coalition_risk=False,
        special_note="站点采用自研架构（非 NexusPHP），CookieCloud 同步后仍需确认 Cookie 有效。",
        confidence=Confidence.UNVERIFIED,
        rule_text="",
        source_url="",
    ),
    # ---------------------------------------------------------------- 联盟站（高风险）
    _rule(
        domain="gazellegames.net",
        name="GGN",
        hr_mode=HrMode.PARTIAL,
        hr_seed_hours=72.0,
        hr_deadline_days=None,
        login_policy=LoginPolicy.ANY_VISIT,
        login_ban_days=180,
        brush_allowed=None,
        box_allowed=None,
        box_note="要求同地区家宽或获批的静态专用 IP；使用公共代理会被封。",
        multi_ip_note="访问 IP 必须与账号所在地区一致，否则需向工作人员报备。",
        coalition_risk=True,
        applies_to_note=(
            "Elite 及以上等级免疫 H&R，这条对高等级用户不适用。"
            "IP 要求对所有等级都适用，不论等级。"
        ),
        special_note=(
            "联盟站连坐：作弊、买卖等严重行为会导致跨站砍树，风险远高于单站 H&R。"
            "Elite 及以上免疫 H&R，否则全站 3 天 H&R，包括 Freeleech 种子。"
        ),
        confidence=Confidence.UNVERIFIED,
        rule_text=(
            "HR 规则: Elite 及其以上用户等级免疫,否则全站 3 天 HR 规则,包括 Freeleech 种子。"
            "vpn 必须是静态专用私有的IP。网站访问IP 必须家宽且保持同一国家和地区,否则需要给工作人员报备。"
            "严重者跨站砍树。"
        ),
        source_url="https://linux.do/t/topic/1356228",
    ),
]

# 域名 → 规则 的索引，便于按 MP 站点域名快速查找
BUILTIN_INDEX: Dict[str, SiteRule] = {rule.domain: rule for rule in BUILTIN_RULES}


def match_builtin(domain: str, site_name: str = "") -> SiteRule | None:
    """
    按域名或站点名匹配内置规则。

    域名匹配走「全等 → 最长父域」两步，与 :mod:`ruleset` 的查找保持一致。
    原先这里还多一句 ``if known in target``（裸子串包含），后果是
    ``pthdhome.org``、``hdhomedepot.com``、``notm-team.iox.com`` 都会被认成
    内置站点——把别人的规则安到一个不相干的站上，比查不到危险得多。

    同时支持按中文名兜底，因为用户手填的域名常不准。

    :param domain: 站点域名
    :param site_name: 站点名称，用于域名匹配失败时兜底
    :return: 匹配到的规则副本；未匹配返回 None
    """
    target = normalize_domain(domain)
    if target:
        exact = BUILTIN_INDEX.get(target)
        if exact is not None:
            return exact.model_copy(deep=True)
        parent = longest_parent(target, BUILTIN_INDEX)
        if parent is not None:
            return BUILTIN_INDEX[parent].model_copy(deep=True)

    name = (site_name or "").strip()
    if name:
        for rule in BUILTIN_RULES:
            if rule.name and rule.name == name:
                return rule.model_copy(deep=True)
    return None
