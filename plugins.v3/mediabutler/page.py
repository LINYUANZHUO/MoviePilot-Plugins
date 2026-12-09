"""
插件侧后端配置与仪表板 JSON。

本模块在 0.0.7 起只剩两块内容：

1. ``DEFAULT_CONFIG`` —— 配置默认值，插件归一化与前端设置弹窗共用同一份。
2. ``build_dashboard`` —— 仪表盘卡片。宿主对仪表盘仍按 Vuetify JSON 渲染，
   与插件的渲染模式无关，所以这部分保留 JSON 写法。

历史说明：原先这里还有 ``build_form`` 与 ``build_page`` 两套 Vuetify JSON
表单/详情页。插件改用 Vue 联邦模式（``get_render_mode() -> ("vue", "dist/assets")``）
后，宿主不再读取它们，留着只会让后来者以为改了这里就能改界面。
界面在 ``frontend/src/components/`` 下，改界面请改 Vue 组件。

仪表盘 JSON 的约束（宿主渲染器实际行为与官方 V3 规范）：

1. 组件必须用官方 V3 插件出现过的名字。宿主未实现 ``VProgressLinear``，
   因此进度条一律用「数字 + Chip」表达，不做图形条。
2. 不使用自定义 CSS、不注入 HTML。样式只靠 Vuetify 工具类（``text-*``、``d-flex``、``ga-*``）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .alerts import health_label
from .models import AlertLevel, Report, Snapshot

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


def _score_color(score: int) -> str:
    """健康分对应的颜色。"""
    if score >= 90:
        return "success"
    if score >= 70:
        return "warning"
    return "error"


def build_dashboard(report: Optional[Report], score: int) -> List[dict]:
    """
    返回仪表盘卡片内容。

    仪表盘只放三件事：分数、一句话状态、最多三条异常标题。
    卡片空间有限，放不下明细，明细留给详情页。

    :param report: 最近一次巡检结果
    :param score: 健康分
    :return: 仪表盘页面配置
    """
    if report is None:
        return [{"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": "尚无巡检数据"}]
    snapshot = report.snapshot
    content: List[dict] = [{
        "component": "div",
        "props": {"class": "d-flex align-center mb-2"},
        "content": [
            {
                "component": "span",
                "props": {"class": f"text-h4 font-weight-bold text-{_score_color(score)} me-2"},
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
