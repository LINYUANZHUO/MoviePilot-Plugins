"""
导入必须逐字段合并，不能整条替换。

## 这组用例守的是一个已经真实发生过的数据毁损

最初的导入写法是 ``existing[domain] = incoming``——整条替换。看着很自然
（"导入就是把别人的规则写进来"），代价是这样：

用户已经对着站点规则页核对过 ``hdhome.org``：

    hr_mode=full, hr_seed_hours=72, hr_deadline_days=14,
    login_ban_days=90, checkin=scriptable,
    rule_text="原文…", source_url="https://hdhome.org/rules.php",
    confidence=verified

别人分享一个只写了 ``{"hdhome.org": {"hr_seed_hours": 48}}`` 的片段。
导入后整条变成：

    hr_seed_hours=48, login_ban_days=None, checkin=None,
    rule_text="", source_url="", name="", confidence=unverified

**用户自己的核对成果被一个只改一个数字的片段全抹掉**，而界面上那条规则
还在——只是空了。他不会看到"被覆盖"的提示，下次看页面只会以为
"这站当初我就没填"。

这类缺陷最坏的地方是**静默**：不报错、不告警、页面不坏，只是数据没了。

## 判据不是「字段有没有被写」，而是「没写的字段有没有被清空」

只断言"导入的字段生效了"是没用的——整条替换也能让那个字段生效。
必须同时断言"导入方没提供的字段保持原样"，那才是区分两种实现的判据。
"""

from __future__ import annotations

import pytest

from plugins.v3.ptrulekeeper.models import (
    CheckinMode,
    Confidence,
    HrMode,
    RuleSource,
    SiteRule,
)
from plugins.v3.ptrulekeeper.ruleset import merge_imported_rule
from plugins.v3.ptrulekeeper.storage import import_bundle


# ------------------------------------------------------------------ 夹具


def _verified_rule() -> SiteRule:
    """一条用户已核对过的完整规则。这是「不能被抹掉」的那份数据。"""
    return SiteRule(
        domain="hdhome.org",
        name="家园",
        source=RuleSource.USER,
        confidence=Confidence.VERIFIED,
        hr_mode=HrMode.FULL,
        hr_seed_hours=72,
        hr_deadline_days=14,
        hr_ratio_escape=1.2,
        checkin=CheckinMode.SCRIPTABLE,
        login_policy="any_visit",
        login_ban_days=90,
        brush_allowed=False,
        rule_text="原文：H&R 保种 72 小时或分享率 1.2",
        source_url="https://hdhome.org/rules.php",
    )


def _import(text: str) -> SiteRule:
    """走真实的导入解析路径，不要手搓 SiteRule——否则测不到解析环节。"""
    rules, problems = import_bundle(text)
    assert not problems, f"导入包解析出错：{problems}"
    assert len(rules) == 1
    return next(iter(rules.values()))


# ------------------------------------------------------------------ 核心契约


def test_partial_import_keeps_fields_it_did_not_mention():
    """
    只提一个字段的导入包，不得清空其余字段。

    这条是整个文件的中心：整条替换在这里会一次性挂掉七八个断言。
    """
    existing = _verified_rule()
    incoming = _import('{"hdhome.org": {"hr_seed_hours": 48}}')

    merged, _ = merge_imported_rule(existing, incoming)

    # 导入方明确写的字段：生效
    assert merged.hr_seed_hours == 48
    # 导入方没提的字段：**一个都不能丢**
    assert merged.hr_mode is HrMode.FULL
    assert merged.hr_deadline_days == 14
    assert merged.hr_ratio_escape == 1.2
    assert merged.checkin is CheckinMode.SCRIPTABLE
    assert merged.login_ban_days == 90
    assert merged.brush_allowed is False
    # 元信息也要在：原文、链接、中文名
    assert merged.rule_text == "原文：H&R 保种 72 小时或分享率 1.2"
    assert merged.source_url == "https://hdhome.org/rules.php"
    assert merged.name == "家园"


def test_import_takes_the_more_conservative_confidence():
    """
    合并置信度时取**更保守**的一方：已核对 + 未核对 → 未核对。

    ## 为什么名字不是「不降级」

    这条用例原来是 ``test_partial_import_does_not_downgrade_verified_confidence``
    + "不能把已核对打成未核对"，而断言写的是 ``is UNVERIFIED``——**名字和
    断言相反**。读名字的人会以为降级是被禁止的，然后去「修」合并函数，
    把正确行为改坏；或者觉得这条与下一条重复而删掉。
    判据是「名与断言必须同向」，不是「名字听起来合理」。

    ## 为什么降级而不是保留已核对

    导入包的 ``confidence`` 一律是 ``unverified``（``import_bundle`` 的固定
    行为：别人分享的规则没理由比内置预置更可信）。混进了一个别人给的数字之后，
    整条规则就不能再替你作证——哪怕那个数字恰好与你核对过的一致。
    「未核对」只影响提示强度，不影响数据完整性，所以这是可接受的降级。
    真正要防的是**反向**（见下一条）：不能因为导入方声称已核对就往上抬。
    """
    existing = _verified_rule()
    incoming = _import('{"hdhome.org": {"hr_seed_hours": 48}}')

    merged, _ = merge_imported_rule(existing, incoming)

    assert merged.confidence is Confidence.UNVERIFIED


def test_import_cannot_upgrade_confidence_too():
    """
    反方向必须被挡住：导入方声称「已核对」，不能把用户的「未核对」抬上去。

    这条比上一条更重要。「已核对」是本插件对用户的承诺，只能由用户自己给。
    一个陌生人的分享包说自己核对过，没有理由替他背书——升级比降级更危险：
    降级只是提示变弱，升级会让用户**跳过自己复核这一步**。

    参数化四种组合，把「取更保守」钉成一张表。只测其中两种的话，
    把「保留原有」那支写反仍然全绿。
    """
    # (原有, 导入方, 期望) —— 期望恒为更保守的一方
    combos = [
        (Confidence.VERIFIED, Confidence.UNVERIFIED, Confidence.UNVERIFIED),
        (Confidence.UNVERIFIED, Confidence.VERIFIED, Confidence.UNVERIFIED),
        (Confidence.VERIFIED, Confidence.VERIFIED, Confidence.VERIFIED),
        (Confidence.UNVERIFIED, Confidence.UNVERIFIED, Confidence.UNVERIFIED),
        (Confidence.STALE, Confidence.VERIFIED, Confidence.STALE),
        (Confidence.VERIFIED, Confidence.STALE, Confidence.STALE),
    ]
    for existing_conf, incoming_conf, expected in combos:
        existing = _verified_rule()
        existing.confidence = existing_conf
        # 手工造：import_bundle 会强制把导入条目改成 unverified，
        # 所以绕过它，直接模拟「将来某个导入路径允许带 confidence」
        incoming = _import('{"hdhome.org": {"hr_seed_hours": 48}}')
        incoming.confidence = incoming_conf

        merged, _ = merge_imported_rule(existing, incoming)

        assert merged.confidence is expected, (
            f"原有 {existing_conf.value} + 导入 {incoming_conf.value} "
            f"得到 {merged.confidence.value}，应为更保守的 {expected.value}"
        )


def test_refusing_an_upgrade_is_reported_to_the_user():
    """
    「拒绝抬高」这件事要能说出来，不能悄悄忽略。

    静默拒绝与静默接受在数据上一样（都保持未核对），但信任完全不同：说了，
    用户知道自己的「未核对」是被**刻意**保住的；不说，用户看到导入包里写着
    「已核对」而自己的仍是未核对，会以为导入没生效。

    这条原来挂在 ``test_import_cannot_upgrade_confidence_too`` 里，把它改成
    参数化循环后那句断言被挤掉了——**重构测试时丢掉一条断言，是覆盖率的净损失，
    而测试数量还从 15 变成了 15**（改名抵消了）。所以单独拆出来。
    """
    existing = SiteRule(domain="hdhome.org", confidence=Confidence.UNVERIFIED,
                        hr_seed_hours=48)
    incoming = _import('{"hdhome.org": {"hr_seed_hours": 48}}')
    incoming.confidence = Confidence.VERIFIED

    _merged, notes = merge_imported_rule(existing, incoming)

    assert any("已核对" in note for note in notes), (
        f"抬高被拒却没有提示；notes={notes}"
    )


def test_new_domain_is_added_as_is():
    """库里没有的域名：原样加入，不该被"合并"出奇怪结果。"""
    incoming = _import('{"newsite.org": {"hr_seed_hours": 24}}')

    merged, notes = merge_imported_rule(None, incoming)

    assert merged.domain == "newsite.org"
    assert merged.hr_seed_hours == 24
    assert notes == []


def test_import_reports_which_fields_it_overwrote():
    """
    被覆盖的字段要报出来，用户才知道哪个数字变成了别人给的。

    「静默覆盖」和「明确覆盖」在数据上一样，在信任上完全不同：
    前者用户没法复核，后者他能对着原文查那个字段。
    """
    existing = _verified_rule()
    incoming = _import('{"hdhome.org": {"hr_seed_hours": 48, "login_ban_days": 60}}')

    _, notes = merge_imported_rule(existing, incoming)

    joined = " ".join(notes)
    assert "hr_seed_hours" in joined
    assert "login_ban_days" in joined


def test_import_does_not_report_unchanged_fields():
    """
    值没变的字段不该报成「覆盖」。否则导一份和自己一样的包，
    会列出二十个「被覆盖」，用户以为全乱了。
    """
    existing = _verified_rule()
    incoming = _import('{"hdhome.org": {"hr_seed_hours": 72}}')  # 一模一样的值

    _, notes = merge_imported_rule(existing, incoming)

    assert not any("被导入覆盖" in note for note in notes), notes


def test_import_keeps_both_rule_texts_when_they_differ():
    """
    两边都有不同原文摘录时都保留。

    丢掉任何一方的原文都可能删掉关键条文——本插件整个价值就在「有原文可查」。
    """
    existing = _verified_rule()
    incoming = _import('{"hdhome.org": {"rule_text": "别的来源写的另一段"}}')

    merged, _ = merge_imported_rule(existing, incoming)

    assert "原文：H&R 保种 72 小时或分享率 1.2" in merged.rule_text
    assert "别的来源写的另一段" in merged.rule_text


@pytest.mark.parametrize(
    "field, value",
    [
        ("hr_seed_hours", 48),
        ("login_ban_days", 60),
        ("hr_mode", "partial"),
        ("checkin", "manual"),
        ("brush_allowed", True),
        ("box_allowed", True),
    ],
)
def test_every_field_merges_independently(field, value):
    """
    逐字段语义要覆盖所有字段，不能只对数字字段生效。

    参数化是刻意的：这条契约的对象是「每个字段」，不是「某一个字段」。
    写死一个字段的话，将来某个字段被特殊处理后仍然全绿。
    """
    existing = _verified_rule()
    incoming = _import(f'{{"hdhome.org": {{"{field}": {_json_literal(value)}}}}}')

    merged, _ = merge_imported_rule(existing, incoming)

    actual = getattr(merged, field)
    # 字段类型不统一：hr_seed_hours 是 float（48 存成 48.0）、枚举要取 .value、
    # 布尔要防 True == 1。按类型分支比较，别用字符串比较——那会把 48 和 48.0
    # 判成不相等，测的是格式化而不是语义。
    if isinstance(value, bool):
        assert actual is value
    elif isinstance(value, (int, float)):
        assert float(actual) == float(value)
    else:
        assert getattr(actual, "value", actual) == value
    # 且其余关键字段仍在
    assert merged.domain == "hdhome.org"
    assert merged.source_url == "https://hdhome.org/rules.php"


def _json_literal(value) -> str:
    """把 python 值写成 JSON 字面量，供拼导入包用。"""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return f'"{value}"'
    return str(value)


def test_builtin_rule_is_also_protected():
    """
    内置预置也要受保护。

    用户可能对一个内置站补了「90 天封号」并标为已核对，此时再导入一份
    只写了 H&R 的社区包。整条替换会让那个 90 天消失，而内置预置本来就没有它。
    """
    existing = SiteRule(
        domain="m-team.io",
        name="馒头",
        source=RuleSource.USER,      # 用户在内置预置上补过字段，来源已记为 user
        confidence=Confidence.VERIFIED,
        hr_mode=HrMode.PARTIAL,
        hr_seed_hours=72,
        login_ban_days=90,
    )
    incoming = _import('{"m-team.io": {"hr_seed_hours": 48}}')

    merged, _ = merge_imported_rule(existing, incoming)

    assert merged.login_ban_days == 90, "内置站上补的字段不能被导入抹掉"
    assert merged.hr_mode is HrMode.PARTIAL
    assert merged.hr_seed_hours == 48


# ------------------------------------------------------------------ 文案一致性


def test_config_hint_does_not_promise_full_replace():
    """
    配置页的说明文字必须与新行为一致。

    这条不是形式主义。旧文案只写「粘贴后点保存即导入」，而当时的实现是
    **整条替换**——用户照文案操作，贴一个只写了一个字段的片段，就把自己
    已核对过的其余字段清空了，而且界面上完全看不出来。

    「照着文案做了一件有害的事」只有把文案与实现放在一起看才查得出。
    """
    from plugins.v3.ptrulekeeper.page import build_form

    text = _form_texts(build_form())
    joined = " ".join(text)

    assert "粘贴后点下方「保存」即导入" in joined, "导入说明不见了"
    assert "其他字段保持不变" in joined or "其余字段" in joined, (
        "说明里必须讲清「没写的字段不会被清空」，否则用户不敢只填一部分"
    )


def _form_texts(node) -> list:
    """
    收集表单树里的所有文本。

    **只沿 ``content`` 递归**，不扫 ``node.values()``：``props`` 里也含
    ``hint`` / ``label`` 等字符串，两边都收会让同一句话出现两次，
    让「出现几次」类断言失真（这个坑在 ``test_paste_import.py`` 里踩过）。
    这里虽然只做包含性断言，仍按同一规则写，避免以后改成计数断言时踩雷。
    """
    out = []
    if isinstance(node, dict):
        if isinstance(node.get("text"), str):
            out.append(node["text"])
        props = node.get("props")
        if isinstance(props, dict):
            for key in ("label", "hint", "placeholder", "title"):
                if isinstance(props.get(key), str):
                    out.append(props[key])
        for child in node.get("content") or []:
            out.extend(_form_texts(child))
    elif isinstance(node, list):
        for child in node:
            out.extend(_form_texts(child))
    return out
