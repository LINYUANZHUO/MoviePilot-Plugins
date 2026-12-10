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


FMT = "%Y-%m-%d %H:%M:%S"


def _rec(when, **kwargs):
    """
    构造一条历史记录。

    时间字段必须叫 ``date``：宿主三个快照（订阅/下载/整理）的时间字段都是这个名字
    （``app/schemas/query.py``）。写成别的名字会让 ``_parse_dt`` 恒返回 None，
    提前停止于是在第一页就误判为「已越过窗口」，采集结果静默变成 0——
    而所有不校验计数的测试都会照常通过。
    """
    base = {"date": None, "status": False, "errmsg": None, "title": "某条", "src": "", "path": ""}
    if when is not None:
        base["date"] = when.strftime(FMT) if isinstance(when, datetime) else when
    base.update(kwargs)
    return SimpleNamespace(**base)


def _many(count, when, **kwargs):
    """构造一整页记录，用来模拟宿主每页 200 条的返回规模。"""
    return [_rec(when, **kwargs) for _ in range(count)]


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


class TestPageEndsBefore:
    """单页窗口判定：决定能否提前停止翻页的原子判据。"""

    def test_all_older_than_window(self):
        """整页都早于窗口 → 可以停。"""
        window = datetime(2026, 12, 1)
        batch = [_rec(datetime(2026, 11, 30, 12)), _rec(datetime(2026, 11, 29))]
        assert collector._page_ends_before(batch, window) is True

    def test_one_inside_window_keeps_going(self):
        """
        页内有记录不早于窗口时，不能停。

        真实排序是 date DESC，所以窗口内的记录在页内**靠前**。这个用例只是
        把「逐条检查」的语义钉住，不涉及空日期。
        """
        window = datetime(2026, 12, 1)
        batch = [_rec(datetime(2026, 12, 1, 8)), _rec(datetime(2026, 11, 30, 12))]
        assert collector._page_ends_before(batch, window) is False

    def test_boundary_equal_is_inside(self):
        """恰好等于窗口起点算窗口内，不能因为差一秒把边界记录丢掉。"""
        window = datetime(2026, 12, 1, 12, 0, 0)
        assert collector._page_ends_before([_rec(window)], window) is False

    def test_null_date_treated_as_passed(self):
        """
        空日期按「已越过」处理。

        宿主对空日期用 nullslast()，它们排在降序末尾，本来也不会被窗口统计计入；
        若不这样处理，一页全是空日期时永远等不到停止条件。
        """
        window = datetime(2026, 12, 1)
        assert collector._page_ends_before([_rec(None), _rec(None)], window) is True

    def test_null_date_does_not_mask_real_record(self):
        """
        页尾是空日期、页内还有窗口内记录时，不能被空日期骗着停页。

        这是「逐条检查」而非「只看最后一条」的唯一真实理由。
        宿主对空日期用 nullslast()，所以真实返回顺序必然是
        ``[窗口内的新记录, ..., 空日期]``——空日期正好落在页尾。
        此时只看最后一条会把它当成「整页已过期」，于是连同页内那条
        窗口内记录一起丢掉，下载数直接少算。

        用例必须按宿主的真实排序构造：把窗口内记录放在空日期之后，
        是降序排列下不可能出现的顺序，那样测出来的东西没有意义。
        """
        window = datetime(2026, 12, 1)
        batch = [_rec(datetime(2026, 12, 5)), _rec(datetime(2026, 11, 20)), _rec(None)]
        assert collector._page_ends_before(batch, window) is False

    def test_all_null_dates_stops(self):
        """整页都是空日期时可以停：它们不会被窗口统计计入，继续翻也拿不到数据。"""
        window = datetime(2026, 12, 1)
        assert collector._page_ends_before([_rec(None), _rec(None)], window) is True

    def test_empty_batch(self):
        """空页视为已到底。"""
        assert collector._page_ends_before([], datetime(2026, 12, 1)) is True


class TestPagedEarlyStop:
    """翻页提前停止——采集性能优化的核心，也是唯一可能静默丢数据的改动。"""

    def _sequential(self, pages, calls, total=10 ** 6):
        """按页号返回预置内容的 fetch，并记录实际请求过的页号。"""
        def fetch(filters, page):
            calls.append(page["page"])
            index = page["page"] - 1
            batch = pages[index] if index < len(pages) else []
            return _page(batch, total)

        return fetch

    def test_stops_when_whole_page_older(self):
        """第二页已全部早于窗口时不再请求第三页。"""
        window = datetime(2026, 12, 1)
        calls = []
        pages = [
            _many(3, datetime(2026, 12, 2)),
            _many(3, datetime(2026, 11, 1)),
        ]
        items, error = collector._paged(self._sequential(pages, calls), None, stop_before=window)
        assert calls == [1, 2], "整页越过窗口后应立即停止，不该再请求第三页"
        assert len(items) == 6
        assert error is None

    def test_no_stop_without_stop_before(self):
        """不传 stop_before 时保持旧行为：一直读到总数取完。"""
        calls = []
        pages = [_many(2, datetime(2026, 11, 1)) for _ in range(4)]
        items, _ = collector._paged(self._sequential(pages, calls, total=8), None)
        assert calls == [1, 2, 3, 4]

    def test_stop_when_blocks_early_stop(self):
        """
        stop_when 不满足时，即使整页越过窗口也继续翻。

        整理历史要靠这个机制去找「最近一次成功」：窗口内一条成功都没有时，
        正是最该报「很久没入库」的时刻，此时停下会让 idle_hours 变 None，
        等于把最该报的警变成了「无异常」。
        """
        window = datetime(2026, 12, 1)
        calls = []
        pages = [
            _many(2, datetime(2026, 11, 1)),
            _many(2, datetime(2026, 10, 1)),
            [_rec(datetime(2026, 9, 1), status=True)],
        ]
        items, _ = collector._paged(
            self._sequential(pages, calls),
            None,
            stop_before=window,
            stop_when=lambda loaded: any(bool(getattr(i, "status", False)) for i in loaded),
        )
        assert calls == [1, 2, 3], "还没找到成功记录，必须继续往后翻"
        assert any(bool(item.status) for item in items)

    def test_stop_when_allows_stop_once_satisfied(self):
        """已经找到成功记录后，越过窗口即可停，不必读完全部历史。"""
        window = datetime(2026, 12, 1)
        calls = []
        pages = [
            [_rec(datetime(2026, 12, 2), status=True), _rec(datetime(2026, 12, 1, 12), status=False)],
            _many(2, datetime(2026, 10, 1)),
        ]
        items, _ = collector._paged(
            self._sequential(pages, calls),
            None,
            stop_before=window,
            stop_when=lambda loaded: any(bool(getattr(i, "status", False)) for i in loaded),
        )
        assert calls == [1, 2], "第二页已越过窗口且已有成功记录，应在此停止"

    def test_error_after_early_stop_not_reported(self):
        """提前停止后不再发请求，因此不会凭空产生错误。"""
        window = datetime(2026, 12, 1)
        calls = []

        def fetch(filters, page):
            calls.append(page["page"])
            if page["page"] == 1:
                # 整页都早于窗口，应当在此停止
                return _page([_rec(datetime(2026, 11, 20))], 10 ** 6)
            raise RuntimeError("不该走到这里")

        items, error = collector._paged(fetch, None, stop_before=window)
        assert calls == [1]
        assert error is None, "停止后不再请求，就不该有错误"
        assert len(items) == 1


class TestCollectDownloads:

    def test_counts_only_window(self, monkeypatch):
        """窗口内的条数才算数，窗口外的一律不计数。"""
        window = datetime(2026, 12, 1)
        items = [
            _rec(datetime(2026, 12, 3)),
            _rec(datetime(2026, 12, 2)),
            _rec(datetime(2026, 11, 1)),
            _rec(None),
        ]
        monkeypatch.setattr(collector.query_sdk, "list_download_history",
                            lambda f, p: _page(items, len(items)))
        data, errors = collector.collect_downloads(window)
        assert data["download_recent"] == 2
        assert errors == []

    def test_passes_window_start_so_paging_can_stop(self, monkeypatch):
        """
        必须把窗口起点交给分页层。

        否则下载历史（可能上万条）会被整表读完再在 Python 里过滤，
        这正是优化前的行为。
        """
        window = datetime(2026, 12, 1)
        captured = {}

        def fake_paged(fetch, filters, stop_before=None, stop_when=None):
            captured["stop_before"] = stop_before
            return [], None

        monkeypatch.setattr(collector, "_paged", fake_paged)
        collector.collect_downloads(window)
        assert captured["stop_before"] == window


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

    def test_finds_latest_success_beyond_window(self, monkeypatch):
        """
        窗口内一条整理记录都没有时，必须继续往后翻找上一次成功。

        这是提前停止最容易踩的坑，也是 ``stop_when`` 存在的唯一理由。
        注意场景必须是「第一页就整页越过窗口」：此时单看窗口条件就会停，
        latest_transfer_at 变 None、idle_hours 变 None，而「很久没入库」
        恰恰是最该报警的情形——采集层把一个明确的告警丢了，页面还显示一切正常。

        窗口内只是「有失败记录」的页不会触发这个 bug（那一页本来就在窗口内，
        不会满足停止条件），所以那种场景测不出问题。
        """
        now = datetime.now()
        window = now - timedelta(hours=24)
        calls = []

        def fetch(filters, page):
            calls.append(page["page"])
            if page["page"] == 1:
                # 整页都早于窗口：单看窗口条件即可停止
                return _page(
                    [_rec(now - timedelta(days=3), status=False, errmsg="失败了"),
                     _rec(now - timedelta(days=4), status=False, errmsg="也失败了")],
                    10 ** 6,
                )
            # 更早的地方有一条成功记录
            return _page([_rec(now - timedelta(days=9), status=True)], 10 ** 6)

        monkeypatch.setattr(collector.query_sdk, "list_transfer_history", fetch)
        data, errors = collector.collect_transfers(window)

        assert calls == [1, 2], "还没找到任何成功记录，不能在第 1 页停下"
        assert data["latest_transfer_at"] is not None, "应找到窗口外的上一次成功"
        assert data["idle_hours"] == pytest.approx(9 * 24, abs=0.5)
        assert data["transfer_recent"] == 0, "窗口内无记录，计数应为 0"
        assert data["transfer_success_rate"] is None, "窗口内无记录时成功率为 None，不是 0"
        assert errors == []

    def test_stops_once_window_beyond_and_success_found(self, monkeypatch):
        """窗口内已有成功记录时，越过窗口即可停止，不必读完整个历史。"""
        now = datetime.now()
        window = now - timedelta(hours=24)
        calls = []

        def fetch(filters, page):
            calls.append(page["page"])
            if page["page"] == 1:
                return _page([_rec(now - timedelta(hours=1), status=True)], 10 ** 6)
            return _page([_rec(now - timedelta(days=30), status=True)], 10 ** 6)

        monkeypatch.setattr(collector.query_sdk, "list_transfer_history", fetch)
        data, _ = collector.collect_transfers(window)

        assert calls == [1, 2], "第 2 页已越过窗口且已有成功记录，应停止"
        assert data["transfer_recent"] == 1
        assert data["idle_hours"] == pytest.approx(1.0, abs=0.2)

    def test_success_rate_zero_is_not_mistaken_for_none(self, monkeypatch):
        """
        成功率 0.0 与「窗口内无记录」（None）必须区分。

        page.py 曾用 ``rate or 100`` 判色，把 0.0 变成 100。这里钉住采集层：
        窗口内有记录且全失败时，返回的是 0.0。
        """
        now = datetime.now()
        monkeypatch.setattr(collector.query_sdk, "list_transfer_history",
                            lambda f, p: _page([_rec(now, status=False, errmsg="e")], 1))
        data, _ = collector.collect_transfers(now - timedelta(hours=1))
        assert data["transfer_success_rate"] == 0.0
        assert data["transfer_success_rate"] is not None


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
