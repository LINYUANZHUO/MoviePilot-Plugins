"""
Vuetify JSON 页面：配置表单、详情页与仪表板。

约束（宿主渲染器实际行为与官方 V3 规范）：

1. ``get_form()`` 返回 ``[页面 JSON, 默认配置字典]``，字段用 ``props.model`` 绑定模型键。
2. 条件显示用 ``props.show``，值为对模型的表达式。
3. 组件必须用官方 V3 插件出现过的名字。宿主未实现 ``VProgressLinear``，
   因此进度条一律用「数字 + Chip」表达，不做图形条。
4. 表格使用原生 ``VTable`` + ``thead/tbody/tr/td``，不使用 ``VDataTable``（需要额外 headers 绑定）。
5. 不使用自定义 CSS、不注入 HTML。样式只靠 Vuetify 工具类（``text-*``、``d-flex``、``ga-*``）。
   官方 V3 插件确有 ``style`` 内联写法，但仅用于 ``min-width`` 这类尺寸约束，不做视觉重排。
6. 链接一律用 ``post_message`` 的正文提示或``VAlert`` 文案说明，不给 ``VBtn`` 传 ``to`` / ``href``
   （官方 V3 插件从未这样用过，宿主渲染器不一定透传路由）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .alerts import health_label
from .models import Alert, AlertKind, AlertLevel, Report, Snapshot

# 详情页每类告警最多展示条数
MAX_ROWS = 20
# 页面内按钮调用插件 API 时使用的默认插件 ID（虚拟分身会覆盖）
DEFAULT_PLUGIN_ID = "MediaButler"

_LEVEL_COLORS = {
    AlertLevel.CRITICAL: "error",
    AlertLevel.WARNING: "warning",
    AlertLevel.INFO: "info",
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "notify": True,
    "cron": "0 9 * * *",
    "window_hours": 24,
    "only_when_abnormal": True,
    "stalled_days": 7,
    "idle_hours": 0,
    "repeat_failures": 3,
    "storage_warn_percent": 90,
    "warn_missing": True,
    "warn_service": True,
    "warn_storage": True,
    "use_ai": True,
    "rich_text": True,
    "score_emoji": True,
}


def _col(content: List[dict], **props: Any) -> dict:
    """生成栅格列。"""
    return {"component": "VCol", "props": props or {"cols": 12}, "content": content}


def _row(*cols: dict) -> dict:
    """生成栅格行。"""
    return {"component": "VRow", "content": list(cols)}


def _switch(model: str, label: str, hint: str = "", md: int = 4, show: Optional[str] = None) -> dict:
    """生成开关字段列。"""
    props: Dict[str, Any] = {"model": model, "label": label}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show:
        props["show"] = show
    return _col([{"component": "VSwitch", "props": props}], cols=12, md=md)


def _number(model: str, label: str, hint: str = "", md: int = 4,
            show: Optional[str] = None, **extra: Any) -> dict:
    """生成数字输入列。"""
    props: Dict[str, Any] = {"model": model, "label": label, "type": "number", **extra}
    if hint:
        props.update({"hint": hint, "persistent-hint": True})
    if show:
        props["show"] = show
    return _col([{"component": "VTextField", "props": props}], cols=12, md=md)


def _section(title: str) -> dict:
    """生成分组标题。"""
    return {
        "component": "div",
        "props": {"class": "text-subtitle-2 font-weight-bold mt-3 mb-1"},
        "text": title,
    }


def build_form() -> List[dict]:
    """返回配置页面的 Vuetify JSON。"""
    return [{
        "component": "VForm",
        "content": [
            _row(
                _switch("enabled", "启用插件"),
                _switch("notify", "发送通知", "关闭后只更新详情页，不推送消息"),
                _switch("only_when_abnormal", "仅异常时通知", "全部正常时不发消息，减少打扰"),
            ),
            _row(
                _col([{
                    "component": "VCronField",
                    "props": {
                        "model": "cron",
                        "label": "巡检周期",
                        "placeholder": "5 位 cron 表达式，如 0 9 * * *",
                        "hint": "默认每天早上 9 点巡检一次",
                        "persistent-hint": True,
                    },
                }], cols=12, md=6),
                _number("window_hours", "统计窗口（小时）", "整理成功率、下载量按此窗口统计", md=3),
                _number("stalled_days", "订阅停滞阈值（天）", "超过该天数无更新即告警", md=3),
            ),
            _section("异常判定"),
            _row(
                _number("idle_hours", "入库停滞阈值（小时）", "填 0 关闭该检查", md=3),
                _number("repeat_failures", "反复失败次数", "同一媒体失败达到该次数升级为严重，填 0 关闭", md=3),
                _number("storage_warn_percent", "磁盘告警阈值（%）", "使用率超过该值即告警", md=3),
                _switch("warn_missing", "提示订阅缺集", md=3),
            ),
            _row(
                _switch("warn_service", "检查服务连通性", "媒体服务器与下载器不可用时告警"),
                _switch("warn_storage", "检查磁盘余量", "仅统计本地目录"),
                _switch("rich_text", "使用结构化通知", "支持富文本的渠道显示为卡片，不支持时自动回退纯文本"),
            ),
            _section("AI 解读"),
            _row(
                _switch("use_ai", "启用 AI 解读", "需要系统已开启智能助手并配置模型；不可用时自动回退"),
                _switch("score_emoji", "标题显示状态图标", "在通知标题前加 ✅ / ⚠️ / ❌"),
            ),
            _row(_col([{
                "component": "VAlert",
                "props": {
                    "type": "info",
                    "variant": "tonal",
                    "density": "compact",
                    "text": "插件只读取 MoviePilot 已有的订阅、下载、整理与目录数据，不修改任何媒体文件、不触发下载。",
                },
            }], cols=12)),
        ],
    }]


def _run_button(plugin_id: str = DEFAULT_PLUGIN_ID) -> dict:
    """
    生成「立即巡检」按钮。

    宿主把按钮事件声明为 ``events.click``，由前端按 api/method/params 直接发起请求，
    不识别 React 风格的 onClick。plugin_id 必须传入运行实例 ID，否则虚拟分身的
    按钮会打到源插件的接口上。
    """
    return {
        "component": "VBtn",
        "props": {"size": "small", "class": "mt-3", "color": "primary", "variant": "tonal"},
        "text": "立即巡检",
        "events": {"click": {"api": f"plugin/{plugin_id}/run", "method": "post", "params": {}}},
    }


def _score_color(score: int) -> str:
    """健康分对应的颜色。"""
    if score >= 90:
        return "success"
    if score >= 70:
        return "warning"
    return "error"


def _disk_key(storage: Dict[str, Any]) -> str:
    """
    取磁盘归并键。

    优先用采集阶段记录的设备号（``st_dev``）：同一块盘上的「已刮削」「下载」
    两个目录设备号相同，必须归并；不同盘即使容量完全一致也不能合并——
    两块同型号硬盘容量一模一样，用容量作键会把它们错并成一块。
    设备号缺失（旧数据或采集失败）时才退回容量。

    :param storage: 一条存储记录
    :return: 归并键
    """
    device = storage.get("device")
    if device:
        return f"dev:{device}"
    return f"total:{storage.get('total') or storage.get('name') or ''}"


def group_by_disk(storages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    把目录级存储记录归并成盘级记录。

    原始采集是「一个目录一条」，但用户真正要处理的是「哪块盘满了」。
    同一块盘上的多个目录共享容量，逐个列出只会让数量翻倍、看不出轻重。

    :param storages: 采集到的目录级存储记录
    :return: 盘级记录，按使用率降序
    """
    grouped: Dict[str, Dict[str, Any]] = {}
    for item in storages:
        key = _disk_key(item)
        name = str(item.get("name") or "")
        # 目录名形如「qb_3 / /qb_3/已刮削」，取第一段作为盘名
        disk = name.split(" / ")[0] if " / " in name else name
        record = grouped.setdefault(key, {
            "disk": disk,
            "total": item.get("total") or 0,
            "percent": 0.0,
            "free": item.get("free") or 0,
            "low": False,
            "dirs": [],
        })
        # 同一块盘内取最高的使用率；剩余容量取最小值，宁严勿松
        record["percent"] = max(record["percent"], float(item.get("percent") or 0))
        record["free"] = min(record["free"], item.get("free") or 0)
        record["low"] = record["low"] or bool(item.get("low"))
        sub = name.split(" / ", 1)[1] if " / " in name else name
        record["dirs"].append(sub)
    result = list(grouped.values())
    result.sort(key=lambda x: x["percent"], reverse=True)
    return result


def _storage_table(storages: List[Dict[str, Any]], threshold: float) -> dict:
    """
    生成存储余量表格（盘级归并，替代宿主未实现的进度条）。

    :param storages: 目录级存储记录
    :param threshold: 告警阈值百分比，用于标注「阈值线」位置
    :return: VTable 配置
    """
    rows = []
    for disk in group_by_disk(storages):
        percent = disk["percent"]
        color = "error" if percent >= 95 else ("warning" if disk["low"] else "success")
        rows.append({
            "component": "tr",
            "content": [
                {
                    "component": "td",
                    "content": [
                        {"component": "div", "props": {"class": "font-weight-medium"}, "text": disk["disk"]},
                        {"component": "div", "props": {"class": "text-caption text-medium-emphasis"},
                         "text": "、".join(disk["dirs"]) or "—"},
                    ],
                },
                {
                    "component": "td",
                    "props": {"class": "text-no-wrap"},
                    "content": [{
                        "component": "VChip",
                        "props": {"size": "small", "color": color, "variant": "tonal"},
                        "text": f"{percent}%",
                    }],
                },
                {
                    "component": "td",
                    "props": {"class": "text-caption text-no-wrap"},
                    "text": f"剩 {disk['free']} / {disk['total']} GB",
                },
                {
                    "component": "td",
                    "props": {"class": "text-caption text-no-wrap"},
                    "text": "已越线" if percent >= threshold else "正常",
                },
            ],
        })
    return {
        "component": "VTable",
        "props": {"density": "compact", "hover": True},
        "content": [
            {
                "component": "thead",
                "content": [{
                    "component": "tr",
                    "content": [
                        {"component": "th", "text": "磁盘"},
                        {"component": "th", "props": {"class": "text-no-wrap"}, "text": "使用率"},
                        {"component": "th", "props": {"class": "text-no-wrap"}, "text": "剩余 / 总量"},
                        {"component": "th", "props": {"class": "text-no-wrap"}, "text": f"阈值 {threshold:g}%"},
                    ],
                }],
            },
            {"component": "tbody", "content": rows},
        ],
    }


def _service_line(snapshot: Snapshot) -> List[dict]:
    """生成服务连通性的紧凑展示。"""
    content: List[dict] = []
    for label, items in (("媒体服务器", snapshot.mediaservers), ("下载器", snapshot.downloaders)):
        if not items:
            continue
        content.append({
            "component": "div",
            "content": [
                {"component": "span", "props": {"class": "text-caption text-medium-emphasis me-2"}, "text": f"{label}："},
                *[{
                    "component": "VChip",
                    "props": {
                        "size": "x-small",
                        "class": "me-1 mb-1",
                        "color": "success" if item.get("ok") else "error",
                        "variant": "tonal",
                    },
                    "text": item["name"],
                } for item in items],
            ],
        })
    return content


def _alert_panel(alert: Alert, storage_table_below: bool = False) -> dict:
    """
    生成单条异常的折叠面板。

    原先用表格承载：一条告警占一行，但 ``detail`` 是 6 行文本，
    结果「级别」列只有一个值、「问题」列塞成一个小段落，表格结构形同虚设。
    改为折叠面板后，标题是结论，明细在展开后阅读，数量多时也不挤。

    :param alert: 一条告警
    :param storage_table_below: 页面下方是否会渲染存储表格
    :return: VExpansionPanel 配置
    """
    lines = [line for line in (alert.detail or "").splitlines() if line]
    body: List[dict] = []

    # 磁盘告警的明细与下方「存储余量」表格逐列对应（盘名、使用率、剩余/总量），
    # 展开再念一遍等于同一条信息出现两次。但通知里没有表格，``detail`` 不能删，
    # 所以只在「页面确实有表格」时把明细换成指路语，数字交给表格。
    if storage_table_below and alert.kind == AlertKind.STORAGE_LOW:
        body.append({
            "component": "div",
            "props": {"class": "text-body-2"},
            "text": "各盘使用率与剩余容量见下方「存储余量」表格。",
        })
    elif lines:
        body.extend(
            {"component": "div", "props": {"class": "text-body-2"}, "text": line}
            for line in lines
        )
    else:
        body.append({"component": "div", "props": {"class": "text-body-2"}, "text": alert.title})
    return {
        "component": "VExpansionPanel",
        "content": [
            {
                "component": "VExpansionPanelTitle",
                "content": [
                    {
                        "component": "VChip",
                        "props": {"size": "small", "color": _LEVEL_COLORS.get(alert.level, "grey"), "class": "me-2"},
                        "text": alert.level.label,
                    },
                    {"component": "span", "props": {"class": "font-weight-medium"}, "text": alert.title},
                ],
            },
            {"component": "VExpansionPanelText", "content": body},
        ],
    }


def _alert_panels(alerts: List[Alert], storage_table_below: bool = False) -> dict:
    """
    生成异常折叠面板组。

    面板下方统一挂一行说明冷却机制，而不是每条告警各挂一次——
    这句话讲的是通知行为，与具体哪条告警无关，逐条重复只是噪音。

    :param alerts: 已按严重级别排序的告警
    :param storage_table_below: 页面下方是否会渲染存储表格
    :return: VExpansionPanels 配置
    """
    panels = [_alert_panel(a, storage_table_below) for a in alerts[:MAX_ROWS]]
    return {
        "component": "div",
        "content": [
            {
                "component": "VExpansionPanels",
                "props": {"multiple": True, "variant": "accordion"},
                "content": panels,
            },
            {
                "component": "div",
                "props": {"class": "text-caption text-medium-emphasis mt-1"},
                "text": "同类问题在冷却期内只通知一次，异常计数不受影响。",
            },
        ],
    }


def _ai_panel(summary: str) -> dict:
    """
    生成 AI 解读折叠面板。

    AI 的输出通常 100 字以上，且在做「复述 + 排序」——它说的异常下面列表里都有。
    直接铺成通栏横幅会把首屏占满，用户还没看到「有几件事要做」就先读了一段分析。
    折进面板后，标题给一句摘要（第一句），细节想看再展开。

    :param summary: 模型输出的一段文字
    :return: VExpansionPanels 配置
    """
    text = (summary or "").strip()
    # 取第一句作标题：模型的输出格式就是「先一句话总结，再列建议」
    head = text.split("。")[0].strip()
    if head and not head.endswith(("。", "！", "？")):
        head += "。"
    # 第一句就是全部内容时不必再折叠，避免「展开后发现没东西」
    rest = text[len(head):].strip() if head and text.startswith(head) else ""
    if not rest:
        return {
            "component": "VAlert",
            "props": {
                "type": "info", "variant": "tonal", "density": "compact",
                "class": "mb-2", "title": "AI 解读", "text": text,
            },
        }
    return {
        "component": "VExpansionPanels",
        "props": {"variant": "accordion", "class": "mb-2"},
        "content": [{
            "component": "VExpansionPanel",
            "content": [
                {
                    "component": "VExpansionPanelTitle",
                    "content": [{
                        "component": "span",
                        "props": {"class": "text-body-2"},
                        "text": f"AI 解读：{head}",
                    }],
                },
                {
                    "component": "VExpansionPanelText",
                    "content": [{
                        "component": "div",
                        "props": {"class": "text-body-2"},
                        "text": rest,
                    }],
                },
            ],
        }],
    }


def data_is_incomplete(snapshot: Snapshot) -> bool:
    """
    判断这次采集是否明显缺数据。

    订阅、整理、下载同时为 0 但最近入库在很久以前，通常意味着数据查询没生效
    （见 README「已知边界」中的 DataQueryService）。AI 解读同样依赖这个判断，
    否则会出现「提示条说数据不可信、AI 却说一切正常」的自相矛盾。

    :param snapshot: 采集快照
    :return: 数据是否明显不完整
    """
    return (snapshot.subscribe_total == 0 and snapshot.transfer_recent == 0
            and snapshot.download_recent == 0 and not snapshot.errors)


def _data_trust_notice(snapshot: Snapshot) -> Optional[dict]:
    """
    数据不完整时的可信度提示。

    不完整时健康分偏高会误导用户，因此单独给出提示而不是让它混在异常列表里。

    :param snapshot: 采集快照
    :return: VAlert 配置，数据可信时返回 None
    """
    if not data_is_incomplete(snapshot):
        return None
    lines = ["订阅、整理、下载三项均为 0，而最近入库时间较早，本次结论可能建立在缺失数据上。"]
    if snapshot.idle_hours is None:
        lines.append("入库停滞检查当前未启用，长时间无新入库不会被判为异常。")
    else:
        lines.append(f"距最近一次成功整理已 {snapshot.idle_hours:g} 小时。")
    return {
        "component": "VAlert",
        "props": {
            "type": "warning",
            "variant": "tonal",
            "density": "compact",
            "class": "mb-2",
            "title": "本次数据可能不完整",
            "text": " ".join(lines),
        },
    }


def build_page(report: Optional[Report], score: int,
               plugin_id: str = DEFAULT_PLUGIN_ID,
               storage_threshold: float = 90.0) -> List[dict]:
    """
    返回详情页的 Vuetify JSON。

    版式按「结论 → 可信度 → 异常 → 存储 → 服务」排列：
    用户打开页面先看到分数和有几件事要做，明细在展开后阅读。

    :param report: 最近一次巡检结果，None 表示尚未执行
    :param score: 健康分
    :param plugin_id: 运行实例 ID，用于按钮回调
    :param storage_threshold: 磁盘告警阈值，用于标注是否越线
    :return: 页面配置列表
    """
    if report is None:
        return [{
            "component": "VAlert",
            "props": {
                "type": "info",
                "variant": "tonal",
                "text": "尚未执行巡检。请先在配置页启用插件，或点击下方按钮立即执行一次。",
            },
        }, _run_button(plugin_id)]

    snapshot = report.snapshot
    blocks: List[dict] = []
    # 数据不可信时，参考值不再逐项铺开——三行全 0 的数字既占地方又误导，
    # 降级成一行说明，把首屏留给真正能确定的信息
    incomplete = data_is_incomplete(snapshot)

    # 结论卡：健康分是唯一主锚点，其余数字退为参考值
    if incomplete:
        facts: dict = {
            "component": "div",
            "props": {"class": "text-caption"},
            "text": f"采集于 {snapshot.collected_at}"
                    + (f" · 最近入库 {snapshot.latest_transfer_at}" if snapshot.latest_transfer_at else "")
                    + " · 订阅/整理/下载数据为空，明细见下方说明",
        }
    else:
        facts = _row(
            _col([{
                "component": "div",
                "props": {"class": "text-body-2"},
                "text": f"订阅 {snapshot.subscribe_total} 个 · 进行中 {snapshot.subscribe_active} 个"
                        f" · 缺 {snapshot.missing_episodes} 集",
            }, {
                "component": "div",
                "props": {"class": "text-body-2"},
                "text": f"窗口内整理 {snapshot.transfer_recent} 次"
                        + (f" · 成功率 {snapshot.transfer_success_rate}%"
                           if snapshot.transfer_success_rate is not None else " · 成功率无记录")
                        + f" · 下载 {snapshot.download_recent} 条",
            }, {
                "component": "div",
                "props": {"class": "text-caption mt-1"},
                "text": f"采集时间 {snapshot.collected_at}"
                        + (f" · 最近入库 {snapshot.latest_transfer_at}" if snapshot.latest_transfer_at else ""),
            }], cols=12, md=8),
        )

    blocks.append({
        "component": "VCard",
        "props": {"variant": "tonal", "color": _score_color(score), "class": "mb-2"},
        "content": [{
            "component": "VCardText",
            "content": [
                _row(
                    _col([{
                        "component": "div",
                        "props": {"class": "text-h4 font-weight-bold"},
                        "text": f"{score} / 100",
                    }, {
                        "component": "div",
                        "props": {"class": "text-body-2"},
                        "text": health_label(score),
                    }], cols=12, md=4),
                    facts,
                ),
            ],
        }],
    })

    trust = _data_trust_notice(snapshot)
    if trust:
        blocks.append(trust)

    if report.ai_summary:
        blocks.append(_ai_panel(report.ai_summary))

    if snapshot.errors:
        blocks.append({
            "component": "VAlert",
            "props": {
                "type": "warning",
                "variant": "tonal",
                "density": "compact",
                "class": "mb-3",
                "title": "部分数据未能读取",
                "text": "\n".join(snapshot.errors[:5]),
            },
        })

    # 异常：折叠面板，一条告警一个面板
    # 磁盘告警的明细与下方表格重复，提前告知渲染层「表格会不会出现」
    has_storage_table = bool(snapshot.storages)
    blocks.append(_section(f"异常（{len(report.alerts)}）"))
    if report.alerts:
        blocks.append(_alert_panels(report.alerts, has_storage_table))
    else:
        blocks.append({
            "component": "VAlert",
            "props": {"type": "success", "variant": "tonal", "class": "mb-3", "text": "本次巡检未发现异常。"},
        })

    # 存储：盘级归并表格
    if snapshot.storages:
        blocks.append(_section("存储余量"))
        blocks.append(_storage_table(snapshot.storages, storage_threshold))
        # 宿主未实现 VProgressLinear，图形进度条做不出来，明说阈值免得用户误读数字
        blocks.append({
            "component": "div",
            "props": {"class": "text-caption text-medium-emphasis mt-1"},
            "text": f"同一磁盘上的多个目录共享容量，已按磁盘归并；使用率超过 {storage_threshold:g}% 记为越线。",
        })

    # 服务连通性
    services = _service_line(snapshot)
    if services:
        blocks.append(_section("服务与连接"))
        blocks.extend(services)

    blocks.append(_run_button(plugin_id))
    return blocks



def build_dashboard(report: Optional[Report], score: int) -> List[dict]:
    """
    返回仪表盘卡片内容。

    仪表盘只放三件事：分数、一句话状态、最多三条异常标题。
    卡片空间有限，放不下明细，明细留给详情页。

    :param report: 最近一次巡检结果
    :param score: 健康分
    :return: 仪表盘页面配置
    """
    if report is None:
        return [{"component": "div", "props": {"class": "text-caption text-medium-emphasis"}, "text": "尚无巡检数据"}]
    snapshot = report.snapshot
    content: List[dict] = [{
        "component": "div",
        "props": {"class": "d-flex align-center mb-2"},
        "content": [
            {
                "component": "span",
                "props": {"class": f"text-h4 font-weight-bold text-{_score_color(score)} me-2"},
                "text": str(score),
            },
            {"component": "span", "props": {"class": "text-caption text-medium-emphasis"}, "text": health_label(score)},
        ],
    }, {
        "component": "div",
        "props": {"class": "text-caption"},
        "text": f"订阅 {snapshot.subscribe_total} · 缺 {snapshot.missing_episodes} 集 · 异常 {len(report.alerts)} 项",
    }]
    for alert in report.alerts[:3]:
        content.append({
            "component": "div",
            "props": {"class": "text-caption mt-1"},
            "content": [{
                "component": "VChip",
                "props": {"size": "x-small", "color": _LEVEL_COLORS.get(alert.level, "grey"), "class": "me-1"},
                "text": alert.level.label,
            }, {"component": "span", "text": alert.title}],
        })
    return content
