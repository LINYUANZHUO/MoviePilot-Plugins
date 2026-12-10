"""
健康分趋势的单元测试。

为什么要有这个东西：``report.json`` 每次巡检被覆盖，只留最新一次。
用户看到「健康分 62」时无从判断是「一直如此」还是「刚从 95 掉下来」——
前者可能是阈值配太严，后者才是真出事，处置方向完全相反。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from plugins.v3.mediabutler.history import MAX_POINTS, History

BASE = datetime(2026, 12, 1, 9, 0, 0)


class TestAdd:
    """记录的追加与去重。"""

    def test_add_increases_count(self):
        history = History()
        history.add(BASE, 90)
        assert len(history) == 1
        history.add(BASE + timedelta(days=1), 85)
        assert len(history) == 2

    def test_points_sorted_by_time(self):
        """乱序写入也要按时间排好，否则趋势算出来是反的。"""
        history = History()
        history.add(BASE + timedelta(days=2), 70)
        history.add(BASE, 90)
        history.add(BASE + timedelta(days=1), 80)
        assert [p["score"] for p in history.points] == [90, 80, 70]

    def test_same_minute_overwrites(self):
        """
        同一分钟内的重复触发要合并。

        用户连点、定时与手动撞在一起都会产生「同一次巡检记两条」，
        几个完全相同的点会让曲线看起来像「一直很稳定」，反而掩盖真实变化。
        """
        history = History()
        history.add(BASE, 90)
        history.add(BASE + timedelta(seconds=30), 70)
        assert len(history) == 1
        assert history.points[0]["score"] == 70, "应保留最新分数"

    def test_different_minutes_kept(self):
        """跨分钟就是两次独立巡检，必须各记一条。"""
        history = History()
        history.add(BASE, 90)
        history.add(BASE + timedelta(minutes=2), 90)
        assert len(history) == 2

    def test_trims_to_max(self):
        """超过上限时丢弃最旧的，保留最近的。"""
        history = History()
        for i in range(MAX_POINTS + 10):
            history.add(BASE + timedelta(days=i), 100 - i % 50)
        assert len(history) == MAX_POINTS
        # 最新的那条必须还在
        assert history.points[-1]["at"] == BASE + timedelta(days=MAX_POINTS + 9)

    def test_score_clamped(self):
        """越界分数夹到 0-100，避免脏数据把曲线拉到天上。"""
        history = History()
        history.add(BASE, 150)
        history.add(BASE + timedelta(days=1), -20)
        assert [p["score"] for p in history.points] == [100, 0]


class TestTrend:
    """趋势与均值。"""

    def test_no_trend_with_single_point(self):
        """
        只有一条记录时不能说「变化 0 分」。

        没有参照却断言「持平」会让人以为趋势稳定，而实际上我们什么都不知道。
        """
        history = History()
        history.add(BASE, 90)
        assert history.trend() is None

    def test_no_trend_when_empty(self):
        assert History().trend() is None

    def test_delta_up(self):
        history = History()
        history.add(BASE, 80)
        history.add(BASE + timedelta(days=1), 95)
        assert history.trend() == 15

    def test_delta_down(self):
        history = History()
        history.add(BASE, 95)
        history.add(BASE + timedelta(days=1), 62)
        assert history.trend() == -33

    def test_delta_zero_when_same(self):
        history = History()
        history.add(BASE, 85)
        history.add(BASE + timedelta(days=1), 85)
        assert history.trend() == 0

    def test_average(self):
        history = History()
        for i, score in enumerate([90, 80, 70]):
            history.add(BASE + timedelta(days=i), score)
        assert history.average() == pytest.approx(80.0)

    def test_average_none_when_empty(self):
        assert History().average() is None


class TestPersistence:
    """落盘与读回。"""

    def test_roundtrip(self, tmp_path):
        path = tmp_path / "history.json"
        history = History()
        history.add(BASE, 90)
        history.add(BASE + timedelta(days=1), 70)
        history.dump(path)

        restored = History.load(path)
        assert len(restored) == 2
        assert restored.trend() == -20

    def test_missing_file(self, tmp_path):
        assert len(History.load(tmp_path / "nope.json")) == 0

    def test_corrupt_file(self, tmp_path):
        """损坏时返回空历史，不能让巡检崩掉。"""
        path = tmp_path / "bad.json"
        path.write_text("not json", encoding="utf-8")
        assert len(History.load(path)) == 0

    def test_bare_list_compat(self, tmp_path):
        """兼容写成裸数组的格式，避免老数据整份读不出来。"""
        path = tmp_path / "old.json"
        path.write_text('[{"at": "2026-12-01T09:00:00", "score": 88}]', encoding="utf-8")
        history = History.load(path)
        assert len(history) == 1
        assert history.points[0]["score"] == 88

    def test_invalid_entries_skipped(self):
        """坏条目逐条丢弃，不能带坏整份历史。"""
        history = History([
            {"at": "2026-12-01T09:00:00", "score": 90},
            {"at": "not-a-time", "score": 80},
            {"at": "2026-12-02T09:00:00", "score": "abc"},
            {"at": "2026-12-03T09:00:00", "score": 70},
            "junk",
        ])
        assert len(history) == 2
        assert [p["score"] for p in history.points] == [90, 70]

    def test_dump_failure_does_not_raise(self, tmp_path):
        """写盘失败只记日志，不能影响巡检结论。"""
        history = History()
        history.add(BASE, 90)
        history.dump(tmp_path)  # 对目录写入会失败，应被吞掉

    def test_points_returns_copy(self):
        """返回副本，外部改动不能污染内部状态。"""
        history = History()
        history.add(BASE, 90)
        history.points[0]["score"] = 0
        assert history.points[0]["score"] == 90
