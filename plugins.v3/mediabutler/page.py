"""
Vuetify JSON 页面：配置表单、详情页与仪表板。

约束（宿主渲染器实际行为）：

1. ``get_form()`` 返回 ``[页面 JSON, 默认配置字典]``，字段用 ``props.model`` 绑定模型键。
2. 条件显示用 ``props.show``，值为对模型的表达式。
3. 表格使用原生 ``VTable`` + ``thead/tbody/tr/td``，不使用 ``VDataTable``（需要额外 headers 绑定）。
4. 所有文本都是纯字符串，不注入 HTML。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .alerts import health_label
from .models import Alert, AlertKind, AlertLevel, Report, Snapshot

# 详情页每类告警最多展示条数
MAX_ROWS = 20
# 页面内按钮调用插件 API 时使用的默认插件 ID（虚拟分身会覆盖）
DEFAULT_PLUGIN_ID = "MediaButler"

_LEVEL_COLORS = {
    AlertLevel.CRITICAL: "error",
    AlertLevel.WARNING: "warning",
    AlertLevel.INFO: "info",
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "notify": True,
    "cron": "0 9 * * *",
    "window_hours": 24,
    "only_when_abnormal": True,
    "stalled_days": 7,
    "idle_hours": 0,
    "repeat_failures": 3,
    "storage_warn_percent": 90,
    "warn_missing": True,
    "warn_service": True,
    "warn_storage": True,
    "use_ai": True,
    "rich_text": True,
    "score_emoji": True,
}


def _col(content: List[dict], **props: Any) -> dict:
    """生成栅格列。"""
    return {"component": "VCol", "props": props or {"cols": 12}, "content": content}


def _row(*cols: dict) -> dict:
    """生成栅格行。"""
    return {"component": "VRow", "content": list(cols)}


def _switch(model: str, label: str, hint: str = "", md: int = 4, show: Optional[str] = None) -> dict:
    """生成开关字段列。"""
    props: Dict[str, Any] = {"model": model, "label": label}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show:
        props["show"] = show
    return _col([{"component": "VSwitch", "props": props}], cols=12, md=md)


def _number(model: str, label: str, hint: str = "", md: int = 4,
            show: Optional[str] = None, **extra: Any) -> dict:
    """生成数字输入列。"""
    props: Dict[str, Any] = {"model": model, "label": label, "type": "number", **extra}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show:
        props["show"] = show
    return _col([{"component": "VTextField", "props": props}], cols=12, md=md)


def _section(title: str) -> dict:
    """生成分组标题。"""
    return {
        "component": "div",
        "props": {"class": "text-subtitle-2 font-weight-bold mt-3 mb-1"},
        "text": title,
    }


def build_form() -> List[dict]:
    """返回配置页面的 Vuetify JSON。"""
    return [{
        "component": "VForm",
        "content": [
            _row(
                _switch("enabled", "启用插件"),
                _switch("notify", "发送通知", "关闭后只更新详情页，不推送消息"),
                _switch("only_when_abnormal", "仅异常时通知", "全部正常时不发消息，减少打扰"),
            ),
            _row(
                _col([{
                    "component": "VCronField",
                    "props": {
                        "model": "cron",
                        "label": "巡检周期",
                        "placeholder": "5 位 cron 表达式，如 0 9 * * *",
                        "hint": "默认每天早上 9 点巡检一次",
                        "persistent-hint": True,
                    },
                }], cols=12, md=6),
                _number("window_hours", "统计窗口（小时）", "整理成功率、下载量按此窗口统计", md=3),
                _number("stalled_days", "订阅停滞阈值（天）", "超过该天数无更新即告警", md=3),
            ),
            _section("异常判定"),
            _row(
                _number("idle_hours", "入库停滞阈值（小时）", "填 0 关闭该检查", md=3),
                _number("repeat_failures", "反复失败次数", "同一媒体失败达到该次数升级为严重，填 0 关闭", md=3),
                _number("storage_warn_percent", "磁盘告警阈值（%）", "使用率超过该值即告警", md=3),
                _switch("warn_missing", "提示订阅缺集", md=3),
            ),
            _row(
                _switch("warn_service", "检查服务连通性", "媒体服务器与下载器不可用时告警"),
                _switch("warn_storage", "检查磁盘余量", "仅统计本地目录"),
                _switch("rich_text", "使用结构化通知", "支持富文本的渠道显示为卡片，不支持时自动回退纯文本"),
            ),
            _section("AI 解读"),
            _row(
                _switch("use_ai", "启用 AI 解读", "需要系统已开启智能助手并配置模型；不可用时自动回退"),
                _switch("score_emoji", "标题显示状态图标", "在通知标题前加 ✅ / ⚠️ / ❌"),
            ),
            _row(_col([{
                "component": "VAlert",
                "props": {
                    "type": "info",
                    "variant": "tonal",
                    "density": "compact",
                    "text": "插件只读取 MoviePilot 已有的订阅、下载、整理与目录数据，不修改任何媒体文件、不触发下载。",
                },
            }], cols=12)),
        ],
    }]


def _run_button(plugin_id: str = DEFAULT_PLUGIN_ID) -> dict:
    """
    生成「立即巡检」按钮。

    宿主把按钮事件声明为 ``events.click``，由前端按 api/method/params 直接发起请求，
    不识别 React 风格的 onClick。plugin_id 必须传入运行实例 ID，否则虚拟分身的
    按钮会打到源插件的接口上。
    """
    return {
        "component": "VBtn",
        "props": {"size": "small", "class": "mt-3", "color": "primary", "variant": "tonal"},
        "text": "立即巡检",
        "events": {"click": {"api": f"plugin/{plugin_id}/run", "method": "post", "params": {}}},
    }


def _score_color(score: int) -> str:
    """健康分对应的颜色。"""
    if score >= 90:
        return "success"
    if score >= 70:
        return "warning"
    return "error"


def _alert_table(alerts: List[Alert]) -> dict:
    """生成告警表格。"""
    rows = [{
        "component": "tr",
        "content": [
            {
                "component": "td",
                "props": {"class": "text-no-wrap"},
                "content": [{
                    "component": "VChip",
                    "props": {"size": "x-small", "color": _LEVEL_COLORS.get(a.level, "grey")},
                    "text": a.level.label,
                }],
            },
            {
                "component": "td",
                "content": [
                    {"component": "div", "props": {"class": "font-weight-medium"}, "text": a.title},
                    *[{"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": line}
                      for line in (a.detail or "").splitlines() if line][:6],
                ],
            },
        ],
    } for a in alerts[:MAX_ROWS]]
    return {
        "component": "VTable",
        "props": {"density": "compact", "hover": True},
        "content": [
            {
                "component": "thead",
                "content": [{
                    "component": "tr",
                    "content": [
                        {"component": "th", "text": "级别", "props": {"class": "text-no-wrap"}},
                        {"component": "th", "text": "问题"},
                    ],
                }],
            },
            {"component": "tbody", "content": rows},
        ],
    }


def _storage_table(snapshot: Snapshot) -> dict:
    """生成存储余量表格。"""
    rows = [{
        "component": "tr",
        "content": [
            {"component": "td", "text": s["name"]},
            {
                "component": "td",
                "props": {"class": "text-no-wrap"},
                "content": [
                    {
                        "component": "VChip",
                        "props": {
                            "size": "x-small",
                            "color": "error" if s["percent"] >= 95 else ("warning" if s.get("low") else "success"),
                            "variant": "tonal",
                        },
                        "text": f"{s['percent']}%",
                    },
                    {"component": "span", "props": {"class": "ms-2 text-caption"}, "text": f"剩 {s['free']} / {s['total']} GB"},
                ],
            },
        ],
    } for s in snapshot.storages[:MAX_ROWS]]
    return {
        "component": "VTable",
        "props": {"density": "compact", "hover": True},
        "content": [
            {
                "component": "thead",
                "content": [{
                    "component": "tr",
                    "content": [{"component": "th", "text": "目录"}, {"component": "th", "text": "使用情况"}],
                }],
            },
            {"component": "tbody", "content": rows},
        ],
    }


def _service_line(snapshot: Snapshot) -> List[dict]:
    """生成服务连通性的紧凑展示。"""
    content: List[dict] = []
    for label, items in (("媒体服务器", snapshot.mediaservers), ("下载器", snapshot.downloaders)):
        if not items:
            continue
        content.append({
            "component": "div",
            "content": [
                {"component": "span", "props": {"class": "text-caption text-medium-emphasis me-2"}, "text": f"{label}："},
                *[{
                    "component": "VChip",
                    "props": {
                        "size": "x-small",
                        "class": "me-1 mb-1",
                        "color": "success" if item.get("ok") else "error",
                        "variant": "tonal",
                    },
                    "text": item["name"],
                } for item in items],
            ],
        })
    return content


def build_page(report: Optional[Report], score: int,
               plugin_id: str = DEFAULT_PLUGIN_ID) -> List[dict]:
    """
    返回详情页的 Vuetify JSON。

    :param report: 最近一次巡检结果，None 表示尚未执行
    :param score: 健康分
    :param plugin_id: 运行实例 ID，用于按钮回调
    """
    if report is None:
        return [{
            "component": "VAlert",
            "props": {
                "type": "info",
                "variant": "tonal",
                "text": "尚未执行巡检。请先在配置页启用插件，或点击下方按钮立即执行一次。",
            },
        }, _run_button(plugin_id)]

    snapshot = report.snapshot
    blocks: List[dict] = []

    # 顶部状态卡：健康分与关键数字
    blocks.append({
        "component": "VCard",
        "props": {"variant": "tonal", "color": _score_color(score), "class": "mb-3"},
        "content": [{
            "component": "VCardText",
            "content": [
                _row(
                    _col([{
                        "component": "div",
                        "props": {"class": "text-h5 font-weight-bold"},
                        "text": f"{score} / 100",
                    }, {
                        "component": "div",
                        "props": {"class": "text-body-2"},
                        "text": health_label(score),
                    }], cols=12, md=4),
                    _col([{
                        "component": "div",
                        "props": {"class": "text-body-2"},
                        "text": f"订阅 {snapshot.subscribe_total} 个 · 进行中 {snapshot.subscribe_active} 个"
                                f" · 缺 {snapshot.missing_episodes} 集",
                    }, {
                        "component": "div",
                        "props": {"class": "text-body-2"},
                        "text": f"窗口内整理 {snapshot.transfer_recent} 次"
                                + (f" · 成功率 {snapshot.transfer_success_rate}%" if snapshot.transfer_success_rate is not None else "")
                                + f" · 下载 {snapshot.download_recent} 条",
                    }], cols=12, md=8),
                ),
                {
                    "component": "div",
                    "props": {"class": "text-caption mt-2"},
                    "text": f"采集时间 {snapshot.collected_at}"
                            + (f" · 最近入库 {snapshot.latest_transfer_at}" if snapshot.latest_transfer_at else ""),
                },
            ],
        }],
    })

    if report.ai_summary:
        blocks.append({
            "component": "VAlert",
            "props": {
                "type": "info",
                "variant": "tonal",
                "density": "compact",
                "class": "mb-3",
                "title": "AI 解读",
                "text": report.ai_summary,
            },
        })

    if snapshot.errors:
        blocks.append({
            "component": "VAlert",
            "props": {
                "type": "warning",
                "variant": "tonal",
                "density": "compact",
                "class": "mb-3",
                "title": "部分数据未能读取",
                "text": "\n".join(snapshot.errors[:5]),
            },
        })

    # 服务连通性
    services = _service_line(snapshot)
    if services:
        blocks.append({
            "component": "VCard",
            "props": {"variant": "outlined", "class": "mb-3"},
            "content": [{
                "component": "VCardText",
                "content": [
                    {"component": "div", "props": {"class": "text-subtitle-2 font-weight-bold mb-1"}, "text": "服务状态"},
                    *services,
                ],
            }],
        })

    # 告警列表
    if report.alerts:
        blocks.append(_section(f"异常（{len(report.alerts)}）"))
        blocks.append(_alert_table(report.alerts))
    else:
        blocks.append({
            "component": "VAlert",
            "props": {"type": "success", "variant": "tonal", "class": "my-3", "text": "本次巡检未发现异常。"},
        })

    # 存储
    if snapshot.storages:
        blocks.append(_section("存储余量"))
        blocks.append(_storage_table(snapshot))

    blocks.append(_run_button(plugin_id))
    return blocks


def build_dashboard(report: Optional[Report], score: int) -> List[dict]:
    """返回仪表盘卡片内容。"""
    if report is None:
        return [{"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": "尚无巡检数据"}]
    snapshot = report.snapshot
    content: List[dict] = [{
        "component": "div",
        "props": {"class": "d-flex align-center mb-2"},
        "content": [
            {
                "component": "span",
                "props": {"class": f"text-h5 font-weight-bold text-{_score_color(score)} me-2"},
                "text": str(score),
            },
            {"component": "span", "props": {"class": "text-caption text-medium-emphasis"}, "text": health_label(score)},
        ],
    }, {
        "component": "div",
        "props": {"class": "text-caption"},
        "text": f"订阅 {snapshot.subscribe_total} · 缺 {snapshot.missing_episodes} 集 · 异常 {len(report.alerts)} 项",
    }]
    for alert in report.alerts[:3]:
        content.append({
            "component": "div",
            "props": {"class": "text-caption mt-1"},
            "content": [{
                "component": "VChip",
                "props": {"size": "x-small", "color": _LEVEL_COLORS.get(alert.level, "grey"), "class": "me-1"},
                "text": alert.level.label,
            }, {"component": "span", "text": alert.title}],
        })
    return content
