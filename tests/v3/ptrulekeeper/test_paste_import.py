"""
配置页「粘贴即导入」的行为契约。

## 为什么要走「保存」而不是按钮

配置页和详情页的事件不是一套东西，这点在前端源码里是硬约束：

``src/components/render/PageRender.vue``（详情页）::

    const func = async () => { await commonAction(attr['api'], attr['method'], attr['params']) }

``src/components/render/FormRender.vue``（配置页）::

    } else if (key.startsWith('on')) {
      if (typeof value === 'string') {
        const handler = new Function('model', 'event', `... return (${value})(event); `)

**配置页的 ``onxxx`` 只接受一段 JS 函数字符串**，不认 ``{api, method}``。
而且 ``PluginConfigDialog.vue`` 只把 ``:api`` 传给 Vue 联邦组件，
``FormRender`` 拿不到 API 客户端——配置页里根本没法发请求。

所以配置页唯一的请求路径是那个「保存」按钮
（``api.put(`plugin/${id}`, ...)`` → 宿主 ``PluginConfigCommand.update()``
→ ``initialize()`` → ``init_plugin(config)``）。

## 由此必须解决的重复导入

``init_plugin`` 每次插件加载都会跑。如果只是「看到内容就导入」，那么：
改个 cron 重新保存 → 同一份内容再导一次；重启 MoviePilot → 再导一次。
导入是整库覆盖写，重复执行会把用户后来手工改过的条目打回去。

解法是**消费即清空**：读走内容后立刻 ``update_config`` 把它置空。
这里的用例守的就是这条——不是「导进去了」，而是「不会导第二次」。
"""

from __future__ import annotations

import json

import pytest

from plugins.v3.ptrulekeeper import PTRuleKeeper

# 一份最小可用的导入包：只填必填项以外的字段，走 dict 形式（用户粘贴的常见形态）
SAMPLE_BUNDLE = json.dumps({
    "example.org": {"name": "示例站", "hr_seed_hours": 72, "hr_deadline_days": 14},
    "another.net": {"name": "另一站", "hr_mode": "partial"},
}, ensure_ascii=False)


@pytest.fixture
def plugin():
    """未启用的插件实例，存储走 FakePluginBase 的内存字典。"""
    return PTRuleKeeper()


def _rules_of(instance: PTRuleKeeper) -> dict:
    """读插件当前的用户规则库（不含内置预置）。"""
    rules, _ = instance._user_rules()
    return rules


def test_paste_import_writes_rules(plugin):
    """粘贴内容 + 保存 → 规则进库。"""
    plugin.init_plugin({"enabled": True, "import_rules": SAMPLE_BUNDLE})

    rules = _rules_of(plugin)
    assert "example.org" in rules, "粘贴的规则没有进库"
    assert rules["example.org"].hr_seed_hours == 72
    assert rules["another.net"].name == "另一站"


def test_paste_import_clears_field(plugin):
    """
    导入后配置字段必须被清空。

    这是「不重复导入」的实现手段：内容被消费掉，下一次 ``init_plugin``
    看到的是空字符串，自然不会再导一遍。
    """
    plugin.init_plugin({"enabled": True, "import_rules": SAMPLE_BUNDLE})

    config = plugin.get_config()
    assert config is not None, "导入后应当把清空后的配置写回，否则重启会重复导入"
    assert not config.get("import_rules"), (
        f"导入后 import_rules 应当被清空，实际是 {config.get('import_rules')!r}"
    )


def test_second_init_does_not_reexport(plugin):
    """
    第二次初始化不能重复导入。

    做法：导入后手工改一条规则，再跑一次 ``init_plugin``。若重复导入了，
    覆盖写会把手工改动打回原样。
    """
    plugin.init_plugin({"enabled": True, "import_rules": SAMPLE_BUNDLE})

    # 模拟用户导入后手工微调
    rules = _rules_of(plugin)
    rules["example.org"].hr_seed_hours = 48.0
    plugin._rules_store.save_rules(rules)

    # 第二次初始化：带的是已清空的配置（真实宿主保存后的样子）
    plugin.init_plugin(plugin.get_config() or {})

    assert _rules_of(plugin)["example.org"].hr_seed_hours == 48.0, (
        "第二次初始化把导入又跑了一遍，覆盖掉了用户的手工修改"
    )


def test_bad_json_reports_problem_without_raising(plugin):
    """
    粘贴了坏 JSON 时不能抛异常。

    宿主调用 ``init_plugin`` 的地方没有 try 兜底，异常会让插件加载失败，
    用户看到的是「插件坏了」而不是「这段内容格式不对」。
    """
    plugin.init_plugin({"enabled": True, "import_rules": "{这不是 JSON"})

    assert plugin.get_state() is True, "坏内容不应导致插件不可用"
    assert _rules_of(plugin) == {}, "坏内容不应该写进任何规则"


def test_bad_json_keeps_content_for_retry(plugin):
    """
    导入失败时**不能**清空粘贴内容。

    清空的目的是防重复导入；导入根本没成功时清空，等于让用户重打一遍。
    这一条和「导入成功要清空」是相反方向的两个要求，很容易只做对一边。

    判据读内存里的 ``_config`` 而不是 ``get_config()``：后者是
    ``FakePluginBase`` 里 ``update_config`` 写过才有内容的副本，而失败分支
    按设计就不会写配置——读它只能得到一个「配置不存在」的假阳性。
    """
    plugin.init_plugin({"enabled": True, "import_rules": "{这不是 JSON"})

    assert plugin._config.get("import_rules") == "{这不是 JSON", (
        "导入失败却把内容清掉了，用户得重新粘贴一遍"
    )


def test_empty_content_is_noop(plugin):
    """空白内容不触发导入、也不写配置。"""
    plugin.init_plugin({"enabled": True, "import_rules": "   "})

    assert _rules_of(plugin) == {}
    assert not plugin._config.get("import_rules", "").strip(), "空白内容不该被消费"
    # 没有可导入的内容时不该产生一次配置写操作
    assert plugin.get_config() is None, "空白内容不该触发配置回写"


def test_form_has_paste_textarea(plugin):
    """配置表单里必须有这个粘贴框，否则用户没有入口。"""
    from tests.v3.ptrulekeeper.test_host_contract_ruleskeeper import _collect_models

    form, defaults = plugin.get_form()
    assert "import_rules" in _collect_models(form), "配置表单里没有粘贴框"
    assert "import_rules" in defaults, "import_rules 必须在默认配置里，否则保存时被丢弃"


def test_form_textarea_uses_whitelisted_component(plugin):
    """
    粘贴框用 ``VTextarea`` 而不是 ``VAceEditor``。

    ``FormRender.vue`` 的 ``resolveComponent`` 对未注册组件会返回一个
    渲染成空白的占位，不报错。``VAceEditor`` 在前端确实注册了
    （``vue3-ace-editor``），但本项目测试白名单只覆盖 ``VTextarea``——
    白名单是「已验证在这些页面上渲染正常」的清单，加新组件得先验证，
    所以这里选不需要验证的那个。
    """
    form, _ = plugin.get_form()

    components: set = set()
    stack = list(form)
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if "component" in node:
                components.add(node["component"])
            for value in node.values():
                if isinstance(value, (list, dict)):
                    stack.append(value)
        elif isinstance(node, list):
            stack.extend(node)

    assert "VTextarea" in components
    assert "VAceEditor" not in components


def test_page_points_to_config_page_not_missing_button(plugin):
    """
    详情页空态文案不能指向本页不存在的入口。

    原来的文案是「先在 MoviePilot 添加站点，或点下方『录入规则』」，
    但详情页上从来没有那个按钮——用户按图索骥会找不到入口。

    「录入规则」本身是**合法**的称呼（配置页里就有这个分组），
    所以不能简单断言这个词不出现，那会把正确文案也判成缺陷。
    真正要守的是：**不能让人在本页找入口**——不能出现「点下方」这类
    指向当前页的指示，提到录入时必须说清在「设置页」。
    """
    page = plugin.get_page()
    joined = _page_texts(page)
    if "录入规则" in joined:
        assert "点下方" not in joined, (
            "文案还在让用户点本页下方找入口，但详情页上没有那个按钮"
        )
        assert "设置页" in joined, (
            "提到了「录入规则」却没说在哪个页面，用户会在详情页上找"
        )


def _page_texts(page: list) -> str:
    """
    收集详情页 JSON 里的全部可见文案。

    只沿 ``content`` 递归。**不要**顺手把 ``node.values()`` 全扫一遍：
    ``props`` 会被当作子节点再走一次，同一条 text 于是被收两遍，
    进而让「某句话出现几次」这类断言失去意义（第一版就踩了这个坑，
    误以为页面把回执渲染了两遍）。
    """
    texts: list = []
    stack = list(page)
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        if isinstance(node.get("text"), str):
            texts.append(node["text"])
        props = node.get("props")
        if isinstance(props, dict) and isinstance(props.get("text"), str):
            texts.append(props["text"])
        content = node.get("content")
        if isinstance(content, (list, dict)):
            stack.append(content)
    return "".join(texts)


def test_import_notice_is_taken_by_report_in_vue_mode(plugin):
    """
    Vue 模式下，回执必须由 ``api_report()`` 取出，**不是** ``get_page()``。

    ## 为什么这条在 0.0.27 变了

    宿主在 vue 模式下仍然会调一次 ``get_page()``——它要拿 ``render_mode``
    字段——但返回的页面树被**直接丢弃**（``PluginDataDialog.loadPluginUIData``
    只在 ``render_mode === 'vuetify'`` 时才把 ``result.page`` 装进列表）。
    也就是说这个返回值的消费者不存在。

    若 ``get_page()`` 仍然 take，回执就被一个没人看的返回值吞掉：用户
    从配置页导入完切回详情页，**什么都看不到**，而后端日志一切正常
    （导入成功、回执已设置、也已取出——只是取给了一个丢弃值）。

    这是「读了但没进模型」的同类：**取了但没人看见**。两种模式都没有报错，
    只有对照「谁消费这个返回值」才查得出来。

    ## 所以两种模式要分别断言

    - vue（当前）：``get_page()`` 反复调都不消费，``api_report()`` 取一次就清。
    - 若哪天回退到 JSON：``get_page()`` 恢复 take 语义。这条测试同时守两端，
      回退时它会变红，提醒把那半边的行为也切回去。
    """
    from plugins.v3.ptrulekeeper.payload import report_payload as _rp  # noqa: F401

    plugin.init_plugin({"enabled": True, "import_rules": SAMPLE_BUNDLE})

    mode, _ = plugin.get_render_mode()

    # ---- Vue 模式：get_page 只 peek，绝不消费 ----
    first_page = _page_texts(plugin.get_page())
    assert "已导入" in first_page, "导入成功后第一次渲染应当给出回执"

    second_page = _page_texts(plugin.get_page())
    assert "已导入" in second_page, (
        "Vue 模式下 get_page 的返回值会被宿主丢弃，它不该消费回执。"
        "这里若变红，说明有人把 take 语义加回去了——用户会看不到导入结果"
    )

    # ---- 真正的取出口：api_report ----
    envelope = plugin.api_report()
    assert envelope["success"] is True
    assert "已导入" in (envelope["data"].get("notice") or ""), (
        "Vue 详情页从 /report 取数据，回执必须出现在这里，否则用户永远看不到"
    )

    # 取过一次就清：再次请求不该重复出现
    again = plugin.api_report()
    assert not again["data"].get("notice"), (
        "回执是一次性动作的结果，第二次请求还带着它，会被读成当前状态"
    )

    # ---- 回退到 JSON 模式时，get_page 必须恢复 take 语义 ----
    if mode != "vue":
        # 这条分支现在不会走到，留在代码里是为了让回退时能立刻发现
        assert "已导入" not in _page_texts(plugin.get_page())


def test_failure_notice_lasts_until_resolved(plugin):
    """
    失败提示则**不能**只显示一次。

    成功是「做完了」，失败是「还没做完」——用户可能关掉页面去查格式，
    回来时还需要看到哪里错了。所以只有成功回执是一次性的。
    """
    plugin.init_plugin({"enabled": True, "import_rules": "{这不是 JSON"})

    assert "解析失败" in _page_texts(plugin.get_page()), "坏内容应当在页面上说明原因"
    assert "解析失败" in _page_texts(plugin.get_page()), (
        "失败提示第二次渲染就消失了，用户回来时看不到哪里错了"
    )
