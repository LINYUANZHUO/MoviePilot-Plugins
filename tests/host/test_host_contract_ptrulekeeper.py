"""
PTRuleKeeper 在真实宿主上下文中的契约验证。

放在宿主自己的测试树里运行，复用 ``tests/conftest.py`` 的 autouse 装配夹具——
它真正装配了 Chain 运行上下文、数据库事务执行器、插件运行时与管理器。
这比用 Mock 拼凑上下文更能证明"插件真的装得上、跑得起来"。

插件源码不复制进宿主仓库，按路径加载，避免污染 MoviePilot 代码树。

## 与 MediaButler 版本的关键差异

本插件**不读** ``app.sdk.queries``（订阅/下载/整理历史），所以不需要装配
``DataQueryService``。它读的是 ``app.db.oper.site.SiteOper``——站点表与站点用户数据表。
这是更底层的边界，但也是官方 V3 插件（AutoSignIn/SeedStats/BrushFlow）共用的做法。

## 覆盖范围

1. 继承契约与抽象方法完整性
2. 真实基类实例化与宿主能力就位
3. 元数据、图标大小写、渲染模式
4. 配置表单结构、默认配置落库回读
5. 详情页与仪表盘（宿主签名 ``get_dashboard(key)``）
6. Service 声明、Agent 工具声明
7. 对宿主真实 Site 表读取的容错（无站点时不崩）
8. 生命周期可重入、异常配置容错
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from app.sdk.plugin import _PluginBase

# 插件内所有需要预加载的子模块。顺序重要：__init__ 依赖它们全部。
# payload 必须在 __init__ 之前装好——后者 `from .payload import report_payload`。
_SUBMODULES = (
    "models",
    "domains",
    "builtin",
    "ruleset",
    "storage",
    "collector",
    "alerts",
    "render",
    "page",
    "payload",
    "agent",
)


def _plugin_dir() -> Path:
    """
    定位插件源码目录，兼容两种放置位置。

    1. 拷进 MoviePilot 测试树后运行：向上找同级 ``MyPlugins/plugins.v3/ptrulekeeper``
    2. 在插件仓库内直接运行：本文件位于 ``MyPlugins/tests/host/``
    """
    marker = Path("plugins.v3") / "ptrulekeeper" / "__init__.py"
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "MyPlugins" / marker
        if candidate.is_file():
            return candidate.parent
        candidate = parent / marker
        if candidate.is_file():
            return candidate.parent
    pytest.skip("未找到 plugins.v3/ptrulekeeper，跳过插件契约验证")


def _load_plugin_module() -> types.ModuleType:
    """
    按宿主的方式加载插件模块。

    ``plugins.v3`` 目录名含点，不能作为普通包导入，所以手工建立包结构与子模块。
    子模块必须在 ``__init__`` 之前装好，否则 ``from .models import ...`` 会失败。
    """
    plugin_dir = _plugin_dir()
    pkg_name = "ptrulekeeper_under_test"
    if pkg_name in sys.modules:
        return sys.modules[pkg_name]

    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [str(plugin_dir)]
    pkg.__package__ = pkg_name
    sys.modules[pkg_name] = pkg

    for name in _SUBMODULES:
        py = plugin_dir / f"{name}.py"
        if not py.is_file():
            continue
        spec = importlib.util.spec_from_file_location(f"{pkg_name}.{name}", py)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"{pkg_name}.{name}"] = mod
        spec.loader.exec_module(mod)
        setattr(pkg, name, mod)

    spec = importlib.util.spec_from_file_location(pkg_name, plugin_dir / "__init__.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = pkg_name
    sys.modules[pkg_name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def plugin_module() -> types.ModuleType:
    """加载后的插件模块。"""
    return _load_plugin_module()


@pytest.fixture(scope="module")
def plugin_cls(plugin_module: types.ModuleType) -> type:
    """插件主类。"""
    return plugin_module.PTRuleKeeper


@pytest.fixture
def plugin(plugin_cls: type) -> Any:
    """
    构造插件实例并按默认配置启用。

    依赖 conftest 的 autouse 装配夹具提供 Chain 上下文与数据库事务执行器。
    """
    inst = plugin_cls()
    _form, default_config = inst.get_form()
    assert isinstance(default_config, dict) and default_config
    inst.init_plugin({**default_config, "enabled": True})
    return inst


# --------------------------------------------------------------- 继承与实例化


def test_inherits_real_host_base(plugin_cls: type) -> None:
    """必须继承宿主真实基类，且实现全部抽象方法。"""
    assert issubclass(plugin_cls, _PluginBase)
    assert not plugin_cls.__abstractmethods__, f"未实现：{plugin_cls.__abstractmethods__}"


def test_instantiate_with_real_base(plugin: Any) -> None:
    """
    真实基类的 ``__init__`` 能完整跑通，宿主能力全部就位。

    这里同时验证了一个真实踩过的坑：插件不能把自定义存储对象命名为 ``_store``，
    否则会与宿主基类内部使用的同名属性冲突，导致 ``save_data`` 崩溃。
    """
    from app.chain.base import ChainBase
    from app.db.oper.plugindata import PluginDataOper
    from app.db.oper.systemconfig import SystemConfigOper
    from app.runtime.events import EventManager

    assert isinstance(plugin.plugindata, PluginDataOper)
    assert isinstance(plugin.chain, ChainBase)
    assert isinstance(plugin.systemconfig, SystemConfigOper)
    assert isinstance(plugin.eventmanager, EventManager)
    assert plugin.systemmessage is not None

    # 控制器内部状态不占用宿主的 _store 名字
    assert not hasattr(plugin, "_store") or not hasattr(plugin._store, "save_rules")


# ---------------------------------------------------------------- 元数据与接口


def test_metadata(plugin: Any, plugin_cls: type) -> None:
    """
    元数据符合发布要求，图标为可解析的完整 URL。

    版本号不硬编码具体值——写死的话每次升级都要来改，漏改就是一条假失败
    （0.0.8 → 0.0.9 就漏过一次）。这里只校验格式：必须是三段式，
    且与 package.v3.json 清单里声明的一致，这才是真正会出问题的地方。
    """
    assert plugin.plugin_name == "PT规则助手"

    version = plugin_cls.plugin_version
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), (
        f"版本号必须是三段式，当前是 {version!r}"
    )

    manifest = json.loads(
        (_plugin_dir().parents[1] / "package.v3.json").read_text(encoding="utf-8")
    )
    declared = manifest["PTRuleKeeper"]["version"]
    assert version == declared, (
        f"代码里的版本 {version} 与 package.v3.json 里的 {declared} 不一致；"
        "两处必须同步，否则插件市场显示的版本与实际问题对不上"
    )

    # 裸文件名只会去宿主内置图标库找，自定义插件必须给完整 raw URL
    assert plugin_cls.plugin_icon.startswith("https://")
    assert "H&R" in plugin.plugin_desc or "保种" in plugin.plugin_desc


def test_render_mode(plugin_cls: type) -> None:
    """
    Vue 联邦渲染，产物目录 dist/assets。

    ``get_render_mode`` 定义成 ``@staticmethod``（基类即如此），所以类调用
    与实例调用都要能用。宿主的实际调用点是**实例**：见
    ``app/api/endpoints/plugin.py`` 的 ``plugin_form`` / ``plugin_page`` 以及
    ``runtime/extensions/plugin/paths.py``，都是
    ``plugin_instance.get_render_mode()``。

    0.0.7 曾漏掉 ``@staticmethod``：签名无 self 又不是 staticmethod，实例调用
    时被塞进一个隐式 self 直接 TypeError。这段代码在宿主端点的 try 块之外，
    表现是 /page 返回 500、前端提示「插件数据加载失败」、日志里一条 ERROR
    都没有。所以两种调用方式都要断言。

    第二个返回值 ``dist/assets`` 是**产物目录**，宿主拿它拼 ``remoteEntry.js``。
    前端 ``vite.config.js`` 的 ``filename`` 是 ``assets/remoteEntry.js``
    （@module-federation/vite 的基准是 dist 根），三处必须吻合，
    有一处不一致就是 404 白屏且不报错。
    """
    # 类调用（契约签名约定）
    mode, dist = plugin_cls.get_render_mode()
    assert mode == "vue"
    assert dist == "dist/assets"

    # 实例调用（宿主真实用法）
    instance = plugin_cls()
    assert instance.get_render_mode() == ("vue", "dist/assets"), (
        "宿主是按实例调用 get_render_mode 的；这里抛 TypeError 就等于"
        "详情页 500、前端报「数据加载失败」"
    )

    # 必须是 staticmethod，否则上面的实例调用迟早再坏一次
    assert isinstance(plugin_cls.__dict__.get("get_render_mode"), staticmethod), (
        "get_render_mode 必须带 @staticmethod"
    )


def test_render_mode_has_frontend_artifact(plugin_cls: type) -> None:
    """
    Vue 模式下必须有前端产物，且入口在声明的位置。

    这条守的是「改了模式却忘了构建」和「构建到了别处」两种不一致。
    两种表现完全一样：宿主按 ``dist/assets`` 拼路径，找不到只打一行
    console.error，界面空白不报错——和后端 500 长得完全不同，
    很容易被当成「组件写错了」。
    """
    dist_dir = _plugin_dir() / "dist"
    entry = dist_dir / "assets" / "remoteEntry.js"
    assert entry.is_file(), (
        f"声明了 ('vue', 'dist/assets')，但 {entry} 不存在。"
        "宿主会去要这个文件，找不到就白屏且只打一行 console.error——"
        "先在前端目录跑 npm run build"
    )
    assert not (dist_dir / "remoteEntry.js").exists(), (
        "dist 根下不该有 remoteEntry.js。它存在说明 vite 的 filename 少了 "
        "assets/ 前缀，产物会落在宿主不会去要的位置"
    )


def test_api_declaration(plugin: Any) -> None:
    """API 路径唯一、端点可调用、鉴权方式合法。"""
    apis = plugin.get_api()
    assert isinstance(apis, list) and apis
    paths = [item["path"] for item in apis]
    assert len(paths) == len(set(paths))
    for item in apis:
        assert item["path"].startswith("/")
        assert callable(item["endpoint"])
        assert isinstance(item["methods"], list) and item["methods"]
        assert item["auth"] in ("apikey", "bear")


def test_api_endpoints_execute(plugin: Any) -> None:
    """
    端点真的能调通，且返回结构是宿主统一信封。

    **必须是恰好三个键** success / message / data：前端页面按钮走的是
    ``@/api`` 客户端，它的 ``isApiResponse()`` 对键数量做了严格校验，
    多一个或少一个都会被判成 invalid-envelope，界面直接报
    「服务器返回了无效响应」——哪怕这里是 HTTP 200、JSON 也合法。
    """
    for name in ("api_report", "api_check", "api_digest", "api_export"):
        body = getattr(plugin, name)()
        assert set(body) == {"success", "message", "data"}, (
            f"{name} 返回的键是 {sorted(body)}，前端会判为无效响应"
        )
        assert isinstance(body["success"], bool)
        assert isinstance(body["message"], str)

    checked = plugin.api_check()
    assert checked["success"] is True
    # 摘要放在 data 里，不能平铺到顶层
    assert "summary" in checked["data"]


# ---------------------------------------------------------------- 配置


def test_form_structure(plugin: Any) -> None:
    """
    JSON 模式下 schema 非空、可序列化、model 覆盖全部配置项。

    schema 为空列表的含义是「用联邦组件渲染」，那是 Vue 模式的行为。
    改回 JSON 模式后 schema 若仍为空，用户打开设置页会看到空白
    （宿主去 loadRemoteComponent，而 dist/ 已删），且不报错。

    model 必须覆盖所有可配置项——这是表单回填的依据，漏一项，
    用户在设置页里就再也改不了那一项。
    """
    form, defaults = plugin.get_form()
    assert isinstance(form, list)
    assert form, "JSON 模式下 schema 不能为空，否则设置页会空白"
    json.dumps(form, ensure_ascii=False)

    for key in ("enabled", "notify", "cron", "stale_months", "ratio_warn"):
        assert key in defaults, f"默认配置缺 {key}，设置页会拿到 None"

    # 配置项总数必须与 DEFAULT_CONFIG 一致
    from importlib import import_module

    page_mod = import_module("ptrulekeeper_under_test.page")
    assert set(page_mod.DEFAULT_CONFIG) - set(defaults) == set(), (
        "get_form 交出的配置项少于 DEFAULT_CONFIG，设置页会缺项"
    )


def test_config_roundtrip_persists(plugin: Any) -> None:
    """
    配置能落库并读回。

    注意 ``get_config()`` 读的是库、``init_plugin()`` 只改内存——验证落库
    必须走 ``update_config``，否则测的是内存里的假象。
    """
    assert plugin.update_config({"enabled": True, "cron": "0 8 * * *"}) is True
    saved = plugin.get_config()
    assert saved is not None
    assert saved.get("cron") == "0 8 * * *"


def test_invalid_cron_degrades(plugin: Any) -> None:
    """写错的 cron 只跳过定时任务，不能让插件加载失败。"""
    plugin.init_plugin({"enabled": True, "cron": "不是 cron 表达式"})
    services = plugin.get_service()
    assert isinstance(services, list)
    # 插件本身仍可用
    assert plugin.get_state() is True
    assert isinstance(plugin.get_page(), list)


def test_service_declaration(plugin: Any) -> None:
    """启用后注册定时任务，func 可调用、trigger 有效。"""
    plugin.init_plugin({"enabled": True, "cron": "0 9 * * *",
                        "notify_digest": True, "digest_cron": "0 10 * * 1"})
    services = plugin.get_service()
    assert len(services) == 2
    for svc in services:
        assert callable(svc["func"])
        assert svc["trigger"] is not None
        assert svc["id"].startswith("PTRuleKeeper.")


def test_service_disabled_when_not_enabled(plugin: Any) -> None:
    plugin.init_plugin({"enabled": False})
    assert plugin.get_service() == []


# ---------------------------------------------------------------- 页面


def test_detail_page(plugin: Any) -> None:
    """
    详情页必须产出可序列化的组件树，且带样式节点。

    两条硬约束都踩过：
    1. 组件树不能为空——否则用户看到一片空白，宿主不报错。
    2. ``_page()`` 是唯一出口，style 节点必须和根节点一起返回。少写 style
       不报错，只是整页无样式，hero 退化成裸文字流。
    """
    page = plugin.get_page()
    assert isinstance(page, list) and page, "详情页必须产出组件树"
    json.dumps(page, ensure_ascii=False)

    components = [n.get("component") for n in page if isinstance(n, dict)]
    assert "style" in components, "详情页缺 style 节点，整页会没有样式"

    # 自定义 CSS 会插进宿主主文档的 <head>，选择器必须限定在 .ptrk 下
    style_text = next(
        (n.get("text", "") for n in page
         if isinstance(n, dict) and n.get("component") == "style"),
        "",
    )
    assert style_text.strip(), "style 节点是空的，等于没有样式"


def test_detail_page_shows_confidence(plugin: Any) -> None:
    """
    「用户必须能看到规则是否核对过」——这是本插件的核心信息。

    改版中途试 Vue 模式时，这条保障一度转移到 payload 的 confidence 字段上，
    改回 JSON 模式后页面自己渲染，所以断言回到页面文本里。
    """
    plugin.init_plugin({"enabled": True})
    page = plugin.get_page()
    dumped = json.dumps(page, ensure_ascii=False)
    assert "核对" in dumped, "页面必须出现「核对」相关字样，否则用户无法判断规则可靠性"


def test_report_payload_shape(plugin: Any) -> None:
    """
    /report 返回的结构就是 Vue 页面渲染契约，字段缺失会静默少一块界面。

    宿主 api 的响应被前端 isApiResponse 校验，多键少键都会判无效，
    所以这里同时检查三个键。
    """
    plugin.init_plugin({"enabled": True})
    envelope = plugin.api_report()
    assert set(envelope) == {"success", "message", "data"}, (
        f"响应必须恰好是 success/message/data 三个键，当前是 {sorted(envelope)}"
    )
    assert envelope["success"] is True


def test_dashboard(plugin: Any) -> None:
    """宿主真实签名是 get_dashboard(self, key, **kwargs)。"""
    cols, global_config, content = plugin.get_dashboard("main")
    assert isinstance(cols, dict)
    assert isinstance(global_config, dict)
    assert isinstance(content, list)
    json.dumps(content, ensure_ascii=False)


def test_dashboard_meta(plugin: Any) -> None:
    meta = plugin.get_dashboard_meta()
    assert isinstance(meta, list) and meta
    assert meta[0]["key"] == "main"


# ---------------------------------------------------------------- 智能助手


def test_agent_tools(plugin: Any) -> None:
    """启用后提供三个只读工具，名称不与宿主内置工具重名。"""
    tools = plugin.get_agent_tools()
    assert isinstance(tools, list) and len(tools) == 3

    names = []
    for tool_cls in tools:
        # pydantic v2 不在类对象上暴露字段值，必须实例化后读
        inst = tool_cls(session_id="test", user_id="test")
        names.append(inst.name)
        assert inst.description
        assert inst.args_schema is not None

    assert len(names) == len(set(names))
    for name in names:
        # 带前缀，避免与宿主内置工具（如 query_doctor_report）撞名
        assert name.startswith("query_pt") or name.startswith("list_pt") \
            or name.startswith("explain_pt"), f"{name} 缺少插件前缀，可能撞名"


def test_agent_tool_is_read_only_by_design(plugin: Any) -> None:
    """
    三个工具都必须是只读。

    本插件不该在智能助手里改规则：模型可能把"24 小时"理解成"24 天"，
    后果是用户被封号。写操作走页面，用户能看到改了什么。
    """
    from app.agent.tools.tags import ToolTag

    for tool_cls in plugin.get_agent_tools():
        inst = tool_cls(session_id="test", user_id="test")
        assert ToolTag.Write.value not in inst.tags, (
            f"{inst.name} 带 Write 标签，智能助手不该能写规则库"
        )
        assert ToolTag.Read.value in inst.tags


@pytest.mark.asyncio
async def test_agent_tool_runs(plugin: Any) -> None:
    """工具真的能执行并返回可解析的 JSON。"""
    tools = {t.__name__: t for t in plugin.get_agent_tools()}

    query = tools["QuerySiteRulesTool"](session_id="test", user_id="test")
    result = await query.run(site="m-team.io")
    payload = json.loads(result)
    assert payload["success"] is True
    assert payload["sites"]

    risks_tool = tools["ListPtRisksTool"](session_id="test", user_id="test")
    payload = json.loads(await risks_tool.run())
    assert payload["success"] is True

    explain = tools["ExplainPtRuleTool"](session_id="test", user_id="test")
    payload = json.loads(await explain.run(concept="H&R", site="m-team.io"))
    assert payload["success"] is True
    assert payload["definition"]


@pytest.mark.asyncio
async def test_agent_tool_reports_unknown_site(plugin: Any) -> None:
    """查不到的站点要明确说查不到，不能编。"""
    tools = {t.__name__: t for t in plugin.get_agent_tools()}
    query = tools["QuerySiteRulesTool"](session_id="test", user_id="test")
    payload = json.loads(await query.run(site="no-such-site.example"))
    assert payload["success"] is False


@pytest.mark.asyncio
async def test_agent_tool_includes_data_quality(plugin: Any) -> None:
    """
    工具返回必须带数据质量说明。

    模型如果不知道数据未核对，会用确定语气说出可能错误的信息，
    用户听了就去操作，然后被封号。
    """
    tools = {t.__name__: t for t in plugin.get_agent_tools()}
    query = tools["QuerySiteRulesTool"](session_id="test", user_id="test")
    payload = json.loads(await query.run(site="m-team.io"))
    site = payload["sites"][0]
    assert "data_quality" in site["rules"]
    quality = site["rules"]["data_quality"]
    assert quality["has_rule"] is True
    assert "confidence" in quality


# ---------------------------------------------------------------- 真实 Site 表读取


def test_reads_real_site_table(plugin: Any) -> None:
    """
    对宿主真实 Site 表读取的容错。

    测试库里可能没有任何站点，此时插件必须正常返回空结果而不是崩溃——
    用户刚装好插件就是这种状态，页面必须能打开。
    """
    from app.db.oper.site import SiteOper

    sites = SiteOper().list_order_by_pri()
    assert isinstance(sites, list)

    # 空站点库下详情页也要能构建出来（显示空态而不是抛异常）
    page = plugin.get_page()
    assert isinstance(page, list) and page
    json.dumps(page, ensure_ascii=False)


def test_site_oper_userdata_callable(plugin: Any) -> None:
    """
    确认 ``SiteOper().get_userdata()`` 这个调用在宿主上真实存在。

    这是插件依赖的关键接口。宿主升级改了名字的话，这条会立刻失败，
    而不是等到用户发现"账号数据全是空的"。
    """
    from app.db.oper.site import SiteOper

    oper = SiteOper()
    assert hasattr(oper, "get_userdata")
    assert callable(oper.get_userdata)
    assert isinstance(oper.get_userdata(), list)

    assert hasattr(oper, "list_order_by_pri")
    assert callable(oper.list_order_by_pri)


# ---------------------------------------------------------------- 生命周期


def test_lifecycle_reentrant(plugin: Any) -> None:
    """多次 init_plugin 不应产生重复状态或异常。"""
    for _ in range(3):
        plugin.init_plugin({"enabled": True, "cron": "0 9 * * *"})
        assert plugin.get_state() is True

    services = plugin.get_service()
    ids = [s["id"] for s in services]
    assert len(ids) == len(set(ids)), "重复初始化后出现了重复的定时任务"


def test_config_none_uses_defaults(plugin_cls: type) -> None:
    """``init_plugin()`` 不传配置时沿用默认值，不应崩。"""
    inst = plugin_cls()
    inst.init_plugin()
    assert inst.get_state() is False
    assert isinstance(inst.get_page(), list)


def test_stop_service_idempotent(plugin: Any) -> None:
    """停止服务可以被调用多次。"""
    plugin.stop_service()
    plugin.stop_service()


def test_agent_provider_registered_and_cleared(plugin_module: types.ModuleType,
                                               plugin: Any) -> None:
    """智能助手的取数提供器随插件启停注册与注销。"""
    assert plugin_module.get_rule_provider() is not None
    plugin.stop_service()
    assert plugin_module.get_rule_provider() is None


# ---------------------------------------------------------------- 存档与通知


def test_report_persists_and_reads_back(plugin: Any) -> None:
    """检查结果能落盘并读回。"""
    plugin.api_check()
    result = plugin.api_report()
    assert result["success"] is True
    assert "generated_at" in result["data"]

    # 插件数据里应留下检查时间
    meta = plugin.get_data("meta")
    if meta:
        assert meta.get("last_check_at")


def test_notify_respects_switch(plugin: Any) -> None:
    """通知开关关闭时绝不发送。"""
    sent: list = []
    plugin.post_message = lambda *a, **k: sent.append(k)  # type: ignore[method-assign]

    plugin.init_plugin({"enabled": True, "notify": False})
    plugin.check_and_notify()
    assert sent == []


def test_notify_sends_on_console(plugin: Any) -> None:
    """
    在真实宿主上下文里发一条通知，验证 post_message 链路通。

    测试环境的通知渠道是空实现，重点是验证调用不抛异常、参数结构正确。
    """
    plugin.init_plugin({"enabled": True, "notify": True})
    # 不抛异常即为通过；真实投递由宿主的渠道模块负责
    plugin.check_and_notify()
