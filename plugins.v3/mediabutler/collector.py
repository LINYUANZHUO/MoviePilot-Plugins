"""
指标采集：从宿主的公开 SDK 读取订阅、下载、整理、服务连通性与存储余量。

设计约束：

1. 只使用 ``app.sdk`` 暴露的稳定入口，不直接查询宿主 ORM 表。
2. 每一项采集都单独捕获异常并记入 ``errors``，单项失败不拖垮整次巡检。
3. 不在模块导入期或类定义期访问网络与数据库，全部在调用时执行。
"""

from __future__ import annotations

import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.sdk.logging import logger
from app.sdk import queries as query_sdk

from .models import Snapshot

# 查询分页大小。宿主 QueryPageRequest 对 count 有 le=MAX_QUERY_PAGE_SIZE(200) 的硬约束，
# 超出会直接 pydantic 校验失败，导致整类查询取不到任何数据，因此这里必须 <= 200。
PAGE_SIZE = 200
# 单类查询的最大页数，防止异常数据导致无限翻页（200 × 40 = 8000 条上限）
MAX_PAGES = 40


def _now() -> datetime:
    """返回本地当前时间。"""
    return datetime.now()


def _parse_dt(value: Any) -> Optional[datetime]:
    """
    解析宿主记录中的时间字段，统一返回**本地无时区**时间。

    宿主不同版本存在 ``2024-01-01 12:00:00``、ISO 字符串（可能带 ``Z`` 或偏移）
    与时间戳等写法。带时区的值必须先换算成本地时间再去掉 tzinfo，
    否则与 ``datetime.now()`` 比较会抛 ``TypeError``，整次巡检都会失败。
    """
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        parsed: Optional[datetime] = value
    elif isinstance(value, (int, float)):
        try:
            parsed = datetime.fromtimestamp(float(value))
        except (OSError, ValueError, OverflowError):
            return None
    else:
        text = str(value).strip()
        parsed = None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        if parsed is None:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            except ValueError:
                return None
    if parsed is None:
        return None
    # 带时区的换算成本地时间后归一到 naive，保证所有返回值可相互比较
    if parsed.tzinfo is not None:
        try:
            parsed = parsed.astimezone().replace(tzinfo=None)
        except (OSError, OverflowError, ValueError):
            return None
    return parsed


def _iso(value: Optional[datetime]) -> Optional[str]:
    """把时间格式化为宿主通知中使用的可读形式。"""
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else None


def _paged(
    fetch: Any,
    filters: Any,
    stop_before: Optional[datetime] = None,
    stop_when: Optional[Any] = None,
) -> Tuple[List[Any], Optional[str]]:
    """
    按页读取记录，可选的提前停止。

    :param fetch: SDK 的同步分页函数
    :param filters: 筛选模型或字典
    :param stop_before: 读到「整页都早于该时刻」时停止翻页；None 表示读全部
    :param stop_when: 收到已读记录列表、判断「需要的东西已经拿全了」的谓词；
        None 表示窗口内的读完就算拿全。与 ``stop_before`` 同时满足才停
    :return: 记录列表与错误说明；出错时返回已读取的部分

    **为什么可以提前停**：宿主 ``QueryPageRequest`` 的默认排序是
    ``date DESC``（``QuerySort`` 默认 field=DATE、direction=DESC），
    所以翻到某一页时只要该页记录全部早于窗口起点，后面每一页只会更早。
    下载与整理历史可能上万条，全量读完再在 Python 里按时间过滤，
    对一个有几万条历史的库是几十次数据库往返——其实只需要前一两页。

    判据用「整页记录」而不是「页内出现一条」：日期为空时宿主把记录排在
    降序的**末尾**，页内可能混进空日期记录，只看单条会误判。

    ``stop_when`` 存在的理由：整理历史除了统计窗口内的成功率，还要判断
    「最近一次成功整理是多久以前」。如果整个窗口内都没有成功记录，
    光满足 ``stop_before`` 就停下会让 ``idle_hours`` 变成 None——
    而那正是「很久没入库」最该报警的情形。此时必须继续往后找。
    """
    items: List[Any] = []
    page = 1
    while page <= MAX_PAGES:
        try:
            result = fetch(filters, {"page": page, "count": PAGE_SIZE})
        except Exception as err:  # noqa: BLE001 - 宿主版本差异或数据异常都可能抛出
            return items, f"{type(err).__name__}: {err}"
        batch = list(getattr(result, "items", []) or [])
        items.extend(batch)
        total = int(getattr(result, "total", 0) or 0)
        if not batch or len(items) >= total:
            break
        if stop_before is not None and _page_ends_before(batch, stop_before):
            if stop_when is None or stop_when(items):
                break
        page += 1
    return items, None


def _page_ends_before(batch: List[Any], stop_before: datetime) -> bool:
    """
    判断这一页是否已经越过时间窗口（因而按日期降序的后续页只会更早）。

    逐条看日期：只要有一条的日期**不早于** ``stop_before``，就说明窗口内的
    内容还没读完，继续翻页。全部早于窗口、或完全没有日期时返回 True。

    空日期按「已越过」处理：宿主把空日期排在降序末尾，且空日期本来也不会
    被窗口内的统计计入，继续翻页不会得到任何有用数据。

    :param batch: 当前页的记录
    :param stop_before: 时间窗口起点
    :return: 是否可以停止翻页
    """
    for item in batch:
        happened = _parse_dt(getattr(item, "date", None))
        if happened is not None and happened >= stop_before:
            return False
    return True


def collect_subscriptions(window_start: datetime) -> Tuple[Dict[str, Any], List[str]]:
    """
    采集订阅侧的指标：总量、未完成、缺集、停滞。

    注意「停滞」与 ``window_start`` 无关：统计窗口只用于下载/整理的增量口径。
    停滞是按「距离上次更新多久」判断的，若也用窗口过滤，长期没动静的订阅
    反而会被剔除，恰好漏掉最该报警的对象。

    :param window_start: 时间窗口起点（本函数仅保留签名以统一调用方式）
    :return: 指标字典与错误说明列表
    """
    errors: List[str] = []
    data: Dict[str, Any] = {
        "subscribe_total": 0,
        "subscribe_active": 0,
        "subscribe_missing": 0,
        "missing_episodes": 0,
        "subscribe_stalled": [],
    }
    items, error = _paged(query_sdk.list_subscriptions, None)
    if error:
        errors.append(f"订阅列表读取不完整：{error}")
    data["subscribe_total"] = len(items)

    stalled: List[Dict[str, Any]] = []
    for item in items:
        state = str(getattr(item, "state", "") or "")
        lack = int(getattr(item, "lack_episode", 0) or 0)
        if lack > 0:
            data["subscribe_missing"] += 1
            data["missing_episodes"] += lack
        # 宿主用 R 表示订阅中、S 暂停、P 待定，其余视为已完成
        if state not in ("R", "P"):
            continue
        data["subscribe_active"] += 1
        updated = _parse_dt(getattr(item, "last_update", None) or getattr(item, "date", None))
        if updated is None:
            continue
        days = (_now() - updated).total_seconds() / 86400
        # 阈值判断交给告警规则；这里只排除刚刚更新过的订阅
        if days < 1:
            continue
        name = getattr(item, "name", None) or getattr(item, "keyword", None) or "未命名订阅"
        season = getattr(item, "season", None)
        if season is not None and str(getattr(item, "type", "")) == "电视剧":
            name = f"{name} 第{season}季"
        stalled.append({"name": name, "state": state, "days": round(days, 1), "lack": lack})
    # 停滞最久的排在前面，通知里只需展示前若干条
    stalled.sort(key=lambda x: x["days"], reverse=True)
    data["subscribe_stalled"] = stalled
    return data, errors


def collect_downloads(window_start: datetime) -> Tuple[Dict[str, Any], List[str]]:
    """
    采集时间窗口内的下载记录数量。

    :param window_start: 时间窗口起点
    :return: 指标字典与错误说明列表
    """
    errors: List[str] = []
    data: Dict[str, Any] = {"download_recent": 0}
    # 只需要窗口内的记录：宿主按日期降序返回，越过窗口即可停止翻页
    items, error = _paged(query_sdk.list_download_history, None, stop_before=window_start)
    if error:
        errors.append(f"下载历史读取不完整：{error}")
    count = 0
    for item in items:
        happened = _parse_dt(getattr(item, "date", None))
        if happened and happened >= window_start:
            count += 1
    data["download_recent"] = count
    return data, errors


def collect_transfers(window_start: datetime) -> Tuple[Dict[str, Any], List[str]]:
    """
    采集整理记录：窗口内总数、成功率、失败明细与最近成功时间。

    **不能只按窗口提前停**：窗口内可能一条成功记录都没有，而这时
    ``latest_transfer_at`` / ``idle_hours`` 恰恰是最该有的信息（很久没入库）。
    所以额外要求「已经找到过一条成功记录」才允许停止翻页，
    否则继续往后翻，直到读完或到达页数上限。

    :param window_start: 时间窗口起点
    :return: 指标字典与错误说明列表
    """
    errors: List[str] = []
    data: Dict[str, Any] = {
        "transfer_recent": 0,
        "transfer_failed": [],
        "transfer_success_rate": None,
        "latest_transfer_at": None,
        "idle_hours": None,
    }
    items, error = _paged(
        query_sdk.list_transfer_history,
        None,
        stop_before=window_start,
        stop_when=lambda loaded: any(bool(getattr(i, "status", False)) for i in loaded),
    )
    if error:
        errors.append(f"整理历史读取不完整：{error}")

    recent_total = 0
    recent_ok = 0
    failed: List[Dict[str, Any]] = []
    latest: Optional[datetime] = None
    for item in items:
        happened = _parse_dt(getattr(item, "date", None))
        ok = bool(getattr(item, "status", False))
        if ok and (latest is None or (happened and happened > latest)):
            latest = happened
        if not happened or happened < window_start:
            continue
        recent_total += 1
        if ok:
            recent_ok += 1
            continue
        failed.append({
            "title": getattr(item, "title", None) or "未命名",
            "error": (getattr(item, "errmsg", None) or "未记录原因")[:200],
            "path": getattr(item, "src", None) or "",
            "date": _iso(happened),
        })
    failed.sort(key=lambda x: x["date"] or "", reverse=True)
    data["transfer_recent"] = recent_total
    data["transfer_failed"] = failed
    if recent_total:
        data["transfer_success_rate"] = round(recent_ok / recent_total * 100, 1)
    data["latest_transfer_at"] = _iso(latest)
    if latest:
        data["idle_hours"] = round((_now() - latest).total_seconds() / 3600, 1)
    return data, errors


def _probe(instance: Any, mode: str) -> Tuple[bool, str]:
    """
    探测单个服务实例是否可用。

    :param instance: 服务实例
    :param mode: ``mediaserver`` 或 ``downloader``
    :return: 是否可用与失败说明
    """
    if instance is None:
        return False, "实例未创建"
    try:
        if hasattr(instance, "is_inactive") and instance.is_inactive():
            return False, "连接已断开"
        if mode == "downloader" and hasattr(instance, "transfer_info"):
            return (True, "") if instance.transfer_info() else (False, "无法读取任务列表")
        if mode == "mediaserver" and hasattr(instance, "get_user"):
            return (True, "") if instance.get_user() else (False, "无法连接服务器")
        return True, ""
    except Exception as err:  # noqa: BLE001 - 单个服务探测失败不应影响其它服务
        return False, f"{type(err).__name__}: {err}"


def collect_services() -> Tuple[Dict[str, Any], List[str]]:
    """
    采集媒体服务器与下载器的连通性。

    :return: 指标字典与错误说明列表
    """
    errors: List[str] = []
    data: Dict[str, Any] = {"mediaservers": [], "downloaders": []}
    try:
        from app.sdk.services import DownloaderHelper, MediaServerHelper

        try:
            servers = MediaServerHelper().get_services() or {}
            for name, info in servers.items():
                ok, detail = _probe(getattr(info, "instance", None), "mediaserver")
                data["mediaservers"].append({"name": name, "type": getattr(info, "type", ""), "ok": ok, "detail": detail})
        except Exception as err:  # noqa: BLE001
            errors.append(f"媒体服务器探测失败：{type(err).__name__}: {err}")

        try:
            downloaders = DownloaderHelper().get_services() or {}
            for name, info in downloaders.items():
                ok, detail = _probe(getattr(info, "instance", None), "downloader")
                data["downloaders"].append({"name": name, "type": getattr(info, "type", ""), "ok": ok, "detail": detail})
        except Exception as err:  # noqa: BLE001
            errors.append(f"下载器探测失败：{type(err).__name__}: {err}")
    except Exception as err:  # noqa: BLE001 - 宿主未启用对应服务时整体降级
        errors.append(f"服务列表不可用：{type(err).__name__}: {err}")
    return data, errors


def _dir_paths(value: Any) -> List[str]:
    """
    把目录配置中的一个路径字段规范成字符串列表。

    宿主历史上既存过 ``"/media/movies"`` 也存过 ``["/media/a", "/media/b"]``，
    两种写法都要兼容。
    """
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v]
    return [str(value)]


def _disk_device(path: str) -> Optional[str]:
    """
    取路径所在磁盘的设备标识。

    同一块盘上的多个目录必须合并统计，不同盘则不能合并。而「容量相同」
    并不能证明是同一块盘——两块同型号硬盘的容量会完全一致。
    因此优先用 ``st_dev``（设备号）作为标识，取不到时才退回容量。

    :param path: 已存在的路径
    :return: 设备标识，无法获取时返回 None
    """
    try:
        st = os.stat(path)
    except OSError:
        return None
    # Windows 下 st_dev 同样是卷标识，Linux 下是主次设备号，两者都可用来判等
    return f"{st.st_dev}"


def collect_storages(low_percent: float) -> Tuple[Dict[str, Any], List[str]]:
    """
    按本地媒体库与下载目录统计磁盘余量。

    只统计本地存储：网盘容量需要对应存储实例接口，缺失时跳过而不报错。
    目录配置通过宿主公开的 SystemConfigOper 读取，不直接访问 ORM 表。

    :param low_percent: 使用率告警阈值
    :return: 指标字典与错误说明列表
    """
    errors: List[str] = []
    data: Dict[str, Any] = {"storages": []}
    try:
        from app.db.oper.systemconfig import SystemConfigOper
        from app.schemas.types import SystemConfigKey

        confs = SystemConfigOper().get(SystemConfigKey.Directories) or []
    except Exception as err:  # noqa: BLE001
        errors.append(f"目录配置读取失败：{type(err).__name__}: {err}")
        return data, errors

    seen: set[str] = set()
    for conf in confs:
        # 配置可能是 dict 或已解析的对象，两种都兼容
        def field(name: str) -> Any:
            return conf.get(name) if isinstance(conf, dict) else getattr(conf, name, None)

        if str(field("storage") or "local") != "local":
            continue
        name = str(field("name") or "未命名目录")
        for attr in ("library_path", "download_path"):
            for raw in _dir_paths(field(attr)):
                path = Path(raw)
                # 逐级上溯到存在的目录，目录尚未创建时也能统计所在磁盘
                while not path.exists() and path.parent != path:
                    path = path.parent
                key = str(path)
                if key in seen or not path.exists():
                    continue
                seen.add(key)
                try:
                    usage = shutil.disk_usage(key)
                except OSError as err:
                    errors.append(f"磁盘信息读取失败（{key}）：{err}")
                    continue
                if usage.total <= 0:
                    continue
                percent = round(usage.used / usage.total * 100, 1)
                data["storages"].append({
                    "name": f"{name} / {key}",
                    "percent": percent,
                    "free": round(usage.free / (1024 ** 3), 1),
                    "total": round(usage.total / (1024 ** 3), 1),
                    "low": percent >= low_percent,
                    # 设备标识：同盘的多个目录据此归并，容量相同不代表同一块盘
                    "device": _disk_device(key),
                })
    # 使用率高的排在前面
    data["storages"].sort(key=lambda x: x["percent"], reverse=True)
    return data, errors


def build_snapshot(window_hours: int, low_percent: float) -> Snapshot:
    """
    执行一次完整采集。

    :param window_hours: 统计时间窗口（小时）
    :param low_percent: 磁盘使用率告警阈值
    :return: 合并后的采集快照
    """
    window_start = _now() - timedelta(hours=max(1, window_hours))
    snapshot = Snapshot(collected_at=_iso(_now()) or "")

    for collector in (collect_subscriptions,):
        payload, errors = collector(window_start)
        for key, value in payload.items():
            setattr(snapshot, key, value)
        snapshot.errors.extend(errors)

    for collector in (collect_downloads, collect_transfers):
        payload, errors = collector(window_start)
        for key, value in payload.items():
            setattr(snapshot, key, value)
        snapshot.errors.extend(errors)

    payload, errors = collect_services()
    for key, value in payload.items():
        setattr(snapshot, key, value)
    snapshot.errors.extend(errors)

    payload, errors = collect_storages(low_percent)
    for key, value in payload.items():
        setattr(snapshot, key, value)
    snapshot.errors.extend(errors)

    logger.debug(f"影库体检：采集完成，订阅 {snapshot.subscribe_total} 条，窗口内整理 {snapshot.transfer_recent} 次")
    return snapshot
