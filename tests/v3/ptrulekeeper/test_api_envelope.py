"""
插件 API 响应格式契约。

这里守住的是**一整个界面功能失效的根因**，值得单独一个文件。

## 事故经过

页面上的「立即检查」「发送摘要」「导出规则库」三个按钮全部报
「服务器返回了无效响应」，但后端日志显示 HTTP 200、JSON 也合法。
排查到最后发现是响应结构的问题：

前端 ``src/components/render/PageRender.vue`` 里的按钮执行的是

```js
await api.post(api_path, params)   // 注意是 @/api，不是 pluginApi
```

``@/api`` 这个客户端在 ``src/api/client.ts`` 里会先做 ``isApiResponse()`` 校验：

```js
if (keys.length !== 3 || !keys.every(k => k === 'success' || k === 'message' || k === 'data'))
    return false
```

**键必须恰好三个**，业务数据只能放在 ``data`` 里。我们原来返回的是
``{success, summary, critical, warning, generated_at}``（5 个键）和
``{success, message}``（2 个键），两个方向都因为键数不对被判成
``invalid-envelope``，前端就弹「服务器返回了无效响应」。

## 为什么用 ``is_api_response`` 断言而不是只查键名

把这段 JS 判定逻辑一比一翻译成 Python 放在测试里，是为了让测试和前端**同源**。
只写 ``assert "data" in body`` 这种断言，将来前端改了校验规则（比如允许额外键）
测试仍然绿，但界面又坏了。这里宁可多写几行，也要贴着对方的实现。
"""

from __future__ import annotations

import pytest

from plugins.v3.ptrulekeeper.__init__ import _fail, _ok  # type: ignore[import-not-found]


def is_api_response(value: object) -> bool:
    """
    前端 ``src/api/client.ts::isApiResponse`` 的 Python 等价实现。

    任何一处条件改了，这里要跟着改——这正是它存在的意义：
    一旦前端放宽或收紧校验，这个测试会提醒我们重新核对。
    """
    if not value or not isinstance(value, dict):
        return False
    keys = list(value.keys())
    if len(keys) != 3:
        return False
    if not all(k in ("success", "message", "data") for k in keys):
        return False
    return (
        isinstance(value["success"], bool)
        and isinstance(value["message"], str)
        and "data" in value
    )


# ---------------------------------------------------------------- 辅助函数本身


def test_ok_produces_envelope() -> None:
    """_ok() 必须产出恰好三键，且 data 原样携带。"""
    body = _ok("完成", {"count": 3})
    assert is_api_response(body)
    assert body["success"] is True
    assert body["message"] == "完成"
    assert body["data"] == {"count": 3}


def test_ok_without_data_still_has_three_keys() -> None:
    """
    _ok() 不传 data 时，键数仍必须是三。

    这是最容易破的地方：只写 ``{success, message}`` 就只剩两个键，
    前端直接判错。所以 data 必须显式存在，值为 None 也算存在。
    """
    body = _ok("摘要已发送")
    assert is_api_response(body)
    assert set(body) == {"success", "message", "data"}
    assert body["data"] is None


def test_fail_produces_envelope() -> None:
    """_fail() 同样必须产出合法信封，失败也是合法响应而非格式错误。"""
    body = _fail("出错了")
    assert is_api_response(body)
    assert body["success"] is False
    assert body["message"] == "出错了"
    assert body["data"] is None


def test_fail_with_data_produces_envelope() -> None:
    """失败时也可以带回详情，放在 data 里。"""
    body = _fail("导入包没有可用规则", {"problems": ["第 3 行缺 domain"]})
    assert is_api_response(body)
    assert body["data"]["problems"] == ["第 3 行缺 domain"]


# ---------------------------------------------------------------- 反例（回归防护）


@pytest.mark.parametrize(
    "bad_body",
    [
        pytest.param({"success": True, "message": "ok"}, id="只有两个键"),
        pytest.param(
            {"success": True, "summary": "x", "critical": 0, "warning": 0},
            id="业务字段平铺在顶层",
        ),
        pytest.param({"success": True, "message": "ok", "data": None, "extra": 1},
                     id="多一个键"),
        pytest.param({"success": "yes", "message": "ok", "data": None},
                     id="success 不是布尔"),
        pytest.param({"success": True, "message": None, "data": None},
                     id="message 不是字符串"),
        pytest.param([], id="顶层是数组"),
        pytest.param(None, id="空响应"),
    ],
)
def test_old_shapes_are_rejected(bad_body: object) -> None:
    """
    固化我们曾经写错的那几种结构，确认校验函数确实能识别出来。

    这些不是"测校验函数写错了"，而是把事故现场留下来：
    以后有人图省事把 summary 直接放顶层，这条会立刻红。
    """
    assert not is_api_response(bad_body)


# ---------------------------------------------------------------- 端点级验证
#
# 这里不打桩到类上再传假实例——那样 patch 上去的是普通函数，通过类访问会变成
# 未绑定函数，self 错位。直接用 SimpleNamespace 把"已绑定"的方法装上去，
# 端点拿到的就是它期望的 self。


def _make_plugin(**overrides):
    """构造只含端点所需属性的替身。"""
    from types import SimpleNamespace

    base = {
        "_report": None,
        "_refresh": lambda: None,
        "send_digest": lambda: False,
        # api_digest 先查冷却再决定发不发，替身必须能回答这个问题
        "_digest_cooldown_remaining": lambda: 0.0,
        "_user_rules": lambda: ({}, []),
        "_current_stats": lambda: {},
        # get_api 会引用这些名字做端点绑定，替身必须存在
        "api_check": lambda: None,
        "api_digest": lambda: None,
        "api_export": lambda: None,
        "api_import": lambda content="", overwrite=True: None,
        "api_report": lambda: None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_check_success_shape(monkeypatch) -> None:
    """api_check 成功时把摘要放进 data，顶层只有三键。"""

    class _Report:
        generated_at = "2026-12-09 11:00:00"
        risks: list = []

        def critical_count(self):
            return 2

        def warning_count(self):
            return 5

    from plugins.v3.ptrulekeeper import PTRuleKeeper
    import plugins.v3.ptrulekeeper as mod

    monkeypatch.setattr(mod, "render_reply_card", lambda report: "摘要文本")

    plugin = _make_plugin(_refresh=lambda: _Report())
    body = PTRuleKeeper.api_check(plugin)
    assert is_api_response(body)
    assert body["success"] is True
    assert body["data"]["critical"] == 2
    assert body["data"]["warning"] == 5
    assert body["data"]["summary"] == "摘要文本"
    # 业务字段都不能漏到顶层
    assert "critical" not in body and "summary" not in body


def test_check_message_reflects_severity(monkeypatch) -> None:
    """提示语要说人话：有严重项就说几项，没有就说没发现问题。"""

    class _Report:
        generated_at = "2026-12-09 11:00:00"
        risks: list = []

        def critical_count(self):
            return 3

        def warning_count(self):
            return 9

    import plugins.v3.ptrulekeeper as mod
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    monkeypatch.setattr(mod, "render_reply_card", lambda report: "摘要")
    body = PTRuleKeeper.api_check(_make_plugin(_refresh=lambda: _Report()))
    assert "3" in body["message"] and "立即处理" in body["message"]


def test_check_failure_shape() -> None:
    """api_check 内部异常时返回合法信封，而不是把异常抛给前端。"""

    def boom():
        raise RuntimeError("采集炸了")

    from plugins.v3.ptrulekeeper import PTRuleKeeper

    body = PTRuleKeeper.api_check(_make_plugin(_refresh=boom))
    assert is_api_response(body)
    assert body["success"] is False
    assert "采集炸了" in body["message"]


def test_digest_failure_shape() -> None:
    """api_digest 未发送成功时是 success=False，但仍须通过格式校验。"""
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    body = PTRuleKeeper.api_digest(_make_plugin(send_digest=lambda: False))
    assert is_api_response(body)
    assert body["success"] is False
    # 提示语要说明"为什么没发"，而不是干巴巴一句失败
    assert "未启用" in body["message"] or "通知" in body["message"]


def test_digest_success_shape() -> None:
    """发送成功时 message 要有明确交代。"""
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    body = PTRuleKeeper.api_digest(_make_plugin(send_digest=lambda: True))
    assert is_api_response(body)
    assert body["success"] is True
    assert "已发送" in body["message"]


def test_export_empty_but_has_builtin() -> None:
    """
    库里有内置预置、但用户没录入任何规则——**这是绝大多数用户的真实状态**。

    用户刚在页面上看到「46 条规则信息缺失」「1 站未记录登录日期」，紧接着点
    导出得到「没有可导出的规则」，很容易读成"我的数据丢了"。所以文案必须
    说清：这 N 条都是内置预置，随插件一起分发，等你录入自己的规则才有可导的。
    """
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    stats = {"total": 42, "by_source": {"builtin": 42}}
    body = PTRuleKeeper.api_export(_make_plugin(_current_stats=lambda: stats))
    assert is_api_response(body)
    assert body["success"] is False
    assert "预置" in body["message"], "必须点明这些是内置预置"
    assert "42" in body["message"], "要报出具体条数，否则用户不知道丢了没有"
    assert "录入" in body["message"], "要告诉用户之后怎么才能有可导的内容"


def test_export_empty_and_empty_library() -> None:
    """规则库连预置都没有——那是真的没数据，应指向添加站点而不是提预置。"""
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    body = PTRuleKeeper.api_export(_make_plugin())
    assert is_api_response(body)
    assert body["success"] is False
    assert "空" in body["message"]
    assert "添加站点" in body["message"], "空库要给下一步动作"


def test_export_success_shape(monkeypatch) -> None:
    """导出成功时正文放在 data.content，顶层不出现内容字段。"""
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    class _Rule:
        pass

    import plugins.v3.ptrulekeeper as mod

    monkeypatch.setattr(mod, "export_bundle", lambda rules, meta: '{"rules": []}')
    plugin = _make_plugin(_user_rules=lambda: ({"a.com": _Rule()}, []))
    body = PTRuleKeeper.api_export(plugin)
    assert is_api_response(body)
    assert body["success"] is True
    assert body["data"]["count"] == 1
    assert body["data"]["content"] == '{"rules": []}'
    assert "content" not in body


def test_import_empty_shape() -> None:
    """导入空内容也要是合法信封。"""
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    body = PTRuleKeeper.api_import(_make_plugin(), content="")
    assert is_api_response(body)
    assert body["success"] is False


def test_report_without_check_shape() -> None:
    """没检查过时 /report 返回合法信封，data 为空。"""
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    body = PTRuleKeeper.api_report(_make_plugin())
    assert is_api_response(body)
    assert body["success"] is False
    assert body["data"] is None


def test_all_endpoints_declare_post_or_get() -> None:
    """
    声明的每个端点都必须能在封面上被调用到。

    这条挡的是"加了端点却忘了给 methods"——宿主注册时会因缺少 methods
    直接跳过，表现还是"按钮点了没反应"。
    """
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    declared = PTRuleKeeper.get_api(_make_plugin())
    assert declared
    for api in declared:
        assert api.get("path", "").startswith("/")
        assert api.get("methods")
        assert callable(api.get("endpoint"))
        assert api.get("auth") in ("bear", "apikey", None)


def test_config_endpoint_removed() -> None:
    """
    /config 已在 0.0.7 移除，不该再注册。

    它当初只为 Vue 设置弹窗的 initialConfig 兜底。改回 JSON 模式后
    宿主的 model 由 get_form() 直接给出，没有使用场景。
    留着它会让人以为还有一份「接口回填」的路径要维护。
    """
    from plugins.v3.ptrulekeeper import PTRuleKeeper

    paths = [api["path"] for api in PTRuleKeeper.get_api(_make_plugin())]
    assert "/config" not in paths, "/config 是 Vue 时代的兜底接口，JSON 模式下不该存在"
