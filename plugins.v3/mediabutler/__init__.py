"""
影库体检（MediaButler）：家庭影音系统的健康巡检与播报。

三件事：

1. **巡检**：定时读取订阅、下载、整理、服务连通性与磁盘余量，按阈值判定异常。
2. **播报**：把结果按渠道能力推送（富文本卡片或纯文本），只在异常时推送以降低打扰。
3. **问答**：注册智能助手工具，用户可以直接问「库里有什么问题」。

明确不做的事：不修改媒体文件、不触发下载、不改动宿主任何业务数据。
"""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.schemas.types import EventType, MessageType
from app.sdk.events import Event, eventmanager
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase

from . import ai as ai_module
from .alerts import AlertRules, health_label, health_score
from .collector import build_snapshot
from .dedupe import NotifyState
from .history import History
# Report 被外部引用（测试与宿主），Alert/Snapshot 只在本模块内部由采集与判定产出，
# 这里不再一并导入——未被使用的导入会让人误以为它们是对外接口。
from .models import Report
from .page import DEFAULT_CONFIG, build_dashboard, build_form, build_page
from .render import build_query_answer, build_rich_content, build_summary
from .storage import dump_json, warn_save_failure

# 巡检结果在插件数据目录中的文件名
REPORT_FILE = "report.json"
# 通知去重状态（上次发送时间与级别）的文件名
DEDUPE_FILE = "notify_state.json"
# 健康分趋势（最近若干次的分数）的文件名
HISTORY_FILE = "history.json"
# 定时服务 ID
SERVICE_ID = "MediaButler.Inspect"
# 状态图标
_STATUS_EMOJI = {"critical": "❌", "warning": "⚠️", "info": "ℹ️"}


def _as_int(value: Any, default: int, minimum: int = 0) -> int:
    """
    把表单输入转成整数，并对非法值回落默认。

    Vuetify 的数字输入框提交的是字符串，直接参与比较会抛 TypeError，因此统一在此处转换。
    低于 minimum 的值视为非法并回落默认——不能简单用 max(minimum, x) 夹住，那会把用户
    手误填的 -5 静默变成 0，而 0 在这些阈值上往往意味着"任何情况都算异常"，反而更危险。

    :param value: 原始输入
    :param default: 非法或缺失时的回落值
    :param minimum: 允许的最小值（含）
    :return: 归一化后的整数
    """
    try:
        if value is None or value == "":
            return default
        parsed = int(float(value))
    except (TypeError, ValueError):
        return default
    if parsed < minimum:
        return default
    return parsed


def normalize_config(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    归一化配置：补齐缺省值并转换数值字段类型。

    :param config: 原始配置字典
    :return: 可直接使用的配置副本
    """
    merged = dict(DEFAULT_CONFIG)
    for key, value in (config or {}).items():
        if key in DEFAULT_CONFIG:
            merged[key] = value
    # 布尔项统一成 bool，避免 "false" 字符串被判为真
    for key in ("enabled", "notify", "only_when_abnormal", "warn_missing", "warn_service",
                "warn_storage", "use_ai", "rich_text", "score_emoji"):
        merged[key] = bool(merged.get(key))
    # 数值字段：低于 minimum 的输入按非法处理并回落默认，不做静默夹取
    merged["window_hours"] = _as_int(merged.get("window_hours"), 24, minimum=1)
    merged["stalled_days"] = _as_int(merged.get("stalled_days"), 7, minimum=1)
    merged["idle_hours"] = _as_int(merged.get("idle_hours"), 0, minimum=0)
    merged["repeat_failures"] = _as_int(merged.get("repeat_failures"), 3, minimum=0)
    merged["notify_cooldown_hours"] = _as_int(
        merged.get("notify_cooldown_hours"), 12, minimum=0
    )
    merged["storage_warn_percent"] = min(
        100, _as_int(merged.get("storage_warn_percent"), 90, minimum=1)
    )
    cron = str(merged.get("cron") or "").strip()
    merged["cron"] = cron or DEFAULT_CONFIG["cron"]
    return merged


class MediaButler(_PluginBase):
    """影库体检插件主类：管理配置、定时巡检、通知推送、详情页与查询接口。"""

    plugin_name = "影库体检"
    plugin_desc = "定时巡检订阅进度、整理失败、服务连通性与磁盘余量，按异常程度推送日报，并支持智能助手自然语言查询。"
    plugin_icon = "https://raw.githubusercontent.com/linyz1130/MoviePilot-Plugins/main/icons/MediaButler.png"
    plugin_version = "0.0.25"
    plugin_label = "工具,通知,智能助手"
    plugin_author = "linyz1130"
    author_url = "https://github.com/linyz1130/MoviePilot-Plugins"
    plugin_config_prefix = "mediabutler_"
    plugin_order = 30
    auth_level = 1

    _enabled = False
    _config: Dict[str, Any]
    _report: Optional[Report] = None
    _history: Optional[History] = None
    _running = False
    _lock: Optional[threading.Lock] = None

    def __init__(self) -> None:
        """初始化基类能力，并为每个实例准备独立的配置与锁。"""
        super().__init__()
        self._config = normalize_config(None)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def init_plugin(self, config: Optional[dict] = None) -> None:
        """
        读取配置并重建运行状态。

        必须允许重复调用：宿主在保存配置、启用、重载时都会调用一次。
        """
        self.stop_service()
        self._config = normalize_config(config)
        self._enabled = bool(self._config["enabled"])
        if self._lock is None:
            self._lock = threading.Lock()
        self._report = self._load_report()
        self._history = History.load(self._history_path())
        logger.info(
            f"影库体检：{'已启用' if self._enabled else '未启用'}"
            f"，巡检周期 {self._config['cron']}，窗口 {self._config['window_hours']} 小时"
        )

    def get_state(self) -> bool:
        """返回插件是否启用。"""
        return self._enabled

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        """注册远程命令，便于在聊天中直接触发一次巡检。"""
        return [{
            "cmd": "/media_butler",
            "event": EventType.PluginAction,
            "desc": "影库体检",
            "category": "插件命令",
            "data": {"action": "media_butler_run"},
        }]

    @eventmanager.register(EventType.PluginAction)
    def on_plugin_action(self, event: Event) -> None:
        """
        处理远程命令：只响应本插件注册的动作，并把结果回给发起人。

        聊天命令往往期待立即看到结论，因此这里强制推送一次并回传渠道信息。
        """
        data = event.event_data or {}
        if data.get("action") != "media_butler_run":
            return
        if not self._enabled:
            logger.info("影库体检：插件未启用，忽略远程命令")
            return
        report = self.inspect(notify=True)
        if report is None:
            self.post_message(
                channel=data.get("channel"),
                mtype=MessageType.Plugin,
                title="影库体检",
                text="已有巡检正在进行，请稍后再试。",
                userid=data.get("user"),
            )

    def get_api(self) -> List[Dict[str, Any]]:
        """注册详情页按钮与外部查询使用的接口。"""
        return [
            {
                "path": "/run",
                "endpoint": self.api_run,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "立即巡检",
                "description": "执行一次巡检并刷新详情页，可选择同时推送通知。",
            },
            {
                "path": "/report",
                "endpoint": self.api_report,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询最近一次巡检结果",
            },
            {
                "path": "/config",
                "endpoint": self.api_config,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询归一化后的当前配置",
                "description": "设置弹窗在拿不到 initialConfig 时用它回填，避免把默认值当成用户配置。",
            },
        ]

    def get_service(self) -> List[Dict[str, Any]]:
        """插件启用时注册定时巡检。"""
        if not self._enabled:
            return []
        cron = self._config.get("cron")
        if not cron:
            return []
        try:
            from apscheduler.triggers.cron import CronTrigger

            trigger = CronTrigger.from_crontab(cron)
        except Exception as err:  # noqa: BLE001 - 表达式非法时不应让插件加载失败
            logger.error(f"影库体检：巡检周期表达式无效（{cron}）：{err}")
            return []
        return [{
            "id": f"{self.__class__.__name__}.{SERVICE_ID}",
            "name": "影库体检",
            "trigger": trigger,
            "func": self.inspect,
            "kwargs": {},
        }]

    @staticmethod
    def get_render_mode() -> Tuple[str, str]:
        """
        声明使用宿主的 Vuetify JSON 渲染模式。

        返回 ``vuetify`` 表示 ``get_page()`` / ``get_form()`` /
        ``get_dashboard()`` 返回的 JSON 由宿主渲染，不需要任何前端构建产物。

        0.0.7~0.0.11 这里返回的是 ``("vue", "dist/assets")``，靠 Module
        Federation 加载 ``./Page`` / ``./Config`` / ``./Dashboard``。0.0.12
        改回默认的 JSON 模式：这类界面本质上是「读一份快照、画几个数字与表格」，
        用 Vue 会额外背上构建工具链、CSS 隔离、主题判据三套需要自己维护的机制。
        官方仓库绝大多数插件（含 ``seedstats``、``certmanager`` 这类复杂界面）
        都是 JSON 模式。

        **改回 vue 之前务必想清楚**：一旦声明 vue，宿主就不再渲染下面三个
        hook 返回的 JSON，界面会立刻变成空白，且只打一行 ``console.error``。
        """
        return "vuetify", "dist/assets"

    def _current_config(self) -> Dict[str, Any]:
        """返回当前配置模型，供设置表单回填默认值。"""
        return dict(self._config)

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        """
        返回设置表单与默认配置。

        第二个返回值是宿主的 ``model``：表单里 ``props.model`` 写的键名
        最终绑定到这份 dict 上。必须包含 ``DEFAULT_CONFIG`` 的全部键，
        否则没被 model 覆盖的项在保存时会被回退成 ``None``。
        """
        return build_form(), self._current_config()

    def get_page(self) -> List[dict]:
        """
        返回详情页 JSON。

        内容在这里一次性算好——JSON 模式没有响应式，宿主渲染完就是静态的。
        所以「立即巡检」按钮用声明式 API 事件（``events.click.api``），
        点击由宿主代发 POST，不用自己写内联 JS。
        """
        if not self._enabled:
            return build_page(
                self.__class__.__name__, None, 0, "", enabled=False
            )
        if self._report is None:
            return build_page(
                self.__class__.__name__, None, 0, "", enabled=True
            )
        score = health_score(self._report.snapshot, self._report.alerts)
        return build_page(
            self.__class__.__name__,
            self._report.model_dump(mode="json"),
            score,
            health_label(score),
            enabled=True,
            trend=self._trend(),
        )

    def _trend(self) -> Dict[str, Any]:
        """
        当前趋势信息，供详情页与查询接口使用。

        :return: 含 ``delta``/``average``/``count`` 的字典；无历史时各项为 None
        """
        history = self._history
        if history is None:
            return {"delta": None, "average": None, "count": 0}
        return {
            "delta": history.trend(),
            "average": history.average(),
            "count": len(history),
        }

    def get_dashboard_meta(self) -> List[Dict[str, str]]:
        """声明一个仪表盘卡片。"""
        return [{"key": "main", "name": "影库体检"}]

    def get_dashboard(self, key: str, **kwargs: Any
                      ) -> Optional[Tuple[Dict[str, Any], Dict[str, Any], List[dict]]]:
        """
        返回仪表盘卡片的布局、属性与内容。

        三元组依次是 ``(布局, 卡片属性, elements)``。JSON 模式下
        ``elements`` 会真正被 ``DashboardRender`` 渲染——0.0.7~0.0.11 的
        Vue 模式里它一个都不读，所以当时必须返回空列表。
        """
        if not self._enabled:
            elements = build_dashboard(None, 0, "", enabled=False)
        elif self._report is None:
            elements = build_dashboard(None, 0, "", enabled=True)
        else:
            score = health_score(self._report.snapshot, self._report.alerts)
            elements = build_dashboard(
                self._report.model_dump(mode="json"),
                score,
                health_label(score),
                enabled=True,
                trend=self._trend(),
            )
        return (
            {"cols": 12, "md": 6},
            {"refresh": 0, "border": True, "title": "媒体健康", "subtitle": "最近一次巡检"},
            elements,
        )

    def get_agent_tools(self) -> List[type]:
        """插件启用时为智能助手提供只读查询工具。"""
        if not self._enabled:
            return []
        try:
            from .agent import build_agent_tools

            return build_agent_tools(self.__class__.__name__)
        except Exception as err:  # noqa: BLE001 - 宿主未提供智能助手时不注册
            logger.debug(f"影库体检：智能助手工具不可用：{err}")
            return []

    def stop_service(self) -> None:
        """释放后台资源：定时任务由宿主按 service 注册管理，此处只重置状态。"""
        self._running = False

    # ------------------------------------------------------------------
    # 巡检与通知
    # ------------------------------------------------------------------

    def inspect(self, notify: Optional[bool] = None) -> Optional[Report]:
        """
        执行一次巡检：采集 → 判定 → 可选 AI 解读 → 保存 → 推送。

        :param notify: 是否推送通知；None 表示按配置决定。手动触发时传 True 可强制推送。
        :return: 巡检结果；已有巡检进行中时返回 None
        """
        lock = self._lock
        if lock is None or not lock.acquire(blocking=False):
            logger.info("影库体检：已有巡检正在进行，跳过本次触发")
            return None
        try:
            self._running = True
            logger.info("影库体检：开始巡检")
            snapshot = build_snapshot(
                window_hours=self._config["window_hours"],
                low_percent=float(self._config["storage_warn_percent"]),
            )
            alerts = AlertRules(self._config).evaluate(snapshot)
            score = health_score(snapshot, alerts)
            ai_summary: Optional[str] = None
            if self._config["use_ai"]:
                ai_summary = ai_module.summarize(snapshot, alerts, score)
            report = Report(
                snapshot=snapshot,
                alerts=alerts,
                summary=build_summary(snapshot, alerts, score),
                ai_summary=ai_summary,
            )
            self._report = report
            self._save_report(report)
            # 趋势只记分数：报告文件每次覆盖，不记就永远看不到「从多少掉下来的」
            if self._history is None:
                self._history = History()
            self._history.add(datetime.now(), score)
            self._history.dump(self._history_path())
            logger.info(f"影库体检：巡检完成，健康分 {score}，异常 {len(alerts)} 项")

            should_notify = self._config["notify"] if notify is None else bool(notify)
            if should_notify:
                # 仅在异常时通知的开关只对定时巡检生效，手动触发时用户期待看到结果
                if notify is True or not self._config["only_when_abnormal"] or alerts:
                    # 手动触发是「用户此刻点名要结果」，跳过冷却；定时巡检才去重
                    self._push(report, score, force=notify is True)
                else:
                    logger.info("影库体检：本次巡检无异常，按配置跳过通知")
            return report
        except Exception as err:  # noqa: BLE001 - 巡检异常不能让调度器中断
            logger.error(f"影库体检：巡检失败：{type(err).__name__}: {err}", exc_info=True)
            return None
        finally:
            self._running = False
            lock.release()

    def _ai_for_notification(
        self,
        report: Report,
        score: int,
        to_send: List[Any],
        suppressed: List[Any],
    ) -> Optional[str]:
        """
        取一段与**本次真正发出的内容**范围一致的 AI 解读。

        为什么不能直接用 ``report.ai_summary``：那段解读是 ``inspect`` 阶段按
        **全部**告警生成的，而正文只列通过冷却的 ``to_send``。两者范围不同时
        会出现自相矛盾的通知，实测形态是：

            健康分：55/100（存在明显问题）
            【异常 1 项】
            [严重] 服务器挂C
            【AI 解读】
            磁盘已满、服务器不可用，建议先清盘再查服务。   ← 磁盘那条没发出来

        用户读到的是「只有 1 项异常」外加一条针对未发出告警的建议，要么去清一块
        没报警的盘，要么开始怀疑整条通知。

        处理原则：
        - 没有任何告警被冷却压下（常见情形）时，沿用巡检阶段那份，不重复消耗模型。
        - 有告警被压下、范围不一致时，按 ``to_send`` 重新生成一次。
        - 用户关掉了 AI 解读就不补生成，只丢弃范围不符的旧稿。

        :param report: 巡检结果（含快照与全部告警）
        :param score: 健康分
        :param to_send: 本次真正会发出的告警
        :param suppressed: 被冷却压下的告警
        :return: 可写入正文的解读文本；没有则 None
        """
        if not self._config.get("use_ai"):
            # 未开启 AI 时不补生成；旧稿若范围不符也不能用，否则同样矛盾
            return None if suppressed else report.ai_summary
        if not suppressed:
            return report.ai_summary
        try:
            return ai_module.summarize(report.snapshot, to_send, score)
        except Exception as err:  # noqa: BLE001 - 解读失败不影响通知正文与告警
            logger.debug(f"影库体检：按实际发送范围重生成解读失败：{type(err).__name__}: {err}")
            return None

    def _push(self, report: Report, score: int, force: bool = False) -> bool:
        """
        推送巡检结果；富文本不可用或渠道不支持时自动回退纯文本。

        :param report: 巡检结果
        :param score: 健康分
        :param force: 跳过冷却，本次异常全部推送
        :return: 是否真的发出了通知；全部被冷却压下时返回 False

        去重在这里做而不是在 ``inspect`` 里：只有真正要发消息时才该消耗冷却窗口。
        若在判定阶段就刷新时间戳，持续存在的问题会永远等不到下一次提醒
        ——用户漏看一次就再也不会被提醒。
        """
        try:
            state = NotifyState.load(self._dedupe_path())
            now = datetime.now()
            cooldown = 0.0 if force else float(self._config["notify_cooldown_hours"])
            to_send, suppressed = state.decide(report.alerts, now, cooldown)

            if report.alerts and not to_send:
                # 有异常但全在冷却期内：不发消息，但要留日志说明为什么安静。
                # 这里要落盘：decide 顺手清理了「本次已不存在」的 key，
                # 不写回的话问题重现时会被误判成仍在冷却而漏报。
                state.dump(self._dedupe_path())
                logger.info(
                    f"影库体检：{len(suppressed)} 项异常均在上次通知的冷却期内，本次不重复推送"
                )
                return False

            title = "影库体检"
            if self._config["score_emoji"]:
                worst = report.alerts[0].level.value if report.alerts else ""
                title = f"{_STATUS_EMOJI.get(worst, '✅')} {title}"
            if to_send:
                title = f"{title}（{len(to_send)} 项异常）"

            # 正文只讲这次真正发出去的内容：说「5 项异常」却只列 2 条会让人以为漏了
            text = build_summary(report.snapshot, to_send, score)
            ai_text = self._ai_for_notification(report, score, to_send, suppressed)
            if ai_text:
                text = f"{text}\n\n【AI 解读】\n{ai_text}"
            if suppressed:
                text = (
                    f"{text}\n\n另有 {len(suppressed)} 项异常与此前通知重复，"
                    f"按冷却设置（{self._config['notify_cooldown_hours']} 小时）未重复推送。"
                )

            kwargs: Dict[str, Any] = {}
            if self._config["rich_text"]:
                rich = build_rich_content(report.snapshot, to_send, score)
                if rich is not None:
                    kwargs["rich_content"] = rich
            self.post_message(mtype=MessageType.Plugin, title=title, text=text, **kwargs)
            # 只在真正发出之后才落盘。decide 已经把 at 更新到内存里，
            # 若在 post_message 之前写盘，一次渠道故障就会把冷却窗口白白消耗掉：
            # 用户没收到任何提醒，之后 12 小时内这项异常还会被当成「通知过了」
            # 而继续压下——漏报两次。写在这里，失败就等于没发过，下次照常重试。
            state.dump(self._dedupe_path())
            return True
        except Exception as err:  # noqa: BLE001 - 通知失败不应影响巡检结果保存
            logger.error(f"影库体检：通知发送失败：{type(err).__name__}: {err}")
            return False

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------

    def _report_path(self) -> Path:
        """返回巡检结果的保存路径。"""
        return self.get_data_path() / REPORT_FILE

    def _dedupe_path(self) -> Path:
        """返回通知去重状态的保存路径。"""
        return self.get_data_path() / DEDUPE_FILE

    def _history_path(self) -> Path:
        """返回健康分趋势的保存路径。"""
        return self.get_data_path() / HISTORY_FILE

    def _save_report(self, report: Report) -> None:
        """
        把巡检结果写入插件数据目录，不写回源码目录。

        原子写（见 ``storage`` 模块）。巡检结果是纯覆盖写、每次全量重算，
        看起来「写坏了下次就好了」——但两次巡检间隔可能是 6 小时，这期间
        用户打开详情页看到的是解析失败后的空页面，会以为插件坏了。
        """
        try:
            # 巡检结果不带缩进：它是要被程序读的，不需要人眼看
            dump_json(self._report_path(), report.model_dump(mode="json"), indent=None)
        except Exception as err:  # noqa: BLE001 - 持久化失败只影响历史展示
            warn_save_failure("巡检结果", err)

    def _load_report(self) -> Optional[Report]:
        """读取上次巡检结果；文件缺失或格式失效时返回 None。"""
        path = self._report_path()
        if not path.exists():
            return None
        try:
            return Report.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except Exception as err:  # noqa: BLE001
            logger.warning(f"影库体检：历史巡检结果无法解析，已忽略：{type(err).__name__}: {err}")
            return None

    # ------------------------------------------------------------------
    # 接口与问答
    # ------------------------------------------------------------------

    # JSON 模式下详情页由宿主渲染，页面内容在 get_page() 被调用时算好。
    # 所以「立即巡检」是一个异步动作：接口立刻返回，页面需要用户自己刷新
    # （或者重新打开详情弹窗）才能看到新结果。这里不能假装同步完成。

    def api_run(self) -> Dict[str, Any]:
        """详情页按钮：异步执行一次巡检，立即返回避免请求超时。"""
        if not self._enabled:
            return {"success": False, "message": "请先启用插件", "data": None}
        if self._running:
            return {"success": False, "message": "已有巡检正在进行", "data": None}
        # 巡检包含抓取与可能的模型调用，放在后台线程执行
        threading.Thread(target=self.inspect, kwargs={"notify": False}, daemon=True).start()
        # 这条 message 进不了宿主的进度弹窗（``PageRender.vue`` 把弹窗文字写死在
        # 组件内部，插件无法注入），也不含「是否只读」这层信息，所以只作为
        # 页面文案的**同义备份**：真正给用户看的是详情页顶部那句说明。
        # 措辞与 ``page._ACTION_NOTE`` 保持一致，两边不一致时以页面为准。
        return {
            "success": True,
            "message": "已在后台开始巡检，约十几秒后重新打开本页查看；"
                       "只读取数据，不修改任何媒体文件",
            "data": None,
        }

    def api_report(self) -> Dict[str, Any]:
        """返回最近一次巡检结果。"""
        if self._report is None:
            return {"success": False, "message": "尚无巡检记录", "data": None}
        score = health_score(self._report.snapshot, self._report.alerts)
        return {
            "success": True,
            "message": f"健康分 {score}（{health_label(score)}）",
            "data": {
                "score": score,
                "status": health_label(score),
                "report": self._report.model_dump(mode="json"),
            },
        }

    def api_config(self) -> Dict[str, Any]:
        """
        返回归一化后的当前配置，供 Vue 设置组件回填。

        ``get_form()`` 已经带了 model，但设置弹窗在部分宿主版本里拿到的
        ``initialConfig`` 可能是空对象。此处给前端一个可回退的取值来源，
        保证弹窗里显示的是用户真实配置而不是组件内置默认值。
        """
        return {
            "success": True,
            "message": "ok",
            "data": {"config": self._current_config()},
        }

    async def async_query_text(self, scope: str = "overview") -> str:
        """
        供智能助手工具调用：用自然语言返回巡检结论。

        :param scope: overview 概览、alert 只看异常、storage 只看存储
        """
        if self._report is None:
            return "影库体检还没有巡检记录。请先在插件页完成一次巡检，或等待下次定时任务。"
        score = health_score(self._report.snapshot, self._report.alerts)
        return build_query_answer(
            self._report.snapshot, self._report.alerts, score, scope, trend=self._trend()
        )

    def get_query_hint(self) -> str:
        """返回最近一次巡检的一句话状态，供需要摘要的场景使用。"""
        if self._report is None:
            return "尚无巡检记录"
        score = health_score(self._report.snapshot, self._report.alerts)
        return f"健康分 {score}（{health_label(score)}），异常 {len(self._report.alerts)} 项"
