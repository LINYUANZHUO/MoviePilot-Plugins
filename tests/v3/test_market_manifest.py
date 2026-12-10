"""
两份市场索引的一致性守卫。

仓库里有两份索引：

- ``package.v3.json``：V3 宿主优先读的索引，正常路径走这里；
- ``package.json``：基础索引，V3 宿主在 ``package.v3.json`` 读不到时才回退。

``_package_version_candidates`` 的候选顺序是 ``["v3", "v2", ""]``，也就是
``package.v3.json`` → ``package.v2.json`` → ``package.json``。前两个任一命中就
直接返回，所以只要 v3 索引在，基础索引里的版本号写什么都不影响结果——
这正是它变成死数据的原因：从 12-09 起两份索引就分叉了，``package.json``
停在 MediaButler 0.0.6 / PTRuleKeeper 0.0.6，而 v3 索引已经是 0.0.14 / 0.0.9。

后果是「静默的、只在兜底路径上才发作」的版本错位：v3 索引一旦因网络、镜像、
大小截断等原因读不到，宿主会拿基础索引里的旧版本号去比。用户看到的是
「已是最新」（因为 0.0.6 < 0.0.14 之外的比较结果取决于宿主实现），
实际代码却可能是新版本——或者反过来，市场页显示的版本与真实代码不一致。

所以这里把「两份索引的 version 必须一致」钉进测试。README 里的版本表同理：
它是给人看的，但错位了会误导使用者判断自己装的是哪个版本。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from plugins.v3.mediabutler import MediaButler
from plugins.v3.ptrulekeeper import PTRuleKeeper

REPO_ROOT = Path(__file__).resolve().parents[2]

# 插件类 ↔ 市场索引里的键名（注意：键名是插件 ID，不是目录名）
PLUGINS = {
    "MediaButler": MediaButler,
    "PTRuleKeeper": PTRuleKeeper,
}

# 插件 ID 对应的小写目录名
PLUGIN_DIRS = {
    "MediaButler": "mediabutler",
    "PTRuleKeeper": "ptrulekeeper",
}


def _load(name: str) -> dict:
    return json.loads((REPO_ROOT / name).read_text(encoding="utf-8"))


def _version_key(text: str) -> tuple[int, ...]:
    """把 ``v0.0.10`` 这种键转成可比较的元组，避免按字符串排成 0.0.1/0.0.10/0.0.2。"""
    return tuple(int(part) for part in text.lstrip("v").split("."))


@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_version_matches_class_attribute(plugin_id: str) -> None:
    """两份索引里的 version 都要等于代码里的 plugin_version。"""
    expected = PLUGINS[plugin_id].plugin_version
    for index_name in ("package.v3.json", "package.json"):
        declared = _load(index_name)[plugin_id]["version"]
        assert declared == expected, (
            f"{index_name} 里 {plugin_id} 的 version 是 {declared}，"
            f"而代码里是 {expected}。"
            "两份索引分叉后，一旦 v3 索引读不到，宿主会用旧的版本号判断是否需要更新。"
        )


@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_version_never_goes_backwards(plugin_id: str) -> None:
    """
    当前版本必须是 history 里最高的那一个。

    ## 为什么需要这条守卫

    版本号写小一次，后果是**已安装用户永久收不到更新**：宿主的
    ``has_update`` 判定是 ``compare_version(installed, "<", online)``
    （``app/runtime/extensions/plugin/metadata.py``），已装 0.1.5 而市场
    发布 0.0.18 时，比较结果是 False——市场页显示「已是最新」，实际上
    代码已经改了。而这个错误在本地跑测试、看截图、点按钮全都发现不了，
    只有升级链路会静默失效。

    实测（宿主 ``app/foundation/version.py::compare_version``）::

        0.1.5 -> 0.0.12   has_update = False   # 版本回退，用户收不到
        0.0.17 -> 0.0.18  has_update = True    # 正常递增

    ## 版本号三位的约定

    ``MAJOR.MINOR.PATCH``，与语义化版本一致：

    - **末位 PATCH**：仍是开发测试阶段，修 bug、调界面都用它，可直接发布；
    - **中间位 MINOR**：阶段性小版本，**需要维护者确认**后才进；
    - **首位 MAJOR**：功能完善、准备正式上线的版本。

    这个仓库目前两个插件都还在末位递增阶段（MediaButler 0.0.20、
    PTRuleKeeper 0.0.15），没有到 1.0.0。
    """
    current = PLUGINS[plugin_id].plugin_version
    for index_name in ("package.v3.json", "package.json"):
        history = _load(index_name)[plugin_id]["history"]
        versions = {_version_key(k) for k in history if k.startswith("v")}
        versions.add(_version_key(current))
        highest = max(versions)
        assert _version_key(current) == highest, (
            f"{index_name} 里 {plugin_id} 的当前版本 {current} 不是最高版本，"
            f"history 里有更高的 {'.'.join(map(str, highest))}。"
            "版本号写小会让已安装用户收不到更新（宿主判定 installed < online）。"
        )


@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_history_covers_current_version(plugin_id: str) -> None:
    """当前版本的更新说明必须存在于 history，否则市场页有新版但没有说明。"""
    version = PLUGINS[plugin_id].plugin_version
    for index_name in ("package.v3.json", "package.json"):
        history = _load(index_name)[plugin_id]["history"]
        assert f"v{version}" in history, (
            f"{index_name} 里 {plugin_id} 的 history 缺 v{version}，"
            f"现有的键：{sorted(history, key=_version_key)}"
        )


@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_history_keys_are_in_descending_order(plugin_id: str) -> None:
    """
    ``history`` 的键必须按版本号降序排列（新版本在前）。

    宿主的 ``normalize_history`` 只做类型归一（``dict`` 原样遍历），不排序；
    市场页按插入顺序渲染。所以**键序就是展示顺序**，写错不会报错。

    这个缺陷真实发生过：PTRuleKeeper 的 history 一度是
    ``14, 13, 12, 11, 10, 1, 2, ..., 9``——早先插入新版本时插在字典开头，
    ``v0.0.1`` 那条一直积压在中间。读者会看到版本号从 0.0.10 跳回 0.0.1，
    再一路升到 0.0.9，像一份排错乱的账单。

    JSON 对象在 Python 里保序，所以可以用列表比较；不用 ``sorted()`` 兜底，
    因为排序会把这个错误藏起来——这一条要守的正是「文件里的顺序」。
    """
    for index_name in ("package.v3.json", "package.json"):
        keys = list(_load(index_name)[plugin_id]["history"])
        expected = sorted(keys, key=_version_key, reverse=True)
        assert keys == expected, (
            f"{index_name} 里 {plugin_id} 的 history 键序不是版本降序：\n"
            f"  当前：{keys}\n  应为：{expected}\n"
            "市场页按插入顺序渲染，错序会让人看到版本号忽高忽低。"
        )


@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_base_index_history_is_not_behind_v3(plugin_id: str) -> None:
    """
    基础索引的 history 不得落后于 v3 索引。

    只要求「包含」而不要求「完全相等」：基础索引服务于旧代际，允许它裁剪
    或改写措辞（官方仓库里 package.json 与 package.v3.json 的措辞就有差异）。
    但基础索引缺了某个版本，等于那条更新说明在兜底路径上凭空消失。
    """
    v3_history = _load("package.v3.json")[plugin_id]["history"]
    base_history = _load("package.json")[plugin_id]["history"]
    missing = sorted(set(v3_history) - set(base_history), key=_version_key)
    assert not missing, (
        f"package.json 里 {plugin_id} 的 history 缺这些版本：{missing}。"
        "基础索引必须能被独立读懂——它不该只有半截更新记录。"
    )


@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_base_index_keeps_v3_flag(plugin_id: str) -> None:
    """
    基础索引里的条目要保留 ``v3: true``。

    ``is_plugin_info_compatible`` 对默认索引（``package_version`` 为空）要求
    显式 ``v3: true``：逐代匹配、显式 False 直接拒绝、都没写就得看
    ``VERSION_BACKWARD_COMPATIBLE_FLAGS`` 里有没有它。漏了 ``v3: true``
    的表现是「插件在 V3 宿主上不可用」，且日志里不会说缺了什么。
    """
    entry = _load("package.json")[plugin_id]
    assert entry.get("v3") is True, (
        f"package.json 里 {plugin_id} 缺少 \"v3\": true，V3 宿主的兜底解析会拒绝它。"
    )


@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_readme_version_table_matches(plugin_id: str) -> None:
    """
    根 README 的版本表要与代码一致。

    这张表是仓库首页唯一告诉人「当前是哪个版本」的地方，写旧了比不写更糟：
    照着它去核对已装版本，会得出错误的结论。
    """
    text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    row = re.search(
        r"\|\s*\[[^\]]+\]\(plugins\.v3/[^)]+\)\s*\|\s*`%s`\s*\|\s*([0-9.]+)\s*\|"
        % re.escape(plugin_id),
        text,
    )
    assert row, f"根 README 的版本表里找不到 {plugin_id} 这一行"
    assert row.group(1) == PLUGINS[plugin_id].plugin_version, (
        f"根 README 写的是 {row.group(1)}，代码里是 {PLUGINS[plugin_id].plugin_version}"
    )


# history 单条说明的字数上限。
#
# 市场页一行一条，读者的动作是「扫一眼知道这版改了什么」，不是「读懂为什么」。
# 实测最长 50 字（MediaButler v0.0.1，一次说完首版全部功能），取 60 只留 10 字
# 余量：想再补一句「为什么会这样」就得先删点东西。原文平均 141 字、最长 224 字，
# 已接近旧上限，写的人会不自觉地往里塞根因推导。
_HISTORY_MAX_CHARS = 60


@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_history_entry_is_concise(plugin_id: str) -> None:
    """
    ``history`` 是市场页的发布公告，不是排查日志。

    这里守的是一条容易被破坏的界限：**一条只说「改了什么」**。根因推导、
    文件行号、宿主源码路径、测试用例名属于插件 README 的更新记录，不该塞进
    市场页——原文最长一条写到 1160 字，读者要读完才知道修了什么，实际效果
    等同于没写。

    上限取 60 字：现有最长 50 字（MediaButler v0.0.1），只留 10 字余量。
    这个刻意收紧的余量是有意的——想补一句解释就得先删一句，逼作者判断哪一句
    真的需要在市场页上说。多条并列的版本用「；」连接，不开子条目。
    """
    for index_name in ("package.v3.json", "package.json"):
        history = _load(index_name)[plugin_id]["history"]
        too_long = {
            version: len(text)
            for version, text in history.items()
            if len(text) > _HISTORY_MAX_CHARS
        }
        assert not too_long, (
            f"{index_name} 里 {plugin_id} 这些版本的说明超过 {_HISTORY_MAX_CHARS} 字："
            f"{too_long}。市场页的说明只写改了什么；"
            "根因推导与排查过程请写进插件 README 的更新记录。"
        )


@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_plugin_dir_uses_lowercase_id(plugin_id: str) -> None:
    """
    目录名必须是插件 ID 的小写形式。

    宿主按 ``插件ID.lower()`` 拼源码目录，大小写不符的目录会被静默跳过，
    表现为「插件在索引里有、但装不上」。
    """
    directory = REPO_ROOT / "plugins.v3" / PLUGIN_DIRS[plugin_id]
    assert directory.is_dir(), f"目录不存在：{directory}"
    assert directory.name == plugin_id.lower()
    assert (directory / "__init__.py").is_file()


def test_test_file_names_are_unique() -> None:
    """
    测试文件名必须全仓库唯一。

    这不是风格问题，是**会让测试静默失效**的结构性隐患。``tests/`` 下所有
    目录都没有 ``__init__.py``，pytest 因此按「文件名」而非「包路径」来唯一
    标识模块。两个不同目录下的同名 ``test_dedupe.py`` 会让收集阶段直接报
    ``import file mismatch`` 并**中断整个会话**：

        ERROR tests/v3/ptrulekeeper/test_dedupe.py
        imported module 'test_dedupe' has this __file__ attribute: ...
        !!! Interrupted: 1 error during collection !!!

    危险之处在于它的表现——``pytest -q`` 只会打印一行 ERROR 加
    ``1 error in 1.08s``，很容易被读成「跑过了」；而如果 CI 只看 exit code，
    它确实是失败的，但如果谁用 ``| tail -3`` 之类的管道看结果，很可能漏掉。
    加这条守卫是为了让冲突在**写下的那一刻**就被点名，而不是等到某次
    「怎么今天一条测试都没跑」的排查。

    真要同名，给对应目录加 ``__init__.py`` 即可——但那样每个目录都要加，
    不如直接让文件名带上模块含义。
    """
    seen: dict[str, list[str]] = {}
    for path in REPO_ROOT.joinpath("tests").rglob("test_*.py"):
        seen.setdefault(path.name, []).append(
            str(path.relative_to(REPO_ROOT)).replace("\\", "/")
        )

    duplicates = {name: paths for name, paths in seen.items() if len(paths) > 1}
    assert not duplicates, (
        "这些测试文件名重复，pytest 收集会直接中断（不是跳过，是整个会话失败）："
        f"{duplicates}。请改成能体现模块含义的名字，如 test_notify_dedupe.py。"
    )



@pytest.mark.parametrize("plugin_id", sorted(PLUGINS))
def test_readme_does_not_hardcode_test_counts(plugin_id: str) -> None:
    """
    插件 README 里不写死「N 项测试」这类数字。

    这条规矩是被现实教训出来的：两个 README 都写过具体项数，结果
    ptrulekeeper 写 326 时实际 351、mediabutler 写 297 时实际 310——每次加
    用例都要回来改，漏改一次数字就变成错的。**错的数字比没有数字更误导**：
    读者会拿它去核对「是不是装错了版本」，而它本来就是过期值。

    正确的做法是只写怎么跑，数量交给 ``pytest --collect-only``：

        python -m pytest tests/v3/<插件> --collect-only -q

    这条命令按文件列出明细，比一个总数信息量更大，且永远不会过期。
    """
    readme = REPO_ROOT / "plugins.v3" / PLUGIN_DIRS[plugin_id] / "README.md"
    assert readme.is_file(), f"缺少插件 README：{readme}"
    text = readme.read_text(encoding="utf-8")

    # 匹配「310 项」「13 项」这类写死的统计，但放过「2 项异常」这种产品文案
    # （那是示例输出里的内容，不是测试数量）。
    #
    # 判据要看**同一行**：曾只取前后各 20 字，结果
    # 「守卫：`test_storage.py` 13 项，另有」漏过了——「守卫」在行首、距离
    # 超过 20 字，而「13 项」后面紧跟的是「另有」。改成按行取上下文，
    # 再用「异常」这类产品词做排除。
    offenders = []
    for line in text.splitlines():
        for match in re.finditer(r"(\d+)\s*项", line):
            number = match.group(1)
            # 产品文案：「2 项异常」「异常 2 项」都是示例输出，不是测试统计
            window = line[max(0, match.start() - 12):match.end() + 12]
            if "异常" in window:
                continue
            if any(word in line for word in ("测试", "通过", "守卫", "契约", "用例")):
                offenders.append(f"{number} 项 → {line.strip()[:60]}")
    assert not offenders, (
        f"{readme.name} 里写死了测试数量：{offenders}。"
        "请改成只写「怎么跑」，数量由 pytest --collect-only 现查——"
        "写死的数字每次加用例都要人肉同步，而错的数字比没有数字更误导。"
    )


def test_no_debug_scripts_pretending_to_be_tests() -> None:
    """
    ``tests/`` 下不允许出现「不写断言、只做副作用」的调试脚本。

    写界面时临时 dump 一份组件树、存一张截图是正常手段，问题出在**命名**：
    叫 ``test_zz_dump_tmp.py`` 就会被 pytest 收集成一条正式用例，计进总数。
    它不验证任何行为，却让「316 项通过」这个数字里混进假项——而它自己还
    会写文件（实测往测试目录里落了一个 9.8KB 的 ``_dump_tree.json``）。

    判断标准不是文件名，而是**有没有 assert**。没有 assert 的函数不是测试，
    无论叫什么。真要留下调试工具，去掉 ``test_`` 前缀、放到 ``tests/`` 之外，
    或用 ``_`` 前缀（``.gitignore`` 已忽略 ``tests/**/_*``）。
    """
    suspects: list[str] = []
    for path in REPO_ROOT.joinpath("tests").rglob("test_*.py"):
        text = path.read_text(encoding="utf-8")
        # 去掉注释与 docstring 后统计 assert 关键字，避免「文档里提到 assert」算数
        code = re.sub(r'"""(?:.|\n)*?"""', "", text)
        code = re.sub(r"'''(?:.|\n)*?'''", "", code)
        code = re.sub(r"#.*", "", code)
        if "assert " not in code:
            suspects.append(str(path.relative_to(REPO_ROOT)).replace("\\", "/"))

    assert not suspects, (
        f"这些 test_*.py 里一条 assert 都没有，是被 pytest 当成测试收集的调试脚本："
        f"{suspects}。请改成真测试、改名去掉 test_ 前缀，或移到 tests/ 之外。"
    )
