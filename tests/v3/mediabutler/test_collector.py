"""
采集层单元测试：验证时间解析、分页容错与各指标的计算口径。

宿主的查询 SDK 在此处被替换为假实现，因此测试不连接真实数据库，
但走的是与生产完全相同的计算代码。
"""

from __future__ import annotations

import sys
import types
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from plugins.v3.mediabutler import collector


# ----------------------------------------------------------------------
# 时间解析
# ----------------------------------------------------------------------

class TestParseDt:
    """宿主时间字段的多种写法都要能解析。"""

    @pytest.mark.parametrize("value,expected", [
        ("2026-12-08 09:30:00", datetime(2026, 12, 8, 9, 30)),
        ("2026-12-08 09:30", datetime(2026, 12, 8, 9, 30)),
        ("2026-12-08", datetime(2026, 12, 8)),
        ("2026-12-08T09:30:00", datetime(2026, 12, 8, 9, 30)),
    ])
    def test_common_formats(self, value, expected):
        """常见的本地时间字符串必须解析成功。"""
        assert collector._parse_dt(value) == expected

    def test_timezone_aware_normalized_to_local(self):
        """
        带时区（Z 或偏移）的值必须换算成本地 naive 时间。

        否则与 datetime.now() 比较会抛 TypeError，直接打断整次巡检。
        """
        utc = collector._parse_dt("2026-12-08T01:30:00Z")
        assert utc is not None and utc.tzinfo is None
        # 换算后应与本地时间对同一时刻的描述一致
        expected = datetime(2026, 12, 8, 1, 30, tzinfo=__import__("datetime").timezone.utc).astimezone()
        assert utc == expected.replace(tzinfo=None)

    def test_aware_and_naive_are_comparable(self):
        """解析结果必须能与现在的时间直接相减，这是所有滞留判定前提。"""
        parsed = collector._parse_dt("2026-12-08T01:30:00Z")
        assert isinstance((datetime.now() - parsed).total_seconds(), float)

    def test_datetime_passthrough(self):
        """已经是 datetime 时原样返回。"""
        moment = datetime(2026, 1, 2, 3, 4)
        assert collector._parse_dt(moment) is moment

    @pytest.mark.parametrize("value", [None, "", "not-a-date", object()])
    def test_invalid_returns_none(self, value):
        """无法解析时返回 None，由调用方按未知处理，不能抛异常。"""
        assert collector._parse_dt(value) is None

    def test_timestamp_input(self):
        """数字视为时间戳。"""
        moment = datetime(2026, 5, 1, 12, 0)
        assert collector._parse_dt(moment.timestamp()) == moment


class TestDirPaths:
    """目录路径字段的兼容处理。"""

    def test_string(self):
        assert collector._dir_paths("/media/movies") == ["/media/movies"]

    def test_list(self):
        assert collector._dir_paths(["/a", "/b"]) == ["/a", "/b"]

    def test_list_skips_empty(self):
        """列表里的空值要剔除，否则会被当成当前目录统计。"""
        assert collector._dir_paths(["/a", "", None]) == ["/a"]

    @pytest.mark.parametrize("value", [None, "", [], ()])
    def test_empty(self, value):
        assert collector._dir_paths(value) == []


# ----------------------------------------------------------------------
# 分页
# ----------------------------------------------------------------------

def _page(items, total):
    """构造一个与宿主 QueryPage 同形的返回值。"""
    return SimpleNamespace(items=items, total=total, page=1, count=len(items))


class TestPaged:
    """分页读取的边界处理。"""

    def test_page_size_within_host_limit(self):
        """分页大小必须不超过宿主 QueryPageRequest 的上限。

        宿主 app/schemas/query.py 里 count 字段声明为 le=MAX_QUERY_PAGE_SIZE(200)。
        曾经这里写成 500，结果每一次查询都在 pydantic 校验阶段失败，插件把错误记进
        snapshot.errors 后继续跑，表面"巡检成功"但一条数据都没采集到——线上极难发现。
        """
        assert collector.PAGE_SIZE <= 200, (
            f"PAGE_SIZE={collector.PAGE_SIZE} 超过宿主上限 200，"
            "所有查询都会 pydantic 校验失败"
        )
        assert collector.PAGE_SIZE >= 1

    def test_single_page(self, monkeypatch):
        """总数不超过一页时只请求一次。"""
        calls = []

        def fetch(filters, page):
            calls.append(page)
            return _page([1, 2, 3], 3)

        items, error = collector._paged(fetch, None)
        assert items == [1, 2, 3]
        assert error is None
        assert len(calls) == 1

    def test_multiple_pages(self):
        """跨页时持续翻页直到取完。"""
        def fetch(filters, page):
            start = (page["page"] - 1) * collector.PAGE_SIZE
            remain = max(0, 1200 - start)
            count = min(collector.PAGE_SIZE, remain)
            return _page([start + i for i in range(count)], 1200)

        items, error = collector._paged(fetch, None)
        assert len(items) == 1200
        assert error is None

    def test_stops_at_max_pages(self):
        """异常数据（总数虚高）时必须在页数上限处停止，不能死循环。"""
        def fetch(filters, page):
            return _page([1] * collector.PAGE_SIZE, 10 ** 9)

        items, error = collector._paged(fetch, None)
        assert len(items) == collector.PAGE_SIZE * collector.MAX_PAGES
        assert error is None

    def test_stops_on_empty_batch(self):
        """返回空列表即视为到底，即使总数还没到。"""
        def fetch(filters, page):
            return _page([], 100)

        items, error = collector._paged(fetch, None)
        assert items == []
        assert error is None

    def test_error_preserves_partial(self):
        """中途报错时保留已读取的数据并回报错误，不能整体丢弃。"""
        def fetch(filters, page):
            if page["page"] == 1:
                return _page([1, 2], 10)
            raise RuntimeError("数据库连接中断")

        items, error = collector._paged(fetch, None)
        assert items == [1, 2]
        assert "数据库连接中断" in error


# ----------------------------------------------------------------------
# 指标计算
# ----------------------------------------------------------------------

def _sub(**kwargs):
    """构造一条订阅记录。"""
    base = dict(state="R", lack_episode=0, last_update=None, date=None,
                name="某剧", keyword="kb", season=None, type="电视剧")
    base.update(kwargs)
    return SimpleNamespace(**base)


class TestCollectSubscriptions:
    """订阅指标口径。"""

    def test_counts_and_missing(self, monkeypatch):
        """总数、进行中、缺集数都要正确统计。"""
        items = [
            _sub(name="A", state="R", lack_episode=2),
            _sub(name="B", state="P", lack_episode=0),
            _sub(name="C", state="", lack_episode=5),   # 已完成但缺集
        ]
        monkeypatch.setattr(collector.query_sdk, "list_subscriptions",
                            lambda f, p: _page(items, len(items)))
        data, errors = collector.collect_subscriptions(datetime.now() - timedelta(days=7))
        assert data["subscribe_total"] == 3
        assert data["subscribe_active"] == 2      # R 与 P 都算进行中
        assert data["subscribe_missing"] == 2     # A 和 C 有缺集
        assert data["missing_episodes"] == 7
        assert errors == []

    def test_stalled_only_counts_active(self, monkeypatch):
        """已完成的订阅即使很久没更新也不该算停滞。"""
        old = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
        items = [
            _sub(name="活跃", state="R", last_update=old),
            _sub(name="已完成", state="", last_update=old),
        ]
        monkeypatch.setattr(collector.query_sdk, "list_subscriptions",
                            lambda f, p: _page(items, len(items)))
        data, _ = collector.collect_subscriptions(datetime.now() - timedelta(days=7))
        names = [s["name"] for s in data["subscribe_stalled"]]
        assert names == ["活跃"]

    def test_stalled_sorted_by_days(self, monkeypatch):
        """停滞最久的排前面，通知里先看到最严重的。"""
        fmt = "%Y-%m-%d %H:%M:%S"
        items = [
            _sub(name="三天", state="R", last_update=(datetime.now() - timedelta(days=3)).strftime(fmt)),
            _sub(name="二十天", state="R", last_update=(datetime.now() - timedelta(days=20)).strftime(fmt)),
            _sub(name="十天", state="R", last_update=(datetime.now() - timedelta(days=10)).strftime(fmt)),
        ]
        monkeypatch.setattr(collector.query_sdk, "list_subscriptions",
                            lambda f, p: _page(items, len(items)))
        data, _ = collector.collect_subscriptions(datetime.now() - timedelta(days=1))
        assert [s["name"] for s in data["subscribe_stalled"]] == ["二十天", "十天", "三天"]

    def test_season_appended_to_name(self, monkeypatch):
        """剧集带季号时标题要能区分是哪一季。"""
        fmt = "%Y-%m-%d %H:%M:%S"
        items = [_sub(name="某剧", state="R", season=2, type="电视剧",
                      last_update=(datetime.now() - timedelta(days=9)).strftime(fmt))]
        monkeypatch.setattr(collector.query_sdk, "list_subscriptions",
                            lambda f, p: _page(items, len(items)))
        data, _ = collector.collect_subscriptions(datetime.now() - timedelta(days=1))
        assert "第2季" in data["subscribe_stalled"][0]["name"]

    def test_error_recorded(self, monkeypatch):
        """查询失败要记入错误，不能静默当成空库存。"""
        def boom(f, p):
            raise RuntimeError("boom")

        monkeypatch.setattr(collector.query_sdk, "list_subscriptions", boom)
        data, errors = collector.collect_subscriptions(datetime.now())
        assert data["subscribe_total"] == 0
        assert errors and "boom" in errors[0]


class TestCollectTransfers:
    """整理指标口径。"""

    def test_success_rate_and_failures(self, monkeypatch):
        """成功率只按窗口内记录计算，失败要带原因。"""
        now = datetime.now()
        fmt = "%Y-%m-%d %H:%M:%S"
        items = [
            SimpleNamespace(status=True, title="A", errmsg=None, src="/a", date=now.strftime(fmt)),
            SimpleNamespace(status=True, title="B", errmsg=None, src="/b", date=now.strftime(fmt)),
            SimpleNamespace(status=False, title="C", errmsg="权限不足", src="/c", date=now.strftime(fmt)),
        ]
        monkeypatch.setattr(collector.query_sdk, "list_transfer_history",
                            lambda f, p: _page(items, len(items)))
        data, errors = collector.collect_transfers(now - timedelta(hours=1))
        assert data["transfer_recent"] == 3
        assert data["transfer_success_rate"] == pytest.approx(66.7)
        assert len(data["transfer_failed"]) == 1
        assert data["transfer_failed"][0]["error"] == "权限不足"
        assert errors == []

    def test_out_of_window_excluded(self, monkeypatch):
        """窗口外的记录不计入成功率，避免旧数据拉低当前判断。"""
        old = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S")
        items = [SimpleNamespace(status=False, title="旧", errmsg="x", src="", date=old)]
        monkeypatch.setattr(collector.query_sdk, "list_transfer_history",
                            lambda f, p: _page(items, len(items)))
        data, _ = collector.collect_transfers(datetime.now() - timedelta(hours=24))
        assert data["transfer_recent"] == 0
        assert data["transfer_failed"] == []
        assert data["transfer_success_rate"] is None

    def test_idle_hours_from_latest_success(self, monkeypatch):
        """入库停滞时长按最近一次成功整理计算，失败记录不算。"""
        now = datetime.now()
        fmt = "%Y-%m-%d %H:%M:%S"
        items = [
            SimpleNamespace(status=True, title="旧", errmsg=None, src="",
                            date=(now - timedelta(hours=10)).strftime(fmt)),
            SimpleNamespace(status=True, title="新", errmsg=None, src="",
                            date=(now - timedelta(hours=5)).strftime(fmt)),
            SimpleNamespace(status=False, title="失败", errmsg="e", src="",
                            date=(now - timedelta(hours=1)).strftime(fmt)),
        ]
        monkeypatch.setattr(collector.query_sdk, "list_transfer_history",
                            lambda f, p: _page(items, len(items)))
        data, _ = collector.collect_transfers(now - timedelta(hours=24))
        assert data["idle_hours"] == pytest.approx(5.0, abs=0.2)

    def test_no_success_ever(self, monkeypatch):
        """从未成功整理时 idle_hours 为 None，不能伪装成 0 小时。"""
        items = [SimpleNamespace(status=False, title="C", errmsg="e", src="", date="2026-01-01 00:00:00")]
        monkeypatch.setattr(collector.query_sdk, "list_transfer_history",
                            lambda f, p: _page(items, len(items)))
        data, _ = collector.collect_transfers(datetime.now())
        assert data["latest_transfer_at"] is None
        assert data["idle_hours"] is None

    def test_error_message_truncated(self, monkeypatch):
        """超长错误信息要截断，否则通知会被刷屏。"""
        now = datetime.now()
        items = [SimpleNamespace(status=False, title="C", errmsg="x" * 1000, src="",
                                 date=now.strftime("%Y-%m-%d %H:%M:%S"))]
        monkeypatch.setattr(collector.query_sdk, "list_transfer_history",
                            lambda f, p: _page(items, len(items)))
        data, _ = collector.collect_transfers(now - timedelta(hours=1))
        assert len(data["transfer_failed"][0]["error"]) <= 200


class TestProbe:
    """服务连通性探测。"""

    def test_missing_instance(self):
        """实例未创建视为不可用。"""
        ok, detail = collector._probe(None, "downloader")
        assert not ok and detail

    def test_inactive_instance(self):
        """已断开的连接直接判为不可用，不再发请求。"""
        instance = SimpleNamespace(is_inactive=lambda: True)
        ok, detail = collector._probe(instance, "downloader")
        assert not ok
        assert "断开" in detail

    def test_downloader_ok(self):
        """能读到任务列表即视为可用。"""
        instance = SimpleNamespace(is_inactive=lambda: False, transfer_info=lambda: [{"hash": "x"}])
        ok, detail = collector._probe(instance, "downloader")
        assert ok and detail == ""

    def test_downloader_empty_task_list(self):
        """任务列表为空不等于断开，但读不到应报不可用。"""
        instance = SimpleNamespace(is_inactive=lambda: False, transfer_info=lambda: None)
        ok, _ = collector._probe(instance, "downloader")
        assert not ok

    def test_exception_captured(self):
        """探测抛异常时返回失败而不是向上传播，避免一个服务拖垮整次巡检。"""
        def boom():
            raise ConnectionError("refused")

        instance = SimpleNamespace(is_inactive=lambda: False, transfer_info=boom)
        ok, detail = collector._probe(instance, "downloader")
        assert not ok
        assert "refused" in detail

    def test_mediaserver_ok(self):
        """媒体服务器以能否取到用户为准。"""
        instance = SimpleNamespace(is_inactive=lambda: False, get_user=lambda: {"id": "1"})
        ok, _ = collector._probe(instance, "mediaserver")
        assert ok


class TestCollectServices:
    """服务列表采集。"""

    def test_helper_failure_degrades(self, monkeypatch):
        """Helper 初始化失败时整体降级并记错误，不能让巡检崩掉。"""
        broken = SimpleNamespace(MediaServerHelper=lambda: (_ for _ in ()).throw(RuntimeError("no module")))
        monkeypatch.setitem(sys.modules, "app.sdk.services", broken)
        data, errors = collector.collect_services()
        assert data["mediaservers"] == []
        assert errors

    def test_services_listed(self, monkeypatch):
        """正常时应逐个列出服务与连通状态。"""
        class FakeHelper:
            def get_services(self):
                return {
                    "QB": SimpleNamespace(type="qbittorrent", instance=SimpleNamespace(
                        is_inactive=lambda: False, transfer_info=lambda: [{"a": 1}])),
                }

        fake = types.ModuleType("app.sdk.services")
        fake.DownloaderHelper = FakeHelper
        fake.MediaServerHelper = FakeHelper
        monkeypatch.setitem(sys.modules, "app.sdk.services", fake)
        data, errors = collector.collect_services()
        assert [d["name"] for d in data["downloaders"]] == ["QB"]
        assert data["downloaders"][0]["ok"] is True
        assert errors == []
