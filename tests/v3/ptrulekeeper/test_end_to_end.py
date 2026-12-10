"""端到端：模拟真实用户完整流程。"""
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from plugins.v3.ptrulekeeper import PTRuleKeeper
from plugins.v3.ptrulekeeper.models import RiskLevel


def test_end_to_end_user_scenario(monkeypatch):
    from app.db.oper.site import SiteOper

    monkeypatch.setattr(SiteOper, "sites", [
        SimpleNamespace(id=1, name="馒头", domain="m-team.io", url="https://m-team.io",
                        pri=1, is_active=True, proxy=0, render=0,
                        cookie="c", apikey=None, token=None),
        SimpleNamespace(id=2, name="猫站", domain="pterclub.com", url="https://pterclub.com",
                        pri=2, is_active=True, proxy=0, render=1,
                        cookie="d", apikey=None, token=None),
        SimpleNamespace(id=3, name="我的小站", domain="mysite.example",
                        url="https://mysite.example", pri=3, is_active=True,
                        proxy=0, render=0, cookie="e", apikey=None, token=None),
    ])
    monkeypatch.setattr(SiteOper, "userdata", [
        SimpleNamespace(domain="m-team.io", user_level="Elite", ratio=4.2, seeding=35,
                        seeding_size=2000, upload=9000, download=2100, bonus=500,
                        err_msg="", updated_day="2026-12-08", updated_time="09:00:00"),
        SimpleNamespace(domain="pterclub.com", user_level="User", ratio=1.1, seeding=2,
                        seeding_size=50, upload=600, download=550, bonus=10,
                        err_msg="", updated_day="2026-12-08", updated_time="09:00:00"),
    ])

    plugin = PTRuleKeeper()
    plugin.init_plugin({"enabled": True, "notify": True})

    # 用户填了猫站的登录日期（62 天前，规则是 60 天封号）
    old = (datetime.now() - timedelta(days=62)).strftime("%Y-%m-%d")
    assert plugin.save_site_extra("pterclub.com", last_manual_login=old)

    report = plugin._refresh()

    print("\n" + "=" * 70)
    print("摘要：", report.summary)
    print("=" * 70)
    for r in report.risks:
        print(f"{r.level.emoji} [{r.level.label}] {r.title}")
    print("=" * 70)

    # 猫站应报登录超期
    login = [r for r in report.risks if r.kind.value == "login_due"]
    assert login, "填了 62 天前的登录日期，猫站 60 天规则应报超期"
    assert login[0].level is RiskLevel.CRITICAL
    assert "猫站" in login[0].title

    # 未配置的小站应提示补录规则
    mysite = [r for r in report.risks if r.site_domain == "mysite.example"]
    assert any("规则" in r.title for r in mysite), "未配规则的小站应提示补录"

    # 馒头状态良好，不该有严重提示
    mteam_critical = [r for r in report.risks
                      if r.site_domain == "m-team.io" and r.level is RiskLevel.CRITICAL]
    assert not mteam_critical, f"馒头状态良好却报了严重：{[r.title for r in mteam_critical]}"

    # 页面能渲染。
    #
    # 这次改版中途试过 Vue 联邦模式，那时 get_page() 必须返回空列表，
    # 断言一度改成「payload 能组装」。最终定在 JSON 模式，页面重新由
    # build_page() 生成，所以断言回到「组件树非空」。
    # 它保证的是同一件事：用户打开详情页能看到内容，而不是一片空白。
    page = plugin.get_page()
    assert isinstance(page, list) and page, "详情页必须产出组件树，否则用户看到空白"

    components = [n.get("component") for n in page if isinstance(n, dict)]
    assert "style" in components, "详情页缺 style 节点，整页会没有样式"

    dumped = json.dumps(page, ensure_ascii=False)
    assert "猫站" in dumped, "详情页里必须出现刚报出风险的站点，否则用户找不到问题"

    # 通知能生成
    from plugins.v3.ptrulekeeper.render import render_alerts
    text = render_alerts(report)
    assert "猫站" in text

    print("\n页面组件数:", len(page))
    print("通知文本长度:", len(text))


def test_zero_download_sites_do_not_produce_false_alarms(monkeypatch):
    """
    回归测试：下载量为 0 的站不能被报成「分享率 0.00，可能限流封号」。

    这里复刻的是用户实际提交的三站数据（好学 hxpt.org、ITZMX itzmx.com、
    音乐乌托邦 musopia.vip）。三个站的共同特征：等级、做种数都有值，看起来
    数据完全可信，唯独 ``download`` 是 0——MoviePilot 的采集器把这种情况的
    分享率写成了 ``0.0``（见 ``gazelle.py:76`` 等），于是被误判成危急。

    修复前这三站每天推三条「可能封号」；修复后一条都不该有。
    """
    from app.db.oper.site import SiteOper

    monkeypatch.setattr(SiteOper, "sites", [
        SimpleNamespace(id=1, name="好学", domain="hxpt.org", url="https://hxpt.org",
                        pri=1, is_active=True, proxy=0, render=0,
                        cookie="c1", apikey=None, token=None),
        SimpleNamespace(id=2, name="ITZMX", domain="itzmx.com", url="https://itzmx.com",
                        pri=2, is_active=True, proxy=0, render=0,
                        cookie="c2", apikey=None, token=None),
        SimpleNamespace(id=3, name="音乐乌托邦", domain="musopia.vip", url="https://musopia.vip",
                        pri=3, is_active=True, proxy=0, render=0,
                        cookie="c3", apikey=None, token=None),
    ])
    # upload / download 单位是字节，与 MoviePilot 存储一致
    monkeypatch.setattr(SiteOper, "userdata", [
        SimpleNamespace(domain="hxpt.org", user_level="Power User", ratio=0.0,
                        seeding=12, seeding_size=800, upload=43 * 1024 ** 3,
                        download=0, bonus=100, err_msg="",
                        updated_day="2026-12-09", updated_time="12:44:00"),
        SimpleNamespace(domain="itzmx.com", user_level="User", ratio=0.0,
                        seeding=5, seeding_size=300, upload=12 * 1024 ** 3,
                        download=0, bonus=50, err_msg="",
                        updated_day="2026-12-09", updated_time="12:44:00"),
        SimpleNamespace(domain="musopia.vip", user_level="Elite", ratio=0.0,
                        seeding=3, seeding_size=120, upload=5 * 1024 ** 3,
                        download=0, bonus=20, err_msg="",
                        updated_day="2026-12-09", updated_time="12:44:00"),
    ])

    plugin = PTRuleKeeper()
    plugin.init_plugin({"enabled": True, "notify": True})
    report = plugin._refresh()

    ratio_risks = [r for r in report.risks if r.kind.value == "share_ratio_low"]
    assert not ratio_risks, (
        "下载量为 0 的站分享率是 ∞，不该报分享率风险；"
        f"误报了 {[r.title for r in ratio_risks]}"
    )

    # 展示层也要正确：不能显示 0.00
    for domain, expected in (("hxpt.org", "∞"), ("itzmx.com", "∞"), ("musopia.vip", "∞")):
        view = next(v for v in report.views if v.domain == domain)
        assert view.ratio_display() == expected, f"{domain} 应显示 ∞"

    # 整理成通知也不该出现"可能封号"这种字样
    from plugins.v3.ptrulekeeper.render import render_alerts

    text = render_alerts(report)
    for domain in ("hxpt.org", "itzmx.com", "musopia.vip"):
        assert domain not in text, f"{domain} 不该出现在告警通知里"


def test_true_low_ratio_still_alarmed_alongside_zero_download_site(monkeypatch):
    """
    修复不能过度：真有低分享率的站必须照常报警。

    这条和上一条配对存在——只有"零下载不报"和"真低报"同时成立，
    才说明判断依据是下载量而不是别的东西。
    """
    from app.db.oper.site import SiteOper

    monkeypatch.setattr(SiteOper, "sites", [
        SimpleNamespace(id=1, name="零下载站", domain="nodl.org", url="https://nodl.org",
                        pri=1, is_active=True, proxy=0, render=0,
                        cookie="c1", apikey=None, token=None),
        SimpleNamespace(id=2, name="真低站", domain="lowratio.org", url="https://lowratio.org",
                        pri=2, is_active=True, proxy=0, render=0,
                        cookie="c2", apikey=None, token=None),
    ])
    monkeypatch.setattr(SiteOper, "userdata", [
        SimpleNamespace(domain="nodl.org", user_level="Power User", ratio=0.0,
                        seeding=10, seeding_size=500, upload=20 * 1024 ** 3,
                        download=0, bonus=10, err_msg="",
                        updated_day="2026-12-09", updated_time="12:00:00"),
        SimpleNamespace(domain="lowratio.org", user_level="User", ratio=0.3,
                        seeding=1, seeding_size=10, upload=1 * 1024 ** 3,
                        download=3 * 1024 ** 3, bonus=5, err_msg="",
                        updated_day="2026-12-09", updated_time="12:00:00"),
    ])

    plugin = PTRuleKeeper()
    plugin.init_plugin({"enabled": True, "notify": True})
    report = plugin._refresh()

    ratio_risks = [r for r in report.risks if r.kind.value == "share_ratio_low"]
    assert len(ratio_risks) == 1, f"应只有真低站报一条，实际 {len(ratio_risks)} 条"
    assert ratio_risks[0].site_domain == "lowratio.org"
    assert ratio_risks[0].level is RiskLevel.CRITICAL
