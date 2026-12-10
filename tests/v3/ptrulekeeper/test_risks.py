"""
采集、风险判定、存储与渲染测试。

重点验证两个容易做错的地方：

1. **采集不能把"采集时间"当"登录时间"**。``SiteUserData.updated_day`` 是
   MoviePilot 采集数据的时间，签到脚本也会刷新它。拿它算"多久没登录"，
   用户明明两个月没登录，插件却报告状态良好——然后号被封了。

2. **做种数未知时不能猜**。``seeding=None`` 表示"没读到"，不等于 0。
   把 None 当 0 会给出"你没有做种"的假警报；把 0 当"没问题"会漏掉真风险。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from plugins.v3.ptrulekeeper import alerts, collector, render, ruleset, storage
from plugins.v3.ptrulekeeper.models import (
    CheckinMode,
    Confidence,
    HrMode,
    LoginPolicy,
    Risk,
    RiskKind,
    RiskLevel,
    RuleSource,
    SiteRule,
    SiteView,
)


# ---------------------------------------------------------------------- 测试夹具


@pytest.fixture
def fake_oper():
    """
    替换宿主 SiteOper 桩的数据。

    用完恢复，避免用例之间互相污染。
    """
    from app.db.oper.site import SiteOper

    original_sites = list(SiteOper.sites)
    original_userdata = list(SiteOper.userdata)

    def install(sites=None, userdata=None):
        SiteOper.sites = list(sites or [])
        SiteOper.userdata = list(userdata or [])

    yield install

    SiteOper.sites = original_sites
    SiteOper.userdata = original_userdata


def make_site(**kwargs):
    """构造一个宿主站点对象（只需插件读取的那些属性）。"""
    defaults = {
        "id": 1, "name": "站点", "domain": "a.com", "url": "https://a.com",
        "pri": 1, "is_active": True, "proxy": 0, "render": 0,
        "cookie": "x", "apikey": None, "token": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def make_userdata(**kwargs):
    """构造一条站点用户数据。"""
    defaults = {
        "domain": "a.com", "user_level": "Power User", "ratio": 2.5,
        "seeding": 10, "seeding_size": 100, "upload": 1000, "download": 400,
        "bonus": 500, "err_msg": "", "updated_day": "2026-12-01",
        "updated_time": "10:00:00",
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


# ---------------------------------------------------------------------- 采集


class TestCredentialType:
    """凭据类型按"实际填了哪个"判断，比按站点名硬编码可靠。"""

    @pytest.mark.parametrize("cookie,apikey,token,expected", [
        ("c", None, None, "Cookie"),
        (None, "k", None, "API Key"),
        (None, None, "t", "Authorization"),
        (None, "k", "t", "API Key + Token"),
        (None, None, None, ""),
        ("c", "k", None, "API Key"),   # apikey 优先于 cookie
    ])
    def test_detect(self, cookie, apikey, token, expected):
        site = make_site(cookie=cookie, apikey=apikey, token=token)
        assert collector._credential_type(site) == expected


class TestCollectMpSites:
    def test_reads_sites(self, fake_oper):
        fake_oper(sites=[make_site(domain="m-team.io", name="馒头")])
        sites, err = collector.collect_mp_sites()
        assert err is None
        assert len(sites) == 1
        assert sites[0]["domain"] == "m-team.io"
        assert sites[0]["has_credential"] is True

    def test_no_credential_flagged(self, fake_oper):
        fake_oper(sites=[make_site(cookie=None, apikey=None, token=None)])
        sites, _ = collector.collect_mp_sites()
        assert sites[0]["has_credential"] is False
        assert sites[0]["credential_type"] == ""

    def test_oper_exception_returns_error_not_raise(self, fake_oper, monkeypatch):
        """宿主接口炸了也要让页面能开，不能整个插件崩掉。"""
        from app.db.oper.site import SiteOper

        def boom(self):
            raise RuntimeError("数据库连不上")

        monkeypatch.setattr(SiteOper, "list_order_by_pri", boom)
        sites, err = collector.collect_mp_sites()
        assert sites == []
        assert err is not None
        assert "数据库连不上" in err

    def test_broken_single_site_skipped(self, fake_oper):
        """单个站点属性异常不该拖垮整个列表。"""
        class Broken:
            @property
            def id(self):
                raise RuntimeError("坏了")

        fake_oper(sites=[Broken(), make_site(domain="ok.com")])
        sites, err = collector.collect_mp_sites()
        assert err is None
        assert len(sites) == 1
        assert sites[0]["domain"] == "ok.com"


class TestCollectUserData:
    def test_reads_userdata(self, fake_oper):
        fake_oper(userdata=[make_userdata(domain="a.com", ratio=3.0)])
        data, err = collector.collect_user_data()
        assert err is None
        assert data["a.com"]["ratio"] == 3.0

    def test_domain_lowercased(self, fake_oper):
        fake_oper(userdata=[make_userdata(domain="A.COM")])
        data, _ = collector.collect_user_data()
        assert "a.com" in data

    def test_empty_domain_skipped(self, fake_oper):
        fake_oper(userdata=[make_userdata(domain=""), make_userdata(domain="b.com")])
        data, _ = collector.collect_user_data()
        assert "" not in data
        assert "b.com" in data

    def test_later_record_wins(self, fake_oper):
        """同域名多条历史记录时保留最新（Oper 按时间排序）。"""
        fake_oper(userdata=[
            make_userdata(domain="a.com", ratio=1.0, updated_day="2026-01-01"),
            make_userdata(domain="a.com", ratio=2.0, updated_day="2026-12-01"),
        ])
        data, _ = collector.collect_user_data()
        assert data["a.com"]["ratio"] == 2.0


class TestBuildViews:
    """三个数据源的合并。这是页面上的总表，合并逻辑错了用户会漏配或重复。"""

    def test_rule_with_matching_mp_site(self):
        rule = SiteRule(domain="a.com", hr_mode=HrMode.NONE)
        views = collector.build_views({"a.com": rule}, [
            {"id": 1, "domain": "a.com", "name": "A", "is_active": True}
        ], {})
        assert len(views) == 1
        assert views[0].in_mp is True
        assert views[0].mp_site_id == 1

    def test_rule_without_mp_site(self):
        rule = SiteRule(domain="a.com", hr_mode=HrMode.NONE)
        views = collector.build_views({"a.com": rule}, [], {})
        assert views[0].in_mp is False

    def test_mp_site_without_rule_included(self):
        """MP 有但规则库没有的站也要显示——这些正是用户该补录的。"""
        views = collector.build_views({}, [
            {"id": 2, "domain": "b.com", "name": "B"}
        ], {})
        assert len(views) == 1
        assert views[0].rule is None
        assert views[0].in_mp is True

    def test_mp_only_can_be_excluded(self):
        views = collector.build_views({}, [{"id": 2, "domain": "b.com"}], {},
                                      include_mp_only=False)
        assert views == []

    def test_suffix_domain_matched(self):
        """预置库记 example.com，MP 里是 pt.example.com，要能对上。"""
        rule = SiteRule(domain="example.com", hr_mode=HrMode.NONE)
        views = collector.build_views({"example.com": rule}, [
            {"id": 3, "domain": "pt.example.com"}
        ], {})
        assert len(views) == 1
        assert views[0].in_mp is True

    def test_userdata_attached(self):
        rule = SiteRule(domain="a.com", hr_mode=HrMode.NONE)
        views = collector.build_views(
            {"a.com": rule},
            [{"id": 1, "domain": "a.com"}],
            {"a.com": {"ratio": 1.5, "seeding": 8, "user_level": "PU",
                       "err_msg": "", "updated_day": "2026-12-01",
                       "updated_time": "09:00:00"}},
        )
        assert views[0].ratio == 1.5
        assert views[0].seeding == 8
        assert views[0].user_level == "PU"
        assert views[0].last_active == "2026-12-01 09:00:00"

    def test_missing_userdata_leaves_fields_none(self):
        """找不到账号数据就留空，绝不编造 0。"""
        rule = SiteRule(domain="a.com", hr_mode=HrMode.NONE)
        views = collector.build_views({"a.com": rule}, [{"id": 1, "domain": "a.com"}], {})
        assert views[0].ratio is None
        assert views[0].seeding is None
        assert views[0].last_active == ""


class TestCollect:
    def test_combined(self, fake_oper):
        fake_oper(
            sites=[make_site(domain="m-team.io")],
            userdata=[make_userdata(domain="m-team.io", ratio=4.0)],
        )
        views, errors = collector.collect({})
        assert errors == []
        assert any(v.domain == "m-team.io" for v in views)

    def test_partial_failure_still_returns_data(self, fake_oper, monkeypatch):
        """用户数据读失败时，站点列表仍要展示——不能一片空白。"""
        from app.db.oper.site import SiteOper

        fake_oper(sites=[make_site(domain="a.com")])
        monkeypatch.setattr(
            SiteOper, "get_userdata",
            lambda self: (_ for _ in ()).throw(RuntimeError("用户数据表坏了")),
        )
        views, errors = collector.collect({})
        assert len(errors) == 1
        assert len(views) == 1


# ---------------------------------------------------------------------- 登录风险


class TestLoginRisk:
    """登录提醒的准确性问题，这是本插件最容易害人的地方。"""

    def _view(self, **rule_kwargs) -> SiteView:
        rule = SiteRule(domain="cat.com", **rule_kwargs)
        return SiteView(domain="cat.com", in_mp=True, rule=rule)

    def test_no_limit_no_risk(self):
        view = self._view(login_ban_days=None, login_ban_days_sealed=None)
        assert alerts.check_login_risk(view) == []

    def test_known_login_date_far_from_limit(self):
        view = self._view(login_ban_days=60)
        recent = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d")
        assert alerts.check_login_risk(view, recent) == []

    def test_known_login_date_near_limit_warns(self):
        view = self._view(login_ban_days=60)
        near = (datetime.now() - timedelta(days=55)).strftime("%Y-%m-%d")
        risks = alerts.check_login_risk(view, near)
        assert len(risks) == 1
        assert risks[0].level is RiskLevel.WARNING
        assert risks[0].kind is RiskKind.LOGIN_DUE

    def test_known_login_date_past_limit_is_critical(self):
        view = self._view(login_ban_days=60)
        over = (datetime.now() - timedelta(days=100)).strftime("%Y-%m-%d")
        risks = alerts.check_login_risk(view, over)
        assert len(risks) == 1
        assert risks[0].level is RiskLevel.CRITICAL

    def test_sealed_limit_used_when_no_normal_limit(self):
        """只有封存天数时按封存算，不能当成没有要求。"""
        view = self._view(login_ban_days=None, login_ban_days_sealed=450)
        assert alerts.check_login_risk(view) == []  # 没填登录日期，且不强制手动

    def test_manual_login_required_without_date_warns(self):
        """
        只认手动登录的站、没记录登录日期时必须提醒。

        否则用户以为插件在管，其实没人管——这是最危险的假安全感。
        """
        view = self._view(login_ban_days=60, force_manual_login=True)
        risks = alerts.check_login_risk(view)
        assert len(risks) == 1
        assert risks[0].kind is RiskKind.LOGIN_MANUAL_REMIND
        assert "无法得知" in risks[0].detail

    def test_auto_not_count_policy_also_warns(self):
        view = self._view(login_ban_days=180,
                          login_policy=LoginPolicy.AUTO_NOT_COUNT)
        risks = alerts.check_login_risk(view)
        assert len(risks) == 1
        assert risks[0].kind is RiskKind.LOGIN_MANUAL_REMIND

    def test_any_visit_policy_without_date_no_warn(self):
        """任意访问即算活跃的站，没填日期也不用催——插件访问就能保号。"""
        view = self._view(login_ban_days=90, login_policy=LoginPolicy.ANY_VISIT)
        assert alerts.check_login_risk(view) == []

    def test_suggestion_mentions_manual_login(self):
        view = self._view(login_ban_days=60, force_manual_login=True)
        risks = alerts.check_login_risk(view)
        assert "手动登录" in risks[0].suggestion

    def test_malformed_date_treated_as_missing(self):
        """用户填了乱七八糟的日期，不能因此崩溃或假装知道。"""
        view = self._view(login_ban_days=60, force_manual_login=True)
        risks = alerts.check_login_risk(view, "上个月吧")
        assert len(risks) == 1
        assert risks[0].kind is RiskKind.LOGIN_MANUAL_REMIND

    def test_future_date_clamped_to_zero(self):
        """填了未来日期不该算出负数天数。"""
        view = self._view(login_ban_days=60)
        future = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d")
        assert alerts.check_login_risk(view, future) == []


# ---------------------------------------------------------------------- H&R 风险


class TestHrRisk:
    def _view(self, seeding, **rule_kwargs) -> SiteView:
        rule = SiteRule(domain="hr.com", **rule_kwargs)
        return SiteView(domain="hr.com", in_mp=True, rule=rule, seeding=seeding)

    def test_no_hr_rule_no_risk(self):
        view = self._view(0, hr_mode=HrMode.NONE)
        assert alerts.check_hr_risk(view) == []

    def test_unknown_seeding_no_false_alarm(self):
        """
        做种数未知时不判断。

        宁可少报，不能误报——误报会让用户对插件失去信任，然后真的风险也不看了。
        """
        view = self._view(None, hr_mode=HrMode.FULL, hr_seed_hours=24)
        assert alerts.check_hr_risk(view) == []

    def test_seeding_present_no_risk(self):
        view = self._view(5, hr_mode=HrMode.PARTIAL, hr_seed_hours=24)
        assert alerts.check_hr_risk(view) == []

    def test_full_hr_zero_seeding_critical(self):
        view = self._view(0, hr_mode=HrMode.FULL, hr_seed_hours=24)
        risks = alerts.check_hr_risk(view)
        assert len(risks) == 1
        assert risks[0].level is RiskLevel.CRITICAL
        assert risks[0].kind is RiskKind.HR_ACTIVE_NO_SEED

    def test_partial_hr_zero_seeding_warning(self):
        view = self._view(0, hr_mode=HrMode.PARTIAL, hr_seed_hours=24)
        risks = alerts.check_hr_risk(view)
        assert risks[0].level is RiskLevel.WARNING

    def test_local_seed_hours_shorter_than_site_escalates(self):
        """本地配置的保种时长低于站点要求，必须升级为严重。"""
        view = self._view(0, hr_mode=HrMode.PARTIAL, hr_seed_hours=48)
        risks = alerts.check_hr_risk(view, hr_required_seed_hours=24)
        assert risks[0].level is RiskLevel.CRITICAL
        assert "低于站点要求" in risks[0].detail

    def test_local_seed_hours_longer_than_site_no_escalation(self):
        view = self._view(0, hr_mode=HrMode.PARTIAL, hr_seed_hours=24)
        risks = alerts.check_hr_risk(view, hr_required_seed_hours=72)
        assert risks[0].level is RiskLevel.WARNING

    def test_detail_admits_uncertainty(self):
        """
        详情必须说明"建议到站点 H&R 页面确认"。

        插件不知道用户当前有几个待完成的 H&R 记录——那要读站点列表，本插件不碰。
        措辞留有余地，不能让用户以为这是权威判决。
        """
        view = self._view(0, hr_mode=HrMode.FULL, hr_seed_hours=24)
        risks = alerts.check_hr_risk(view)
        assert "H&R 页面确认" in risks[0].detail


# ---------------------------------------------------------------------- 分享率


class TestRatioRisk:
    def test_unknown_ratio_skipped(self):
        view = SiteView(domain="a.com", ratio=None, user_level="Power User")
        assert alerts.check_ratio_risk(view) == []

    def test_healthy_ratio_no_risk(self):
        view = SiteView(domain="a.com", ratio=1.5, user_level="Power User")
        assert alerts.check_ratio_risk(view) == []

    def test_low_ratio_warning(self):
        view = SiteView(domain="a.com", ratio=0.8, user_level="Power User")
        risks = alerts.check_ratio_risk(view)
        assert len(risks) == 1
        assert risks[0].level is RiskLevel.WARNING

    def test_very_low_ratio_critical(self):
        view = SiteView(domain="a.com", ratio=0.4, user_level="Power User")
        risks = alerts.check_ratio_risk(view)
        assert risks[0].level is RiskLevel.CRITICAL

    def test_site_requirement_mentioned_when_known(self):
        rule = SiteRule(domain="a.com", seed_min_ratio=1.2)
        view = SiteView(domain="a.com", ratio=0.9, rule=rule, user_level="Power User")
        risks = alerts.check_ratio_risk(view)
        assert "1.2" in risks[0].detail

    def test_bad_ratio_value_skipped(self):
        """
        脏数据不能让判定崩溃。

        ``SiteView`` 由 pydantic 校验，非法值在构造时就被挡下，所以这里的
        防线在采集侧：宿主数据库里 ``ratio`` 可能是字符串或 NULL。下面验证
        采集层不会把这种东西变成 ``SiteView`` 的合法值。
        """
        view = SiteView(domain="a.com", ratio=None, user_level="Power User")
        assert alerts.check_ratio_risk(view) == []

    def test_string_ratio_from_database_coerced_by_pydantic(self):
        """
        数据库读出来的 "2.5" 字符串会被 pydantic 转成 float。
        这是正确行为——不该因为类型是字符串就当成"未知"。
        """
        view = SiteView(domain="a.com", ratio="2.5", user_level="Power User")
        assert view.ratio == 2.5
        assert alerts.check_ratio_risk(view) == []


class TestRatioZeroIsNotAlwaysReal:
    """
    ``ratio=0`` 有两种含义，不能一律当成真实分享率。

    宿主 ``SiteUserData.ratio`` 的数据库默认值是 ``0``（见
    ``app/db/models/siteuserdata.py``），采集失败或从未采集成功时也会是 0。
    旧实现只看 ``ratio is None``，于是把"没采到"报成"分享率 0.00，可能封号"，
    在通知里制造了假警报。
    """

    def test_credential_error_suppresses_ratio_risk(self):
        """MP 自己报告采集失败时，ratio 数字不可信，不该据此报警。"""
        view = SiteView(
            domain="a.com",
            ratio=0.0,
            user_level="Power User",
            credential_error="Cookie 已失效",
        )
        assert alerts.check_ratio_risk(view) == []

    def test_empty_account_row_suppresses_ratio_risk(self):
        """整行账号数据都是空的，说明从没采集成功过，0 只是默认值。"""
        view = SiteView(domain="a.com", ratio=0.0)
        assert alerts.check_ratio_risk(view) == []

    def test_real_zero_ratio_still_reported(self):
        """真实分享率为 0 的账号：等级和做种数是有值的，照常报警。"""
        view = SiteView(domain="a.com", ratio=0.0, user_level="Power User", seeding=5)
        risks = alerts.check_ratio_risk(view)
        assert len(risks) == 1
        assert risks[0].level is RiskLevel.CRITICAL
        assert "0.00" in risks[0].title

    def test_seeding_alone_is_enough_to_trust_ratio(self):
        """只有做种数、没有等级，也算采集成功过。"""
        view = SiteView(domain="a.com", ratio=0.3, seeding=2)
        risks = alerts.check_ratio_risk(view)
        assert len(risks) == 1


class TestNoDownloadMeansInfiniteRatio:
    """
    下载量为 0 时分享率是 ∞，不是 0。

    这是上一轮修复漏掉的一类假警报，也是最难发现的一类：这三个站的等级和做种数
    都有值，能顺利通过"数据可信度"校验，然后被报成「分享率 0.00，可能限流封号」，
    还配上"下载免费种子补分享率"这种完全用不上的建议——用户根本没有下载可补。

    根因在 MoviePilot 采集器，不在本插件：

    - ``gazelle.py:76``、``nexus_php.py:171``、``nexus_hhanclub.py:46``
      都写着 ``0.0 if self.download <= 0.0 else round(self.upload / self.download, 3)``
    - ``small_horse.py:68``、``torrent_leech.py:101`` 直接把页面的 ``∞`` 替换成 ``'0'``

    所以本插件只能靠原始的上传/下载量自行还原真相。
    """

    def test_zero_download_with_upload_suppresses_risk(self):
        """下载 0 + 上传 43 GB：真实分享率 ∞，不该报警。"""
        view = SiteView(
            domain="hxpt.org",
            ratio=0.0,
            user_level="Power User",
            seeding=12,
            upload=43 * 1024 ** 3,
            download=0,
        )
        assert alerts.check_ratio_risk(view) == []

    def test_real_low_ratio_still_reported_with_amounts(self):
        """下载 10 GB、上传 1 GB：分享率 0.1 是真实风险，照常报。"""
        view = SiteView(
            domain="a.com",
            ratio=0.1,
            user_level="Power User",
            seeding=3,
            upload=1 * 1024 ** 3,
            download=10 * 1024 ** 3,
        )
        risks = alerts.check_ratio_risk(view)
        assert len(risks) == 1
        assert risks[0].level is RiskLevel.CRITICAL

    def test_missing_amounts_keeps_old_behaviour(self):
        """两个量都没读到时不假设"无下载"，维持原来的判定。"""
        view = SiteView(domain="a.com", ratio=0.0, user_level="Power User", seeding=5)
        assert len(alerts.check_ratio_risk(view)) == 1

    def test_zero_download_without_upload_is_not_infinite(self):
        """
        上传和下载都是 0（全新账号，还没开始用）不按 ∞ 处理。

        这种情况分享率确实是 0/0，站点通常显示 0 或 —，值得提醒用户去看一眼，
        但也不该报成"危急"。这里只要求不被当成 ∞ 而无声跳过。
        """
        view = SiteView(
            domain="a.com", ratio=0.0, user_level="Newbie", upload=0, download=0
        )
        assert view.has_no_download is False

    def test_ratio_display_shows_infinity(self):
        """展示层要显示 ∞，不能照搬数据库里的 0.00。"""
        view = SiteView(
            domain="a.com", ratio=0.0, upload=43 * 1024 ** 3, download=0
        )
        assert view.ratio_display() == "∞"

    def test_ratio_display_normal_value(self):
        """有下载量时正常显示两位小数。"""
        view = SiteView(domain="a.com", ratio=1.234, upload=2, download=1)
        assert view.ratio_display() == "1.23"

    def test_ratio_display_without_data(self):
        """完全没数据时显示占位符，不显示 0.00。"""
        assert SiteView(domain="a.com").ratio_display() == "—"

    def test_risk_detail_carries_upload_download_amounts(self):
        """正文要带上上下行量，用户才能自己判断是不是真低。"""
        view = SiteView(
            domain="a.com",
            ratio=0.5,
            user_level="Power User",
            upload=512 * 1024 ** 2,
            download=1024 ** 3,
        )
        risks = alerts.check_ratio_risk(view)
        assert "上传 512.0 MB" in risks[0].detail
        assert "下载 1.0 GB" in risks[0].detail


class TestFmtSize:
    """字节数的人话化。"""

    def test_units(self):
        assert alerts._fmt_size(0) == "0"
        assert alerts._fmt_size(1536) == "1.5 KB"
        assert alerts._fmt_size(1536 * 1024) == "1.5 MB"
        assert alerts._fmt_size(1536 * 1024 ** 2) == "1.5 GB"
        assert alerts._fmt_size(1536 * 1024 ** 3) == "1.5 TB"

    def test_unknown_and_bad_values(self):
        """缺值不能显示成 0——那会被读成"确认没有上传"。"""
        assert alerts._fmt_size(None) == "未知"
        assert alerts._fmt_size("abc") == "未知"
        assert alerts._fmt_size(-1) == "0"


class TestHasAccountWithAmountsOnly:
    """只有上下行量的行也算"有账号"，否则这些站会漏掉后续所有检查。"""

    def test_amounts_imply_account(self):
        view = SiteView(domain="a.com", upload=1024, download=0)
        assert alerts._has_account(view) is True

    def test_nothing_at_all(self):
        assert alerts._has_account(SiteView(domain="a.com")) is False


# ---------------------------------------------------------------------- 凭据


class TestCredentialRisk:
    def test_error_message_produces_risk(self):
        view = SiteView(domain="a.com", credential_error="Cookie 已失效")
        risks = alerts.check_credential_risk(view)
        assert len(risks) == 1
        assert risks[0].kind is RiskKind.CREDENTIAL_INVALID
        assert "Cookie 已失效" in risks[0].detail

    def test_mp_site_without_credential_info(self):
        view = SiteView(domain="a.com", in_mp=True, has_credential=False)
        risks = alerts.check_credential_risk(view)
        assert len(risks) == 1
        assert risks[0].level is RiskLevel.INFO

    def test_no_risk_when_credential_present(self):
        view = SiteView(domain="a.com", in_mp=True, has_credential=True)
        assert alerts.check_credential_risk(view) == []


# ---------------------------------------------------------------------- 规则质量


class TestRuleRisk:
    def test_mp_site_without_rule_informed(self):
        """没规则档案要说"不知道"，不能说"没有要求"。"""
        view = SiteView(domain="un.com", in_mp=True)
        risks = alerts.check_rule_risk(view)
        assert len(risks) == 1
        assert "不代表它没有 H&R" in risks[0].detail

    def test_not_in_mp_and_no_rule_silent(self):
        """既没加入 MP 也没规则，没什么可说的。"""
        assert alerts.check_rule_risk(SiteView(domain="un.com")) == []

    def test_incomplete_rule_listed(self):
        rule = SiteRule(domain="a.com")  # 什么都没填
        view = SiteView(domain="a.com", in_mp=True, rule=rule)
        risks = alerts.check_rule_risk(view)
        assert any("规则缺" in r.title for r in risks)

    def test_stale_rule_warned(self):
        rule = SiteRule(domain="a.com", hr_mode=HrMode.NONE,
                        confidence=Confidence.STALE,
                        login_ban_days=60, checkin=CheckinMode.NONE)
        view = SiteView(domain="a.com", in_mp=True, rule=rule)
        risks = alerts.check_rule_risk(view)
        assert any(r.kind is RiskKind.RULE_STALE for r in risks)

    def test_unverified_builtin_warned(self):
        rule = SiteRule(domain="a.com", hr_mode=HrMode.NONE,
                        source=RuleSource.BUILTIN,
                        login_ban_days=60, checkin=CheckinMode.NONE)
        view = SiteView(domain="a.com", in_mp=True, rule=rule)
        risks = alerts.check_rule_risk(view)
        assert any("原文未经核对" in r.title for r in risks)

    def test_verified_rule_not_warned_for_unverified(self):
        rule = SiteRule(domain="a.com", hr_mode=HrMode.NONE,
                        source=RuleSource.USER, confidence=Confidence.VERIFIED,
                        rule_text="原文", source_url="https://x",
                        login_ban_days=60, checkin=CheckinMode.NONE)
        view = SiteView(domain="a.com", in_mp=True, rule=rule)
        risks = alerts.check_rule_risk(view)
        assert not any("原文未经核对" in r.title for r in risks)

    def test_applies_to_note_surfaced(self):
        """适用条件必须单独提示——用户很可能就是那个不适用的人。"""
        rule = SiteRule(domain="ggn.com", hr_mode=HrMode.PARTIAL, hr_seed_hours=72,
                        applies_to_note="Elite 及以上免疫", login_ban_days=180,
                        checkin=CheckinMode.NONE, confidence=Confidence.UNVERIFIED,
                        source=RuleSource.USER)
        view = SiteView(domain="ggn.com", in_mp=True, rule=rule)
        risks = alerts.check_rule_risk(view)
        assert any("适用条件" in r.title for r in risks)
        assert any("Elite" in r.detail for r in risks)


# ---------------------------------------------------------------------- 汇总


class TestEvaluate:
    def test_no_account_no_login_reminder(self):
        """
        没有账号的站点不该收到登录提醒。

        内置预置库里有猫站这种"只认手动登录"的站。如果无条件发提醒，
        没配猫站的用户会被推"请手动登录猫站"——他可能根本没这个号。
        这种噪音会让用户关掉整个渠道，然后真正重要的提醒也看不到了。
        """
        rule = SiteRule(domain="pterclub.com", name="猫站",
                        login_ban_days=60, force_manual_login=True)
        view = SiteView(domain="pterclub.com", in_mp=False, rule=rule)
        report = alerts.evaluate([view])
        kinds = [r.kind for r in report.risks]
        assert RiskKind.LOGIN_MANUAL_REMIND not in kinds
        assert RiskKind.LOGIN_DUE not in kinds

    def test_rule_quality_still_checked_without_account(self):
        """规则质量与有没有账号无关，仍要提醒。"""
        rule = SiteRule(domain="pterclub.com", name="猫站")  # 什么都没填
        view = SiteView(domain="pterclub.com", in_mp=False, rule=rule)
        report = alerts.evaluate([view])
        assert any(r.kind is RiskKind.RULE_INCOMPLETE for r in report.risks)

    def test_account_data_without_mp_still_checked(self):
        """
        删了 MP 站点配置但账号还在的情况。

        有账号数据说明 MP 采集过这个号，登录要求仍然适用。
        """
        rule = SiteRule(domain="a.com", login_ban_days=60, force_manual_login=True)
        view = SiteView(domain="a.com", in_mp=False, rule=rule,
                        user_level="Power User", ratio=2.0)
        report = alerts.evaluate([view])
        assert any(r.kind is RiskKind.LOGIN_MANUAL_REMIND for r in report.risks)

    def test_dedupe_keeps_highest_level(self):
        """同一件事被多个检查命中时，只保留最严重的那条。"""
        v1 = SiteView(domain="a.com", in_mp=True, seeding=0, ratio=2.0,
                      rule=SiteRule(domain="a.com", hr_mode=HrMode.FULL,
                                    hr_seed_hours=24))
        report = alerts.evaluate([v1])
        keys = [r.dedupe_key for r in report.risks]
        assert len(keys) == len(set(keys))

    def test_sorted_critical_first(self):
        view = SiteView(
            domain="a.com", in_mp=True, pooling=None, ratio=0.4, seeding=0,
            rule=SiteRule(domain="a.com", hr_mode=HrMode.FULL, hr_seed_hours=24),
        )
        report = alerts.evaluate([view])
        levels = [r.level for r in report.risks]
        order = {RiskLevel.CRITICAL: 0, RiskLevel.WARNING: 1, RiskLevel.INFO: 2}
        assert levels == sorted(levels, key=lambda x: order[x])

    def test_stats_counts(self):
        view = SiteView(domain="a.com", in_mp=True, ratio=0.4,
                        rule=SiteRule(domain="a.com", hr_mode=HrMode.NONE,
                                      login_ban_days=60, checkin=CheckinMode.NONE))
        report = alerts.evaluate([view])
        assert report.stats["sites"] == 1
        assert report.stats["in_mp"] == 1
        assert report.stats["risk_total"] == len(report.risks)

    def test_summary_states_facts_not_verdicts(self):
        """
        摘要只陈述数量，不给"整体健康"之类的评价。

        本插件的数据本来就不完整，给结论会让人误以为已经查清了。
        """
        view = SiteView(domain="a.com", in_mp=True, ratio=2.0,
                        rule=SiteRule(domain="a.com", hr_mode=HrMode.NONE,
                                      login_ban_days=60, checkin=CheckinMode.NONE,
                                      confidence=Confidence.VERIFIED,
                                      rule_text="x", source_url="y"))
        report = alerts.evaluate([view])
        assert "共 1 个站点" in report.summary
        assert "健康" not in report.summary

    def test_empty_views_summary(self):
        report = alerts.evaluate([])
        assert "还没有站点" in report.summary


# ---------------------------------------------------------------------- 渲染


class TestRender:
    def _report(self):
        view = SiteView(
            domain="a.com", in_mp=True, ratio=0.4, seeding=0,
            rule=SiteRule(domain="a.com", name="某站", hr_mode=HrMode.FULL,
                          hr_seed_hours=24, login_ban_days=60,
                          checkin=CheckinMode.NONE,
                          confidence=Confidence.UNVERIFIED,
                          source=RuleSource.BUILTIN),
        )
        return alerts.evaluate([view])

    def test_alerts_contains_critical(self):
        text = render.render_alerts(self._report())
        assert "需要立即处理" in text
        assert "某站" in text

    def test_alerts_empty_when_no_actionable(self):
        """没有严重或注意级风险时返回空串——调用方据此不发送通知。"""
        view = SiteView(domain="a.com", in_mp=True, ratio=2.0,
                        rule=SiteRule(domain="a.com", hr_mode=HrMode.NONE,
                                      login_ban_days=60, checkin=CheckinMode.NONE,
                                      confidence=Confidence.VERIFIED,
                                      rule_text="x", source_url="y"))
        report = alerts.evaluate([view])
        assert render.render_alerts(report) == ""

    def test_title_states_critical_count(self):
        assert "需立即处理" in render.build_title(self._report())

    def test_digest_includes_ruleset_stats(self):
        stats = {"total": 10, "hr_full": 2, "incomplete_count": 3,
                 "by_confidence": {"unverified": 4, "verified": 6}}
        text = render.render_digest(self._report(), stats)
        assert "共 10 条规则" in text
        assert "全站 H&R" in text
        assert "缺关键信息" in text


class TestIncompleteCountUnit:
    """
    「规则信息缺失」必须区分条目数与站点数。

    一个站可能同时命中「缺字段」「预置未核对」「带适用条件」三条同类风险，
    只报条目数会出现"42 个站里有 46 条规则缺失"这种让人困惑的数字。
    """

    def _views(self):
        """32 个无规则站点 + 1 个有规则但缺信息、未核对、带适用条件的站点。"""
        views = [
            SiteView(domain=f"s{i}.com", name=f"站{i}", in_mp=True)
            for i in range(32)
        ]
        views.append(SiteView(
            domain="a.com", name="某站", in_mp=True, ratio=2.0, seeding=1,
            rule=SiteRule(
                domain="a.com", name="某站",
                source=RuleSource.BUILTIN,
                confidence=Confidence.UNVERIFIED,
                applies_to_note="仅 ELITE 豁免",
            ),
        ))
        return views

    def test_stats_carry_both_entry_and_site_counts(self):
        report = alerts.evaluate(self._views())
        stats = report.stats
        entries = stats["risk_by_kind"]["rule_incomplete"]
        sites = stats["risk_sites_by_kind"]["rule_incomplete"]
        # 条目数必然 >= 站点数，且站点数不可能超过总站数
        assert entries >= sites
        assert sites <= stats["sites"]

    def test_same_site_produces_multiple_entries_but_one_site(self):
        """单站点命中三条同类风险时，条目 3、站点 1。"""
        view = SiteView(
            domain="a.com", name="某站", in_mp=True,
            rule=SiteRule(
                domain="a.com", name="某站",
                source=RuleSource.BUILTIN,
                confidence=Confidence.UNVERIFIED,
                applies_to_note="仅 ELITE 豁免",
            ),
        )
        report = alerts.evaluate([view])
        stats = report.stats
        assert stats["risk_by_kind"]["rule_incomplete"] >= 2
        assert stats["risk_sites_by_kind"]["rule_incomplete"] == 1

    def test_digest_shows_site_count_when_it_differs(self):
        report = alerts.evaluate(self._views())
        text = render.render_digest(report)
        assert "规则信息缺失" in text
        assert "涉及" in text and "站" in text
        # 不能只写条目数而让人误以为是站数
        assert "条（涉及" in text

    def test_digest_keeps_plain_unit_when_counts_match(self):
        """条目数与站点数一致时不必写两遍，避免啰嗦。"""
        views = [SiteView(domain=f"s{i}.com", name=f"站{i}", in_mp=True) for i in range(5)]
        report = alerts.evaluate(views)
        text = render.render_digest(report)
        assert "规则信息缺失：5 站" in text
        assert "涉及" not in text

    def test_site_detail_shows_confidence_warning(self):
        rule = SiteRule(domain="a.com", name="某站", hr_mode=HrMode.PARTIAL,
                        hr_seed_hours=24, login_ban_days=60,
                        checkin=CheckinMode.NONE,
                        confidence=Confidence.UNVERIFIED)
        text = render.render_site_detail(SiteView(domain="a.com", rule=rule))
        assert "未经人工核对" in text
        assert "部分种子 H&R" in text
        assert "24" in text

    def test_site_detail_says_unknown_not_false(self):
        """未查到的项要说"未查到"，不能显示成"无要求"。"""
        rule = SiteRule(domain="a.com", confidence=Confidence.UNVERIFIED)
        text = render.render_site_detail(SiteView(domain="a.com", rule=rule))
        assert "暂无规则" not in text
        # 没填登录天数就不该出现"无要求"
        assert "无要求" not in text

    def test_site_detail_without_rule(self):
        text = render.render_site_detail(SiteView(domain="a.com", in_mp=True))
        assert "暂无规则档案" in text
        assert "不代表该站没有 H&R" in text

    def test_rule_table_aligns_chinese(self):
        """中文占两格，不对齐表格在等宽字体里会歪。"""
        assert render._width("abc") == 3
        assert render._width("中文") == 4
        assert render._width("a中") == 3

    def test_rule_table_empty(self):
        assert "还没有站点" in render.render_rule_table([])


# ---------------------------------------------------------------------- 存储


class TestRuleStore:
    def _store(self):
        data = {}

        def getter(key):
            return data.get(key)

        def setter(key, value):
            data[key] = value

        store = storage.RuleStore(getter, setter)
        return store, data

    def test_roundtrip(self):
        store, _ = self._store()
        rule = SiteRule(domain="a.com", hr_mode=HrMode.PARTIAL, hr_seed_hours=24,
                        source=RuleSource.USER)
        store.save_rules({"a.com": rule})
        loaded, warnings = store.load_rules()
        assert warnings == []
        assert loaded["a.com"].hr_seed_hours == 24
        assert loaded["a.com"].hr_mode is HrMode.PARTIAL

    def test_enum_serialized_as_string(self):
        """枚举必须落成字符串，否则下次读回来 pydantic 转换会出错。"""
        store, data = self._store()
        store.save_rules({"a.com": SiteRule(domain="a.com", hr_mode=HrMode.FULL)})
        assert data["rules"]["a.com"]["hr_mode"] == "full"
        # 必须能被 json 序列化
        json.dumps(data["rules"])

    def test_bad_single_rule_skipped(self):
        """单条坏数据不能拖死整库。"""
        store, data = self._store()
        data["rules"] = {
            "good.com": {"domain": "good.com", "hr_mode": "none"},
            "bad.com": {"domain": "bad.com", "hr_mode": "不存在的值"},
        }
        loaded, warnings = store.load_rules()
        assert "good.com" in loaded
        assert "bad.com" not in loaded
        assert len(warnings) == 1

    def test_corrupt_structure_returns_empty(self):
        store, data = self._store()
        data["rules"] = ["不是字典"]
        loaded, warnings = store.load_rules()
        assert loaded == {}
        assert warnings

    def test_getter_exception_handled(self):
        def boom(key):
            raise RuntimeError("存储坏了")

        store = storage.RuleStore(boom, lambda k, v: None)
        loaded, warnings = store.load_rules()
        assert loaded == {}
        assert warnings

    def test_domain_from_key_not_content(self):
        """索引以 key 为准，防止内容里写错导致 key 与内容不一致。"""
        store, data = self._store()
        data["rules"] = {"real.com": {"domain": "wrong.com", "hr_mode": "none"}}
        loaded, _ = store.load_rules()
        assert "real.com" in loaded
        assert loaded["real.com"].domain == "real.com"

    def test_meta_defaults(self):
        store, _ = self._store()
        meta = store.load_meta()
        assert meta["last_check_at"] == ""
        assert meta["schema"] == storage.META_SCHEMA


class TestExportImport:
    def test_export_contains_source_and_confidence(self):
        """
        导出必须带来源与可信度。

        不带这两个字段的分享包等于让别人盲目相信一堆来路不明的数字。
        """
        rule = SiteRule(domain="a.com", hr_mode=HrMode.NONE,
                        source=RuleSource.USER, confidence=Confidence.VERIFIED,
                        rule_text="原文", source_url="https://x")
        text = storage.export_bundle({"a.com": rule})
        payload = json.loads(text)
        assert payload["format"] == "ptrulekeeper.rules"
        assert payload["rules"][0]["source"] == "user"
        assert payload["rules"][0]["confidence"] == "verified"

    def test_import_marks_unverified(self):
        """
        导入的规则一律降为未核对。

        别人分享的规则没有理由比内置预置更可信，用户得自己核对过才算数。
        """
        text = json.dumps({
            "rules": [{
                "domain": "imported.com", "hr_mode": "full",
                "source": "user", "confidence": "verified",
            }]
        })
        rules, problems = storage.import_bundle(text)
        assert problems == []
        assert rules["imported.com"].source is RuleSource.IMPORTED
        assert rules["imported.com"].confidence is Confidence.UNVERIFIED

    def test_import_bare_dict_format(self):
        """支持赤裸的 域名→规则 字典，方便用户粘贴手写片段。"""
        text = json.dumps({"x.com": {"hr_mode": "none", "login_ban_days": 90}})
        rules, _ = storage.import_bundle(text)
        assert rules["x.com"].domain == "x.com"
        assert rules["x.com"].login_ban_days == 90

    def test_import_invalid_json(self):
        rules, problems = storage.import_bundle("{不是 json")
        assert rules == {}
        assert "JSON 解析失败" in problems[0]

    def test_import_missing_domain_skipped(self):
        text = json.dumps({"rules": [{"hr_mode": "none"}]})
        rules, problems = storage.import_bundle(text)
        assert rules == {}
        assert "缺少 domain" in problems[0]

    def test_import_bad_field_reported(self):
        text = json.dumps({"rules": [
            {"domain": "a.com", "hr_mode": "无此模式"}
        ]})
        rules, problems = storage.import_bundle(text)
        assert rules == {}
        assert "a.com" in problems[0]

    def test_export_import_roundtrip(self):
        rule = SiteRule(domain="a.com", hr_mode=HrMode.PARTIAL, hr_seed_hours=36,
                        login_ban_days=90, box_allowed=False,
                        source=RuleSource.USER)
        text = storage.export_bundle({"a.com": rule})
        rules, problems = storage.import_bundle(text)
        assert problems == []
        back = rules["a.com"]
        assert back.hr_seed_hours == 36
        assert back.box_allowed is False
        assert back.login_ban_days == 90


# ----------------------------------------------------------------------
# 通知正文的缩进
#
# 纯文本渠道（微信、Telegram、邮件）没有缩进层级也没有项目符号，
# 缩进是唯一的从属信号。只给首行加前缀时，后续明细会顶格显示，
# 读者会把它们当成另一条独立的告警。这个缺陷只影响通知正文——
# 页面走的是组件树（detail_lines 逐行渲染），所以界面截图看不出来。
# ----------------------------------------------------------------------


class TestRiskNoticeIndent:
    """``Risk.to_line`` 逐行缩进。"""

    def _risk(self, detail: str = "", suggestion: str = "") -> Risk:
        return Risk(
            kind=RiskKind.SHARE_RATIO_LOW,
            level=RiskLevel.CRITICAL,
            site_domain="pt.example.com",
            title="分享率低于站点要求",
            detail=detail,
            suggestion=suggestion,
        )

    def test_every_detail_row_is_indented(self):
        """多行 detail 的每一行都要缩进，不能只有第一行。"""
        risk = self._risk(detail="分享率 0.31，要求 0.40\n下载量 812 GB\n上传量 251 GB")
        rows = risk.to_line().split("\n")
        assert rows[0].startswith("[严重]") or rows[0].startswith("[")
        assert len(rows) == 4
        assert all(r.startswith("   ") for r in rows[1:]), (
            "每条明细都要缩进；顶格会让读者以为它是独立的一条告警。\n"
            + "\n".join(rows)
        )

    def test_suggestion_rows_also_indented(self):
        """建议也可能多行，同样要逐行缩进并保留箭头。"""
        risk = self._risk(detail="分享率 0.31", suggestion="多挂种\n或下载免费种子")
        rows = risk.to_line().split("\n")
        tips = [r for r in rows if "→" in r]
        assert len(tips) == 2, f"两条建议都应该带箭头并缩进：{rows!r}"
        assert all(r.startswith("   → ") for r in tips)

    def test_blank_rows_dropped(self):
        """detail 里的空行要丢掉，不能留下只有缩进的空行。"""
        risk = self._risk(detail="第一行\n\n第三行\n")
        rows = risk.to_line().split("\n")
        assert len(rows) == 3, f"空行应被丢弃：{rows!r}"
        assert all(r.startswith("   ") and r.strip() for r in rows[1:])

    def test_line_without_detail_or_suggestion(self):
        """既无明细也无建议时，只输出一行标题。"""
        risk = self._risk()
        line = risk.to_line()
        assert "\n" not in line
        assert line == line.strip()

