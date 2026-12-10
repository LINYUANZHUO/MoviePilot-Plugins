"""
插件内部的数据结构与枚举。

这些模型只用于插件自身计算与序列化，不对外暴露宿主 ORM 或业务对象。
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class AlertLevel(str, Enum):
    """异常哨兵的严重级别，用于排序与标题着色。"""

    # 需要人工介入
    CRITICAL = "critical"
    # 建议关注
    WARNING = "warning"
    # 仅供参考
    INFO = "info"

    @property
    def label(self) -> str:
        """返回中文展示名。"""
        return {
            AlertLevel.CRITICAL: "严重",
            AlertLevel.WARNING: "注意",
            AlertLevel.INFO: "提示",
        }[self]


class AlertKind(str, Enum):
    """异常类型；每个类型对应一条独立的检查规则。"""

    # 订阅长期无进展
    SUBSCRIBE_STALLED = "subscribe_stalled"
    # 订阅缺集未补齐
    SUBSCRIBE_MISSING = "subscribe_missing"
    # 整理失败
    TRANSFER_FAILED = "transfer_failed"
    # 整理失败反复重试仍未成功
    TRANSFER_REPEATED = "transfer_repeated"
    # 媒体服务器未连接或刷新异常
    MEDIASERVER_DOWN = "mediaserver_down"
    # 下载器不可用
    DOWNLOADER_DOWN = "downloader_down"
    # 磁盘/存储余量不足
    STORAGE_LOW = "storage_low"
    # 长时间无任何新入库
    LIBRARY_IDLE = "library_idle"

    @property
    def label(self) -> str:
        """返回中文展示名。"""
        return {
            AlertKind.SUBSCRIBE_STALLED: "订阅停滞",
            AlertKind.SUBSCRIBE_MISSING: "订阅缺集",
            AlertKind.TRANSFER_FAILED: "整理失败",
            AlertKind.TRANSFER_REPEATED: "反复失败",
            AlertKind.MEDIASERVER_DOWN: "媒体服务器异常",
            AlertKind.DOWNLOADER_DOWN: "下载器异常",
            AlertKind.STORAGE_LOW: "存储余量不足",
            AlertKind.LIBRARY_IDLE: "入库停滞",
        }[self]


class Alert(BaseModel):
    """一条异常记录，可用于通知、详情页与智能助手回答。"""

    kind: AlertKind = Field(description="异常类型")
    level: AlertLevel = Field(description="严重级别")
    title: str = Field(description="一句话标题，用于列表和通知")
    detail: str = Field(default="", description="补充说明，含具体数字或原因")
    # 相同 dedupe_key 的异常在冷却窗口内只通知一次（冷却由 dedupe.NotifyState 实现，
    # 宿主并不消费这个字段）
    dedupe_key: str = Field(default="", description="去重键")
    hint: str = Field(default="", description="去哪处理、怎么处理的一句话建议")

    def to_line(self) -> str:
        """
        渲染为通知正文中的一条。

        ``detail`` 是多行文本（``alerts.py`` 里用 ``\\n`` 拼出来的并列事实，
        例如「某剧：权限拒绝」逐条一行）。**每一行都要单独缩进**：
        只给首行加前缀时，后续行会顶格显示，读者看到的是

            [严重] 8 个订阅超过 7 天无进展，疑似订阅源整体失效
                剧集0：10 天无更新，仍缺 3 集
            剧集1：11 天无更新，仍缺 3 集      ← 顶格，像是另一条独立的告警
            另有 3 条未列出                    ← 「另有」也顶格，脱离了上文

        纯文本渠道没有缩进层级、没有项目符号，缩进是唯一的从属信号。
        所以这里按行拆分再逐行加前缀，而不是给整段加一次。
        """
        text = f"[{self.level.label}] {self.title}"
        if not self.detail:
            return text
        rows = [row for row in str(self.detail).splitlines() if row.strip()]
        return "\n".join([text] + [f"    {row}" for row in rows])


class Snapshot(BaseModel):
    """一次巡检采集到的原始指标，是摘要与异常判断的唯一数据来源。"""

    collected_at: str = Field(description="采集时间")
    # 订阅
    subscribe_total: int = Field(default=0, description="订阅总数")
    subscribe_active: int = Field(default=0, description="未完成订阅数")
    subscribe_missing: int = Field(default=0, description="存在缺集的订阅数")
    missing_episodes: int = Field(default=0, description="缺失集数合计")
    subscribe_stalled: List[Dict[str, Any]] = Field(
        default_factory=list, description="长期无更新的订阅，含 name/state/days"
    )
    # 下载与整理
    download_recent: int = Field(default=0, description="时间窗内下载记录数")
    transfer_recent: int = Field(default=0, description="时间窗内整理记录数")
    transfer_failed: List[Dict[str, Any]] = Field(
        default_factory=list, description="时间窗内整理失败的记录"
    )
    transfer_success_rate: Optional[float] = Field(
        default=None, description="时间窗内整理成功率，无记录时为 None"
    )
    # 服务可用性
    mediaservers: List[Dict[str, Any]] = Field(
        default_factory=list, description="媒体服务器连通性，含 name/ok/detail"
    )
    downloaders: List[Dict[str, Any]] = Field(
        default_factory=list, description="下载器连通性，含 name/ok/detail"
    )
    # 存储
    storages: List[Dict[str, Any]] = Field(
        default_factory=list, description="存储余量，含 name/percent/free"
    )
    # 最近入库
    latest_transfer_at: Optional[str] = Field(default=None, description="最近一次整理成功的时间")
    idle_hours: Optional[float] = Field(default=None, description="距最近一次成功整理的小时数")
    # 采集过程中的非致命错误，随通知一起展示便于排查
    errors: List[str] = Field(default_factory=list, description="采集过程中的降级错误")


class Report(BaseModel):
    """一次巡检的完整结论：指标 + 异常 + 摘要文本。"""

    snapshot: Snapshot = Field(description="采集到的原始指标")
    alerts: List[Alert] = Field(default_factory=list, description="按严重级别排序的异常")
    summary: str = Field(default="", description="用于通知正文的多行摘要")
    ai_summary: Optional[str] = Field(default=None, description="模型生成的解读，未启用时为 None")
