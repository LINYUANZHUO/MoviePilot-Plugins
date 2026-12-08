"""
宿主 v3 HEAD 注解缺陷的临时垫片（仅用于本地验证，不属于插件交付物）。

问题
----
app/adapters/external/server.py 在模块顶层直接对「只在 TYPE_CHECKING 分支导入」的名字
求值注解，例如：

    if TYPE_CHECKING:
        from app.application.server.report import ServerReportService
    ...
    _server_report_service: ServerReportService | None = None

该文件既没有 from __future__ import annotations，注解又在模块顶层求值，于是 Python 3.13
导入时立刻 NameError。结果是宿主自己的 tests/conftest.py 都无法加载，跑任何一条宿主测试
都会在 collection 阶段失败——与插件无关。

做法
----
pytest 以 -p host_annotation_shim 提前加载本模块。它解析目标文件 TYPE_CHECKING 块里的全部
导入名，把真实类（或可求值占位）注入 builtins，模块级名字查找会退到 builtins，注解即可求值。
这样不需要修改 MoviePilot 源码树。

上游修复后删掉本文件即可。
"""

from __future__ import annotations

import ast
import builtins
from pathlib import Path


def _patch() -> None:
    """把目标文件 TYPE_CHECKING 块内的导入名预垫入 builtins。"""
    target = Path(__file__).resolve().parent / "app" / "adapters" / "external" / "server.py"
    if not target.is_file():
        target = Path.cwd() / "app" / "adapters" / "external" / "server.py"
    if not target.is_file():
        return

    tree = ast.parse(target.read_text(encoding="utf-8"))
    wanted: list[tuple[str, str | None]] = []
    for node in ast.walk(tree):
        is_type_checking = (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        )
        if not is_type_checking:
            continue
        for stmt in ast.walk(node):
            if isinstance(stmt, ast.ImportFrom) and stmt.module:
                for alias in stmt.names:
                    wanted.append((alias.asname or alias.name, stmt.module))
            elif isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    if alias.asname:
                        wanted.append((alias.asname, alias.name))

    for symbol, module in wanted:
        if hasattr(builtins, symbol):
            continue
        real = None
        if module:
            try:
                real = getattr(__import__(module, fromlist=[symbol]), symbol)
            except Exception:  # noqa: BLE001 - 导入失败退化为占位
                real = None
        builtins_setattr = real if isinstance(real, type) else type(symbol, (), {})
        setattr(builtins, symbol, builtins_setattr)


_patch()
