"""
智能助手工具：让用户能直接问"XX 站规则是什么"。

## 工具只读，不做任何写操作

三个工具全是 ``ToolTag.Read``：

- ``query_site_rules``：查某站或某类站的规则
- ``list_pt_risks``：列出当前需要处理的风险
- ``explain_pt_rule``：解释某个概念（H&R、封存、保号）在本插件数据里的具体含义

不在智能助手里做"帮我改规则"——写操作走页面，用户能看到改了什么。
AI 直接改规则库是危险的：模型可能把"24 小时"理解成"24 天"，而后果是封号。

## 返回结构化 JSON，不是渲染好的文本

工具结果会进模型上下文。给文本会浪费 token 且让模型难以比较；给结构化数据，
模型能自己组织回答。人类可读的渲染留给 ``render.py``。

## 必须明确告知"数据可能不准"

每个工具的返回里都带 ``data_quality`` 字段说明规则来源与可信度。
这是硬要求：模型如果不知道数据未核对，会用确定的语气说出可能错误的信息，
用户听了就去操作，然后被封号。
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Type

from pydantic import BaseModel, Field

from .models import Confidence, HrMode, Report, SiteRule, SiteView, join_name
from .ruleset import find_rule, search_rules

# 一次返回的站点上限。太多会挤爆模型上下文，模型反而看不清关键信息。
MAX_RESULTS = 20


# ---------------------------------------------------------------------- 输入模型


class QuerySiteRulesInput(BaseModel):
    """查询站点规则的输入。"""

    site: Optional[str] = Field(
        default="",
        description=(
            "站点域名或中文名，如 m-team.io、hdhome、馒头。留空则返回全部站点的简要对照"
        ),
    )
    include_raw_text: Optional[bool] = Field(
        default=False,
        description="是否包含站点规则原文。原文较长，只在用户要看具体条文时开启",
    )


class ListRisksInput(BaseModel):
    """列出风险的输入。"""

    level: Optional[str] = Field(
        default="",
        description="筛选级别：critical（严重）、warning（注意）、info（提示）。留空返回全部",
    )
    limit: Optional[int] = Field(
        default=10,
        description="最多返回几条，默认 10",
    )


class ExplainRuleInput(BaseModel):
    """解释规则概念的输入。"""

    concept: str = Field(
        ...,
        description="要解释的概念，如 H&R、封存、保号、分享率、盒子、联盟连坐",
    )
    site: Optional[str] = Field(
        default="",
        description="限定在某个站点上解释；留空则解释通用含义",
    )


# ---------------------------------------------------------------------- 工具基类


class _RuleToolBase:
    """
    插件工具的公共取数逻辑。

    插件工具不能直接访问插件实例（宿主只传 session_id/user_id），所以这里
    通过模块级的规则库提供器取数据。提供器由插件在 ``init_plugin`` 时注入。
    """

    @staticmethod
    def _provider() -> Optional[Any]:
        """取规则库提供器。未注入时返回 None。"""
        from . import get_rule_provider

        return get_rule_provider()

    def _load(self) -> tuple[List[SiteView], List[Risk]]:  # noqa: F821
        """
        取当前的站点视图与风险列表。

        提供器未就绪时返回空列表而不是抛异常——智能助手在插件未初始化时
        被调用是可能的（比如用户刚装好插件就问），应该回答"还没数据"而不是报错。
        """
        provider = self._provider()
        if provider is None:
            return [], []
        try:
            return provider()
        except Exception:  # noqa: BLE001 - 取数失败降级为空
            return [], []

    @staticmethod
    def _quality_of(rule: Optional[SiteRule]) -> Dict[str, Any]:
        """
        生成数据质量说明。

        这个字段的存在是硬要求，理由见模块文档：模型必须知道数据可不可信，
        否则会用确定语气说出错误规则。
        """
        if rule is None:
            return {
                "has_rule": False,
                "warning": "没有该站的规则资料。这不代表站点没有要求，只是本插件不知道。",
            }
        quality: Dict[str, Any] = {
            "has_rule": True,
            "source": rule.source.label,
            "confidence": rule.effective_confidence().label,
            "updated_at": rule.updated_at,
        }
        conf = rule.effective_confidence()
        if conf is Confidence.VERIFIED:
            quality["note"] = "这条规则已经过用户核对。"
        elif conf is Confidence.STALE:
            quality["warning"] = (
                f"这条规则最后更新于 {rule.updated_at}，可能已过时。"
                "回答时应提示用户到站点确认。"
            )
        else:
            quality["warning"] = (
                "这条规则未经用户核对，可能与该账号实际适用的条款不同"
                "（例如高等级用户免疫 H&R）。回答时必须说明这一点。"
            )
        return quality

    @staticmethod
    def _rule_to_dict(rule: SiteRule, include_raw: bool = False) -> Dict[str, Any]:
        """
        把规则转成给模型看的字典。

        字段名用英文（模型对英文键的推理更稳），值中文化（用户看得懂）。
        未知字段显式给 ``None`` 并配 ``unknown`` 说明，绝不给 ``false``。
        """
        data: Dict[str, Any] = {
            "domain": rule.domain,
            "name": rule.name,
            "updated_at": rule.updated_at,
            "data_quality": _RuleToolBase._quality_of(rule),
        }

        # H&R
        if rule.hr_mode is not None:
            hr: Dict[str, Any] = {"mode": rule.hr_mode.label}
            if rule.hr_seed_hours is not None:
                hr["seed_hours"] = rule.hr_seed_hours
            if rule.hr_deadline_days is not None:
                hr["deadline_days"] = rule.hr_deadline_days
            if rule.hr_ratio_escape is not None:
                hr["ratio_escape"] = rule.hr_ratio_escape
            if rule.hr_download_trigger is not None:
                hr["download_trigger_percent"] = rule.hr_download_trigger
            if rule.hr_ban_threshold is not None:
                hr["ban_threshold_count"] = rule.hr_ban_threshold
            data["hr"] = hr
        else:
            data["hr"] = {"mode": None, "unknown": "未查到 H&R 要求"}

        # 保种
        seeding: Dict[str, Any] = {}
        if rule.seed_min_hours is not None:
            seeding["min_hours"] = rule.seed_min_hours
        if rule.seed_min_ratio is not None:
            seeding["min_ratio"] = rule.seed_min_ratio
        data["seeding"] = seeding or {"unknown": "未查到常规保种要求"}

        # 签到
        data["checkin"] = (
            {"mode": rule.checkin.label, "note": rule.checkin_note}
            if rule.checkin is not None
            else {"mode": None, "unknown": "未查到签到方式"}
        )

        # 登录
        login: Dict[str, Any] = {}
        if rule.login_ban_days is not None:
            login["ban_after_days_no_login"] = rule.login_ban_days
        if rule.login_ban_days_sealed is not None:
            login["ban_after_days_sealed"] = rule.login_ban_days_sealed
        if rule.force_manual_login is not None:
            login["manual_login_required"] = rule.force_manual_login
        if rule.login_policy is not None:
            login["policy"] = rule.login_policy.label
        data["login"] = login or {"unknown": "未查到登录保号要求"}

        # 刷流与盒子
        data["brush_allowed"] = rule.brush_allowed
        # 盒子这里不能直接吐 None。``allowed: null`` 进了模型上下文，
        # 很容易被读成「否」，而它真实的含义是「插件没有这项资料」。
        # 与 hr / seeding / checkin / login 的写法保持一致。
        data["box"] = (
            {"allowed": rule.box_allowed, "note": rule.box_note}
            if rule.box_allowed is not None or rule.box_note
            else {"allowed": None, "unknown": "未查到盒子使用要求"}
        )
        if rule.upload_limit_note:
            data["upload_limit"] = rule.upload_limit_note

        # 风险红线
        extras: Dict[str, Any] = {}
        if rule.multi_ip_note:
            extras["multi_ip"] = rule.multi_ip_note
        if rule.client_note:
            extras["client"] = rule.client_note
        if rule.coalition_risk:
            extras["coalition_risk"] = "参与联盟连坐，违规可能波及其他站"
        if rule.special_note:
            extras["special"] = rule.special_note
        if extras:
            data["other"] = extras

        if include_raw and rule.rule_text:
            data["raw_text"] = rule.rule_text
        if rule.source_url:
            data["source_url"] = rule.source_url
        return data

    @staticmethod
    def _view_to_dict(view: SiteView) -> Dict[str, Any]:
        """把站点视图转成给模型看的字典，含账号现状。"""
        data: Dict[str, Any] = {
            "domain": view.domain,
            "name": view.display_name(),
            "in_moviepilot": view.in_mp,
        }
        account: Dict[str, Any] = {}
        if view.user_level:
            account["level"] = view.user_level
        if view.has_no_download:
            # MoviePilot 在下载量为 0 时把 ratio 存成 0.0，真实值是 ∞。
            # 直接把 0 交给模型，它会得出「分享率告急」这种完全相反的结论。
            account["ratio"] = "∞"
            account["ratio_note"] = (
                "该站下载量为 0，真实分享率是无穷大；MoviePilot 存库时把它写成了 0，"
                "不能据此判断账号有风险。"
            )
        elif view.ratio is not None:
            account["ratio"] = view.ratio
        if view.upload is not None:
            account["upload_bytes"] = view.upload
        if view.download is not None:
            account["download_bytes"] = view.download
        if view.seeding is not None:
            account["seeding_count"] = view.seeding
        if account:
            data["account"] = account
        if view.credential_error:
            data["credential_error"] = view.credential_error
        if view.last_active:
            # 明确标注这是采集时间，避免模型误当登录时间
            data["data_collected_at"] = view.last_active
            data["data_collected_at_note"] = (
                "这是 MoviePilot 采集站点数据的时间，不是用户最后登录时间。"
                "不能用来判断用户多久没登录。"
            )
        return data

    @staticmethod
    def _json(payload: Dict[str, Any]) -> str:
        """统一序列化。"""
        return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


# ---------------------------------------------------------------------- 工具实现


# 只在宿主环境存在时定义工具类，便于脱离 MoviePilot 做单元测试。
try:
    from app.agent.tools.base import MoviePilotTool
    from app.agent.tools.tags import ToolTag
except Exception:  # noqa: BLE001 - 测试环境无宿主
    MoviePilotTool = object  # type: ignore[assignment,misc]
    ToolTag = None  # type: ignore[assignment]


if MoviePilotTool is not object:

    class QuerySiteRulesTool(MoviePilotTool, _RuleToolBase):  # type: ignore[misc]
        """
        查询 PT 站点规则。

        用户问"馒头有 H&R 吗""我配了哪些站是只认手动登录的"这类问题时调用。
        """

        name: str = Field(
            default="query_pt_site_rules",
            description="供模型调用的稳定工具名称",
        )
        tags: list = Field(
            default_factory=lambda: [ToolTag.Read],
            description="工具的能力和权限分类标签",
        )
        description: str = Field(
            default=(
                "查询 PT 站点的规则档案，包括 H&R 要求、最低保种时长、签到方式、"
                "多久不登录会封号、是否允许刷流与盒子、多 IP 与客户端限制等。"
                "可指定单个站点，也可留空查看全部站点的对照。"
                "返回结果含数据来源与可信度，未核对的规则必须向用户说明可能不准。"
                "本工具不访问 PT 站点页面，规则来自插件内置预置与用户手动录入。"
            ),
            description="供模型理解工具用途的说明",
        )
        args_schema: Type[BaseModel] = Field(
            default=QuerySiteRulesInput,
            description="工具输入参数的验证模型",
        )

        def get_tool_message(self, **kwargs: object) -> Optional[str]:
            """生成执行提示。"""
            site = str(kwargs.get("site") or "").strip()
            return join_name(site, "的站点规则") if site else "查询 PT 站点规则"

        async def run(  # type: ignore[override]
            self,
            site: Optional[str] = "",
            include_raw_text: Optional[bool] = False,
            **kwargs: object,
        ) -> str:
            """查询规则。"""
            views, _ = self._load()
            keyword = (site or "").strip()

            if not views:
                return self._json({
                    "success": False,
                    "message": (
                        "插件还没有数据。请先在 MoviePilot 添加站点，或等插件完成首次检查。"
                    ),
                })

            if keyword:
                matched = [
                    v for v in views
                    if keyword.lower() in v.domain.lower()
                    or keyword.lower() in (v.name or "").lower()
                    or keyword == v.display_name()
                ]
                # 关键词没直接命中，试规则库的宽松匹配
                if not matched:
                    rules = {v.domain: v.rule for v in views if v.rule is not None}
                    rule = find_rule(rules, keyword, keyword)
                    if rule is not None:
                        matched = [v for v in views if v.domain == rule.domain]
                if not matched:
                    return self._json({
                        "success": False,
                        "message": f"没有找到站点「{keyword}」。",
                        "available_sites": [v.display_name() for v in views[:MAX_RESULTS]],
                    })
                targets = matched[:3]
            else:
                targets = views[:MAX_RESULTS]

            results: List[Dict[str, Any]] = []
            for view in targets:
                item = self._view_to_dict(view)
                if view.rule is not None:
                    item["rules"] = self._rule_to_dict(
                        view.rule, include_raw=bool(include_raw_text)
                    )
                else:
                    item["rules"] = None
                    item["rules_unknown"] = (
                        "本插件没有这个站的规则资料。不代表它没有 H&R 要求。"
                    )
                results.append(item)

            payload: Dict[str, Any] = {
                "success": True,
                "count": len(results),
                "total_sites": len(views),
                "sites": results,
            }
            if len(views) > len(targets) and not keyword:
                payload["truncated"] = (
                    f"只返回前 {len(targets)} 个站点，共 {len(views)} 个。"
                    "可以用 site 参数查询特定站点。"
                )
            payload["disclaimer"] = (
                "规则数据由插件维护，不自动从站点同步。"
                "标为「未核对」的规则可能不准，回答时应提示用户以站点规则页为准。"
            )
            return self._json(payload)


    class ListPtRisksTool(MoviePilotTool, _RuleToolBase):  # type: ignore[misc]
        """
        列出当前 PT 账号风险。

        用户问"我有什么站要过期""哪些站有问题"时调用。
        """

        name: str = Field(
            default="list_pt_risks",
            description="供模型调用的稳定工具名称",
        )
        tags: list = Field(
            default_factory=lambda: [ToolTag.Read],
            description="工具的能力和权限分类标签",
        )
        description: str = Field(
            default=(
                "列出当前 PT 站点需要处理的风险，如登录即将超期、分享率偏低、"
                "凭据失效、有 H&R 但未做种、规则信息缺失等。"
                "每项含严重程度、原因与处理建议。"
            ),
            description="供模型理解工具用途的说明",
        )
        args_schema: Type[BaseModel] = Field(
            default=ListRisksInput,
            description="工具输入参数的验证模型",
        )

        def get_tool_message(self, **kwargs: object) -> Optional[str]:
            """生成执行提示。"""
            return "检查 PT 站点风险"

        async def run(  # type: ignore[override]
            self,
            level: Optional[str] = "",
            limit: Optional[int] = 10,
            **kwargs: object,
        ) -> str:
            """列出风险。"""
            _, risks = self._load()
            if not risks:
                return self._json({
                    "success": True,
                    "count": 0,
                    "message": "当前没有需要处理的风险。也可能是因为插件还没有检查过。",
                })

            wanted = (level or "").strip().lower()
            if wanted:
                filtered = [r for r in risks if r.level.value == wanted]
            else:
                filtered = list(risks)

            try:
                cap = max(1, min(int(limit or 10), 50))
            except (TypeError, ValueError):
                cap = 10

            items = [{
                "level": r.level.label,
                "kind": r.kind.label,
                "site": r.site_name or r.site_domain,
                "domain": r.site_domain,
                "title": r.title,
                "detail": r.detail,
                "suggestion": r.suggestion,
            } for r in filtered[:cap]]

            return self._json({
                "success": True,
                "count": len(items),
                "total": len(filtered),
                "risks": items,
                "level_filter": wanted or None,
            })


    class ExplainPtRuleTool(MoviePilotTool, _RuleToolBase):  # type: ignore[misc]
        """
        解释 PT 规则概念。

        这个工具的价值在于给出"在本插件数据里的具体含义 + 该站的实际数值"，
        而不是让模型凭通用知识泛泛而谈。
        """

        name: str = Field(
            default="explain_pt_rule_concept",
            description="供模型调用的稳定工具名称",
        )
        tags: list = Field(
            default_factory=lambda: [ToolTag.Read],
            description="工具的能力和权限分类标签",
        )
        description: str = Field(
            default=(
                "解释 PT 站点规则概念（H&R、封存、保号、分享率、盒子、联盟连坐等），"
                "并结合插件里已录入的站点数据给出具体数值。"
                "用于回答「XX 是什么意思」「XX 站对 YY 怎么要求」这类问题。"
            ),
            description="供模型理解工具用途的说明",
        )
        args_schema: Type[BaseModel] = Field(
            default=ExplainRuleInput,
            description="工具输入参数的验证模型",
        )

        def get_tool_message(self, **kwargs: object) -> Optional[str]:
            """生成执行提示。"""
            return f"解释 {kwargs.get('concept', '')}"

        async def run(  # type: ignore[override]
            self,
            concept: str,
            site: Optional[str] = "",
            **kwargs: object,
        ) -> str:
            """给出概念解释与该站的具体数值。"""
            name = (concept or "").strip()
            if not name:
                return self._json({"success": False, "message": "请说明要解释哪个概念。"})

            definition = _CONCEPTS.get(name) or _CONCEPTS.get(name.upper())
            payload: Dict[str, Any] = {
                "success": True,
                "concept": name,
                "definition": definition or _fuzzy_concept(name),
            }

            views, _ = self._load()
            keyword = (site or "").strip()
            if keyword and views:
                view = _pick_view(views, keyword)
                if view is not None:
                    payload["site"] = view.display_name()
                    payload["site_values"] = _concept_values(view.rule, name)
                    if view.rule is not None:
                        payload["data_quality"] = self._quality_of(view.rule)
                else:
                    payload["site_not_found"] = f"没有找到站点「{keyword}」。"
            elif views:
                # 没指定站点时，给出所有相关站点的分布，让模型能回答"哪些站这样"
                summary = _concept_distribution(views, name)
                payload["sites_summary"] = summary
                if not summary:
                    # 空数组本身有歧义：可能是「所有站都没这项要求」，也可能是
                    # 「本插件没有这项资料」。不解释清楚，模型会按前一种理解回答，
                    # 说出一个插件从未验证过的结论。宁可让模型补一句不确定。
                    payload["sites_summary_note"] = (
                        f"没有任何站点的资料里填了「{name}」这一项。"
                        "这**不代表**所有站点都没有这项要求，只代表本插件没有相关资料。"
                        "回答时请说明这一点，不要把「没资料」说成「没要求」。"
                    )

            return self._json(payload)


    PLUGIN_AGENT_TOOLS = [
        QuerySiteRulesTool,
        ListPtRisksTool,
        ExplainPtRuleTool,
    ]

else:
    # 无宿主环境（单元测试）：只提供工具定义，供静态检查
    PLUGIN_AGENT_TOOLS = []
    QuerySiteRulesTool = None  # type: ignore[assignment,misc]
    ListPtRisksTool = None  # type: ignore[assignment,misc]
    ExplainPtRuleTool = None  # type: ignore[assignment,misc]


# ---------------------------------------------------------------------- 概念字典


_CONCEPTS: Dict[str, str] = {
    "H&R": (
        "H&R（Hit and Run）指下载完成后未按要求保种就删除种子。"
        "站点通常要求保种一定小时数，或分享率达到某个值即可豁免。"
        "累计多次未达标会被警告、降级甚至封号。"
        "「部分种子 H&R」表示只有被标记的种子计入，「全站 H&R」表示所有种子都算。"
    ),
    "HR": "同 H&R（Hit and Run）：下载完成后未按要求保种就删除种子。",
    "封存": (
        "封存（Parked/Sealed）是把账号设为休眠状态的功能。"
        "封存期间不计入不活跃判定，或判定天数大幅延长（例如从 60 天延到 360 天）。"
        "适合长期不使用但不想失去账号的情况。注意封存期间通常无法下载。"
    ),
    "保号": (
        "保号指满足站点对账号活跃度的最低要求，避免被自动清理。"
        "常见要求包括：在 N 天内登录一次、保持一定分享率、维持最低保种数。"
    ),
    "分享率": (
        "分享率 = 上传量 / 下载量。低于 1 表示下载多于上传。"
        "多数站点要求维持在一定水平以上，否则会限制下载权限或警告。"
        "新账号通常有考核期，考核期内分享率要求更严。"
    ),
    "盒子": (
        "盒子（Seedbox）指租用的高速下载服务器。"
        "部分站点禁止使用，部分要求使用同地区家宽 IP 或报备静态 IP。"
        "违规使用盒子（尤其用公共代理）是常见的封号原因。"
    ),
    "联盟连坐": (
        "联盟连坐指若干站点共享违规记录。在一个站作弊或严重违规，"
        "其他联盟站也会连带封号（俗称「砍树」）。"
        "风险远高于单站 H&R，因此建议看到联盟站时格外小心。"
    ),
    "签到": (
        "部分站点提供每日签到获取魔力值或积分。"
        "有些站可以在网页签到，有些只能手动点击（自动化访问会被判定为无效）。"
        "签到与保号是两件事：签到给积分，保号看登录活跃度。"
    ),
    "手动登录": (
        "部分站点（如猫站、北洋园）明确要求账号活跃度只能通过真实的浏览器登录刷新，"
        "自动签到脚本、工具访问都不计入。这类站靠插件无法保号，必须定期手动登录。"
    ),
}


def _fuzzy_concept(name: str) -> str:
    """概念不在字典里时给个兜底说明，避免模型以为查到了。"""
    return (
        f"本插件的概念字典里没有「{name}」的条目。"
        "请基于通用 PT 知识回答，并说明这是通用解释、不是本插件的站点数据。"
    )


def _pick_view(views: List[SiteView], keyword: str) -> Optional[SiteView]:
    """
    按关键词定位站点，精确的匹配优先。

    原先的写法是「子串命中就取第一个」，于是「学校」这种关键词在规则库里
    同时有 ``pt.btschool.club`` 和 ``btschool.club`` 时，拿到哪个站取决于
    规则库的遍历顺序——用户问同一个问题，插件答案可能是两个不同站点。

    这里分四级，逐级放宽，前一级有结果就不看后一级：

    1. 域名全等（``btschool.club`` 查 ``btschool.club``）
    2. 中文名全等（``学校`` 查 ``学校``）
    3. 域名整段后缀（``btschool`` 查 ``pt.btschool.club``）
    4. 子串包含（最后的兜底，用户可能只记得名字的一部分）

    同一级内命中多个时返回 ``None``——猜错站点的代价是说出一套错误的 H&R
    要求，比回答"没找到，请给具体域名"糟糕得多。
    """
    text = (keyword or "").strip().lower()
    if not text:
        return None

    def _unique(matched: List[SiteView]) -> Optional[SiteView]:
        return matched[0] if len(matched) == 1 else None

    exact_domain = [v for v in views if v.domain.lower() == text]
    if exact_domain:
        return _unique(exact_domain)

    exact_name = [v for v in views if (v.name or "").strip().lower() == text]
    if exact_name:
        return _unique(exact_name)

    suffix = [v for v in views
              if v.domain.lower().endswith("." + text) or v.domain.lower().startswith(text + ".")]
    if suffix:
        return _unique(suffix)

    return _unique([
        v for v in views
        if text in v.domain.lower() or text in (v.name or "").lower()
    ])


def _concept_values(rule: Optional[SiteRule], concept: str) -> Dict[str, Any]:
    """取某个站点在某个概念上的具体数值。"""
    if rule is None:
        return {"unknown": "该站没有规则资料"}

    key = concept.strip().upper()
    if key in ("H&R", "HR"):
        if rule.hr_mode is None:
            return {"unknown": "未查到 H&R 要求"}
        data: Dict[str, Any] = {"mode": rule.hr_mode.label}
        if rule.hr_seed_hours is not None:
            data["seed_hours"] = rule.hr_seed_hours
        if rule.hr_deadline_days is not None:
            data["deadline_days"] = rule.hr_deadline_days
        if rule.hr_ratio_escape is not None:
            data["ratio_escape"] = rule.hr_ratio_escape
        if rule.hr_download_trigger is not None:
            data["download_trigger_percent"] = rule.hr_download_trigger
        if rule.hr_ban_threshold is not None:
            data["ban_threshold_count"] = rule.hr_ban_threshold
        return data

    if concept in ("封存", "保号", "手动登录"):
        data = {}
        if rule.login_ban_days is not None:
            data["ban_after_days_no_login"] = rule.login_ban_days
        if rule.login_ban_days_sealed is not None:
            data["ban_after_days_sealed"] = rule.login_ban_days_sealed
        if rule.force_manual_login is not None:
            data["manual_login_required"] = rule.force_manual_login
        if rule.login_policy is not None:
            data["policy"] = rule.login_policy.label
        return data or {"unknown": "未查到登录保号要求"}

    if concept == "分享率":
        data = {}
        if rule.seed_min_ratio is not None:
            data["min_ratio"] = rule.seed_min_ratio
        if rule.hr_ratio_escape is not None:
            data["hr_exempt_ratio"] = rule.hr_ratio_escape
        return data or {"unknown": "未查到分享率要求"}

    if concept == "盒子":
        # 「未查到」必须与「查到了，不允许」区分开。
        # 原先直接返回 {"allowed": None, "note": ""}，None 进模型上下文后
        # 很容易被读成「否」——用户问「这个站能用盒子吗」,模型答「不能」，
        # 而真实情况是插件没有这项资料。H&R 那条分支做对了（有 unknown），
        # 这里照同样的方式处理。
        if rule.box_allowed is None and not rule.box_note:
            return {"unknown": "未查到盒子使用要求"}
        return {
            "allowed": rule.box_allowed,
            "note": rule.box_note,
        }

    if concept == "联盟连坐":
        # coalition_risk 是 Optional[bool]，None 同样代表「没查到」。
        if rule.coalition_risk is None:
            return {"unknown": "未查到联盟连坐风险"}
        return {
            "coalition_risk": rule.coalition_risk,
            "note": rule.special_note,
        }

    if concept == "签到":
        if rule.checkin is None:
            return {"unknown": "未查到签到方式"}
        return {"mode": rule.checkin.label, "note": rule.checkin_note}

    return {"unknown": f"本插件没有「{concept}」这个字段"}


def _concept_distribution(views: List[SiteView], concept: str) -> List[Dict[str, Any]]:
    """
    给出该概念在各站点的分布。

    用于回答"哪些站是全站 H&R""哪些站只认手动登录"这类汇总问题。
    """
    rows: List[Dict[str, Any]] = []
    key = concept.strip().upper()

    for view in views:
        rule = view.rule
        if rule is None:
            continue
        item: Dict[str, Any] = {"site": view.display_name()}

        if key in ("H&R", "HR"):
            if rule.hr_mode is None:
                continue
            item["hr_mode"] = rule.hr_mode.label
            if rule.hr_seed_hours is not None:
                item["seed_hours"] = rule.hr_seed_hours
        elif concept in ("封存", "保号", "手动登录"):
            if rule.login_ban_days is None and rule.login_ban_days_sealed is None \
                    and not rule.force_manual_login:
                continue
            if rule.login_ban_days is not None:
                item["ban_after_days"] = rule.login_ban_days
            if rule.login_ban_days_sealed is not None:
                item["ban_after_days_sealed"] = rule.login_ban_days_sealed
            if rule.force_manual_login:
                item["manual_login_required"] = True
        elif concept == "盒子":
            if rule.box_allowed is None and not rule.box_note:
                continue
            item["allowed"] = rule.box_allowed
            if rule.box_note:
                item["note"] = rule.box_note
        elif concept == "分享率":
            # 「分享率」在概念字典里有、单站查询也支持，但原先这里没有对应
            # 分支，落到 else: continue —— 汇总恒返回 []。
            # 模型拿到空数组会据此回答「没有站点对分享率有要求」，那是编的：
            # 插件只是没实现这一项，不是查了发现没有。
            if rule.seed_min_ratio is None and rule.hr_ratio_escape is None:
                continue
            if rule.seed_min_ratio is not None:
                item["min_ratio"] = rule.seed_min_ratio
            if rule.hr_ratio_escape is not None:
                item["hr_exempt_ratio"] = rule.hr_ratio_escape
        elif concept == "联盟连坐":
            if not rule.coalition_risk:
                continue
            item["coalition_risk"] = True
        elif concept == "签到":
            if rule.checkin is None or rule.checkin.value == "none":
                continue
            item["checkin"] = rule.checkin.label
        else:
            continue

        rows.append(item)
        if len(rows) >= MAX_RESULTS:
            break
    return rows
