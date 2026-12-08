"""
智能助手工具：让用户用自然语言查询媒体管家最近一次巡检结论。

只读设计：工具绝不触发巡检、不修改配置、不下发任何写操作。执行时按运行实例 ID
找到正在运行的插件，因此虚拟分身各自的工具互不干扰。
"""

from __future__ import annotations

import re
from typing import Any, Optional, Type

from pydantic import BaseModel, Field

TOOL_NAME = "query_media_butler"

SCOPE_HINT = (
    "Which section to return: "
    "overview (default, full status), alert (only problems), storage (disk usage only). "
    "Use alert when the user asks what is wrong or what needs attention; "
    "use storage when the user asks about disk space."
)


class QueryMediaButlerInput(BaseModel):
    """查询媒体管家状态的输入参数。"""

    explanation: str = Field(..., description="Clear explanation of why this tool is being used")
    scope: str = Field(default="overview", description=SCOPE_HINT)


def tool_name(plugin_id: str) -> str:
    """返回工具名称；插件分身追加实例标识，避免与源插件重名。"""
    if plugin_id == "MediaButler":
        return TOOL_NAME
    return f"{TOOL_NAME}_{re.sub(r'[^a-z0-9_]', '_', plugin_id.lower())}"


def build_agent_tools(plugin_id: str) -> list[Type[Any]]:
    """为指定插件实例构造查询工具类。"""
    from app.agent.tools.base import MoviePilotTool

    class MediaButlerQueryTool(MoviePilotTool):
        """查询媒体管家最近一次巡检结论。"""

        name: str = tool_name(plugin_id)
        description: str = (
            "Query the latest health inspection report produced by the MediaButler plugin. "
            "It covers subscription progress (active/stalled/missing episodes), recent download and "
            "organize activity, organize failures with reasons, media server and downloader availability, "
            "and local disk usage for media library and download directories, plus a 0-100 health score. "
            "Read-only: it never starts an inspection and never changes any setting. "
            "Use it when the user asks how the MoviePilot library is doing, what broke, "
            "why files failed to organize, or whether disk space is running low."
        )
        args_schema: Type[BaseModel] = QueryMediaButlerInput

        def get_tool_message(self, **kwargs: Any) -> Optional[str]:
            """生成工具执行提示。"""
            scope = str(kwargs.get("scope") or "overview")
            return {
                "alert": "正在检查媒体库异常",
                "storage": "正在查询磁盘余量",
            }.get(scope, "正在查询媒体库状态")

        async def run(self, scope: str = "overview", **kwargs: Any) -> str:
            """按范围返回巡检结论。"""
            from app.sdk.plugin import PluginManager

            plugin = PluginManager().running_plugins.get(plugin_id)
            if plugin is None or not hasattr(plugin, "async_query_text"):
                return "媒体管家插件未运行，无法提供巡检数据。"
            return await plugin.async_query_text(scope=scope)

    return [MediaButlerQueryTool]
