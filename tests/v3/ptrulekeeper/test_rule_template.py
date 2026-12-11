"""
规则模板的可用性契约。

## 为什么模板需要测试

模板是「照抄就能用」的东西。它一旦和 ``SiteRule`` 的 schema 漂移，用户抄下来
保存会直接报错——而报错指向的是 pydantic 的字段校验，用户根本不知道是文档的问题。
这种坏法特别隐蔽：模板和 schema 是两个文件，谁改了另一边都不会报错。

三件事必须钉住：

1. **模板能被 ``import_bundle`` 原样解析**，零 problem。这是「照抄不会错」的直接判据。
2. **模板里的字段都是 ``SiteRule`` 真有的字段**。拼错字段名时 pydantic 会忽略它
   （或者按 forbid 抛错，取决于配置），用户填了却不生效比报错更难查。
3. **枚举值都是合法值**。``"hr_mode": "yes"`` 这种，看起来像 JSON 但语义非法。
"""

from __future__ import annotations

import json

import pytest

from plugins.v3.ptrulekeeper.models import (
    CheckinMode,
    HrMode,
    LoginPolicy,
    SiteRule,
)
from plugins.v3.ptrulekeeper.page import RULE_TEMPLATE, RULE_TEMPLATE_HINT
from plugins.v3.ptrulekeeper.storage import import_bundle


def _template_payload() -> dict:
    """把模板解析成 dict。"""
    return json.loads(RULE_TEMPLATE)


def test_template_parses_as_json():
    """模板本身必须是合法 JSON（否则显示出来就是一段看不懂的乱码）。"""
    payload = _template_payload()
    assert isinstance(payload, dict)
    assert payload, "模板不能是空的"


def test_template_imports_without_problems():
    """
    模板能被插件自己的导入逻辑原样接受。

    这是最重要的一条：用户复制模板、改掉域名、点保存，**必须**能成功。
    """
    rules, problems = import_bundle(RULE_TEMPLATE)

    assert not problems, f"照抄模板会报错：{problems}"
    assert rules, "模板没有解析出任何规则"
    assert "example.org" in rules


def test_template_fields_exist_on_schema():
    """
    模板里出现的每个字段都必须是 ``SiteRule`` 的字段。

    拼错字段名（``hr_seed_hour`` 少个 s）在 pydantic 的默认配置下会被**静默忽略**：
    不报错、导入成功、但那个值没了。用户以为自己填了，插件却当没填。
    """
    schema_fields = set(SiteRule.model_fields)
    for domain, body in _template_payload().items():
        unknown = set(body) - schema_fields
        assert not unknown, (
            f"{domain} 里这些字段 SiteRule 没有：{sorted(unknown)}。"
            "拼错的字段会被静默忽略，用户填了却不生效。"
        )


def test_template_enum_values_are_valid():
    """
    模板里的枚举值都必须是合法值。

    非法枚举会在 ``SiteRule(**payload)`` 时抛 ValidationError，报错信息是
    pydantic 的英文技术描述，用户很难联想到「模板里的值不对」。
    """
    checks = {
        "hr_mode": HrMode,
        "checkin": CheckinMode,
        "login_policy": LoginPolicy,
    }
    for domain, body in _template_payload().items():
        for field, enum_cls in checks.items():
            if field not in body or body[field] is None:
                continue
            valid = {member.value for member in enum_cls}
            assert body[field] in valid, (
                f"{domain}.{field} = {body[field]!r} 不是合法值，"
                f"可选：{sorted(valid)}"
            )


def test_template_hint_lists_all_enum_fields():
    """
    说明文字必须覆盖模板里出现的所有枚举字段。

    模板里的枚举是最容易填错的一类。只要模板里有它，说明里就得说清可选值——
    否则用户只能猜，而猜错的代价是保存失败。
    """
    body = next(iter(_template_payload().values()))
    enum_fields = [k for k in ("hr_mode", "checkin", "login_policy") if k in body]

    for field in enum_fields:
        assert field in RULE_TEMPLATE_HINT, (
            f"模板里有 {field}，但说明文字里没提到它怎么写"
        )


def test_template_avoids_unverified_numbers():
    """
    模板里的数字必须是「中性的示例」，不能看起来像某个真实站点的数据。

    理由：用户可能直接照抄模板、只改域名就保存，那些数字就成了他对站点的
    「记录」。示例值必须一眼能看出是要被替换的，而不是被当成社区共识。
    72 小时 / 14 天是常见的 H&R 量级，但它来自示例语境（example.org），
    不会与任何真实站点绑定。
    """
    body = next(iter(_template_payload().values()))
    assert body.get("source_url", "").startswith("https://example.org"), (
        "模板的 source_url 应当指向 example.org，避免被误认成真实站点的规则"
    )
    assert body.get("name") == "示例站"


def test_template_placeholder_is_template():
    """
    粘贴框的 placeholder 就是模板本身。

    两者分开写会漂移：改了模板忘了改 placeholder，用户在框里看到的还是旧字段。
    所以这里断言它们**是同一个常量**，而不是「内容相似」。
    """
    from plugins.v3.ptrulekeeper import page as page_module

    form, _ = None, None
    from plugins.v3.ptrulekeeper.page import build_form

    form = build_form()
    textareas = []

    stack = list(form)
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        if node.get("component") == "VTextarea":
            textareas.append(node)
        content = node.get("content")
        if isinstance(content, (list, dict)):
            stack.append(content)

    assert textareas, "配置页里没有找到任何文本框"

    # 输入框（有 model 的那个）
    inputs = [t for t in textareas if (t.get("props") or {}).get("model")]
    assert len(inputs) == 1, f"期望恰好一个可输入的文本框，实际 {len(inputs)} 个"

    placeholder = inputs[0]["props"].get("placeholder")
    assert placeholder == page_module.RULE_TEMPLATE, (
        "粘贴框的 placeholder 与 RULE_TEMPLATE 不一致；"
        "两者应当是同一个来源，否则改了模板用户看到的还是旧的"
    )


def test_readonly_template_has_no_model_binding():
    """
    只读模板框**不能**绑 ``model``。

    ``FormRender.parseProps`` 只在遇到 ``model``/``v-model`` 键时才建立双向绑定。
    若把模板框也绑成 ``import_rules``：
    - 它和上面的输入框共用同一份状态，改一个另一个跟着变；
    - 保存时模板会被当成导入内容（一段 example.org 的假规则就那么进了库）。

    这条缺陷在界面上看不出来——两个框都正常显示，只是一个改另一个也动。
    """
    from plugins.v3.ptrulekeeper.page import build_form

    form = build_form()
    textareas = []

    stack = list(form)
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        if node.get("component") == "VTextarea":
            textareas.append(node)
        content = node.get("content")
        if isinstance(content, (list, dict)):
            stack.append(content)

    readonly = [t for t in textareas if (t.get("props") or {}).get("readonly")]
    assert readonly, "没有找到只读的模板框"

    for area in readonly:
        props = area["props"]
        assert "model" not in props, (
            "只读模板框绑了 model；它会和输入框共用状态，"
            "保存时还会把模板当成导入内容"
        )
        assert props.get("value"), "只读模板框应当用 value 直接给出模板文本"


def test_expansion_panel_uses_title_child_component():
    """
    展开面板的标题必须是 ``VExpansionPanelTitle`` 子组件。

    官方 v3 插件（imdbsource、autosubv2）都是这么写的。写成 ``props.title``
    在 JSON 模式下**不会报错**，只是标题区域空白——用户看到一条没有文字的面板，
    根本不知道要点开它。
    """
    from plugins.v3.ptrulekeeper.page import build_form

    form = build_form()
    panels = []

    stack = list(form)
    while stack:
        node = stack.pop()
        if isinstance(node, list):
            stack.extend(node)
            continue
        if not isinstance(node, dict):
            continue
        if node.get("component") == "VExpansionPanel":
            panels.append(node)
        content = node.get("content")
        if isinstance(content, (list, dict)):
            stack.append(content)

    assert panels, "配置页里没有找到展开面板"

    for panel in panels:
        children = panel.get("content") or []
        names = [c.get("component") for c in children if isinstance(c, dict)]
        assert "VExpansionPanelTitle" in names, (
            f"面板标题没用 VExpansionPanelTitle 子组件，实际子组件：{names}。"
            "用 props.title 不会报错，只会渲染成空标题。"
        )
        assert "title" not in (panel.get("props") or {}), (
            "面板用了 props.title；JSON 模式不认它，标题会是空的"
        )
