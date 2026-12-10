"""
插件数据目录里的 JSON 读写。

**为什么单独抽一个模块而不是各自 ``path.write_text()``**：插件有三个落盘点
（巡检结果、通知去重状态、健康分趋势），原先都是直接覆盖写。直接写的问题不是
「写失败」，而是**写到一半失败**——宿主重启、容器 OOM、进程被 kill 时，
``write_text`` 已经把文件截断成 0 字节或写进了半截 JSON，于是磁盘上留下一个
坏文件。读取侧虽然都做了容错（解析失败按空处理），但这个容错会静默丢掉全部
历史：去重状态一丢，磁盘 92% 这类持续异常会在下一次巡检时重新通知一遍；
趋势一丢，用户看到的「本次较上次 +3 分」就没了。

所以改成 **写临时文件 → ``os.replace`` 覆盖**。``os.replace`` 在同一文件系统内
是原子的：要么看到旧文件，要么看到完整的新文件，不存在「半个文件」的中间态。
临时文件必须建在**目标文件所在目录**，不能放 ``/tmp``——跨文件系统的 replace
在 Windows 上直接失败，在 POSIX 上也退化成「先删后拷」，反而破坏了原子性。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Optional

from app.sdk.logging import logger

# 临时文件名前缀。带上点号让它在目录列表里靠前，出问题时一眼能看出是残留。
_TEMP_PREFIX = ".tmp-"


def atomic_write_text(path: Path, text: str) -> None:
    """
    原子地把 ``text`` 写到 ``path``。

    失败时抛出异常由调用方决定怎么处理（三个落盘点的策略不同：去重状态要记
    warning，巡检结果记 warning，趋势记 warning——但它们都**不该**让巡检中断，
    所以异常向上抛、由各自的 ``dump()`` 兜住）。

    临时文件用 ``try/finally`` 清理：写入过程若抛异常（磁盘满、权限不足），
    不能把半截临时文件留在数据目录里，那会让用户以为插件在乱写东西。

    :param path: 目标文件路径；父目录必须已存在
    :param text: 要写入的完整文本
    """
    directory = path.parent
    # mkstemp 保证临时文件名唯一，避免两次并发写入互相覆盖临时文件
    handle, temp_name = tempfile.mkstemp(
        prefix=_TEMP_PREFIX, suffix=path.suffix, dir=str(directory)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            # 落盘到磁介质再 rename：否则断电时可能 rename 成功而内容还在页缓存里，
            # 结果是一个「存在但为空」的文件——比没有文件更难诊断。
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    except BaseException:
        # 任何失败都不能留下临时文件；这里用 BaseException 是因为
        # KeyboardInterrupt / SystemExit 同样会走到这个分支
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def dump_json(path: Path, payload: Any, indent: Optional[int] = 2) -> None:
    """
    序列化后原子写入。

    三处落盘点的 ``json.dumps`` 参数不同（巡检结果不要缩进，状态文件要 2 空格
    缩进方便人眼看），所以把缩进做成参数而不是固定值。

    :param path: 目标文件路径
    :param payload: 可 JSON 序列化的对象
    :param indent: 缩进；``None`` 表示紧凑输出
    """
    text = json.dumps(payload, ensure_ascii=False, indent=indent)
    atomic_write_text(path, text)


def warn_save_failure(what: str, err: BaseException) -> None:
    """
    统一记录落盘失败的日志。

    三个落盘点的失败语义都是「本次结果还在内存里、只是没存住」，所以都记
    warning 而不是 error：插件功能不受影响，但下次启动会缺这份数据。

    :param what: 数据名称，如「去重状态」
    :param err: 捕获到的异常
    """
    logger.warning(f"影库体检：{what}保存失败：{type(err).__name__}: {err}")
