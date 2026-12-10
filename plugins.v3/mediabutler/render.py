"""
摘要渲染：把快照与告警排成人类可读的文本块。

两条输出通道：

1. 纯文本 ``summary``：所有渠道都能渲染，作为兜底正文。
2. 结构化 ``NotificationContent``：宿主按渠道能力排版（微信卡片、Telegram 富文本等），
   纯文本仍是这些渠道中不支持富文本时的回退。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .alerts import health_label
from .models import Alert, Snapshot


def _fmt_count(value: int) -> str:
    """数字为空时显示 0，避免正文出现 None。"""
    return str(value or 0)


# 单条通知最多列出的告警条数。
#
# **必须两条渠道共用同一个值**：``build_summary``（纯文本）与
# ``build_rich_content``（富文本）是同一个结论的两种排版，不是两个结论。
# 曾经一处用默认参数 6、一处写死 8，10 项异常时支持富文本的渠道看到 8 条、
# 纯文本渠道看到 6 条——用户换个通知渠道，看到的异常范围就变了，而两边
# 都「看起来正常」，只有并排比较才看得出来。
#
# 取值 6 是实测结论：320px 窄屏下 6 条告警 ≈ 1 屏多一点，再长就得滑很久。
DEFAULT_MAX_ALERTS = 6


def build_summary(snapshot: Snapshot, alerts: List[Alert], score: int,
                  max_alerts: int = DEFAULT_MAX_ALERTS) -> str:
    """
    生成纯文本摘要正文。

    :param snapshot: 采集快照
    :param alerts: 已判定的告警
    :param score: 健康分
    :param max_alerts: 正文中最多列出的告警条数
    :return: 多行文本
    """
    lines: List[str] = [
        f"健康分：{score}/100（{health_label(score)}）",
        "",
        "【概览】",
        f"订阅：{_fmt_count(snapshot.subscribe_total)} 个"
        f"，进行中 {_fmt_count(snapshot.subscribe_active)} 个"
        + (f"，缺 {snapshot.missing_episodes} 集" if snapshot.missing_episodes else ""),
        f"近 {snapshot.transfer_recent} 次整理"
        + (f"，成功率 {snapshot.transfer_success_rate}%" if snapshot.transfer_success_rate is not None else "")
        + f"，下载 {_fmt_count(snapshot.download_recent)} 条",
    ]
    if snapshot.latest_transfer_at:
        lines.append(f"最近入库：{snapshot.latest_transfer_at}")

    if snapshot.storages:
        # 只展示使用率最高的两个目录，避免移动端正文过长
        tops = snapshot.storages[:2]
        lines.append("存储：" + "；".join(f"{s['name']} 已用 {s['percent']}%" for s in tops))

    if alerts:
        lines.append("")
        lines.append(f"【异常 {len(alerts)} 项】")
        for alert in alerts[:max_alerts]:
            lines.append(alert.to_line())
        if len(alerts) > max_alerts:
            lines.append(f"……另有 {len(alerts) - max_alerts} 项，详见插件页")
    else:
        lines.append("")
        lines.append("【异常】无")

    if snapshot.errors:
        lines.append("")
        lines.append("【采集提示】")
        lines.extend(f"- {err}" for err in snapshot.errors[:3])

    return "\n".join(lines)


def build_rich_content(snapshot: Snapshot, alerts: List[Alert], score: int) -> Any:
    """
    构造渠道无关的结构化通知。

    宿主未提供该能力（旧版本）时返回 None，由调用方退回纯文本。

    :return: NotificationContent 实例或 None
    """
    try:
        from app.schemas.message import NotificationBlock, NotificationContent
    except Exception:  # noqa: BLE001 - 旧版本没有富通知结构
        return None

    blocks: List[NotificationBlock] = [
        NotificationBlock(
            title=f"健康分 {score}/100 · {health_label(score)}",
            text=f"订阅 {snapshot.subscribe_total} 个（进行中 {snapshot.subscribe_active}）"
                 f"，缺 {snapshot.missing_episodes} 集\n"
                 f"近 {snapshot.transfer_recent} 次整理"
                 + (f"，成功率 {snapshot.transfer_success_rate}%" if snapshot.transfer_success_rate is not None else "")
                 + f"，下载 {snapshot.download_recent} 条",
        )
    ]
    if snapshot.latest_transfer_at:
        blocks.append(NotificationBlock(title="最近入库", text=snapshot.latest_transfer_at))
    if snapshot.storages:
        blocks.append(NotificationBlock(
            title="存储余量",
            text="\n".join(
                f"{s['name']}：{s['percent']}%（剩 {s['free']} GB）" for s in snapshot.storages[:3]
            ),
        ))
    for alert in alerts[:DEFAULT_MAX_ALERTS]:
        blocks.append(NotificationBlock(title=f"[{alert.level.label}] {alert.title}", text=alert.detail or None))
    if alerts:
        blocks.append(NotificationBlock(title="", text=f"共 {len(alerts)} 项异常，更多详情见插件页"))
    return NotificationContent(title="影库体检日报", blocks=blocks)


def build_query_answer(snapshot: Snapshot, alerts: List[Alert], score: int,
                       scope: str, trend: Optional[Dict[str, Any]] = None) -> str:
    """
    为智能助手构造回答文本。

    与通知正文的区别：这里可以说得更直接，并按用户问的侧重点裁剪内容。

    :param scope: ``overview`` 概览、``alert`` 只看异常、``storage`` 只看存储
    :param trend: 趋势信息，含 ``delta``/``average``/``count``；None 表示无历史
    :return: 回答文本
    """
    if scope == "alert":
        if not alerts:
            return f"当前没有发现异常，健康分 {score}/100。"
        return f"当前有 {len(alerts)} 项需要关注：\n" + "\n".join(a.to_line() for a in alerts)
    if scope == "storage":
        if not snapshot.storages:
            return "没有读取到本地存储信息，可能是目录都配置在网盘上。"
        return "磁盘余量：\n" + "\n".join(
            f"{s['name']}：已用 {s['percent']}%，剩余 {s['free']} GB / {s['total']} GB"
            + ("（偏紧）" if s.get("low") else "")
            for s in snapshot.storages
        )
    text = build_summary(snapshot, alerts, score)
    # 概览里补一句趋势：用户问「最近怎么样」时，「比上次低 33 分」比孤零零的
    # 「62 分」有用得多——它能立刻说明是刚出事还是一直如此
    line = _trend_line(trend)
    if line:
        text = f"{text}\n\n【趋势】{line}"
    return text


def _trend_line(trend: Optional[Dict[str, Any]]) -> Optional[str]:
    """
    把趋势信息写成一句话；历史不足时返回 None。

    只在有两次以上记录时说话：只有一条就说「持平」会让人以为趋势稳定，
    而实际上我们根本不知道上一次是多少。
    """
    if not trend or trend.get("delta") is None:
        return None
    delta = int(trend["delta"])
    if delta > 0:
        head = f"比上次高 {delta} 分"
    elif delta < 0:
        head = f"比上次低 {abs(delta)} 分"
    else:
        head = "与上次持平"
    count = trend.get("count")
    average = trend.get("average")
    if count and average is not None:
        return f"{head}，最近 {count} 次平均 {average} 分"
    return head
