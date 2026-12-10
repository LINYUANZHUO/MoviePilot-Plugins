"""
巡检趋势：保留最近若干次巡检的健康分，让「这次 62 分」有个参照。

**为什么值得单独存一份**：``report.json`` 每次巡检都被覆盖，只留最新一次。
于是用户看到「健康分 62」时无从判断这是「一直如此」还是「刚从 95 掉下来」
——而这两种情况的处置完全不同，前者可能是配置太严，后者才是真出事了。

只存 ``(时间, 分数)`` 两个值，不存整份快照。快照里含文件路径、订阅名与
失败原因，按天累积几十份会把插件数据目录撑到几 MB，而趋势只需要曲线。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.sdk.logging import logger

from .storage import dump_json, warn_save_failure

# 保留的记录条数。按每天巡检一次算是一个月，足够看出趋势，
# 又不至于让文件无限增长。
MAX_POINTS = 30


def _parse(value: Any) -> Optional[datetime]:
    """解析时间字段；无法识别时返回 None。"""
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)).replace(tzinfo=None)
    except ValueError:
        return None


class History:
    """
    健康分历史。

    结构是 ``{"points": [{"at": "...", "score": 85}, ...]}``，按时间升序。
    用带键的对象而不是裸数组：将来要加别的趋势指标（比如磁盘使用率）
    可以并存，裸数组则只能整体改格式、把老数据读坏。
    """

    def __init__(self, points: Optional[List[Dict[str, Any]]] = None) -> None:
        cleaned: List[Dict[str, Any]] = []
        for item in points or []:
            if not isinstance(item, dict):
                continue
            moment = _parse(item.get("at"))
            try:
                score = int(item.get("score"))
            except (TypeError, ValueError):
                continue
            if moment is None:
                continue
            cleaned.append({"at": moment, "score": max(0, min(100, score))})
        cleaned.sort(key=lambda p: p["at"])
        self._points: List[Dict[str, Any]] = cleaned[-MAX_POINTS:]

    def __len__(self) -> int:
        """记录条数。"""
        return len(self._points)

    @property
    def points(self) -> List[Dict[str, Any]]:
        """按时间升序的副本，供渲染使用。"""
        return [dict(p) for p in self._points]

    def add(self, at: datetime, score: int) -> None:
        """
        追加一条记录。

        同一次巡检可能被反复触发（用户连点、定时与手动撞在一起），
        因此**同一分钟内不重复记录**：否则曲线会被几个完全相同的点挤满，
        看起来像「一直很稳定」，反而掩盖真实的变化。

        写入后重新排序：正常调用都是按时间递增的，排序是多余的，
        但一旦有人补录一条旧记录，不排序会让 ``trend()`` 拿错「上一条」，
        得出的方向和数值都是错的——这种错还很难看出来。
        """
        moment = at.replace(microsecond=0)
        clamped = max(0, min(100, int(score)))
        if self._points:
            last = self._points[-1]["at"]
            if abs((moment - last).total_seconds()) < 60:
                # 用新分数覆盖，保留最新结论
                self._points[-1] = {"at": moment, "score": clamped}
                self._points.sort(key=lambda p: p["at"])
                return
        self._points.append({"at": moment, "score": clamped})
        self._points.sort(key=lambda p: p["at"])
        if len(self._points) > MAX_POINTS:
            del self._points[:-MAX_POINTS]

    def trend(self) -> Optional[int]:
        """
        与上一次相比的分数变化。

        只有一条记录时返回 None——没有参照就别说「上升 0 分」，
        那会让人以为趋势是平的。
        """
        if len(self._points) < 2:
            return None
        return self._points[-1]["score"] - self._points[-2]["score"]

    def average(self) -> Optional[float]:
        """历史平均分；无记录时返回 None。"""
        if not self._points:
            return None
        return round(sum(p["score"] for p in self._points) / len(self._points), 1)

    def to_dict(self) -> Dict[str, Any]:
        """序列化。"""
        return {
            "points": [
                {"at": p["at"].isoformat(timespec="seconds"), "score": p["score"]}
                for p in self._points
            ]
        }

    def dump(self, path: Path) -> None:
        """
        写入文件；失败只记日志，不能影响巡检本身。

        原子写：趋势文件写坏会让整个历史丢失，而用户正是靠它判断「62 分是
        一直如此还是刚从 95 掉下来」。
        """
        try:
            dump_json(path, self.to_dict())
        except Exception as err:  # noqa: BLE001 - 趋势丢了不影响本次结论
            warn_save_failure("趋势记录", err)

    @classmethod
    def load(cls, path: Path) -> "History":
        """读取历史；文件缺失或损坏时返回空历史。"""
        if not path.exists():
            return cls()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as err:  # noqa: BLE001
            logger.warning(f"影库体检：趋势记录无法解析，按无记录处理：{type(err).__name__}: {err}")
            return cls()
        if isinstance(payload, dict):
            return cls(payload.get("points"))
        if isinstance(payload, list):
            # 兼容早期可能写成裸数组的格式
            return cls(payload)
        return cls()
