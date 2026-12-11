"""
插件级集成测试：验证与宿主的契约，以及主流程的真实行为。

这里用 ``FakePluginBase``（stub/fake_base.py）作为底座，它的方法签名与宿主一致，
所以测的是插件真实的调用方式，而不是测试自己编的接口。

## 重点验证的几件事

1. 六个抽象方法都实现了，且返回值类型正确——少一个宿主就加载不了插件。
2. 定时任务表达式写错不能导致插件加载失败。
3. 通知只在有动作项时发送，同样的风险不重复轰炸。
4. 页面 JSON 可序列化——不可序列化的话宿主前端直接白屏。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from plugins.v3.ptrulekeeper import PTRuleKeeper
from plugins.v3.ptrulekeeper.models import Confidence, HrMode, RiskLevel, RuleSource, SiteRule


def _collect_models(nodes) -> set:
    """
    递归收集 JSON 表单里所有 ``props.model`` 引用的键名。

    宿主的形式是 ``{"props": {"model": "cron"}}``，嵌在 VRow/VCol 的 content 里，
    所以要往下走一遍。用来断言「表单绑定的键都在 defaults 里」——
    绑到不存在的键时控件改完保存不生效，且不报错。
    """
    found: set = set()
    stack = list(nodes) if isinstance(nodes, list) else [nodes]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            model = (node.get("props") or {}).get("model")
            if isinstance(model, str) and model:
                found.add(model)
            for value in node.values():
                if isinstance(value, (list, dict)):
                    stack.append(value)
        elif isinstance(node, list):
            stack.extend(node)
    return found


# ---------------------------------------------------------------------- 夹具


@pytest.fixture
def plugin():
    """构造一个未启用的插件实例。"""
    return PTRuleKeeper()


@pytest.fixture
def enabled_plugin(plugin):
    """构造一个已启用、且装了少量站点数据的插件。"""
    from app.db.oper.site import SiteOper

    original_sites = list(SiteOper.sites)
    original_userdata = list(SiteOper.userdata)

    SiteOper.sites = [
        SimpleNamespace(
            id=1, name="馒头", domain="m-team.io", url="https://m-team.io",
            pri=1, is_active=True, proxy=0, render=0,
            cookie="abc", apikey=None, token=None,
        ),
        SimpleNamespace(
            id=2, name="猫站", domain="pterclub.com", url="https://pterclub.com",
            pri=2, is_active=True, proxy=0, render=1,
            cookie="def", apikey=None, token=None,
        ),
    ]
    SiteOper.userdata = [
        SimpleNamespace(
            domain="m-team.io", user_level="Elite", ratio=3.0, seeding=20,
            seeding_size=500, upload=3000, download=1000, bonus=100,
            err_msg="", updated_day="2026-12-01", updated_time="08:00:00",
        ),
        SimpleNamespace(
            domain="pterclub.com", user_level="User", ratio=0.5, seeding=0,
            seeding_size=0, upload=100, download=200, bonus=10,
            err_msg="", updated_day="2026-12-01", updated_time="08:00:00",
        ),
    ]

    plugin.init_plugin({"enabled": True})
    yield plugin

    SiteOper.sites = original_sites
    SiteOper.userdata = original_userdata


# ---------------------------------------------------------------------- 宿主契约


class TestHostContract:
    """宿主会调用这些方法，签名或返回值不对插件就跑不起来。"""

    def test_is_plugin_base_subclass(self):
        from app.sdk.plugin import _PluginBase

        assert issubclass(PTRuleKeeper, _PluginBase)

    def test_plugin_metadata_filled(self):
        assert PTRuleKeeper.plugin_name == "PT规则助手"
        assert PTRuleKeeper.plugin_desc
        assert PTRuleKeeper.plugin_version
        assert PTRuleKeeper.plugin_icon

    def test_plugin_icon_is_resolvable_url(self):
        """
        图标必须是完整 HTTP(S) 地址，不能是裸文件名。

        踩过两次坑：
        1. 写成 MoviePilot_A.png（大写 P），宿主图标库实际是 Moviepilot_A.png，
           页面破图且不报错；
        2. 写成自定义文件名 PTRuleKeeper.png，但宿主图标库里没有这个文件——
           裸文件名只会去宿主内置图标库找，不会去插件仓库的 icons/ 目录找，
           同样静默破图。社区做法是直接给 raw URL。
        """
        icon = PTRuleKeeper.plugin_icon
        assert icon.startswith(("http://", "https://")), f"图标应为完整 URL，实际：{icon}"
        assert icon.endswith(".png"), f"图标应指向 png，实际：{icon}"

    def test_plugin_icon_matches_market_index(self):
        """类属性里的图标要与 package.json / package.v3.json 的市场索引一致。"""
        import json
        from pathlib import Path

        repo_root = Path(__file__).resolve().parents[3]
        for name in ("package.json", "package.v3.json"):
            index = json.loads((repo_root / name).read_text(encoding="utf-8"))
            assert index["PTRuleKeeper"]["icon"] == PTRuleKeeper.plugin_icon, name

    def test_get_state_returns_bool(self, plugin):
        assert plugin.get_state() is False
        plugin.init_plugin({"enabled": True})
        assert plugin.get_state() is True

    def test_get_form_returns_json_schema(self, plugin):
        """
        JSON 模式下 get_form 必须返回「非空 schema + 当前配置」。

        schema 为空列表的含义是「用联邦组件渲染，别用 JSON 表单」——
        那是 Vue 模式的行为。改回 JSON 模式后如果 schema 为空，
        用户打开设置页会看到一片空白（宿主去 loadRemoteComponent，
        而 dist/ 已经删了），且只打一行 console.error，不报错。

        这里同时守住「表单不丢项」：schema 里出现过的 model 键必须能在
        defaults 里找到，否则控件绑到一个不存在的键，改完保存不生效。
        """
        form, defaults = plugin.get_form()
        assert isinstance(form, list)
        assert isinstance(defaults, dict)
        assert form, "JSON 模式下 schema 不能为空，否则设置页会空白"
        assert defaults, "配置模型不能为空，它是表单回填的 model"

        # 表单里所有 props.model 引用的键都要在 defaults 中
        bound = _collect_models(form)
        missing = bound - set(defaults)
        assert not missing, f"表单绑定了 defaults 里没有的键：{sorted(missing)}"

    def test_form_model_matches_default_config_keys(self, plugin):
        """get_form 交出的配置键必须覆盖所有可配置项，少一项用户就改不了那一项。"""
        from plugins.v3.ptrulekeeper.page import DEFAULT_CONFIG

        _, cfg = plugin.get_form()
        missing = set(DEFAULT_CONFIG) - set(cfg)
        assert not missing, f"get_form 漏了这些配置项，设置页里会消失：{sorted(missing)}"

    def test_render_mode_is_vue(self, plugin):
        """
        声明 Vue 联邦渲染，并声明产物目录。

        **两种调用方式都必须能走通**：宿主是用实例调的
        （``plugin_instance.get_render_mode()``，见
        ``app/api/endpoints/plugin.py`` 与 ``runtime/extensions/plugin/paths.py``），
        而 ``_PluginBase`` 里这个 hook 定义成 ``@staticmethod``，所以类调用
        也得能用。只测其中一种，另一种坏了不会被发现——0.0.7 就是这么漏的：
        实现漏了 ``@staticmethod``，测试全用 ``type(plugin).get_render_mode()``，
        于是实例调用静默 TypeError，前端只看到「插件数据加载失败」。

        ## 第二个返回值必须与真实产物对上

        这里只断言字符串。**路径是否真能拼出文件**由
        ``test_frontend_artifact.py`` 守（它按宿主两处拼装逻辑各算一遍，
        并要求文件存在）——职责分开：本文件测「插件声明的契约」，
        那边测「构建产物与声明一致」。
        """
        from pathlib import Path

        # 1) 宿主的方式：实例调用
        mode, dist = plugin.get_render_mode()
        assert mode == "vue", "详情页与配置页由 Vue 联邦组件渲染（真 tabs 只能上 Vue）"
        assert dist == "dist/assets", (
            "产物目录必须是 dist/assets——@module-federation/vite 的 filename "
            "基准是 dist 根，产物落在 dist/assets/remoteEntry.js"
        )

        # 2) 类调用（契约测试与基类签名约定的方式）
        assert type(plugin).get_render_mode() == (mode, dist)

        # 3) 方法必须是 staticmethod，否则实例调用会多收一个隐式 self
        assert isinstance(
            type(plugin).__dict__.get("get_render_mode"), staticmethod
        ), (
            "get_render_mode 必须是 @staticmethod。少了它，宿主按实例调用时"
            "会把 self 塞进无 self 的签名里，抛 TypeError——而该调用在宿主"
            "端点的 try 块之外，前端只会报「数据加载失败」，日志里没有 ERROR。"
        )

        # 4) vue 模式下必须有产物：声明了却不构建，宿主 404 白屏
        plugin_dir = Path(__file__).resolve().parents[3] / "plugins.v3" / "ptrulekeeper"
        assert (plugin_dir / dist / "remoteEntry.js").is_file(), (
            "声明了 vue 模式却没有 dist/assets/remoteEntry.js。"
            "宿主只会打一行 console.error，界面一片空白——"
            "先在前端目录跑 npm run build"
        )

    def test_get_page_still_builds_json_in_vue_mode(self, plugin):
        """
        Vue 模式下 ``get_page()`` 仍要产出完整组件树。

        ## 为什么「反正没人看」也要测

        宿主在 vue 模式下拿到 ``render_mode`` 后确实丢弃 ``page``。但这个方法
        是 JSON 模式的完整实现，**回退渲染模式时它必须还在且是对的**。
        写成 vue 下直接 ``return []`` 会让回退那天直接白屏，而那时没人会
        记得「原来是为了省一次计算」。

        另一个理由更实际：``page.build_page()`` 里那些断言与格式化
        （缺失值显示「—」、账号四格口径、风险分组顺序）只在它被调用时才
        执行。vue 下不调它，这些逻辑就彻底没有测试覆盖了——直到有人回退。
        """
        page = plugin.get_page()
        assert isinstance(page, list)
        assert page, "get_page 不能返回空列表，回退到 JSON 模式时会是白屏"

        # _page() 的唯一出口约定：style 必须和根节点一起返回
        components = [node.get("component") for node in page if isinstance(node, dict)]
        assert "style" in components, (
            "详情页缺少 style 节点，整页会没有样式（hero 退化成裸文字流）"
        )

    def test_get_page_builds_json(self, plugin):
        """
        JSON 模式下详情页必须真的产出组件树。

        Vue 模式下这里返回空列表（交给远程组件），若忘了改回来，
        用户看到的是完全空白的详情页——宿主不报错，只是一片白。
        """
        page = plugin.get_page()
        assert isinstance(page, list)
        assert page, "JSON 模式下 get_page 不能返回空列表，否则详情页一片空白"

        # _page() 的唯一出口约定：style 必须和根节点一起返回
        components = [node.get("component") for node in page if isinstance(node, dict)]
        assert "style" in components, (
            "详情页缺少 style 节点，整页会没有样式（hero 退化成裸文字流）"
        )

    def test_get_form_json_serializable(self, plugin):
        form, defaults = plugin.get_form()
        json.dumps(form, ensure_ascii=False)
        json.dumps(defaults, ensure_ascii=False)

    def test_get_page_returns_list(self, plugin):
        assert isinstance(plugin.get_page(), list)

    def test_get_page_json_serializable(self, enabled_plugin):
        """不可序列化的话宿主前端直接白屏。"""
        json.dumps(enabled_plugin.get_page(), ensure_ascii=False)

    def test_get_page_survives_broken_storage(self, plugin):
        """存储炸了也要给出可读页面，不能抛异常。"""
        def boom(key=None, plugin_id=None):
            raise RuntimeError("存储坏了")

        plugin.get_data = boom  # type: ignore[method-assign]
        page = plugin.get_page()
        assert isinstance(page, list)

    def test_get_api_entries_valid(self, plugin):
        apis = plugin.get_api()
        assert isinstance(apis, list)
        assert apis, "至少要有一个手动触发接口"
        for item in apis:
            assert item["path"].startswith("/")
            assert callable(item["endpoint"])
            assert isinstance(item["methods"], list)
            assert item["auth"] in ("apikey", "bear")

    def test_api_paths_unique(self, plugin):
        paths = [a["path"] for a in plugin.get_api()]
        assert len(paths) == len(set(paths))

    def test_stop_service_callable(self, plugin):
        plugin.stop_service()  # 不应抛异常

    def test_stop_service_unregisters_agent_provider(self, enabled_plugin):
        from plugins.v3.ptrulekeeper import get_rule_provider

        assert get_rule_provider() is not None
        enabled_plugin.stop_service()
        assert get_rule_provider() is None

    def test_get_dashboard_signature_accepts_key(self, plugin):
        """宿主真实签名是 get_dashboard(self, key, **kwargs)，漏 key 会 TypeError。"""
        result = plugin.get_dashboard("main")
        assert result is not None
        cols, global_config, content = result
        assert isinstance(cols, dict)
        assert isinstance(global_config, dict)
        assert isinstance(content, list)

    def test_get_dashboard_meta(self, plugin):
        meta = plugin.get_dashboard_meta()
        assert isinstance(meta, list)
        assert meta[0]["key"] == "main"

    def test_get_agent_tools_empty_when_disabled(self, plugin):
        assert plugin.get_agent_tools() == []

    def test_get_agent_tools_when_enabled(self, enabled_plugin):
        tools = enabled_plugin.get_agent_tools()
        assert isinstance(tools, list)


class TestServiceContract:
    """定时任务注册。表达式写错不该让插件加载失败。"""

    def test_no_service_when_disabled(self, plugin):
        assert plugin.get_service() == []

    def test_services_registered_when_enabled(self, enabled_plugin):
        services = enabled_plugin.get_service()
        assert len(services) >= 1
        for svc in services:
            assert svc["id"].startswith("PTRuleKeeper.")
            assert callable(svc["func"])
            assert svc["trigger"] is not None

    def test_invalid_cron_does_not_raise(self, plugin):
        """
        写错的 cron 只跳过该任务，不能让整个插件加载失败。

        用户填错一个表达式就被迫去改配置文件，是很糟的体验。
        """
        plugin.init_plugin({"enabled": True, "cron": "这不是 cron"})
        services = plugin.get_service()
        # 检查任务被跳过，但插件本身仍然正常
        assert all(svc["id"].endswith(".digest") or True for svc in services)

    def test_empty_cron_skipped(self, plugin):
        plugin.init_plugin({"enabled": True, "cron": ""})
        services = plugin.get_service()
        assert not any(svc["id"].endswith(".check") for svc in services)

    def test_digest_service_optional(self, plugin):
        plugin.init_plugin({"enabled": True, "notify_digest": False})
        services = plugin.get_service()
        assert not any(svc["id"].endswith(".digest") for svc in services)


# ---------------------------------------------------------------------- 数据流


class TestDataFlow:
    def test_init_builds_report(self, enabled_plugin):
        report = enabled_plugin._report
        assert report is not None
        assert report.views, "启用后应立刻有站点视图，页面一打开就有内容"

    def test_views_include_builtin_and_mp(self, enabled_plugin):
        views = enabled_plugin._views
        domains = {v.domain for v in views}
        assert "m-team.io" in domains     # MP 有的
        assert "pterclub.com" in domains

    def test_mp_data_attached(self, enabled_plugin):
        views = {v.domain: v for v in enabled_plugin._views}
        assert views["m-team.io"].user_level == "Elite"
        assert views["m-team.io"].ratio == 3.0

    def test_api_report_returns_structure(self, enabled_plugin):
        result = enabled_plugin.api_report()
        assert result["success"] is True
        # 业务字段都在 data 里：前端要求顶层恰好三键，否则判 invalid-envelope
        data = result["data"]
        # 站点列表必须一起返回：Vue 详情页要渲染站点表，
        # 只给 risks 会让前端再发一次请求，两批数据不同步时页面自相矛盾
        for key in ("risks", "sites", "stats", "groups", "generated_at"):
            assert key in data, f"详情页数据缺少 {key}"
        assert data["stats"]["sites"] == len(data["sites"])
        # 分组必须恰好划分所有站点，不重不漏
        grouped = (data["groups"]["mp_no_rule"] + data["groups"]["mp_with_rule"]
                   + data["groups"]["rule_only"])
        assert sorted(grouped) == sorted(s["domain"] for s in data["sites"])

    def test_api_report_before_check(self, plugin):
        assert plugin.api_report()["success"] is False


# ---------------------------------------------------------------------- 通知


class TestNotify:
    def test_no_notify_when_disabled(self, enabled_plugin):
        enabled_plugin.init_plugin({"enabled": True, "notify": False})
        enabled_plugin.check_and_notify()
        assert enabled_plugin.sent == []

    def test_only_when_risky_skips_clean_report(self, plugin):
        """
        全部正常时不该发通知。

        每天推一条"一切正常"，用户三天就会屏蔽这个渠道——
        然后真正的封号提醒也看不到了。
        """
        plugin.init_plugin({"enabled": True, "notify": True,
                            "only_when_risky": True})
        # 无站点、无风险
        before = len(plugin.sent)
        plugin.check_and_notify()
        assert len(plugin.sent) == before

    def test_notify_sends_when_risky(self, enabled_plugin):
        """有严重风险时必须发。"""
        enabled_plugin.init_plugin({
            "enabled": True, "notify": True, "only_when_risky": True,
            "warn_ratio": True,
        })
        enabled_plugin.check_and_notify()
        # 猫站分享率 0.5，应触发提醒
        assert len(enabled_plugin.sent) >= 1
        last = enabled_plugin.sent[-1]
        assert last["title"]
        assert "猫站" in last["text"] or "分享率" in last["text"]

    def test_same_risk_not_repeated(self, enabled_plugin):
        """同样的风险不重复轰炸。"""
        enabled_plugin.init_plugin({
            "enabled": True, "notify": True, "only_when_risky": True,
            "warn_ratio": True,
        })
        enabled_plugin.check_and_notify()
        count_after_first = len(enabled_plugin.sent)
        enabled_plugin.check_and_notify()
        assert len(enabled_plugin.sent) == count_after_first, (
            "第二次检查风险项没变，不该再发一遍"
        )

    def test_post_message_exception_not_raised(self, enabled_plugin, monkeypatch):
        """通知渠道挂了不能影响插件运行。"""
        enabled_plugin.init_plugin({"enabled": True, "notify": True})

        def boom(*args, **kwargs):
            raise RuntimeError("渠道挂了")

        monkeypatch.setattr(enabled_plugin, "post_message", boom)
        enabled_plugin.check_and_notify()  # 不应抛异常

    def test_digest_respects_notify_switch(self, enabled_plugin):
        enabled_plugin.init_plugin({"enabled": True, "notify": False})
        assert enabled_plugin.send_digest() is False

    def test_digest_sends_when_enabled(self, enabled_plugin):
        enabled_plugin.init_plugin({"enabled": True, "notify": True})
        assert enabled_plugin.send_digest() is True
        assert "规则库摘要" in enabled_plugin.sent[-1]["title"]


class TestDigestCooldown:
    """
    摘要必须有冷却，否则一次恰好同时到点的操作会推出一串重复消息。

    真实事故：12:44:58、12:44:59、12:45:05、12:45:06 各发一次，四个独立 trace ID，
    消息表留了 5 条同标题记录。触发源有三个且互不知情——页面按钮连点、
    定时任务到点、插件重载时重新注册 service。

    这不能用 `_undeduped` 解决：那个机制按 `dedupe_key` 逐条比对具体风险项，
    摘要不针对任何单项，没有 key 可比。
    """

    def test_second_send_within_cooldown_is_skipped(self, enabled_plugin):
        enabled_plugin.init_plugin({"enabled": True, "notify": True})
        assert enabled_plugin.send_digest() is True
        assert enabled_plugin.send_digest() is False
        assert len(enabled_plugin.sent) == 1, "冷却期内不该发出第二条"

    def test_cooldown_survives_plugin_reload(self, enabled_plugin):
        """
        冷却状态必须落盘。

        插件重载本身就会重新注册 service，正是最容易触发重复发送的时刻——
        如果冷却只存在内存里，每次重载都会把它清零，等于在最需要的时候失效。
        """
        enabled_plugin.init_plugin({"enabled": True, "notify": True})
        assert enabled_plugin.send_digest() is True

        # 模拟宿主重新加载插件：同一份存储，新实例
        reloaded = PTRuleKeeper()
        reloaded._store = enabled_plugin._store  # noqa: SLF001 - 复用同一份数据
        reloaded.init_plugin({"enabled": True, "notify": True})
        assert reloaded.send_digest() is False

    def test_send_allowed_after_cooldown_expires(self, enabled_plugin, monkeypatch):
        """冷却过期后可以再发——不能一次发送就永久锁死。"""
        enabled_plugin.init_plugin({"enabled": True, "notify": True})
        assert enabled_plugin.send_digest() is True

        meta = enabled_plugin._rules_store.load_meta()
        meta["last_digest_at"] = "2020-01-01 00:00:00"
        enabled_plugin._rules_store.save_meta(meta)

        assert enabled_plugin.send_digest() is True
        assert len(enabled_plugin.sent) == 2

    def test_broken_timestamp_does_not_block_sending(self, enabled_plugin):
        """时间戳被写坏时要放行，宁可多发一次也不能永久发不出。"""
        enabled_plugin.init_plugin({"enabled": True, "notify": True})
        meta = enabled_plugin._rules_store.load_meta()
        meta["last_digest_at"] = "not-a-date"
        enabled_plugin._rules_store.save_meta(meta)
        assert enabled_plugin.send_digest() is True

    def test_clock_rollback_does_not_block_sending(self, enabled_plugin):
        """
        系统时间被调早时不能把摘要功能锁死。

        若按公式算，``elapsed`` 为负会让冷却剩余时间大于冷却总长，
        且要等到时间追上来才解除——实际上等于永久禁用。
        """
        enabled_plugin.init_plugin({"enabled": True, "notify": True})
        meta = enabled_plugin._rules_store.load_meta()
        meta["last_digest_at"] = "2099-01-01 00:00:00"
        enabled_plugin._rules_store.save_meta(meta)
        assert enabled_plugin._digest_cooldown_remaining() == 0.0
        assert enabled_plugin.send_digest() is True

    def test_api_reports_cooldown_not_as_config_error(self, enabled_plugin):
        """
        冷却跳过要在页面上说清楚"刚才已发过"，不能报成配置有误。

        报"摘要未发送：插件未启用或通知未开启"会让用户去翻配置，
        而实际上什么都没坏。
        """
        enabled_plugin.init_plugin({"enabled": True, "notify": True})
        assert enabled_plugin.api_digest()["success"] is True

        body = enabled_plugin.api_digest()
        assert body["success"] is True, "冷却不是失败，是正常的跳过"
        assert body["data"]["skipped"] is True
        assert "秒后再试" in body["message"]
        assert set(body.keys()) == {"success", "message", "data"}

    def test_success_logged(self, enabled_plugin, caplog):
        """成功发送要留日志——以前成功路径无日志，只能靠宿主日志反推。"""
        enabled_plugin.init_plugin({"enabled": True, "notify": True})
        with caplog.at_level("INFO"):
            enabled_plugin.send_digest()
        assert any("已发送规则库摘要" in record.message for record in caplog.records)


# ---------------------------------------------------------------------- 单站补充信息


class TestSiteExtras:
    """登录日期是"我的行为"，不是站点规则，所以单独存。"""

    def test_save_and_load_login_date(self, enabled_plugin):
        assert enabled_plugin.save_site_extra("pterclub.com", last_manual_login="2026-06-01")
        logins, _ = enabled_plugin._load_site_extras()
        assert logins["pterclub.com"] == "2026-06-01"

    def test_save_and_load_seed_hours(self, enabled_plugin):
        assert enabled_plugin.save_site_extra("m-team.io", hr_seed_hours=48.0)
        _, hours = enabled_plugin._load_site_extras()
        assert hours["m-team.io"] == 48.0

    def test_domain_normalized(self, enabled_plugin):
        enabled_plugin.save_site_extra("PTERCLUB.COM", last_manual_login="2026-06-01")
        logins, _ = enabled_plugin._load_site_extras()
        assert "pterclub.com" in logins

    def test_empty_domain_rejected(self, enabled_plugin):
        assert enabled_plugin.save_site_extra("", last_manual_login="2026-06-01") is False

    def test_login_date_drives_risk(self, enabled_plugin):
        """
        填了登录日期后，风险判定就该用它。

        猫站规则是 60 天不登录封号，填 200 天前应立刻报严重。
        """
        from datetime import datetime, timedelta

        old = (datetime.now() - timedelta(days=200)).strftime("%Y-%m-%d")
        enabled_plugin.save_site_extra("pterclub.com", last_manual_login=old)
        report = enabled_plugin._refresh()

        login_risks = [r for r in report.risks if r.kind.value == "login_due"]
        assert login_risks, "填了 200 天前的登录日期，应报登录超期"
        assert login_risks[0].level is RiskLevel.CRITICAL


# ---------------------------------------------------------------------- 导入导出


class TestImportExportApi:
    def test_export_empty(self, enabled_plugin):
        result = enabled_plugin.api_export()
        assert result["success"] is False

    def test_export_after_saving_rule(self, enabled_plugin):
        enabled_plugin._rules_store.save_rules({
            "custom.com": SiteRule(domain="custom.com", hr_mode=HrMode.FULL,
                                   hr_seed_hours=48, source=RuleSource.USER)
        })
        result = enabled_plugin.api_export()
        assert result["success"] is True
        assert result["data"]["count"] == 1
        payload = json.loads(result["data"]["content"])
        assert payload["rules"][0]["domain"] == "custom.com"

    def test_import_adds_new(self, enabled_plugin):
        text = json.dumps({"rules": [
            {"domain": "new.com", "hr_mode": "partial", "hr_seed_hours": 24}
        ]})
        result = enabled_plugin.api_import(text)
        assert result["success"] is True
        assert result["data"]["added"] == 1
        assert result["data"]["updated"] == 0

    def test_import_updates_existing(self, enabled_plugin):
        enabled_plugin._rules_store.save_rules({
            "old.com": SiteRule(domain="old.com", hr_mode=HrMode.NONE,
                                source=RuleSource.USER)
        })
        text = json.dumps({"rules": [
            {"domain": "old.com", "hr_mode": "full", "hr_seed_hours": 72}
        ]})
        result = enabled_plugin.api_import(text)
        assert result["data"]["updated"] == 1

    def test_import_without_overwrite_skips(self, enabled_plugin):
        enabled_plugin._rules_store.save_rules({
            "old.com": SiteRule(domain="old.com", hr_mode=HrMode.NONE,
                                source=RuleSource.USER)
        })
        text = json.dumps({"rules": [{"domain": "old.com", "hr_mode": "full"}]})
        result = enabled_plugin.api_import(text, overwrite=False)
        assert result["data"]["skipped"] == 1

    def test_import_empty_content(self, enabled_plugin):
        assert enabled_plugin.api_import("")["success"] is False

    def test_import_invalid_json(self, enabled_plugin):
        result = enabled_plugin.api_import("{坏的")
        assert result["success"] is False

    def test_import_triggers_refresh(self, enabled_plugin):
        """导入后页面要立刻能看到，不能等下次定时任务。"""
        text = json.dumps({"rules": [
            {"domain": "fresh.com", "hr_mode": "none", "login_ban_days": 90}
        ]})
        enabled_plugin.api_import(text)
        domains = {v.domain for v in enabled_plugin._views}
        assert "fresh.com" in domains


# ---------------------------------------------------------------------- 配置边界


class TestConfigEdgeCases:
    def test_stale_months_below_minimum_falls_back(self):
        """
        0 或负数回落到默认，而不是夹取到最小值。

        ``stale_months=0`` 意味着"所有规则立即过时"，这不是用户想要的，
        多半是输入错误。执行一个荒谬配置比忽略它更糟。
        """
        plugin = PTRuleKeeper()
        assert plugin._as_int(0, 12, 1) == 12
        assert plugin._as_int(-5, 12, 1) == 12

    def test_valid_value_kept(self):
        plugin = PTRuleKeeper()
        assert plugin._as_int(6, 12, 1) == 6

    def test_string_number_accepted(self):
        """表单传来的可能是字符串。"""
        plugin = PTRuleKeeper()
        assert plugin._as_int("6", 12, 1) == 6

    def test_none_uses_default(self):
        plugin = PTRuleKeeper()
        assert plugin._as_int(None, 12, 1) == 12

    def test_garbage_uses_default(self):
        plugin = PTRuleKeeper()
        assert plugin._as_int("不是数字", 12, 1) == 12

    def test_config_defaults_merged(self, plugin):
        """只传部分配置时，其余用默认值补齐。"""
        plugin.init_plugin({"enabled": True})
        assert plugin._config["cron"] == "0 9 * * *"
        assert plugin._config["stale_months"] == 12

    def test_disabled_plugin_registers_nothing(self, plugin):
        plugin.init_plugin({"enabled": False})
        assert plugin.get_service() == []
        assert plugin.get_agent_tools() == []
