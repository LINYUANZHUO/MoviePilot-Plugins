"""
异常判定：把采集到的指标变成可执行、可去重的告警列表。

判定规则与阈值全部由配置驱动，插件不内置主观标准。

每条告警都带 ``dedupe_key``，但**宿主的通知链路并不消费它**——MoviePilot
源码里 ``grep -rn "dedupe_key" app/`` 零命中，``post_message`` 只取
title/text/rich_content。冷却完全由插件自己实现，见 ``dedupe.NotifyState``。
这里不要写「宿主会去重」之类的注释：那会让人以为重复通知不用管。
"""

from __future__ import annotations

from typing import Any, Dict, List

from .models import Alert, AlertKind, AlertLevel, Snapshot

# 同一条失败最多展示的条数，避免通知过长
MAX_FAILED_LINES = 5
# 最多展示的停滞订阅数
MAX_STALLED_LINES = 5

# 量级升级阈值：1 个和 20 个不该同样处理。
# 磁盘已经做过同样的示范（>=95% 从 warning 升 critical），这里把同一条原则
# 用到其它规则上：数量大到一定程度，说明不是个别意外而是系统性问题。
MANY_STALLED = 5
MANY_FAILED = 10
MANY_MISSING = 10


def _as_number(value: Any, default: float) -> float:
    """
    把配置值转成数值，缺省时回落默认。

    这里不能用 ``options.get(key) or default`` 的写法：那会把合法的 0 也当成"未配置"
    而替换成默认值，导致用户填的 0 静默失效。只有 None 与空串才算未配置。
    """
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class AlertRules:
    """按配置阈值把快照转换为告警列表。"""

    def __init__(self, options: Dict[str, Any]) -> None:
        """
        :param options: 判定相关配置项，缺省时使用保守默认值
        """
        # 停滞天数没有"关闭"语义，0 无意义，最低按 1 天处理
        self.stalled_days = max(1.0, _as_number(options.get("stalled_days"), 7.0))
        # 入库间隔与反复失败次数用 0 表示"不检测"，必须保留用户填的 0
        self.idle_hours = max(0.0, _as_number(options.get("idle_hours"), 0.0))
        self.repeat_failures = int(max(0.0, _as_number(options.get("repeat_failures"), 0.0)))
        self.warn_missing = bool(options.get("warn_missing", True))
        self.warn_service = bool(options.get("warn_service", True))
        self.warn_storage = bool(options.get("warn_storage", True))

    # ------------------------------------------------------------------
    # 单项判定
    # ------------------------------------------------------------------

    def _subscription_alerts(self, snapshot: Snapshot) -> List[Alert]:
        """订阅停滞与缺集。"""
        alerts: List[Alert] = []
        stalled = [s for s in snapshot.subscribe_stalled if s.get("days", 0) >= self.stalled_days]
        if stalled:
            lines = [
                f"{s['name']}：{s['days']} 天无更新" + (f"，仍缺 {s['lack']} 集" if s.get("lack") else "")
                for s in stalled[:MAX_STALLED_LINES]
            ]
            more = f"\n另有 {len(stalled) - MAX_STALLED_LINES} 条未列出" if len(stalled) > MAX_STALLED_LINES else ""
            # 大面积停滞说明不是个别资源下架，而是订阅源或站点出了问题，
            # 这跟「一两部下不到」需要完全不同的处置力度
            if len(stalled) >= MANY_STALLED:
                level = AlertLevel.CRITICAL
                title = f"{len(stalled)} 个订阅超过 {self.stalled_days:g} 天无进展，疑似订阅源整体失效"
            else:
                level = AlertLevel.WARNING
                title = f"{len(stalled)} 个订阅超过 {self.stalled_days:g} 天无进展"
            alerts.append(Alert(
                kind=AlertKind.SUBSCRIBE_STALLED,
                level=level,
                title=title,
                detail="\n".join(lines) + more,
                dedupe_key="subscribe_stalled",
                hint="到「订阅」页看这几部是否还能搜到资源；长期无源可考虑取消订阅",
            ))
        if self.warn_missing and snapshot.subscribe_missing:
            many = snapshot.missing_episodes >= MANY_MISSING
            alerts.append(Alert(
                kind=AlertKind.SUBSCRIBE_MISSING,
                # 缺集本身是常态（在追的剧永远缺最新一集），量大才值得注意
                level=AlertLevel.WARNING if many else AlertLevel.INFO,
                title=f"{snapshot.subscribe_missing} 个订阅共缺 {snapshot.missing_episodes} 集"
                + ("，缺口偏大" if many else ""),
                detail="订阅尚未补齐，可等自动检索或手动干预。",
                dedupe_key="subscribe_missing",
                hint="无需处理，宿主会按订阅设置自动检索；急用可到「订阅」页手动搜索",
            ))
        return alerts

    def _transfer_alerts(self, snapshot: Snapshot) -> List[Alert]:
        """整理失败与最近入库停滞。"""
        alerts: List[Alert] = []
        failed = snapshot.transfer_failed
        if failed:
            # 同名媒体重复失败说明不是偶发问题，单独升级为严重
            counter: Dict[str, int] = {}
            for item in failed:
                counter[item["title"]] = counter.get(item["title"], 0) + 1
            repeated = {k: v for k, v in counter.items() if self.repeat_failures and v >= self.repeat_failures}
            lines = [f"{i['title']}：{i['error']}" for i in failed[:MAX_FAILED_LINES]]
            more = f"\n另有 {len(failed) - MAX_FAILED_LINES} 条未列出" if len(failed) > MAX_FAILED_LINES else ""
            # 零散几条失败是偶发（某个源失效、某个文件权限不对）；
            # 一次十几条失败几乎一定是系统性的（路径配错、密码过期、磁盘满）
            many = len(failed) >= MANY_FAILED
            alerts.append(Alert(
                kind=AlertKind.TRANSFER_FAILED,
                level=AlertLevel.CRITICAL if many else AlertLevel.WARNING,
                title=f"有 {len(failed)} 条整理记录失败" + ("，疑似系统性问题" if many else ""),
                detail="\n".join(lines) + more,
                dedupe_key="transfer_failed",
                hint="到「历史记录 → 整理记录」看失败原因，多为权限、路径或命名识别问题",
            ))
            if repeated:
                top = sorted(repeated.items(), key=lambda x: x[1], reverse=True)[:3]
                alerts.append(Alert(
                    kind=AlertKind.TRANSFER_REPEATED,
                    level=AlertLevel.CRITICAL,
                    title=f"{len(repeated)} 部媒体反复整理失败",
                    detail="\n".join(f"{name}：{count} 次" for name, count in top),
                    dedupe_key="transfer_repeated",
                    hint="同一条反复失败通常是命名或目录权限问题，建议到「历史记录 → 整理记录」查看详细报错",
                ))
        if self.idle_hours and snapshot.idle_hours is not None and snapshot.idle_hours >= self.idle_hours:
            alerts.append(Alert(
                kind=AlertKind.LIBRARY_IDLE,
                level=AlertLevel.WARNING,
                title=f"已 {snapshot.idle_hours:g} 小时没有新的入库",
                detail=f"最近一次成功整理：{snapshot.latest_transfer_at or '无记录'}",
                dedupe_key="library_idle",
                hint="检查订阅是否有新集、下载器是否在线；若确实没有新内容可忽略",
            ))
        return alerts

    def _service_alerts(self, snapshot: Snapshot) -> List[Alert]:
        """媒体服务器与下载器不可用。"""
        alerts: List[Alert] = []
        if not self.warn_service:
            return alerts
        down_servers = [s for s in snapshot.mediaservers if not s.get("ok")]
        if down_servers:
            alerts.append(Alert(
                kind=AlertKind.MEDIASERVER_DOWN,
                level=AlertLevel.CRITICAL,
                title=f"{len(down_servers)} 个媒体服务器不可用",
                detail="\n".join(f"{s['name']}：{s.get('detail') or '无响应'}" for s in down_servers),
                dedupe_key="mediaserver_down",
                hint="到「设置 → 媒体服务器」检查地址、密钥与服务端是否在线",
            ))
        down_downloaders = [d for d in snapshot.downloaders if not d.get("ok")]
        if down_downloaders:
            # 下载器断开会让整条自动化链路停摆，按严重级别提示
            alerts.append(Alert(
                kind=AlertKind.DOWNLOADER_DOWN,
                level=AlertLevel.CRITICAL,
                title=f"{len(down_downloaders)} 个下载器不可用",
                detail="\n".join(f"{d['name']}：{d.get('detail') or '无响应'}" for d in down_downloaders),
                dedupe_key="downloader_down",
                hint="到「设置 → 下载器」检查地址与密码，下载器离线会让整条自动化停摆",
            ))
        return alerts

    def _storage_alerts(self, snapshot: Snapshot) -> List[Alert]:
        """
        磁盘余量不足。

        采集结果是一个目录一条，但同一块盘上的「已刮削」「下载」两个目录共享容量，
        逐目录报告会把 3 块盘说成 6 个问题，用户按数字去处理会白忙一遍。
        这里按 ``total`` 归并成盘级结论，明细行仍保留每个目录的使用率。
        """
        if not self.warn_storage:
            return []
        low = [s for s in snapshot.storages if s.get("low")]
        if not low:
            return []
        # 用设备号归并；缺失时退回容量。容量相同的两块盘不能被错并，
        # 因此采集阶段必须写入 device，见 collector._disk_device。
        disks: Dict[str, List[Dict[str, Any]]] = {}
        for item in low:
            device = item.get("device")
            key = f"dev:{device}" if device else f"total:{item.get('total') or item.get('name') or ''}"
            disks.setdefault(key, []).append(item)
        lines = []
        for items in sorted(disks.values(), key=lambda g: max(i["percent"] for i in g), reverse=True):
            worst = max(items, key=lambda i: i["percent"])
            disk = str(worst.get("name") or "").split(" / ")[0]
            lines.append(
                f"{disk}：已用 {worst['percent']}%，剩余 {worst['free']} GB / {worst['total']} GB"
                + (f"（{len(items)} 个目录）" if len(items) > 1 else "")
            )
        return [Alert(
            kind=AlertKind.STORAGE_LOW,
            level=AlertLevel.CRITICAL if any(s["percent"] >= 95 for s in low) else AlertLevel.WARNING,
            title=f"{len(disks)} 块磁盘剩余空间不足",
            detail="\n".join(lines),
            dedupe_key="storage_low",
            hint="到「设置 → 目录」确认路径对应哪块盘，清理或迁移后本项会自动消失",
        )]

    # ------------------------------------------------------------------
    # 汇总
    # ------------------------------------------------------------------

    def evaluate(self, snapshot: Snapshot) -> List[Alert]:
        """
        执行全部规则并按严重级别排序。

        :param snapshot: 一次采集的结果
        :return: 排序后的告警列表
        """
        alerts = (
            self._service_alerts(snapshot)
            + self._storage_alerts(snapshot)
            + self._transfer_alerts(snapshot)
            + self._subscription_alerts(snapshot)
        )
        order = {AlertLevel.CRITICAL: 0, AlertLevel.WARNING: 1, AlertLevel.INFO: 2}
        alerts.sort(key=lambda a: order.get(a.level, 3))
        return alerts


def data_is_unreadable(snapshot: Snapshot) -> bool:
    """
    三项核心指标是否一个都没读到，**不看采集错误**。

    这是「我们什么都没看到」的判据本体，与「要不要给用户提示」分开：

    - 打分要用它。读不到数据就必须压低可信度，哪怕采集过程一条错误都没报
      （读到一个空的库，和读失败，用户看到的结果都一样是 0）。
    - 页面提示不用它。页面上有显式错误时会单独列出「部分数据未能读取」，
      再叠一句「数据可能不完整」是同一件事说两遍。

    **为什么必须与 ``data_is_incomplete`` 分开**：这两个判据看起来只差一个
    ``not snapshot.errors``，方向却是相反的。曾经健康分直接复用
    ``data_is_incomplete``，结果是「三类数据全读不到 + 采集报错」得 97 分
    「运行良好」，而没有报错的同样空数据反而是 60 分——**读数据真的失败了
    比读到了但库里是空的得分更高**，最该警惕的情形拿到了最乐观的结论。

    :param snapshot: 采集快照
    :return: 是否三项都没读到
    """
    return (
        (snapshot.subscribe_total or 0) == 0
        and (snapshot.transfer_recent or 0) == 0
        and (snapshot.download_recent or 0) == 0
    )


def data_is_incomplete(snapshot: Snapshot) -> bool:
    """
    是否应在页面上提示「本次数据可能不完整」。

    三项全为 0 **且没有采集错误**时判为不完整——这通常意味着 MoviePilot 的
    相应数据源读不到，而不是「库里真的一切正常」。有错误时由错误提示负责，
    不再重复说「可能不完整」。

    注意这个判据只服务**页面提示**。打分必须用 ``data_is_unreadable``：
    它的 ``not snapshot.errors`` 条件会让「采集真的失败了」漏过封顶，
    反而给出最乐观的分数。

    判据放在 alerts 里而不是 page 里：健康分与详情页都要用它，
    两处各写一份迟早会不一致。``page.data_is_incomplete`` 保留为兼容入口。

    :param snapshot: 采集快照
    :return: 是否应视为数据缺失
    """
    return data_is_unreadable(snapshot) and not snapshot.errors


def health_score(snapshot: Snapshot, alerts: List[Alert]) -> int:
    """
    计算 0-100 的健康分，用于详情页与通知标题的直观呈现。

    扣分只依赖已判定的告警，保证同一份数据得出的分数稳定可复现。

    **数据读不到时不给满分**：三项指标全为 0 通常意味着读不到数据，此时若显示
    「100 分 · 运行良好」，用户会以为一切安好，而实际上我们什么都没看到。
    这类「假的好消息」比明确报错更伤信任，因此封顶到 60（落在「存在明显问题」
    区间），让分数与页面上「数据可能不完整」的警告保持一致。

    用 ``data_is_unreadable`` 而不是 ``data_is_incomplete``：后者的
    ``not snapshot.errors`` 条件会让「读失败且有报错」这种最该警惕的情形漏过
    封顶。打分关心「看见了什么」，不关心「有没有一并报错」。

    :param snapshot: 采集快照
    :param alerts: 已判定的告警
    :return: 健康分
    """
    score = 100
    for alert in alerts:
        score -= {AlertLevel.CRITICAL: 25, AlertLevel.WARNING: 10, AlertLevel.INFO: 2}.get(alert.level, 2)
    # 采集失败说明数据不完整，本身也应降低可信度
    score -= min(len(snapshot.errors), 3) * 3
    if data_is_unreadable(snapshot):
        # 不直接判 0：磁盘余量这类指标仍可能是真的，所以只封顶不归零
        score = min(score, 60)
    return max(0, min(100, score))


def health_label(score: int) -> str:
    """把分数翻译成一句话状态。"""
    if score >= 90:
        return "运行良好"
    if score >= 70:
        return "基本正常，有需关注项"
    if score >= 50:
        return "存在明显问题"
    return "需要立即处理"
