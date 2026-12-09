"""
影库体检详情页的宿主兼容测试。

宿主的 Vuetify JSON 渲染器只会渲染它真正实现过的组件，用了不存在的组件
既不报错也不显示，页面会静默少一块。本文件把「组件白名单」和「页面结构」
都变成断言，防止以后改版时悄悄退化。

白名单取自官方 MoviePilot-Plugins 仓库 ``plugins.v3/`` 下所有插件实际使用的
组件名集合，是宿主能力的经验证据，比凭记忆挑组件可靠。
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from plugins.v3.mediabutler.models import Alert, AlertKind, AlertLevel, Snapshot
from plugins.v3.mediabutler.page import (
    build_dashboard,
    build_page,
    group_by_disk,
)

# 官方 V3 插件实际用过的组件名
OFFICIAL_COMPONENTS = {
    "VAlert", "VApexChart", "VBtn", "VCard", "VCardItem", "VCardSubtitle", "VCardText",
    "VCardTitle", "VCheckbox", "VChip", "VChipGroup", "VCol", "VCombobox", "VCronField",
    "VDataTable", "VDataTableVirtual", "VDialog", "VDialogCloseBtn", "VDivider",
    "VExpansionPanel", "VExpansionPanelText", "VExpansionPanelTitle", "VExpansionPanels",
    "VForm", "VIcon", "VLabel", "VList", "VListItem", "VListItemSubtitle",
    "VListItemTitle", "VRangeSlider", "VRow", "VSelect", "VSheet", "VSwitch",
    "VTable", "VTextField", "VTextarea",
}

# 原生 HTML 标签，宿主的 :is 绑定同样可以渲染
HTML_TAGS = {"div", "span", "tr", "td", "th", "thead", "tbody", "table", "p", "small", "b", "i", "em"}


def _components(nodes) -> set[str]:
    """递归收集页面 JSON 里用到的所有 component 名。"""
    found: set[str] = set()

    def walk(node):
        if isinstance(node, dict):
            name = node.get("component")
            if isinstance(name, str):
                found.add(name)
            for value in node.values():
                walk(value)
        elif isinstance(node, (list, tuple)):
            for item in node:
                walk(item)

    walk(nodes)
    return found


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


def _make_report(snapshot=None, alerts=None):
    """构造一份巡检结果。"""
    from plugins.v3.mediabutler.models import Report

    return Report(
        snapshot=snapshot or _make_snapshot(),
        alerts=alerts or [],
        summary="",
    )


def _storage(name: str, percent: float, free: float, total: float, low: bool,
             device: str | None = None) -> dict:
    """
    构造一条目录级存储记录。

    :param device: 所在磁盘的设备号；同一块盘上的目录必须传相同值
    """
    record = {"name": name, "percent": percent, "free": free, "total": total, "low": low}
    if device:
        record["device"] = device
    return record


class TestComponentWhitelist:
    """页面只能用宿主实现过的组件。"""

    def test_page_components_are_official(self):
        """详情页用到的组件必须都在官方白名单内。"""
        report = _make_report(alerts=[
            Alert(kind=AlertKind.STORAGE_LOW, level=AlertLevel.CRITICAL,
                  title="3 块磁盘剩余空间不足", detail="qb_3：已用 100%", dedupe_key="storage_low"),
        ], snapshot=_make_snapshot(storages=[
            _storage("qb_3 / /qb_3/已刮削", 100.0, 0.0, 926.9, True),
        ]))
        used = _components(build_page(report, 75))
        unknown = used - OFFICIAL_COMPONENTS - HTML_TAGS
        assert not unknown, f"详情页使用了宿主未实现的组件：{sorted(unknown)}"

    def test_dashboard_components_are_official(self):
        """仪表盘用到的组件必须都在官方白名单内。"""
        report = _make_report(alerts=[
            Alert(kind=AlertKind.STORAGE_LOW, level=AlertLevel.CRITICAL,
                  title="磁盘不足", detail="", dedupe_key="storage_low"),
        ])
        used = _components(build_dashboard(report, 75))
        unknown = used - OFFICIAL_COMPONENTS - HTML_TAGS
        assert not unknown, f"仪表盘使用了宿主未实现的组件：{sorted(unknown)}"

    def test_no_progress_linear(self):
        """宿主 V3 未实现 VProgressLinear，进度一律用数字表达。"""
        report = _make_report(snapshot=_make_snapshot(storages=[
            _storage("qb_1 / /qb_1", 99.7, 3.2, 931.5, True),
        ]))
        used = _components(build_page(report, 75))
        assert "VProgressLinear" not in used


class TestStorageGrouping:
    """存储按磁盘归并。"""
    def test_two_dirs_on_same_disk_merge(self):
        """同一块盘的「已刮削」「下载」必须合并成一条，否则问题数量翻倍。"""
        storages = [
            _storage("qb_3 / /qb_3/已刮削", 100.0, 0.0, 926.9, True, device="2049:3"),
            _storage("qb_3 / /qb_3/下载", 100.0, 0.0, 926.9, True, device="2049:3"),
        ]
        disks = group_by_disk(storages)
        assert len(disks) == 1
        assert disks[0]["disk"] == "qb_3"
        assert len(disks[0]["dirs"]) == 2

    def test_three_disks_stay_separate(self):
        """容量相同的两块盘不能被错并——同型号硬盘容量完全一致。"""
        storages = [
            _storage("qb_3 / /qb_3/已刮削", 100.0, 0.0, 926.9, True, device="2049:3"),
            _storage("qb_3 / /qb_3/下载", 100.0, 0.0, 926.9, True, device="2049:3"),
            _storage("qb_1 / /qb_1/已刮削", 99.7, 3.2, 931.5, True, device="2049:1"),
            _storage("qb_1 / /qb_1/下载", 99.7, 3.2, 931.5, True, device="2049:1"),
            _storage("qb_2 / /qb_2/已刮削", 99.2, 7.5, 931.5, True, device="2049:2"),
            _storage("qb_2 / /qb_2/下载", 99.2, 7.5, 931.5, True, device="2049:2"),
        ]
        disks = group_by_disk(storages)
        # qb_1 与 qb_2 容量相同但设备号不同，必须保留为两块盘
        assert len(disks) == 3
        assert {d["disk"] for d in disks} == {"qb_1", "qb_2", "qb_3"}

    def test_fallback_without_device(self):
        """设备号缺失时退回容量归并，行为退化但不报错。"""
        storages = [
            _storage("qb_1 / /qb_1/已刮削", 99.7, 3.2, 931.5, True),
            _storage("qb_1 / /qb_1/下载", 99.7, 3.2, 931.5, True),
        ]
        disks = group_by_disk(storages)
        assert len(disks) == 1

    def test_sorted_by_percent_desc(self):
        """使用率高的盘排在前面，用户先看到最急的。"""
        storages = [
            _storage("a / /a", 91.0, 9.0, 100.0, True, device="1:1"),
            _storage("b / /b", 99.0, 1.0, 200.0, True, device="1:2"),
        ]
        disks = group_by_disk(storages)
        assert disks[0]["disk"] == "b"

    def test_storage_alert_counts_disks_not_dirs(self):
        """告警标题必须按盘计数，说「6 个目录」会让用户以为要处理 6 件事。"""
        from plugins.v3.mediabutler.alerts import AlertRules

        snapshot = _make_snapshot(storages=[
            _storage("qb_3 / /qb_3/已刮削", 100.0, 0.0, 926.9, True, device="2049:3"),
            _storage("qb_3 / /qb_3/下载", 100.0, 0.0, 926.9, True, device="2049:3"),
            _storage("qb_1 / /qb_1/已刮削", 99.7, 3.2, 931.5, True, device="2049:1"),
            _storage("qb_1 / /qb_1/下载", 99.7, 3.2, 931.5, True, device="2049:1"),
        ])
        alerts = AlertRules({"warn_storage": True}).evaluate(snapshot)
        storage_alerts = [a for a in alerts if a.kind == AlertKind.STORAGE_LOW]
        assert storage_alerts
        assert "2 块磁盘" in storage_alerts[0].title
        assert "目录" not in storage_alerts[0].title
        # 明细里要说明该盘上有几个目录，避免用户以为漏报了
        assert "2 个目录" in storage_alerts[0].detail


class TestDataTrustNotice:
    """数据不完整时的提示。"""

    def test_empty_data_shows_notice(self):
        """订阅、整理、下载全为 0 时，健康分应被视为偏高并明说。"""
        snapshot = _make_snapshot(
            subscribe_total=0, subscribe_active=0, subscribe_missing=0,
            missing_episodes=0, download_recent=0, transfer_recent=0,
            transfer_success_rate=None, latest_transfer_at="2026-11-30 10:36:04",
            idle_hours=None,
        )
        page = build_page(_make_report(snapshot=snapshot), 75)
        alerts = [n for n in page if n.get("component") == "VAlert"]
        titles = [n["props"].get("title", "") for n in alerts]
        assert any("不完整" in t for t in titles), f"缺少数据可信度提示：{titles}"

    def test_normal_data_has_no_notice(self):
        """数据正常时不该出现这条提示，否则变成噪音。"""
        page = build_page(_make_report(), 88)
        alerts = [n for n in page if n.get("component") == "VAlert"]
        titles = [n["props"].get("title", "") for n in alerts]
        assert not any("不完整" in t for t in titles)

    def test_notice_skipped_when_errors_present(self):
        """已有采集错误提示时不再重复提示，避免两条黄色横幅叠在一起。"""
        snapshot = _make_snapshot(
            subscribe_total=0, download_recent=0, transfer_recent=0,
            transfer_success_rate=None, errors=["目录配置读取失败：KeyError"],
        )
        page = build_page(_make_report(snapshot=snapshot), 75)
        alerts = [n for n in page if n.get("component") == "VAlert"]
        titles = [n["props"].get("title", "") for n in alerts]
        assert not any("不完整" in t for t in titles)


class TestPageStructure:
    """页面结构与关键内容。"""

    def test_alerts_use_expansion_panels(self):
        """异常用折叠面板，不再用一行表格塞多行文本。"""
        report = _make_report(alerts=[
            Alert(kind=AlertKind.STORAGE_LOW, level=AlertLevel.CRITICAL,
                  title="3 块磁盘剩余空间不足", detail="qb_3：已用 100%\nqb_1：已用 99.7%",
                  dedupe_key="storage_low"),
        ])
        page = build_page(report, 75)
        # 面板外面包了一层 div 挂冷却说明，所以用递归收集而不是只看顶层
        assert "VExpansionPanels" in _components(page)
        assert not any(n.get("component") == "VTable" and "级别" in str(n) for n in page)

    def test_cooling_note_shown_once(self):
        """冷却说明讲的是通知机制，与具体告警无关，整页只该出现一次。"""
        report = _make_report(alerts=[
            Alert(kind=AlertKind.STORAGE_LOW, level=AlertLevel.CRITICAL,
                  title="磁盘不足", detail="qb_3", dedupe_key="storage_low"),
            Alert(kind=AlertKind.TRANSFER_FAILED, level=AlertLevel.WARNING,
                  title="整理失败", detail="某剧", dedupe_key="transfer_failed"),
            Alert(kind=AlertKind.LIBRARY_IDLE, level=AlertLevel.WARNING,
                  title="无新入库", detail="最近 27 小时", dedupe_key="library_idle"),
        ])
        dumped = str(build_page(report, 60))
        assert dumped.count("冷却期内") == 1

    def test_detail_lines_rendered_separately(self):
        """明细多行必须拆成多个组件，而不是塞进一个 text 里换行。"""
        report = _make_report(alerts=[
            Alert(kind=AlertKind.STORAGE_LOW, level=AlertLevel.CRITICAL,
                  title="磁盘不足", detail="第一行\n第二行\n第三行", dedupe_key="storage_low"),
        ])
        page = build_page(report, 75)
        texts: list[str] = []

        def walk(node):
            if isinstance(node, dict):
                if isinstance(node.get("text"), str):
                    texts.append(node["text"])
                for value in node.values():
                    walk(value)
            elif isinstance(node, (list, tuple)):
                for item in node:
                    walk(item)

        walk(page)
        assert "第一行" in texts and "第二行" in texts and "第三行" in texts

    def test_threshold_shown_when_no_progress_bar(self):
        """进度条做不出来，阈值必须在文字里明写，否则数字会被误读。"""
        report = _make_report(snapshot=_make_snapshot(storages=[
            _storage("qb_1 / /qb_1", 99.7, 3.2, 931.5, True, device="2049:1"),
        ]))
        page = build_page(report, 88, storage_threshold=90.0)
        dumped = str(page)
        assert "阈值 90%" in dumped
        assert "越线" in dumped

    def test_page_has_run_button(self):
        """详情页必须有触发入口。"""
        report = _make_report()
        page = build_page(report, 88)
        buttons = [n for n in page if n.get("component") == "VBtn"]
        assert buttons
        assert "run" in buttons[0]["events"]["click"]["api"]

    def test_no_style_attribute(self):
        """不使用内联 style 做视觉重排，样式一律走 Vuetify 工具类。"""
        report = _make_report(alerts=[
            Alert(kind=AlertKind.STORAGE_LOW, level=AlertLevel.CRITICAL,
                  title="磁盘不足", detail="qb_3", dedupe_key="storage_low"),
        ], snapshot=_make_snapshot(storages=[_storage("a / /a", 99.0, 1.0, 100.0, True)]))
        page = build_page(report, 75)
        dumped = str(page)
        assert "style" not in dumped


class TestNoDuplicatedNumbers:
    """
    同一条信息不能在页面上出现两次。

    磁盘告警的 ``detail`` 逐行列出「盘名、使用率、剩余/总量」，而下方
    「存储余量」表格的三列正是同样三个值。用户第一版截图里最刺眼的问题
    就是「异常」和「存储」两块把同样的 6 行数字各念了一遍。
    """

    _STORAGE_DETAIL = "qb_3：已用 100.0%，剩余 0.0 GB / 926.9 GB"

    def _report(self, storages):
        return _make_report(alerts=[
            Alert(kind=AlertKind.STORAGE_LOW, level=AlertLevel.CRITICAL,
                  title="1 块磁盘剩余空间不足", detail=self._STORAGE_DETAIL,
                  dedupe_key="storage_low"),
        ], snapshot=_make_snapshot(storages=storages))

    def test_storage_detail_not_repeated_when_table_present(self):
        """页面有存储表格时，面板里不再重复列同样的数字。"""
        page = build_page(self._report([
            _storage("qb_3 / /qb_3/已刮削", 100.0, 0.0, 926.9, True, device="2049:3"),
        ]), 75)
        dumped = str(page)
        # 数字只在表格里出现一次；面板改成指路语
        assert dumped.count("已用 100.0%") == 0
        assert "见下方「存储余量」表格" in dumped

    def test_storage_detail_kept_when_no_table(self):
        """没有存储数据可列表格时，明细必须保留，否则详情页什么都没说。"""
        page = build_page(self._report([]), 75)
        dumped = str(page)
        assert "已用 100.0%" in dumped

    def test_other_alert_details_always_shown(self):
        """非磁盘类告警的明细不受影响——那些数字表格里没有。"""
        report = _make_report(alerts=[
            Alert(kind=AlertKind.TRANSFER_FAILED, level=AlertLevel.WARNING,
                  title="有 2 条整理记录失败", detail="某剧：无法识别季集\n另一剧：字幕缺失",
                  dedupe_key="transfer_failed"),
        ], snapshot=_make_snapshot(storages=[
            _storage("zz / /zz", 10.0, 900.0, 1000.0, False, device="9:9"),
        ]))
        dumped = str(build_page(report, 88))
        assert "某剧：无法识别季集" in dumped
        assert "另一剧：字幕缺失" in dumped

    def test_long_dedupe_key_not_shown(self):
        """去重键是内部实现细节，不该出现在给人看的页面上。"""
        page = build_page(self._report([]), 75)
        dumped = str(page)
        assert "storage_low" not in dumped


class TestFirstScreenCompact:
    """
    首屏不能被说明性内容占满。

    真实截图的教训：结论卡 + 数据可信度提示 + AI 解读三段通栏横幅合计 388px，
    而可用高度约 600px。用户打开详情页想知道「有几件事要做」，结果先读完了
    两段「为什么数据可能不准」，异常列表一个字没露出来。
    """

    def _incomplete_snapshot(self):
        """复刻截图那一次的数据：订阅/整理/下载全 0。"""
        return _make_snapshot(
            subscribe_total=0, subscribe_active=0, subscribe_missing=0,
            missing_episodes=0, download_recent=0, transfer_recent=0,
            transfer_success_rate=None, latest_transfer_at="2026-11-30 10:36:04",
            idle_hours=219.1,
            storages=[_storage("qb_3 / /qb_3", 100.0, 0.0, 926.9, True, device="2049:3")],
        )

    def test_ai_summary_collapsed_into_panel(self):
        """AI 的长段正文折进面板，只留第一句作标题，不铺成通栏横幅。"""
        from plugins.v3.mediabutler.models import Report

        report = Report(
            snapshot=_make_snapshot(),
            alerts=[],
            summary="",
            ai_summary=(
                "整体运行基本正常，但存储空间已严重紧张，健康分75。"
                "优先处理：一是立即清理或扩容已满的 qb_3；二是空间恢复前暂停新下载。"
            ),
        )
        page = build_page(report, 75)
        ai_blocks = [n for n in page if "AI 解读" in str(n)]
        assert ai_blocks, "AI 解读不该消失"
        # 必须是折叠面板而不是 VAlert 通栏
        assert ai_blocks[0]["component"] == "VExpansionPanels"
        # 标题只承载第一句，细节在展开内容里
        dumped = str(ai_blocks[0])
        assert "整体运行基本正常" in dumped
        assert "暂停新下载" in dumped

    def test_incomplete_data_hides_zero_facts(self):
        """数据不可信时不再逐项铺开三行全 0 的参考值。"""
        page = build_page(_make_report(snapshot=self._incomplete_snapshot()), 75)
        dumped = str(page)
        assert "订阅 0 个 · 进行中 0 个" not in dumped
        assert "数据为空" in dumped

    def test_normal_data_still_shows_facts(self):
        """数据正常时参考值照常展示，不能因为压缩首屏把有用信息也吞掉。"""
        page = build_page(_make_report(), 88)
        dumped = str(page)
        assert "订阅 42 个" in dumped
        assert "成功率" in dumped

    def test_warning_and_ai_do_not_contradict(self):
        """
        可信度提示与 AI 解读不能一个说「数据缺失」一个说「运行正常」。

        两条并排出现时，用户会不知道该信哪个。修法是让 AI 也拿到
        「数据不完整」这个信号，而不是指望它自己从全 0 的数字里猜出来。
        """
        from plugins.v3.mediabutler.ai import _situation

        snapshot = self._incomplete_snapshot()
        situation = _situation(snapshot, [])
        assert situation, "数据不完整时必须给模型情境说明"
        assert "不要说「运行正常」" in situation

    def test_prompt_has_no_conflicting_instruction(self):
        """
        模板不能自己写着「没异常就说运行正常」，又靠另一句去否定它。

        两句并存的 prompt 会让模型在「照模板」和「照告知」之间摇摆，
        所以结论交给 _situation 一处决定。
        """
        from plugins.v3.mediabutler.ai import PROMPT_TEMPLATE

        assert "如果没有异常就说明运行正常" not in PROMPT_TEMPLATE
        assert "{situation}" in PROMPT_TEMPLATE

    def test_no_contradiction_prompt_when_data_ok(self):
        """数据正常且有异常时不必插入情境说明，模型照常分析即可。"""
        from plugins.v3.mediabutler.ai import _situation

        alert = Alert(kind=AlertKind.STORAGE_LOW, level=AlertLevel.CRITICAL,
                      title="磁盘不足", detail="qb_3", dedupe_key="storage_low")
        assert _situation(_make_snapshot(), [alert]) == ""
