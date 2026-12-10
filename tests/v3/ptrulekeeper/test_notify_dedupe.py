"""
通知去重状态的单元测试。

## 为什么要专门测这块

``_undeduped`` 与 ``_remember_notified`` 原先**一条测试都没有**，但它们决定
「用户会不会被提醒」。去重做过头不会报错、不会崩溃，只会让该说的话一直不说
——这是最难发现的一类缺陷。

## 三个必须钉住的行为

1. **档位变化要重新提醒**。``login:{domain}:{周数}`` 这类键自带档位，剩 8 天
   与剩 1 天是不同键，各提醒一次，符合预期。
2. **级别恶化要重新提醒**。``hr:{domain}`` 这类键不带档位，warning 涨成
   critical 时键不变。只看键会当成重复——而那正是唯一该说话的时刻。
3. **保留期内的旧记录不能永久静默**。超过 ``DEDUPE_KEEP_DAYS`` 视为新风险。

外加一条兼容性：已安装用户盘上的状态文件是旧格式（裸时间字符串），
读不出来会被当成「无记录」而把全部风险重发一遍——升级当天最刺眼的回归。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import MagicMock

import pytest

from plugins.v3.ptrulekeeper import DEDUPE_KEEP_DAYS, _entry_level, _entry_time
from plugins.v3.ptrulekeeper.models import Risk, RiskKind, RiskLevel


def _risk(key: str, level: str = "warning", domain: str = "a.org") -> Risk:
    """造一条最小可用的风险。"""
    return Risk(
        kind=RiskKind.LOGIN_DUE,
        level=RiskLevel(level),
        site_domain=domain,
        site_name="A",
        title="登录将过期",
        dedupe_key=key,
    )


def _stamp(days_ago: float = 0) -> str:
    """生成 N 天前的时间戳字符串。"""
    moment = datetime.now() - timedelta(days=days_ago)
    return moment.strftime("%Y-%m-%d %H:%M:%S")


@pytest.fixture
def plugin():
    """一个挂内存存储的插件实例。"""
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    instance = PTRuleKeeper()
    store: dict = {"state": {}}
    instance._rules_store = MagicMock()
    instance._rules_store.load_notify_state.side_effect = lambda: dict(store["state"])
    instance._rules_store.save_notify_state.side_effect = (
        lambda state: store.__setitem__("state", dict(state))
    )
    instance._store = store
    return instance


class TestEntryParsing:
    """状态条目的解析（新旧两种格式）。"""

    def test_new_format_time(self):
        """新格式 ``{"at": ..., "level": ...}`` 能取出时间。"""
        moment = _entry_time({"at": "2026-12-10 09:00:00", "level": "warning"})
        assert moment == datetime(2026, 12, 10, 9, 0, 0)

    def test_old_format_time(self):
        """
        旧格式（裸字符串）必须能读。

        这是升级兼容的关键：读不出来等于「无记录」，全部风险会重发一遍。
        """
        moment = _entry_time("2026-12-10 09:00:00")
        assert moment == datetime(2026, 12, 10, 9, 0, 0)

    def test_garbage_returns_none(self):
        """认不出的内容返回 None，由调用方按「无记录」处理。"""
        assert _entry_time("不是时间") is None
        assert _entry_time(None) is None
        assert _entry_time({}) is None

    def test_old_format_has_no_level(self):
        """旧格式没有级别信息，返回 None——调用方据此放行。"""
        assert _entry_level("2026-12-10 09:00:00") is None
        assert _entry_level({"at": "2026-12-10 09:00:00", "level": "critical"}) == "critical"


class TestUndeduped:
    """``_undeduped`` 的过滤规则。"""

    def test_first_time_always_passes(self, plugin):
        """没有记录的风险一律放行。"""
        assert len(plugin._undeduped([_risk("hr:a.org")])) == 1

    def test_same_key_same_level_is_suppressed(self, plugin):
        """键与级别都没变才算重复，压下去。"""
        plugin._remember_notified([_risk("hr:a.org", level="warning")])
        assert plugin._undeduped([_risk("hr:a.org", level="warning")]) == []

    def test_level_worsening_passes(self, plugin):
        """
        **核心用例**：键不变但级别从 warning 恶化到 critical，必须放行。

        这是原先的真缺陷：只比键，于是恶化被当成重复静默，而恶化恰恰是
        唯一真正值得再说一遍的变化。
        """
        plugin._remember_notified([_risk("hr:a.org", level="warning")])
        pending = plugin._undeduped([_risk("hr:a.org", level="critical")])
        assert len(pending) == 1, "级别恶化被当成重复压下去了"
        assert pending[0].level is RiskLevel.CRITICAL

    def test_level_improving_is_suppressed(self, plugin):
        """
        级别好转（critical → warning）不该再发。

        好转说明上一次的提醒起了作用，再发一遍是噪音。
        """
        plugin._remember_notified([_risk("hr:a.org", level="critical")])
        assert plugin._undeduped([_risk("hr:a.org", level="warning")]) == []

    def test_old_format_entry_passes(self, plugin):
        """
        旧格式状态（无级别）放行。

        不知道上次是什么级别时宁可多提醒一次——漏报比重复一条消息贵。
        """
        plugin._store["state"] = {"keys": {"hr:a.org": _stamp(0)}}
        assert len(plugin._undeduped([_risk("hr:a.org", level="warning")])) == 1

    def test_unknown_level_none_value_does_not_raise(self, plugin):
        """状态的 level 是空串时按「未知」处理，不能抛异常。"""
        plugin._store["state"] = {"keys": {"hr:a.org": {"at": _stamp(0), "level": ""}}}
        assert len(plugin._undeduped([_risk("hr:a.org")])) == 1

    def test_expired_record_passes(self, plugin):
        """超过保留期的记录视为新风险。"""
        plugin._store["state"] = {
            "keys": {"hr:a.org": {"at": _stamp(DEDUPE_KEEP_DAYS + 1), "level": "critical"}}
        }
        # 即使级别没恶化也要放行：记录已经过期
        assert len(plugin._undeduped([_risk("hr:a.org", level="warning")])) == 1

    def test_within_keep_days_same_level_suppressed(self, plugin):
        """保留期内、级别相同，仍然压下去。"""
        plugin._store["state"] = {
            "keys": {"hr:a.org": {"at": _stamp(DEDUPE_KEEP_DAYS - 1), "level": "warning"}}
        }
        assert plugin._undeduped([_risk("hr:a.org", level="warning")]) == []

    def test_broken_time_passes(self, plugin):
        """时间读不出来的记录等于没有记录。"""
        plugin._store["state"] = {"keys": {"hr:a.org": {"at": "坏数据", "level": "warning"}}}
        assert len(plugin._undeduped([_risk("hr:a.org")])) == 1

    def test_keys_not_dict_falls_back(self, plugin):
        """``keys`` 不是字典时按空状态处理，不能崩。"""
        plugin._store["state"] = {"keys": ["坏", "数据"]}
        assert len(plugin._undeduped([_risk("hr:a.org")])) == 1

    def test_store_unavailable_passes_all(self, plugin):
        """存储读不出来时全部放行——宁可重复提醒，不能一条都不发。"""
        plugin._rules_store.load_notify_state.side_effect = RuntimeError("存储挂了")
        assert len(plugin._undeduped([_risk("hr:a.org"), _risk("cred:a.org")])) == 2

    def test_no_store_returns_all(self):
        """没有存储句柄时全部放行。"""
        from plugins.v3.ptrulekeeper import PTRuleKeeper

        instance = PTRuleKeeper()
        instance._rules_store = None
        assert len(instance._undeduped([_risk("hr:a.org")])) == 1


class TestRememberNotified:
    """``_remember_notified`` 的写入。"""

    def test_stores_time_and_level(self, plugin):
        """记录里必须同时有时间与级别，否则下次没法比对。"""
        plugin._remember_notified([_risk("hr:a.org", level="critical")])
        entry = plugin._store["state"]["keys"]["hr:a.org"]
        assert isinstance(entry, dict), f"应为字典，实际是 {type(entry)}"
        assert entry["level"] == "critical"
        assert _entry_time(entry) is not None

    def test_updates_existing_entry(self, plugin):
        """再次通知时刷新时间与级别。"""
        plugin._remember_notified([_risk("hr:a.org", level="warning")])
        plugin._remember_notified([_risk("hr:a.org", level="critical")])
        assert plugin._store["state"]["keys"]["hr:a.org"]["level"] == "critical"

    def test_drops_expired_entries(self, plugin):
        """超过保留期的旧记录在写入时清掉，避免文件无限增长。"""
        plugin._store["state"] = {"keys": {"old:a.org": _stamp(DEDUPE_KEEP_DAYS + 5)}}
        plugin._remember_notified([_risk("new:a.org")])
        keys = plugin._store["state"]["keys"]
        assert "old:a.org" not in keys, "过期记录没被清理"
        assert "new:a.org" in keys

    def test_keeps_unexpired_unrelated_entries(self, plugin):
        """
        与本轮无关但未过期的记录要留着。

        它们对应的风险这轮没出现，不代表消失了（可能这次没检查那个站）。
        留着只是不让它无限增长，不是当它不存在。
        """
        plugin._store["state"] = {
            "keys": {"other:a.org": {"at": _stamp(1), "level": "warning"}}
        }
        plugin._remember_notified([_risk("new:a.org")])
        assert "other:a.org" in plugin._store["state"]["keys"]

    def test_writes_last_notify_at(self, plugin):
        """``last_notify_at`` 要更新，页面靠它显示「上次提醒」时间。"""
        plugin._remember_notified([_risk("hr:a.org")])
        assert plugin._store["state"]["last_notify_at"]

    def test_save_failure_does_not_raise(self, plugin):
        """存储写入失败只记日志，不能中断通知流程。"""
        plugin._rules_store.save_notify_state.side_effect = RuntimeError("磁盘挂了")
        plugin._remember_notified([_risk("hr:a.org")])  # 不应抛异常

    def test_no_store_is_noop(self):
        """没有存储句柄时静默返回。"""
        from plugins.v3.ptrulekeeper import PTRuleKeeper

        instance = PTRuleKeeper()
        instance._rules_store = None
        instance._remember_notified([_risk("hr:a.org")])  # 不应抛异常


class TestRoundTrip:
    """写入后读回，状态要能真正生效。"""

    def test_notify_then_suppress(self, plugin):
        """完整一轮：通知 → 记录 → 同样的风险被压下。"""
        risk = _risk("hr:a.org", level="warning")
        pending = plugin._undeduped([risk])
        assert len(pending) == 1
        plugin._remember_notified(pending)

        assert plugin._undeduped([_risk("hr:a.org", level="warning")]) == []

    def test_notify_then_worsen(self, plugin):
        """通知 → 记录 → 恶化后能再次通过。"""
        plugin._remember_notified(plugin._undeduped([_risk("hr:a.org", level="warning")]))
        pending = plugin._undeduped([_risk("hr:a.org", level="critical")])
        assert len(pending) == 1
