"""
测试依赖的完整性守卫。

## 为什么需要这个

插件运行时只依赖宿主提供的 ``pydantic``，其余全靠标准库。但 **测试** 跑在
CI 的干净环境里，那里没有宿主，所以凡是被测试间接执行到的第三方 import
都必须在 ``requirements-test.txt`` 里声明。

漏声明的失效方式很隐蔽，踩过一次：

``get_service()`` 里用 ``CronTrigger.from_crontab`` 把 cron 表达式转成触发器，
而 ``from apscheduler...`` 外面包着 ``except Exception``（这是对的——表达式
非法时不该让插件加载失败）。于是环境里缺 apscheduler 时，异常被吃掉，
函数返回空列表，断言「启用后应有 1 个 service」失败。

本地永远是绿的，因为开发用的 ``.venv`` 里恰好装了 apscheduler（跟着别的
依赖一起进来的）。CI 干净环境红了整整三个用例，而我因为本地全绿从没去看。

**这类问题的本质是「测试通过与否取决于环境里碰巧有什么」，而不是代码对不对。**
所以守卫要做的是把「碰巧」变成「显式声明」：扫出插件源码里所有非标准库的
顶层 import，逐个核对是否已在依赖清单里。

## 判据

用 ``sys.stdlib_module_names`` 区分标准库——它是 CPython 自带的权威清单，
比自己维护一个「标准库白名单」可靠。宿主提供的模块（``app.*``）与插件
自身的相对 import 不算外部依赖，跳过。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from typing import Dict, Set

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGINS_V3 = REPO_ROOT / "plugins.v3"
REQUIREMENTS = REPO_ROOT / "requirements-test.txt"

# 由宿主提供、测试环境里当然没有的模块。
#
# 插件是 `import_module("app.plugins.<目录名>")` 加载的独立顶层包，
# 运行时一定能 `from app.xxx import` 到宿主的东西。这些不该出现在
# requirements-test.txt 里——装了反而会跟宿主版本打架。
#
# 值写「为什么它不需要进测试依赖」，不写理由就别往里加：这个白名单一旦
# 变成「报错了就塞进来」，守卫就退化成摆设。
HOST_PROVIDED = {
    "app": "宿主自身，插件运行时装机必有",
    "langchain_core": (
        "宿主 pyproject 声明 langchain-core~=1.5.4，只在 mediabutler/ai.py 的 "
        "_ask() 里惰性 import 且包在 try/except 中——缺它时 AI 解读降级为不解读，"
        "不影响巡检主流程。测试不触碰这条路径（干净环境实测 806 项全过）。"
    ),
}


def _declared_requirements() -> Set[str]:
    """
    读出依赖清单里声明的包名（归一化成 import 用的形态）。

    ``PyYAML>=6`` → ``pyyaml``；``apscheduler>=3.11`` → ``apscheduler``。
    只取包名，丢掉版本约束与注释，因为要匹配的是 import 语句里的模块名。
    """
    names: Set[str] = set()
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        text = line.split("#", 1)[0].strip()
        if not text:
            continue
        # 拆掉版本约束与 extras：pkg[extra]>=1.0 ; python_version<"3.12"
        for sep in (">=", "<=", "==", "~=", ">", "<", "!=", "["):
            text = text.split(sep, 1)[0]
        name = text.strip().lower().replace("-", "_")
        if name:
            names.add(name)
    return names


def _third_party_imports() -> Dict[str, Set[str]]:
    """
    扫出插件源码里的第三方顶层 import。

    :return: 模块名 → 出现它的文件集合（用于失败时指明出处）
    """
    found: Dict[str, Set[str]] = {}
    stdlib = set(sys.stdlib_module_names)

    for path in sorted(PLUGINS_V3.rglob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError:  # 语法错误由别处的用例负责报，这里只管依赖
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                # level > 0 是相对 import（插件内部模块），不是外部依赖
                if node.level or not node.module:
                    continue
                modules = [node.module]
            else:
                continue
            for module in modules:
                top = module.split(".", 1)[0]
                if not top or top in stdlib:
                    continue
                if top in HOST_PROVIDED:
                    continue
                found.setdefault(top, set()).add(path.relative_to(REPO_ROOT).as_posix())
    return found


def test_every_third_party_import_is_declared() -> None:
    """
    插件源码里 import 的每个第三方模块，都必须在 requirements-test.txt 里。

    漏一个的后果不是「测试报错」，而是「测试静默通过或静默失败」——
    取决于那个模块被 import 的位置有没有被 try/except 包住。
    ``apscheduler`` 那次就是被包住的：缺包时 ``get_service()`` 返回空列表，
    断言换了个方式失败，看起来像插件的 bug，实际是环境缺东西。
    """
    declared = _declared_requirements()
    missing = {
        module: sorted(files)
        for module, files in _third_party_imports().items()
        if module.lower().replace("-", "_") not in declared
    }
    assert not missing, (
        "插件源码 import 了这些第三方模块，但 requirements-test.txt 没声明：\n"
        + "\n".join(f"  {m}  ← {', '.join(f)}" for m, f in sorted(missing.items()))
        + "\n\nCI 是干净环境，没装的模块会让相关用例失败或静默跳过。"
        "如果它其实由宿主提供（运行时装机必有），加进上面 HOST_PROVIDED "
        "并写明理由；否则补进 requirements-test.txt。"
    )


def test_requirements_are_parseable() -> None:
    """
    依赖清单要能被解析出至少几个包。

    这条不是凑数：上面那条用例的判据依赖 ``_declared_requirements()``
    正常工作。如果哪天文件被改成 pip 不认的格式（比如缩进、续行符），
    解析结果会退化成空集，于是「所有包都缺」——报错信息会误导人删依赖，
    而不是修文件。
    """
    declared = _declared_requirements()
    assert declared, "requirements-test.txt 解析不出任何包名，检查文件格式"
    assert "pytest" in declared, "依赖清单里连 pytest 都没有，解析逻辑可能坏了"


@pytest.mark.parametrize(
    "module",
    ["apscheduler"],
)
def test_known_runtime_dependency_is_declared(module: str) -> None:
    """
    点名守住 apscheduler。

    ``test_every_third_party_import_is_declared`` 已经是通用守卫，这条是
    给最常见、已经踩过一次的那个包留一份「指名道姓」的记录：哪天有人
    以为「插件不打包它所以测试也不用装」而删掉，这条会立刻红。
    """
    assert module in _declared_requirements(), (
        f"{module} 必须留在 requirements-test.txt 里。它虽然由宿主提供，"
        "但 get_service() 的 cron 转换依赖它，缺了会让定时任务注册相关的用例失败。"
    )
