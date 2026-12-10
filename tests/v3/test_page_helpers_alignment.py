"""
两个插件的页面助手是**同名不同义**，本文件把这个事实钉住。

## 结论先说：不能合并

``mediabutler/page.py`` 与 ``ptrulekeeper/page.py`` 都有 ``_table``、
``_text``、``_switch``、``_number``、``_col``、``_row``、``_section``
七个同名的私有函数。看名字很像「重复代码，该抽公共库」，但实际语义完全无关：

============  ==================================  ==================================
函数          mediabutler                         ptrulekeeper
============  ==================================  ==================================
``_text``     渲染一段只读文字                    渲染一个 VTextField 输入框
``_number``   渲染一个数字设置项                  渲染一个 type=number 输入框
``_switch``   渲染一个开关设置项                  渲染一个开关 + ``show_when`` 联动
``_table``    手写 thead/tbody 的数据表           轻封装的数据表（无 nowrap/align）
``_col``      一个 VCol 栅格列                     表单布局的列包装（内含宽度意图）
``_row``      一个 VRow 栅格行                     ——
``_section``  带标题与提示的分区                   带计数徽标的分区
============  ==================================  ==================================

``_text`` 是最刺眼的例子：一边是「把字符串变成 div」，另一边是「把配置项变成
输入框」。名字相同纯属巧合——两边作者各自给「文本相关的东西」起了同一个名。

## 为什么不能抽公共库

宿主用 ``import_module(f"app.plugins.{目录名}")`` 加载插件，插件因此是**独立
顶层包**，彼此没有包的父子关系。跨插件 import 只能硬编码相对路径或改
``sys.path``，而这两者在插件被重命名目录、被单独安装、被市场以 zip 形式
解包时都会断。为省几十行重复代码引入一个「装单个插件就 ImportError」的风险
不划算。

官方仓库的做法一致：每个插件自带一份页面助手，不跨插件引用。

## 那这个测试守什么

守两件事：

1. **不许因为「看起来重复」就把它们合并**。真要合并，必须先把语义统一
   （比如都改成 ``_text_input`` / ``_text_block`` 这种能区分的名字），
   那是一次有意识的重构，不是顺手抽个 utils。
2. **不许跨插件 import**。这条比第一条更容易被破坏：写代码时 ``from
   ..other_plugin.page import _table`` 在本地能跑通，装到真机上就崩。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PAGE_FILES = {
    "mediabutler": REPO_ROOT / "plugins.v3" / "mediabutler" / "page.py",
    "ptrulekeeper": REPO_ROOT / "plugins.v3" / "ptrulekeeper" / "page.py",
}


def _top_level_functions(path: Path) -> dict[str, list[str]]:
    """取模块顶层函数的参数名列表。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.name: [arg.arg for arg in node.args.args]
        for node in tree.body
        if isinstance(node, ast.FunctionDef)
    }


class TestHelpersAreDistinct:
    """同名助手的语义差异要显式记录，避免被当成重复代码合并。"""

    def test_both_page_modules_exist(self):
        """两个页面模块都得在，否则后面的断言会静默变成空集。"""
        for name, path in PAGE_FILES.items():
            assert path.is_file(), f"找不到{name}的 page.py：{path}"

    def test_text_has_opposite_meanings(self):
        """
        ``_text`` 在两边含义相反：一边渲染文字，一边渲染输入框。

        这条用例存在的意义是**留证据**。将来有人看到两个 ``_text`` 想合并时，
        跑一次测试会看到这个断言的报错，从而知道它们不是一回事。
        """
        left = _top_level_functions(PAGE_FILES["mediabutler"])["_text"]
        right = _top_level_functions(PAGE_FILES["ptrulekeeper"])["_text"]

        # mediabutler 的 _text(value, cls) 收的是**要显示的内容**
        assert "value" in left, f"mediabutler 的 _text 签名变了：{left}"
        # ptrulekeeper 的 _text(model, label) 收的是**表单字段定义**
        assert "model" in right and "label" in right, (
            f"ptrulekeeper 的 _text 签名变了：{right}"
        )
        assert left != right, (
            "两个 _text 的签名变得一样了。如果确实统一了语义，请更新本文件的"
            "说明表格，并把函数名改成能区分用途的（如 _text_block / _text_input）"
        )

    def test_switch_signatures_differ_by_design(self):
        """
        ``_switch`` 只在 ptrulekeeper 侧支持 ``show_when`` 联动。

        联动是「按另一个字段的取值决定显不显示」，mediabutler 的表单没有这种
        需求。差异是功能差异，不是遗漏。
        """
        left = _top_level_functions(PAGE_FILES["mediabutler"])["_switch"]
        right = _top_level_functions(PAGE_FILES["ptrulekeeper"])["_switch"]
        assert "show_when" in right, f"ptrulekeeper 的 _switch 丢了 show_when：{right}"
        assert "show_when" not in left, (
            f"mediabutler 的 _switch 出现了 show_when：{left}。"
            "如果它真的需要联动，请同时更新本文件的说明与 _table 相关用例。"
        )

    def test_table_signatures_differ_by_design(self):
        """
        ``_table`` 只有 mediabutler 侧支持 ``nowrap`` 与 ``align``。

        那两个参数是为中文竖排与数值列对齐加的（见 test_page_compat.py）。
        ptrulekeeper 的表格靠注入的 CSS ``th { white-space: nowrap }`` 兜底，
        不需要逐列开关。
        """
        left = _top_level_functions(PAGE_FILES["mediabutler"])["_table"]
        right = _top_level_functions(PAGE_FILES["ptrulekeeper"])["_table"]
        assert "nowrap" in left and "align" in left, (
            f"mediabutler 的 _table 丢了 nowrap/align：{left}"
        )
        assert "nowrap" not in right and "align" not in right, (
            f"ptrulekeeper 的 _table 出现了 nowrap/align：{right}"
        )


class TestNoCrossPluginImport:
    """跨插件 import 必须在写下的那一刻就被拦住。"""

    @pytest.mark.parametrize("name", sorted(PAGE_FILES))
    def test_page_module_does_not_import_sibling_plugin(self, name: str):
        """
        页面模块不得 import 另一个插件的任何东西。

        宿主按 ``app.plugins.<目录名>`` 逐个加载插件，插件之间没有包的父子
        关系。``from ..other.page import x`` 在仓库里能跑（因为测试从仓库根
        导入），装到真机上必定 ImportError。这类错误只在装机后才暴露。
        """
        source = PAGE_FILES[name].read_text(encoding="utf-8")
        other = "ptrulekeeper" if name == "mediabutler" else "mediabutler"

        # 相对 import（from ..xxx / from .yyy 里带上另一个插件名）
        assert f"..{other}" not in source, (
            f"{name}/page.py 里出现了对 {other} 的相对 import"
        )
        # 绝对 import（from plugins.v3.other import ...）
        assert f"plugins.v3.{other}" not in source, (
            f"{name}/page.py 里出现了对 {other} 的绝对 import"
        )

    @pytest.mark.parametrize("name", sorted(PAGE_FILES))
    def test_plugin_module_does_not_import_sibling_plugin(self, name: str):
        """插件的 ``__init__.py`` 同样不得跨插件 import。"""
        path = PAGE_FILES[name].parent / "__init__.py"
        source = path.read_text(encoding="utf-8")
        other = "ptrulekeeper" if name == "mediabutler" else "mediabutler"
        assert f"..{other}" not in source, f"{name}/__init__.py 里出现了对 {other} 的相对 import"
        assert f"plugins.v3.{other}" not in source, (
            f"{name}/__init__.py 里出现了对 {other} 的绝对 import"
        )
