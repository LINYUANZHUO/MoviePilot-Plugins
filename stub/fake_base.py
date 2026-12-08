"""
宿主基类桩。

只实现 `_PluginBase` 中**与业务流程相关**的存储与通知方法，签名与宿主一致。
这样集成测试验证的是插件真实的调用方式，而不是测试自己编造的一套接口。

刻意不模拟的能力（配置持久化、数据库、调度器）在用例中按需替换。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

LOGGER = logging.getLogger("mediabutler-test")


class FakePluginBase:
    """`app.plugins._PluginBase` 的最小可用替身。"""

    plugin_name = ""
    plugin_desc = ""
    plugin_icon = ""
    plugin_version = ""
    plugin_author = ""
    plugin_config_prefix = ""
    plugin_order = 9999
    auth_level = 1

    def __init__(self) -> None:
        self._store: Dict[str, Any] = {}
        self._sent: List[Dict[str, Any]] = []
        self._data_root: Optional[Path] = None

    # --- 配置 ---
    def update_config(self, config: Dict[str, Any], plugin_id: Optional[str] = None) -> Optional[bool]:
        self._store["config"] = dict(config)
        return True

    def get_config(self, plugin_id: Optional[str] = None) -> Any:
        return self._store.get("config")

    # --- 数据目录与键值数据 ---
    def get_data_path(self, plugin_id: Optional[str] = None) -> Path:
        if self._data_root is None:
            raise RuntimeError("测试未设置数据目录")
        self._data_root.mkdir(parents=True, exist_ok=True)
        return self._data_root

    def save_data(self, key: str, value: Any, plugin_id: Optional[str] = None) -> None:
        self._store[key] = value

    def get_data(self, key: Optional[str] = None, plugin_id: Optional[str] = None) -> Any:
        return self._store.get(key) if key else dict(self._store)

    async def async_get_data(self, key: Optional[str] = None, plugin_id: Optional[str] = None) -> Any:
        return self.get_data(key, plugin_id)

    def del_data(self, key: str, plugin_id: Optional[str] = None) -> Any:
        return self._store.pop(key, None)

    # --- 通知 ---
    def post_message(self, channel=None, mtype=None, title: Optional[str] = None,
                     text: Optional[str] = None, image=None, link=None,
                     userid: Optional[str] = None, username: Optional[str] = None, **kwargs: Any) -> None:
        self._sent.append({
            "channel": channel, "mtype": mtype, "title": title, "text": text,
            "userid": userid, **kwargs,
        })

    @property
    def sent(self) -> List[Dict[str, Any]]:
        """测试断言用：记录已发送的消息。"""
        return self._sent

    def set_data_root(self, path: Path) -> None:
        """测试用：指定数据目录。"""
        self._data_root = path
