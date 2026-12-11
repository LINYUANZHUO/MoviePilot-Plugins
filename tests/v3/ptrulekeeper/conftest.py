"""
ptrulekeeper 测试的公共夹具。

## 为什么要有这个文件：把「停留下限」在测试里关掉

``__init__._run_with_floor`` 会给每个操作按钮垫 1.2 秒，让宿主那个没有进度条、
文字写死「正在处理...」的弹窗不至于一闪而过。这是**产品行为**，要在真实宿主里保留。

但在测试里它纯粹是浪费：`api_check` / `api_digest` / `api_export` 的用例有几十条，
每条白等 1.2 秒，整套从 1 秒涨到 15 秒。慢到一定程度人就只跑单个文件，
「全量绿」这件事就没人验了。

所以这里默认把它置 0，**需要验证这个行为本身的用例自己显式改回来**
（见 ``test_action_floor.py``——它断言的是实测耗时，不是「有没有调 sleep」）。
"""

from __future__ import annotations

import importlib

import pytest


@pytest.fixture(autouse=True)
def _disable_action_floor(monkeypatch):
    """
    默认关闭按钮的停留下限。

    autouse 是刻意的：漏关一处就会让某条用例莫名其妙慢 1.2 秒，
    而这种慢不会报错、只会让人以为「测试环境卡」。

    模块用 ``importlib.import_module`` 取：写 ``from plugins.v3.ptrulekeeper
    import __init__`` 拿到的是「包的 ``__init__`` 属性」，在 Python 里它解析成
    module 的 ``__init__`` 方法包装器，patch 上去会报
    ``AttributeError: <method-wrapper ...> has no attribute ...``。
    """
    plugin_init = importlib.import_module("plugins.v3.ptrulekeeper")
    monkeypatch.setattr(plugin_init, "_ACTION_FLOOR_SECONDS", 0.0, raising=True)
