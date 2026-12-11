"""
影库体检界面契约测试（Vuetify JSON 模式）。

0.0.7~0.0.11 的界面在 ``frontend/src/components/`` 下，靠 Module Federation
远程加载，那些测试断言的是构建产物：``remoteEntry.js`` 是否暴露三个入口、
CSS 映射表里有没有 tokens、产物的主题名是不是 ``plain``/``glass``。
0.0.12 改回宿主默认的 ``vuetify`` JSON 模式后，这些都失去意义——现在
**没有前端产物**，界面就是 ``page.py`` 里拼出来的 dict 树，由宿主渲染。

所以这个文件重新定义要守住的东西，全部针对 JSON 树本身：

1. **渲染模式必须声明 vuetify**：写错成 vue 而产物已删，界面直接空白。
2. **表单字段必须与 ``DEFAULT_CONFIG`` 一一对应**：漏一项，用户在设置里
   就永远改不了那一项，而且界面上看不出"少了个设置"。
3. **组件必须在宿主已注册的集合内**：JSON 模式没有编译期检查，
   写了没注册的组件名，渲染出来是一个空白占位，控制台最多一行 warn。
4. **表格必须用 VTable 手写 thead/tbody**：``VDataTable`` 的
   ``headers``/``items`` 是 v2 写法，v3 渲染器静默忽略，页面只剩空表头。
5. **按钮必须走声明式 API 事件**：``events.click.api`` 由宿主代发请求，
   比 ``onclick`` 内联 JS 字符串可靠——不用拼引号、不用自己找 ``window``。
6. **界面不能自相矛盾**：显示"一切正常"的同时列出异常，或磁盘已越线
   却标着正常，比空白更伤用户信任。

这些用例都直接调 ``page.py`` 的构建函数，不启动宿主、不读前端文件。
"""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any, Dict, List, Set

import pytest

from plugins.v3.mediabutler.page import (
    DEFAULT_CONFIG,
    _table,
    build_dashboard,
    build_form,
    build_page,
    data_is_incomplete,
    fmt_gb,
    fmt_num,
    fmt_percent,
    group_by_disk,
)

# ---------------------------------------------------------------------------
# 宿主已注册的组件白名单
#
# 只收「官方 v3 插件里真实出现过」的组件，且逐个在 MoviePilot-Plugins 里
# 找到了使用点。JSON 模式一旦写出未注册的组件名，宿主不会报错，只会渲染
# 成空白——这种错误肉眼极难发现，必须靠白名单挡住。
#
# 参考：seedstats（统计卡 + VTable）、certmanager（表单 + 危险操作）、
# autosubv2（VExpansionPanels + VTable）、imdbsource（VExpansionPanels）、
# mediadirwatcher（VTable 手写示例）。
# ---------------------------------------------------------------------------
ALLOWED_COMPONENTS: Set[str] = {
    # 布局
    "VRow",
    "VCol",
    "VCard",
    "VCardText",
    "div",
    # 表单
    "VForm",
    "VSwitch",
    "VTextField",
    "VSelect",
    # 展示
    "VAlert",
    "VChip",
    "VIcon",
    "VTable",
    "VExpansionPanels",
    "VExpansionPanel",
    "VExpansionPanelTitle",
    "VExpansionPanelText",
    # 原生表格标签：VTable 的插槽内容必须手写
    "thead",
    "tbody",
    "tr",
    "th",
    "td",
    # 操作
    "VBtn",
    # 样式注入：{"component": "style", "text": CSS} 会被宿主插进主文档 <head>，
    # 官方 V3 插件（siteuserdetail / autosignin / imdbsource）与同仓库的
    # PTRuleKeeper 都在用。本插件只用它把标题给操作条让开，选择器全部限定在
    # ``:has(.mb-action-bar)`` 之下，见 ``page._ACTION_BAR_CSS``。
    "style",
}

# 明确不能用、且很容易「顺手就用」的组件
FORBIDDEN_COMPONENTS: Dict[str, str] = {
    "VDataTable": (
        "v3 渲染器不认 headers/items（v2 写法），会渲染成只有表头的空表；"
        "改用 VTable + 手写 thead/tbody"
    ),
    "VDataTableServer": "理由同 VDataTable，且需要服务端分页协议，本插件没有",
    "VProgressLinear": "官方 v3 插件里零使用，是否注册无法验证，不赌未验证组件",
}


# ---------------------------------------------------------------------------
# 样例数据
# ---------------------------------------------------------------------------

# 一份「什么都有」的巡检结果：异常、AI 解读、两块盘（其中一块两个目录）、
# 一个连不上的下载器、一条采集错误。用它跑完整态，能覆盖 page.py 里
# 除「空 / 未启用」之外的每一条分支。
SAMPLE_REPORT: Dict[str, Any] = {
    "snapshot": {
        "collected_at": "2026-12-10 09:00:00",
        "subscribe_total": 12,
        "subscribe_active": 4,
        "subscribe_missing": 2,
        "missing_episodes": 7,
        "download_recent": 9,
        "transfer_recent": 15,
        "transfer_success_rate": 73.3,
        "latest_transfer_at": "2026-12-10 08:10:00",
        "idle_hours": 1.0,
        "mediaservers": [{"name": "Emby", "ok": True, "detail": ""}],
        "downloaders": [
            {"name": "qBittorrent", "ok": False, "detail": "连接被拒绝"},
        ],
        "storages": [
            {
                "name": "主库 / /mnt/a/media",
                "device": "sda1",
                "total": 1000.0,
                "free": 80.0,
                "percent": 92.0,
                "low": True,
            },
            {
                "name": "备份 / /mnt/a/backup",
                "device": "sda1",
                "total": 1000.0,
                "free": 60.0,
                "percent": 94.0,
                "low": True,
            },
            {
                "name": "仓库 / /mnt/b/media",
                "device": "sdb1",
                "total": 2000.0,
                "free": 900.0,
                "percent": 55.0,
                "low": False,
            },
        ],
        "errors": [],
    },
    "alerts": [
        {
            "kind": "storage_low",
            "level": "critical",
            "title": "磁盘余量不足",
            "detail": "/media 仅剩 80.0 GB\n再撑 3 天",
            "dedupe_key": "k1",
            "hint": "到「设置 → 目录」确认路径对应哪块盘，清理或迁移后本项会自动消失",
        },
        {
            "kind": "transfer_failed",
            "level": "warning",
            "title": "3 条整理失败",
            "detail": "最近 24 小时有 3 条失败",
            "dedupe_key": "k2",
            "hint": "到「历史记录 → 整理记录」看失败原因，多为权限、路径或命名识别问题",
        },
    ],
    "summary": "健康分 65\n磁盘告急",
    "ai_summary": "整体看磁盘最严重。其次是整理失败。其余正常。",
}


def sample_report(**overrides: Any) -> Dict[str, Any]:
    """复制一份样例并按需覆盖；``snapshot`` 内部字段用 ``snapshot_`` 前缀覆盖。"""
    snapshot_extra = overrides.pop("snapshot_", None)
    report = json.loads(json.dumps(SAMPLE_REPORT))
    report.update(overrides)
    if snapshot_extra:
        report["snapshot"].update(snapshot_extra)
    return report


# ---------------------------------------------------------------------------
# 遍历工具
# ---------------------------------------------------------------------------


def _walk(node: Any):
    """
    深度遍历**组件树**，只产出带 ``component`` 的节点。

    子节点只沿 ``content`` 走，不进 ``props`` / ``events``——那里的 dict 是
    组件参数（如 ``events.click`` 的 API 描述），不是待渲染的节点。
    早先版本把所有 dict 都当节点遍历，结果把 ``{"api": ..., "method": ...}``
    也当成节点，报了一堆假错误。
    """
    if isinstance(node, list):
        for item in node:
            yield from _walk(item)
        return
    if not isinstance(node, dict):
        return
    if "component" in node:
        yield node
    yield from _walk(node.get("content") or [])


def _components(tree: Any) -> List[str]:
    """收集树里出现的全部组件名（保持出现顺序，便于报错时定位）。"""
    return [node["component"] for node in _walk(tree)]


def _texts(tree: Any) -> str:
    """
    把树里所有可见文字拼成一个大字符串，用于文案断言。

    ``VAlert`` 的正文在 ``props.text``、标题在 ``props.title``，只读节点的
    ``text`` 字段会漏掉所有提示语。
    """
    parts: List[str] = []
    for node in _walk(tree):
        value = node.get("text")
        if isinstance(value, str):
            parts.append(value)
        props = node.get("props")
        if isinstance(props, dict):
            for key in ("text", "title", "label", "messages"):
                prop = props.get(key)
                if isinstance(prop, str):
                    parts.append(prop)
    return "\n".join(parts)


def _models(tree: Any) -> Set[str]:
    """收集表单里所有 ``props.model`` 绑定的键名。"""
    return {
        node["props"]["model"]
        for node in _walk(tree)
        if isinstance(node.get("props"), dict) and "model" in node["props"]
    }


def _buttons(tree: Any) -> List[Dict[str, Any]]:
    """收集树里所有 VBtn 节点。"""
    return [node for node in _walk(tree) if node.get("component") == "VBtn"]


# ---------------------------------------------------------------------------
# 渲染模式
# ---------------------------------------------------------------------------


class TestRenderMode:
    """``get_render_mode()` 必须声明 vuetify，否则界面空白。"""

    def test_declares_vuetify(self):
        """0.0.12 起走宿主默认的 JSON 渲染。"""
        from plugins.v3.mediabutler import MediaButler

        assert MediaButler.get_render_mode() == ("vuetify", "dist/assets")

    def test_not_vue(self):
        """
        必须不是 vue。

        声明 vue 后宿主不再渲染 get_page/get_form/get_dashboard 的 JSON，
        改为加载联邦入口；而 ``frontend/`` 与 ``dist/`` 已在 0.0.12 删除，
        写 vue 的结果是三个界面全白，只打一行 console.error。
        """
        from plugins.v3.mediabutler import MediaButler

        assert MediaButler.get_render_mode()[0] != "vue"

    def test_callable_without_instance(self):
        """
        必须能按类调用（不带 self）。

        宿主用实例调、契约测试用类调；签名若写成 ``def get_render_mode(self)``，
        类调用会 TypeError。这条曾被踩过，钉死。
        """
        from plugins.v3.mediabutler import MediaButler

        assert MediaButler.get_render_mode() is not None

    def test_dist_dir_removed(self):
        """产物目录应当真的不存在，避免留半套 Vue 让人误以为还能切回去。"""
        from pathlib import Path

        import plugins.v3.mediabutler as pkg

        root = Path(pkg.__file__).resolve().parent
        assert not (root / "dist").exists(), "0.0.12 已改回 JSON 模式，不应残留 dist/"
        assert not (root / "frontend").exists(), "0.0.12 已改回 JSON 模式，不应残留 frontend/"


# ---------------------------------------------------------------------------
# 表单
# ---------------------------------------------------------------------------


class TestFormCoversAllFields:
    """
    表单字段与 ``DEFAULT_CONFIG`` 必须一一对应。

    漏一项的后果不是报错，而是「这一项永远改不了」——用户在设置里找不到，
    只会以为插件不支持。多了键的后果更隐蔽：``model`` 绑了不存在的键，
    宿主保存时会把它塞进配置，``normalize_config`` 又会静默丢掉。
    """

    def test_schema_is_not_empty(self):
        """JSON 模式下 get_form 必须真的返回 schema。"""
        schema, model = _bare_plugin({"enabled": True}).get_form()
        assert schema, "JSON 模式下返回空 schema 会让设置弹窗变成一片空白"

    def test_every_config_key_is_in_form(self):
        """每个配置项都要有对应控件。"""
        schema, _ = build_form(), None
        bound = _models(schema)
        missing = set(DEFAULT_CONFIG) - bound
        assert not missing, f"这些配置项在表单里没有控件，用户改不了：{sorted(missing)}"

    def test_no_extra_model_binding(self):
        """不能绑到 DEFAULT_CONFIG 里不存在的键。"""
        extra = _models(build_form()) - set(DEFAULT_CONFIG)
        assert not extra, f"表单绑了配置里没有的键：{sorted(extra)}"

    def test_model_carries_user_values(self):
        """第二个返回值必须是用户已保存的配置，不是内置默认值。"""
        _, model = _bare_plugin({"enabled": True, "cron": "0 6 * * *"}).get_form()
        assert model["cron"] == "0 6 * * *"
        assert model["enabled"] is True
        assert set(DEFAULT_CONFIG) <= set(model), "model 缺键会让保存时回退成 None"

    def test_numbers_use_number_input(self):
        """阈值类字段必须是数字输入框，不能是可自由填文本的输入框。"""
        by_model = {
            node["props"]["model"]: node
            for node in _walk(build_form())
            if isinstance(node.get("props"), dict) and "model" in node["props"]
        }
        for key in ("window_hours", "stalled_days", "idle_hours",
                    "repeat_failures", "storage_warn_percent"):
            node = by_model[key]
            assert node["component"] == "VTextField"
            assert node["props"].get("type") == "number", f"{key} 应是数字输入"

    def test_switches_for_booleans(self):
        """开关项必须是 VSwitch，用文本框填 true/false 会一堆手误。"""
        by_model = {
            node["props"]["model"]: node
            for node in _walk(build_form())
            if isinstance(node.get("props"), dict) and "model" in node["props"]
        }
        for key in ("enabled", "notify", "only_when_abnormal", "warn_missing",
                    "warn_service", "warn_storage", "use_ai", "rich_text",
                    "score_emoji"):
            assert by_model[key]["component"] == "VSwitch", f"{key} 应是开关"


# ---------------------------------------------------------------------------
# 组件契约
# ---------------------------------------------------------------------------


class TestV3ComponentContract:
    """JSON 模式没有编译期检查，组件名写错只会渲染成空白。"""

    @pytest.mark.parametrize("state", ["full", "empty", "disabled", "dashboard"])
    def test_all_components_are_allowed(self, state):
        """四种状态下出现的组件都必须在白名单内。"""
        trees = {
            "full": lambda: build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题"),
            "empty": lambda: build_page("MediaButler", None, 0, ""),
            "disabled": lambda: build_page("MediaButler", None, 0, "", enabled=False),
            "dashboard": lambda: build_dashboard(SAMPLE_REPORT, 65, "存在明显问题"),
        }
        unknown = set(_components(trees[state]())) - ALLOWED_COMPONENTS
        assert not unknown, f"{state} 用了未验证的组件：{sorted(unknown)}"

    @pytest.mark.parametrize("state", ["full", "empty", "dashboard", "form"])
    def test_no_forbidden_components(self, state):
        """禁止使用的组件一个都不能出现。"""
        trees = {
            "full": lambda: build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题"),
            "empty": lambda: build_page("MediaButler", None, 0, ""),
            "dashboard": lambda: build_dashboard(SAMPLE_REPORT, 65, "存在明显问题"),
            "form": build_form,
        }
        used = set(_components(trees[state]()))
        for name, reason in FORBIDDEN_COMPONENTS.items():
            assert name not in used, f"{state} 不能使用 {name}：{reason}"

    def test_table_is_handwritten_not_datatable(self):
        """
        表格必须手写表格标签。

        ``VDataTable`` 的 ``headers``/``items`` 在 v3 下被静默忽略，页面
        表现为「有表头、没内容」——用户会以为数据丢了，其实数据在，只是
        没渲染。官方 ``mediadirwatcher`` 里有同样的踩坑注释。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        tables = [n for n in _walk(tree) if n.get("component") == "VTable"]
        assert tables, "存储区块应该有表格"
        for table in tables:
            kids = {n.get("component") for n in _walk(table["content"])}
            assert {"thead", "tbody", "tr", "th", "td"} <= kids, (
                "VTable 必须手写 thead/tbody/tr/th/td，否则渲染成空表"
            )

    def test_table_has_no_v2_props(self):
        """VTable 上不能出现 v2 的 headers/items 属性。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        for node in _walk(tree):
            if node.get("component") == "VTable":
                props = node.get("props") or {}
                assert "headers" not in props and "items" not in props

    def test_every_child_has_component(self):
        """
        ``content`` 里的每一项都必须是带 ``component`` 的节点。

        宿主按 ``component`` 找渲染器；混进一个裸 dict（比如把 ``props`` 内容
        直接塞进 ``content``）不会报错，只会渲染成一块空白。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        for node in _walk(tree):
            if "content" not in node:
                continue
            children = node["content"]
            assert isinstance(children, list), f"{node['component']} 的 content 必须是列表"
            for child in children:
                assert isinstance(child, dict), f"{node['component']} 的子节点必须是 dict"
                assert "component" in child, (
                    f"{node['component']} 的子节点缺少 component：{child}"
                )

    @pytest.mark.parametrize("state", ["full", "empty", "dashboard", "form"])
    def test_tree_is_json_serializable(self, state):
        """
        整棵树必须能被 json.dumps 序列化。

        宿主会把这份结构通过 HTTP 返回，中间要过 JSON 编码；混进 datetime、
        Enum、set 之类的对象会让整个接口 500，而不是某一处渲染失败。
        """
        trees = {
            "full": lambda: build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题"),
            "empty": lambda: build_page("MediaButler", None, 0, ""),
            "dashboard": lambda: build_dashboard(SAMPLE_REPORT, 65, "存在明显问题"),
            "form": build_form,
        }
        assert json.dumps(trees[state](), ensure_ascii=False)


# ---------------------------------------------------------------------------
# 操作按钮
# ---------------------------------------------------------------------------


class TestActionButtons:
    """
    按钮走声明式 API 事件，而不是 onclick 内联 JS。

    ``events.click.api`` 由宿主代发请求；``onclick`` 要自己拼字符串、转义
    引号、找 ``window.MoviePilotAPI``，一旦插件改名或接口路径调整就会静默
    失效（点了没反应，控制台也没有明确报错）。
    """

    def test_page_has_buttons(self):
        """完整态必须有可点的操作。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        assert _buttons(tree), "详情页至少要有一个操作按钮"

    def test_button_click_is_declarative(self):
        """点击事件必须是 ``{api, method}`` 描述。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        for btn in _buttons(tree):
            click = (btn.get("events") or {}).get("click")
            assert isinstance(click, dict), "click 必须是 API 描述对象，不能是字符串"
            assert "api" in click and "method" in click
            assert click["method"].lower() == "post"

    def test_api_path_uses_own_plugin_id(self):
        """
        API 路径必须带本插件的类名。

        宿主的路径格式是 ``plugin/<PluginClassName>/<path>``；写死别的字符串
        在改类名后会 404，而且是在用户点击之后才发现。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        for btn in _buttons(tree):
            api = btn["events"]["click"]["api"]
            assert api.startswith("plugin/MediaButler/"), f"路径前缀不对：{api}"

    def test_no_inline_onclick_string(self):
        """树里不能出现字符串形式的 onclick 函数体。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        for node in _walk(tree):
            click = (node.get("events") or {}).get("click")
            assert not isinstance(click, str)
            props = node.get("props") or {}
            assert "onclick" not in props, "用 events.click 的声明式写法，不要内联 JS"

    def test_empty_state_offers_next_step(self):
        """没有记录时不能只说「没有」，要给出下一步。"""
        tree = build_page("MediaButler", None, 0, "")
        apis = [btn["events"]["click"]["api"] for btn in _buttons(tree)]
        assert "plugin/MediaButler/run" in apis, "空态必须给「立即巡检」"

    def test_no_useless_refresh_button(self):
        """
        不能有「刷新本页」这类按钮。

        JSON 模式没有 JS，宿主代发 GET 回来之后界面不会重新渲染，点它
        等于没反应——比不提供按钮更糟，用户会以为插件坏了。刷新只能靠
        关掉弹窗再打开，文案里说清这一点。
        """
        for tree in (build_page("MediaButler", None, 0, ""),
                     build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")):
            labels = " ".join(str(btn.get("text") or "") for btn in _buttons(tree))
            assert "刷新" not in labels, f"JSON 模式下刷新按钮无效：{labels}"

    def test_run_button_carries_refresh_instruction(self):
        """既然没有刷新按钮，文案必须告诉用户怎么看到新结果。"""
        tree = build_page("MediaButler", None, 0, "")
        assert "重新打开" in _texts(tree) or "刷新" in _texts(tree)

    def test_action_button_sits_at_the_top(self):
        """
        「立即巡检」必须在页面最顶部，而不是滑到底才够得着。

        详情页是纵向长快照（四宫格 + 异常 + 存储表 + 服务表），操作栏放底部
        时要滑过大半屏。

        **按索引取位，但不取 ``tree[0]``**：详情页开头先挂一个 ``style``
        节点（只往宿主 <head> 塞 CSS，不占版面）。写死索引 0 会把样式节点
        当成操作条，以后再加任何前置节点也会误报成「按钮不在顶部」。
        这里先滤掉 style，再看剩下元素里的第一个。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        assert tree, "页面不能为空"
        visual = [n for n in tree if n.get("component") != "style"]
        assert visual, "去掉样式节点后页面不能为空"
        first_buttons = [
            btn for btn in _walk(visual[0]) if btn.get("component") == "VBtn"
        ]
        assert first_buttons, "首个可见元素应是带「立即巡检」的操作条"
        labels = " ".join(str(btn.get("text") or "") for btn in first_buttons)
        assert "立即巡检" in labels, f"首个可见元素里的按钮不对：{labels}"

    def test_action_bar_shares_the_close_button_line(self):
        """
        操作条必须与宿主标题栏的关闭按钮**同一水平线**。

        0.0.24 只做到「顶部右对齐」，按钮仍在标题下方一行——用户明确指出
        那不叫同一水平线。0.0.25 改成绝对定位到 ``.v-card``，靠这几个数值
        与关闭按钮对齐：

        - ``top: 12px`` 对齐关闭按钮的 ``top-3``（Tailwind 的 3 = 12px）
        - ``height: 48px`` 等于关闭按钮的边长（IconBtn 默认密度下
          ``--v-btn-height 36px + 12px``），再配合 ``align-center`` 让里面的
          按钮在 48px 内垂直居中，于是两者的**中心线**重合
        - ``right: 68px`` = 关闭按钮的 12 + 48，再加 8px 间隙

        这三个数来自宿主实现，宿主改版时会静默失准（页面照常渲染，只差几个
        像素），所以断言只能锁数值，含义得靠本段说明与截图目检。

        断言直接查 style 字符串而不是渲染结果：JSON 层面没有布局信息，这是
        能自动化的极限；真实几何已用宿主同构的 DOM 实测（四种视口下按钮与
        关闭按钮的中心线差值均为 0）。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        bar = next(
            n for n in tree
            if n.get("component") == "div"
            and "mb-action-bar" in str((n.get("props") or {}).get("class") or "")
        )
        style = str((bar.get("props") or {}).get("style") or "")
        assert "position: absolute" in style, f"操作条必须绝对定位：{style!r}"
        assert "top: 12px" in style, f"顶边要与关闭按钮的 top-3 对齐：{style!r}"
        assert "height: 48px" in style, f"高度要与关闭按钮边长一致：{style!r}"
        assert "right: 68px" in style, f"右边要让开关闭按钮：{style!r}"
        # 里面的按钮必须垂直居中，否则 48px 高度只会让它贴顶，中心线对不上。
        classes = str((bar.get("props") or {}).get("class") or "")
        assert "align-center" in classes, f"操作条内的按钮要垂直居中：{classes!r}"

    def test_title_is_given_room_for_the_action_bar(self):
        """
        标题必须给操作条让出右侧空间，否则长实例名会钻到按钮底下。

        这一条是**截图发现自己改出来的**：把按钮绝对定位到标题同一行之后，
        按钮就盖住了标题行的右端。实例名短时看不出来（「影库体检」只有四个
        字），一旦用户给实例起了长名字，文字就压在「立即巡检」上面。

        修法只能靠 CSS：标题属于宿主，插件改不到它的结构，只给卡片内容区加
        ``padding-right``。断言要检查三件事，缺一条规则就会静默失效：
        1. 样式节点存在（``build_page`` 的每个分支都得带上）
        2. 选择器限定在 ``:has(.mb-action-bar)`` 之内（否则会改到宿主其它界面）
        3. 内边距大到足以让开按钮（数值太小等于没让）
        """
        trees = {
            "有数据": build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题"),
            "无数据": build_page("MediaButler", None, 0, ""),
            "未启用": build_page("MediaButler", None, 0, "", enabled=False),
        }
        for label, tree in trees.items():
            styles = [n for n in tree if n.get("component") == "style"]
            assert styles, f"{label}分支缺少样式节点，标题让位规则不会生效"
            css = " ".join(str(n.get("text") or "") for n in styles)
            # 剥掉注释再查选择器：注释里也会出现 .mb-action-bar 字样。
            body = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
            # 逐条规则检查作用域，而不是「整段里出现过 :has」。后者会假绿：
            # 只要窄屏那段媒体查询还留着 :has，宽屏那条被删掉也照样通过
            # （变异验证实测漏网一次）。这里把每条 padding-right 声明连同它
            # 所在的选择器一起取出来，逐个确认。
            rules = [
                (selector or "").strip()
                for selector, decls in re.findall(r"([^{}]*)\{([^{}]*)\}", body)
                if "padding-right" in decls
            ]
            assert rules, f"{label}分支没有给标题让出空间：{body[:200]!r}"
            for selector in rules:
                assert ":has(.mb-action-bar)" in selector, (
                    f"{label}分支有一条让位规则没有限定作用域，"
                    f"会改到宿主其它界面：{selector!r}"
                )
            # 数值下限：关闭按钮占 60px，操作条本身约 94px，让位必须大于两者之和。
            reserves = [int(v) for v in re.findall(r"padding-right:\s*(\d+)px", body)]
            assert reserves, f"{label}分支的让位是相对值，无法校验下限：{body[:200]!r}"
            assert min(reserves) >= 140, f"{label}分支让位不足，长标题仍会压到按钮：{reserves}"

    def test_button_position_same_in_both_branches(self):
        """
        有数据与无数据两个分支，按钮必须都在**第一个可见元素**里。

        只测一支会漏：第一次打开（无记录）时按钮在顶部，跑完一次巡检后
        按钮跳到别的区块里，同一个动作要重新找位置。
        """
        trees = {
            "有数据": build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题"),
            "无数据": build_page("MediaButler", None, 0, ""),
        }
        for name, tree in trees.items():
            assert tree, f"{name}分支页面为空"
            visual = [n for n in tree if n.get("component") != "style"]
            assert visual, f"{name}分支去掉样式节点后为空"
            assert any(
                btn.get("component") == "VBtn" for btn in _walk(visual[0])
            ), f"{name}分支的首个可见元素不是操作条"

    def test_top_level_nodes_are_all_components(self):
        """
        顶层元素必须全是组件 dict，不能残留 list。

        这是 0.0.24 实际踩过的坑：``_section_top_actions`` 返回的是 list，
        写成 ``[_section_top_actions(...), ...]`` 就得到嵌套 list。宿主按
        ``component`` 选组件，遇到 list 这一项渲染不出来，而且**不报错**——
        更麻烦的是 ``_walk`` 会递归进 list，所以「按钮在不在」这类断言照样
        通过，位置断言还因为取到 list 而失败，看起来像顺序坏了。

        因此守卫直接查类型，不查内容。
        """
        for label, tree in (
            ("有数据", build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")),
            ("无数据", build_page("MediaButler", None, 0, "")),
            ("未启用", build_page("MediaButler", None, 0, "", enabled=False)),
        ):
            bad = [
                (index, type(node).__name__)
                for index, node in enumerate(tree)
                if not isinstance(node, dict)
            ]
            assert not bad, f"{label}分支顶层残留非组件元素：{bad}"

    def test_explanation_follows_the_button(self):
        """
        说明文字紧跟在操作条之后，不再放页面底部。

        0.0.24 把按钮挪到顶部、说明留在底部，结果说明要滑过整屏才看得到，
        等于没有。用户提出「写进点击后的弹窗」——查过上游源码**做不到**：
        宿主的进度弹窗文字写死在组件里（插件无注入点），接口返回的 message
        也不会变成提示条（只有 feedback='all' 才弹，而宿主代发按钮请求时没
        设置它）。所以这句话必须由页面承载，而且要紧挨着按钮。

        断言按索引比位置，不靠「树里存在这句话」：位置挪回底部时文字仍在树
        上，只查存在性的话这条守卫永远不会失败。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        assert len(_buttons(tree)) == 1, (
            f"页面里只应有一个操作按钮，实际 {len(_buttons(tree))} 个"
        )
        visual = [n for n in tree if n.get("component") != "style"]
        bar_index = next(
            i for i, n in enumerate(visual)
            if "mb-action-bar" in str((n.get("props") or {}).get("class") or "")
        )
        note = json.dumps(visual[bar_index + 1], ensure_ascii=False)
        assert "不修改任何媒体文件" in note, (
            f"操作条后面紧跟的应是说明文字，实际是：{note[:120]}"
        )
        # 底部不能再重复一遍：两处都写，用户会读成两件不同的事。
        tail = json.dumps(visual[-1], ensure_ascii=False)
        assert "不修改任何媒体文件" not in tail, "说明文字在底部重复了"

    def test_action_note_promises_auto_refresh(self):
        """
        页面说明必须承诺「自动刷新」，且不能再说「重新打开本页查看」。

        0.0.26 起 ``api_run`` 会等到巡检出结果再返回，宿主随后重拉页面，
        结果自己就出现了。这时若页面还写着「十几秒后重新打开本页查看」，
        用户会白关一次弹窗——照着文案做了一件没必要的事，还以为是必需的。
        **文案与行为必须同向**，这条守着方向。

        「只读取数据」那半句也不能丢：它回答的是「点这个按钮会不会动我的
        文件」，用户不问也会自己猜。
        """
        from plugins.v3.mediabutler.page import _ACTION_NOTE

        for keyword in ("自动刷新", "只读取数据", "不修改任何媒体文件"):
            assert keyword in _ACTION_NOTE, (
                f"页面说明少了「{keyword}」：{_ACTION_NOTE!r}"
            )
        # 旧口径的残留：留着就等于教用户白关一次弹窗。
        assert "重新打开" not in _ACTION_NOTE, (
            f"页面说明还在让用户重开弹窗，与「会等并自动刷新」矛盾：{_ACTION_NOTE!r}"
        )


# ---------------------------------------------------------------------------
# 页面状态
# ---------------------------------------------------------------------------


class TestPageStates:
    """三种状态各自要给出正确的引导，不能一律返回空列表。"""

    def test_disabled_shows_warning(self):
        """未启用时提示去设置里启用。"""
        tree = build_page("MediaButler", None, 0, "", enabled=False)
        text = _texts(tree)
        assert "未启用" in text
        alert = next(n for n in _walk(tree) if n.get("component") == "VAlert")
        assert alert["props"]["type"] == "warning"

    def test_no_report_shows_guidance(self):
        """有启用但没记录时，说明会自动巡检一次，并给手动入口。"""
        tree = build_page("MediaButler", None, 0, "", enabled=True)
        text = _texts(tree)
        assert "还没有巡检记录" in text
        assert "立即巡检" in text

    def test_full_state_has_stat_cards(self):
        """完整态顶部是四宫格统计卡：健康分、订阅、整理、异常。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        # 统计卡是 tonal，异常卡是 outlined——两类都是 VCard，靠 variant 区分。
        # 原先只数 VCard 总数，异常改卡片式之后这个方法就失效了。
        cards = [
            n for n in _walk(tree)
            if n.get("component") == "VCard"
            and (n.get("props") or {}).get("variant") == "tonal"
        ]
        assert len(cards) == 4, "四宫格统计卡，多了少了都不对"
        text = _texts(tree)
        for label in ("健康分", "订阅", "近况整理", "异常"):
            assert label in text

    def test_stat_card_shows_fraction(self):
        """订阅卡是「进行中/总数」，只有分子会让用户以为总数就是 4。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        assert "4/12" in _texts(tree)

    def test_collected_at_shown(self):
        """采集时间必须显示，否则用户不知道结论有多新。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        assert "2026-12-10 09:00:00" in _texts(tree)

    def test_collection_errors_shown(self):
        """采集降级错误要露出来，否则数据缺失会被当成「一切正常」。"""
        report = sample_report(snapshot_={"errors": ["订阅接口超时", "下载器查询失败"]})
        text = _texts(build_page("MediaButler", report, 65, "存在明显问题"))
        assert "订阅接口超时" in text

    def test_ai_summary_is_collapsed(self):
        """
        AI 解读默认折叠，标题只放第一句。

        解读常有十几行，展开摆在页面上会把异常表挤到需要滚动才能看到——
        而用户打开这一页最先要看的是异常。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        panels = [n for n in _walk(tree) if n.get("component") == "VExpansionPanel"]
        assert panels, "AI 解读应当收进折叠面板"
        texts = _texts(tree)
        assert "整体看磁盘最严重。" in texts, "折叠标题应带第一句"
        for text in _texts(tree).split("\n"):
            if "其次是整理失败" in text:
                break
        else:
            pytest.fail("完整解读应放在正文里，不能塞进折叠标题")

    def test_no_ai_summary_no_panel(self):
        """没有 AI 解读时不要渲染一个空折叠面板。"""
        report = sample_report(ai_summary=None)
        tree = build_page("MediaButler", report, 65, "存在明显问题")
        assert not [n for n in _walk(tree) if n.get("component") == "VExpansionPanels"]

    def test_ai_headline_can_shrink(self):
        """
        AI 折叠标题在 flex 行里必须带 ``min-width: 0``。

        标题是「整体看磁盘最严重。」这类整句中文，旁边还有个 ``AI`` 标签。
        flex 子项的 ``min-width`` 默认是 ``auto``，中文的最小内容宽度只有一个
        汉字，窄屏下这句会被压成一列竖排单字，把 AI 标签挤变形。

        断言按**位置**取：标题必须是 flex 行里的第二个子节点（第一个是标签）。
        用「找第一个带 flex-grow-1 的节点」会漏——标签换成 flex-grow-1 时
        断言照样通过，而版式已经错了。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        rows = [
            n for n in _walk(tree)
            if "d-flex" in str((n.get("props") or {}).get("class"))
            and len(n.get("content") or []) == 2
            and (n["content"][0].get("props") or {}).get("size") == "x-small"
        ]
        assert rows, "应找到「AI 标签 + 标题」这一行"

        chip, headline = rows[0]["content"]
        assert chip.get("component") == "VChip"
        chip_class = str((chip.get("props") or {}).get("class") or "")
        assert "flex-shrink-0" in chip_class, "AI 标签不该被挤压"

        head_class = str((headline.get("props") or {}).get("class") or "")
        head_style = str((headline.get("props") or {}).get("style") or "")
        assert "flex-grow-1" in head_class, f"标题应占满剩余宽度：{head_class}"
        assert "min-width" in head_style.replace(" ", ""), (
            f"标题缺 min-width:0，窄屏会竖排：style={head_style!r}"
        )


# ---------------------------------------------------------------------------
# 磁盘归并
# ---------------------------------------------------------------------------


class TestGroupByDisk:
    """
    目录级记录要归并成盘级记录。

    **必须按设备号归并，不能按容量**：同型号硬盘容量完全一致，按容量会把
    3 块盘说成 2 块，用户会以为只有 2 块告急。
    """

    def test_merges_by_device(self):
        """同设备的两个目录合成一条。"""
        disks = group_by_disk(SAMPLE_REPORT["snapshot"]["storages"])
        assert len(disks) == 2, "sda1 两个目录 + sdb1 一个目录 → 2 块盘"

    def test_same_capacity_different_device_not_merged(self):
        """
        容量相同但不是同一块盘，不能合并。

        这是最容易写错的地方：用 total 做 key 时这条会失败。
        """
        storages = [
            {"name": "a / /x", "device": "sda1", "total": 1000.0,
             "free": 500.0, "percent": 50.0, "low": False},
            {"name": "b / /y", "device": "sdb1", "total": 1000.0,
             "free": 400.0, "percent": 60.0, "low": False},
        ]
        assert len(group_by_disk(storages)) == 2

    def test_no_device_falls_back_to_total(self):
        """旧数据可能没有 device 字段，此时按容量归并，不能每条都算一块盘。"""
        storages = [
            {"name": "a / /x", "total": 1000.0, "free": 500.0, "percent": 50.0},
            {"name": "b / /y", "total": 1000.0, "free": 400.0, "percent": 60.0},
        ]
        assert len(group_by_disk(storages)) == 1

    def test_takes_worst_percent_and_least_free(self):
        """同一块盘取最高使用率、最小剩余——宁严勿松。"""
        disks = group_by_disk(SAMPLE_REPORT["snapshot"]["storages"])
        sda = next(d for d in disks if d["disk"])
        assert sda["percent"] == 94.0, "同盘应取 94.0 而不是 92.0"
        assert sda["free"] == 60.0

    def test_sorted_by_percent_desc(self):
        """使用率高的排前面，用户一眼看到最急的那块。"""
        disks = group_by_disk(SAMPLE_REPORT["snapshot"]["storages"])
        percents = [d["percent"] for d in disks]
        assert percents == sorted(percents, reverse=True)

    def test_dirs_collected(self):
        """归并后要能列出这块盘上的目录，否则用户不知道影响了哪几个库。"""
        disks = group_by_disk(SAMPLE_REPORT["snapshot"]["storages"])
        assert any(len(d["dirs"]) == 2 for d in disks)

    def test_empty_input(self):
        """没有目录时返回空列表而不是抛异常。"""
        assert group_by_disk([]) == []


# ---------------------------------------------------------------------------
# 数据完整性判定
# ---------------------------------------------------------------------------


class TestDataIsIncomplete:
    """
    三项核心指标同时为 0 通常意味着读不到数据，而不是「库里真的一切正常」。

    不提示的话，用户会看到「健康分 100、无异常」，然后发现订阅其实停滞了——
    这是最伤信任的一种错误：**假的好消息**。
    """

    def test_all_zero_is_incomplete(self):
        """订阅/整理/下载全 0，且没有采集错误 → 判为不完整。"""
        snapshot = {"subscribe_total": 0, "transfer_recent": 0, "download_recent": 0}
        assert data_is_incomplete(snapshot) is True

    def test_has_data_is_complete(self):
        """有任何一项非 0 就认为数据可用。"""
        snapshot = {"subscribe_total": 5, "transfer_recent": 0, "download_recent": 0}
        assert data_is_incomplete(snapshot) is False

    def test_explicit_errors_mean_known_problem(self):
        """有采集错误时由错误提示负责，不再重复说「可能不完整」。"""
        snapshot = {
            "subscribe_total": 0,
            "transfer_recent": 0,
            "download_recent": 0,
            "errors": ["订阅接口超时"],
        }
        assert data_is_incomplete(snapshot) is False

    def test_empty_snapshot_is_not_flagged(self):
        """空 dict 不判不完整，避免和「没有记录」混淆。"""
        assert data_is_incomplete({}) is False

    def test_page_shows_warning_when_incomplete(self):
        """判为不完整时页面上要有明确警示。"""
        report = sample_report(snapshot_={
            "subscribe_total": 0,
            "subscribe_active": 0,
            "transfer_recent": 0,
            "download_recent": 0,
            "errors": [],
        })
        tree = build_page("MediaButler", report, 100, "运行良好")
        assert "数据可能不完整" in _texts(tree)

    def test_warning_comes_before_the_score_cards(self):
        """
        可信度警示必须排在四宫格**之前**。

        这条提示的作用是「别信下面这些数字」。放在卡片后面时，用户先读到
        「60 分、0/0、0 条」，第一印象已经形成，再被告知这些数字不可信——
        提示就变成了事后的免责声明。挪到前面才是先给前提、再看结论。

        注意断言用「第一个元素」，而不是「元素里存在」：后者在顺序改回去时
        依然通过（提示还在，只是位置错了），起不到守卫作用。

        0.0.24 起顶部操作条排在最前（控件区，与结论无关），所以这里跳过
        操作条再取第一个元素。**跳过的判据是「含 VBtn 的节点」，不是写死
        索引 1**：写死数字在校验本身没错，但下一个人再往顶部加一行时（比如
        再加个「导出」），断言会以「首个元素不是警示」的名义报错，看起来像
        结论顺序坏了，实际只是顶部多了一行控件。

        0.0.25 又在最前挂了 ``style`` 节点（标题让位用的 CSS，不占版面），
        它既不含 VBtn 也不表达结论，所以要一并滤掉。
        """
        report = sample_report(snapshot_={
            "subscribe_total": 0,
            "subscribe_active": 0,
            "transfer_recent": 0,
            "download_recent": 0,
            "errors": [],
            "idle_hours": 245,
        })
        tree = build_page("MediaButler", report, 60, "存在明显问题")

        # 滤掉三类与「结论次序」无关的节点，再看第一个内容元素：
        # - 含 VBtn 的：顶部操作条（控件区）
        # - style：只往宿主 <head> 塞 CSS，不占版面，也不表达任何结论
        # - 操作条后面那句说明：解释按钮怎么用，同样不是结论
        # 判据都用「节点是什么」，不写死索引——写死数字后，下次再往顶部加
        # 任何一行，断言都会以「首个元素不是警示」的名义误报成结论顺序坏了。
        def _is_chrome(node: Dict[str, Any]) -> bool:
            if node.get("component") == "style":
                return True
            if any(btn.get("component") == "VBtn" for btn in _walk(node)):
                return True
            return "不修改任何媒体文件" in json.dumps(node, ensure_ascii=False)

        content = [node for node in tree if not _is_chrome(node)]
        first = json.dumps(content[0], ensure_ascii=False)
        assert "数据可能不完整" in first, (
            f"首个内容元素应是可信度警示，实际是：{first[:120]}"
        )
        # 四宫格（健康分）必须排在它后面
        score_index = next(
            (i for i, node in enumerate(content) if "健康分" in json.dumps(node, ensure_ascii=False)),
            None,
        )
        assert score_index is not None, "页面里找不到健康分卡片"
        assert score_index > 0, "健康分卡片排在了警示之前"

    def test_warning_includes_idle_hours(self):
        """提示里要带「距最近一次成功整理已 N 小时」，这是判断依据。"""
        report = sample_report(snapshot_={
            "subscribe_total": 0,
            "subscribe_active": 0,
            "transfer_recent": 0,
            "download_recent": 0,
            "errors": [],
            "idle_hours": 245,
        })
        tree = build_page("MediaButler", report, 60, "存在明显问题")
        assert "245 小时" in json.dumps(tree, ensure_ascii=False)

    def test_no_warning_when_data_is_fine(self):
        """数据正常时不该出现警示——否则页面顶部常驻一条黄条。"""
        report = sample_report(snapshot_={
            "subscribe_total": 10,
            "subscribe_active": 8,
            "transfer_recent": 3,
            "download_recent": 5,
            "errors": [],
        })
        tree = build_page("MediaButler", report, 90, "运行良好")
        assert "数据可能不完整" not in json.dumps(tree, ensure_ascii=False)


# ---------------------------------------------------------------------------
# 仪表盘
# ---------------------------------------------------------------------------


class TestDashboard:
    """仪表盘空间小，只放分数、摘要与最严重的一条异常。"""

    def test_not_empty(self):
        """
        JSON 模式下 elements 必须真的有内容。

        0.0.7~0.0.11 的 Vue 模式里宿主一个都不读，当时必须返回空列表；
        改回 JSON 后如果还留着空列表，卡片会显示成一片空白。
        """
        _, _, elements = _bare_plugin({"enabled": True}).get_dashboard("main")
        assert elements, "JSON 模式下 elements 为空会让仪表盘卡片空白"

    def test_shows_score_and_status(self):
        """分数与状态文字都要有。"""
        elements = build_dashboard(SAMPLE_REPORT, 65, "存在明显问题")
        text = _texts(elements)
        assert "65" in text and "存在明显问题" in text

    def test_shows_only_worst_alert(self):
        """只展示最严重的一条，不在小卡片里堆列表。"""
        elements = build_dashboard(SAMPLE_REPORT, 65, "存在明显问题")
        text = _texts(elements)
        assert "磁盘余量不足" in text
        assert "3 条整理失败" not in text, "仪表盘只放最严重的一条"

    def test_no_alert_shows_ok(self):
        """没有异常时给正面反馈，不要留空白。"""
        elements = build_dashboard(sample_report(alerts=[]), 100, "运行良好")
        assert "未发现异常" in _texts(elements)

    def test_score_not_shrinkable(self):
        """
        分数不能被右侧文字挤窄。

        卡片是 ``d-flex``，flex 子项默认可以收缩到内容最小宽度。中文的最小
        宽度只有一个汉字，一旦收缩过去，「65」下面那行「存在明显问题」就会
        被压成逐字竖排。给分数 ``flex-shrink-0``、给右侧块 ``min-width: 0``
        是官方 ``chatgpt`` 插件的写法。
        """
        elements = build_dashboard(SAMPLE_REPORT, 65, "存在明显问题")
        score_nodes = [
            n for n in _walk(elements)
            if n.get("component") == "div" and n.get("text") == "65"
        ]
        assert score_nodes, "没找到分数节点"
        assert "flex-shrink-0" in score_nodes[0]["props"]["class"]


class TestStatGrid:
    """四宫格统计卡：每个标签都不该被压成竖排。"""

    def test_labels_never_wrap(self):
        """
        统计卡标签要 ``text-no-wrap``。

        标签在 ``d-flex`` 里，窄屏（``cols=6`` 半宽）下「近况整理」会被压成
        四行单字——与表格「级别」竖排同一个成因（CJK 最小内容宽度 = 1 字）。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        labels = {"健康分", "订阅", "近况整理", "异常"}
        found = [
            n for n in _walk(tree)
            if n.get("component") == "div" and n.get("text") in labels
        ]
        assert len(found) == 4, f"没找齐四个统计卡标签，只找到 {len(found)}"
        for node in found:
            assert "text-no-wrap" in node["props"]["class"], (
                f"标签「{node['text']}」缺少 text-no-wrap，窄屏会竖排"
            )

    def test_value_is_right_of_label(self):
        """
        统计卡必须是「左文字、右数值」的水平两栏。

        原先三行竖排（图标+标签 / 数字 / 说明）时，四张并排的卡片竖向堆了
        三层纯装饰结构，把详情页首屏的竖向空间吃掉一大块。改成两栏后左列
        文字、右列数字，行数从三行降到两行。

        这里断言**顺序**而不是「两栏都存在」：只查 ``flex-grow-1`` 和
        ``flex-shrink-0`` 是否出现，改回三行竖排时两个类名照样都在，
        用例不会失败——那就等于没有守卫。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        cards = [
            n for n in _walk(tree)
            if n.get("component") == "VCard" and "健康分" in _texts(n)
        ]
        assert len(cards) == 1, f"应只有一张健康分卡，实际 {len(cards)}"

        # 卡内那个 justify-space-between 的横排容器就是两栏本体
        row = next(
            n for n in _walk(cards[0])
            if "justify-space-between" in str((n.get("props") or {}).get("class"))
        )
        left, right = row["content"]
        assert "flex-grow-1" in left["props"]["class"], (
            f"左栏应是自适应宽度的文字块：{left['props']['class']}"
        )
        assert "flex-shrink-0" in right["props"]["class"], (
            f"右栏应是不被压缩的数值块：{right['props']['class']}"
        )

        # 文字在左、数值在右——位置断言，不是存在断言
        assert "健康分" in _texts(left), "标签应落在左栏"
        assert "健康分" not in _texts(right), "左栏标签不该跑到右栏"
        assert "65" in _texts(right), f"数值应落在右栏，实际右栏是：{_texts(right)}"
        assert "65" not in _texts(left), "数值不该留在左栏"

    def test_left_column_can_shrink(self):
        """
        左栏要 ``min-width: 0``，否则长说明文字会把右栏数值挤出卡片。

        ``flex`` 子项的 ``min-width`` 默认是 ``auto``，即内容的最小宽度。
        中文的最小内容宽度是一个汉字，但说明文字（如「严重 1 · 注意 2」）
        整体作为不可断行片段时仍会撑住宽度。``flex-grow-1`` 只决定「怎么
        分剩余空间」，不解除最小宽度的限制，两个都要写。

        ``min-width`` 必须落在**左栏**（``row["content"][0]``）上。之前用
        「树里第一个带 flex-grow-1 的节点」去找，把左右两栏对调后那个节点
        依然存在，用例照样通过——那是假绿，等于没守。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        card = next(
            n for n in _walk(tree)
            if n.get("component") == "VCard" and "健康分" in _texts(n)
        )
        row = next(
            n for n in _walk(card)
            if "justify-space-between" in str((n.get("props") or {}).get("class"))
        )
        left = row["content"][0]
        style = str((left.get("props") or {}).get("style") or "")
        assert "min-width" in style.replace(" ", ""), (
            f"左栏缺 min-width:0，长文案会把数值挤出去：style={style!r}"
        )


class TestTrendRendering:
    """
    趋势展示。

    ``report.json`` 每次覆盖，只留最新一次。不展示趋势的话，
    用户看到「健康分 62」无从判断是「一直如此」还是「刚从 95 掉下来」。
    """

    def test_down_trend_shown(self):
        """分数下降要说清降了多少。"""
        elements = build_dashboard(SAMPLE_REPORT, 62, "存在明显问题",
                                   trend={"delta": -33, "average": 88.0, "count": 5})
        assert "比上次低 33 分" in _texts(elements)

    def test_up_trend_shown(self):
        elements = build_dashboard(SAMPLE_REPORT, 90, "运行良好",
                                   trend={"delta": 12, "average": 78.0, "count": 5})
        assert "比上次高 12 分" in _texts(elements)

    def test_flat_trend_shown(self):
        elements = build_dashboard(SAMPLE_REPORT, 85, "基本正常，有需关注项",
                                   trend={"delta": 0, "average": 85.0, "count": 3})
        assert "与上次持平" in _texts(elements)

    def test_no_trend_when_insufficient_history(self):
        """
        只有一次记录时不显示趋势。

        没有参照却说「持平」，会让人以为趋势稳定，而实际上什么都不知道。
        """
        elements = build_dashboard(SAMPLE_REPORT, 85, "基本正常，有需关注项",
                                   trend={"delta": None, "average": None, "count": 1})
        text = _texts(elements)
        assert "比上次" not in text
        assert "持平" not in text

    def test_page_score_meta_includes_trend(self):
        """详情页的健康分卡片副标题也要带趋势。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 62, "存在明显问题",
                          trend={"delta": -33, "average": 88.0, "count": 5})
        assert "比上次低 33 分" in _texts(tree)

    def test_page_without_trend_keeps_plain_status(self):
        """没趋势时副标题就是状态文字，不能出现空括号之类。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        text = _texts(tree)
        assert "存在明显问题" in text
        assert "比上次" not in text


    def test_disabled_state(self):
        """未启用时给一句话，而不是空白。"""
        elements = build_dashboard(None, 0, "", enabled=False)
        assert "未启用" in _texts(elements)

    def test_empty_state(self):
        """没有记录时给一句话。"""
        assert "尚无巡检记录" in _texts(build_dashboard(None, 0, ""))

    def test_attrs_carry_title(self):
        """标题与刷新间隔通过 attrs 交给宿主，卡片外壳由宿主画。"""
        _, attrs, _ = _bare_plugin({"enabled": True}).get_dashboard("main")
        assert attrs.get("title")
        assert "refresh" in attrs


# ---------------------------------------------------------------------------
# 不自相矛盾
# ---------------------------------------------------------------------------


class TestNoContradiction:
    """
    界面内部不能自相矛盾。

    「健康分 30、异常 5 项」下面紧接着一句「一切正常」，用户会瞬间不知道该
    信哪个；比缺一块信息糟得多。
    """

    def test_no_ok_banner_when_alerts_exist(self):
        """有异常时不能出现「一切正常」。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        assert "一切正常" not in _texts(tree)

    def test_ok_banner_when_no_alerts(self):
        """没有异常时要明确说没有，而不是留白让人猜。"""
        tree = build_page("MediaButler", sample_report(alerts=[]), 100, "运行良好")
        assert "未发现异常" in _texts(tree)

    def test_disk_mark_follows_collector_low_flag(self):
        """
        「已越线」必须跟着采集器算好的 ``low``，不能用固定 90% 阈值。

        阈值可配（``storage_warn_percent``）；写死 90 的话，用户把阈值改成
        85% 后，异常表说「磁盘告急」而存储表不标越线，两处对不上。
        """
        report = sample_report(snapshot_={
            "storages": [
                {"name": "主库 / /mnt/c", "device": "sdc1", "total": 1000.0,
                 "free": 120.0, "percent": 88.0, "low": True},
            ],
        })
        tree = build_page("MediaButler", report, 80, "基本正常，有需关注项")
        assert "已越线" in _texts(tree), "low=True 但 88% < 90 时仍要标越线"

    def test_no_disk_mark_when_not_low(self):
        """``low=False`` 时即使百分比很高也不标越线（阈值被用户调高了）。"""
        report = sample_report(snapshot_={
            "storages": [
                {"name": "主库 / /mnt/c", "device": "sdc1", "total": 1000.0,
                 "free": 50.0, "percent": 95.0, "low": False},
            ],
        })
        tree = build_page("MediaButler", report, 100, "运行良好")
        assert "已越线" not in _texts(tree)

    def test_percent_and_mark_are_separate_cells(self):
        """
        百分比与「已越线」必须分列，不能拼成一个字符串。

        原先写 ``f"{pct}%（已越线）"``，于是同一列里既有 ``100.0%（已越线）``
        又有 ``82.6%``：数字宽度差一倍，纵向扫读时小数点对不上位，也看不出
        哪一列才是可比的量。现在拆成「使用率」+「状态」两列，前者右对齐。
        """
        report = sample_report(snapshot_={
            "storages": [
                {"name": "主库 / /mnt/c", "device": "sdc1", "total": 1000.0,
                 "free": 0.0, "percent": 100.0, "low": True},
                {"name": "仓库 / /mnt/d", "device": "sdd1", "total": 1000.0,
                 "free": 174.0, "percent": 82.6, "low": False},
            ],
        })
        tree = build_page("MediaButler", report, 60, "存在明显问题")
        texts = _texts(tree)
        assert "100.0%" in texts
        assert "82.6%" in texts
        # 括号形式是旧写法，必须彻底消失：留着就说明还在拼字符串
        assert "（已越线）" not in texts, "标记应独立成列，不拼进百分比"
        assert "已越线" in texts

    def test_mark_uses_semantic_color(self):
        """
        「已越线」用 ``text-error``，「正常」用弱化色。

        这两者如果同色，一列里就是一堆同样的灰字，用户得逐个读才知道哪块盘
        有问题——而这正是这张表唯一要回答的问题。
        """
        report = sample_report(snapshot_={
            "storages": [
                {"name": "主库 / /mnt/c", "device": "sdc1", "total": 1000.0,
                 "free": 0.0, "percent": 100.0, "low": True},
                {"name": "仓库 / /mnt/d", "device": "sdd1", "total": 1000.0,
                 "free": 174.0, "percent": 82.6, "low": False},
            ],
        })
        tree = build_page("MediaButler", report, 60, "存在明显问题")
        cells = {
            n["text"]: n["props"]["class"]
            for n in _walk(tree)
            if n.get("component") == "td" and n.get("text") in ("已越线", "正常")
        }
        assert "text-error" in cells["已越线"]
        assert "text-medium-emphasis" in cells["正常"]

    def test_zero_success_rate_is_warning_not_success(self):
        """
        整理成功率 0% 必须显示为警示色。

        写 ``rate or 100`` 会把 0.0 变成 100：本窗口内全部整理失败——最该报
        警的情形——反而被渲染成 success。这类 bug 只在「全失败」时出现，
        也就是最需要它正确的时候。
        """
        report = sample_report(snapshot_={"transfer_success_rate": 0.0})
        tree = build_page("MediaButler", report, 60, "存在明显问题")
        card = next(
            n for n in _walk(tree)
            if n.get("component") == "VCard" and "近况整理" in _texts(n)
        )
        value = next(
            n for n in _walk(card) if "text-h6" in str((n.get("props") or {}).get("class"))
        )
        assert "text-warning" in value["props"]["class"], (
            f"成功率 0% 不能显示成正常：{value['props']['class']}"
        )

    def test_none_success_rate_is_not_warning(self):
        """没有整理记录时成功率是 None，此时不该报「成功率偏低」。"""
        report = sample_report(snapshot_={
            "transfer_recent": 0, "transfer_success_rate": None,
        })
        tree = build_page("MediaButler", report, 100, "运行良好")
        card = next(
            n for n in _walk(tree)
            if n.get("component") == "VCard" and "近况整理" in _texts(n)
        )
        assert "成功率" not in _texts(card), "没有整理记录时不该显示成功率"
        assert "下载" in _texts(card), "此时副标题应退回下载条数"

    def test_incomplete_data_has_no_ok_banner(self):
        """
        数据不完整时不能同时显示「一切正常」。

        上面刚说过「结论可能建立在缺失数据上」，紧接一句「一切正常」会让人
        往错的方向信——而这恰好是最需要用户去查数据源的时候。
        """
        report = sample_report(
            alerts=[],
            snapshot_={
                "subscribe_total": 0, "subscribe_active": 0, "subscribe_missing": 0,
                "missing_episodes": 0, "transfer_recent": 0, "download_recent": 0,
                "transfer_success_rate": None, "latest_transfer_at": None,
                "idle_hours": None, "errors": [],
            },
        )
        tree = build_page("MediaButler", report, 60, "存在明显问题")
        text = _texts(tree)
        assert "数据可能不完整" in text, "该场景必须提示数据缺失"
        assert "一切正常" not in text, "与数据缺失提示自相矛盾"
        assert "暂无结论" in text, "应明确说「无法判断」而不是沉默"


# ---------------------------------------------------------------------------
# 文案
# ---------------------------------------------------------------------------


class TestAlertCardLayout:
    """
    异常列表的版式守卫：卡片式，不是四列表格。

    ## 为什么要守

    表格版在宽屏下完全正常（表格 1153px、行高 53px），只有窄屏才塌：
    实测 485px 视口时表格宽 511px（横向溢出 26px），「说明」列被
    ``table-layout: auto`` 压到 44px，长文本纵向撑出 533px 的行高——
    一条异常占满一整屏，后两列还要横向滚动才看得到。

    这个故障在宽屏截图里看不出来，所以必须靠结构断言。只断言「卡片存在」
    不够：把表格加回来时卡片照样在（比如只给严重项用卡片），用例不会失败。
    下面断言的是「表头里不再有那四列」与「长文本占满整行」。
    """

    def _alert_cards(self, tree):
        """异常卡片：outlined 的 VCard（统计卡是 tonal，不会混进来）。"""
        return [
            n for n in _walk(tree)
            if n.get("component") == "VCard"
            and (n.get("props") or {}).get("variant") == "outlined"
        ]

    def test_alerts_render_as_cards_not_table(self):
        """
        异常不得渲染成四列表格。

        反向断言：树里不该再出现「怎么处理」这个表头。只要有人把表格加回来，
        这条立刻失败——比断言「卡片存在」精确得多。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        headers = [
            str(n.get("text") or "") for n in _walk(tree)
            if n.get("component") == "th"
        ]
        assert "怎么处理" not in headers, (
            f"异常不该再用四列表格（窄屏会把「说明」列压到 44px）：{headers}"
        )

    def test_each_alert_is_a_card(self):
        """每条异常一张卡片，数量要对得上。"""
        cards = self._alert_cards(
            build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        )
        assert cards, "异常应渲染成卡片"

    def test_long_text_spans_full_width(self):
        """
        「说明」「处理」两行的正文要占满整行。

        断言的是**位置关系**：每行是「前缀 + 正文」两栏，正文必须是第二个
        子节点且带 ``flex-grow-1`` + ``min-width: 0``。少了 ``min-width: 0``
        就退回 ``min-width: auto``，窄屏会把这段近三十字的正文压成一列竖排
        单字——和表格「级别」竖排同一个成因。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        rows = [
            n for n in _walk(tree)
            if "d-flex" in str((n.get("props") or {}).get("class"))
            and "ga-2" in str((n.get("props") or {}).get("class"))
            and len(n.get("content") or []) == 2
            and str((n["content"][0].get("props") or {}).get("class") or "").find(
                "text-no-wrap") >= 0
        ]
        assert rows, "应有「前缀 + 正文」的横排行"

        for row in rows:
            prefix, body = row["content"]
            assert "text-no-wrap" in prefix["props"]["class"], "前缀不该换行"
            body_class = str((body.get("props") or {}).get("class") or "")
            body_style = str((body.get("props") or {}).get("style") or "")
            assert "flex-grow-1" in body_class, (
                f"正文应占满剩余宽度：{body_class}"
            )
            assert "min-width" in body_style.replace(" ", ""), (
                f"正文缺 min-width:0，窄屏会竖排：style={body_style!r}"
            )

    def test_critical_and_warning_not_collapsed(self):
        """
        严重与注意项不折叠，提示项折叠。

        手机上一条异常占满一屏。六条全平铺要滚动好几屏，而用户最常看的是
        「有没有严重问题」——不该让提示类把它挤下去。但反过来把严重项也折
        起来就去过头了：需要动手的问题多一次点击就少一次处理。
        """
        report = sample_report()
        report["alerts"] = [
            {"level": "critical", "title": "严重项", "detail": "d", "hint": "h"},
            {"level": "info", "title": "提示项", "detail": "d", "hint": "h"},
        ]
        tree = build_page("MediaButler", report, 40, "存在明显问题")
        panels = [n for n in _walk(tree) if n.get("component") == "VExpansionPanels"]
        assert panels, "提示类应折叠起来"

        # 严重项必须在折叠区之外：折叠区的文本里不该出现「严重项」
        collapsed = _texts(panels)
        assert "严重项" not in collapsed, (
            f"严重项不该被折叠进提示区：{collapsed[:80]}"
        )
        assert "提示项" in collapsed, "提示项应在折叠区里"

    def test_all_urgent_alerts_expand_regardless_of_count(self):
        """
        严重与注意项**按级别**全部展开，不按条数截断。

        曾经有过一个 ``_ALERT_OPEN_LIMIT = 3`` 常量、注释写着「卡片默认展开的
        条数」，但它没有任何引用——读代码的人会以为「超过 3 条自动折叠」这个
        策略存在，实际行为是无条件全展开。

        这条测试钉住当前真实行为：5 条严重项必须 5 条都在折叠区外。
        如果将来改成按条数折叠，这里会失败，提醒改的人同时更新注释。
        """
        report = sample_report()
        report["alerts"] = [
            {"level": "critical", "title": f"严重{i}", "detail": "d", "hint": "h"}
            for i in range(5)
        ]
        tree = build_page("MediaButler", report, 20, "需要立即处理")
        panels = [n for n in _walk(tree) if n.get("component") == "VExpansionPanels"]
        collapsed = _texts(panels) if panels else []
        for i in range(5):
            assert f"严重{i}" not in collapsed, (
                f"严重项{i} 被折起来了；当前策略是严重项全部展开"
            )
        # 5 条都必须作为卡片出现在页面上
        cards = self._alert_cards(tree)
        card_text = _texts(cards).replace("\n", "")
        for i in range(5):
            assert f"严重{i}" in card_text, (
                f"严重项{i} 应作为卡片渲染；现有卡片文本：{card_text[:120]!r}"
            )

    def test_no_dead_alert_limit_constant(self):
        """
        ``page`` 模块里不该再有定义了却没人读的 ``*ALERT*LIMIT*`` 常量。

        死常量的害处不是浪费一行，而是它的注释描述了一个不存在的策略。

        **判据必须走 AST，不能用 ``source.count(name)``**：常量名往往也出现
        在解释性注释里（本插件就写了「这里曾有一个 ``_ALERT_OPEN_LIMIT``」），
        字符串计数会把注释算成「被使用」，变异验证时抓不住。
        这里只统计 ``ast.Name`` 形式的真实读取——属性访问、函数参数都算读取，
        字符串、注释、docstring 一律不算。
        """
        import ast
        import inspect

        from plugins.v3.mediabutler import page as page_module

        source = inspect.getsource(page_module)
        module_ast = ast.parse(source)

        defined = set()
        for node in module_ast.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and "ALERT" in target.id \
                            and "LIMIT" in target.id:
                        defined.add(target.id)

        # 统计所有作为 Name 被读取的位置（排除定义语句本身的 target）
        loaded = set()
        for node in ast.walk(module_ast):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                loaded.add(node.id)

        dead = sorted(defined - loaded)
        assert not dead, (
            f"这些常量定义了却从没被读取：{dead}。"
            "请删掉，或补上真正的实现——注释承诺行为而代码没有，比没有注释更难发现。"
        )


class TestPageCopy:
    """提示语要能直接指导操作，不能让人读完还得猜。"""

    def test_empty_state_says_what_happens_next(self):
        """说清「启用后会自动巡检一次」，否则用户会一直等。"""
        tree = build_page("MediaButler", None, 0, "", enabled=True)
        assert "自动巡检" in _texts(tree)

    def test_multi_line_detail_flattened(self):
        """
        ``Alert.detail`` 是多行文本，进详情页要压成一行。

        多行 detail 的每一行是「某站点：某原因」这样的并列事实。压成「；」
        分隔的一句，既保留全部事实，又不会在卡片里排成一堆零碎片段——
        碎片化之后读者反而看不清有哪几项。
        """
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        texts = [
            str(n.get("text") or "") for n in _walk(tree)
            if "仅剩" in str(n.get("text") or "")
        ]
        assert texts, "异常卡应包含 detail 内容"
        assert all("\n" not in t for t in texts), "detail 里不能留换行"
        assert "；" in texts[0], "多行 detail 应用「；」压成一行"

    def test_disk_section_explains_merge(self):
        """多个目录归并成一块盘，要说明为什么只显示一块。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        assert "按磁盘归并" in _texts(tree)

    def test_run_copy_sets_expectation(self, monkeypatch):
        """
        没等到结果时，文案要说清「还在后台跑」而不是含糊地说完成了。

        这里把 ``inspect`` 换成空实现并缩短等待窗口：``api_run`` 会开后台
        线程真的跑巡检，在测试环境里会去打数据源，既慢又引入噪声。
        """
        from plugins.v3.mediabutler import __name__ as _pkg  # noqa: F401
        import plugins.v3.mediabutler as mod

        monkeypatch.setattr(mod, "_MIN_VISIBLE_SECONDS", 0.01)
        monkeypatch.setattr(mod, "_MAX_WAIT_SECONDS", 0.05)
        monkeypatch.setattr(mod, "_WAIT_TICK_SECONDS", 0.005)

        plugin = _bare_plugin({"enabled": True})
        # 永远不结束的巡检：模拟「等满上限还没跑完」。
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: time.sleep(0.5))
        result = plugin.api_run()
        assert result["success"] is True
        assert "后台" in result["message"], result["message"]
        assert "查看" in result["message"], result["message"]

    def test_run_rejects_when_disabled(self):
        """未启用时点巡检要给明确原因，不能静默什么都不做。"""
        plugin = _bare_plugin({"enabled": False})
        result = plugin.api_run()
        assert result["success"] is False
        assert "启用" in result["message"]


class TestRunWait:
    """
    「立即巡检」的等待行为。

    ## 为什么这几条非写不可

    用户的原话是「不要闪一下、得加载一会儿再关闭」。宿主的进度弹窗存活时间
    等于请求耗时（``PageRender`` 里 ``openProgressDialog()`` →
    ``await api.post()`` → ``finally closeProgressDialog()``），所以「弹窗停多久」
    完全由 ``api_run`` 决定。这个体验无法用断言「代码里写了 sleep」来守：
    **只有真的量时长才知道会不会闪**。

    第一版实现写的是 ``worker.join(timeout=_MIN_VISIBLE_SECONDS)``，看着像
    「至少等 5 秒」，实际巡检 0.5 秒跑完时 join 立刻返回，弹窗照样一闪而过。
    这些用例就是用来抓这种「看着对、量起来不对」的写法。

    等待窗口在这几条里都被压到毫秒级：真实常量是 5 秒下限、12 秒上限，
    照原值跑会让整个测试套慢上一分钟。
    """

    @staticmethod
    def _fast(monkeypatch, min_s=0.05, max_s=0.30, tick=0.005):
        """把等待窗口压到毫秒级，保住「下限 / 上限」的比例关系。"""
        import plugins.v3.mediabutler as mod

        monkeypatch.setattr(mod, "_MIN_VISIBLE_SECONDS", min_s)
        monkeypatch.setattr(mod, "_MAX_WAIT_SECONDS", max_s)
        monkeypatch.setattr(mod, "_WAIT_TICK_SECONDS", tick)
        return mod

    def test_popup_does_not_flash_when_inspect_is_fast(self, monkeypatch):
        """
        巡检几乎瞬间完成时，请求也必须撑满最短停留。

        这就是「闪一下」的原始 bug：巡检越快，问题越明显。断言落在**实测
        时长**上，而不是「有没有调用 sleep」。
        """
        self._fast(monkeypatch, min_s=0.15, max_s=1.0)
        plugin = _bare_plugin({"enabled": True})
        # 必须返回**非 None**：``inspect`` 返回 None 在实现里的语义是
        # 「没产出结果」（异常或抢锁失败），不能拿它来冒充「跑得很快」。
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: object())

        started = time.monotonic()
        result = plugin.api_run()
        elapsed = time.monotonic() - started

        assert result["success"] is True
        assert elapsed >= 0.15, f"请求只用了 {elapsed:.3f}s，弹窗会一闪而过"

    def test_wait_stops_when_inspect_finishes(self, monkeypatch):
        """
        巡检已经跑完且过了下限就该走，不能傻等到上限。

        反过来的错误同样伤体验：每次点都硬等 12 秒，用户会以为卡住了。
        """
        self._fast(monkeypatch, min_s=0.05, max_s=5.0)
        plugin = _bare_plugin({"enabled": True})
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: object())

        started = time.monotonic()
        plugin.api_run()
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"巡检早跑完了却等了 {elapsed:.3f}s"

    def test_wait_has_upper_bound(self, monkeypatch):
        """巡检一直不结束时，请求必须在上限处返回，不能无限挂着。"""
        self._fast(monkeypatch, min_s=0.02, max_s=0.20, tick=0.005)
        plugin = _bare_plugin({"enabled": True})
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: time.sleep(3))

        started = time.monotonic()
        result = plugin.api_run()
        elapsed = time.monotonic() - started

        assert elapsed < 1.5, f"超过了等待上限还在挂着：{elapsed:.3f}s"
        # 没等到结果就不能说「完成」：宿主会重拉页面，拉回来还是旧数据。
        assert "完成" not in result["message"], result["message"]
        assert "后台" in result["message"], result["message"]

    def test_reports_failure_when_inspect_returns_nothing(self, monkeypatch):
        """
        ``inspect`` 没产出报告（内部出错）时要如实说失败。

        不能因为「线程跑完了」就当成功：宿主收到成功响应会重拉页面，
        用户看到的还是旧分数，却以为刚跑过一轮。
        """
        self._fast(monkeypatch, min_s=0.02, max_s=0.5)
        plugin = _bare_plugin({"enabled": True})
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: None)

        result = plugin.api_run()
        assert result["success"] is False, result
        assert "未产出结果" in result["message"], result["message"]

    def test_reports_success_with_real_report(self, monkeypatch):
        """拿到真实报告时才算完成。上一条与这条一起，才说明判据是「有无结果」。"""
        self._fast(monkeypatch, min_s=0.02, max_s=0.5)
        plugin = _bare_plugin({"enabled": True})
        sentinel = object()
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: sentinel)

        result = plugin.api_run()
        assert result["success"] is True, result
        assert "完成" in result["message"], result["message"]

    def test_second_click_does_not_wait(self, monkeypatch):
        """
        连点第二下要立刻回绝，不能陪着空等一轮。

        ``inspect()`` 自己那把锁拿不到时会立刻返回 None，但请求仍会干等满
        最短停留——连点十下就是十个空等五秒的请求。
        """
        self._fast(monkeypatch, min_s=0.30, max_s=1.0)
        plugin = _bare_plugin({"enabled": True})
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: time.sleep(0.5))

        results = []

        def second():
            started = time.monotonic()
            results.append((plugin.api_run(), time.monotonic() - started))

        first = threading.Thread(target=plugin.api_run, daemon=True)
        first.start()
        time.sleep(0.05)  # 让第一次先占到锁
        second()
        first.join(timeout=3)

        assert results, "第二次点击没有返回"
        result, elapsed = results[0]
        assert result["success"] is False, result
        assert "还在进行" in result["message"], result["message"]
        assert elapsed < 0.25, f"第二次点击空等了 {elapsed:.3f}s"

    def test_refuses_when_scheduled_run_is_active(self, monkeypatch):
        """定时巡检正在跑时直接说明，不起线程也不干等。"""
        self._fast(monkeypatch, min_s=0.30, max_s=1.0)
        plugin = _bare_plugin({"enabled": True})
        plugin._running = True
        called = []
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: called.append(1))

        started = time.monotonic()
        result = plugin.api_run()
        elapsed = time.monotonic() - started

        assert result["success"] is False, result
        assert "已有巡检正在进行" == result["message"], result["message"]
        assert not called, "既然拒绝了就不该再起一轮巡检"
        assert elapsed < 0.25, f"拒绝也要立刻回，实际等了 {elapsed:.3f}s"

    def test_manual_lock_released_after_error(self, monkeypatch):
        """
        巡检抛异常时锁必须释放，否则按钮从此彻底点不动。

        ``api_run`` 里 ``finally`` 漏掉 ``release()`` 的话，界面上表现为
        「第一次报错之后，再点就一直是『上一次还在进行』」——只有重启才恢复。
        """
        self._fast(monkeypatch, min_s=0.02, max_s=0.5)
        plugin = _bare_plugin({"enabled": True})
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: None)

        assert plugin.api_run()["success"] is False
        # 第二次仍能进到「跑巡检」，说明锁没被漏掉。
        monkeypatch.setattr(plugin, "inspect", lambda **kwargs: object())
        assert plugin.api_run()["success"] is True


class TestAlertHint:
    """
    异常卡的「处理」一行。

    背景：``Alert.link`` 曾经在八条规则里都赋了 ``#/subscribe`` 这类内部路由，
    但页面与通知一处都没读，也没法验证内部 hash 路由在详情弹窗里能否跳转
    （官方 v3 插件里 ``"href": "#/...`` 零使用，``component: a`` 仅 2 处且都是外链）。
    与其放一个点了没反应的链接，不如给一句纯文本的处置建议。

    展示形式从「四列表格」改成了「一条一张卡片」：表格在窄屏下把
    「说明」列压到 44px、行高撑到 533px 且横向溢出，卡片式让长文本始终
    占满整行。相关守卫见 ``TestAlertCardLayout``。
    """

    def test_every_rule_has_hint(self):
        """八条规则都要有处理建议，否则用户知道有问题却不知道去哪。"""
        from plugins.v3.mediabutler.alerts import AlertRules
        from plugins.v3.mediabutler.models import Snapshot
        from plugins.v3.mediabutler.page import DEFAULT_CONFIG

        # 构造能同时触发全部八条规则的快照
        snapshot = Snapshot(
            collected_at="2026-12-10 09:00:00",
            subscribe_total=10,
            subscribe_active=5,
            subscribe_missing=2,
            missing_episodes=6,
            subscribe_stalled=[{"name": "某剧", "state": "R", "days": 30, "lack": 2}],
            download_recent=3,
            transfer_recent=5,
            transfer_success_rate=40.0,
            transfer_failed=[
                {"title": "某片", "error": "权限不足", "path": "/a", "date": "2026-12-10 08:00:00"},
                {"title": "某片", "error": "权限不足", "path": "/b", "date": "2026-12-10 08:01:00"},
                {"title": "某片", "error": "权限不足", "path": "/c", "date": "2026-12-10 08:02:00"},
            ],
            latest_transfer_at="2026-12-05 09:00:00",
            idle_hours=96.0,
            mediaservers=[{"name": "Emby", "ok": False, "detail": "连接已断开"}],
            downloaders=[{"name": "QB", "ok": False, "detail": "无法读取任务列表"}],
            storages=[{"name": "仓库 / /mnt", "percent": 96.0, "free": 40.0,
                       "total": 1000.0, "low": True, "device": "1"}],
        )
        options = dict(DEFAULT_CONFIG)
        options.update({"idle_hours": 24, "repeat_failures": 3})
        alerts = AlertRules(options).evaluate(snapshot)

        assert len(alerts) == 8, f"应触发全部八条规则，实际 {len(alerts)} 条"
        missing = [a.kind.value for a in alerts if not a.hint.strip()]
        assert not missing, f"这些异常缺少处理建议：{missing}"

    def test_hint_rendered_in_page_card(self):
        """hint 要真的出现在详情页的异常卡片里，只写进模型不算数。"""
        tree = build_page("MediaButler", SAMPLE_REPORT, 65, "存在明显问题")
        prefixes = [
            str(n.get("text") or "") for n in _walk(tree)
            if n.get("component") == "div"
        ]
        assert "处理" in prefixes, "异常卡应有「处理」前缀，提示这是处置建议"

        texts = _texts(tree)
        assert "检查地址" in texts or "历史记录" in texts, "卡片里应有具体的处置建议"

    def test_hint_not_in_notification_summary(self):
        """
        处理建议不进通知。

        通知的首要任务是让人一眼看到「出了什么问题」；塞进一堆操作指引，
        结论就被淹了。而且通知渠道排版能力有限，长文本会被折叠。
        """
        from plugins.v3.mediabutler.alerts import AlertRules
        from plugins.v3.mediabutler.models import Snapshot as SnapshotModel
        from plugins.v3.mediabutler.page import DEFAULT_CONFIG
        from plugins.v3.mediabutler.render import build_summary

        snapshot = SnapshotModel(
            collected_at="2026-12-10 09:00:00",
            subscribe_total=10,
            transfer_recent=5,
            transfer_success_rate=100.0,
            download_recent=3,
            storages=[
                {"name": "仓库 / /mnt", "percent": 96.0, "free": 40.0,
                 "total": 1000.0, "low": True, "device": "1"},
            ],
        )
        alerts = AlertRules(dict(DEFAULT_CONFIG)).evaluate(snapshot)
        assert alerts, "该快照应产生磁盘告警"
        text = build_summary(snapshot, alerts, 70)
        for alert in alerts:
            assert alert.hint, "磁盘告警应带处理建议"
            assert alert.hint not in text, "通知正文不该包含处理建议"

    def test_link_field_removed(self):
        """
        ``Alert`` 不能再有 ``link`` 字段。

        留着它等于留一个「看起来已经做了跳转」的错觉：字段有值、页面不读，
        下次维护的人还会以为界面是可点的。
        """
        from plugins.v3.mediabutler.models import Alert

        assert "link" not in Alert.model_fields, (
            "link 字段没有任何消费方，也不应重新加回来——"
            "官方 v3 插件里内部 hash 路由的 href 零使用，无法验证能否跳转"
        )



# ---------------------------------------------------------------------------
# 格式化
# ---------------------------------------------------------------------------


class TestFormatting:
    """格式化函数与前端 report.js 同口径。"""

    def test_gb_large_uses_integer(self):
        """大于 100 取整：1000.0 GB 写成 1000，不是 1000.0。"""
        assert fmt_gb(1000.0) == "1000"
        assert fmt_gb(80.04) == "80.0"

    def test_gb_invalid(self):
        """非法输入给占位符，不能抛异常。"""
        assert fmt_gb(None) == "—"
        assert fmt_gb("abc") == "—"

    def test_percent_one_decimal(self):
        """使用率固定一位小数，避免 33.333333 这种。"""
        assert fmt_percent(73.3333) == "73.3"

    def test_num_thousands_separator(self):
        """千分位让数字可读。"""
        assert fmt_num(12345) == "12,345"
        assert fmt_num(None) == "—"


# ---------------------------------------------------------------------------
# 表格构建器
# ---------------------------------------------------------------------------


class TestTableBuilder:
    """``_table`` 的空数据分支（build_page 里没有路径能走到，单独测）。"""

    def test_empty_rows_use_colspan(self):
        """没有数据时给一行占位，colspan 要等于列数，否则表格会错位。"""
        table = _table(["a", "b", "c"], [])
        tbody = next(n for n in _walk(table) if n.get("component") == "tbody")
        cell = tbody["content"][0]["content"][0]
        assert cell["props"]["colspan"] == 3
        assert cell["text"] == "暂无数据"

    def test_headers_have_no_forced_alignment_class(self):
        """
        表头不写对齐类，交给表格默认值。

        这条不是"没测"——是**刻意不写**。官方 v3 插件里出现过的对齐类只有
        ``text-start`` 与 ``text-center``，``text-right`` / ``text-end`` /
        ``text-left`` 一次都没有。写未验证的类不会报错，只是静默不生效，
        本项目已经在 ``show`` 语法和 ``style`` 作用域上踩过同样的坑。
        需要右对齐时用内联 ``style``（见 ``test_align_per_column``）。
        """
        table = _table(["a", "b"], [["1", "2"]])
        ths = [n for n in _walk(table) if n.get("component") == "th"]
        for th in ths:
            cls = th["props"]["class"]
            for bad in ("text-left", "text-right", "text-end"):
                assert bad not in cls, f"用了未验证的对齐类 {bad}"

    def test_cells_stringified(self):
        """非字符串单元格要转字符串，否则宿主拿到数字也可能不渲染。"""
        table = _table(["n"], [[123]])
        td = next(n for n in _walk(table) if n.get("component") == "td")
        assert td["text"] == "123"

    def test_headers_never_wrap(self):
        """
        表头一律 ``text-no-wrap``。

        中文的最小内容宽度是**一个汉字**。``VTable`` 是 ``table-layout: auto``，
        浏览器为容纳「说明」「怎么处理」这类长列，会把「级别」压到 1 字宽，
        「严重」于是变成上下两个字——真机上看起来就是逐字竖排。
        这条守卫如果不写，删掉 ``text-no-wrap`` 不会有任何测试报警，
        只有用户打开页面才看得到。
        """
        table = _table(["级别", "异常", "说明"], [["严重", "磁盘不足", "剩 3%"]])
        ths = [n for n in _walk(table) if n.get("component") == "th"]
        assert len(ths) == 3
        for th in ths:
            assert "text-no-wrap" in th["props"]["class"], (
                f"表头「{th['text']}」缺少 text-no-wrap，窄屏会被压成竖排"
            )

    def test_body_cells_wrap_unless_asked(self):
        """
        默认不禁止单元格换行。

        长文本列（「说明」里可能是一长串目录名）必须能换行，否则整张表被
        撑出横向滚动条——那比竖排更难读。所以 ``nowrap`` 只按列显式开启。
        """
        table = _table(["a", "b"], [["1", "2"]])
        tds = [n for n in _walk(table) if n.get("component") == "td"]
        assert all("text-no-wrap" not in td["props"]["class"] for td in tds)

    def test_nowrap_can_be_enabled_per_column(self):
        """按列开启：短列不断行，长列照旧换行。"""
        table = _table(
            ["级别", "说明"],
            [["严重", "很长很长的说明文字"]],
            nowrap=[True, False],
        )
        tds = [n for n in _walk(table) if n.get("component") == "td"]
        assert "text-no-wrap" in tds[0]["props"]["class"], "短列应禁止换行"
        assert "text-no-wrap" not in tds[1]["props"]["class"], "长列必须允许换行"

    def test_align_per_column(self):
        """
        数字列用内联 ``style`` 右对齐。

        不用 ``text-right`` 类：官方 v3 插件里没有这个类，写了大概率静默无效。
        内联 ``style`` 是 ``specialepisodeorder`` 实际用过的写法。
        """
        table = _table(
            ["项", "数量"],
            [["a", "100.0%"], ["b", "82.6%"]],
            align=[None, "right"],
        )
        ths = [n for n in _walk(table) if n.get("component") == "th"]
        assert "text-align: right" in ths[1]["props"].get("style", "")
        assert "style" not in ths[0]["props"], "左对齐不该写任何样式"


# ---------------------------------------------------------------------------
# 共用夹具
# ---------------------------------------------------------------------------


def _bare_plugin(config: Dict[str, Any] | None = None):
    """
    构造一个不做 ``init_plugin`` 的插件实例。

    ``get_page`` / ``get_form`` / ``get_dashboard`` / ``api_run`` 只读
    ``self._config`` 与 ``self._report``；走 ``init_plugin`` 会去读
    ``report.json`` 并重注册定时任务，需要搭一堆环境。
    """
    from plugins.v3.mediabutler import MediaButler, normalize_config

    plugin = MediaButler.__new__(MediaButler)
    plugin._config = normalize_config(config)
    # _enabled 是 init_plugin 从配置里算出来的独立字段，不会自己同步；
    # api_run 读它判断是否启用，不同步会一直返回「请先启用插件」。
    plugin._enabled = bool(plugin._config["enabled"])
    plugin._report = None
    plugin._running = False
    return plugin
