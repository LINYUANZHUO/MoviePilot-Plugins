"""端到端：模拟真实用户完整流程。"""
from datetime import datetime, timedelta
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

    # 页面能渲染
    page = plugin.get_page()
    assert isinstance(page, list) and page

    # 通知能生成
    from plugins.v3.ptrulekeeper.render import render_alerts
    text = render_alerts(report)
    assert "猫站" in text

    print("\n页面组件数:", len(page))
    print("通知文本长度:", len(text))
