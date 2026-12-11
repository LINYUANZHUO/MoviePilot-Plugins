"""
PT 规则助手（PTRuleKeeper）。

整理 PT 站点规则、判断保号风险、到期提醒。

## 这个插件做什么、不做什么

**做**：
- 维护一份带来源与可信度的站点规则档案（H&R、保种、签到、登录保号、刷流盒子限制）
- 把规则与 MoviePilot 已有的站点、账号数据对照，指出风险
- 到期提醒：登录将超期、分享率偏低、有 H&R 却没在做种、凭据失效
- 通过 MoviePilot 的通知渠道（微信/企业微信/飞书/Telegram/邮件等）推送

**不做**：
- 不访问任何 PT 站点页面（不抓规则、不抓种子、不模拟登录）
- 不签到、不刷流、不下种
- 不维护自己的 HTTP 会话或 Cookie

不碰站点页面是本插件最重要的设计决定。PT 站点对自动化访问普遍敏感，
而本插件的目的是**降低**封号风险——它不能自己成为风险源。另外页面解析一旦失效
（站点改版、Cloudflare），得到的是错误数据而不是空数据，比不采集更危险。

## 数据可信度是核心，不是附属功能

规则数据有三个来路：内置预置、用户手动录入、他人分享的导入包。三者可信度不同。
把"预置里抄来的数字"和"用户对着规则页核对过的数字"混在一起展示，会让用户
做出错误决策。所以每条规则都带 ``source``/``confidence``，页面上必须显示出来，
未核对的规则会持续提醒。

## 与其他插件的关系

MoviePilot 生态里已有几个功能相邻的插件，本插件刻意避开重叠：

- ``AutoSignIn`` 负责签到 → 本插件只提示"该站有签到、你还没配"，不代签
- ``BrushFlow`` 负责刷流 → 本插件只记录站点是否允许刷流与盒子限制
- ``HRBlocker`` 负责屏蔽 H&R 种子 → 本插件只提示"有 H&R 但你没在做种"
- ``SeedStats`` 负责保种统计 → 本插件读它的结论，不重复统计
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple, TypeVar

from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase

from .agent import PLUGIN_AGENT_TOOLS
from .alerts import evaluate
from .collector import collect
from .models import Report, SiteRule, SiteView
# 页面构建只剩仪表盘还在用：详情页与设置页已改由 Vue 联邦组件渲染，
# build_form / build_page 不再被调用（函数仍留在 page.py 里，删掉会连带
# 让 _PAGE_CSS 等大段样式失去引用，等 Vue 版本稳定后再一起清理）。
from .page import DEFAULT_CONFIG, build_dashboard, build_form, build_page
from .payload import report_payload
from .render import build_title, render_alerts, render_digest, render_reply_card
from .ruleset import build_ruleset, merge_imported_rule, ruleset_stats
from .storage import RuleStore, export_bundle, import_bundle

# 定时服务 ID
SERVICE_CHECK = "check"
SERVICE_DIGEST = "digest"

# 操作按钮的响应至少停留多久（秒）。
#
# 宿主的进度弹窗存活时间**等于请求耗时**：``PageRender.vue`` 里
# ``openProgressDialog()`` → ``await api.post()`` → ``finally closeProgressDialog()``，
# 而弹窗里的文字写死是「正在处理...」、``VProgressLinear`` 也没有可注入的百分比。
# 也就是说「让用户看到确实在跑」唯一的手段是**别让请求太快返回**。
#
# 本插件的三个按钮都不访问站点页面（不抓规则、不爬种子），``_refresh()`` 只是
# 读一次 MP 站点表 + 内存里的规则字典再算一遍，本地实测几十毫秒就结束。
# 于是弹窗一闪而过：用户只看到界面抖了一下，既不像「在跑」也不像「跑完了」，
# 还会怀疑按钮是不是坏了——这是 0.0.20 及之前最直接的体验问题。
#
# 数值取 1.2 秒：比「眨一下眼」长，能确认弹窗真的出现过；又短到不觉得在等。
# 不用 mediabutler 的 5 秒——那边等的是真的巡检（读订阅、下载、整理历史），
# 这边只是从内存里读几十条规则，硬等 5 秒反而显得卡。
#
# 写成模块级**变量**而不是常量，是为了让测试能 monkeypatch 成 0
# （见 ``_run_with_floor`` 的注释：绑定成默认参数就连 monkeypatch 都改不动，
# 全套测试要白等十几秒）。
_ACTION_FLOOR_SECONDS = 1.2

# 轮询间隔（秒）。与上面的下限配合使用：先跑完动作，再补足到下限。
_ACTION_TICK_SECONDS = 0.05

# ``_run_with_floor`` 的返回类型变量
T = TypeVar("T")


# ---------------------------------------------------------------------- API 响应格式


def _ok(message: str = "", data: Any = None) -> Dict[str, Any]:
    """
    构造宿主统一响应信封。

    前端 ``PageRender.vue`` 里的按钮走的是 ``@/api`` 的 ``api.post``——那个客户端
    会先做 ``isApiResponse()`` 校验：**键必须恰好是 success / message / data 三个**，
    少一个或多一个都会被判成 ``invalid-envelope``，界面上就是
    「服务器返回了无效响应」，哪怕 HTTP 200 且 JSON 合法。

    所以这里不能用 ``{success: True, summary: ...}`` 这种自定义结构，
    业务数据一律塞进 ``data``。
    """
    return {"success": True, "message": message, "data": data}


def _fail(message: str = "", data: Any = None) -> Dict[str, Any]:
    """构造失败响应信封。"""
    return {"success": False, "message": message, "data": data}


def _run_with_floor(action: Callable[[], T], floor: Optional[float] = None) -> T:
    """
    执行动作，并保证从开始到返回至少过了 ``floor`` 秒。

    ## 为什么需要这个

    宿主进度弹窗的存活时间就是请求耗时（见 ``_MIN_ACTION_SECONDS`` 的注释）。
    本插件最慢的动作也就几十毫秒，弹窗一闪而过，用户既看不到「在跑」，
    也来不及看到结果——所以给每个操作按钮垫一个下限。

    ## 为什么不是 ``time.sleep(floor)``

    那样会在动作本身已经跑够时长时**再**多等一个 floor。正确做法是：
    先跑动作，再看还剩多少时间要补。动作慢的时候补 0。

    ## 为什么不用 ``join(timeout=floor)`` 那套

    mediabutler 那边要后台线程是因为巡检含 AI 调用（可能几十秒），不能阻塞请求。
    这里三者都是同步的本地计算，直接阻塞即可；``time.sleep`` 放在同步回调里是安全的
    （FastAPI 把同步端点丢线程池跑）。**但如果哪天有人把 ``api_check`` 改成
    ``async def``，这里的 sleep 会卡死整个事件循环**——所以测试要钉住「同步」这件事。

    ## 测试里怎么关

    ``floor=None`` 时读模块级 ``_ACTION_FLOOR_SECONDS``，测试用 monkeypatch 把它
    置 0。若直接读默认参数（在函数定义时就绑定），monkeypatch 改不动它——
    于是整个测试套件每条端点用例都白等 1.2 秒，总时长从 1 秒涨到 15 秒。
    这不是「慢一点无所谓」：慢到一定程度，人就懒得跑全量了。

    :param action: 要执行的动作
    :param floor: 最短停留秒数；None 表示读模块级配置
    :return: action 的返回值
    """
    limit = _ACTION_FLOOR_SECONDS if floor is None else floor
    started = time.monotonic()
    result = action()
    if limit <= 0:
        return result
    remaining = limit - (time.monotonic() - started)
    if remaining > 0:
        # 分片 sleep：整段 sleep 期间无法响应取消信号，分片让长下限也保持可中断
        while remaining > 0:
            time.sleep(min(_ACTION_TICK_SECONDS, remaining))
            remaining = limit - (time.monotonic() - started)
    return result

# 通知去重状态里保留多少天。太短会导致重复提醒，太长会让状态文件膨胀。
DEDUPE_KEEP_DAYS = 30

# 级别排序，用于判断「这次比上次更严重」。
#
# 为什么需要它：同一档位的 dedupe_key 不带级别（如 hr:a.org），warning 涨成
# critical 时 key 不变。只看 key 的话这是「重复」，但它是**变化**——把最该
# 预警的那次压下去，等于让用户错过唯一真正重要的提醒。
SEVERITY_ORDER = {"critical": 3, "warning": 2, "info": 1}


def _entry_time(value: Any) -> Optional[datetime]:
    """
    从状态条目里取出时间，兼容两种格式。

    - 新格式：``{"at": "2026-12-10 09:00:00", "level": "warning"}``
    - 旧格式：裸字符串 ``"2026-12-10 09:00:00"``（升级用户盘上就是这个）

    旧格式必须能读：已安装用户的状态文件是旧版写的，读不出来会被当成「无记录」
    而对全部风险重新通知一遍——那是升级当天最刺眼的回归。

    :param value: 状态里的一条记录
    :return: 解析成功的时间；无法解析返回 ``None``
    """
    if isinstance(value, dict):
        raw = value.get("at")
    else:
        raw = value
    if not raw:
        return None
    try:
        return datetime.strptime(str(raw)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _entry_level(value: Any) -> Optional[str]:
    """
    从状态条目里取出级别；旧格式只有时间字符串，返回 ``None``。

    ``None`` 的语义是「不知道上次是什么级别」。调用方据此决定要不要提醒：
    未知时宁可多提醒一次，因为漏报的代价比重复一条消息大得多。

    :param value: 状态里的一条记录
    :return: 级别字符串或 ``None``
    """
    if isinstance(value, dict):
        level = value.get("level")
        return str(level) if level else None
    return None

# 规则库摘要的发送冷却（秒）。
#
# 这个数字不是随手取的。真实事故里同一份摘要在 8 秒内发了 4 次，触发源有三个
# 且互不知情：页面按钮被连点、定时任务恰好到点、插件重载时重新注册 service。
# 90 秒足以盖住这类"同一瞬间的多余调用"，又远小于任何有意义的摘要周期
# （配置里最小口径是每小时一次），不会误伤正常使用。
DIGEST_COOLDOWN_SECONDS = 90


# ---------------------------------------------------------------------- 智能助手取数


_PROVIDER: Optional[Any] = None


def set_rule_provider(provider: Optional[Any]) -> None:
    """
    注入规则库提供器，供 ``agent.py`` 的工具取数。

    为什么不直接把插件实例传给工具：宿主的 ``MoviePilotTool.__init__`` 只接受
    ``session_id``/``user_id``，插件实例无法注入。所以用模块级提供器，
    插件在 ``init_plugin`` 时把自己注册进来。

    :param provider: 无参可调用对象，返回 ``(views, risks)``；None 表示注销
    """
    global _PROVIDER
    _PROVIDER = provider


def get_rule_provider() -> Optional[Any]:
    """取规则库提供器。未注册时返回 None。"""
    return _PROVIDER


# ---------------------------------------------------------------------- 插件主体


class PTRuleKeeper(_PluginBase):
    """PT 规则助手。"""

    # 插件市场展示信息
    plugin_name = "PT规则助手"
    plugin_desc = "整理 PT 站点规则（H&R、保种、签到、登录保号），提醒保号风险，不访问站点页面"
    plugin_icon = "https://raw.githubusercontent.com/linyz1130/MoviePilot-Plugins/main/icons/PTRuleKeeper.png"
    plugin_version = "0.0.27"
    plugin_author = "linyz1130"
    author_url = "https://github.com/linyz1130/MoviePilot-Plugins"
    plugin_config_prefix = "ptrulekeeper_"
    plugin_order = 30
    auth_level = 1

    def __init__(self) -> None:
        """初始化运行时状态。"""
        super().__init__()
        self._enabled: bool = False
        self._config: Dict[str, Any] = dict(DEFAULT_CONFIG)
        self._report: Optional[Report] = None
        self._views: List[SiteView] = []
        self._errors: List[str] = []
        self._rules_store: Optional[RuleStore] = None
        # 最近一次粘贴导入的结果，显示在详情页顶部。None 表示这次没有导入动作。
        #
        # 成功与失败分开存，因为它们的生命周期不同：
        # - 成功是「做完了」——一次性回执，渲染一次就该消失。否则用户点个
        #   刷新、切个标签页回来，那句「已导入 2 条」还在，会被当成当前状态。
        # - 失败是「还没做完」——用户可能去查格式了，回来还得看到错在哪。
        self._pasted_notice: Optional[str] = None
        self._pasted_failure: Optional[str] = None

    # ------------------------------------------------------------------ 生命周期

    def init_plugin(self, config: Optional[Dict[str, Any]] = None) -> None:
        """
        生效配置。

        只改内存状态，不写库——写库由 ``update_config`` 负责，两者职责分开，
        否则每次插件加载都会触发一次写操作。

        :param config: 新的配置；为空时沿用当前配置
        """
        if config:
            self._config = {**DEFAULT_CONFIG, **config}
        self._enabled = bool(self._config.get("enabled"))

        # 建立存储句柄。用宿主提供的 get_data/save_data，数据以 JSON 落盘。
        self._rules_store = RuleStore(
            getter=lambda key: self.get_data(key),
            setter=lambda key, value: self.save_data(key, value),
        )

        # 配置页粘进来的规则包。必须早于 _refresh：导入的规则要参与本次检查，
        # 否则用户保存完看到的还是旧数据。
        self._consume_pasted_rules()

        # 注册给智能助手工具
        set_rule_provider(self._agent_snapshot)

        # 启动时先算一次，让页面一打开就有内容
        try:
            self._refresh()
        except Exception as err:  # noqa: BLE001 - 初始化失败不能让插件加载失败
            logger.error(f"PT 规则助手：初始化检查失败：{type(err).__name__}: {err}")
            self._errors = [f"初始化检查失败：{err}"]

        logger.info(
            f"PT 规则助手：{'已启用' if self._enabled else '已停用'}，"
            f"规则库 {len(self._views)} 个站点"
        )

    def stop_service(self) -> None:
        """停止插件。定时任务由宿主按 service 注册管理，这里只注销提供器。"""
        set_rule_provider(None)

    # ------------------------------------------------------------------ 状态与页面

    def get_state(self) -> bool:
        """返回插件是否启用。"""
        return self._enabled

    @staticmethod
    def get_render_mode() -> Tuple[str, Optional[str]]:
        """
        声明使用 Vue 联邦组件渲染。返回 ``("vue", "dist/assets")``。

        ## 第二个返回值为什么是 ``dist/assets``

        它是**产物目录**，宿主拿它拼 ``remoteEntry.js`` 的完整路径。两处实现
        都指向同一位置（0.0.27 核对过）：

        - ``runtime/extensions/plugin/paths.py``：``dist_dir / "remoteEntry.js"``
        - ``runtime/extensions/plugin/manager.py``：
          ``posixpath.join("plugin", "file", id, dist_path, "remoteEntry.js")``

        而前端 ``vite.config.js`` 里写的是 ``filename: 'assets/remoteEntry.js'``
        ——``@module-federation/vite`` 的 filename 基准是 **dist 根**，所以
        产物落在 ``dist/assets/remoteEntry.js``。三处必须同时吻合；有一处
        不一致就是 404 白屏，而宿主只打一行 ``console.error``。

        ## ``@staticmethod`` 不能省

        宿主是拿**实例**调的（``plugin_instance.get_render_mode()``，上面那两个
        文件与 ``app/api/endpoints/plugin.py`` 的 ``plugin_form`` / ``plugin_page``
        都是）。不写 staticmethod 时签名里又没有 self，实例调用会被塞进一个
        隐式的 self，直接

            TypeError: get_render_mode() takes 0 positional arguments
                       but 1 was given

        而这个调用在宿主两个端点的 ``try`` 块**外面**，于是表现为：/page
        返回 500、前端提示「插件数据加载失败」、日志里**一条 ERROR 都没有**。
        0.0.7 正是这么漏的。

        ## 为什么是插件级开关，而不是页面级

        一旦返回 vue，**配置页与详情页都改走联邦**（``PluginConfigDialog.vue``
        与 ``PluginDataDialog.vue`` 各自 ``loadRemoteComponent(id, 'Config'|'Page')``），
        没有「只迁一个页面」这个选项。所以 ``exposes`` 里两个都必须有，
        少哪个哪个空白。

        ## 为什么值得付这份代价

        JSON 模式**没有响应式**：``PageRender.vue`` 每次把整棵 JSON 树静态
        渲染一遍，点 tab 只改 ``modelValue``，内容区不跟着变。真 tabs 因此
        只能上 Vue。0.0.7 做过一版又回退（提交 13fc50b），理由是「信息量差不多，
        却要多维护三套机制」；这次要 tabs，理由成立，但那三个坑仍然要避：
        自造主题导致的低对比度、空态宽度塌陷、弹窗暗色失效——新组件用
        宿主主题变量、根节点 ``width:100%``、postcss 只删 Vuetify 自己的规则。
        """
        return "vue", "dist/assets"

    def _current_config(self) -> Dict[str, Any]:
        """
        返回当前配置模型，作为设置表单回填的 ``model``。

        必须是**已保存的真实配置**而不是 DEFAULT_CONFIG：否则用户一打开
        设置页看到的是默认值，一保存就把自己的配置覆盖了。
        """
        return dict(self._config)

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        """
        返回设置表单与默认配置。

        第二个返回值是宿主的 ``model``：表单里 ``props.model`` 写的键名
        最终绑定到这份 dict 上。必须覆盖 ``DEFAULT_CONFIG`` 的全部键，
        否则没被 model 覆盖的项在保存时会被回退成 ``None``。

        宿主渲染 ``build_form()`` 生成的 JSON 表单，
        **不需要任何前端构建产物**。
        """
        return build_form(), self._current_config()

    # ------------------------------------------------------------------ 粘贴导入

    def _consume_pasted_rules(self) -> None:
        """
        处理配置页粘贴进来的规则包（「保存即导入」）。

        ## 为什么挂在 init_plugin 上

        配置页的 ``onxxx`` 只接受 JS 函数字符串，也拿不到 API 客户端
        （见 ``FormRender.vue`` / ``PluginConfigDialog.vue``），
        所以配置页发不出请求，唯一的触发路径是底部「保存」：
        ``api.put`` → 宿主 ``PluginConfigCommand.update()`` → ``initialize``
        → 本方法。

        ## 为什么成功后必须清空

        ``init_plugin`` 每次插件加载都会跑。不清空的话：
        改个 cron 保存一次 → 重导一次；重启 MoviePilot → 再导一次。
        导入是整库覆盖写，重复执行会把用户导入后手工改过的条目打回原样。

        ## 为什么失败时不能清空

        清空是为了防重复；导入根本没成功时清空，等于让用户重打一遍。
        所以只有在**确实写进了规则**之后才清空配置字段。
        """
        raw = (self._config or {}).get("import_rules")
        if not isinstance(raw, str) or not raw.strip():
            return

        if self._rules_store is None:
            return

        try:
            incoming, problems = import_bundle(raw)
        except Exception as err:  # noqa: BLE001 - 粘贴内容千奇百怪，不能让加载失败
            logger.error(f"PT 规则助手：解析粘贴的规则包失败：{type(err).__name__}: {err}")
            self._pasted_failure = f"粘贴的规则包解析失败：{err}"
            return

        if not incoming:
            # 没解析出任何规则：保留内容让用户改，并把原因留在页面上
            reason = problems[0] if problems else "没有可用的规则"
            self._pasted_failure = f"粘贴的规则包没有导入：{reason}"
            logger.warning(f"PT 规则助手：粘贴导入失败：{reason}")
            return

        existing, warnings = self._user_rules()
        added = updated = 0
        notes: List[str] = []
        for domain, rule in incoming.items():
            if domain in existing:
                updated += 1
            else:
                added += 1
            # **逐字段合并，不是整条替换。** 详见
            # ``ruleset.merge_imported_rule`` 的文档：整条替换会让一个
            # 只写了一个字段的分享片段抹掉用户已核对的其余字段。
            merged, conflicts = merge_imported_rule(existing.get(domain), rule)
            existing[domain] = merged
            notes.extend(conflicts)

        try:
            self._rules_store.save_rules(existing)
        except Exception as err:  # noqa: BLE001
            logger.error(f"PT 规则助手：保存粘贴导入的规则失败：{err}")
            self._pasted_failure = f"粘贴导入保存失败：{err}"
            return

        self._pasted_notice = (
            f"已导入 {added} 条新规则"
            + (f"、更新 {updated} 条" if updated else "")
            + "。导入只补写它明确提供的字段，你原有的其他字段保留；"
            "导入的规则标为「未核对」，请对照站点原文确认。"
        )
        logger.info(
            f"PT 规则助手：粘贴导入成功，新增 {added}，更新 {updated}，"
            f"冲突说明 {len(notes)} 条"
        )

        # 内容已消费，清空并写回，避免下次加载重复导入
        self._config["import_rules"] = ""
        try:
            if self.update_config(dict(self._config)) is False:
                logger.warning("PT 规则助手：清空粘贴内容写回配置失败，下次加载可能重复导入")
        except Exception as err:  # noqa: BLE001
            logger.warning(f"PT 规则助手：清空粘贴内容写回配置异常：{err}")

    def _take_success_notice(self) -> Optional[str]:
        """
        取出要显示的一次性提示，并清掉成功回执。

        ## 为什么成功回执只出现一次

        ``get_page()`` / ``api_report()`` 都不是「用户打开了页面」这一个事件——
        宿主每次 ``GET /page`` 都调前者，而后者被 Vue 详情页的每次 mount 调用。
        用户点刷新、切换标签页、宿主自己的轮询都会触发。若把「已导入 2 条」一直
        挂在实例上，它会留在首屏直到重启 MoviePilot，一周后看到还以为刚导的。

        它是动作回执，不是状态。**失败提示相反**：那是「这件事还没做完」，
        用户可能在别的窗口查格式，回来还得看到错在哪，所以不清。

        清空放在读取的同时（take 而不是 get），避免调用方多写一行就忘了清——
        这类「读一次就该消失」的状态，最容易被后来的人在别处又加一次读取。

        ## Vue 模式下必须由 ``api_report`` 来 take

        宿主在 Vue 模式下**仍然会调一次** ``get_page()``（拿 ``render_mode``），
        但返回的页面树被**直接丢弃**（``PluginDataDialog.loadPluginUIData``
        只在 ``render_mode === 'vuetify'`` 时把 ``result.page`` 装进列表）。
        所以 Vue 模式下 ``get_page()`` 若也 take，回执就被一个没人看的
        返回值吞掉了——用户导入完回到详情页，什么都看不到，而后端日志
        一切正常。**这就是「读了但没进模型」的同类：取了但没人看见。**

        因此 ``get_page()`` 在 Vue 模式下走 ``_peek_notice()``（不消费），
        真正 take 的地方是 ``api_report()``——那才是 Vue 详情页的数据来源。
        """
        notice = self._pasted_notice
        self._pasted_notice = None
        return notice or self._pasted_failure

    def _peek_notice(self) -> Optional[str]:
        """
        不消费地读一次回执。供 Vue 模式下的 ``get_page()`` 使用。

        与 :meth:`_take_success_notice` 是两个名字而不是一个带参数的函数：
        「读一次就清」与「只是看一眼」语义相反，用参数的默认值来区分
        （``take=False``）会让调用点读起来像同一件事，而这正是本项目
        反复踩过的形态——**一个判据被两种语义共用时方向往往相反**。
        """
        return self._pasted_notice or self._pasted_failure

    def _is_vue_mode(self) -> bool:
        """
        当前是否 Vue 联邦渲染。

        单独成方法而不是在调用处直接比字符串：这个判断出现在
        ``get_page()`` 与 ``api_report()`` 两处，写两次字符串比较，
        将来改模式时必漏一处——而漏掉的那处正是「回执被吞」的位置。
        """
        mode, _ = self.get_render_mode()
        return mode == "vue"

    def get_page(self) -> List[dict]:
        """
        返回详情页 JSON。

        ## Vue 模式下这个返回值会被丢弃

        宿主 ``PluginDataDialog.loadPluginUIData()`` 只有在
        ``render_mode === 'vuetify'`` 时才把 ``result.page`` 装进列表；
        vue 模式下它只取 ``render_mode`` 字段，页面树**不渲染**。
        所以本插件走 Vue 后，这个方法只作为「宿主有个标准接口」的兼容存在。

        ## 因此这里不能 take 回执

        ``_take_success_notice()`` 是读一次就清的语义。vue 模式下如果在这里
        take，回执就被一个没人看的返回值吞掉了——用户导入完回详情页什么
        都看不到，后端日志一切正常。所以按模式分流：vue 下只 peek，
        由 ``api_report()``（Vue 详情页真正的数据来源）来 take。

        ## 内容必须仍然完整构建

        即使会被丢弃也要真算，不能 vue 模式下直接返回空列表：
        ①宿主可能在未来版本里拿它做降级渲染；②这个方法是 JSON 模式的
        完整实现，回退渲染模式时它必须还在。返回空列表会让回退时
        直接白屏，而那时没人会记得「原来是为了省一次计算」。
        """
        try:
            notice = (
                self._peek_notice() if self._is_vue_mode()
                else self._take_success_notice()
            )
            return build_page(
                self._report,
                self._current_stats(),
                self._views,
                plugin_id=self.__class__.__name__,
                errors=self._errors,
                notice=notice,
            )
        except Exception as err:  # noqa: BLE001 - 页面渲染异常也要给出可读页面
            logger.error(f"PT 规则助手：渲染页面失败：{type(err).__name__}: {err}")
            return [{
                "component": "VAlert",
                "props": {"type": "error", "variant": "tonal",
                          "text": f"页面渲染失败：{err}。请检查配置后重试。"},
            }]

    def get_dashboard_meta(self) -> List[Dict[str, str]]:
        """声明一个仪表盘卡片。"""
        return [{"key": "main", "name": "PT 规则助手"}]

    def get_dashboard(
        self, key: str, **kwargs: Any
    ) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], List[dict]]]:
        """返回仪表盘内容。"""
        return (
            {"cols": 12, "md": 6},
            {"refresh": 0, "border": True, "title": "PT 保号风险", "subtitle": "登录、分享率、H&R"},
            build_dashboard(self._report, self._current_stats()),
        )

    def get_agent_tools(self) -> List[type]:
        """插件启用时向智能助手提供只读查询工具。"""
        if not self._enabled:
            return []
        return list(PLUGIN_AGENT_TOOLS)

    def get_service(self) -> List[Dict[str, Any]]:
        """
        注册定时任务。

        两个独立任务：检查（默认每天）与摘要（默认每周）。分开是因为它们的
        合理频率不同——风险要每天看，规则库数据质量的提醒每周一次就够。
        """
        if not self._enabled:
            return []

        services: List[Dict[str, Any]] = []
        check_trigger = self._make_trigger(self._config.get("cron"), "检查")
        if check_trigger is not None:
            services.append({
                "id": f"{self.__class__.__name__}.{SERVICE_CHECK}",
                "name": "PT 规则提醒",
                "trigger": check_trigger,
                "func": self.check_and_notify,
                "kwargs": {},
            })

        if self._config.get("notify_digest"):
            digest_trigger = self._make_trigger(self._config.get("digest_cron"), "摘要")
            if digest_trigger is not None:
                services.append({
                    "id": f"{self.__class__.__name__}.{SERVICE_DIGEST}",
                    "name": "PT 规则库摘要",
                    "trigger": digest_trigger,
                    "func": self.send_digest,
                    "kwargs": {},
                })
        return services

    @staticmethod
    def _make_trigger(expression: Any, label: str) -> Optional[Any]:
        """
        把 cron 表达式转成触发器。

        表达式非法时返回 None 并记日志，不抛异常——一个写错的 cron 不应该
        让整个插件加载失败，用户还有页面可以用。

        :param expression: cron 表达式
        :param label: 用途，仅用于日志
        """
        text = str(expression or "").strip()
        if not text:
            logger.warning(f"PT 规则助手：{label}周期未配置，跳过该定时任务")
            return None
        try:
            from apscheduler.triggers.cron import CronTrigger

            return CronTrigger.from_crontab(text)
        except Exception as err:  # noqa: BLE001
            logger.error(f"PT 规则助手：{label}周期表达式无效（{text}）：{err}")
            return None

    # ------------------------------------------------------------------ API

    def get_api(self) -> List[Dict[str, Any]]:
        """声明插件 API。"""
        return [
            {
                "path": "/check",
                "endpoint": self.api_check,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即检查并返回结果摘要",
            },
            {
                "path": "/digest",
                "endpoint": self.api_digest,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "发送规则库摘要到通知渠道",
            },
            {
                "path": "/export",
                "endpoint": self.api_export,
                "methods": ["POST", "GET"],
                "auth": "bear",
                "summary": "导出用户录入的规则库",
            },
            {
                "path": "/import",
                "endpoint": self.api_import,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "导入规则包",
            },
            {
                "path": "/report",
                "endpoint": self.api_report,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询最近一次检查结果",
                "description": "结构化只读数据，供外部脚本或智能助手使用；页面本身不依赖它。",
            },
        ]

    def api_check(self) -> Dict[str, Any]:
        """
        立即检查并返回摘要文本。

        **必须是同步 def**：``time.sleep`` 在这里是安全的，因为 FastAPI 把同步端点
        丢进线程池；改成 ``async def`` 会让等待卡死整个事件循环。

        逻辑写成内部闭包而不是单独的 ``_check_inner`` 方法：现有单测用
        ``PTRuleKeeper.api_check(替身对象)`` 的非绑定方式调用，替身是
        ``SimpleNamespace``，只实现 ``_refresh`` 这些它真正需要的属性。多拆一个
        方法出来，会让「返回值形状」这类测试无谓地依赖替身的完整度。
        """
        def _do() -> Dict[str, Any]:
            try:
                report = self._refresh()
            except Exception as err:  # noqa: BLE001
                logger.error(f"PT 规则助手：检查失败：{type(err).__name__}: {err}")
                return _fail(f"检查失败：{err}")

            critical = report.critical_count()
            warning = report.warning_count()
            if critical:
                message = f"检查完成：{critical} 项需要立即处理"
            elif warning:
                message = f"检查完成：{warning} 项需要留意"
            else:
                message = "检查完成：没有需要处理的问题"
            return _ok(message, {
                "summary": render_reply_card(report),
                "critical": critical,
                "warning": warning,
                "generated_at": report.generated_at,
            })

        return _run_with_floor(_do)

    def api_digest(self) -> Dict[str, Any]:
        """
        手动发送摘要。

        冷却期内返回的提示必须写清「刚才已经发过、不是配置问题」——否则用户看到
        失败提示会去翻配置，而实际上什么都没坏。

        **冷却分支同样受停留下限约束**：它是最快的一条路径（不发送任何东西，
        只算一个差值），如果没有下限，用户连点两下会看到弹窗一闪、什么提示都没读到。
        失败分支同理——``success: False`` 在界面上是静默的（``commonAction`` 的
        catch 只 ``console.error``），不给足停留时间等于什么都没发生。
        """
        def _do() -> Dict[str, Any]:
            remaining = self._digest_cooldown_remaining()
            if remaining > 0:
                return _ok(
                    f"刚刚已发送过摘要，请 {remaining:.0f} 秒后再试。"
                    "这是防止连点重复推送，不是故障。",
                    {"skipped": True, "cooldown_remaining": round(remaining, 1)},
                )

            sent = self.send_digest()
            if sent:
                return _ok("摘要已发送", {"skipped": False})
            return _fail("摘要未发送：插件未启用或通知未开启")

        return _run_with_floor(_do)

    def api_export(self) -> Dict[str, Any]:
        """
        导出规则库。

        只导出**用户自己的**规则，内置预置不在范围内。空导出不是错误，但必须
        说清「为什么是空的、空了该怎么办」——用户刚在页面上看到「46 条规则
        信息缺失」「1 站未记录登录日期」，紧接着点导出得到「没有可导出的规则」，
        很容易读成"我的数据丢了"。所以两种情形的文案分开写：

        - 有内置预置但没录入：告诉他预置随插件分发、要导出得先录入自己的
        - 连预置都没有（规则库空）：那是真的没数据，指向添加站点
        """
        def _do() -> Dict[str, Any]:
            rules, warnings = self._user_rules()
            if not rules:
                stats = self._current_stats()
                total = stats.get("total", 0)
                builtin = stats.get("by_source", {}).get("builtin", 0) if isinstance(
                    stats.get("by_source"), dict
                ) else 0
                if total or builtin:
                    return _fail(
                        f"没有需要导出的规则：库里这 {total or builtin} 条全是内置预置，"
                        "它们随插件一起分发，导出等于把同一份数据再发一遍。"
                        "等你录入或导入了自己的规则，这里才有内容可导。"
                    )
                return _fail(
                    "规则库还是空的：先在 MoviePilot 里添加站点，"
                    "或导入一份规则包，之后才能导出。"
                )
            text = export_bundle(
                rules,
                {"data_version": self._current_stats().get("data_version", "")},
            )
            return _ok(f"已导出 {len(rules)} 条规则", {
                "count": len(rules),
                "content": text,
                "warnings": warnings,
            })

        return _run_with_floor(_do)

    def api_import(self, content: str = "", overwrite: bool = True) -> Dict[str, Any]:
        """
        导入规则包。

        :param content: JSON 文本
        :param overwrite: 同域名规则是否覆盖
        """
        if not content:
            return _fail("导入内容为空。")

        incoming, problems = import_bundle(content)
        if not incoming:
            return _fail("导入包里没有可用的规则。", {"problems": problems})

        if self._rules_store is None:
            return _fail("插件未初始化，无法保存。")

        existing, warnings = self._user_rules()
        added = updated = skipped = 0
        notes: List[str] = []
        for domain, rule in incoming.items():
            if domain in existing:
                if not overwrite:
                    skipped += 1
                    continue
                updated += 1
            else:
                added += 1
            # 同 ``_consume_pasted_rules``：逐字段合并，避免整条替换抹掉用户已核对的数据
            merged, conflicts = merge_imported_rule(existing.get(domain), rule)
            existing[domain] = merged
            notes.extend(conflicts)

        try:
            self._rules_store.save_rules(existing)
        except Exception as err:  # noqa: BLE001
            logger.error(f"PT 规则助手：保存导入规则失败：{err}")
            return _fail(f"保存失败：{err}")

        # 导入后立刻重算，页面上马上能看到
        self._refresh()
        return _ok(
            (
                f"导入完成：新增 {added}，更新 {updated}"
                + (f"，跳过 {skipped}" if skipped else "")
                + "。只补写导入包明确提供的字段，原有其他字段保留；"
                "导入的规则标为「未核对」，请对照站点原文确认。"
            ),
            {
                "added": added,
                "updated": updated,
                "skipped": skipped,
                "notes": notes,
                "problems": problems + warnings,
            },
        )

    def api_report(self) -> Dict[str, Any]:
        """
        返回最近一次检查的完整结构化结果。

        ## 谁是它的调用方

        三个：外部脚本、智能助手的工具、以及 **Vue 详情页**。
        最后一个是本接口在 Vue 模式下变成主通道的原因——详情页每次 mount
        都 ``GET plugin/PTRuleKeeper/report`` 一次，站点列表、规则明细、
        分组、统计一次给全，不会出现「顶部 6 个站点、表格 5 行」。

        ## 为什么回执必须由这里 take

        宿主在 vue 模式下仍会调一次 ``get_page()`` 去拿 ``render_mode``，
        但丢弃返回的页面树（见 ``get_page`` 的说明）。若由那边 take，
        用户导入成功的提示就永远看不到了。这里才是 Vue 详情页真正读数据
        的地方，所以 take 放在这里。

        （失败提示不 take：那是「还没做完」的状态，用户回来还得看到。）

        ## 「还没检查过」返回失败信封

        让调用方区分「还没检查过」和「检查过但一切正常」——后者是全 0 的
        页面，混起来会让人误以为没问题。
        """
        if self._report is None:
            return _fail("还没有检查过。")
        try:
            data = report_payload(
                self._report,
                self._views,
                self._current_rules(),
            )
            # 一次性回执与采集错误都是「本页要显示的状态」，挂在 data 里
            # 而不是信封的 message 上：message 是给弹出的 toast 用的，
            # 这里要的是页面顶部的一条提示，两者生命周期不同。
            data["notice"] = self._take_success_notice() if self._is_vue_mode() else None
            data["errors"] = list(self._errors)
            data["enabled"] = self._enabled
        except Exception as err:  # noqa: BLE001 - 组装数据失败也要给调用方可读信息
            logger.error(f"PT 规则助手：组装数据失败：{type(err).__name__}: {err}")
            return _fail(f"数据生成失败：{err}")
        return _ok("", data)

    # ------------------------------------------------------------------ 核心流程

    def check_and_notify(self) -> None:
        """
        定时任务：检查并（按配置）发送通知。

        这是插件的主流程。失败只记日志不抛——定时任务抛异常会被宿主记成
        任务失败并可能停用，而一次读取失败不该导致插件整个停摆。
        """
        if not self._enabled:
            return
        try:
            report = self._refresh()
        except Exception as err:  # noqa: BLE001
            logger.error(f"PT 规则助手：定时检查失败：{type(err).__name__}: {err}")
            return

        if not self._config.get("notify"):
            return

        # 只在有关注级别以上问题时通知
        actionable = [r for r in report.risks if r.level.value in ("critical", "warning")]
        if self._config.get("only_when_risky", True) and not actionable:
            logger.info("PT 规则助手：本次检查无需处理的问题，不发送通知")
            return

        # 去重：同样的风险不重复轰炸
        pending = self._undeduped(actionable)
        if not pending:
            logger.info("PT 规则助手：风险项与上次通知相同，跳过重复通知")
            return

        text = render_alerts(report)
        if not text:
            return

        title = build_title(report)
        try:
            self.post_message(mtype=self._message_type(), title=title, text=text)
            logger.info(f"PT 规则助手：已发送提醒，{len(pending)} 项")
            self._remember_notified(pending)
        except Exception as err:  # noqa: BLE001
            logger.error(f"PT 规则助手：发送通知失败：{type(err).__name__}: {err}")

    def send_digest(self) -> bool:
        """
        发送规则库摘要。

        ## 为什么要做冷却

        摘要的触发源有三个，彼此不知情：页面按钮、定时任务、插件重载时重新注册
        service。实测过一次 8 秒内发出 4 份完全相同的摘要（4 个独立 trace ID），
        消息表里也留了 5 条同标题记录。

        这不能用 ``_undeduped`` 解决：那套机制是按 ``dedupe_key`` 逐条比对的，
        摘要不针对具体风险项，没有 key 可比。摘要本身是"整库快照"，重复发送的
        危害也不是刷屏，而是让用户无法判断哪一份是权威的——尤其当两次之间规则
        有改动时，看的人会以为改了两次。

        所以按时间冷却：``DIGEST_COOLDOWN_SECONDS`` 内只允许发一次。
        时间戳落盘而非存内存，否则每次插件重载（记住：重载本身就会再注册一次
        service）都会把冷却清零，正是需要它生效的时候失效。

        :return: 是否成功发送（冷却跳过也算 False，因为确实没发）
        """
        if not self._enabled:
            return False
        if not self._config.get("notify"):
            logger.info("PT 规则助手：通知未开启，跳过摘要")
            return False

        skipped = self._digest_cooldown_remaining()
        if skipped > 0:
            logger.info(
                f"PT 规则助手：刚刚已发送过摘要，{skipped:.0f} 秒内不重复发送，本次跳过"
            )
            return False

        try:
            if self._report is None:
                self._refresh()
            report = self._report
            if report is None:
                return False
            stats = self._current_stats()
            text = render_digest(report, stats)
            title = f"PT 规则助手｜规则库摘要（{stats.get('total', 0)} 条）"
            self.post_message(mtype=self._message_type(), title=title, text=text)
            # 成功路径以前完全没有日志，排障时只能靠宿主日志反推是哪一条消息，
            # 分不清是这次调用发的还是上一次的重复。记一条便于对账。
            logger.info(f"PT 规则助手：已发送规则库摘要《{title}》，正文 {len(text)} 字")
            self._mark_digest_sent()
            return True
        except Exception as err:  # noqa: BLE001
            logger.error(f"PT 规则助手：发送摘要失败：{type(err).__name__}: {err}")
            return False

    def _digest_cooldown_remaining(self) -> float:
        """
        距离上次成功发送摘要还差多少秒。

        返回 0 表示可以发送；读取失败也按"可以发送"处理——宁可多发一次，
        也不能因为状态文件损坏就永久发不出摘要。

        :return: 剩余冷却秒数，非负
        """
        if self._rules_store is None:
            return 0.0
        try:
            meta = self._rules_store.load_meta()
            stamp = str(meta.get("last_digest_at") or "").strip()
            if not stamp:
                return 0.0
            last = datetime.strptime(stamp[:19], "%Y-%m-%d %H:%M:%S")
            elapsed = (datetime.now() - last).total_seconds()
            # 时钟回拨（系统时间被改早）会让 elapsed 变成负数。此时若按公式算，
            # 冷却会一直生效到时间追上，等于把摘要功能锁死。视为"很久以前"。
            if elapsed < 0:
                return 0.0
            return max(0.0, DIGEST_COOLDOWN_SECONDS - elapsed)
        except ValueError:
            # 时间戳格式坏掉：当作没发过，别让一次坏数据卡住功能
            return 0.0
        except Exception as err:  # noqa: BLE001
            logger.debug(f"PT 规则助手：读取摘要冷却状态失败：{err}")
            return 0.0

    def _mark_digest_sent(self) -> None:
        """记下摘要发送时间，供下次冷却判断。"""
        if self._rules_store is None:
            return
        try:
            meta = self._rules_store.load_meta()
            meta["last_digest_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._rules_store.save_meta(meta)
        except Exception as err:  # noqa: BLE001
            # 记不下来只影响冷却，不该让已经成功的发送变成失败
            logger.debug(f"PT 规则助手：记录摘要发送时间失败：{err}")

    def _refresh(self) -> Report:
        """
        重新读规则库、采集 MP 数据、判定风险，并更新内存状态。

        :return: 新的报告
        """
        rules = self._current_rules()
        views, errors = collect(
            rules,
            include_mp_only=bool(self._config.get("include_mp_only", True)),
        )
        self._views = views
        self._errors = errors

        last_logins, hr_hours = self._load_site_extras()

        report = evaluate(
            views,
            last_manual_logins=last_logins,
            hr_seed_hours=hr_hours,
        )
        self._report = report

        # 记录检查时间
        if self._rules_store is not None:
            try:
                meta = self._rules_store.load_meta()
                meta["last_check_at"] = report.generated_at
                self._rules_store.save_meta(meta)
            except Exception as err:  # noqa: BLE001 - 元信息写失败不影响检查结果
                logger.debug(f"PT 规则助手：保存检查时间失败：{err}")
        return report

    def _current_rules(self) -> Dict[str, SiteRule]:
        """组装当前完整规则库（内置预置 + 用户录入）。"""
        user_rules, warnings = self._user_rules()
        for warning in warnings:
            logger.warning(f"PT 规则助手：{warning}")
        return build_ruleset(
            user_rules,
            include_builtin=True,
            include_imported=bool(self._config.get("include_imported", True)),
            stale_months=self._as_int(self._config.get("stale_months"), 12, 1),
        )

    def _user_rules(self) -> Tuple[Dict[str, SiteRule], List[str]]:
        """读用户录入的规则。存储不可用时返回空库。"""
        if self._rules_store is None:
            return {}, ["存储未初始化"]
        return self._rules_store.load_rules()

    def _current_stats(self) -> Dict[str, Any]:
        """当前规则库统计。读失败时返回空统计而不是抛异常。"""
        try:
            return ruleset_stats(self._current_rules())
        except Exception as err:  # noqa: BLE001
            logger.debug(f"PT 规则助手：统计规则库失败：{err}")
            return {}

    def _agent_snapshot(self) -> Tuple[List[SiteView], List[Any]]:
        """
        供智能助手工具取数。

        工具被调用时可能插件还没检查过，所以这里按需触发一次。
        """
        if self._report is None:
            try:
                self._refresh()
            except Exception as err:  # noqa: BLE001
                logger.debug(f"PT 规则助手：智能助手取数时刷新失败：{err}")
                return self._views, []
        return self._views, (self._report.risks if self._report else [])

    # ------------------------------------------------------------------ 站点附加信息

    def _load_site_extras(self) -> Tuple[Dict[str, str], Dict[str, float]]:
        """
        读取用户在规则里填的「上次手动登录日期」与本地保种配置。

        登录日期存在两条路径：
        1. 用户录入的规则里（``SiteRule`` 没有这个字段，因为它不是站点规则而是我的状态）
        2. 页面上单独填的补充数据

        这里读补充数据。之所以不塞进 ``SiteRule``：那是"站点的规则"，
        登录日期是"我的行为"，混在一起会让规则库导出时带出个人隐私。

        :return: (域名 → 上次登录日期, 域名 → 本地保种小时数)
        """
        logins: Dict[str, str] = {}
        hr_hours: Dict[str, float] = {}
        if self._rules_store is None:
            return logins, hr_hours
        try:
            extras = self._rules_store.load_meta().get("site_extras") or {}
        except Exception:  # noqa: BLE001
            return logins, hr_hours
        if not isinstance(extras, dict):
            return logins, hr_hours

        for domain, item in extras.items():
            if not isinstance(item, dict):
                continue
            key = str(domain).strip().lower()
            login_day = str(item.get("last_manual_login") or "").strip()
            if login_day:
                logins[key] = login_day
            seed_hours = item.get("hr_seed_hours")
            if isinstance(seed_hours, (int, float)):
                hr_hours[key] = float(seed_hours)
        return logins, hr_hours

    def save_site_extra(
        self,
        domain: str,
        last_manual_login: str = "",
        hr_seed_hours: Optional[float] = None,
    ) -> bool:
        """
        保存单个站点的补充信息。

        :param domain: 站点域名
        :param last_manual_login: 上次手动登录日期（YYYY-MM-DD）
        :param hr_seed_hours: 本地保种小时数配置
        :return: 是否保存成功
        """
        key = (domain or "").strip().lower()
        if not key or self._rules_store is None:
            return False
        try:
            meta = self._rules_store.load_meta()
            extras = meta.get("site_extras")
            if not isinstance(extras, dict):
                extras = {}
            item: Dict[str, Any] = {}
            if last_manual_login:
                item["last_manual_login"] = last_manual_login
            if hr_seed_hours is not None:
                item["hr_seed_hours"] = float(hr_seed_hours)
            if item:
                extras[key] = item
            else:
                extras.pop(key, None)
            meta["site_extras"] = extras
            self._rules_store.save_meta(meta)
            return True
        except Exception as err:  # noqa: BLE001
            logger.error(f"PT 规则助手：保存站点补充信息失败：{err}")
            return False

    # ------------------------------------------------------------------ 通知去重

    def _undeduped(self, risks: List[Any]) -> List[Any]:
        """
        滤掉上次已经通知过、且**没有变严重**的风险。

        去重键由 ``alerts`` 生成，包含风险类型、站点和"档位"（如剩余周数）::

            login:{domain}:{remain // 7}      登录剩余周数
            ratio:{domain}:{int(value * 10)}  分享率档位（0.1 一档）
            incomplete:{domain}:{缺字段数}    缺几项关键信息

        所以登录剩 8 天和 1 天是两个不同的键，会各提醒一次——这符合预期：
        快到期时应该再提醒一遍。

        ## 档位不变时还要看级别

        有些键天然不带档位（``hr:{domain}``、``cred:{domain}``、
        ``stale:{domain}``），因为它们的"程度"没法用数字分档。这类问题从
        warning 恶化成 critical 时 key 不变，只看 key 就会当重复压下去，
        而那是唯一该说话的时刻。所以这里额外比一次级别：**更严重就放行**。

        旧格式状态（只有时间戳、没有级别）按「不知道上次级别」处理，同样放行
        ——宁可多提醒一次，也不在升级后的第一轮把已知问题全部静默。

        :param risks: 本轮的所有风险项
        :return: 需要通知的那些
        """
        if self._rules_store is None:
            return list(risks)
        try:
            state = self._rules_store.load_notify_state()
        except Exception:  # noqa: BLE001
            return list(risks)

        seen = state.get("keys") or {}
        if not isinstance(seen, dict):
            seen = {}
        now = datetime.now()
        pending = []
        for risk in risks:
            key = risk.dedupe_key or f"{risk.kind.value}:{risk.site_domain}"
            entry = seen.get(key)
            if entry is None:
                pending.append(risk)
                continue

            moment = _entry_time(entry)
            if moment is None:
                # 时间读不出来，等于没有可用记录
                pending.append(risk)
                continue

            # 超过保留期的旧记录视为新风险
            if (now - moment).days >= DEDUPE_KEEP_DAYS:
                pending.append(risk)
                continue

            # 档位没变，但级别变严重了——这是变化，不是重复
            current_level = str(getattr(risk.level, "value", risk.level))
            previous_level = _entry_level(entry)
            if previous_level is None:
                # 旧格式：不知道上次级别，放行（宁可多提醒一次）
                pending.append(risk)
                continue
            if SEVERITY_ORDER.get(current_level, 0) > SEVERITY_ORDER.get(previous_level, 0):
                pending.append(risk)

        return pending

    def _remember_notified(self, risks: List[Any]) -> None:
        """
        记录已通知的风险键，连级别一起存。

        ## 为什么级别也要存

        同一档位的 ``dedupe_key`` 不带级别（如 ``hr:a.org``），而级别会随情况
        变化。原先只存时间戳，于是「warning 变 critical」与「什么都没变」在状态
        里长得一模一样，都被当成重复压下去——而这正是最该再说一遍的时刻。
        现在存成 ``{"at": 时间, "level": 级别}``，读的时候能比出来。

        ## 关于「问题消失」

        这里**不**清理「本次没出现」的键。原因：一次检查的输入取决于站点列表与
        规则库，某个站这次没被检查到（规则被删、账号临时取不到）与「风险真的
        消失了」在数据上分不出来。误删的代价是下一次重复提醒一次，比漏报轻，
        但也没必要——真正要防的是「复发被静默」，那由 ``_undeduped`` 的级别
        比对解决，不靠删记录。

        所以删除只按保留期做：超过 ``DEDUPE_KEEP_DAYS`` 的键说明很久没再出现，
        可以安全丢掉，避免状态文件无限增长。

        :param risks: 本次**已经成功发出**的风险项
        """
        if self._rules_store is None:
            return
        try:
            state = self._rules_store.load_notify_state()
            keys = state.get("keys")
            if not isinstance(keys, dict):
                keys = {}
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            for risk in risks:
                key = risk.dedupe_key or f"{risk.kind.value}:{risk.site_domain}"
                keys[key] = {
                    "at": stamp,
                    "level": str(getattr(risk.level, "value", risk.level)),
                }

            # 清理过期记录，避免状态文件无限增长
            cutoff = datetime.now().timestamp() - DEDUPE_KEEP_DAYS * 86400
            cleaned: Dict[str, Any] = {}
            for key, value in keys.items():
                moment = _entry_time(value)
                if moment is None:
                    # 格式不认识就当过期丢掉：留着也无法参与比对
                    continue
                if moment.timestamp() >= cutoff:
                    cleaned[key] = value

            self._rules_store.save_notify_state({
                "keys": cleaned,
                "last_notify_at": stamp,
            })
        except Exception as err:  # noqa: BLE001
            logger.debug(f"PT 规则助手：记录通知状态失败：{err}")

    # ------------------------------------------------------------------ 工具方法

    @staticmethod
    def _message_type() -> Any:
        """
        取插件消息类型。

        宿主在 ``app.schemas.types.MessageType`` 里定义，导入失败时返回 None
        让宿主用默认类型——消息类型不影响投递，不值得为它抛异常。
        """
        try:
            from app.schemas.types import MessageType

            return MessageType.Plugin
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _as_int(value: Any, default: int, minimum: int) -> int:
        """
        安全转整数。

        低于 ``minimum`` 的值回落默认，而不是夹取到 minimum——
        ``stale_months=0`` 意味着"所有规则立即过时"，这不是用户想要的，
        多半是输入错误，回落默认比执行一个荒谬配置更合理。
        """
        if value is None or value == "":
            return default
        try:
            number = int(float(value))
        except (TypeError, ValueError):
            return default
        return default if number < minimum else number
