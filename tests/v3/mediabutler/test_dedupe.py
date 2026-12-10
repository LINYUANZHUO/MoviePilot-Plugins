"""
通知去重的单元测试。

核心要钉住三件事：

1. 冷却期内重复的问题**不再发**（这是功能本身）。
2. 冷却从「上次真正发出」起算，不因反复巡检而顺延（否则问题永远等不到提醒）。
3. 级别恶化时立刻打破冷却（否则最重要的变化被藏起来）。

宿主的 ``dedupe_key`` 是死字段——``grep -rn "dedupe_key" app/`` 零命中，
所以这些行为全靠插件自己实现，必须自己测。
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from plugins.v3.mediabutler.dedupe import NotifyState
from plugins.v3.mediabutler.models import Alert, AlertKind, AlertLevel


def _alert(key="storage_low", level=AlertLevel.WARNING, title="磁盘告急"):
    """构造一条告警。"""
    return Alert(
        kind=AlertKind.STORAGE_LOW,
        level=level,
        title=title,
        detail="已用 92%",
        dedupe_key=key,
    )


NOW = datetime(2026, 12, 10, 9, 0, 0)


class TestFirstSend:
    """首次出现的异常必须发出。"""

    def test_first_time_sends(self):
        to_send, suppressed = NotifyState().decide([_alert()], NOW, 12)
        assert len(to_send) == 1
        assert suppressed == []

    def test_no_key_always_sends(self):
        """没有去重键的告警无从比较，不能压。"""
        alert = _alert(key="")
        state = NotifyState()
        for i in range(3):
            to_send, _ = state.decide([alert], NOW + timedelta(hours=i), 12)
            assert len(to_send) == 1, "无 key 的告警每次都应发出"

    def test_cooldown_zero_disables_dedupe(self):
        """冷却设为 0 表示不去重，每次都发。"""
        state = NotifyState()
        for i in range(3):
            to_send, _ = state.decide([_alert()], NOW + timedelta(hours=i), 0)
            assert len(to_send) == 1


class TestCooldown:
    """冷却窗口内的重复要压住。"""

    def test_repeat_within_cooldown_suppressed(self):
        state = NotifyState()
        state.decide([_alert()], NOW, 12)
        to_send, suppressed = state.decide([_alert()], NOW + timedelta(hours=1), 12)
        assert to_send == []
        assert len(suppressed) == 1, "冷却期内的同一问题不该再发一遍"

    def test_sent_again_after_cooldown(self):
        state = NotifyState()
        state.decide([_alert()], NOW, 12)
        to_send, _ = state.decide([_alert()], NOW + timedelta(hours=13), 12)
        assert len(to_send) == 1, "冷却结束后应重新提醒"

    def test_boundary_exactly_at_cooldown_sends(self):
        """恰好到冷却时长即视为过期，不能因为差一秒多压一次。"""
        state = NotifyState()
        state.decide([_alert()], NOW, 12)
        to_send, _ = state.decide([_alert()], NOW + timedelta(hours=12), 12)
        assert len(to_send) == 1

    def test_cooldown_not_refreshed_by_suppressed_checks(self):
        """
        被压下的巡检**不能**顺延冷却时间。

        这是最容易写错的一处：若每次巡检都刷新时间戳，一天巡检几次的话
        持续存在的问题就永远等不到满 12 小时，用户漏看首次提醒后再也不会被提醒。

        判据：设冷却 12 小时，在 0 点发送一次；之后 3/6/9/11 点的巡检都被压下
        （都还在 12 小时内）；到 12 点整必须重新发送。若实现里给被压下的巡检
        也写了时间戳，12 点这次就会被算成「距上次 1 小时」而继续压住。
        """
        state = NotifyState()
        state.decide([_alert()], NOW, 12)
        for hours in (3, 6, 9, 11):
            to_send, _ = state.decide([_alert()], NOW + timedelta(hours=hours), 12)
            assert to_send == [], f"第 {hours} 小时仍在 12 小时冷却期内"
        to_send, _ = state.decide([_alert()], NOW + timedelta(hours=12), 12)
        assert len(to_send) == 1, "冷却必须从上次真正发出起算，不能被中间的空跑顺延"


class TestSeverityEscalation:
    """问题变严重时必须立刻说。"""

    def test_worse_level_breaks_cooldown(self):
        """warning → critical 即使在冷却期内也要发。"""
        state = NotifyState()
        state.decide([_alert(level=AlertLevel.WARNING)], NOW, 12)
        to_send, _ = state.decide(
            [_alert(level=AlertLevel.CRITICAL)], NOW + timedelta(hours=1), 12
        )
        assert len(to_send) == 1, "磁盘 92% 涨到 97% 是最该说的变化，不能压在冷却里"

    def test_same_level_still_suppressed(self):
        """级别没变就还是重复，继续压。"""
        state = NotifyState()
        state.decide([_alert(level=AlertLevel.WARNING)], NOW, 12)
        to_send, _ = state.decide(
            [_alert(level=AlertLevel.WARNING)], NOW + timedelta(hours=1), 12
        )
        assert to_send == []

    def test_lower_level_does_not_break_cooldown(self):
        """严重程度下降不算「更糟」，不需要专门发一条。"""
        state = NotifyState()
        state.decide([_alert(level=AlertLevel.CRITICAL)], NOW, 12)
        to_send, _ = state.decide(
            [_alert(level=AlertLevel.INFO)], NOW + timedelta(hours=1), 12
        )
        assert to_send == []

    def test_unknown_previous_level_treated_as_worse(self):
        """老状态文件里级别字段损坏时按「更严重」处理，宁可多提醒一次。"""
        state = NotifyState({"storage_low": {"at": NOW.isoformat(), "level": "???"}})
        to_send, _ = state.decide([_alert()], NOW + timedelta(hours=1), 12)
        assert len(to_send) == 1


class TestStateCleanup:
    """问题消失后要清掉状态，否则下次重现会被误判成还在冷却。"""

    def test_resolved_key_removed(self):
        state = NotifyState()
        state.decide([_alert()], NOW, 12)
        assert len(state) == 1
        # 这次没有该异常了
        state.decide([], NOW + timedelta(hours=1), 12)
        assert len(state) == 0, "异常消失后必须清掉 key"

    def test_reappear_after_resolution_sends_immediately(self):
        """
        问题消失后再次出现要立刻提醒。

        否则会出现「磁盘一度恢复正常、又满了，但插件一声不响」这种情况——
        用户会以为问题已经解决了。
        """
        state = NotifyState()
        state.decide([_alert()], NOW, 12)
        state.decide([], NOW + timedelta(hours=1), 12)      # 恢复正常
        to_send, _ = state.decide([_alert()], NOW + timedelta(hours=2), 12)
        assert len(to_send) == 1

    def test_only_current_keys_kept(self):
        """同时有多个异常时，只保留这次仍存在的。"""
        state = NotifyState()
        state.decide([_alert("storage_low"), _alert("library_idle")], NOW, 12)
        to_send, _ = state.decide([_alert("storage_low")], NOW + timedelta(hours=30), 12)
        assert len(to_send) == 1
        assert len(state) == 1, "library_idle 这次不在了，应被清掉"


class TestPersistence:
    """状态落盘与读回。"""

    def test_roundtrip(self, tmp_path):
        """写出去再读回来，冷却行为要一致。"""
        path = tmp_path / "notify_state.json"
        state = NotifyState()
        state.decide([_alert()], NOW, 12)
        state.dump(path)
        assert path.exists()

        reloaded = NotifyState.load(path)
        to_send, _ = reloaded.decide([_alert()], NOW + timedelta(hours=1), 12)
        assert to_send == [], "重启后仍应记得上次已通知过"

    def test_missing_file_is_empty_state(self, tmp_path):
        """文件不存在时返回空状态，不报错。"""
        state = NotifyState.load(tmp_path / "nope.json")
        assert len(state) == 0

    def test_corrupt_file_degrades(self, tmp_path):
        """文件损坏时按空状态处理——最坏是多提醒一次，不能让巡检崩掉。"""
        path = tmp_path / "bad.json"
        path.write_text("{ not json", encoding="utf-8")
        state = NotifyState.load(path)
        assert len(state) == 0
        to_send, _ = state.decide([_alert()], NOW, 12)
        assert len(to_send) == 1

    def test_invalid_entries_skipped(self):
        """结构不对的条目直接丢弃，不能把整个状态带坏。"""
        state = NotifyState({
            "good": {"at": NOW.isoformat(), "level": "warning"},
            "bad": "2026-01-01",
            "worse": {"at": "not-a-time", "level": "warning"},
        })
        assert len(state) == 1

    def test_dump_failure_does_not_raise(self, tmp_path):
        """写盘失败只记日志，不能中断通知。"""
        # 指向一个必然写入失败的路径：以目录本身作为文件
        state = NotifyState()
        state.decide([_alert()], NOW, 12)
        state.dump(tmp_path)  # 对目录 write_text 会抛 IsADirectoryError，应被吞掉


class TestOrderingAndCounting:
    """多条告警混合时的判定。"""

    def test_mixed_suppressed_and_sent(self):
        """部分冷却、部分新出现时，只发新出现的。"""
        state = NotifyState()
        state.decide([_alert("storage_low")], NOW, 12)
        to_send, suppressed = state.decide(
            [_alert("storage_low"), _alert("library_idle")],
            NOW + timedelta(hours=1),
            12,
        )
        assert [a.dedupe_key for a in to_send] == ["library_idle"]
        assert [a.dedupe_key for a in suppressed] == ["storage_low"]

    def test_does_not_mutate_input(self):
        """判定不能改动传入的告警列表。"""
        alerts = [_alert()]
        original = list(alerts)
        NotifyState().decide(alerts, NOW, 12)
        assert alerts == original
