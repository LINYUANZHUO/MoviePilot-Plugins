"""
影库体检单元测试：用假数据验证判定逻辑与渲染输出。

测试不依赖真实 MoviePilot 运行时，通过注入伪造的快照对象覆盖：
- 阈值判定与去重键
- 健康分计算
- 摘要与查询回答的文本输出
- 配置归一化对非法输入的容错
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace

import pytest

from plugins.v3.mediabutler import MediaButler, normalize_config
from plugins.v3.mediabutler.alerts import AlertRules, health_label, health_score
from plugins.v3.mediabutler.models import AlertLevel, Snapshot
from plugins.v3.mediabutler.page import DEFAULT_CONFIG
from plugins.v3.mediabutler.render import build_query_answer, build_summary


def make_snapshot(**kwargs) -> Snapshot:
    """构造一个默认全正常的快照，用关键字覆盖需要测试的字段。"""
    base = dict(
        collected_at="2026-12-08 09:00:00",
        subscribe_total=10,
        subscribe_active=4,
        subscribe_missing=0,
        missing_episodes=0,
        download_recent=5,
        transfer_recent=10,
        transfer_success_rate=100.0,
        latest_transfer_at="2026-12-08 08:00:00",
        idle_hours=1.0,
    )
    base.update(kwargs)
    return Snapshot(**base)


def default_options(**kwargs):
    """基于默认配置构造判定选项。"""
    opts = dict(DEFAULT_CONFIG)
    opts.update(kwargs)
    return opts


class TestAlertRules:
    """异常判定规则。"""

    def test_no_alerts_when_healthy(self):
        """全正常时不应产生任何告警。"""
        snapshot = make_snapshot()
        assert AlertRules(default_options()).evaluate(snapshot) == []

    def test_zero_idle_hours_actually_disables(self):
        """idle_hours=0 必须真的关闭入库间隔告警。

        旧实现用 `options.get(k) or default`，0 会被当成"未配置"而替换成别的值，
        用户明确填 0 反而失效。
        """
        options = default_options()
        options["idle_hours"] = 0
        rules = AlertRules(options)
        assert rules.idle_hours == 0
        # 构造一个很久没入库的快照，也不应报入库间隔告警
        snapshot = make_snapshot(idle_hours=999.0)
        alerts = rules.evaluate(snapshot)
        assert not [a for a in alerts if a.kind.value == "library_idle"]

    def test_zero_repeat_failures_actually_disables(self):
        """repeat_failures=0 必须真的关闭反复失败升级。"""
        options = default_options()
        options["repeat_failures"] = 0
        rules = AlertRules(options)
        assert rules.repeat_failures == 0

    def test_stalled_days_zero_not_allowed(self):
        """stalled_days 没有"关闭"语义，0 应被抬到最低 1 天而不是保持 0。"""
        options = default_options()
        options["stalled_days"] = 0
        assert AlertRules(options).stalled_days >= 1.0

    def test_storage_low_triggers_critical(self):
        """磁盘使用率超过 95% 应为严重级别。"""
        snapshot = make_snapshot(storages=[
            {"name": "仓库", "percent": 96.5, "free": 30.0, "total": 900.0, "low": True},
        ])
        alerts = AlertRules(default_options()).evaluate(snapshot)
        storage = [a for a in alerts if a.kind.value == "storage_low"]
        assert len(storage) == 1
        assert storage[0].level is AlertLevel.CRITICAL

    def test_storage_warning_between_thresholds(self):
        """介于告警阈值与 95% 之间应是警告而非严重。"""
        snapshot = make_snapshot(storages=[
            {"name": "仓库", "percent": 91.0, "free": 90.0, "total": 1000.0, "low": True},
        ])
        alerts = AlertRules(default_options()).evaluate(snapshot)
        storage = [a for a in alerts if a.kind.value == "storage_low"]
        assert storage and storage[0].level is AlertLevel.WARNING

    def test_storage_disabled(self):
        """关闭磁盘检查后不应产生该告警。"""
        snapshot = make_snapshot(storages=[
            {"name": "仓库", "percent": 99.0, "free": 1.0, "total": 1000.0, "low": True},
        ])
        alerts = AlertRules(default_options(warn_storage=False)).evaluate(snapshot)
        assert not [a for a in alerts if a.kind.value == "storage_low"]

    def test_downloader_down_is_critical(self):
        """下载器不可用会让整条链路停摆，应为严重级别。"""
        snapshot = make_snapshot(downloaders=[
            {"name": "QB", "type": "qbittorrent", "ok": False, "detail": "连接已断开"},
        ])
        alerts = AlertRules(default_options()).evaluate(snapshot)
        down = [a for a in alerts if a.kind.value == "downloader_down"]
        assert len(down) == 1
        assert down[0].level is AlertLevel.CRITICAL
        assert "QB" in down[0].detail

    def test_service_check_disabled(self):
        """关闭服务检查后不应产生连通性告警。"""
        snapshot = make_snapshot(mediaservers=[{"name": "Emby", "ok": False, "detail": "x"}])
        alerts = AlertRules(default_options(warn_service=False)).evaluate(snapshot)
        assert not [a for a in alerts if a.kind.value == "mediaserver_down"]

    def test_transfer_failed_lists_reason(self):
        """整理失败应带上失败原因，便于直接定位。"""
        snapshot = make_snapshot(transfer_success_rate=60.0, transfer_failed=[
            {"title": "沙丘2", "error": "硬链接跨磁盘失败", "path": "/x", "date": "2026-12-08 07:00:00"},
        ])
        alerts = AlertRules(default_options()).evaluate(snapshot)
        failed = [a for a in alerts if a.kind.value == "transfer_failed"]
        assert len(failed) == 1
        assert "硬链接跨磁盘失败" in failed[0].detail
        assert "沙丘2" in failed[0].detail

    def test_repeated_failure_escalates(self):
        """同一媒体反复失败应单独升级为严重。"""
        snapshot = make_snapshot(transfer_failed=[
            {"title": "沙丘2", "error": "e1", "path": "", "date": "2026-12-08 07:00:00"},
            {"title": "沙丘2", "error": "e2", "path": "", "date": "2026-12-08 07:10:00"},
            {"title": "沙丘2", "error": "e3", "path": "", "date": "2026-12-08 07:20:00"},
        ])
        alerts = AlertRules(default_options(repeat_failures=3)).evaluate(snapshot)
        repeated = [a for a in alerts if a.kind.value == "transfer_repeated"]
        assert len(repeated) == 1
        assert repeated[0].level is AlertLevel.CRITICAL
        assert "3 次" in repeated[0].detail

    def test_repeated_failure_disabled(self):
        """反复失败阈值为 0 时不产生该告警。"""
        snapshot = make_snapshot(transfer_failed=[
            {"title": "A", "error": "e", "path": "", "date": "2026-12-08 07:00:00"},
            {"title": "A", "error": "e", "path": "", "date": "2026-12-08 07:10:00"},
        ])
        alerts = AlertRules(default_options(repeat_failures=0)).evaluate(snapshot)
        assert not [a for a in alerts if a.kind.value == "transfer_repeated"]

    def test_stalled_subscription_respects_threshold(self):
        """停滞天数未达阈值时不应告警。"""
        snapshot = make_snapshot(subscribe_stalled=[{"name": "某剧", "state": "R", "days": 3.0, "lack": 2}])
        alerts = AlertRules(default_options(stalled_days=7)).evaluate(snapshot)
        assert not [a for a in alerts if a.kind.value == "subscribe_stalled"]

        alerts = AlertRules(default_options(stalled_days=2)).evaluate(snapshot)
        stalled = [a for a in alerts if a.kind.value == "subscribe_stalled"]
        assert len(stalled) == 1
        assert stalled[0].level is AlertLevel.WARNING

    def test_idle_library_respects_threshold(self):
        """入库停滞达到阈值才告警，阈值为 0 时关闭。"""
        snapshot = make_snapshot(idle_hours=30.0)
        alerts = AlertRules(default_options(idle_hours=24)).evaluate(snapshot)
        assert [a for a in alerts if a.kind.value == "library_idle"]

        alerts = AlertRules(default_options(idle_hours=0)).evaluate(snapshot)
        assert not [a for a in alerts if a.kind.value == "library_idle"]

    def test_alerts_sorted_by_severity(self):
        """严重级别应排在前面，便于正文先读到最要紧的问题。"""
        snapshot = make_snapshot(
            storages=[{"name": "盘", "percent": 99.0, "free": 1.0, "total": 100.0, "low": True}],
            subscribe_missing=3,
            missing_episodes=12,
        )
        alerts = AlertRules(default_options()).evaluate(snapshot)
        levels = [a.level for a in alerts]
        assert levels == sorted(levels, key=lambda x: {AlertLevel.CRITICAL: 0, AlertLevel.WARNING: 1, AlertLevel.INFO: 2}[x])

    def test_dedupe_keys_unique(self):
        """同类告警的 dedupe_key 一致，不同类型必须不同，否则会互相压掉。"""
        snapshot = make_snapshot(
            storages=[{"name": "盘", "percent": 99.0, "free": 1.0, "total": 100.0, "low": True}],
            downloaders=[{"name": "QB", "ok": False, "detail": "x"}],
            subscribe_missing=1,
            missing_episodes=2,
        )
        alerts = AlertRules(default_options()).evaluate(snapshot)
        keys = [a.dedupe_key for a in alerts]
        assert len(keys) == len(set(keys))


class TestSeverityByMagnitude:
    """
    量级决定严重程度：1 个和 20 个不该同样处理。

    磁盘早就做过这个示范（>=95% 从 warning 升 critical）。同一条原则用在
    其它规则上：一次十几条整理失败几乎一定是系统性问题（路径配错、密码过期、
    磁盘满），而零散一两条多为偶发——两者需要的反应时间完全不同。

    优化前这些规则一律是固定级别，健康分也对量级不敏感：20 个订阅停滞和
    1 个订阅停滞扣一样的分。
    """

    def test_many_stalled_escalates_to_critical(self):
        """大面积停滞说明订阅源整体失效，不是个别资源下架。"""
        from plugins.v3.mediabutler.alerts import MANY_STALLED

        stalled = [
            {"name": f"剧{i}", "state": "R", "days": 30.0, "lack": 1}
            for i in range(MANY_STALLED)
        ]
        snapshot = make_snapshot(subscribe_stalled=stalled)
        alerts = AlertRules(default_options()).evaluate(snapshot)
        alert = [a for a in alerts if a.kind.value == "subscribe_stalled"][0]
        assert alert.level is AlertLevel.CRITICAL
        assert "疑似订阅源整体失效" in alert.title

    def test_few_stalled_stays_warning(self):
        """少量停滞是常态，仍是警告而不是严重。"""
        from plugins.v3.mediabutler.alerts import MANY_STALLED

        stalled = [
            {"name": f"剧{i}", "state": "R", "days": 30.0, "lack": 1}
            for i in range(MANY_STALLED - 1)
        ]
        snapshot = make_snapshot(subscribe_stalled=stalled)
        alerts = AlertRules(default_options()).evaluate(snapshot)
        alert = [a for a in alerts if a.kind.value == "subscribe_stalled"][0]
        assert alert.level is AlertLevel.WARNING
        assert "整体失效" not in alert.title

    def test_many_failures_escalates_to_critical(self):
        """一次大量整理失败多为系统性问题。"""
        from plugins.v3.mediabutler.alerts import MANY_FAILED

        failed = [
            {"title": f"片{i}", "error": "权限不足", "path": f"/{i}",
             "date": "2026-12-08 07:00:00"}
            for i in range(MANY_FAILED)
        ]
        snapshot = make_snapshot(transfer_success_rate=0.0, transfer_failed=failed)
        alerts = AlertRules(default_options()).evaluate(snapshot)
        alert = [a for a in alerts if a.kind.value == "transfer_failed"][0]
        assert alert.level is AlertLevel.CRITICAL
        assert "疑似系统性问题" in alert.title

    def test_few_failures_stays_warning(self):
        from plugins.v3.mediabutler.alerts import MANY_FAILED

        failed = [
            {"title": f"片{i}", "error": "权限不足", "path": f"/{i}",
             "date": "2026-12-08 07:00:00"}
            for i in range(MANY_FAILED - 1)
        ]
        snapshot = make_snapshot(transfer_success_rate=0.0, transfer_failed=failed)
        alerts = AlertRules(default_options()).evaluate(snapshot)
        alert = [a for a in alerts if a.kind.value == "transfer_failed"][0]
        assert alert.level is AlertLevel.WARNING
        assert "系统性" not in alert.title

    def test_large_missing_escalates_from_info(self):
        """缺集本身是常态，缺口大到一定程度才值得提醒。"""
        from plugins.v3.mediabutler.alerts import MANY_MISSING

        few = AlertRules(default_options()).evaluate(
            make_snapshot(subscribe_missing=2, missing_episodes=3)
        )
        assert [a for a in few if a.kind.value == "subscribe_missing"][0].level is AlertLevel.INFO

        many = AlertRules(default_options()).evaluate(
            make_snapshot(subscribe_missing=8, missing_episodes=MANY_MISSING)
        )
        alert = [a for a in many if a.kind.value == "subscribe_missing"][0]
        assert alert.level is AlertLevel.WARNING
        assert "缺口偏大" in alert.title

    def test_score_sensitive_to_magnitude(self):
        """
        健康分必须随量级变化。

        同等类型的问题，1 个和 20 个扣同样的分，等于告诉用户「处理一个就够了」。
        """
        one = AlertRules(default_options()).evaluate(make_snapshot(
            subscribe_stalled=[{"name": "剧", "state": "R", "days": 30.0, "lack": 1}],
        ))
        many = AlertRules(default_options()).evaluate(make_snapshot(
            subscribe_stalled=[
                {"name": f"剧{i}", "state": "R", "days": 30.0, "lack": 1}
                for i in range(20)
            ],
        ))
        snapshot = make_snapshot()
        assert health_score(snapshot, many) < health_score(snapshot, one)

    def test_thresholds_are_ordered(self):
        """量级阈值必须大于「少量」区间，否则小问题也被当系统性故障。"""
        from plugins.v3.mediabutler.alerts import MANY_FAILED, MANY_MISSING, MANY_STALLED

        assert MANY_STALLED >= 3
        assert MANY_FAILED >= 3
        assert MANY_MISSING >= 3



class TestHealthScore:
    """健康分计算。"""

    def test_perfect_when_healthy(self):
        """无异常且无采集错误时满分。"""
        assert health_score(make_snapshot(), []) == 100

    def test_critical_penalty_larger(self):
        """严重告警扣分应明显大于提示。"""
        snapshot = make_snapshot()
        rules = AlertRules(default_options())
        critical = rules.evaluate(make_snapshot(
            downloaders=[{"name": "QB", "ok": False, "detail": "x"}],
        ))
        info = rules.evaluate(make_snapshot(subscribe_missing=1, missing_episodes=1))
        assert health_score(snapshot, critical) < health_score(snapshot, info)

    def test_collect_errors_reduce_score(self):
        """采集错误说明数据不完整，应降低可信度。"""
        clean = health_score(make_snapshot(), [])
        dirty = health_score(make_snapshot(errors=["订阅读取失败", "整理读取失败"]), [])
        assert dirty < clean

    def test_score_bounded(self):
        """大量异常时不得出现负分。"""
        snapshot = make_snapshot(
            storages=[{"name": "盘", "percent": 99.0, "free": 1.0, "total": 100.0, "low": True}],
            downloaders=[{"name": "QB", "ok": False, "detail": "x"}],
            mediaservers=[{"name": "Emby", "ok": False, "detail": "x"}],
            transfer_failed=[{"title": "A", "error": "e", "path": "", "date": "2026-12-08 07:00:00"}],
            idle_hours=100.0,
            subscribe_missing=5,
            missing_episodes=20,
            errors=["e1", "e2", "e3", "e4", "e5"],
        )
        alerts = AlertRules(default_options(idle_hours=24)).evaluate(snapshot)
        score = health_score(snapshot, alerts)
        assert 0 <= score <= 100

    def test_incomplete_data_capped(self):
        """
        三项指标全为 0 时不能给满分。

        这种情形通常意味着数据源读不到，而「100 分 · 运行良好」会让用户以为
        一切安好——实际上我们什么都没看到。这类「假的好消息」比报错更伤信任。
        封顶到 60 是为了让分数与页面上「数据可能不完整」的警告保持同一口径。
        """
        empty = make_snapshot(
            subscribe_total=0, subscribe_active=0, subscribe_missing=0,
            missing_episodes=0, transfer_recent=0, download_recent=0,
            transfer_success_rate=None, latest_transfer_at=None, idle_hours=None,
        )
        assert health_score(empty, []) <= 60

    def test_incomplete_does_not_zero_out(self):
        """
        数据不完整时只封顶、不归零。

        磁盘余量这类指标即使订阅查询全挂也是真的，判 0 分等于把已知的真实问题
        也一起否定了。所以留一个下限区间，让用户知道"有些能看、有些看不到"。
        """
        empty = make_snapshot(
            subscribe_total=0, subscribe_active=0, subscribe_missing=0,
            missing_episodes=0, transfer_recent=0, download_recent=0,
            transfer_success_rate=None, latest_transfer_at=None, idle_hours=None,
        )
        assert health_score(empty, []) >= 40

    def test_partial_data_not_capped(self):
        """只要有一项指标非 0，就不算数据缺失，分数照常按告警扣。"""
        assert health_score(make_snapshot(subscribe_total=1, subscribe_active=1), []) == 100

    def test_all_zero_with_errors_also_capped(self):
        """
        三项全为 0 **且带有采集错误**时同样要封顶，而且不能比无错误时更乐观。

        这是真实缺陷：健康分原先复用 ``data_is_incomplete``，而那个判据要求
        ``not snapshot.errors``——它的语义是「有显式错误时由错误提示负责，
        不必再重复说数据可能不完整」，对**页面提示**是对的，对**打分**正好相反。

        实测旧行为：三类数据全读不到、采集报了 1 个错，健康分 97「运行良好」；
        而一个错都不报、数据同样为空时反而是 60 分「存在明显问题」。
        也就是说「读数据真的失败了」比「读到了但库里是空的」得分更高，
        最该警惕的情形给出了最乐观的结论。
        """
        empty = make_snapshot(
            subscribe_total=0, subscribe_active=0, subscribe_missing=0,
            missing_episodes=0, transfer_recent=0, download_recent=0,
            transfer_success_rate=None, latest_transfer_at=None, idle_hours=None,
        )
        broken = empty.model_copy(update={"errors": ["订阅列表读取不完整：TimeoutError"]})
        assert health_score(broken, []) <= 60, (
            f"采集失败却给出 {health_score(broken, [])} 分，"
            f"而无错误同样空数据是 {health_score(empty, [])} 分——判据反了"
        )
        assert health_label(health_score(broken, [])) != "运行良好"
        assert health_score(broken, []) <= health_score(empty, [])

    @pytest.mark.parametrize("score,expected", [
        (100, "运行良好"), (95, "运行良好"), (80, "基本正常，有需关注项"),
        (70, "基本正常，有需关注项"), (60, "存在明显问题"), (30, "需要立即处理"),
    ])
    def test_health_label_boundaries(self, score, expected):
        """状态文案在边界值上必须与分数一致。"""
        assert health_label(score) == expected


class TestRender:
    """文本渲染。"""

    def test_summary_contains_key_numbers(self):
        """摘要必须包含订阅、整理与健康分，用户才能一眼判断状况。"""
        snapshot = make_snapshot(subscribe_total=42, transfer_recent=7, transfer_success_rate=85.7)
        text = build_summary(snapshot, [], 100)
        assert "42" in text and "7" in text and "85.7" in text
        assert "100/100" in text

    def test_summary_lists_alerts(self):
        """有异常时摘要必须列出异常及数量。"""
        snapshot = make_snapshot(downloaders=[{"name": "QB", "ok": False, "detail": "连接已断开"}])
        alerts = AlertRules(default_options()).evaluate(snapshot)
        text = build_summary(snapshot, alerts, 75)
        assert "异常 1 项" in text
        assert "下载器" in text

    def test_summary_truncates_long_alert_list(self):
        """告警过多时截断并说明剩余数量，避免正文无限增长。"""
        snapshot = make_snapshot(
            storages=[{"name": "盘", "percent": 99.0, "free": 1.0, "total": 100.0, "low": True}],
            downloaders=[{"name": "QB", "ok": False, "detail": "x"}],
            mediaservers=[{"name": "Emby", "ok": False, "detail": "x"}],
            transfer_failed=[{"title": "A", "error": "e", "path": "", "date": "d"}],
            idle_hours=100.0,
            subscribe_missing=1,
            missing_episodes=2,
        )
        alerts = AlertRules(default_options(idle_hours=24)).evaluate(snapshot)
        text = build_summary(snapshot, alerts, 40, max_alerts=2)
        assert "另有" in text

    def test_summary_reports_collect_errors(self):
        """采集不完整必须显式告知，否则用户会误以为数据可信。"""
        snapshot = make_snapshot(errors=["媒体服务器探测失败：TimeoutError"])
        text = build_summary(snapshot, [], 91)
        assert "采集提示" in text and "TimeoutError" in text

    def test_query_alert_scope(self):
        """alert 范围只回答异常，不输出完整概览。"""
        snapshot = make_snapshot()
        text = build_query_answer(snapshot, [], 100, "alert")
        assert "没有发现异常" in text

    def test_query_storage_scope(self):
        """storage 范围只回答磁盘余量。"""
        snapshot = make_snapshot(storages=[
            {"name": "仓库", "percent": 88.0, "free": 120.0, "total": 1000.0, "low": False},
        ])
        text = build_query_answer(snapshot, [], 100, "storage")
        assert "仓库" in text and "88.0" in text and "120.0" in text

    def test_query_storage_empty(self):
        """没有本地目录时应给出明确说明而非空白。"""
        text = build_query_answer(make_snapshot(), [], 100, "storage")
        assert "网盘" in text

    def test_query_overview_includes_trend(self):
        """
        概览要说明与上次相比的变化。

        用户问「最近怎么样」时，孤零零一句「62 分」没有信息量：
        它可能是长期如此，也可能是刚从 95 掉下来，处置方向完全不同。
        """
        text = build_query_answer(
            make_snapshot(), [], 62, "overview",
            trend={"delta": -33, "average": 88.0, "count": 5},
        )
        assert "趋势" in text
        assert "比上次低 33 分" in text

    # ----------------------------------------------------------------
    # 多行 detail 的缩进
    #
    # 纯文本渠道（微信、Telegram、邮件）没有缩进层级也没有项目符号，
    # 缩进是唯一的从属信号。只给首行加前缀时，后续明细会顶格显示，
    # 读者会把它们当成另一条独立的告警——`[注意]` 那条甚至会看起来
    # 像是上一条的子项。这个缺陷只影响通知正文，页面走的是组件树，
    # 所以界面截图完全看不出来。
    # ----------------------------------------------------------------

    def test_every_detail_row_is_indented(self):
        """多行 detail 的每一行都要缩进，不能只有第一行。"""
        snapshot = make_snapshot(
            transfer_failed=[
                {"title": f"剧{i}", "error": "权限拒绝"} for i in range(3)
            ],
            transfer_recent=3,
        )
        alerts = AlertRules(default_options()).evaluate(snapshot)
        text = build_summary(snapshot, alerts, 55)
        rows = [r for r in text.split("\n") if "权限拒绝" in r]
        assert len(rows) == 3, "三条失败明细都应该出现"
        assert all(r.startswith("    ") for r in rows), (
            "每条明细都要缩进；顶格会让读者以为它是独立的一条告警。\n"
            + "\n".join(text.split("\n")[:20])
        )

    def test_alert_to_line_indents_all_rows(self):
        """
        ``Alert.to_line`` 本身要逐行缩进，与 ``build_summary`` 无关。

        单独测这一层：``build_query_answer``、通知正文都直接调它，
        在 to_line 里修一次比在每个调用点各补一次可靠。
        """
        snapshot = make_snapshot(
            subscribe_stalled=[
                {"name": f"剧集{i}", "days": 10 + i, "lack": 3} for i in range(4)
            ],
        )
        alerts = AlertRules(default_options()).evaluate(snapshot)
        assert alerts, "应至少判定出一条停滞告警"
        line = alerts[0].to_line()
        rows = line.split("\n")
        assert len(rows) > 1, "detail 是多行，应展开成多行"
        assert rows[0].startswith("[")
        assert all(r.startswith("    ") for r in rows[1:]), (
            "标题之后的每一行都要缩进，包括「另有 N 条未列出」"
        )

    def test_to_line_without_detail_is_single_line(self):
        """没有 detail 时不应留下空缩进行。"""
        from plugins.v3.mediabutler.models import Alert, AlertKind, AlertLevel

        alert = Alert(
            kind=AlertKind.LIBRARY_IDLE,
            level=AlertLevel.WARNING,
            title="已 30 小时没有新的入库",
            detail="",
        )
        line = alert.to_line()
        assert line.count("\n") == 0
        assert line.strip() == line

    def test_to_line_drops_blank_detail_rows(self):
        """
        detail 里的空行要被丢掉，不能留下只有缩进的空行。

        采集侧拼接明细时偶尔会带出尾随空行，渲染成「    」看起来像
        排版出错，而且在纯文本渠道里会吃掉消息之间本就不多的行距。
        """
        from plugins.v3.mediabutler.models import Alert, AlertKind, AlertLevel

        alert = Alert(
            kind=AlertKind.TRANSFER_FAILED,
            level=AlertLevel.WARNING,
            title="有 2 条整理记录失败",
            detail="剧A：权限拒绝\n\n剧B：路径不存在\n",
        )
        rows = alert.to_line().split("\n")
        assert rows[0].startswith("[")
        assert len(rows) == 3, f"两条明细，不该出现空缩进行：{rows!r}"
        assert all(r.startswith("    ") and r.strip() for r in rows[1:])

    def test_query_overview_without_trend(self):
        """历史不足时不提趋势，避免误报「持平」。"""
        text = build_query_answer(make_snapshot(), [], 85, "overview",
                                  trend={"delta": None, "average": None, "count": 1})
        assert "趋势" not in text

    def test_query_alert_scope_ignores_trend(self):
        """alert 范围只讲异常，不混入趋势——用户问的是「哪里出问题了」。"""
        text = build_query_answer(
            make_snapshot(), [], 62, "alert",
            trend={"delta": -33, "average": 88.0, "count": 5},
        )
        assert "趋势" not in text



class TestPage:
    """页面与配置契约（Vuetify JSON 模式）。"""

    @staticmethod
    def _bare_plugin(config=None):
        """
        构造一个不做初始化的插件实例。

        get_page / get_form / get_dashboard 只读 self._config 与 self._report，
        不碰数据库与数据目录；走 init_plugin 会去读 report.json，
        反而需要搭建一堆环境。
        """
        plugin = MediaButler.__new__(MediaButler)
        plugin._config = normalize_config(config)
        # _enabled 由 init_plugin 从配置算出来，_bare_plugin 绕过了它，得自己同步
        plugin._enabled = bool(plugin._config["enabled"])
        plugin._report = None
        return plugin

    def test_page_has_content_in_json_mode(self):
        """
        JSON 模式下 get_page 必须返回非空元素。

        0.0.7~0.0.11 是 Vue 模式，那时这里必须返回空列表（详情页在远程组件里）。
        0.0.12 改回 JSON 后若还留着空列表，详情弹窗就是一片空白。
        """
        page = self._bare_plugin({"enabled": True}).get_page()
        assert page, "JSON 模式下 get_page 返回空列表会让详情页空白"
        assert all("component" in node for node in page)

    def test_page_shows_disabled_hint_when_off(self):
        """未启用时不能给空页，要提示去设置里开。"""
        page = self._bare_plugin({"enabled": False}).get_page()
        assert page
        text = " ".join(
            str(node.get("props", {}).get(k, ""))
            for node in page for k in ("text", "title")
        )
        assert "未启用" in text

    def test_form_returns_schema_with_model(self):
        """
        JSON 模式下 get_form 必须返回真实 schema 与完整 model。

        0.0.7~0.0.11 时返回 `([], 配置)`——空 schema 是宿主加载联邦
        './Config' 的开关。现在没有联邦组件了，空 schema 只会让设置弹窗
        变成一片空白。
        """
        schema, model = self._bare_plugin({"enabled": True, "cron": "0 6 * * *"}).get_form()
        assert schema, "JSON 模式下 schema 不能为空"
        assert model["cron"] == "0 6 * * *", "model 必须是用户已保存的配置，不是默认值"
        assert set(DEFAULT_CONFIG) <= set(model), "model 缺键会让保存时该键回退成 None"

    def test_default_config_has_all_keys(self):
        """默认配置必须覆盖所有判定相关的开关。"""
        for key in ("enabled", "notify", "cron", "use_ai", "warn_storage", "storage_warn_percent"):
            assert key in DEFAULT_CONFIG

    def test_dashboard_elements_are_populated(self):
        """
        仪表盘 elements 必须有内容。

        宿主前端 DashboardElement.vue 只在 render_mode 为 vuetify 时渲染
        elements；0.0.7~0.0.11 的 Vue 模式里它改去 loadRemoteComponent，
        elements 一个都不读，所以当时必须返回空列表。现在反过来：必须非空。
        """
        plugin = self._bare_plugin({"enabled": True})
        cols, attrs, elements = plugin.get_dashboard("main")
        assert isinstance(cols, dict) and "cols" in cols, "布局列数仍要给出"
        assert isinstance(attrs, dict), "attrs 是卡片外壳的来源，不能省"
        assert elements, "JSON 模式下 elements 为空会让卡片显示成空白"
        assert all("component" in node for node in elements)

    def test_dashboard_attrs_carry_title_for_host(self):
        """标题与刷新间隔通过 attrs 交给宿主，卡片外壳由宿主绘制。"""
        plugin = self._bare_plugin({"enabled": True})
        _, attrs, _ = plugin.get_dashboard("main")
        assert attrs.get("title"), "attrs.title 是卡片标题来源"
        assert "refresh" in attrs


class TestConfigNormalization:
    """配置归一化。"""

    def test_string_numbers_converted(self):
        """表单提交的数字是字符串，必须转成 int 才能比较。"""
        from plugins.v3.mediabutler import normalize_config

        cfg = normalize_config({
            "enabled": True, "window_hours": "48", "stalled_days": "3",
            "repeat_failures": "5", "storage_warn_percent": "85",
        })
        assert cfg["window_hours"] == 48
        assert cfg["stalled_days"] == 3
        assert cfg["repeat_failures"] == 5
        assert cfg["storage_warn_percent"] == 85

    def test_invalid_numbers_fallback(self):
        """非法数字不能抛异常，应回落默认值。"""
        from plugins.v3.mediabutler import normalize_config

        cfg = normalize_config({"window_hours": "abc", "storage_warn_percent": None})
        assert cfg["window_hours"] == 24
        assert cfg["storage_warn_percent"] == 90

    def test_thresholds_clamped(self):
        """越界的阈值必须夹紧，防止出现负数窗口或 200% 阈值。"""
        from plugins.v3.mediabutler import normalize_config

        cfg = normalize_config({"window_hours": 0, "storage_warn_percent": 500})
        assert cfg["window_hours"] >= 1
        assert cfg["storage_warn_percent"] <= 100

    def test_negative_threshold_falls_back_not_zero(self):
        """负数阈值必须回落默认值，不能静默变成 0。

        0 在这些阈值上意味着"任何情况都算异常"（例如 stalled_days=0 会让所有
        一天没动的订阅都报警），比回落默认值危险得多。
        """
        from plugins.v3.mediabutler import normalize_config

        cfg = normalize_config({
            "window_hours": "-5", "stalled_days": "-3", "repeat_failures": "-1",
        })
        assert cfg["window_hours"] == 24
        assert cfg["stalled_days"] == 7
        assert cfg["repeat_failures"] == 3

    def test_zero_means_disabled_where_supported(self):
        """idle_hours / repeat_failures 的 0 是合法值，表示不检测，必须保留。"""
        from plugins.v3.mediabutler import normalize_config

        cfg = normalize_config({"idle_hours": "0", "repeat_failures": 0})
        assert cfg["idle_hours"] == 0
        assert cfg["repeat_failures"] == 0

    def test_empty_cron_falls_back(self):
        """空 cron 会取默认值，否则宿主无法注册定时任务。"""
        from plugins.v3.mediabutler import normalize_config

        assert normalize_config({"cron": "  "})["cron"] == DEFAULT_CONFIG["cron"]

    def test_unknown_keys_ignored(self):
        """未知字段不应污染配置，避免旧版本残留配置带进来。"""
        from plugins.v3.mediabutler import normalize_config

        cfg = normalize_config({"enabled": True, "obsolete_key": "x"})
        assert "obsolete_key" not in cfg


class TestReportRoundTrip:
    """结果序列化。"""

    def test_report_serializes_and_restores(self):
        """巡检结果写入磁盘再读出必须一致，否则重启后详情页会丢数据。"""
        from plugins.v3.mediabutler import Report

        snapshot = make_snapshot(storages=[
            {"name": "仓库", "percent": 91.5, "free": 85.0, "total": 1000.0, "low": True},
        ])
        alerts = AlertRules(default_options()).evaluate(snapshot)
        report = Report(snapshot=snapshot, alerts=alerts, summary=build_summary(snapshot, alerts, 88))

        restored = Report.model_validate(report.model_dump(mode="json"))
        assert restored.snapshot.subscribe_total == snapshot.subscribe_total
        assert len(restored.alerts) == len(alerts)
        assert restored.alerts[0].level is alerts[0].level
        assert restored.summary == report.summary


class TestPushDedupe:
    """
    推送时的去重行为。

    宿主的 ``dedupe_key`` 是死字段（``grep -rn "dedupe_key" app/`` 零命中），
    重复通知完全靠插件自己压，所以这里必须逐项钉住——包括「什么时候故意不压」。
    """

    def _plugin(self, tmp_path, config=None):
        """
        构造一个能推送的插件实例。

        数据目录指到临时目录：``_push`` 要读写去重状态文件，
        真去碰插件数据目录会污染开发机。
        """
        plugin = MediaButler.__new__(MediaButler)
        plugin._config = normalize_config({"enabled": True, **(config or {})})
        plugin._enabled = True
        plugin._report = None
        plugin._running = False
        plugin._lock = __import__("threading").Lock()
        plugin.get_data_path = lambda: tmp_path
        return plugin

    def _report(self, alerts=None):
        """构造一份带指定异常的巡检结果。"""
        from plugins.v3.mediabutler import Report

        snapshot = make_snapshot()
        return Report(
            snapshot=snapshot,
            alerts=list(alerts or []),
            summary=build_summary(snapshot, list(alerts or []), 90),
        )

    def _disk_alert(self, level=AlertLevel.WARNING):
        """一条磁盘告急异常。"""
        from plugins.v3.mediabutler.models import Alert, AlertKind

        return Alert(
            kind=AlertKind.STORAGE_LOW,
            level=level,
            title="1 块磁盘剩余空间不足",
            detail="仓库：已用 92%",
            dedupe_key="storage_low",
        )

    def test_second_identical_push_is_suppressed(self, tmp_path):
        """
        同一异常在冷却期内只推一次。

        优化前的行为是每次巡检都发——磁盘 92% 持续一周就是 7 条一模一样的通知。
        """
        sent = []
        plugin = self._plugin(tmp_path)
        plugin.post_message = lambda **kwargs: sent.append(kwargs)

        assert plugin._push(self._report([self._disk_alert()]), 75) is True
        assert plugin._push(self._report([self._disk_alert()]), 75) is False
        assert len(sent) == 1, "第二次推送应被冷却压掉"

    def test_critical_escalation_is_pushed(self, tmp_path):
        """冷却期内级别恶化必须立刻推，这是「变化」不是「重复」。"""
        sent = []
        plugin = self._plugin(tmp_path)
        plugin.post_message = lambda **kwargs: sent.append(kwargs)

        plugin._push(self._report([self._disk_alert(AlertLevel.WARNING)]), 75)
        plugin._push(self._report([self._disk_alert(AlertLevel.CRITICAL)]), 50)
        assert len(sent) == 2

    def test_cooldown_zero_pushes_every_time(self, tmp_path):
        """用户把冷却设为 0 就是要求每次都发。"""
        sent = []
        plugin = self._plugin(tmp_path, {"notify_cooldown_hours": 0})
        plugin.post_message = lambda **kwargs: sent.append(kwargs)

        for _ in range(3):
            plugin._push(self._report([self._disk_alert()]), 75)
        assert len(sent) == 3

    def test_force_ignores_cooldown(self, tmp_path):
        """
        手动触发（``force=True``）必须跳过冷却。

        用户此刻点名要结果，还拿「12 小时内说过了」去挡他，等于不回应。
        """
        sent = []
        plugin = self._plugin(tmp_path)
        plugin.post_message = lambda **kwargs: sent.append(kwargs)

        plugin._push(self._report([self._disk_alert()]), 75)
        plugin._push(self._report([self._disk_alert()]), 75, force=True)
        assert len(sent) == 2

    def test_title_counts_only_pushed_alerts(self, tmp_path):
        """
        标题里的异常数必须是真正发出去的条数。

        说「3 项异常」却只列 1 条，用户会以为通知被截断或漏报了。
        """
        from plugins.v3.mediabutler.models import Alert, AlertKind

        sent = []
        plugin = self._plugin(tmp_path)
        plugin.post_message = lambda **kwargs: sent.append(kwargs)

        idle = Alert(kind=AlertKind.LIBRARY_IDLE, level=AlertLevel.WARNING,
                     title="已 30 小时没有新的入库", dedupe_key="library_idle")
        plugin._push(self._report([self._disk_alert()]), 75)       # 先占住 storage_low
        plugin._push(self._report([self._disk_alert(), idle]), 60)  # 只有 idle 是新的

        assert "（1 项异常）" in sent[-1]["title"], "标题应只数这次发出去的"
        assert "storage_low" not in str(sent[-1].get("rich_content") or "")

    def test_suppressed_count_mentioned(self, tmp_path):
        """被压下的条数要在正文里说明，否则用户看到异常数变少会以为好转了。"""
        sent = []
        plugin = self._plugin(tmp_path)
        plugin.post_message = lambda **kwargs: sent.append(kwargs)

        from plugins.v3.mediabutler.models import Alert, AlertKind

        idle = Alert(kind=AlertKind.LIBRARY_IDLE, level=AlertLevel.WARNING,
                     title="已 30 小时没有新的入库", dedupe_key="library_idle")
        plugin._push(self._report([self._disk_alert()]), 75)
        plugin._push(self._report([self._disk_alert(), idle]), 60)

        assert "未重复推送" in sent[-1]["text"]

    def test_no_alerts_still_pushes(self, tmp_path):
        """没有异常时（关了「仅异常时通知」）照常发，不受去重影响。"""
        sent = []
        plugin = self._plugin(tmp_path, {"only_when_abnormal": False})
        plugin.post_message = lambda **kwargs: sent.append(kwargs)

        assert plugin._push(self._report([]), 100) is True
        assert len(sent) == 1

    def test_push_failure_returns_false(self, tmp_path):
        """发送抛异常时返回 False，不能向上传播打断巡检。"""
        plugin = self._plugin(tmp_path)

        def boom(**kwargs):
            raise RuntimeError("渠道不可用")

        plugin.post_message = boom
        assert plugin._push(self._report([self._disk_alert()]), 75) is False

    def test_send_failure_does_not_consume_cooldown(self, tmp_path):
        """
        发送失败**不能**消耗冷却窗口。

        这是真踩到的 bug：原先 ``state.dump()`` 在 ``post_message`` **之前**，
        于是渠道临时故障一次之后，冷却时间戳已经落盘，用户一条提醒都没收到，
        接下来 12 小时里这项异常还被当成「已经通知过」继续压下去——同一件事
        漏报两次，而漏报的正是最该预警的那次。

        改法是只在 ``post_message`` 成功返回后才写盘：失败就等于没发过。
        """
        sent = []
        plugin = self._plugin(tmp_path)

        def boom(**kwargs):
            raise RuntimeError("渠道不可用")

        plugin.post_message = boom
        assert plugin._push(self._report([self._disk_alert()]), 75) is False

        # 渠道恢复后，同一条异常必须还能发出去
        plugin.post_message = lambda **kwargs: sent.append(kwargs)
        assert plugin._push(self._report([self._disk_alert()]), 75) is True, (
            "上次发送失败，本次必须补发；返回 False 说明失败被当成已通知"
        )
        assert len(sent) == 1

    def test_suppressed_check_still_persists_cleanup(self, tmp_path):
        """
        全被冷却压下时仍要把状态写回。

        ``decide`` 会顺手删掉「本次已不存在」的 key，不写回的话问题重现时
        会被误判成仍在冷却而漏报。所以「不发消息」这条分支也必须落盘——
        但不能落成「已通知」。
        """
        sent = []
        plugin = self._plugin(tmp_path)
        plugin.post_message = lambda **kwargs: sent.append(kwargs)
        plugin._push(self._report([self._disk_alert()]), 75)
        assert len(sent) == 1

        state_file = tmp_path / "notify_state.json"
        assert state_file.exists()
        before = state_file.read_text(encoding="utf-8")

        # 冷却期内重跑：不发消息，但状态文件仍应存在
        assert plugin._push(self._report([self._disk_alert()]), 75) is False
        assert len(sent) == 1
        after = state_file.read_text(encoding="utf-8")
        assert after == before, "被压下时不该刷新通知时间戳"

    def test_state_survives_reload(self, tmp_path):
        """
        去重状态要落盘。

        否则每次重启 MoviePilot 都清一次冷却，一天重启几次就发几次。
        """
        sent = []
        plugin = self._plugin(tmp_path)
        plugin.post_message = lambda **kwargs: sent.append(kwargs)
        plugin._push(self._report([self._disk_alert()]), 75)

        assert (tmp_path / "notify_state.json").exists()

        fresh = self._plugin(tmp_path)
        fresh.post_message = lambda **kwargs: sent.append(kwargs)
        assert fresh._push(self._report([self._disk_alert()]), 75) is False
        assert len(sent) == 1, "重启后仍应记得上次已通知过"



class TestChannelParity:
    """
    两个通知渠道列出的告警条数必须一致。

    真实缺陷：``build_summary`` 默认 ``max_alerts=6``，``build_rich_content``
    里写死 ``alerts[:8]``。10 项异常时，支持富文本的渠道（Telegram、企业微信卡片）
    看到 8 条，不支持富文本的渠道（纯文本 SMS、部分 Webhook）看到 6 条。
    同一个插件只因为用户配了不同渠道，结论范围就不一样——这是最难被发现的
    一类不一致：两边看起来都「正常工作」，只有并排比较才看得出来。
    """

    def _alerts(self, count):
        from plugins.v3.mediabutler.models import Alert, AlertKind, AlertLevel

        return [
            Alert(kind=AlertKind.TRANSFER_FAILED, level=AlertLevel.WARNING,
                  title=f"失败案例{i}", detail="x", dedupe_key=f"k{i}")
            for i in range(count)
        ]

    def test_both_channels_list_same_count(self):
        """10 项异常时，两条渠道列出的条数必须相同。"""
        from plugins.v3.mediabutler.models import Snapshot
        from plugins.v3.mediabutler.render import build_rich_content, build_summary

        alerts = self._alerts(10)
        snapshot = Snapshot(collected_at="2026-12-10 10:00:00", subscribe_total=1)

        text = build_summary(snapshot, alerts, 40)
        rich = build_rich_content(snapshot, alerts, 40)

        titles = [a.title for a in alerts]
        text_count = sum(1 for t in titles if f"] {t}" in text)
        rich_count = sum(
            1 for t in titles if any(t in (b.title or "") for b in rich.blocks)
        )
        assert text_count == rich_count, (
            f"纯文本列出 {text_count} 条，富文本列出 {rich_count} 条——"
            f"同一份数据在两个渠道范围不同"
        )

    def test_both_channels_share_one_limit_constant(self):
        """
        上限必须来自同一个常量，不能一处默认参数、一处字面量。

        用「默认参数值」而不是检查源码字符串来断言：源码里出现
        ``alerts[:6]`` 也可能只是恰好写成 6，真正要锁的是
        ``build_summary`` 的默认值就取自这个常量。这样有人只改其中一个数字时，
        这条会挂，而不是靠肉眼比对两处。
        """
        from plugins.v3.mediabutler import render

        assert hasattr(render, "DEFAULT_MAX_ALERTS"), (
            "两处上限应共用 render.DEFAULT_MAX_ALERTS，而不是各自写数字"
        )
        default = inspect.signature(render.build_summary).parameters["max_alerts"].default
        assert default == render.DEFAULT_MAX_ALERTS, (
            f"build_summary 的 max_alerts 默认值是 {default}，"
            f"而共用常量是 {render.DEFAULT_MAX_ALERTS}"
        )

    def test_rich_channel_truncates_at_the_shared_limit(self):
        """富文本渠道的实际截断位置必须等于共用常量。"""
        from plugins.v3.mediabutler.models import Snapshot
        from plugins.v3.mediabutler.render import DEFAULT_MAX_ALERTS, build_rich_content

        limit = DEFAULT_MAX_ALERTS
        alerts = self._alerts(limit + 3)
        snapshot = Snapshot(collected_at="2026-12-10 10:00:00", subscribe_total=1)
        rich = build_rich_content(snapshot, alerts, 40)
        titles = [a.title for a in alerts]
        listed = [t for t in titles if any(t in (b.title or "") for b in rich.blocks)]
        assert len(listed) == limit, (
            f"富文本列出 {len(listed)} 条，共用上限是 {limit} 条"
        )
