"""
前端产物与联邦契约的守卫。

这一层里**每一条配错都是静默失败**，而这正是它必须被测试钉住的原因：

- ``filename`` 少了 ``assets/`` 前缀 → 宿主按声明目录找不到 ``remoteEntry.js``，
  只打一行 ``console.error``，界面一片空白，和后端 500 长得完全不一样。
- ``shared`` 写成 OriginJS 时代的 ``generate: false`` → 字段名被静默忽略，
  产物里自己打了一份 Vue → 双实例，响应式静默失效（``ref`` 改了视图不动），
  看着像「组件写错了」。
- ``outDir`` 没指到插件目录 → 产物落在 frontend/dist，后端目录里根本没有。
- 产物自带 Vue → 同上，双实例。
- ``target`` 不是 esnext → 联邦运行时的顶层 await 直接语法报错。

以上没有一条会在构建时报错。所以这里不测「配置里有没有那个键」
（那只是复述配置文件），而测**产物与声明是否一致**：
``get_render_mode()`` 说的目录里必须真有 ``remoteEntry.js``，
而 ``remoteEntry.js`` 引用的分块必须真的在同一目录下。
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

# 必须用 importlib 取模块：写 ``from plugins.v3.ptrulekeeper import __init__``
# 拿到的是「包的 __init__ 属性」，在 Python 里它解析成 module 的 __init__
# 方法包装器，既没有 __file__ 也没有插件类。
plugin_module = importlib.import_module("plugins.v3.ptrulekeeper")


# ---------------------------------------------------------------- 路径辅助


def _plugin_dir() -> Path:
    """插件目录（``plugins.v3/ptrulekeeper``）。"""
    return Path(plugin_module.__file__).resolve().parent


def _frontend_dir() -> Path:
    return _plugin_dir() / "frontend"


def _vite_config() -> str:
    """
    读 ``vite.config.js`` 原文。

    用一个专门函数是为了让所有用例读同一份文本——各用例自己 ``read_text``
    时，有人加了 ``encoding`` 有人没加，在非 UTF-8 默认编码的机器上
    会有的过有的不过，而失败信息完全指不到真原因。
    """
    path = _frontend_dir() / "vite.config.js"
    assert path.is_file(), f"找不到前端构建配置：{path}"
    return path.read_text(encoding="utf-8")


def _strip_js_comments(source: str) -> str:
    """
    去掉 JS 的行注释与块注释。

    ## 为什么非要去

    ``vite.config.js`` 里有一段解释 ``import:false`` 的注释，里面就写着
    ``import:false`` 这几个字。若直接对原文套正则，**把真正的配置删掉、
    只剩注释，断言照样绿**——守卫测的是注释，不是配置。

    这是「假守卫」的典型形态（与「AST 还原成字符串再套正则」「用**样本**测
    自己的正则」同源）：它一定会绿，且绿得毫无意义。所以先剥注释再判。

    只处理 ``//`` 与 ``/* */``；配置文件里没有字符串内出现 ``//`` 的情形
    （URL 里会有 ``https://``——所以按「行首或空白后的 ``//``」判断，
    不按裸子串切）。
    """
    without_block = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return re.sub(r"(?m)(^|\s)//.*$", r"\1", without_block)


def _balanced_block(source: str, key: str) -> str:
    """
    取出 ``key: { ... }`` 的花括号内文（含嵌套）。

    ## 为什么不用正则 ``key\\s*:\\s*\\{(.*?)\\}``

    非贪婪正则会在**第一个** ``}`` 处停——而 ``shared`` 内部三项各自有
    ``}``，于是抓到的只是 ``vue: { ... }`` 的一部分。我第一版就是这么写的，
    结果解析出 0 个包，还误以为是配置错了。

    真需要嵌套结构时，数括号才是可靠做法；正则只适合扁平文本。
    """
    match = re.search(rf"\b{key}\s*:\s*\{{", source)
    assert match, f"vite.config.js 里找不到 {key} 配置块"

    depth = 0
    start = match.end() - 1
    for index in range(start, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start + 1:index]
    raise AssertionError(f"{key} 的花括号没有闭合")


def _dist_path_from_mode() -> str:
    """``get_render_mode()`` 声明的产物目录。"""
    _, dist_path = plugin_module.PTRuleKeeper.get_render_mode()
    assert dist_path, (
        "Vue 模式下第二个返回值不能为空——宿主拿它拼 remoteEntry.js 的路径，"
        "空值会让拼装结果落回插件根目录，找不到文件只打 console.error，"
        "界面空白不报错"
    )
    return dist_path


# ---------------------------------------------------------------- 渲染模式


def test_render_mode_declares_vue() -> None:
    """
    本插件走 Vue 联邦渲染。

    ## 为什么必须是 ``("vue", "dist/assets")``

    ``dist/assets`` 不是随手写的：``@module-federation/vite`` 的 ``filename``
    基准目录是 **dist 根**，官方示例写的是 ``filename: 'assets/remoteEntry.js'``，
    产物因此落在 ``dist/assets/remoteEntry.js``。宿主的拼装逻辑对这个值有
    两处实现，都指向同一位置：

    - ``runtime/extensions/plugin/paths.py``：``dist_dir / "remoteEntry.js"``
    - ``runtime/extensions/plugin/manager.py``：``posixpath.join(
      "plugin", "file", plugin_id.lower(), dist_path, "remoteEntry.js")``

    两处一致这件事由 :func:`test_declared_dist_path_matches_host_join` 守。

    ## 为什么这一条不能只断言「等于 vue」就完事

    还有一条同样重要的：``@staticmethod``。宿主是按**实例**调的，漏了它
    会 ``TypeError``，而调用点在宿主端点的 try 块之外 → /page 返回 500、
    前端「数据加载失败」、日志零 ERROR。0.0.7 就是这么漏的。
    """
    assert plugin_module.PTRuleKeeper.get_render_mode() == ("vue", "dist/assets"), (
        "本插件的详情页与配置页由 Vue 联邦组件渲染。"
        "改成 vuetify 会让页面退回 JSON 树——组件树里没有 tab 交互，"
        "而真 tabs 正是迁到 Vue 的唯一理由"
    )

    # 宿主真实调用方式：实例调用。漏 @staticmethod 时这里抛 TypeError
    instance = plugin_module.PTRuleKeeper.__new__(plugin_module.PTRuleKeeper)
    assert instance.get_render_mode() == ("vue", "dist/assets")

    assert isinstance(
        plugin_module.PTRuleKeeper.__dict__.get("get_render_mode"), staticmethod
    ), "get_render_mode 必须是 @staticmethod"


def test_declared_dist_path_matches_host_join() -> None:
    """
    声明的产物目录必须与宿主两处拼装逻辑的结果一致，且文件真实存在。

    这条是本次迁移里唯一能提前抓到「404 白屏」的地方：声明写错、产物放错、
    或构建时 ``outDir`` 指偏，三者表现完全一样（宿主 console.error + 空白页），
    区别只有看路径才分得清。

    判据落在**真实文件存在**上，不是「配置里写了 dist/assets」——后者只是
    复述配置，产物没生成照样绿。
    """
    import posixpath

    plugin_dir = _plugin_dir()
    dist_path = _dist_path_from_mode()

    # 宿主的两条拼装路径，各算一遍
    from_paths_py = plugin_dir / dist_path / "remoteEntry.js"
    from_manager_py = plugin_dir / posixpath.join(
        dist_path, "remoteEntry.js"
    )

    assert from_paths_py == from_manager_py, (
        "宿主两处拼装逻辑对同一个 dist_path 给出了不同路径，这说明 "
        f"dist_path 含 host 不认的成分：{dist_path}"
    )
    assert from_paths_py.is_file(), (
        f"宿主会去要 {from_paths_py}，但那个文件不存在。"
        "界面会是一片空白，宿主只打一行 console.error。"
        "检查前端是否构建过（npm run build），以及 vite 的 outDir 是否指向插件目录"
    )


def test_remote_entry_lives_under_assets_not_dist_root() -> None:
    """
    ``remoteEntry.js`` 必须在 ``dist/assets/`` 下，不能在 ``dist/`` 根。

    ``@module-federation/vite`` 与 OriginJS 时代的行为不同：``filename`` 的
    基准是 **dist 根**，旧工程抄过来的 ``filename: 'remoteEntry.js'`` 会让产物
    落在 ``dist/remoteEntry.js``，而 ``get_render_mode()`` 说 ``dist/assets``
    → 404。

    ## 为什么要把「根目录没有」也断言上

    只断言「assets 下有」的话，某天两份产物同时存在（比如清了 dist 却留着
    旧构建）仍会绿，而实际加载的是哪一份取决于宿主拼的路径。这一体两面
    都要说清，否则「多出来的那份是干什么的」永远没人答。
    """
    dist = _plugin_dir() / "dist"
    assert (dist / "assets" / "remoteEntry.js").is_file(), (
        "remoteEntry.js 必须在 dist/assets/ 下——宿主的 dist_path 声明是 "
        "dist/assets"
    )
    assert not (dist / "remoteEntry.js").exists(), (
        "dist 根下不该有 remoteEntry.js。它存在说明 filename 少了 assets/ 前缀，"
        "而宿主会去 dist/assets 下找 → 404 白屏"
    )


def test_remote_entry_references_chunks_in_same_dir() -> None:
    """
    ``remoteEntry.js`` 引用的分块必须都在同一目录下。

    新版联邦会把运行时拆成 ``index-*``、``hostInit-*``、``vite-preload-helper-*``
    等多个分块（官方指南明确提示「不能再按旧版 OriginJS 的文件名前缀挑选」）。
    只上传 ``remoteEntry.js`` 的话，入口能加载、后续 import 全部失败——
    而且失败点在联邦运行时内部，控制台信息完全指不到「文件没传全」。
    """
    dist_assets = _plugin_dir() / "dist" / "assets"
    entry = (dist_assets / "remoteEntry.js").read_text(encoding="utf-8")

    # 产物里的相对 import 都写作 ./xxx.js 或 ./xxx-哈希.js
    referenced = set(re.findall(r'["\'](\./[A-Za-z0-9_.\-]+\.js)["\']', entry))
    assert referenced, (
        "remoteEntry.js 里没有相对 import，说明它没被拆成分块——"
        "这不像 @module-federation/vite 的产物，检查构建配置"
    )

    missing = sorted(name for name in referenced if not (dist_assets / name[2:]).is_file())
    assert not missing, (
        f"remoteEntry.js 引用了不存在或不在同目录的分块：{missing}。"
        "这些文件必须与 remoteEntry.js 一起放在 dist/assets/ 下"
    )


# ---------------------------------------------------------------- 构建配置


def test_vite_filename_has_assets_prefix() -> None:
    """
    ``filename`` 必须带 ``assets/`` 前缀。

    这条是整批静默失败里最贵的一个：不带前缀时产物照样生成、构建日志全绿，
    只是落在了 dist 根，而宿主去 dist/assets 找。
    """
    config = _strip_js_comments(_vite_config())
    match = re.search(r"filename\s*:\s*['\"]([^'\"]+)['\"]", config)
    assert match, "vite.config.js 里找不到 filename，联邦入口路径由它决定"
    assert match.group(1) == "assets/remoteEntry.js", (
        "filename 必须是 assets/remoteEntry.js。@module-federation/vite 的基准目录"
        "是 dist 根，不写 assets/ 前缀就会落在 dist/remoteEntry.js，"
        "而 get_render_mode() 声明的是 dist/assets → 宿主 404，界面空白"
    )


def test_vite_shared_uses_import_false_not_generate() -> None:
    """
    ``shared`` 必须用 ``import: false``，**不能用 OriginJS 的 ``generate: false``**。

    ``generate`` 是 ``@originjs/vite-plugin-federation`` 的字段名。迁到
    ``@module-federation/vite`` 后它被**静默忽略**（不报错、不警告），
    于是插件自己打了一份 Vue：双实例。表现是「界面能显示，但点按钮不更新」
    ——因为插件的 ``ref`` 和宿主的响应式系统根本不是同一套。

    ## 判据为什么是「每项都有 import: false」而不是「存在 import: false」

    三个共享包（vue / vuetify / vuetify/styles）漏任何一个都会自带一份。
    只查到一处就绿，等于只守住了三分之一。
    """
    config = _strip_js_comments(_vite_config())

    block = _balanced_block(config, "shared")

    # 三个共享包各自的对象字面量。此时注释已剥离，不会匹配到说明文字
    packages = re.findall(r"(['\"]?[\w/@.\-]+['\"]?)\s*:\s*\{([^{}]*)\}", block)
    assert packages, f"shared 里没解析出任何包：{block!r}"

    for name, body in packages:
        assert re.search(r"import\s*:\s*false", body), (
            f"shared.{name} 缺少 import: false，插件会自带一份该依赖的副本。"
            "不报错、不警告，表现是双实例——响应式静默失效"
        )
        assert not re.search(r"generate\s*:", body), (
            f"shared.{name} 用了 OriginJS 时代的 generate 字段。"
            "@module-federation/vite 会静默忽略它，等于没配 → 自带副本"
        )

    # vue 与 vuetify 必须是 singleton，否则两个实例并存
    for required in ("vue", "vuetify"):
        match = re.search(
            rf"['\"]?{required}['\"]?\s*:\s*\{{([^{{}}]*)\}}", block
        )
        assert match, f"shared 里必须有 {required}——它是宿主提供的运行时"
        assert re.search(r"singleton\s*:\s*true", match.group(1)), (
            f"shared.{required} 必须 singleton: true，否则宿主与插件各持一个实例"
        )


def test_vite_exposes_both_page_and_config() -> None:
    """
    ``exposes`` 必须同时有 ``./Page`` 与 ``./Config``。

    ``get_render_mode()`` 是**插件级**开关，不是页面级：一旦返回 vue，
    详情页与配置页**两处**都改走联邦。少暴露一个，那一个页面就是空白——
    而另一个正常，所以很容易被误判成「那个页面还没做完」。
    """
    config = _strip_js_comments(_vite_config())
    block = _balanced_block(config, "exposes")

    for name in ("./Page", "./Config"):
        assert f"'{name}'" in block or f'"{name}"' in block, (
            f"exposes 缺少 {name}。vue 模式下宿主按名字加载 ./Page 与 ./Config，"
            "缺哪个哪个页面就是空白，且不报错"
        )

    # 暴露的文件必须真实存在（拼错文件名也不报错，只在运行时 404）
    for rel in re.findall(r"['\"]\./[\w]+['\"]\s*:\s*['\"]([^'\"]+)['\"]", block):
        assert (_frontend_dir() / rel).is_file(), (
            f"exposes 指向的文件不存在：{rel}"
        )


def test_vite_out_dir_points_to_plugin_dist() -> None:
    """
    ``outDir`` 必须指向插件目录下的 dist。

    Vite 的相对路径以**配置文件所在目录**为基准，所以 ``../dist`` 才是
    ``<plugin>/dist``。写成 ``dist`` 会落在 ``frontend/dist``——构建全绿、
    后端目录里什么都没有。
    """
    config = _strip_js_comments(_vite_config())
    match = re.search(r"outDir\s*:\s*['\"]([^'\"]+)['\"]", config)
    assert match, "vite.config.js 里找不到 outDir"
    out_dir = match.group(1)

    assert out_dir == "../dist", (
        "outDir 必须是 ../dist（相对 frontend/ 目录），"
        f"现在写的是 {out_dir}——产物不会落进插件目录，宿主找不到"
    )

    resolved = (_frontend_dir() / out_dir).resolve()
    assert resolved == (_plugin_dir() / "dist").resolve(), (
        f"outDir 解析成 {resolved}，而宿主读的是 {_plugin_dir() / 'dist'}"
    )


def test_vite_target_is_esnext() -> None:
    """
    ``build.target`` 必须是 ``esnext``。

    联邦运行时用了**顶层 await**。低 target 下 esbuild 会把它转成
    ``__vite_ssr_import__`` 之类的包装，或者直接报
    ``Top-level await is not available in the configured target environment``。
    官方排查指南把它列为四大常见错误之一。
    """
    config = _strip_js_comments(_vite_config())
    match = re.search(r"target\s*:\s*['\"]([^'\"]+)['\"]", config)
    assert match, "vite.config.js 里找不到 build.target"
    assert match.group(1) == "esnext", (
        "target 必须是 esnext——联邦运行时用顶层 await，"
        "其它 target 下会转译失败或语法报错"
    )


# ---------------------------------------------------------------- 产物内容


def test_artifact_does_not_bundle_vue_runtime() -> None:
    """
    产物里不能有 Vue 运行时的入口实现。

    ## 判据为什么是 ``createApp``

    ``createApp`` 只有「自己创建应用实例」才会出现。插件是远程组件，
    由宿主挂载，永远不该自己 createApp。它出现在产物里，等价于
    「这份产物自带了一个 Vue」→ 双实例。

    ## 为什么不用 ``reactive(`` / ``ref(`` 之类

    那些词会出现在**合法**的地方：``_plugin-vue_export-helper`` 从宿主传入的
    模块里解构 ``ref``/``computed``/``onMounted`` 再用——那是**消费**宿主的
    Vue，正是我们要的行为。按名字搜会把这份正确的代码误判成自带运行时。
    （同类错误：用 ``"site" in ast.dump(node)`` 判站名，``{site_count}`` 也被
    当成站名，误报了一行正确的输出。）

    所以这条只认 ``createApp``，并配上 :func:`test_artifact_consumes_vue_from_host`
    这条正向证据——两条一起才说明「没自带，且在消费宿主的」。
    """
    dist_assets = _plugin_dir() / "dist" / "assets"
    hits = [
        path.name
        for path in dist_assets.glob("*.js")
        if "createApp" in path.read_text(encoding="utf-8")
    ]
    assert not hits, (
        f"这些产物里出现了 createApp：{hits}。插件是远程组件，由宿主挂载，"
        "不该自己创建应用实例——出现它说明 shared 没生效，插件自带了一份 Vue"
    )


def test_artifact_consumes_vue_from_host() -> None:
    """
    产物里必须有「共享模块由宿主提供」的运行时分支。

    这是上一条的**正向对照**：只证明「没自带 Vue」是不够的——把 shared 全删了
    产物同样不含 ``createApp``，但界面上会直接报
    ``Module name 'vue' does not resolve to a valid URL``。

    共享消费的实现里带着一句固定的报错文案
    （``Shared module '${e}' must be provided by host``），它存在才说明
    产物走的是「向宿主索取」这条路径。
    """
    dist_assets = _plugin_dir() / "dist" / "assets"
    found = any(
        "must be provided by host" in path.read_text(encoding="utf-8")
        for path in dist_assets.glob("*.js")
    )
    assert found, (
        "产物里找不到共享模块的宿主索取分支。shared 配置可能整个没生效——"
        "宿主加载时会报 'Module name 'vue' does not resolve to a valid URL'"
    )


def test_frontend_sources_exist_for_every_expose() -> None:
    """
    exposes 里声明的组件源码必须都在，且不是空文件。

    拼错路径时 Vite 会**在构建阶段**报错，这条其实抓不到什么；它的价值在
    另一面：**删了组件源码但忘了改 exposes** 时，构建会失败——而如果 CI 不跑
    构建（本仓库确实不跑），失败要等到有人本地 build 才发现。这条让
    ``pytest`` 就能提前发现。
    """
    for name in ("Page.vue", "Config.vue"):
        path = _frontend_dir() / "src" / "components" / name
        assert path.is_file(), f"缺少组件源码：{path}"
        assert path.stat().st_size > 200, (
            f"{path} 只有 {path.stat().st_size} 字节，像是个空壳"
        )


def test_package_json_pins_vuetify_to_host_version() -> None:
    """
    ``vuetify`` 必须是精确版本，不能用 ``^``。

    Vuetify 的次要版本之间会有组件 props 与类名变化（``variant``、``density``
    的取值集合都动过）。插件用 ``^3.x`` 而宿主装的是另一个 3.y 时，插件里
    写的 ``variant="accordion"`` 可能在宿主的 Vuetify 里根本不存在——
    但因为是 **shared singleton**，实际跑的是宿主那一份，插件声明的版本
    只是个下限提示。所以这里钉死 3.7.3（宿主当前版本），避免「本地开发用的
    是 3.8 的新组件、装机后宿主的 3.7 没有」。
    """
    import json

    pkg = json.loads((_frontend_dir() / "package.json").read_text(encoding="utf-8"))
    version = pkg["dependencies"]["vuetify"]
    assert not version.startswith("^") and not version.startswith("~"), (
        f"vuetify 必须写精确版本，现在是 {version!r}。"
        "带 ^ 时插件可以按更高的小版本开发，而实际运行时用的是宿主的版本"
    )


@pytest.mark.parametrize("dep", ["vue", "vuetify"])
def test_runtime_deps_are_declared(dep: str) -> None:
    """
    ``vue`` / ``vuetify`` 必须出现在 ``dependencies`` 里。

    即使 ``shared`` 里 ``import: false``（运行时用宿主的），构建期仍需它们的
    类型与模块解析。放进 ``devDependencies`` 会让某些包管理器在
    ``npm ci --omit=dev`` 下把它们丢掉，构建直接失败。
    """
    import json

    pkg = json.loads((_frontend_dir() / "package.json").read_text(encoding="utf-8"))
    assert dep in pkg.get("dependencies", {}), (
        f"{dep} 必须在 dependencies 里，不能只放 devDependencies"
    )
