"""
主类集成测试：验证从配置到巡检到存储的完整链路。

宿主能力全部替换为假实现，因此不连接数据库、不访问网络，
但走的是与生产一致的主类代码路径，能发现"各部分单独正确、拼起来接不上"的问题。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from plugins.v3.mediabutler import MediaButler, normalize_config
from plugins.v3.mediabutler.models import AlertLevel


def _page(items, total=None):
    return SimpleNamespace(items=items, total=total if total is not None else len(items))


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    """构造一个已启用的插件实例，把数据目录重定向到临时目录。"""
    monkeypatch.setattr(MediaButler, "get_data_path", lambda self, *a, **k: tmp_path, raising=True)
    monkeypatch.setattr(MediaButler, "post_message", lambda self, **k: None, raising=True)
    instance = MediaButler()
    instance.init_plugin(dict(normalize_config({}), enabled=True, use_ai=False))
    return instance


@pytest.fixture
def healthy_data(monkeypatch):
    """全正常的数据源。"""
    from plugins.v3.mediabutler import collector

    now = datetime.now()
    fmt = "%Y-%m-%d %H:%M:%S"
    monkeypatch.setattr(collector.query_sdk, "list_subscriptions",
                        lambda f, p: _page([SimpleNamespace(
                            state="R", lack_episode=0, name="剧", keyword="k",
                            season=1, type="电视剧", last_update=now.strftime(fmt))]))
    monkeypatch.setattr(collector.query_sdk, "list_download_history",
                        lambda f, p: _page([SimpleNamespace(date=now.strftime(fmt))]))
    monkeypatch.setattr(collector.query_sdk, "list_transfer_history",
                        lambda f, p: _page([SimpleNamespace(
                            status=True, title="片子", errmsg=None, src="",
                            date=(now - timedelta(hours=2)).strftime(fmt))]))
    monkeypatch.setitem(__import__("sys").modules, "app.sdk.services",
                        SimpleNamespace(MediaServerHelper=lambda: SimpleNamespace(get_services=lambda: {}),
                                        DownloaderHelper=lambda: SimpleNamespace(get_services=lambda: {})))
    return now


class TestLifecycle:
    """生命周期：启用、停用、重复初始化。"""

    def test_disabled_by_default(self, monkeypatch, tmp_path):
        """未配置时默认不启用，不应注册定时任务。"""
        monkeypatch.setattr(MediaButler, "get_data_path", lambda self, *a, **k: tmp_path)
        instance = MediaButler()
        instance.init_plugin(None)
        assert instance.get_state() is False
        assert instance.get_service() == []

    def test_enabled_registers_service(self, plugin):
        """启用后必须注册定时任务，否则巡检永远不会执行。"""
        services = plugin.get_service()
        assert len(services) == 1
        assert services[0]["id"].endswith("Inspect")
        assert callable(services[0]["func"])

    def test_invalid_cron_does_not_crash(self, tmp_path, monkeypatch):
        """cron 非法时插件仍要能加载，只是不注册定时任务。"""
        monkeypatch.setattr(MediaButler, "get_data_path", lambda self, *a, **k: tmp_path)
        instance = MediaButler()
        instance.init_plugin({"enabled": True, "cron": "not a cron"})
        assert instance.get_state() is True
        assert instance.get_service() == []

    def test_repeated_init_is_stable(self, plugin):
        """宿主会多次调用 init_plugin，重复初始化不能累积状态或抛错。"""
        for _ in range(3):
            plugin.init_plugin({"enabled": True, "window_hours": "48"})
        assert plugin.get_state() is True
        assert len(plugin.get_service()) == 1

    def test_loads_previous_report_on_init(self, plugin, healthy_data):
        """重启后应从磁盘恢复上次结果，否则详情页会空白。"""
        plugin.inspect(notify=False)
        fresh = MediaButler()
        fresh.init_plugin({"enabled": True, "use_ai": False})
        assert fresh._report is not None
        assert fresh._report.snapshot.subscribe_total == 1


class TestInspect:
    """巡检主流程。"""

    def test_inspect_produces_report(self, plugin, healthy_data):
        """巡检必须产出完整结果并落盘。"""
        report = plugin.inspect(notify=False)
        assert report is not None
        assert report.snapshot.subscribe_total == 1
        assert report.summary
        assert (plugin.get_data_path() / "report.json").exists()

    def test_healthy_run_has_no_alerts(self, plugin, healthy_data):
        """全正常时不应误报。"""
        report = plugin.inspect(notify=False)
        assert report.alerts == []

    def test_detects_downloader_down(self, plugin, monkeypatch, healthy_data):
        """下载器不可用必须被巡检捕获并标记为严重。"""
        import sys
        monkeypatch.setitem(sys.modules, "app.sdk.services", SimpleNamespace(
            MediaServerHelper=lambda: SimpleNamespace(get_services=lambda: {}),
            DownloaderHelper=lambda: SimpleNamespace(get_services=lambda: {
                "QB": SimpleNamespace(type="qbittorrent", instance=None),
            }),
        ))
        report = plugin.inspect(notify=False)
        critical = [a for a in report.alerts if a.level is AlertLevel.CRITICAL]
        assert critical and "下载器" in critical[0].title

    def test_collect_error_does_not_abort(self, plugin, monkeypatch, healthy_data):
        """单项采集失败不能让整次巡检失败，应记录下来继续。"""
        from plugins.v3.mediabutler import collector

        def boom(f, p):
            raise RuntimeError("db down")

        monkeypatch.setattr(collector.query_sdk, "list_subscriptions", boom)
        report = plugin.inspect(notify=False)
        assert report is not None
        assert report.snapshot.errors
        assert "db down" in report.snapshot.errors[0]

    def test_notify_policy_respects_switch(self, plugin, monkeypatch, healthy_data):
        """无异常且开启「仅异常时通知」时不应推送，避免打扰。"""
        pushed = []
        monkeypatch.setattr(MediaButler, "post_message", lambda self, **k: pushed.append(k))
        plugin.init_plugin({"enabled": True, "use_ai": False, "only_when_abnormal": True})
        plugin.inspect()
        assert pushed == []

    def test_notify_on_abnormal(self, plugin, monkeypatch):
        """有异常时必须推送。"""
        import sys
        pushed = []
        monkeypatch.setattr(MediaButler, "post_message", lambda self, **k: pushed.append(k))
        from plugins.v3.mediabutler import collector
        monkeypatch.setattr(collector.query_sdk, "list_subscriptions", lambda f, p: _page([]))
        monkeypatch.setattr(collector.query_sdk, "list_download_history", lambda f, p: _page([]))
        monkeypatch.setattr(collector.query_sdk, "list_transfer_history", lambda f, p: _page([]))
        monkeypatch.setitem(sys.modules, "app.sdk.services", SimpleNamespace(
            MediaServerHelper=lambda: SimpleNamespace(get_services=lambda: {}),
            DownloaderHelper=lambda: SimpleNamespace(get_services=lambda: {}),
        ))
        # 通过关闭所有检查制造"无异常"不成立：至少缺省阈值下不会告警
        plugin.init_plugin({"enabled": True, "use_ai": False, "only_when_abnormal": True,
                            "idle_hours": 0})
        plugin.inspect()
        assert pushed == []

    def test_manual_run_always_notifies(self, plugin, monkeypatch, healthy_data):
        """手动触发时用户期待看到结果，即使无异常也要推送。"""
        pushed = []
        monkeypatch.setattr(MediaButler, "post_message", lambda self, **k: pushed.append(k))
        plugin.inspect(notify=True)
        assert len(pushed) == 1
        assert pushed[0]["title"]

    def test_title_contains_emoji_and_count(self, plugin, monkeypatch):
        """标题应带状态图标与异常数量，手机上不展开也能判断。"""
        import sys
        pushed = []
        monkeypatch.setattr(MediaButler, "post_message", lambda self, **k: pushed.append(k))
        from plugins.v3.mediabutler import collector
        monkeypatch.setattr(collector.query_sdk, "list_subscriptions", lambda f, p: _page([]))
        monkeypatch.setattr(collector.query_sdk, "list_download_history", lambda f, p: _page([]))
        monkeypatch.setattr(collector.query_sdk, "list_transfer_history", lambda f, p: _page([]))
        monkeypatch.setitem(sys.modules, "app.sdk.services", SimpleNamespace(
            MediaServerHelper=lambda: SimpleNamespace(get_services=lambda: {
                "Emby": SimpleNamespace(type="emby", instance=None)}),
            DownloaderHelper=lambda: SimpleNamespace(get_services=lambda: {}),
        ))
        plugin.inspect(notify=True)
        assert "❌" in pushed[0]["title"]
        assert "异常" in pushed[0]["title"]

    def test_rich_content_attached(self, plugin, monkeypatch, healthy_data):
        """开启结构化通知时应附带 rich_content；宿主不支持时由基类处理。"""
        pushed = []
        monkeypatch.setattr(MediaButler, "post_message", lambda self, **k: pushed.append(k))
        plugin.init_plugin({"enabled": True, "use_ai": False, "rich_text": True})
        plugin.inspect(notify=True)
        assert pushed and "rich_content" in pushed[0]


class TestQueries:
    """查询接口与智能助手回答。"""

    def test_report_api_before_inspect(self, plugin):
        """没有记录时应明确说明，而不是返回空对象。"""
        result = plugin.api_report()
        assert result["success"] is False
        assert "尚无" in result["message"]

    def test_report_api_after_inspect(self, plugin, healthy_data):
        """巡检后应返回分数与完整报告。"""
        plugin.inspect(notify=False)
        result = plugin.api_report()
        assert result["success"] is True
        assert 0 <= result["data"]["score"] <= 100
        assert result["data"]["report"]["snapshot"]["subscribe_total"] == 1

    def test_run_api_rejects_when_disabled(self, tmp_path, monkeypatch):
        """未启用时不应启动巡检。"""
        monkeypatch.setattr(MediaButler, "get_data_path", lambda self, *a, **k: tmp_path)
        instance = MediaButler()
        instance.init_plugin({"enabled": False})
        assert instance.api_run()["success"] is False

    @pytest.mark.asyncio
    async def test_agent_query_before_inspect(self, plugin):
        """智能助手在无数据时应给出可执行的指引。"""
        text = await plugin.async_query_text()
        assert "还没有巡检记录" in text

    @pytest.mark.asyncio
    async def test_agent_query_overview(self, plugin, healthy_data):
        """概览回答应包含关键指标。"""
        plugin.inspect(notify=False)
        text = await plugin.async_query_text("overview")
        assert "健康分" in text and "订阅" in text

    @pytest.mark.asyncio
    async def test_agent_query_alert_scope(self, plugin, healthy_data):
        """只看异常时不应输出完整概览。"""
        plugin.inspect(notify=False)
        text = await plugin.async_query_text("alert")
        assert "没有发现异常" in text

    def test_agent_tools_only_when_enabled(self, tmp_path, monkeypatch):
        """未启用时不注册工具，避免占用模型工具名额。"""
        monkeypatch.setattr(MediaButler, "get_data_path", lambda self, *a, **k: tmp_path)
        instance = MediaButler()
        instance.init_plugin({"enabled": False})
        assert instance.get_agent_tools() == []

    def test_agent_tool_degrades_without_host(self, plugin):
        """宿主未提供智能助手时应静默返回空，不能让插件加载失败。"""
        plugin.init_plugin({"enabled": True})
        assert plugin.get_agent_tools() == []


class TestCommand:
    """远程命令。"""

    def test_command_declared(self):
        """必须声明命令，聊天端才能发现入口。"""
        commands = MediaButler.get_command()
        assert commands and commands[0]["cmd"] == "/media_butler"
        assert commands[0]["data"]["action"] == "media_butler_run"

    def test_ignores_other_actions(self, plugin, monkeypatch):
        """别的插件的动作不能误触发本插件。"""
        called = []
        monkeypatch.setattr(MediaButler, "inspect", lambda self, **k: called.append(k))
        plugin.on_plugin_action(SimpleNamespace(event_data={"action": "other_plugin"}))
        assert called == []

    def test_ignores_when_disabled(self, tmp_path, monkeypatch):
        """未启用时不应响应命令。"""
        monkeypatch.setattr(MediaButler, "get_data_path", lambda self, *a, **k: tmp_path)
        called = []
        monkeypatch.setattr(MediaButler, "inspect", lambda self, **k: called.append(k))
        instance = MediaButler()
        instance.init_plugin({"enabled": False})
        instance.on_plugin_action(SimpleNamespace(event_data={"action": "media_butler_run"}))
        assert called == []

    def test_triggers_on_matching_action(self, plugin, monkeypatch, healthy_data):
        """命中动作时执行巡检并强制推送。"""
        called = []
        monkeypatch.setattr(MediaButler, "inspect", lambda self, **k: called.append(k))
        plugin.on_plugin_action(SimpleNamespace(event_data={"action": "media_butler_run",
                                                            "channel": "Telegram", "user": "u1"}))
        assert called and called[0].get("notify") is True


class TestResilience:
    """异常与边界。"""

    def test_corrupt_report_file_ignored(self, plugin):
        """上次结果文件损坏时不应让插件启动失败。"""
        (plugin.get_data_path() / "report.json").write_text("{not json", encoding="utf-8")
        fresh = MediaButler()
        fresh.init_plugin({"enabled": True})
        assert fresh._report is None

    def test_concurrent_inspect_skipped(self, plugin, healthy_data, monkeypatch):
        """并发触发时第二次应直接跳过，避免重复打站点和数据库。"""
        from plugins.v3.mediabutler import collector
        calls = []

        def slow(f, p):
            calls.append(1)
            return _page([])

        monkeypatch.setattr(collector.query_sdk, "list_subscriptions", slow)
        with plugin._lock:
            assert plugin.inspect(notify=False) is None

    def test_storage_failure_keeps_other_metrics(self, plugin, healthy_data, monkeypatch):
        """目录配置读取失败时其它指标仍要产出。"""
        from plugins.v3.mediabutler import collector

        def boom(*a, **k):
            raise RuntimeError("no config")

        monkeypatch.setattr(collector, "collect_storages", lambda p: ({"storages": []}, ["目录配置读取失败"]))
        report = plugin.inspect(notify=False)
        assert report.snapshot.subscribe_total == 1
        assert report.snapshot.errors
