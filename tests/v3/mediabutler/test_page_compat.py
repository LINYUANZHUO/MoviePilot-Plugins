"""
影库体检 Vue 联邦界面的契约测试。

0.0.7 起插件改用 Vue 联邦渲染，界面不在 Python 里，而在
``frontend/src/components/`` 下。渲染模式一换，此前的「Vuetify JSON
组件白名单」「首屏像素高度」这类断言全部失去意义——它们测的是宿主渲染器
对 JSON 的处理，而宿主现在根本不读那些 JSON。

所以这个文件重新定义了要守住的东西：

1. **渲染模式与产物**：声明了 vue 就必须真的提交 dist/assets/remoteEntry.js，
   且 exposes 里 Page 与 Config 都在。少一个，对应界面就是空白页。
2. **样式不外泄**：插件 CSS 一旦出现全局选择器，会把宿主整个界面一起改掉。
3. **前后端同口径**：磁盘按设备号归并、数据完整性判断，前端各有一份实现，
   必须与后端规则一致。这两条都是踩过的坑，不能因为「搬到了 JS」就失守。
4. **文案不矛盾**：提示条说数据缺失时，AI 不能一边说运行正常。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from plugins.v3.mediabutler.ai import PROMPT_TEMPLATE, _situation
from plugins.v3.mediabutler.models import Alert, AlertKind, AlertLevel, Snapshot

PLUGIN_DIR = Path(__file__).resolve().parents[3] / "plugins.v3" / "mediabutler"
FRONTEND = PLUGIN_DIR / "frontend"
DIST_ASSETS = PLUGIN_DIR / "dist" / "assets"


def _make_snapshot(**kwargs) -> Snapshot:
    """构造一个默认正常的快照，用关键字覆盖需要测试的字段。"""
    base = dict(
        collected_at="2026-12-09 11:34:23",
        subscribe_total=42,
        subscribe_active=6,
        subscribe_missing=2,
        missing_episodes=3,
        download_recent=11,
        transfer_recent=24,
        transfer_success_rate=87.5,
        latest_transfer_at="2026-12-09 08:12:00",
        idle_hours=3.0,
    )
    base.update(kwargs)
    return Snapshot(**base)


# ---------------------------------------------------------------- 渲染模式与产物

class TestRenderModeArtifacts:
    """
    渲染模式声明与产物必须一致。

    这是最容易出低级事故的一组：声明 vue 但忘了提交 dist，宿主请求
    remoteEntry.js 得到 404，界面表现为一片空白而不是报错，
    用户只会以为「插件坏了」。
    """

    def test_remote_entry_exists(self):
        """联邦入口必须存在，否则整个 Vue 界面加载不了。"""
        assert (DIST_ASSETS / "remoteEntry.js").is_file(), (
            f"缺少联邦入口 {DIST_ASSETS / 'remoteEntry.js'}；"
            "改完前端后要执行 npm run build 并提交 dist 目录"
        )

    def test_exposes_page_config_and_dashboard(self):
        """
        remoteEntry 必须同时暴露 Page / Config / Dashboard。

        Vue 模式下宿主在三个不同文件里按名加载，缺哪个对应界面就空白：

        - PluginDataDialog.vue    → './Page'
        - PluginConfigDialog.vue  → './Config'（get_form 返回空 schema 时）
        - DashboardElement.vue    → './Dashboard'

        这三处失败都只打一行 console.error，不报错、不崩溃，
        界面表现为局部空白，肉眼极难归因。所以必须在产物层面锁死。
        """
        entry = (DIST_ASSETS / "remoteEntry.js").read_text(encoding="utf-8")
        assert "./Page" in entry, "remoteEntry 未暴露 ./Page，详情页会空白"
        assert "./Config" in entry, "remoteEntry 未暴露 ./Config，设置弹窗会空白"
        assert "./Dashboard" in entry, (
            "remoteEntry 未暴露 ./Dashboard，首页仪表盘卡片会空白。"
            "Vue 模式下宿主不渲染 get_dashboard() 的 elements，只加载这个组件"
        )

    def test_plugin_version_matches_frontend(self):
        """插件版本与前端 package.json 必须一致，否则排查问题时会看错产物。"""
        from plugins.v3.mediabutler import MediaButler

        pkg = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
        assert pkg["version"] == MediaButler.plugin_version

    def test_expose_sources_exist(self):
        """vite 配置里 expose 的每个源文件都必须真实存在。"""
        config = (FRONTEND / "vite.config.js").read_text(encoding="utf-8")
        pairs = re.findall(
            r"'\./([A-Za-z]+)':\s*'\./src/components/([A-Za-z]+\.vue)'", config
        )
        assert pairs, "vite 配置里没解析到任何 expose"
        for _, filename in pairs:
            assert (FRONTEND / "src" / "components" / filename).is_file(), (
                f"vite 配置暴露了 {filename}，但文件不存在"
            )


def _config_code() -> str:
    """
    读取 vite 配置，但剥掉注释，只留真正会生效的代码。

    这份配置带着大段注释解释「为什么不用 OriginJS 的 generate: false」，
    直接对全文做字符串断言会把注释当成配置命中，误报。断言要落在代码上。
    """
    text = (FRONTEND / "vite.config.js").read_text(encoding="utf-8")
    # 先去块注释，再去行注释（顺序不能反，否则块注释里的 // 会截断）
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    text = re.sub(r"^\s*//.*$", "", text, flags=re.MULTILINE)
    return text


class TestFederationToolchain:
    """
    联邦构建工具链必须与 MoviePilot 官方文档一致。

    官方《前端远程模块开发指南》第 4 节要求用 ``@module-federation/vite``，
    并且写了三件不能猜的事：``filename: 'assets/remoteEntry.js'``、
    ``shared`` 用 ``import: false``、``dts: false``。

    为什么值得单独锁一组测试：这三处写错的后果全是**静默**的。

    - ``filename`` 少写 ``assets/`` 前缀 → 产物落到 ``dist/remoteEntry.js``，
      宿主按 ``dist/assets`` 找得到 404，界面一片空白；
    - ``shared`` 误用 OriginJS 的 ``generate: false`` → 被新包静默忽略，
      插件自己打一份 Vue 进去 → 双实例 → 响应式失效而界面看着正常；
    - 两个联邦包混用 → 同上。

    构建全部成功退出、不报一个错。只能靠查配置和产物。
    """

    def test_uses_official_federation_plugin(self):
        """必须用官方文档指定的 @module-federation/vite，不能是 OriginJS。"""
        config = _config_code()
        assert "@module-federation/vite" in config, (
            "文档要求从 '@module-federation/vite' 导入 federation"
        )
        # 注释里允许提到旧包（说明迁移原因），但 import 语句不能有它
        imports = re.findall(r"^\s*import\s+.*$", config, re.MULTILINE)
        for line in imports:
            assert "@originjs/vite-plugin-federation" not in line, (
                f"仍在导入 OriginJS 联邦包：{line.strip()}"
            )

    def test_originjs_not_in_dependencies(self):
        """package.json 里不能还留着 OriginJS，否则两个包会互相干扰。"""
        pkg = json.loads((FRONTEND / "package.json").read_text(encoding="utf-8"))
        declared = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
        assert "@originjs/vite-plugin-federation" not in declared, (
            "依赖里还有 OriginJS 联邦包，应用 @module-federation/vite 之后必须移除"
        )
        assert "@module-federation/vite" in declared, "缺少官方联邦构建插件"

    def test_filename_keeps_assets_prefix(self):
        """
        filename 必须是 'assets/remoteEntry.js'，不是 'remoteEntry.js'。

        两个包的 filename 基准目录不同：OriginJS 从 ``outDir/assets`` 算起，
        @module-federation/vite 从 ``outDir`` 根算起。同样写 'remoteEntry.js'，
        前者落盘 ``dist/assets/remoteEntry.js``，后者落盘 ``dist/remoteEntry.js``。
        迁移时照抄旧值，产物就会跑到 dist 根上，而 get_render_mode() 返回的是
        "dist/assets"，宿主直接 404。
        """
        config = _config_code()
        m = re.search(r"filename:\s*['\"]([^'\"]+)['\"]", config)
        assert m, "vite 配置里没找到 federation 的 filename"
        assert m.group(1) == "assets/remoteEntry.js", (
            f"filename 是 {m.group(1)!r}，应为 'assets/remoteEntry.js'；"
            "否则产物落在 dist/ 根上，宿主按 dist/assets 找会 404"
        )

    def test_shared_uses_import_false(self):
        """
        shared 必须用 ``import: false``，不是 OriginJS 的 ``generate: false``。

        迁移指南 Step 5 专门提醒过：``generate: false`` 没有直接对应项，
        别想当然照搬。写错的字段会被**静默忽略**，结果是插件自己打包一份 Vue，
        页面里出现两个 Vue 实例——响应式失效但界面看起来完全正常。
        """
        config = _config_code()
        assert "generate: false" not in config, (
            "shared 里还留着 OriginJS 的 generate: false，"
            "新包不认这个字段，会被静默忽略导致插件重复打包 Vue"
        )
        # 三个共享依赖都要写 import: false
        assert config.count("import: false") >= 3, (
            "vue / vuetify / vuetify/styles 三项都要 import: false，"
            f"当前只出现 {config.count('import: false')} 次"
        )

    def test_outdir_still_points_to_plugin_dist(self):
        """产物仍要写到插件根目录的 dist/，与 get_render_mode 的 dist/assets 对齐。"""
        config = _config_code()
        assert re.search(r"outDir:\s*['\"]\.\./dist['\"]", config), (
            "outDir 应保持 '../dist'，否则宿主按插件目录找 dist/assets 会 404"
        )

    def test_remote_entry_exports_get_and_init(self):
        """
        产出的 remoteEntry.js 必须是带 get/init 导出的 ESM 容器。

        宿主 ``federationRuntime.ts`` 用 ``@module-federation/enhanced/runtime``
        的 loadRemote 加载，它只认 ``get`` / ``init`` 两个导出。缺了宿主会在
        运行时抛错，而不是在构建时。这里直接查产物文本，比装起来试快得多。
        """
        entry = (DIST_ASSETS / "remoteEntry.js").read_text(encoding="utf-8")
        exports = re.search(r"export\{([^}]*)\}", entry)
        assert exports, "remoteEntry.js 里没有 ESM export 声明"
        body = exports.group(1)
        assert "as get" in body, "remoteEntry.js 未导出 get，宿主无法加载远程模块"
        assert "as init" in body, "remoteEntry.js 未导出 init，共享作用域无法初始化"


class TestStyleIsolation:
    """
    插件样式不能改到宿主界面。

    插件页面嵌在宿主里，任何一条全局选择器（body / html / *）或
    Vuetify 类名覆盖，都会把整个 MoviePilot 改成另一副样子。
    构建产物里的 CSS 是最终事实，所以直接查产物。
    """

    def test_no_global_selectors_in_built_css(self):
        """构建后的 CSS 里不能出现全局选择器。"""
        css_files = list(DIST_ASSETS.glob("*.css"))
        assert css_files, "没有构建产物 CSS"
        for css in css_files:
            text = css.read_text(encoding="utf-8")
            for selector in ("body", "html", "*"):
                assert not re.search(
                    rf"(^|[,}}])\s*{re.escape(selector)}\s*[,{{]", text
                ), f"{css.name} 含全局选择器 {selector!r}，会污染宿主样式"

    def test_no_vuetify_class_overrides(self):
        """
        构建后不能出现「主体是 .v-* / .mdi-*」的规则，否则会覆盖宿主主题。

        判据必须看选择器主体，不能只看「出现过 .v-」。
        这里踩过一个真实坑：早先的 postcss 过滤写成
        ``selector.includes('.v-')``，把
        ``.v-theme--dark .mb-root { --mb-bg: ... }``
        整条删掉了——它含 .v-，但作用对象是插件自己的 .mb-root。
        结果：暗色模式下插件仍是亮色底，白纸贴在黑界面上，
        构建不报错，产物里只是静静少了一段。
        """
        for css in DIST_ASSETS.glob("*.css"):
            text = css.read_text(encoding="utf-8")
            # 逐个规则检查主体，允许「.v-theme--dark .mb-root」这种前缀用法
            for selector in re.findall(r"([^{}]+)\{", text):
                for part in selector.split(","):
                    last = part.strip().split()[-1] if part.strip() else ""
                    assert not re.match(r"^\.(v-|mdi-)", last), (
                        f"{css.name} 直接改写了宿主类名：{part.strip()}"
                    )

    def test_dark_theme_variables_survive_build(self):
        """
        暗色主题的 CSS 变量覆盖必须活到构建产物里。

        这条是上面那个坑的守门员：暗色变量写在
        ``.v-theme--dark .mb-root`` 下，一旦过滤规则写宽了就会整条丢失，
        而且没有任何报错。只能查产物里 --mb-bg 的暗色取值是否还在。
        """
        dark_bg = "#14130f"
        shallow = "\n".join(
            css.read_text(encoding="utf-8") for css in DIST_ASSETS.glob("*.css")
        )
        assert dark_bg in shallow, (
            f"构建产物里找不到暗色底 {dark_bg}，说明 "
            "`.v-theme--dark .mb-root` 规则被 postcss 误删了；"
            "暗色模式下插件会是亮色底"
        )

    def test_component_styles_are_scoped(self):
        """源组件里的样式必须 scoped，避免与宿主类名撞车。"""
        for vue in (FRONTEND / "src" / "components").glob("*.vue"):
            text = vue.read_text(encoding="utf-8")
            if "<style" not in text:
                continue
            assert "<style scoped>" in text, f"{vue.name} 的样式没有 scoped"


# ---------------------------------------------------------------- 前后端同口径

class TestFrontendLogicMatchesBackend:
    """
    前端有自己的一份数据整理逻辑，必须与后端同规则。

    Vue 模式下页面完全由前端渲染，后端不再参与排版，所以
    「按设备号归并磁盘」这条只在 JS 里实现了。这是曾经出过真实 bug 的地方
    （两块同型号硬盘容量一致，按容量归并会把 3 块盘说成 2 块），
    因此必须在源码层锁住规则，而不是靠人工检查。
    """

    @pytest.fixture(scope="class")
    @staticmethod
    def report_js() -> str:
        """读取前端的数据整理模块源码。"""
        return (FRONTEND / "src" / "utils" / "report.js").read_text(encoding="utf-8")

    def test_groups_by_device_not_capacity(self, report_js):
        """归并键必须优先用设备号，容量只能作为退路。"""
        assert "item.device" in report_js, "归并逻辑没有用到设备号"
        assert re.search(r"item\.device\s*\n?\s*\?\s*`dev:", report_js), (
            "归并键必须优先取 device，缺失时才退回容量"
        )

    def test_same_disk_takes_worst_values(self, report_js):
        """同盘多目录取最高使用率与最小剩余，不能取平均。"""
        assert "Math.max(record.percent" in report_js
        assert "Math.min(record.free" in report_js

    def test_incomplete_rule_uses_same_three_fields(self, report_js):
        """
        前端判断「数据不完整」的条件必须与后端一致。

        两边口径不同会出现：后端认为数据不全所以不告警，
        前端却按完整数据展示，用户看到一份自相矛盾的页面。
        """
        for field in ("subscribe_total", "transfer_recent", "download_recent"):
            assert field in report_js, f"dataIsIncomplete 缺少字段 {field}"
        # 有采集错误时不判为「数据不完整」，那条提示已经由错误条承担
        assert "errors" in report_js, "dataIsIncomplete 必须考虑采集错误"


# ---------------------------------------------------------------- AI 与提示不矛盾

class TestNoContradiction:
    """
    提示条与 AI 解读不能互相打脸。

    真实截图里出现过：黄色提示条说「结论可能建立在缺失数据上」，
    紧邻的 AI 面板却说「整体运行基本正常」。修法是让模型也拿到
    「数据不完整」这个信号，而不是指望它从全 0 的数字里自己猜。
    """

    def _incomplete_snapshot(self) -> Snapshot:
        """复刻截图那一次的数据：订阅/整理/下载全 0。"""
        return _make_snapshot(
            subscribe_total=0, subscribe_active=0, subscribe_missing=0,
            missing_episodes=0, download_recent=0, transfer_recent=0,
            transfer_success_rate=None, latest_transfer_at="2026-11-30 10:36:04",
            idle_hours=219.1,
        )

    def test_situation_warns_when_data_incomplete(self):
        """数据不完整时必须给模型明确情境说明。"""
        situation = _situation(self._incomplete_snapshot(), [])
        assert situation, "数据不完整时必须给模型情境说明"
        assert "运行正常" in situation, "情境说明要显式禁止模型说「运行正常」"

    def test_prompt_has_no_conflicting_instruction(self):
        """模板不能自己写着「没异常就说运行正常」，又靠另一句去否定它。"""
        assert "如果没有异常就说明运行正常" not in PROMPT_TEMPLATE
        assert "{situation}" in PROMPT_TEMPLATE

    def test_no_situation_when_data_ok(self):
        """数据正常且有异常时不必插入情境说明，模型照常分析即可。"""
        alert = Alert(kind=AlertKind.STORAGE_LOW, level=AlertLevel.CRITICAL,
                      title="磁盘不足", detail="qb_3", dedupe_key="storage_low")
        assert _situation(_make_snapshot(), [alert]) == ""


# ---------------------------------------------------------------- 详情页组件

class TestPageComponentCopy:
    """
    详情页组件里的关键结构。

    这些断言不是「测文案」本身，而是在守几条曾经出过问题的行为：
    数据不全时不铺开全 0 的参考值、磁盘告警不重复、按钮入口存在。
    """

    @pytest.fixture(scope="class")
    @staticmethod
    def page_vue() -> str:
        """读取详情页组件源码。"""
        return (FRONTEND / "src" / "components" / "Page.vue").read_text(encoding="utf-8")

    def test_zero_facts_hidden_when_incomplete(self, page_vue):
        """数据不可信时不再铺开一整行全 0 的参考值。"""
        assert "incomplete" in page_vue
        assert 'v-if="!incomplete"' in page_vue

    def test_ai_panel_collapsible(self, page_vue):
        """AI 解读默认收起，标题只放第一句。"""
        assert "aiOpen" in page_vue
        assert "ai.head" in page_vue

    def test_has_run_button(self, page_vue):
        """详情页必须有触发巡检的入口。"""
        assert "runNow" in page_vue
        assert "/run" in page_vue

    def test_uses_plugin_api_path(self, page_vue):
        """数据必须通过宿主注入的 api 走插件路由，不能硬编码宿主接口。"""
        assert "plugin/${pid.value}" in page_vue

    def test_gauge_has_accessible_label(self, page_vue):
        """刻度尺是纯视觉元素，必须给屏幕阅读器一个等价的文字说明。"""
        assert "aria-label" in page_vue

    def test_alert_detail_dedup(self, page_vue):
        """磁盘告警的明细与下方表格重复，页面有表格时改用指路语。"""
        assert "storage_low" in page_vue
        assert "存储余量" in page_vue

    def test_four_states_covered(self, page_vue):
        """加载 / 空 / 错误 / 正常 四种状态都要有，缺一种会露出空白。"""
        for state in ("loading", "empty", "error"):
            assert f"state === '{state}'" in page_vue, f"缺少 {state} 状态"


# ---------------------------------------------------------------- 设置页组件

class TestConfigComponentCoversAllFields:
    """
    设置组件必须覆盖全部配置项。

    Vue 模式下后端不再描述表单结构，配置项只在 Config.vue 里出现一次。
    漏掉哪一项，用户就再也改不了那一项，而且不会报错。
    """

    @pytest.fixture(scope="class")
    @staticmethod
    def config_vue() -> str:
        """读取设置组件源码。"""
        return (FRONTEND / "src" / "components" / "Config.vue").read_text(encoding="utf-8")

    def test_every_default_config_key_is_editable(self, config_vue):
        """DEFAULT_CONFIG 的每个键都必须在设置组件里出现。"""
        from plugins.v3.mediabutler.page import DEFAULT_CONFIG

        missing = [key for key in DEFAULT_CONFIG if key not in config_vue]
        assert not missing, f"设置组件缺少配置项：{missing}（用户将无法修改这些项）"

    def test_emits_save_and_close(self, config_vue):
        """必须实现宿主约定的 save / close 事件，否则弹窗关不掉也存不了。"""
        assert "defineEmits" in config_vue
        for event in ("save", "close"):
            assert f"'{event}'" in config_vue, f"未声明 {event} 事件"

    def test_accepts_initial_config(self, config_vue):
        """必须接收 initialConfig，否则打开设置看到的是内置默认值。"""
        assert "initialConfig" in config_vue

    def test_falls_back_to_backend_config(self, config_vue):
        """
        initialConfig 为空时必须回后端取。

        直接渲染内置默认值最危险：用户看到的是一份「看起来是自己的、
        其实全是默认值」的表单，一保存就把真实配置覆盖了。
        """
        assert "/config" in config_vue

    def test_validates_cron(self, config_vue):
        """
        cron 表达式必须在前端先校验。

        后端 CronTrigger.from_crontab 遇到非法表达式会直接放弃注册定时任务，
        用户收不到任何提示——插件显示已启用，但永远不会自动巡检。
        """
        assert "cronError" in config_vue

    def test_avoids_host_private_components(self, config_vue):
        """
        只用宿主一定会注册的标准 Vuetify 组件。

        VCronField 之类是宿主私有的自定义组件，官方 V3 JSON 表单里出现过，
        但组件级联邦加载时它是否注册无从验证；用普通文本框加预设标签更稳。
        """
        assert "VCronField" not in config_vue, (
            "不要依赖宿主私有的 VCronField，改用 VTextField + 预设"
        )


class TestThemeFollowing:
    """
    三个组件都必须跟随宿主明暗主题。

    这里出过一次真实事故，两个坑叠在一起，而且都**不报错**：

    坑一：`Config.vue` 的 scoped 样式里把颜色写死成 `#1a1917` / `#6b655c` /
    `#948d82`（都是浅色主题的取值）。暗色宿主里根节点取了暗底，文字仍是近黑色，
    整页「黑底上糊着更黑的黑」。布局、间距、边框、开关全都正常，只有那几行
    自己写的文字不变色，看上去像「主题没生效」而不是「颜色写错了」。

    坑二：写死颜色的**原因**是 `Config.vue` 没有 import `tokens.css`。
    组件用 `var(--mb-*)` 却拿不到变量定义时，Vite 不会把 tokens 算进它的
    样式依赖，产物里 `./Config` 的 CSS 映射就只有自己那份（不含 tokens），
    变量取空、颜色全部失效。所以「不导入 tokens」和「写死颜色」是同一个 bug
    的两面——修掉一面必须同时修另一面。

    这组测试锁住三件事：不许写死颜色、每个用变量的组件必须导入 tokens、
    产物里每个 expose 的 CSS 映射必须包含 tokens。
    """

    def test_no_hardcoded_colors_in_components(self):
        """
        组件的 scoped 样式里不能写死颜色值。

        写死就等于放弃了明暗切换：这些值只对当前主题有效，换个主题就是错的。
        颜色一律走 tokens.css 的 CSS 变量。
        """
        import re as _re

        hard = []
        for path in (FRONTEND / "src" / "components").glob("*.vue"):
            text = path.read_text(encoding="utf-8")
            style = _re.search(r"<style[^>]*>(.*?)</style>", text, _re.DOTALL)
            if not style:
                continue
            block = style.group(1)
            for line in block.splitlines():
                stripped = line.strip()
                if stripped.startswith(("/*", "*", "//")) or stripped.startswith("*/"):
                    continue
                # 只关心颜色属性，且值必须是十六进制或 rgb，var() / inherit / none 放行
                if not _re.match(r"^(color|background|border[a-z-]*|fill|stroke)\s*:", stripped):
                    continue
                if _re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", stripped):
                    hard.append(f"{path.name}: {stripped}")
        assert not hard, (
            "组件样式里写死了颜色，暗色主题下不会跟随（会变成黑底黑字）：\n  "
            + "\n  ".join(hard)
            + "\n应改用 tokens.css 的 var(--mb-*)"
        )

    def test_components_using_vars_import_tokens(self):
        """
        用到 `var(--mb-*)` 的组件必须自己 import tokens.css。

        不导入的话 Vite 不会把 tokens 算作该组件的样式依赖，产物里的 CSS
        映射就缺这一项，变量取空 → 颜色全部失效。这个失败在开发时看不见
        （dev server 会加载全部样式），只在联邦产物里出现。
        """
        for path in (FRONTEND / "src" / "components").glob("*.vue"):
            text = path.read_text(encoding="utf-8")
            if "var(--mb-" not in text:
                continue
            assert "styles/tokens.css" in text, (
                f"{path.name} 用了 var(--mb-*) 但没有 import tokens.css；"
                "联邦产物里该组件的 CSS 映射不会包含 tokens，变量会取空"
            )

    def test_every_expose_css_mapping_includes_tokens(self):
        """
        产物里每个 expose 的 CSS 映射都必须包含 tokens 那一项。

        这是上一条的产物级验证。`remoteEntry.js` 里形如
        `__vite__mapDeps([0,2])`，数字是映射表下标。tokens 必须在每个
        expose 的列表里，否则那个组件加载后拿不到 CSS 变量。

        源码写得对不代表产物对（比如组件通过别的文件间接引用时，
        Vite 可能把 tokens 归到共享 chunk 而漏掉某个 expose），所以查产物。
        """
        import re as _re

        entry = (DIST_ASSETS / "remoteEntry.js").read_text(encoding="utf-8")

        table = _re.search(r"m\.f=\[([^\]]*)\]", entry)
        assert table, "remoteEntry.js 里没找到 CSS 映射表"
        files = [s.strip().strip('"') for s in table.group(1).split(",")]
        token_idx = [i for i, f in enumerate(files) if "tokens" in f]
        assert token_idx, (
            f"CSS 映射表里没有 tokens：{files}；"
            "说明没有任何组件被正确关联到 tokens.css"
        )
        tokens = token_idx[0]

        for match in _re.finditer(
            r'"\./(\w+)":async\(\)=>\{[^}]*?__vite__mapDeps\(\[([0-9,]*)\]\)', entry
        ):
            name, deps = match.group(1), match.group(2)
            idx = [int(x) for x in deps.split(",") if x]
            assert tokens in idx, (
                f"./{name} 的 CSS 映射是 {idx}（{files}），"
                f"不含 tokens 下标 {tokens}；该组件加载后 CSS 变量会是空的"
            )


class TestNoFakeThemeClass:
    """
    **不许依赖 `.v-theme--dark` 这个类。宿主根本没有它。**

    这是 0.0.10 修复失败的真根因，值得单独立一组测试。

    事故经过：0.0.10 我把暗色写成 `.v-theme--dark .mb-root`，本地预览
    截图一片正常，装到宿主里暗色完全没生效，用户报了第二次。

    为什么全绿：宿主 Vuetify 只定义两套主题，名字叫 `plain` 与 `glass`
    （`MoviePilot-Frontend/src/plugins/vuetify/theme.ts`：
    `defaultTheme: 'plain'`，`themes: { glass, plain }`）；明暗不是换主题名，
    而是 `themePalette.ts` 里把主题对象的 `dark` 布尔值改掉。所以 DOM 上的
    类名**永远**是 `.v-theme--plain` 或 `.v-theme--glass`，从头到尾不存在
    `.v-theme--dark`。我写的每一条暗色规则都是死代码。

    而我自建的预览环境恰好把主题命名成 `light` / `dark`（Vuetify 默认名），
    于是 `.v-theme--dark` 在预览里完美命中。**预览环境的配置与宿主不一致时，
    它能「证明」任何错误的实现是对的**——这是比 bug 本身更贵的教训。

    现在的做法：组件从 `useTheme().global.current.value.dark` 读布尔值
    （与主题叫什么无关），自己在根节点挂 `.mb-dark`，样式用同元素选择器
    `.mb-root.mb-dark`。同元素选择器不依赖祖先链，连 VDialog teleport 到
    body 都不影响。

    这组测试锁三件事：源码里不许出现 `.v-theme--dark`；暗色入口只有
    `.mb-root.mb-dark` 一种；产物里也不许出现 `.v-theme--dark`。
    """

    #: 允许出现 `v-theme--dark` 字样的唯一理由——注释里解释它为什么不能用。
    #: 所以断言前必须先剥注释，否则注释会被当成代码（0.0.9 踩过一次）。
    def _code_only(self, path):
        text = path.read_text(encoding="utf-8")
        # 先剥块注释再剥行注释，顺序不能反：块注释里可能含 `//`
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
        text = re.sub(r"(?m)^\s*//.*$", "", text)
        # 模板里的 HTML 注释同理
        text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
        return text

    def test_no_dark_theme_class_selector_in_sources(self):
        """
        源码（组件 + 样式表）里不许把 `.v-theme--dark` 写成选择器。

        宿主的主题类名是 plain / glass，`.v-theme--dark` 永不出现，
        写在选择器里就是死代码——不报错、不警告，只是静静不生效。
        """
        offenders = []
        patterns = [
            *(FRONTEND / "src" / "components").glob("*.vue"),
            *(FRONTEND / "src" / "styles").glob("*.css"),
        ]
        for path in patterns:
            for lineno, line in enumerate(self._code_only(path).splitlines(), 1):
                if "v-theme--dark" in line:
                    offenders.append(f"{path.name}:{lineno}: {line.strip()}")
        assert not offenders, (
            "把 `.v-theme--dark` 当选择器用了。宿主的 Vuetify 主题名是 "
            "plain / glass（明暗靠改主题对象的 dark 布尔值），"
            "类名永远是 .v-theme--plain，`.v-theme--dark` 从不出现，"
            "这些规则在真机上是死代码：\n  "
            + "\n  ".join(offenders)
            + "\n应改为组件自己挂 `.mb-dark` 类 + `.mb-root.mb-dark` 选择器"
        )

    def test_dark_entry_only_mb_dark(self):
        """
        `--mb-bg` 只有两个来源：亮色基线 `.mb-root`、暗色 `.mb-root.mb-dark`。

        精确到「只有这两条、暗色的那条只能是 `.mb-root.mb-dark`」。

        「唯一」很重要：如果同时留一条 `.v-theme--plain .mb-root { --mb-bg }`
        之类的暗色分支，将来宿主改主题名就会二次失效，而且失效同样是静默的。
        但如果这里只写「不许出现 `.mb-dark` 以外的暗色入口」又太松——
        亮色基线本来就该在 `.mb-root` 上，不能一起禁掉。
        所以判据是「覆盖 --mb-bg 的选择器集合必须恰好等于这两条」。
        """
        css = (FRONTEND / "src" / "styles" / "tokens.css").read_text(encoding="utf-8")

        # 解析选择器前必须先剥注释。
        # 不剥的话 `[^{}]+` 会把选择器上方的说明文字一起吞进来，而注释里正
        # 写着 `.mb-root.mb-dark`——于是任何错误选择器都能靠注释「证明」自己
        # 是对的。这一点实测过：塞 `.v-theme--dark .mb-root { --mb-bg: ... }`
        # 进去，不剥注释时这条测试照样绿。
        code = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)

        # 所有定义 --mb-bg 的选择器 = 主题变量的全部入口
        entries = [
            " ".join(sel.split())
            for sel in re.findall(r"([^{};]+)\{[^{}]*--mb-bg\s*:", code)
        ]
        assert entries, "没找到定义 --mb-bg 的规则，tokens.css 结构可能变了"

        dark_entries = [s for s in entries if ".mb-dark" in s]
        assert dark_entries == [".mb-root.mb-dark"], (
            f"暗色入口应恰好只有一条 `.mb-root.mb-dark`，实际是 {dark_entries}"
        )

        # 亮色基线必须存在且不带任何主题类条件
        light_entries = [s for s in entries if ".mb-dark" not in s]
        assert light_entries == [".mb-root"], (
            f"亮色变量的唯一入口应是 `.mb-root`，实际是 {light_entries}；"
            "多出来的入口会让明暗切换出现来源不明的第三条路径"
        )

    def test_no_dark_theme_class_in_build_output(self):
        """
        产物里也不许出现 `v-theme--dark`。

        源码干净但产物脏，说明某处（比如 node_modules 里带进来的样式）
        又把主题类写进去了。产物才是宿主真正加载的东西。
        """
        dirty = []
        for path in sorted(DIST_ASSETS.glob("*.css")) + sorted(DIST_ASSETS.glob("*.js")):
            if "v-theme--dark" in path.read_text(encoding="utf-8", errors="ignore"):
                dirty.append(path.name)
        assert not dirty, (
            f"产物里出现了 v-theme--dark：{dirty}；"
            "宿主没有这个类，这些规则不会生效"
        )

    def test_components_derive_dark_from_theme_object(self):
        """
        三个组件都必须从 `useTheme()` 读 dark 布尔值，不能靠类名判断。

        判据必须是 `global.current.value.dark`——它与主题叫什么无关。
        写 `global.name === 'dark'` 同样会失效，因为宿主主题名是 plain/glass。
        """
        for name in ("Page", "Config", "Dashboard"):
            code = (FRONTEND / "src" / "components" / f"{name}.vue").read_text(encoding="utf-8")
            assert "useTheme" in code, f"{name}.vue 没有 import useTheme，无法得知明暗"
            assert "current" in code and ".dark" in code, (
                f"{name}.vue 没有读主题对象的 dark 字段；"
                "不能用主题名判断（宿主名字是 plain/glass）"
            )
            assert "mb-dark" in code, f"{name}.vue 没有在根节点挂 mb-dark 类"
            # 主题名判据是错的，明确禁止
            assert not re.search(r"global\s*\.\s*name\s*===?\s*['\"]dark", code), (
                f"{name}.vue 用主题名判断明暗。宿主主题名是 plain / glass，"
                "永远不会等于 'dark'，这个判断恒为 false"
            )
