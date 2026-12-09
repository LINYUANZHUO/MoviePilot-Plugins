"""
插件侧配置默认值。

本模块在 0.0.7 起只剩 ``DEFAULT_CONFIG`` 一份内容：配置默认值，
插件归一化（``normalize_config``）与前端设置弹窗共用同一份定义，
避免后端加了键、前端还不知道要渲染。

历史说明：原先这里有 ``build_form`` / ``build_page`` / ``build_dashboard``
三套 Vuetify JSON。插件改用 Vue 联邦模式后，宿主对**详情页、设置页、
仪表盘**三者都改为加载 ``./Page`` / ``./Config`` / ``./Dashboard``
远程组件（见 ``app/.../DashboardElement.vue`` 与 ``PluginConfigDialog.vue``
里按 ``render_mode`` 分流的写法），JSON 一套全部不再被读取。

``build_dashboard`` 之所以必须删掉而不是留着：它看起来还在生效，
但 Vue 模式下宿主只读 ``get_dashboard()`` 的 ``cols`` / ``attrs``，
``elements`` 一个都不渲染。留着等于给后来者埋一个「改了没反应」的坑。
界面请改 ``frontend/src/components/`` 下的 Vue 组件。
"""

from __future__ import annotations

from typing import Any, Dict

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
