"""
原子写入的单元测试。

要钉住的不是「能写进去」——那是 ``write_text`` 本来就能做到的。真正要测的是
**写失败时旧文件还在不在**：

插件有三个落盘点（巡检结果、去重状态、健康分趋势），原先都是直接覆盖写。
进程在写入中途被杀（宿主重启、容器 OOM）时，磁盘上会留下 0 字节或半截 JSON。
读取侧虽然都容错成「按空处理」，但那等于静默丢掉全部历史——去重状态一丢，
磁盘 92% 会在下次巡检时重新通知一遍；趋势一丢，用户判断不了「62 分是一直如此
还是刚从 95 掉下来」。

``os.replace`` 是原子的：要么旧文件，要么完整新文件。这组用例就是守这个性质。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from plugins.v3.mediabutler.storage import atomic_write_text, dump_json


class TestAtomicWrite:
    """``atomic_write_text`` 自身的性质。"""

    def test_writes_content(self, tmp_path):
        """正常情况下内容原样落盘。"""
        target = tmp_path / "a.json"
        atomic_write_text(target, '{"k": 1}')
        assert target.read_text(encoding="utf-8") == '{"k": 1}'

    def test_overwrites_existing(self, tmp_path):
        """覆盖写要真的替换掉旧内容。"""
        target = tmp_path / "a.json"
        target.write_text("old", encoding="utf-8")
        atomic_write_text(target, "new")
        assert target.read_text(encoding="utf-8") == "new"

    def test_failure_keeps_old_file_intact(self, tmp_path, monkeypatch):
        """
        写入中途失败时，旧文件必须完好。

        这是整组用例的核心。模拟方式：让 ``os.fsync`` 抛异常——它发生在临时
        文件已经写入之后、``os.replace`` 之前，正是「新内容写了一半」的时刻。
        """
        target = tmp_path / "a.json"
        target.write_text('{"keep": true}', encoding="utf-8")

        def boom(_fd):
            raise OSError("磁盘满了")

        monkeypatch.setattr(os, "fsync", boom)

        with pytest.raises(OSError):
            atomic_write_text(target, "half written garbage")

        # 旧文件一个字都不能变
        assert target.read_text(encoding="utf-8") == '{"keep": true}'

    def test_write_error_mid_stream_keeps_old_file(self, tmp_path, monkeypatch):
        """
        写入阶段本身报错（磁盘满）时，旧文件仍然完好。

        上一条测的是 ``fsync`` 失败；这条测更早的阶段——``stream.write``
        在写大内容时磁盘空间耗尽会直接抛 ``OSError``。两者都必须在
        ``os.replace`` 之前止步，否则旧文件就被截断了。
        """
        target = tmp_path / "a.json"
        target.write_text('{"keep": true}', encoding="utf-8")

        real_fdopen = os.fdopen

        class ExplodingStream:
            """假装是文件对象，写一半就报错。"""

            def __init__(self, handle):
                self._handle = handle
                self._written = 0

            def write(self, text):
                # 写进去一部分（模拟「已经截断/覆盖了开头」），然后失败
                self._written += len(text)
                real_fdopen(self._handle, "w", encoding="utf-8").write("partial")
                raise OSError(28, "No space left on device")

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        monkeypatch.setattr(
            os, "fdopen", lambda fd, *a, **k: ExplodingStream(fd)
        )

        with pytest.raises(OSError):
            atomic_write_text(target, "x" * 1000)

        assert target.read_text(encoding="utf-8") == '{"keep": true}', (
            "写入中途失败把旧文件截断了"
        )

    def test_failure_leaves_no_temp_file(self, tmp_path, monkeypatch):
        """
        失败后不留下临时文件。

        残留的 ``.tmp-xxx`` 会让用户以为插件在乱写东西，而且占用数据目录。
        """
        target = tmp_path / "a.json"

        def boom(_fd):
            raise OSError("磁盘满了")

        monkeypatch.setattr(os, "fsync", boom)

        with pytest.raises(OSError):
            atomic_write_text(target, "x")

        leftovers = [p.name for p in tmp_path.iterdir()]
        assert leftovers == [], f"临时文件没清理干净：{leftovers}"

    def test_temp_file_is_sibling_not_tmp(self, tmp_path, monkeypatch):
        """
        临时文件必须建在目标目录里，不能落到系统临时目录。

        跨文件系统的 ``os.replace`` 在 Windows 上直接失败；在 POSIX 上退化成
        「先删后拷」，反而失去了原子性——而这正是这组代码存在的理由。
        这里通过记录 ``mkstemp`` 的 ``dir`` 参数来断言。
        """
        import tempfile

        target = tmp_path / "sub" / "a.json"
        target.parent.mkdir()

        seen = {}
        real_mkstemp = tempfile.mkstemp

        def spy(*args, **kwargs):
            seen["dir"] = kwargs.get("dir")
            return real_mkstemp(*args, **kwargs)

        monkeypatch.setattr(tempfile, "mkstemp", spy)
        atomic_write_text(target, "x")

        assert seen["dir"] == str(target.parent), (
            f"临时文件建到了 {seen['dir']}，必须建在目标目录 {target.parent}"
        )

    def test_missing_parent_raises(self, tmp_path):
        """
        父目录不存在时抛异常，由调用方兜住。

        不去自动建目录：``get_data_path()`` 由宿主保证存在，若这里偷偷 mkdir
        会掩盖「数据目录没准备好」这个真问题。
        """
        with pytest.raises(OSError):
            atomic_write_text(tmp_path / "nope" / "a.json", "x")


class TestDumpJson:
    """``dump_json`` 的序列化约定。"""

    def test_roundtrip_with_chinese(self, tmp_path):
        """中文不转义成 \\uXXXX，人眼打开能读懂。"""
        target = tmp_path / "a.json"
        dump_json(target, {"说明": "磁盘余量不足"})
        raw = target.read_text(encoding="utf-8")
        assert "磁盘余量不足" in raw
        assert json.loads(raw) == {"说明": "磁盘余量不足"}

    def test_indent_none_is_compact(self, tmp_path):
        """巡检结果用紧凑格式：它是给程序读的。"""
        target = tmp_path / "a.json"
        dump_json(target, {"a": 1, "b": 2}, indent=None)
        assert "\n" not in target.read_text(encoding="utf-8").strip()

    def test_indent_two_is_readable(self, tmp_path):
        """状态文件用 2 空格缩进：出问题时人要能直接看。"""
        target = tmp_path / "a.json"
        dump_json(target, {"a": 1}, indent=2)
        assert '\n  "a"' in target.read_text(encoding="utf-8")


class TestCallSitesUseAtomicWrite:
    """
    三个落盘点必须走原子写，不能各自 ``write_text``。

    这条守卫是必要的：新增一个落盘点时最容易顺手写回 ``write_text``，
    而那样测试照样全绿——直到真的写坏一次。
    """

    @staticmethod
    def _source(name: str) -> str:
        """读插件源码；``parents[3]`` 是仓库根 ``MyPlugins``。"""
        root = Path(__file__).resolve().parents[3]
        return (root / "plugins.v3" / "mediabutler" / name).read_text(encoding="utf-8")

    def test_no_direct_write_in_dedupe(self):
        """去重状态不能直接 write_text。"""
        text = self._source("dedupe.py")
        # 只允许读（read_text），不允许写
        assert "write_text" not in text, "dedupe.py 里出现了 write_text，应改用 storage.dump_json"

    def test_no_direct_write_in_history(self):
        """趋势记录不能直接 write_text。"""
        text = self._source("history.py")
        assert "write_text" not in text, "history.py 里出现了 write_text，应改用 storage.dump_json"

    def test_plugin_save_report_is_atomic(self):
        """巡检结果不能直接 write_text。"""
        text = self._source("__init__.py")
        assert "_report_path().write_text" not in text, (
            "__init__.py 里 _save_report 又写回了 write_text"
        )
