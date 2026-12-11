"""
Vue 详情页数据出口的测试。

这一层是「后端算好、前端只管排版」的分界线，所以测的**不是字段有没有传**
（那是复述代码），而是几条会静默出错的规则：

1. **同一个数字不能有两套口径。** 账号四格、风险分组、站点分组，页面
   （page.py）与接口（payload.py）必须同源。分叉了不报错，只是两处
   显示不一样，而用户会以为是刷新的时间差。
2. **缺失不能变成 0。** 「没采到」与「采到了是零」指向完全相反的下一步动作。
3. **一次性回执必须由接口取出。** Vue 模式下 ``get_page()`` 的返回值被宿主
   丢弃，回执在那儿 take 就等于吞掉，用户永远看不到。
4. **分组顺序即优先级。** 顺序错了比分组少了更糟：用户会先处理不紧急的那一类。
"""

from __future__ import annotations

import pytest

from plugins.v3.ptrulekeeper import payload
from plugins.v3.ptrulekeeper.models import (
    CheckinMode,
    Confidence,
    HrMode,
    LoginPolicy,
    Report,
    Risk,
    RiskKind,
    RiskLevel,
    RuleSource,
    SiteRule,
    SiteView,
)

_TB = 1024 ** 4


# ---------------------------------------------------------------- 构造辅助


def _rule(domain: str = "a.com", **kw) -> SiteRule:
    base = dict(
        domain=domain,
        name=domain.split(".")[0],
        source=RuleSource.BUILTIN,
        confidence=Confidence.UNVERIFIED,
        rule_text="原文",
        source_url="https://example.com/rules",
    )
    base.update(kw)
    return SiteRule(**base)


def _view(domain: str = "a.com", *, in_mp: bool = True, rule=None, **kw) -> SiteView:
    return SiteView(domain=domain, in_mp=in_mp, rule=rule, **kw)


def _risk(kind: RiskKind = RiskKind.LOGIN_DUE, level: RiskLevel = RiskLevel.CRITICAL,
          domain: str = "a.com") -> Risk:
    return Risk(kind=kind, level=level, site_domain=domain,
                site_name=domain.split(".")[0], title="标题", detail="详情")


def _payload(views, risks=(), rules=None) -> dict:
    report = Report(generated_at="2026-12-12T00:00:00", summary="", views=list(views),
                    risks=list(risks))
    if rules is None:
        rules = {v.domain: v.rule for v in views if v.rule is not None}
    return payload.report_payload(report, list(views), rules)


# ---------------------------------------------------------------- 账号存量


def test_account_cells_never_render_missing_as_zero():
    """
    没有站参与统计的项必须是 ``"—"``，不能是 ``"0"``。

    ``totals[key]["value"]`` 在没人参与时是初始值 ``0.0``，直接格式化就渲染成
    「0」——用户读到「统计过了，总量是零」，而事实是「一个站都没采到」。
    两句话指向的下一步动作相反：一个去查为什么是零，一个去查为什么没采到。

    这条在 0.0.25 是**测试抓到的真缺陷**（不是测试写错）：读代码逐项检查
    每一处都"对"，只有写成断言 ``"0" == "—"`` 才现形。
    """
    data = _payload([_view("a.com", upload=10 * _TB)])  # 只给上传量
    cells = {cell["key"]: cell for cell in data["account"]["cells"]}

    assert cells["upload"]["value"] == "10.00T"
    assert cells["download"]["value"] == "—", (
        "下载量一个站都没有 → 必须显示「—」。显示 0 会被读成「统计过了，是零」"
    )
    assert cells["seeding"]["value"] == "—"


def test_account_cell_raw_is_none_when_no_data():
    """
    没数据时 ``raw`` 必须是 ``None``，不能是 ``0.0``。

    前端若拿 ``raw`` 画图或做阈值判断，``0.0`` 会让它画出「分享率 0」
    这种根本不存在的数据点。``value`` 是给人看的，``raw`` 是给代码用的，
    两者都要表达「没有」。
    """
    data = _payload([_view("a.com", upload=10 * _TB)])
    cells = {cell["key"]: cell for cell in data["account"]["cells"]}

    assert cells["upload"]["raw"] == 10 * _TB
    assert cells["download"]["raw"] is None


def test_account_count_note_is_written_for_zero():
    """
    0 个站的说「还没有数据」，不是「0 个站有数据」。

    后者读起来像「统计过了，结果为零」。口径说明写错，数字就会被执行成
    错误的动作——用户去站点里找「为什么是零」，而实际原因是一个都没采到。
    """
    data = _payload([_view("a.com")])  # 什么数据都没有
    for cell in data["account"]["cells"]:
        assert cell["note"] == "还没有数据", (
            f"{cell['title']} 的说明写成了 {cell['note']!r}，"
            "「0 个站有数据」会被读成「统计过了是零」"
        )


def test_account_available_false_when_all_empty():
    """
    四格全空时 ``available`` 为 False，页面整块不出。

    四个「—」只是把「插件没采到数据」这件事排成四个方块，用户还得自己
    推出结论。这时什么都不显示比显示四个破折号干净。

    **不能靠前端判断「四格是否都为空字符串」**：「—」是合法的展示文本，
    与「这一项没数据」是两件事。后端明确给一个布尔更可靠。
    """
    assert _payload([_view("a.com")])["account"]["available"] is False
    assert _payload([_view("a.com", upload=1)])["account"]["available"] is True


def test_account_independent_counts_per_item():
    """
    每一格的 ``count`` 独立，不取交集。

    某站可能采到了上传量但宿主没给做种数。逐项独立计数比「取交集」
    更贴近事实：上传量确实能加，做种数确实缺一个。页面上各自标出站数，
    比强行统一口径诚实。
    """
    views = [
        _view("a.com", upload=1 * _TB, seeding=10),
        _view("b.com", upload=2 * _TB),          # 只有上传
        _view("c.com", seeding=30),              # 只有做种数
    ]
    cells = {c["key"]: c for c in _payload(views)["account"]["cells"]}

    assert cells["upload"]["count"] == 2, "两个站有上传量"
    assert cells["seeding"]["count"] == 2, "两个站有做种数，不是取交集后的 1"


# ---------------------------------------------------------------- 分组同源


def test_site_groups_partition_all_sites():
    """
    站点三组必须覆盖全部站点，不重不漏。

    分组条件写错（比如第三组写成 ``v.rule is not None``）会让同一个站
    出现两次，或者有站一条都不出现。两种都是静默的：页面看着有条目，
    用户只是找不到自己那个站。
    """
    views = [
        _view("a.com", in_mp=True, rule=None),          # 配了 MP 但无规则
        _view("b.com", in_mp=True, rule=_rule("b.com")),  # 配了且有规则
        _view("c.com", in_mp=False, rule=_rule("c.com")),  # 有规则但没配 MP
    ]
    groups = _payload(views)["site_groups"]
    domains = [site["domain"] for group in groups for site in group["sites"]]

    assert sorted(domains) == ["a.com", "b.com", "c.com"]
    assert len(domains) == len(set(domains)), "同一个站出现在了两组里"


def test_site_groups_order_follows_priority():
    """
    分组顺序即优先级：**无规则在前**。

    它正在用，但插件不知道它的规矩——风险未知比规则不完整更麻烦。
    顺序按字母排或按数量排都会让「最该补的那类」沉到底部。
    """
    views = [
        _view("b.com", in_mp=True, rule=_rule("b.com")),
        _view("a.com", in_mp=True, rule=None),
        _view("c.com", in_mp=False, rule=_rule("c.com")),
    ]
    titles = [g["title"] for g in _payload(views)["site_groups"]]
    assert titles == ["已配 MP 但无规则档案", "已配 MP 且有规则", "有规则但未加入 MP"]


def test_site_groups_sum_matches_stats():
    """
    三组的条目数之和必须等于 ``stats.sites``。

    这是「顶部数字与下方条目来自同一份数据」的守据。历史上它们各算一次，
    结果顶部显示「缺档案站点 0」而下方列出 5 个——数字都"对"，
    只是问的不是同一件事。
    """
    views = [
        _view(f"site{i}.com", in_mp=i % 2 == 0,
              rule=_rule(f"site{i}.com") if i % 3 else None)
        for i in range(9)
    ]
    data = _payload(views)
    total = sum(len(g["sites"]) for g in data["site_groups"])
    assert total == data["stats"]["sites"]


def test_risk_groups_skip_empty_but_keep_order():
    """
    风险分组：空组不返回，但返回的组顺序仍按 ``RISK_GROUPS``。

    空组不占位是因为 0 条的分组标题读起来像「还没加载完」。顺序不能因此
    被打乱——排序后「账号风险」可能排到后面，用户就先去看资料补录了。
    """
    risks = [_risk(RiskKind.CHECKIN_MISSING, RiskLevel.INFO)]  # 只有可选优化
    groups = _payload([], risks)["risk_groups"]

    assert len(groups) == 1, "空组不该返回"
    assert groups[0]["key"] == "optional"


def test_risk_groups_cover_every_risk_exactly_once():
    """每条风险必须恰好落进一组。漏掉的会从界面上消失，且不报错。"""
    from plugins.v3.ptrulekeeper.models import RiskKind as RK

    risks = [_risk(kind) for kind in RK]
    data = _payload([], risks)
    listed = sum(len(g["risks"]) for g in data["risk_groups"])

    assert listed == len(RK), (
        f"{len(RK)} 种风险里有 {len(RK) - listed} 种没有归组——"
        "它们在界面上不会出现，且不会有任何报错"
    )


def test_risk_group_map_covers_every_kind():
    """
    每种 ``RiskKind`` 都必须在 ``RISK_GROUP_OF`` 里有归属。

    ## 为什么守这个而不是守「未知种类的默认值」

    ``Risk.kind`` 声明成 ``RiskKind``，pydantic 会在构造时校验，所以运行时
    **不可能**出现枚举外的值——那个 ``.get(kind, GROUP_DATA)`` 的默认分支
    是防御性的，不可达。（我第一版就是 ``object.__setattr__`` 绕开校验去测
    那个分支，等于测一个不存在的情形，改坏 ``GROUP_DATA`` 的值它照样绿。）

    真正会发生的是**新增一种风险但忘了加进映射表**：此时它被 ``.get`` 兜底
    到「资料待补」组——不会消失，但会归错组。归错组比消失更难发现：
    用户看到那条提醒了，只是去错了地方找原因。

    这条测试把「映射表与枚举同步」变成硬约束，与
    ``test_action_kinds_cover_all_action_risk_kinds`` 同源。
    """
    from plugins.v3.ptrulekeeper.models import RISK_GROUP_OF, RiskKind

    missing = [kind.value for kind in RiskKind if kind.value not in RISK_GROUP_OF]
    assert not missing, (
        f"这些风险种类没有归属组：{missing}。"
        "它们会被 .get() 兜底到「资料待补」——用户看到提醒了，但会去错地方找原因"
    )

    # 反向：映射表里不该有枚举里已经删掉的键（改枚举名后残留的死条目）
    known = {kind.value for kind in RiskKind}
    stale = [key for key in RISK_GROUP_OF if key not in known]
    assert not stale, f"映射表里有已不存在的风险种类：{stale}"


# ---------------------------------------------------------------- 单站字段


def test_site_payload_gives_formatted_texts():
    """
    容量与数量必须在后端格式化好，前端不重算。

    ``seeding_text`` 尤其不能在浏览器里做：``toLocaleString`` 在中文环境下
    会把 12345 写成「1.2万」，而这里要的是「12,345」——同一个数字两种写法，
    用户会以为单位不同。
    """
    view = _view("a.com", rule=_rule("a.com"),
                 upload=49.82 * _TB, download=1 * _TB,
                 seeding=12345, seeding_size=2 * _TB, bonus=1234567)
    data = payload.site_payload(view)

    assert data["upload_text"] == "49.82T"
    assert data["seeding_text"] == "12,345"
    assert data["bonus_text"] == "1,234,567"


def test_missing_values_use_dash_not_zero():
    """缺失一律「—」。0 会被读成「采到了，是零」。"""
    data = payload.site_payload(_view("a.com"))
    assert data["upload_text"] == "—"
    assert data["seeding_text"] == "—"
    assert data["bonus_text"] == "—"


def test_key_items_flag_missing_vs_none():
    """
    「未查到」与「无」是两件事：前者缺资料，后者站点明确说没有。

    ``missing`` 只在真的没有资料时为 True。混起来会让用户去补一条
    已经有的资料，或者反过来以为站点没有要求。
    """
    # hr_mode=NONE 是「站点明说没有 H&R」，不算缺资料
    view = _view("a.com", rule=_rule("a.com", hr_mode=HrMode.NONE))
    items = {item["label"]: item for item in payload.site_payload(view)["key_items"]}

    assert items["H&R"]["value"] == "无"
    assert items["H&R"]["missing"] is False, "站点明说没有 H&R，不该标成「缺资料」"

    # 完全没档案 → 三项都是 missing
    bare = {i["label"]: i for i in payload.site_payload(_view("b.com"))["key_items"]}
    assert bare["H&R"]["value"] == "未查到"
    assert bare["H&R"]["missing"] is True


def test_hr_summary_does_not_repeat_the_label():
    """
    H&R 一栏的值里不能再出现「H&R」。

    标签已经写了「H&R」，若值用 ``hr_mode.label``（「全站 H&R」），
    拼起来就是「H&R 全站 H&R 72h」——同一行说了两遍。这是截图核对时
    才发现的，读代码各自检查都"对"，守据必须落在**拼好的字符串**上。
    """
    from plugins.v3.ptrulekeeper.models import hr_summary

    rule = _rule("a.com", hr_mode=HrMode.FULL, hr_seed_hours=72)
    value = hr_summary(rule)
    assert "H&R" not in value, f"值里又出现了「H&R」：{value!r}"
    assert value == "全站 72h"


def test_login_missing_accepts_sealed_days():
    """
    「封存 N 天」也是一种答案，不能判成「未查到」。

    只看 ``login_ban_days`` 会把封存天数当成没资料，用户就会去补一条
    已经有的东西。

    **必须经 ``site_payload`` 取 ``key_items``**，不能直接调 ``login_summary``：
    真正决定「标不标缺资料」的是 ``payload._login_missing``，而 ``login_summary``
    天然就认识封存天数。先前这条用例断言的是后者，于是把 ``_login_missing``
    改坏它纹丝不动——名字里有 "missing"，测的却不是 missing，是假守卫
    （见 MEMORY.md「假守卫四种形态」第 ③ 种）。
    """
    view = _view("a.com", rule=_rule("a.com", login_ban_days_sealed=30))
    items = {item["label"]: item for item in payload.site_payload(view)["key_items"]}

    assert items["封号"]["value"] == "封存 30 天"
    assert items["封号"]["missing"] is False, (
        "封存天数是明确答案，不该标成「缺资料」——用户会去补一条已经有的东西")

    # 反向：两样都空着才是真缺资料，别让它退化成「永远不缺」
    blank = _view("b.com", rule=_rule("b.com"))
    blank_items = {i["label"]: i for i in payload.site_payload(blank)["key_items"]}
    assert blank_items["封号"]["missing"] is True


# ---------------------------------------------------------------- 整体契约


def test_payload_is_json_serializable():
    """不可序列化宿主前端直接白屏。"""
    import json

    views = [_view("a.com", rule=_rule("a.com"), upload=1 * _TB)]
    data = _payload(views, [_risk()])
    json.dumps(data, ensure_ascii=False)


def test_every_site_in_payload_has_key_items():
    """
    每个站点都要有 ``key_items``，即使没有规则。

    前端按 ``v-for="item in site.key_items"`` 渲染。缺这个字段时 Vue 会
    渲染出一个空的行首——比不渲染更难看，而且在窄屏上会挤掉站名。
    没有规则时它给三项「未查到」，这是有意义的展示（说明缺哪三项）。
    """
    data = _payload([_view("a.com"), _view("b.com", rule=_rule("b.com"))])
    for site in data["sites"]:
        assert "key_items" in site, f"{site['domain']} 缺 key_items"
        assert len(site["key_items"]) >= 3
