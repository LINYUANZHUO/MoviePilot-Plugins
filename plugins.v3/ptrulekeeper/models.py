"""
PT 规则助手的数据模型。

设计要点（与常见"站点信息插件"的关键差异）：

1. **每条规则必须带来源与置信度**。规则数据有三种来路：插件内置预置、用户手动录入、
   页面对照抓取。三者可信度不同，混在一起展示会误导用户——错误的规则比没有规则更害人，
   因为它会让人做出错误决策（比如以为某站允许盒子，结果被 ban）。所以 ``source`` 与
   ``confidence`` 是必填字段，而不是可选项。

2. **未知就说未知，不要用默认值冒充**。规则的很多字段在真实站点里根本没写明，或者写着
   "暂定"、"以种子详情页为准"。这类情况一律用 ``None`` 表示"未知"，绝不用 False/0 填充。
   ``None`` 和 ``False`` 在语义上完全不同：前者是"没查到"，后者是"查到了，是不允许"。

3. **只描述事实，不做执行**。本插件不签到、不刷流、不下种，只整理规则并提醒风险。
   因此模型里没有任何"动作"字段，避免后续误加自动化逻辑。
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


def _is_cjk(char: str) -> bool:
    """
    这个字符是否属于「不需要和前后文留空格」的书写系统。

    覆盖 CJK 汉字、扩展 A、兼容区，以及全角标点（「」《》等）和中文标点。
    全角标点也算进来是有原因的：站名「家园（新）」后面接「的规则」时，
    右边那个 ``）`` 已经带足了视觉间隙，再补一个空格反而更空。
    """
    if not char:
        return False
    code = ord(char)
    return (
        0x4E00 <= code <= 0x9FFF        # CJK 统一汉字
        or 0x3400 <= code <= 0x4DBF     # 扩展 A
        or 0xF900 <= code <= 0xFAFF     # 兼容汉字
        or 0x3000 <= code <= 0x303F     # CJK 标点（「」《》、。）
        or 0xFF00 <= code <= 0xFFEF     # 全角字符
        or 0x3040 <= code <= 0x30FF     # 日文假名（站名里偶见）
    )


def join_name(name: str, rest: str) -> str:
    """
    把站名和它后面的说明文字拼起来，按需决定要不要插空格。

    ## 为什么不能直接写 f"{name} 的规则"

    中文排版里汉字之间不加空格，``家园 的规则`` 中间多一个空格，读起来像
    排版漏了。但站名可能是拉丁文——``CarPT 的规则`` **必须**有空格，否则
    两个词粘成 ``CarPT的规则``。同一个字符串模板没法同时满足这两种。

    ## 为什么不在调用处各写一个 if

    这类拼接在本项目里有十几个点（``alerts.py`` 的风险标题、``agent.py``
    的工具描述）。逐个写判断的后果不是「写错一次」，而是**每个点各错一次，
    而且新加的点一定会漏**——毕竟它看起来只是拼个字符串。
    收进一个函数，新加的地方没有别的写法可选。

    :param name: 站名，可能中文、可能拉丁、也可能是域名
    :param rest: 紧跟其后的中文说明，如 ``"的规则可能已过时"``
    :return: 拼好的字符串。``rest`` 以 ASCII 字符开头时总是带空格。
    """
    name = (name or "").strip()
    rest = (rest or "").lstrip()
    if not name:
        return rest
    if not rest:
        return name
    if _is_cjk(name[-1]):
        return name + rest
    # 拉丁站名（CarPT / HDSky / 域名）与后面的汉字之间要有空格。
    # rest 已 lstrip 过，所以这里一定需要补一个，不会出现两个空格。
    return name + " " + rest


class RuleSource(str, Enum):
    """规则数据的来源。展示时必须明确标出，用户才知道该不该信。"""

    BUILTIN = "builtin"        # 插件内置预置
    USER = "user"              # 用户手动录入或修改
    SCRAPED = "scraped"        # 从站点页面抓取
    IMPORTED = "imported"      # 从别人分享的规则包导入

    @property
    def label(self) -> str:
        """中文展示名。"""
        return {
            RuleSource.BUILTIN: "内置预置",
            RuleSource.USER: "手动录入",
            RuleSource.SCRAPED: "页面抓取",
            RuleSource.IMPORTED: "导入包",
        }[self]


class Confidence(str, Enum):
    """
    规则与站点原文的一致程度。

    **这个字段只回答一个问题：这些数字和站点规则页写的一致吗？**

    它不回答"适不适用于我的账号"。两者必须分开，因为同一条规则对不同用户
    的适用性可能完全不同——典型例子是 GGN：规则写着全站 3 天 H&R，但 Elite
    及以上等级免疫。原文核对无误，对高等级用户却完全不适用。

    所以标签刻意写成「原文已核对」而不是「已核对」：后者太容易被读成
    "这条规则对我有效"，而本插件没有能力判断后者。
    """

    VERIFIED = "verified"      # 已逐条比对站点规则页原文（须有 rule_text + source_url）
    UNVERIFIED = "unverified"  # 来自社区经验或旧数据，未比对原文
    STALE = "stale"            # 曾经核对过，但可能已过时

    @property
    def label(self) -> str:
        """中文展示名。刻意强调"原文"，避免被读成"对我有效"。"""
        return {
            Confidence.VERIFIED: "原文已核对",
            Confidence.UNVERIFIED: "原文未核对",
            Confidence.STALE: "可能过时",
        }[self]


class HrMode(str, Enum):
    """
    H&R 规则覆盖范围。

    这是用户最容易判断错的一项：很多站点写"系统如果开启了 H&R，则默认…特定规则在种子
    详情页提示"，既不是明确的"无"，也不是干净的"全站"。这种情况归入 PARTIAL 并保留原文。
    """

    NONE = "none"          # 无 H&R
    PARTIAL = "partial"    # 部分种子有（按种子详情页提示）
    FULL = "full"          # 全站 H&R

    @property
    def label(self) -> str:
        """中文展示名。"""
        return {
            HrMode.NONE: "无 H&R",
            HrMode.PARTIAL: "部分种子 H&R",
            HrMode.FULL: "全站 H&R",
        }[self]


class CheckinMode(str, Enum):
    """签到方式。"""

    NONE = "none"        # 无签到
    MANUAL = "manual"    # 只能在网页手动签到
    SCRIPTABLE = "scriptable"  # 可通过脚本完成

    @property
    def label(self) -> str:
        """中文展示名。"""
        return {
            CheckinMode.NONE: "无签到",
            CheckinMode.MANUAL: "仅手动签到",
            CheckinMode.SCRIPTABLE: "可脚本签到",
        }[self]


class LoginPolicy(str, Enum):
    """
    登录活跃度要求。

    区分这几种是因为后果不同：AUTO_NOT_COUNT 站点（如猫站、北洋园）明确"自动签到和工具
    访问都不算"，光靠插件探测无法保号，必须提醒用户手动登录——这是最容易踩的坑。
    """

    UNKNOWN = "unknown"            # 未查到
    NONE = "none"                  # 无登录要求
    ANY_VISIT = "any_visit"        # 任意访问（含自动探测）即算活跃
    AUTO_NOT_COUNT = "auto_not_count"  # 只认手动登录，自动访问不算

    @property
    def label(self) -> str:
        """中文展示名。"""
        return {
            LoginPolicy.UNKNOWN: "未查到",
            LoginPolicy.NONE: "无要求",
            LoginPolicy.ANY_VISIT: "访问即算活跃",
            LoginPolicy.AUTO_NOT_COUNT: "只认手动登录",
        }[self]


class SiteRule(BaseModel):
    """
    单个站点的规则档案。

    字段命名与语义严格对应站点规则原文，不做"聪明"的合并推断。
    """

    # ---- 身份 ----
    domain: str = Field(..., description="站点主域名，用于与 MoviePilot 站点表匹配")
    name: str = Field(default="", description="站点常用中文名")

    # ---- H&R ----
    hr_mode: Optional[HrMode] = Field(default=None, description="H&R 覆盖范围")
    hr_seed_hours: Optional[float] = Field(
        default=None, ge=0, description="H&R 要求保种小时数"
    )
    hr_deadline_days: Optional[float] = Field(
        default=None, ge=0, description="需在多少天内完成保种要求"
    )
    hr_ratio_escape: Optional[float] = Field(
        default=None, ge=0, description="分享率达到该值可豁免 H&R"
    )
    hr_download_trigger: Optional[float] = Field(
        default=None, ge=0, le=100,
        description="下载量达到种子的百分之多少才触发 H&R 计算",
    )
    hr_ban_threshold: Optional[int] = Field(
        default=None, ge=0, description="累计多少个 H&R 记录会被封号"
    )

    # ---- 保种 ----
    seed_min_hours: Optional[float] = Field(
        default=None, ge=0, description="最低保种小时数（非 H&R 场景的常规要求）"
    )
    seed_min_ratio: Optional[float] = Field(
        default=None, ge=0, description="最低分享率要求"
    )

    # ---- 签到 ----
    checkin: Optional[CheckinMode] = Field(default=None, description="签到方式")
    checkin_note: str = Field(default="", description="签到补充说明")

    # ---- 登录与保号 ----
    login_policy: Optional[LoginPolicy] = Field(
        default=None, description="登录活跃度判定方式"
    )
    login_ban_days: Optional[int] = Field(
        default=None, ge=0, description="未封存账号多少天不登录封号"
    )
    login_ban_days_sealed: Optional[int] = Field(
        default=None, ge=0, description="已封存账号多少天不登录封号"
    )
    force_manual_login: Optional[bool] = Field(
        default=None, description="是否必须手动登录才会刷新活跃时间"
    )

    # ---- 刷流与盒子（这两项多为社区经验，不是规则条文）----
    brush_allowed: Optional[bool] = Field(
        default=None, description="是否允许刷流；None 表示站点未明确表态"
    )
    box_allowed: Optional[bool] = Field(
        default=None, description="是否允许盒子（Seedbox）"
    )
    box_note: str = Field(default="", description="盒子限制补充说明")
    upload_limit_note: str = Field(default="", description="上传限速或流量限制说明")

    # ---- 其他风险项 ----
    multi_ip_note: str = Field(default="", description="多 IP / 多客户端限制说明")
    client_note: str = Field(default="", description="客户端白名单或版本限制")
    coalition_risk: Optional[bool] = Field(
        default=None, description="是否参与联盟连坐（作弊会跨站砍树）"
    )
    special_note: str = Field(default="", description="其他封号红线")
    applies_to_note: str = Field(
        default="",
        description=(
            "规则的适用条件。很多站点规则带等级豁免——GGN 对 Elite 及以上免疫 H&R、"
            "部分站对 VIP 免考核。原文核对无误，但对某些用户完全不适用。"
            "这个字段专门说明这类条件，避免用户拿不适用的规则约束自己。"
        ),
    )

    # ---- 元数据（必填，用于判断可信度）----
    source: RuleSource = Field(default=RuleSource.BUILTIN, description="数据来源")
    confidence: Confidence = Field(
        default=Confidence.UNVERIFIED, description="可信程度"
    )
    rule_text: str = Field(default="", description="站点规则原文摘录，供用户自行核对")
    source_url: str = Field(default="", description="规则原文地址")
    updated_at: str = Field(
        default_factory=lambda: datetime.now().strftime("%Y-%m-%d"),
        description="本条规则最后更新日期",
    )
    field_sources: Dict[str, str] = Field(
        default_factory=dict,
        description=(
            "字段名 → 来源标识。三层规则合并时逐字段记录谁提供了这个值。"
            "整条规则共用一个 source 是不够的：用户可能只改了 H&R 保种小时，"
            "其余字段仍然来自内置预置，把这些字段一并标成「手动录入」会让用户"
            "误以为全部经过自己确认。"
        ),
    )

    def display_name(self) -> str:
        """返回展示用名称：优先中文名，缺失时回落域名。"""
        return self.name or self.domain

    def source_of(self, field_name: str) -> RuleSource:
        """
        查某个字段的值是谁提供的。

        没有逐字段记录时回落整条规则的 source——兼容早期只存整条来源的数据。
        """
        raw = self.field_sources.get(field_name)
        if not raw:
            return self.source
        try:
            return RuleSource(raw)
        except ValueError:
            return self.source

    def is_from_user(self, field_name: str) -> bool:
        """该字段是否由用户亲自填写或修改过。"""
        return self.source_of(field_name) is RuleSource.USER

    @property
    def is_traceable(self) -> bool:
        """
        这条规则能不能溯源。

        标为「原文已核对」的前提是有原文摘录和出处地址——否则用户无从验证，
        "已核对"就成了一句空话。用属性而非校验器，是因为历史数据里可能存在
        不满足条件却被标成 VERIFIED 的条目，展示时要能识别出来降级处理，
        而不是让整条规则加载失败。
        """
        return bool(self.rule_text.strip() and self.source_url.strip())

    def effective_confidence(self) -> Confidence:
        """
        实际可对外声称的可信度。

        对不可溯源的 VERIFIED 降级为 UNVERIFIED。这样即使数据里混进了
        不该标已核对的条目，页面和通知上也不会误导用户。
        """
        if self.confidence is Confidence.VERIFIED and not self.is_traceable:
            return Confidence.UNVERIFIED
        return self.confidence

    def is_complete(self) -> bool:
        """
        判断这条规则的信息量是否够用。

        用于页面上提示"哪些站点还缺关键信息"，引导用户补齐。
        H&R 与登录保号是两条最容易导致封号的规则，必须至少其一有值。
        """
        has_hr = self.hr_mode is not None
        has_login = self.login_ban_days is not None or self.login_ban_days_sealed is not None
        return has_hr or has_login

    def missing_fields(self) -> List[str]:
        """列出关键但缺失的字段，供页面提示。"""
        missing: List[str] = []
        if self.hr_mode is None:
            missing.append("H&R 范围")
        if self.hr_mode in (HrMode.PARTIAL, HrMode.FULL) and self.hr_seed_hours is None:
            missing.append("H&R 保种小时")
        if self.login_ban_days is None and self.login_ban_days_sealed is None:
            missing.append("多久不登录封号")
        if self.checkin is None:
            missing.append("签到方式")
        return missing


class RiskLevel(str, Enum):
    """提醒的紧急程度。"""

    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"

    @property
    def label(self) -> str:
        """中文展示名。"""
        return {
            RiskLevel.CRITICAL: "严重",
            RiskLevel.WARNING: "注意",
            RiskLevel.INFO: "提示",
        }[self]

    @property
    def emoji(self) -> str:
        """通知标题用图标。"""
        return {
            RiskLevel.CRITICAL: "❌",
            RiskLevel.WARNING: "⚠️",
            RiskLevel.INFO: "ℹ️",
        }[self]


class RiskKind(str, Enum):
    """风险类型。命名为风险而非告警，强调是本插件给出的"提醒"而非站点判决。"""

    LOGIN_DUE = "login_due"                    # 即将因不登录被封（已知上次登录时间）
    LOGIN_MANUAL_REMIND = "login_manual_remind"  # 要求手动登录但不知道上次何时登录
    SHARE_RATIO_LOW = "share_ratio_low"        # 分享率偏低
    RULE_INCOMPLETE = "rule_incomplete"         # 规则档案缺关键信息
    RULE_STALE = "rule_stale"                   # 规则可能过时
    CREDENTIAL_INVALID = "credential_invalid"   # Cookie/密钥失效
    HR_ACTIVE_NO_SEED = "hr_active_no_seed"     # 全站 H&R 但本地无对应保种配置
    CHECKIN_MISSING = "checkin_missing"         # 有签到但用户未配置

    @property
    def label(self) -> str:
        """中文展示名。"""
        return {
            RiskKind.LOGIN_DUE: "登录即将超期",
            RiskKind.LOGIN_MANUAL_REMIND: "需手动登录",
            RiskKind.SHARE_RATIO_LOW: "分享率偏低",
            RiskKind.RULE_INCOMPLETE: "规则信息缺失",
            RiskKind.RULE_STALE: "规则可能过时",
            RiskKind.CREDENTIAL_INVALID: "凭据失效",
            RiskKind.HR_ACTIVE_NO_SEED: "H&R 站点未配置保种",
            RiskKind.CHECKIN_MISSING: "签到未配置",
        }[self]


class Risk(BaseModel):
    """一条风险提醒。"""

    kind: RiskKind
    level: RiskLevel
    site_domain: str
    site_name: str = ""
    title: str
    detail: str = ""
    suggestion: str = Field(default="", description="建议用户做什么")
    dedupe_key: str = Field(default="", description="用于通知去重")

    def to_line(self) -> str:
        """
        渲染成通知里的一条。

        ``detail`` 与 ``suggestion`` 都可能包含多行（``detail`` 是逐条并列的
        事实，例如「某站分享率 0.31」逐行一条）。**每一行都要单独缩进**：
        只给首行加前缀时，后续行会顶格显示，读者看到的是

            [严重] 3 个站点的分享率低于要求
                pt1.example.com：分享率 0.31
            pt2.example.com：分享率 0.45       ← 顶格，像是另一条独立的告警

        纯文本渠道没有缩进层级、没有项目符号，缩进是唯一的从属信号。
        """
        head = f"[{self.level.label}] {self.title}"
        lines = [head]
        for row in (self.detail or "").splitlines():
            if row.strip():
                lines.append(f"   {row}")
        if self.suggestion:
            # 建议也可能多行，与 detail 保持同样的逐行缩进
            for row in str(self.suggestion).splitlines():
                if row.strip():
                    lines.append(f"   → {row}")
        return "\n".join(lines)


class SiteView(BaseModel):
    """
    站点 + 规则的合并视图，供页面与通知使用。

    ``in_mp`` 表示该站点是否已在 MoviePilot 中配置——这是本插件的核心价值之一：
    用户能一眼看出"我有这个站的规则资料，但我还没在 MP 里加它"，或反过来的情况。
    """

    domain: str
    name: str = ""
    in_mp: bool = False
    mp_site_id: Optional[int] = None
    mp_url: str = ""
    mp_active: bool = False
    has_credential: bool = False
    credential_type: str = ""
    proxy: bool = False
    render: bool = False
    rule: Optional[SiteRule] = None

    # 账号侧数据（来自 MoviePilot 的站点用户数据表，非本插件采集）
    user_level: str = ""
    ratio: Optional[float] = None
    seeding: Optional[float] = None
    seeding_size: Optional[float] = None
    # 上传量 / 下载量（字节）。MoviePilot 的采集器在下载量为 0 时会把分享率
    # 直接写成 0.0 而不是 ∞，单看 ratio 无法区分「真的比值是 0」和「根本没有下载，
    # 分享率无穷大」。所以必须把原始上传下载量也带上，由本插件自己判断。
    upload: Optional[float] = None
    download: Optional[float] = None
    # 魔力值 / 积分。0.0.25 才补：采集器本来就读了宿主数据表的 ``bonus``，
    # 但这个模型没有对应字段，于是那个值被静默丢弃——从头到尾没人发现，
    # 因为页面也不展示它。**「读了但没进模型」是最难察觉的数据丢失**：
    # 不报错、日志干净，只是那份数据从来没存在过。
    #
    # 各站对它的叫法不同（魔力值、积分、Bonus），数量级也完全不可比，
    # 所以只展示不折算，也不参与任何风险判断。
    bonus: Optional[float] = None
    last_active: str = ""
    credential_error: str = ""

    def display_name(self) -> str:
        """展示名优先取规则里的中文名，其次 MP 站点名，最后域名。"""
        return self.rule.display_name() if self.rule and self.rule.name else (self.name or self.domain)

    @property
    def has_no_download(self) -> bool:
        """
        是否属于「没有下载量」的情形。

        这个判断必须在上传量为正、下载量为 0 时成立；两项都缺失时返回 False，
        因为"没读到数据"和"确认下载为 0"是两件不同的事，不能混为一谈。
        """
        return (
            self.download is not None
            and self.upload is not None
            and self.download <= 0
            and self.upload > 0
        )

    def ratio_display(self) -> str:
        """
        分享率的展示文本。

        下载量为 0 时给出 ``∞``——这是站点页面上的真实显示，也是用户心理上的预期。
        直接显示 MoviePilot 存下来的 ``0.00`` 会让人误以为账号要保不住了。
        """
        if self.has_no_download:
            return "∞"
        if self.ratio is None:
            return "—"
        return f"{self.ratio:.2f}"


class Report(BaseModel):
    """一次盘点的结果。"""

    generated_at: str
    views: List[SiteView] = Field(default_factory=list)
    risks: List[Risk] = Field(default_factory=list)
    summary: str = ""
    stats: Dict[str, Any] = Field(default_factory=dict)

    def critical_count(self) -> int:
        """严重风险数量。"""
        return sum(1 for r in self.risks if r.level is RiskLevel.CRITICAL)

    def warning_count(self) -> int:
        """注意级风险数量。"""
        return sum(1 for r in self.risks if r.level is RiskLevel.WARNING)
