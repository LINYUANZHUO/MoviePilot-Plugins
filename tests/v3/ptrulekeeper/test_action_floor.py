"""
操作按钮的「最短停留」契约。

## 这组用例守的是什么

宿主的进度弹窗存活时间**等于请求耗时**：

    PageRender.vue: openProgressDialog() → await api.post() → finally closeProgressDialog()

而弹窗里的文字是写死的「正在处理...」、``VProgressLinear`` 也没有可注入的百分比。
也就是说，「让用户看到确实在跑」唯一的手段就是**别让请求太快返回**。

本插件三个按钮都不访问站点页面（不抓规则、不爬种子），``_refresh()`` 只是读一次
MP 站点表加内存里的规则字典再算一遍，本地实测几十毫秒。没有下限时弹窗一闪而过，
用户只看到界面抖了一下——既不像「在跑」也不像「跑完了」，还会怀疑按钮坏了。

## 为什么断言「实测耗时」而不是「调没调 sleep」

这一点是踩过的坑：``join(timeout=N)`` 或「先 sleep 再干活」这类写法，
读代码看着都对，实际效果却不满足「至少停留 N 秒」——
- 动作提前完成时，``join(timeout)`` 立刻返回；
- 动作本身耗时 1.5 秒时，再睡 1.2 秒就变成等 2.7 秒。

两种都只有**量出来的时间**能分辨。所以这里一律 ``time.monotonic()`` 掐表。
"""

from __future__ import annotations

import importlib
import time

import pytest


@pytest.fixture
def plugin_init():
    """拿到插件模块本体（用它来改 ``_ACTION_FLOOR_SECONDS``）。"""
    return importlib.import_module("plugins.v3.ptrulekeeper")


@pytest.fixture
def fast_plugin():
    """
    一个动作本身极快的插件实例。

    刻意让 ``_refresh`` 什么都不做：只有这样，返回耗时才**只**由下限决定。
    若动作本身就要 1 秒，测出来 1.2 秒也分不清是「下限生效」还是「本来就这么久」。
    """
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    instance = PTRuleKeeper()
    instance._refresh = lambda: _EmptyReport()
    return instance


class _EmptyReport:
    """满足 ``api_check`` 所需的最小报告对象。"""

    generated_at = "2026-12-11 10:00:00"
    risks: list = []
    summary = "没有需要处理的问题"

    def critical_count(self) -> int:
        return 0

    def warning_count(self) -> int:
        return 0


def _timed(func):
    """执行 func，返回 (结果, 耗时秒数)。"""
    started = time.monotonic()
    result = func()
    return result, time.monotonic() - started


def test_check_waits_for_floor(plugin_init, fast_plugin):
    """
    ``api_check`` 即使瞬间跑完，也要停留够下限。

    这条用例**自己把下限设回来**——conftest 默认置 0 是为了不拖慢其余几百条用例，
    而这条要验的就是下限本身。
    """
    plugin_init._ACTION_FLOOR_SECONDS = 0.5
    try:
        body, elapsed = _timed(fast_plugin.api_check)
    finally:
        plugin_init._ACTION_FLOOR_SECONDS = 0.0

    assert body["success"] is True
    assert elapsed >= 0.5, (
        f"api_check 只用了 {elapsed:.3f}s 就返回，短于 0.5s 的下限。"
        "宿主的进度弹窗会一闪而过，用户看不到任何反馈。"
    )


def test_check_does_not_double_wait(plugin_init, fast_plugin):
    """
    动作本身已经超过下限时，**不能**再多等一个下限。

    这是「先 sleep 再干活」写法的典型错误：动作耗时 0.6s、下限 0.5s，
    正确总耗时约 0.6s，错误写法是 1.1s。用户点了按钮要等一倍的时间，
    而这一倍完全没有意义。
    """
    def _slow_refresh():
        time.sleep(0.4)
        return _EmptyReport()

    fast_plugin._refresh = _slow_refresh
    plugin_init._ACTION_FLOOR_SECONDS = 0.2
    try:
        body, elapsed = _timed(fast_plugin.api_check)
    finally:
        plugin_init._ACTION_FLOOR_SECONDS = 0.0

    assert body["success"] is True
    # 动作 0.4s + 下限 0.2s = 0.6s 是「串行叠加」的错误结果；
    # 正确结果应当接近 0.4s。给足余量，只判「没有明显叠加」。
    assert elapsed < 0.55, (
        f"耗时 {elapsed:.3f}s，接近 0.4s(动作) + 0.2s(下限) 的叠加值。"
        "说明下限是在动作之外硬加的等待，而不是「补足到下限」。"
    )


def test_digest_cooldown_also_waits(plugin_init, fast_plugin):
    """
    冷却分支也要停留够。

    它是最快的一条路径：不发任何东西，只算一个差值。若它不受下限约束，
    用户连点两下会看到弹窗一闪——连「还有 X 秒」这句话都来不及读。
    """
    fast_plugin._digest_cooldown_remaining = lambda: 42.0
    plugin_init._ACTION_FLOOR_SECONDS = 0.4
    try:
        body, elapsed = _timed(fast_plugin.api_digest)
    finally:
        plugin_init._ACTION_FLOOR_SECONDS = 0.0

    assert body["success"] is True
    assert body["data"]["skipped"] is True
    assert elapsed >= 0.4, (
        f"冷却分支只用了 {elapsed:.3f}s，用户读不到「还有 42 秒」这句提示"
    )


def test_export_failure_also_waits(plugin_init, fast_plugin):
    """
    失败分支同样要停留。

    ``success: False`` 在界面上**完全静默**：``commonAction`` 的 catch 只做
    ``console.error``。若失败时弹窗一闪而过，用户看到的就是「点了没反应」，
    而这和「插件坏了」在观感上没有区别。
    """
    fast_plugin._user_rules = lambda: ({}, [])
    fast_plugin._current_stats = lambda: {}
    plugin_init._ACTION_FLOOR_SECONDS = 0.4
    try:
        body, elapsed = _timed(fast_plugin.api_export)
    finally:
        plugin_init._ACTION_FLOOR_SECONDS = 0.0

    assert body["success"] is False
    assert elapsed >= 0.4, (
        f"导出失败分支只用了 {elapsed:.3f}s。失败提示是静默的，"
        "停留不够等于用户什么都没看到。"
    )


def test_endpoints_stay_synchronous():
    """
    三个端点必须是**同步 def**。

    ``time.sleep`` 在同步端点里是安全的（FastAPI 把它丢进线程池）；一旦有人把
    ``api_check`` 改成 ``async def``，这段等待会卡死整个事件循环——
    表现是「点了按钮，整个 MoviePilot 界面都不动了」，而且日志里没有任何错误。
    这种问题从代码上很难一眼看出，所以用 AST 钉住函数类型。
    """
    import ast
    from pathlib import Path

    source = Path(__file__).resolve().parents[3] / "plugins.v3" / "ptrulekeeper" / "__init__.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))

    targets = {"api_check", "api_digest", "api_export"}
    found: dict = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in targets:
                found[node.name] = isinstance(node, ast.AsyncFunctionDef)

    assert set(found) == targets, f"没找到这些端点：{targets - set(found)}"
    for name, is_async in found.items():
        assert not is_async, (
            f"{name} 被改成了 async def。它内部有 time.sleep，"
            "在事件循环里会阻塞整个 MoviePilot。"
        )
