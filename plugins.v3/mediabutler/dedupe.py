"""
通知去重：同一问题在冷却窗口内只推送一次。

**为什么必须自己做**：宿主不消费 ``Alert.dedupe_key``。在 MoviePilot 源码里
``grep -rn "dedupe_key" app/`` 零命中，``post_message``
（``app/sdk/plugin/base.py``）也不读这个字段——它只把 title/text/rich_content
交给通知渠道。所以「宿主通知有冷却窗口」是不成立的，插件若照着这个假设实现，
磁盘 92% 持续一周就会收到 7 条一模一样的通知。

**两个必须维护的判据**：

1. **冷却从「上次真正发出」起算**，不是从「上次检查」起算。若每次巡检都刷新
   时间戳，持续存在的问题就永远等不到下一次提醒，用户漏看一次就再也不会被提醒。
2. **级别恶化要立刻打破冷却**。磁盘从 92% 涨到 97% 时，虽然同一个 key 还在
   冷却期内，但这是「变得更糟」，压下去等于把最重要的变化藏起来。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.sdk.logging import logger

from .models import Alert, AlertLevel
from .storage import dump_json, warn_save_failure

# 严重程度排序，用于判断「这次比上次更严重」
SEVERITY = {AlertLevel.CRITICAL: 3, AlertLevel.WARNING: 2, AlertLevel.INFO: 1}


def _parse(value: Any) -> Optional[datetime]:
    """
    解析状态文件里的时间。

    只处理 ISO 字符串与 datetime 两种：状态文件由本模块自己写出，
    不需要兼容宿主那些五花八门的格式。
    """
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except ValueError:
        return None


class NotifyState:
    """
    去重状态：``{dedupe_key: {"at": 上次通知时间, "level": 当时的级别}}``。

    只存这两项。不存 title/detail：它们每次巡检都会变（数字、文件名不同），
    存下来既没用，又容易在下次通知里被误当成「当前情况」。
    """

    def __init__(self, data: Optional[Dict[str, Any]] = None) -> None:
        self._data: Dict[str, Dict[str, Any]] = {}
        for key, value in (data or {}).items():
            if not isinstance(value, dict):
                continue
            moment = _parse(value.get("at"))
            if moment is None:
                continue
            self._data[str(key)] = {
                "at": moment,
                "level": str(value.get("level") or ""),
            }

    def __len__(self) -> int:
        """当前跟踪的 key 数量，便于测试与日志。"""
        return len(self._data)

    def decide(
        self,
        alerts: List[Alert],
        now: datetime,
        cooldown_hours: float,
    ) -> Tuple[List[Alert], List[Alert]]:
        """
        决定这次哪些告警要真正发出去。

        :param alerts: 本次判定出的全部告警
        :param now: 当前时间
        :param cooldown_hours: 冷却窗口（小时）；``<= 0`` 表示不去重
        :return: ``(要发送的, 被冷却压下的)``

        副作用：把要发送的 key 的「上次通知时间」更新为 ``now``；本次未出现的
        key 从状态中删除——问题已经不存在了，留着会让它下次重现时被误判成
        「还在冷却中」而漏报。
        """
        to_send: List[Alert] = []
        suppressed: List[Alert] = []
        seen: set[str] = set()

        for alert in alerts:
            key = (alert.dedupe_key or "").strip()
            # 没有去重键的告警无从比较，一律发送
            if not key:
                to_send.append(alert)
                continue
            seen.add(key)
            last = self._data.get(key)
            if cooldown_hours <= 0 or last is None or self._expired(last, now, cooldown_hours):
                to_send.append(alert)
                self._data[key] = {"at": now, "level": alert.level.value}
                continue
            if self._worse(alert.level, last.get("level")):
                # 更严重了：即使在冷却期内也要立刻说，这是「变化」而非「重复」
                to_send.append(alert)
                self._data[key] = {"at": now, "level": alert.level.value}
                continue
            suppressed.append(alert)

        for key in [k for k in self._data if k not in seen]:
            del self._data[key]
        return to_send, suppressed

    @staticmethod
    def _expired(last: Dict[str, Any], now: datetime, cooldown_hours: float) -> bool:
        """冷却窗口是否已过。"""
        moment = last.get("at")
        if not isinstance(moment, datetime):
            return True
        return now - moment >= timedelta(hours=cooldown_hours)

    @staticmethod
    def _worse(level: AlertLevel, previous: Any) -> bool:
        """本次级别是否比上次通知时更严重。"""
        try:
            before = AlertLevel(str(previous))
        except ValueError:
            # 上次级别无法识别（老状态文件），按「更严重」处理，宁可多提醒一次
            return True
        return SEVERITY.get(level, 0) > SEVERITY.get(before, 0)

    def to_dict(self) -> Dict[str, Any]:
        """序列化成可写入磁盘的结构。"""
        return {
            key: {"at": value["at"].isoformat(timespec="seconds"), "level": value["level"]}
            for key, value in self._data.items()
        }

    def dump(self, path: Path) -> None:
        """
        写入状态文件；失败只记日志，不能让通知流程中断。

        用原子写（见 ``storage`` 模块）：这份文件一旦写坏，读取侧会当成「无记录」，
        冷却窗口全部作废，持续中的异常会重新通知一遍。宁可保留旧状态也不要留下
        半个新状态。
        """
        try:
            dump_json(path, self.to_dict())
        except Exception as err:  # noqa: BLE001 - 状态文件丢失只会导致多提醒一次
            warn_save_failure("去重状态", err)

    @classmethod
    def load(cls, path: Path) -> "NotifyState":
        """
        读取状态文件。

        文件缺失、损坏或格式不对时返回空状态——最坏结果是把这次通知重复发一遍，
        比抛异常让整次巡检失败要好得多。
        """
        if not path.exists():
            return cls()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as err:  # noqa: BLE001
            logger.warning(f"影库体检：去重状态无法解析，按无记录处理：{type(err).__name__}: {err}")
            return cls()
        if not isinstance(payload, dict):
            return cls()
        return cls(payload)
