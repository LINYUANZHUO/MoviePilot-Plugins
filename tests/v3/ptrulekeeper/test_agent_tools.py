"""
三个 Agent 工具 ``run()`` 的行为测试。

## 为什么需要假宿主

工具类只在宿主存在时定义（``agent.py`` 里是 ``if MoviePilotTool is not object``），
因为要继承真实的 ``MoviePilotTool``。宿主的那个基类依赖 langchain，
插件仓库里跑不了。

所以这里注入一个最小的 ``app.agent.tools.base.MoviePilotTool`` 和
``tags.ToolTag``，再重新加载 ``agent`` 模块。注入的基类只提供 pydantic
模型能力和一个空的 ``__init__``——``run()`` 的全部逻辑都在插件自己的代码里，
不依赖基类实现。

## 这一步的价值

宿主契约测试（``tests/host/``）里有三条冒烟断言：工具能实例化、能返回
可解析 JSON、名称不冲突。它们证明不了 ``run()`` 说的话对不对，而 ``run()``
的输出会直接进模型上下文、被转述给用户。

本文件守的是 ``run()`` 里的三条：

1. 没有数据时说"还没有数据"，不能返回空的成功结果；
2. 站点不存在时明确说找不到，并列出可用的站；
3. 概念解释在汇总为空时，必须带一句"这是没资料、不是没要求"。
"""

from __future__ import annotations

import importlib
import json
import sys
import types

import pytest

from plugins.v3.ptrulekeeper.models import (
    CheckinMode, Confidence, HrMode, RuleSource, SiteRule, SiteView,
)


@pytest.fixture(scope="module")
def toolmod():
    """
    注入假宿主后重新加载 agent 模块，返回带工具类的版本。

    模块级 fixture：工具类定义一次即可，重载是幂等的。
    """
    created = []

    def _ensure_pkg(name: str) -> None:
        if name not in sys.modules:
            mod = types.ModuleType(name)
            mod.__path__ = []
            sys.modules[name] = mod
            created.append(name)

    for pkg in ("app.agent", "app.agent.tools"):
        _ensure_pkg(pkg)

    class _FakeMoviePilotTool:
        """只够让 pydantic 字段定义和实例化跑通。"""

        def __init__(self, **kwargs):
            for key, value in kwargs.items():
                setattr(self, key, value)

    base_mod = types.ModuleType("app.agent.tools.base")
    base_mod.MoviePilotTool = _FakeMoviePilotTool
    sys.modules["app.agent.tools.base"] = base_mod

    tags_mod = types.ModuleType("app.agent.tools.tags")

    class _ToolTag:
        Read = "read"
        Write = "write"

    tags_mod.ToolTag = _ToolTag
    sys.modules["app.agent.tools.tags"] = tags_mod

    from plugins.v3.ptrulekeeper import agent as agent_mod

    reloaded = importlib.reload(agent_mod)
    yield reloaded

    # 清理：把 sys.modules 里的假宿主摘掉，并恢复真实（无宿主）版本，
    # 否则同一次会话里其它测试会拿到带工具类的模块。
    for name in ("app.agent.tools.base", "app.agent.tools.tags"):
        sys.modules.pop(name, None)
    for name in created:
        sys.modules.pop(name, None)
    importlib.reload(agent_mod)


@pytest.fixture
def provider(monkeypatch, toolmod):
    """
    把规则库提供器换成测试数据。

    ``_RuleToolBase._provider`` 里写的是 ``from . import get_rule_provider``
    （函数内导入，为了避开加载顺序问题），所以替换点在**包**上，
    不在 ``agent`` 模块上。
    """
    import plugins.v3.ptrulekeeper as pkg

    state = {"views": [], "risks": []}

    def _provider():
        return state["views"], state["risks"]

    monkeypatch.setattr(pkg, "get_rule_provider", lambda: _provider)
    return state


def _rule(domain: str, name: str = "", **kw) -> SiteRule:
    base = dict(source=RuleSource.USER, confidence=Confidence.UNVERIFIED)
    base.update(kw)
    return SiteRule(domain=domain, name=name or domain, **base)


def _load(payload: str) -> dict:
    return json.loads(payload)


def _tool(toolmod, cls_name: str):
    cls = getattr(toolmod, cls_name)
    return cls(session_id="test", user_id="test")


# ---------------------------------------------------------------------- 空数据


class TestNoData:
    """插件刚装好、还没采集时，工具必须说"没有数据"而不是返回空成功。"""

    @pytest.mark.asyncio
    async def test_query_rules_reports_no_data(self, toolmod, provider):
        payload = _load(await _tool(toolmod, "QuerySiteRulesTool").run(site=""))
        assert payload["success"] is False
        assert "没有数据" in payload["message"] or "还没有数据" in payload["message"]

    @pytest.mark.asyncio
    async def test_list_risks_without_checks_explains_ambiguity(self, toolmod, provider):
        """
        没有风险时是 ``success: True``，但必须说明这有两种可能。

        「没有风险」是有效结论，「还没检查过」也是同样的输出。不把两种情形
        说清楚，用户会以为自己的账号万事大吉，而实际上插件一次都没跑过。
        """
        payload = _load(await _tool(toolmod, "ListPtRisksTool").run())
        assert payload["success"] is True
        assert payload["count"] == 0
        assert "还没有检查过" in payload["message"]

    @pytest.mark.asyncio
    async def test_explain_reports_no_data(self, toolmod, provider):
        payload = _load(await _tool(toolmod, "ExplainPtRuleTool").run(concept="H&R"))
        # 概念解释即使没数据也应给出定义——定义不依赖规则库
        assert payload["success"] is True
        assert payload["definition"]


# ---------------------------------------------------------------------- 查规则


class TestQuerySiteRules:
    """``run()`` 的站点定位与未找到处理。"""

    @pytest.mark.asyncio
    async def test_returns_site_with_rule(self, toolmod, provider):
        provider["views"] = [
            SiteView(domain="m-team.io", name="馒头", rule=_rule("m-team.io", "馒头")),
        ]
        payload = _load(await _tool(toolmod, "QuerySiteRulesTool").run(site="m-team.io"))
        assert payload["success"] is True
        assert payload["count"] == 1
        assert payload["sites"][0]["rules"] is not None

    @pytest.mark.asyncio
    async def test_unknown_site_lists_available(self, toolmod, provider):
        """
        找不到时要说找不到，并给出可用的站点名。

        让模型知道有哪些站可查，比单纯说"没有"有用得多——它可以直接
        换一个站重试，而不是猜。
        """
        provider["views"] = [
            SiteView(domain="m-team.io", name="馒头", rule=_rule("m-team.io", "馒头")),
        ]
        payload = _load(
            await _tool(toolmod, "QuerySiteRulesTool").run(site="no-such-site.example")
        )
        assert payload["success"] is False
        assert "没有找到" in payload["message"]
        assert payload["available_sites"]

    @pytest.mark.asyncio
    async def test_site_without_rule_is_marked(self, toolmod, provider):
        """
        MP 里配了站点但插件没有它的规则时，要显式说明"没有资料"。

        这一行最容易出问题：不给 ``rules_unknown``，``rules=None`` 单独出现，
        模型可能当成"这个站没有限制"。
        """
        provider["views"] = [SiteView(domain="unknown.com", name="未知站", rule=None)]
        payload = _load(await _tool(toolmod, "QuerySiteRulesTool").run(site="unknown.com"))
        site = payload["sites"][0]
        assert site["rules"] is None
        assert site.get("rules_unknown"), "缺少 rules_unknown 说明"

    @pytest.mark.asyncio
    async def test_disclaimer_always_present(self, toolmod, provider):
        """每条返回都要带免责说明，这是硬要求。"""
        provider["views"] = [
            SiteView(domain="m-team.io", name="馒头", rule=_rule("m-team.io", "馒头")),
        ]
        payload = _load(await _tool(toolmod, "QuerySiteRulesTool").run(site="m-team.io"))
        assert "disclaimer" in payload
        assert "站点规则页" in payload["disclaimer"]

    @pytest.mark.asyncio
    async def test_truncation_notice(self, toolmod, provider):
        """列表被截断时必须说明，否则模型以为自己看到了全部。"""
        provider["views"] = [
            SiteView(domain=f"s{i}.com", name=f"S{i}", rule=_rule(f"s{i}.com", f"S{i}"))
            for i in range(toolmod.MAX_RESULTS + 5)
        ]
        payload = _load(await _tool(toolmod, "QuerySiteRulesTool").run(site=""))
        assert "truncated" in payload
        assert payload["total_sites"] == toolmod.MAX_RESULTS + 5

    @pytest.mark.asyncio
    async def test_limit_three_when_keyword_given(self, toolmod, provider):
        """带关键词时最多返回 3 条——关键词命中太多说明问得太模糊。"""
        provider["views"] = [
            SiteView(domain=f"pt.example{i}.com", name=f"示例{i}",
                     rule=_rule(f"pt.example{i}.com", f"示例{i}"))
            for i in range(6)
        ]
        payload = _load(await _tool(toolmod, "QuerySiteRulesTool").run(site="example"))
        assert payload["count"] <= 3


# ---------------------------------------------------------------------- 概念解释


class TestExplainPtRule:
    """``run()`` 里的汇总与「没资料」说明。"""

    @pytest.mark.asyncio
    async def test_known_concept_has_definition(self, toolmod, provider):
        provider["views"] = [
            SiteView(domain="a.com", name="A站", rule=_rule("a.com", "A站")),
        ]
        payload = _load(
            await _tool(toolmod, "ExplainPtRuleTool").run(concept="H&R", site="a.com")
        )
        assert payload["definition"]
        assert "unknown" not in payload["definition"]

    @pytest.mark.asyncio
    async def test_unknown_concept_says_so(self, toolmod, provider):
        provider["views"] = [
            SiteView(domain="a.com", name="A站", rule=_rule("a.com", "A站")),
        ]
        payload = _load(
            await _tool(toolmod, "ExplainPtRuleTool").run(concept="不存在的概念")
        )
        assert "没有" in payload["definition"]
        assert "通用" in payload["definition"]

    @pytest.mark.asyncio
    async def test_empty_summary_is_explained(self, toolmod, provider):
        """
        汇总为空时必须附说明，否则模型会说"所有站都没这项要求"。

        这一条对应实际缺陷：``分享率`` 原先没有汇总分支，恒返回 ``[]``，
        模型据此回答"没有站点对分享率有要求"。现在分支补上了，但"确实
        一个站都没填"时同样会返回空——两种情形都必须说明清楚。
        """
        provider["views"] = [
            SiteView(domain="a.com", name="A站", rule=_rule("a.com", "A站")),
        ]
        payload = _load(await _tool(toolmod, "ExplainPtRuleTool").run(concept="分享率"))
        assert payload["sites_summary"] == []
        note = payload.get("sites_summary_note", "")
        assert "不代表" in note, f"空汇总缺少澄清说明：{payload}"
        assert "没资料" in note or "没有相关资料" in note

    @pytest.mark.asyncio
    async def test_nonempty_summary_has_no_note(self, toolmod, provider):
        """有数据时不该附那句澄清，否则读起来像在推脱。"""
        provider["views"] = [
            SiteView(domain="a.com", name="A站",
                     rule=_rule("a.com", "A站", seed_min_ratio=1.2)),
        ]
        payload = _load(await _tool(toolmod, "ExplainPtRuleTool").run(concept="分享率"))
        assert payload["sites_summary"]
        assert "sites_summary_note" not in payload

    @pytest.mark.asyncio
    async def test_site_values_for_single_site(self, toolmod, provider):
        provider["views"] = [
            SiteView(domain="a.com", name="A站",
                     rule=_rule("a.com", "A站", hr_mode=HrMode.PARTIAL, hr_seed_hours=24.0)),
        ]
        payload = _load(
            await _tool(toolmod, "ExplainPtRuleTool").run(concept="H&R", site="a.com")
        )
        assert payload["site_values"]["seed_hours"] == 24.0
        assert "data_quality" in payload

    @pytest.mark.asyncio
    async def test_unknown_site_reported(self, toolmod, provider):
        provider["views"] = [
            SiteView(domain="a.com", name="A站", rule=_rule("a.com", "A站")),
        ]
        payload = _load(
            await _tool(toolmod, "ExplainPtRuleTool").run(concept="H&R", site="zzz.example")
        )
        assert "site_not_found" in payload

    @pytest.mark.asyncio
    async def test_empty_concept_rejected(self, toolmod, provider):
        payload = _load(await _tool(toolmod, "ExplainPtRuleTool").run(concept="  "))
        assert payload["success"] is False


# ---------------------------------------------------------------------- 风险列表


class TestListPtRisks:
    """``run()`` 必须把"没有问题"和"没法判断"区分开。"""

    @pytest.mark.asyncio
    async def test_no_risks_is_success(self, toolmod, provider):
        provider["views"] = [
            SiteView(domain="a.com", name="A站", rule=_rule("a.com", "A站")),
        ]
        payload = _load(await _tool(toolmod, "ListPtRisksTool").run())
        assert payload["success"] is True
        assert payload["count"] == 0

    @pytest.mark.asyncio
    async def test_reports_risks(self, toolmod, provider):
        from plugins.v3.ptrulekeeper.models import Risk, RiskKind, RiskLevel

        provider["views"] = [
            SiteView(domain="a.com", name="A站", rule=_rule("a.com", "A站")),
        ]
        provider["risks"] = [
            Risk(kind=RiskKind.HR_ACTIVE_NO_SEED, level=RiskLevel.CRITICAL,
                 site_domain="a.com", site_name="A站", title="零做种",
                 detail="该站要求 H&R，但你的做种数是 0。"),
        ]
        payload = _load(await _tool(toolmod, "ListPtRisksTool").run())
        assert payload["count"] == 1
        assert payload["risks"][0]["level"]
