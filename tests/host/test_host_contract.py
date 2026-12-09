"""
MediaButler 插件在真实宿主上下文中的契约验证。

这个用例放在宿主自己的测试树里，是为了复用 tests/conftest.py 中 autouse 的应用端口装配
夹具——它会真正装配 Chain 运行上下文、数据库事务执行器、插件运行时和管理器。相比在外部
用 MagicMock 拼凑上下文，这里的装配与生产一致，能真正证明插件"装得上、跑得起来"。

插件源码不复制进宿主仓库，而是从工作目录按路径加载，避免污染 MoviePilot 代码树。

覆盖：
1. 继承契约与抽象方法完整性
2. 真实基类实例化、基类能力（plugindata/chain/config/message/event）就位
3. 元数据与静态接口（命令、渲染模式、API 声明）
4. 配置表单结构、默认配置落库与回读
5. 详情页、仪表盘（宿主签名 get_dashboard(key)）
6. Service 声明、Agent 工具声明
7. 报告落盘与读回
8. 生命周期可重入与异常配置容错
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from app.sdk.plugin import _PluginBase


def _plugin_dir() -> Path:
    """
    定位插件源码目录，兼容两种放置位置。

    1. 拷进 MoviePilot 测试树后运行：向上找 MoviePilot 的同级 MyPlugins/plugins.v3/mediabutler
    2. 在插件仓库内直接运行：本文件位于 MyPlugins/tests/host/，插件在同仓库 plugins.v3/
    """
    marker = Path("plugins.v3") / "mediabutler" / "__init__.py"
    for parent in Path(__file__).resolve().parents:
        # 情形 1：宿主与插件仓库同级
        candidate = parent / "MyPlugins" / marker
        if candidate.is_file():
            return candidate.parent
        # 情形 2：就在插件仓库内部
        candidate = parent / marker
        if candidate.is_file():
            return candidate.parent
    pytest.skip("未找到 plugins.v3/mediabutler，跳过插件契约验证")


def _load_plugin_module() -> types.ModuleType:
    """
    按宿主的方式加载插件模块。

    插件目录名 plugins.v3 含点，不能作为普通包导入，因此手工建立包结构与子模块。
    """
    plugin_dir = _plugin_dir()
    pkg_name = "mediabutler_under_test"
    if pkg_name in sys.modules:
        return sys.modules[pkg_name]

    pkg = types.ModuleType(pkg_name)
    pkg.__path__ = [str(plugin_dir)]
    pkg.__package__ = pkg_name
    sys.modules[pkg_name] = pkg

    for extra in ("models", "collector", "alerts", "render", "ai", "page", "agent"):
        py = plugin_dir / f"{extra}.py"
        if not py.is_file():
            continue
        spec = importlib.util.spec_from_file_location(f"{pkg_name}.{extra}", py)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[f"{pkg_name}.{extra}"] = mod
        spec.loader.exec_module(mod)
        setattr(pkg, extra, mod)

    spec = importlib.util.spec_from_file_location(pkg_name, plugin_dir / "__init__.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = pkg_name
    sys.modules[pkg_name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def plugin_cls() -> type:
    """返回插件主类。"""
    return _load_plugin_module().MediaButler


@pytest.fixture(scope="module", autouse=True)
def plugin_query_service() -> Any:
    """
    装配插件数据查询服务（app.sdk.queries 的底层实现）。

    tests/conftest.py 的 autouse 夹具装配了 Chain 上下文与事务执行器，但没有发布
    DataQueryService——那是启动组合根在 lifespan 阶段做的事。缺了它，插件的
    list_subscriptions / list_download_history / list_transfer_history 全部抛
    RuntimeError("插件数据查询服务尚未配置")，插件会把这些错误记入 snapshot.errors
    并继续跑，于是"巡检通过"但实际什么也没采集到。

    这里按 app/startup/composition/database.py 的生产方式手工装配一份，让验证真正
    作用在数据上。收尾时重置，避免影响同进程的其他用例。
    """
    from app.application.query import (
        configure_data_query_service,
        reset_data_query_service,
        DataQueryService,
    )
    from app.db.adapters.query import SqlAlchemyDataQueryAdapter
    from app.db.session import SessionFactory
    from app.db.worker import DatabaseWorker

    worker = DatabaseWorker()
    adapter = SqlAlchemyDataQueryAdapter(SessionFactory)
    configure_data_query_service(
        DataQueryService(
            subscriptions=adapter,
            histories=adapter,
            async_executor=worker,
        )
    )
    try:
        yield
    finally:
        reset_data_query_service()
        try:
            worker.shutdown()
        except Exception:  # noqa: BLE001 - 收尾失败不应掩盖用例结果
            pass


@pytest.fixture
def plugin(plugin_cls: type) -> Any:
    """
    构造插件实例并按默认配置启用。

    依赖 conftest 的 autouse 装配夹具提供 Chain 上下文与数据库事务执行器。
    """
    inst = plugin_cls()
    form, default_config = inst.get_form()
    assert isinstance(default_config, dict) and default_config
    inst.init_plugin({**default_config, "enabled": True})
    return inst


# --------------------------------------------------------------- 继承与实例化
def test_inherits_real_host_base(plugin_cls: type) -> None:
    """插件必须继承宿主真实基类，且实现全部抽象方法。"""
    assert issubclass(plugin_cls, _PluginBase)
    assert not plugin_cls.__abstractmethods__, f"未实现：{plugin_cls.__abstractmethods__}"


def test_instantiate_with_real_base(plugin: Any) -> None:
    """真实基类 __init__ 能完整跑通，并准备好宿主提供的能力。"""
    from app.chain.base import ChainBase
    from app.db.oper.plugindata import PluginDataOper
    from app.db.oper.systemconfig import SystemConfigOper
    from app.runtime.events import EventManager

    assert isinstance(plugin.plugindata, PluginDataOper)
    assert isinstance(plugin.chain, ChainBase)
    assert isinstance(plugin.systemconfig, SystemConfigOper)
    assert isinstance(plugin.eventmanager, EventManager)
    assert plugin.systemmessage is not None


# ---------------------------------------------------------------- 元数据与接口
def test_metadata(plugin: Any, plugin_cls: type) -> None:
    """元数据必须符合发布要求，图标大小写必须与宿主图标库一致。"""
    assert plugin.plugin_name == "影库体检"
    assert plugin_cls.plugin_version == "0.0.8"
    # 裸文件名只会去宿主内置图标库找，自定义插件必须给完整 raw URL
    assert plugin_cls.plugin_icon.startswith("https://")
    assert plugin_cls.plugin_icon.endswith(".png")
    assert plugin_cls.plugin_config_prefix == "mediabutler_"
    assert plugin_cls.auth_level in (0, 1, 2)


def test_command_declaration(plugin_cls: type) -> None:
    """远程命令必须绑定 PluginAction 并携带可识别的 action。"""
    from app.schemas.types import EventType

    cmds = plugin_cls.get_command()
    assert isinstance(cmds, list) and len(cmds) == 1
    cmd = cmds[0]
    assert cmd["cmd"] == "/media_butler"
    assert cmd["event"] == EventType.PluginAction
    assert cmd["data"]["action"] == "media_butler_run"
    assert cmd.get("category"), "企业微信场景要求命令声明分类"


def test_render_mode(plugin_cls: type) -> None:
    """
    使用 Vue 联邦渲染模式，且产物目录必须真实存在。

    这条断言比「字符串对得上」更重要：声明了 vue 却漏提交 dist/assets，
    宿主会拿到一个 404 的 remoteEntry.js，界面表现为空白页而不是报错。
    """
    assert plugin_cls.get_render_mode() == ("vue", "dist/assets")
    plugin_dir = Path(inspect.getfile(plugin_cls)).resolve().parent
    remote_entry = plugin_dir / "dist" / "assets" / "remoteEntry.js"
    assert remote_entry.is_file(), f"缺少联邦入口：{remote_entry}"


def test_remote_entry_exposes_all_three_surfaces(plugin_cls: type) -> None:
    """
    联邦入口必须同时暴露 ./Page、./Config、./Dashboard。

    这三条不是可选项。宿主前端在 render_mode 为 vue 时，分别在这三处
    调用 loadRemoteComponent(id, 'Page' | 'Config' | 'Dashboard')：

    - ``PluginDataDialog.vue``    → ./Page      缺了详情页空白
    - ``PluginConfigDialog.vue``  → ./Config    缺了设置弹窗空白
    - ``DashboardElement.vue``    → ./Dashboard 缺了首页卡片空白

    三处失败都只打一行 console.error，界面表现为局部空白，肉眼极难归因。
    """
    plugin_dir = Path(inspect.getfile(plugin_cls)).resolve().parent
    entry = (plugin_dir / "dist" / "assets" / "remoteEntry.js").read_text(encoding="utf-8")
    for name in ("./Page", "./Config", "./Dashboard"):
        assert name in entry, (
            f"remoteEntry.js 未暴露 {name}；"
            "Vue 模式下宿主会按该名加载组件，缺了对应界面就是空白"
        )


def test_vue_mode_returns_empty_page(plugin_cls: type) -> None:
    """
    Vue 模式下 get_page 必须返回空列表。

    宿主看到 vue 模式就不再渲染 JSON 页面；若这里仍返回 Vuetify JSON，
    两套界面会同时存在，用户看到的是跟随主题错乱的双份内容。
    """
    plugin = plugin_cls()
    plugin.init_plugin({"enabled": True})
    assert plugin.get_page() == []


def test_vue_mode_form_returns_empty_schema(plugin: Any) -> None:
    """
    Vue 模式下 get_form 必须返回「空 schema + 默认 model」。

    这是官方规范里明确写的契约：schema 为空列表时宿主才会去加载联邦的
    './Config' 组件。返回非空 schema 会被当成 JSON 表单渲染，
    而 Vue 模式的插件通常没写完整 JSON 表单，设置页就会残缺。
    """
    schema, model = plugin.get_form()
    assert schema == [], "Vue 模式下必须返回空 schema，否则宿主不会加载 Config 组件"
    assert isinstance(model, dict) and model, "默认配置模型不能为空"
    # 关键配置键必须都在，否则设置弹窗拿不到值
    assert {"enabled", "cron", "window_hours", "storage_warn_percent"} <= set(model)


def test_api_declarations(plugin: Any) -> None:
    """API 声明必须字段完整且 endpoint 可调用。"""
    apis = plugin.get_api()
    assert isinstance(apis, list) and len(apis) >= 2
    paths = {item["path"] for item in apis}
    assert {"/run", "/report"} <= paths
    for item in apis:
        assert {"path", "endpoint", "methods"} <= set(item), f"声明缺字段：{item}"
        assert callable(item["endpoint"])
        assert item["methods"], f"未声明 methods：{item['path']}"


# -------------------------------------------------------------- 配置表单与落库
def test_form_structure(plugin: Any) -> None:
    """
    Vue 模式下配置表单必须返回「空 schema + 完整默认 model」。

    宿主的判定逻辑是：schema 为空列表时，改用联邦方式加载本插件暴露的
    './Config' 组件渲染设置弹窗；schema 非空才当 JSON 表单处理。
    所以这里断言的不是表单结构，而是这个「交给前端」的信号是否成立，
    以及 model 是否足够完整供组件回填。
    """
    form, default_config = plugin.get_form()
    assert form == [], "Vue 模式下 get_form 必须返回空 schema，否则宿主不加载 Config 组件"
    assert isinstance(default_config, dict) and default_config

    # model 会被序列化后传给前端，必须可序列化
    json.dumps(default_config, ensure_ascii=False)

    # 设置组件要能拿到全部配置项，缺键就只能显示组件内置默认值
    for key in ("enabled", "notify", "cron", "window_hours", "storage_warn_percent", "use_ai"):
        assert key in default_config, f"配置模型缺键：{key}"


def test_config_roundtrip(plugin: Any) -> None:
    """配置必须能真实写入宿主数据库并原样读回。"""
    _, default_config = plugin.get_form()
    plugin.update_config(dict(default_config))
    readback = plugin.get_config()
    assert isinstance(readback, dict) and readback
    for key in ("enabled", "cron", "window_hours"):
        assert key in readback, f"回读缺失键：{key}"
        assert readback[key] == default_config[key], f"{key} 回读不一致"


def test_string_number_config_accepted(plugin: Any) -> None:
    """Vuetify 数字输入提交字符串，插件必须归一化而不是崩溃。

    注意 init_plugin 只重建内存状态、不写库；读库要用 update_config + get_config，
    因此这里直接检查插件归一化后的内存配置。
    """
    _, default_config = plugin.get_form()
    noisy = {k: (str(v) if isinstance(v, int) and not isinstance(v, bool) else v)
             for k, v in default_config.items()}
    plugin.init_plugin(noisy)
    config = plugin._config
    # 归一化后必须回到整数类型，否则定时器与时间窗口计算会出错
    for key in ("window_hours", "stalled_days", "repeat_failures", "storage_warn_percent"):
        assert key in config, f"归一化后丢失键：{key}"
        assert isinstance(config[key], int), f"{key} 仍是 {type(config[key]).__name__}: {config[key]!r}"


def test_invalid_number_config_falls_back(plugin: Any) -> None:
    """非法数值配置必须回落到默认值，而不是留下字符串或让插件崩溃。"""
    _, default_config = plugin.get_form()
    plugin.init_plugin({
        **default_config,
        "enabled": True,
        "window_hours": "abc",
        "stalled_days": "-5",
        "storage_warn_percent": "",
    })
    config = plugin._config
    assert isinstance(config["window_hours"], int) and config["window_hours"] > 0
    assert isinstance(config["stalled_days"], int) and config["stalled_days"] > 0
    assert isinstance(config["storage_warn_percent"], int)
    assert 0 < config["storage_warn_percent"] <= 100


# ------------------------------------------------------------ 页面与仪表盘渲染
def test_detail_page(plugin: Any) -> None:
    """
    Vue 模式下详情页 JSON 必须为空，且联邦产物真的存在。

    宿主看到 vue 模式就不再渲染 get_page()；如果这里还返回内容，
    旧 JSON 与 Vue 页面会同时存在，用户看到重复或主题错乱的内容。
    同时顺手验证 remoteEntry.js 在位——产物缺失时宿主只会显示空白。
    """
    page = plugin.get_page()
    assert page == [], "Vue 模式下 get_page 必须返回空列表"

    dist_path = plugin.get_render_mode()[1]
    plugin_dir = Path(inspect.getfile(type(plugin))).resolve().parent
    assert (plugin_dir / dist_path / "remoteEntry.js").is_file(), (
        f"{dist_path}/remoteEntry.js 不存在，宿主会加载出一片空白"
    )


def test_dashboard(plugin: Any) -> None:
    """
    宿主签名是 get_dashboard(key, **kwargs)，必须返回三元组。

    Vue 模式下 body（elements）允许且应当为空：宿主前端
    DashboardElement.vue 只在 render_mode 为 vuetify 时渲染 elements，
    为 vue 时改为加载暴露的 ./Dashboard。断言方向因此相反——
    非空反而说明后端还留着一份不会生效的 JSON。
    """
    meta = plugin.get_dashboard_meta()
    assert isinstance(meta, list) and meta
    key = meta[0]["key"]

    result = plugin.get_dashboard(key)
    assert isinstance(result, tuple) and len(result) == 3
    col, glob, body = result
    assert isinstance(col, dict) and "cols" in col
    assert isinstance(glob, dict)
    assert isinstance(body, list)
    assert body == [], "Vue 模式下 elements 不被渲染，卡片由 ./Dashboard 组件绘制"
    json.dumps([col, glob, body], ensure_ascii=False)


# ------------------------------------------------------- Service 与 Agent 工具
def test_service_declaration(plugin: Any) -> None:
    """启用后必须注册定时巡检 Service，字段完整且 func 可调用。"""
    services = plugin.get_service()
    assert isinstance(services, list)
    assert services, "启用状态下应注册巡检 Service"
    for svc in services:
        assert {"id", "name", "trigger", "func"} <= set(svc), f"Service 声明缺字段：{svc}"
        assert callable(svc["func"])


def test_service_disabled_when_not_enabled(plugin: Any) -> None:
    """停用后不应继续调度。"""
    _, default_config = plugin.get_form()
    plugin.init_plugin({**default_config, "enabled": False})
    assert plugin.get_service() == []
    assert plugin.get_state() is False


def test_invalid_cron_degrades(plugin: Any) -> None:
    """非法 cron 表达式只降级为不调度，不能抛异常拖垮插件加载。"""
    _, default_config = plugin.get_form()
    plugin.init_plugin({**default_config, "enabled": True, "cron": "not a cron"})
    assert plugin.get_service() == []


def test_agent_tools(plugin: Any) -> None:
    """启用时必须向智能助手注册只读查询工具。

    pydantic v2 不在类对象上暴露字段值（getattr(cls, "name") 取不到），
    必须实例化后读，因此这里按 langchain 的方式构造实例再断言。
    """
    from app.agent.tools.base import MoviePilotTool

    tools = plugin.get_agent_tools()
    assert isinstance(tools, list) and tools
    for tool_cls in tools:
        assert isinstance(tool_cls, type)
        assert issubclass(tool_cls, MoviePilotTool)
        assert hasattr(tool_cls, "run"), "工具必须实现 run"

        inst = tool_cls(session_id="test-session", user_id="test-user")
        assert inst.name, "工具必须有 name"
        assert inst.description, "工具必须有 description"
        assert inst.args_schema is not None, "工具必须有 args_schema"
        # 参数模型必须能实例化出 schema，供 langchain 生成工具描述
        schema = inst.args_schema.model_json_schema()
        assert "properties" in schema and schema["properties"], "args_schema 没有字段"


def test_agent_tool_name_not_builtin(plugin: Any) -> None:
    """工具名必须唯一，不能与已有工具冲突。

    直接用宿主的 ToolCatalogSnapshot 做检测——这正是宿主装配工具时的真实机制，
    比自己拼名字集合更可靠（它会按宿主规则校验名称缺失与重名）。
    """
    from app.agent.tools.catalog import ToolCatalogSnapshot

    mine = [
        tool_cls(session_id="s", user_id="u")
        for tool_cls in plugin.get_agent_tools()
    ]
    snapshot = ToolCatalogSnapshot.from_tools(
        mine, plugin_revision=1, factory_revision="mediabutler-test"
    )
    assert not snapshot.collisions, f"工具名冲突：{dict(snapshot.collisions)}"
    assert len(snapshot.tools) == len(mine)


def test_agent_tool_is_read_only_by_design(plugin: Any) -> None:
    """工具声明必须让人一眼看出是只读查询，避免被当成写操作。"""
    for tool_cls in plugin.get_agent_tools():
        inst = tool_cls(session_id="s", user_id="u")
        text = f"{inst.name} {inst.description}".lower()
        assert "read-only" in text or "query" in text, \
            f"工具描述未表明只读/查询语义：{inst.name}"


# ------------------------------------------------------------------ 报告落盘
def test_report_roundtrip(plugin: Any) -> None:
    """巡检报告落盘后必须能原样读回。"""
    models = sys.modules["mediabutler_under_test.models"]
    snapshot = models.Snapshot(
        collected_at="2026-12-08 12:00:00",
        subscribe_total=3,
        subscribe_active=2,
        subscribe_missing=1,
        missing_episodes=4,
        subscribe_stalled=[],
        download_recent=5,
        transfer_recent=4,
        transfer_failed=[],
        transfer_success_rate=0.8,
        mediaservers=[], downloaders=[], storages=[],
        latest_transfer_at="2026-12-08 11:30:00",
        idle_hours=0.5,
        errors=[],
    )
    report = models.Report(snapshot=snapshot, alerts=[], summary="测试摘要")

    plugin._save_report(report)
    loaded = plugin._load_report()
    assert loaded is not None, "报告落盘后读不到"
    assert loaded.snapshot.subscribe_total == 3
    assert loaded.summary == "测试摘要"
    assert Path(plugin._report_path()).is_file()


def test_report_missing_returns_none(plugin: Any) -> None:
    """报告文件不存在时返回 None 而不是抛异常。"""
    path = Path(plugin._report_path())
    if path.is_file():
        path.unlink()
    assert plugin._load_report() is None


# --------------------------------------------------------------- 生命周期
def test_lifecycle_reentrant(plugin: Any) -> None:
    """init → stop → init 必须保持状态一致，宿主会反复调用。"""
    _, default_config = plugin.get_form()
    config = {**default_config, "enabled": True}

    plugin.init_plugin(config)
    first = plugin.get_state()
    plugin.stop_service()
    plugin.init_plugin(config)
    third = plugin.get_state()
    assert first == third is True


def test_config_none_uses_defaults(plugin: Any) -> None:
    """宿主首次加载可能传 None，此时必须回落到默认配置而不是崩溃。"""
    plugin.init_plugin(None)
    config = plugin.get_config()
    assert isinstance(config, dict) and config
    assert "cron" in config


# --------------------------------------------------------------- 端到端巡检
def test_inspect_end_to_end(plugin: Any) -> None:
    """在真实宿主环境跑一次完整巡检：采集 → 判定 → 落盘。

    这是最关键的一条：前面的用例验证的是"结构对不对"，这条验证"真能不能跑完"。
    空库里没有订阅与历史，采集到的应是一个合法空快照，而不是抛异常。
    """
    _, default_config = plugin.get_form()
    # 关掉 AI，避免测试依赖外部大模型
    plugin.init_plugin({**default_config, "enabled": True, "use_ai": False, "notify": False})

    report = plugin.inspect(notify=False)
    assert report is not None, "巡检返回 None，说明内部异常被吞掉了"
    assert report.snapshot.collected_at, "快照缺少采集时间"
    assert isinstance(report.alerts, list)
    assert report.summary, "巡检摘要为空"
    # 采集期的错误必须被记录而不是抛出，方便用户排查
    assert isinstance(report.snapshot.errors, list)

    # 结果必须落盘，页面刷新后还能看到
    assert Path(plugin._report_path()).is_file()
    loaded = plugin._load_report()
    assert loaded is not None
    assert loaded.snapshot.collected_at == report.snapshot.collected_at


def test_inspect_records_errors_instead_of_raising(plugin: Any) -> None:
    """采集子项失败必须记入 errors，而不是让整次巡检崩溃。"""
    _, default_config = plugin.get_form()
    plugin.init_plugin({**default_config, "enabled": True, "use_ai": False, "notify": False})

    report = plugin.inspect(notify=False)
    assert report is not None
    # errors 里的每一条都应是可读字符串
    for err in report.snapshot.errors:
        assert isinstance(err, str) and err


def test_concurrent_inspect_is_rejected(plugin: Any) -> None:
    """同一实例不允许并发巡检，否则会重复推送并争抢落盘。"""
    lock = plugin._lock
    assert lock is not None
    acquired = lock.acquire(blocking=False)
    try:
        assert plugin.inspect(notify=False) is None
    finally:
        if acquired:
            lock.release()


def test_query_text_for_agent(plugin: Any) -> None:
    """智能助手查询入口必须返回可直接给模型读的文本。"""
    import asyncio

    _, default_config = plugin.get_form()
    plugin.init_plugin({**default_config, "enabled": True, "use_ai": False, "notify": False})
    plugin.inspect(notify=False)

    for scope in ("overview", "alert", "storage"):
        text = asyncio.run(plugin.async_query_text(scope=scope))
        assert isinstance(text, str) and text, f"scope={scope} 返回空文本"


# ------------------------------------------------- 真实数据驱动的告警验证
def _insert_stalled_subscription(days: int = 30) -> int:
    """
    往真实库插入一条长时间未更新的订阅。

    直接写库而不走业务接口，是为了精确控制 last_update——这是验证"停滞判定"的唯一办法。

    :param days: 距今天数
    :return: 新订阅主键
    """
    from datetime import datetime, timedelta

    from app.db.models.subscribe import Subscribe
    from app.db.session import SessionFactory

    with SessionFactory() as session:
        row = Subscribe(
            name="测试剧集-停滞",
            year="2024",
            type="电视剧",
            keyword="测试剧集",
            media_source="themoviedb",
            media_id="999001",
            season=1,
            total_episode=12,
            lack_episode=5,
            state="R",
            last_update=(datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"),
        )
        session.add(row)
        session.commit()
        return int(row.id)


def test_stalled_subscription_triggers_alert(plugin: Any) -> None:
    """30 天未更新的订阅必须触发停滞告警。

    这条用例专门覆盖一个曾经的逻辑缺陷：早期实现用 `last_update < window_start` 过滤，
    而默认窗口只有 24 小时，导致真正长期停滞的订阅恰好被排除在外——最该报警的反而不报。
    停滞判定必须与统计窗口解耦。
    """
    from app.db.models.subscribe import Subscribe
    from app.db.session import SessionFactory

    sub_id = _insert_stalled_subscription(days=30)
    try:
        _, default_config = plugin.get_form()
        plugin.init_plugin({**default_config, "enabled": True, "use_ai": False, "notify": False})
        report = plugin.inspect(notify=False)
        assert report is not None

        stalled = [a for a in report.alerts if a.kind.value == "subscribe_stalled"]
        assert stalled, f"30 天未更新的订阅没有触发停滞告警。采集到的停滞列表：{report.snapshot.subscribe_stalled}"
        assert stalled[0].level.value in ("warning", "critical")
        # 告警文本要能定位到具体剧集
        assert "测试剧集" in (stalled[0].title + stalled[0].detail)
    finally:
        with SessionFactory() as session:
            obj = session.get(Subscribe, sub_id)
            if obj is not None:
                session.delete(obj)
                session.commit()


def test_freshly_updated_subscription_not_stalled(plugin: Any) -> None:
    """刚更新过的订阅不能被判为停滞，否则告警会全是噪音。"""
    from app.db.models.subscribe import Subscribe
    from app.db.session import SessionFactory

    sub_id = _insert_stalled_subscription(days=0)
    try:
        _, default_config = plugin.get_form()
        plugin.init_plugin({**default_config, "enabled": True, "use_ai": False, "notify": False})
        report = plugin.inspect(notify=False)
        assert report is not None
        names = [s.get("name") for s in report.snapshot.subscribe_stalled]
        assert "测试剧集-停滞" not in names, "刚更新的订阅被误判为停滞"
    finally:
        with SessionFactory() as session:
            obj = session.get(Subscribe, sub_id)
            if obj is not None:
                session.delete(obj)
                session.commit()


def test_alert_has_dedupe_key(plugin: Any) -> None:
    """每条告警都要带 dedupe_key，宿主的通知冷却依赖它去重。"""
    from app.db.models.subscribe import Subscribe
    from app.db.session import SessionFactory

    sub_id = _insert_stalled_subscription(days=30)
    try:
        _, default_config = plugin.get_form()
        plugin.init_plugin({**default_config, "enabled": True, "use_ai": False, "notify": False})
        report = plugin.inspect(notify=False)
        assert report is not None and report.alerts
        for alert in report.alerts:
            assert alert.dedupe_key, f"告警缺少 dedupe_key：{alert.kind.value}"
            assert alert.title, "告警缺少标题"
    finally:
        with SessionFactory() as session:
            obj = session.get(Subscribe, sub_id)
            if obj is not None:
                session.delete(obj)
                session.commit()
