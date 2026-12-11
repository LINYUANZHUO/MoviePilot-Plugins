"""
规则库的合并与检索。

## 三层优先级

规则数据有三个来路，可信度从高到低：

1. **用户手动录入**（``RuleSource.USER``）——用户自己对着站点规则页填的，最可信
2. **导入包**（``RuleSource.IMPORTED``）——别人分享的，可能准可能过时
3. **内置预置**（``RuleSource.BUILTIN``）——本插件附带的起点数据

合并规则：**同一字段，高层覆盖低层；高层没填的字段，保留低层的值。**

## 为什么逐字段合并而不是整条覆盖

如果用户只补了一条"保种 24 小时"，整条覆盖会把内置预置里的"150 天不登录封号"
一起抹掉，用户反而丢失信息。逐字段合并才能做到"用户改哪项就是哪项"。

代价是必须记录每个字段的来源（``SiteRule.field_sources``），否则合并后
无法说清"这个 24 小时是用户填的，那个 150 天是预置里抄的"——而这正是
本插件要解决的问题：让用户知道哪些信息可以信。

## 整条 confidence 由用户显式控制，不自动推导

一个容易被做错的地方：试图从"字段来源"自动推断整条规则是否可信。

这条路走不通。用户补了一个字段，不代表其余字段被核对过；反过来，用户没动任何字段，
也可能已经逐条比对过预置原文、只是懒得改。**"已核对"是人的判断，不是能算出来的属性。**
任何自动推导都会给出用户没做过的承诺。

所以这里的规则很简单：

- 用户保存规则时自己选 ``confidence``，选了「已核对」就是已核对。
- 用户没选（默认未核对），整条就是未核对——即使字段值全对。
- 单纯的内置预置沿用预置自己的标记。

``field_sources`` 只用于展示"这个数字是谁填的"，不参与 confidence 计算。
``infer_confidence()`` 提供一个推断结果，但那只是给页面提示用的建议
（"你有 3 个字段自己填了，可以核对后标为已核对"），绝不自动写入。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from app.sdk.logging import logger

from .builtin import BUILTIN_RULES, DATA_UPDATED_AT, DATA_VERSION
from .domains import longest_parent
from .domains import normalize_domain as _normalize_domain
from .models import Confidence, HrMode, RuleSource, SiteRule

# 合并时不参与"值覆盖"的元字段：它们是描述而非规则内容
_META_FIELDS = frozenset({
    "domain",
    "source",
    "confidence",
    "rule_text",
    "source_url",
    "updated_at",
    "field_sources",
})

# 判断"有没有填"时视为空的默认值。
# 注意：None 是"未知"，"" 是"没写"，两者都不算有值；但 0 和 False 是**有值**，
# 它们表达"确实是 0"和"确实不允许"，绝不能当空值处理。
_EMPTY_VALUES = (None, "")

# 各来源的可信度排序，用于 confidence 收缩计算（数字越小越可信）
_SOURCE_TRUST = {
    RuleSource.USER: 0,
    RuleSource.IMPORTED: 1,
    RuleSource.SCRAPED: 2,
    RuleSource.BUILTIN: 3,
}


def _is_filled(value: Any) -> bool:
    """判断一个字段是否有值。0 和 False 算有值。"""
    if isinstance(value, bool):
        return True
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return True
    return value not in _EMPTY_VALUES


def normalize_domain(domain: str) -> str:
    """
    域名归一化。实现在 :mod:`domains`，此处转发。

    保留这个转发是为了不让 ``ruleset.normalize_domain`` 的调用方全改一遍；
    实际逻辑只有一份，在 ``domains.normalize_domain``。
    """
    return _normalize_domain(domain)


def merge_rule(
    base: Optional[SiteRule],
    override: Optional[SiteRule],
) -> Optional[SiteRule]:
    """
    把两层规则合并成一条。

    :param base: 低优先级规则（如内置预置）
    :param override: 高优先级规则（如用户录入）
    :return: 合并结果；两者都为空时返回 None
    """
    if base is None and override is None:
        return None
    if base is None:
        return override.model_copy(deep=True) if override else None
    if override is None:
        return base.model_copy(deep=True)

    merged_data = base.model_dump()
    field_sources: Dict[str, str] = dict(base.field_sources or {})

    # base 里凡是"有值"的字段，先记上它自己的来源
    for field_name, value in base.model_dump(exclude=_META_FIELDS).items():
        if _is_filled(value):
            field_sources.setdefault(field_name, base.source.value)

    for field_name, value in override.model_dump(exclude=_META_FIELDS).items():
        if not _is_filled(value):
            # 高层没填，保留低层的值，来源也不动
            continue
        merged_data[field_name] = value
        field_sources[field_name] = override.source.value

    # 域名以规范形式为准，其余元字段偏向高优先级（它有更新的核对状态）
    merged_data["domain"] = normalize_domain(override.domain or base.domain)
    merged_data["name"] = override.name or base.name
    merged_data["rule_text"] = _merge_text(base.rule_text, override.rule_text)
    merged_data["source_url"] = override.source_url or base.source_url
    merged_data["updated_at"] = _later_date(base.updated_at, override.updated_at)
    merged_data["field_sources"] = field_sources

    # 来源取"贡献了最多字段的那一方"，让用户一眼看出这条主要来自哪里
    merged_data["source"] = _dominant_source(field_sources, override.source)

    # confidence 直接采用高优先级那层的值：那是人的判断，不推导。
    # 用户改过就是用户选过的状态；用户没改过就沿用预置的标记。
    merged_data["confidence"] = override.confidence.value

    try:
        merged = SiteRule(**merged_data)
    except Exception as err:  # noqa: BLE001 - 合并出脏数据时回落到高优先级那条
        logger.warning(f"PT 规则助手：合并规则 {override.domain} 失败，使用高优先级原始值：{err}")
        return override.model_copy(deep=True)

    return merged


# ---------------------------------------------------------------------- 导入合并


# 置信度的保守程度排序，用于「取更保守的那个」（数字越大越保守）
_CONFIDENCE_CAUTION = {
    Confidence.VERIFIED: 0,
    Confidence.STALE: 1,
    Confidence.UNVERIFIED: 2,
}


def merge_imported_rule(
    existing: Optional[SiteRule],
    incoming: SiteRule,
) -> Tuple[SiteRule, List[str]]:
    """
    把一条导入的规则并入已有规则，**逐字段**合并而不是整条替换。

    ## 为什么不能用 ``existing[domain] = incoming``

    那是最初的写法，代价实测是这样的：用户已经对着站点规则页核对过
    ``hdhome.org``（保种 72h、90 天封号、可脚本签到、带原文与链接，标为已核对），
    别人分享一个只写了 ``{"hdhome.org": {"hr_seed_hours": 48}}`` 的片段，
    导入后整条变成：

        hr_seed_hours=48, login_ban_days=None, checkin=None,
        rule_text="", source_url="", name="", confidence=unverified

    封号天数没了、签到方式没了、原文与链接没了——**用户自己的核对成果被一个
    只改一个数字的片段全抹掉**。而且界面上看不出发生过什么：那条规则还在，
    只是空了。用户下次看页面会以为「这站当初我就没填」。

    导入的本意是「补齐别人知道的」，不是「用别人的覆盖自己核对过的」。

    ## 与 ``merge_rule`` 的关系

    复用同一套字段覆盖语义（导入方写了就覆盖、没写就保留），但有三处不同：

    1. **置信度取更保守的一方**，而不是无条件采用覆盖方。``merge_rule`` 里
       ``override.confidence`` 是「人在页面上明确选的值」，可以用；这里导入方
       的 ``unverified`` 只是「他没核对过」的意思，不代表「用户核对过的作废」。
       无条件覆盖会把用户的已核对打成未核对——那是信息的净损失。
    2. **``source`` 永远不是导入方单独说了算**：字段级来源记进 ``field_sources``，
       整体来源仍按字段数投票（见 ``_dominant_source``）。
    3. **规则的「原文」类字段（``rule_text`` / ``source_url``）只在导入方确实
       提供了内容时才动**，且两边都有不同内容时都保留（``_merge_text``）。

    :param existing: 已有的用户规则，可能为 None（新增）
    :param incoming: 导入的规则
    :return: (合并结果, 冲突说明列表)。冲突说明只用于提示，不影响落库
    """
    if existing is None:
        return incoming, []

    conflicts: List[str] = []
    merged = merge_rule(existing, incoming)

    # merge_rule 无条件采用 override 的 confidence，这里把「保守优先」补回来。
    incoming_conf = incoming.confidence
    existing_conf = existing.confidence
    if _CONFIDENCE_CAUTION.get(incoming_conf, 2) < _CONFIDENCE_CAUTION.get(existing_conf, 2):
        # 导入方更「确定」，但那份确定不是针对用户账号核对的，不能往上抬
        merged.confidence = existing_conf
        if incoming_conf is Confidence.VERIFIED:
            conflicts.append(
                f"{incoming.domain}：导入方标注为已核对，但你原有的状态更保守，已保留原有标记"
            )
    else:
        merged.confidence = incoming_conf

    # 逐字段记下「导入改动了什么」，让用户知道哪些数字被覆盖了
    changed = _changed_fields(existing, incoming)
    if changed:
        conflicts.append(f"{incoming.domain}：被导入覆盖的字段 {', '.join(changed)}")

    return merged, conflicts


def _changed_fields(existing: SiteRule, incoming: SiteRule) -> List[str]:
    """
    列出导入方实际改动了值的字段。

    只统计「导入方填了值、且与原值不同」的字段——导入方没填的字段按合并语义
    保留原值，不算改动。``rule_text`` 与 ``source_url`` 也排除在外：它们经常
    是两边各有一份不同摘录、合并后都保留，列进「覆盖」会让人误以为原文丢了。
    """
    skip = _META_FIELDS | {"rule_text", "source_url", "name"}
    changed: List[str] = []
    # 用类而不是实例访问 model_fields：pydantic 2.11 起实例访问会发
    # PydanticDeprecatedSince211，且明确说 3.0 移除。这里传进来的可能是子类实例，
    # 所以取 type(existing) 而不是写死 SiteRule。
    for field_name in type(existing).model_fields:
        if field_name in skip:
            continue
        new_value = getattr(incoming, field_name, None)
        if not _is_filled(new_value):
            continue
        old_value = getattr(existing, field_name, None)
        if old_value != new_value:
            changed.append(field_name)
    return changed


def _merge_text(base_text: str, override_text: str) -> str:
    """
    合并规则原文。

    两边都有内容且不同时全部保留——本插件的原则是让用户自己判断，
    丢掉任何一方的原文都可能删掉关键条文。
    """
    base_text = (base_text or "").strip()
    override_text = (override_text or "").strip()
    if not base_text:
        return override_text
    if not override_text:
        return base_text
    if override_text in base_text:
        return base_text
    if base_text in override_text:
        return override_text
    return f"{override_text}\n\n[内置预置原文]\n{base_text}"


def _later_date(left: str, right: str) -> str:
    """取两个日期字符串里较晚的一个。格式不合法的一律忽略。"""
    candidates = [x for x in (left, right) if x and _parse_date(x)]
    if not candidates:
        return left or right or datetime.now().strftime("%Y-%m-%d")
    return max(candidates, key=lambda x: _parse_date(x) or datetime.min)


def _parse_date(text: str) -> Optional[datetime]:
    """宽容地解析日期，失败返回 None。"""
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text.strip()[:19], fmt)
        except ValueError:
            continue
    return None


def _dominant_source(field_sources: Dict[str, str], fallback: RuleSource) -> str:
    """
    判断这条规则主要由谁提供。

    按字段数投票，票数相同时取更可信的一方。用途是展示"这条规则主要来自 X"，
    不参与 confidence 计算。
    """
    if not field_sources:
        return fallback.value
    tally: Dict[str, int] = {}
    for raw in field_sources.values():
        tally[raw] = tally.get(raw, 0) + 1
    if not tally:
        return fallback.value

    def sort_key(item: Tuple[str, int]) -> Tuple[int, int]:
        raw, count = item
        try:
            trust = _SOURCE_TRUST[RuleSource(raw)]
        except ValueError:
            trust = 99
        # 票数多的优先；票数相同则更可信的优先
        return (-count, trust)

    return sorted(tally.items(), key=sort_key)[0][0]


def infer_confidence(rule: SiteRule) -> Confidence:
    """
    推断"建议"的置信度。

    **本函数的结果只用于页面提示，绝不自动写入规则。** 详见模块文档：
    是否核对过站点规则原文是人的判断，不能从字段来源算出来。

    用途：告诉用户"这条规则已经有 N 个关键字段是你自己填的，可以去站点核对后
    标为已核对"。是个提醒，不是判决。

    :param rule: 待分析规则
    :return: 建议的置信度
    """
    key_fields = (
        "hr_mode", "hr_seed_hours", "login_ban_days",
        "login_ban_days_sealed", "checkin",
    )
    filled = [f for f in key_fields if _is_filled(getattr(rule, f, None))]
    if not filled:
        return Confidence.UNVERIFIED

    user_filled = [f for f in filled if rule.source_of(f) is RuleSource.USER]
    # 关键字段全部由用户自己填写，才有资格建议标为已核对
    if len(user_filled) == len(filled) and len(filled) >= 2:
        return Confidence.VERIFIED
    return Confidence.UNVERIFIED


def apply_staleness(rule: SiteRule, months: int = 12) -> SiteRule:
    """
    按更新时间判断规则是否可能过时。

    "过时"不是凭感觉，而是看 ``updated_at`` 距今多久。站点规则是会变的：
    保种要求从 24h 提到 48h、H&R 从部分改全站，都是常见变更。

    :param rule: 待检查规则
    :param months: 超过多少个月视为可能过时
    :return: 可能已改动 confidence 的副本
    """
    if rule.confidence is Confidence.STALE:
        return rule
    updated = _parse_date(rule.updated_at)
    if updated is None:
        return rule
    threshold = datetime.now() - timedelta(days=int(months * 30.5))
    if updated < threshold:
        clone = rule.model_copy(deep=True)
        clone.confidence = Confidence.STALE
        return clone
    return rule


def build_ruleset(
    user_rules: Dict[str, SiteRule],
    include_builtin: bool = True,
    include_imported: bool = True,
    stale_months: int = 12,
) -> Dict[str, SiteRule]:
    """
    组装完整规则库：内置预置 + 用户录入，逐字段合并。

    :param user_rules: 用户录入与导入的规则（来自 storage）
    :param include_builtin: 是否合并内置预置
    :param include_imported: 是否纳入导入包来源的规则
    :param stale_months: 超过多少个月视为可能过时
    :return: 域名 → 合并后的规则
    """
    result: Dict[str, SiteRule] = {}

    if include_builtin:
        for rule in BUILTIN_RULES:
            domain = normalize_domain(rule.domain)
            if domain:
                result[domain] = rule.model_copy(deep=True)

    for raw_domain, rule in user_rules.items():
        if rule.source is RuleSource.IMPORTED and not include_imported:
            continue
        domain = normalize_domain(rule.domain or raw_domain)
        if not domain:
            continue
        # 只合并域名完全相同的两条。**不做跨域名的后缀合并。**
        #
        # 原先这里是 `result.get(domain) or _find_suffix(result, domain)`，
        # 即「库里有 example.com，用户录入 pt.example.com，就把两条合并成一条」。
        # 那是把一个查找操作当成了同一性判断：后缀匹配只说明「这条规则可能
        # 管得到那个域名」，不说明「这两个域名是同一个站」。
        #
        # 后果实测：内置 example.com 是 FULL / 72h，用户新建一个独立子站
        # pt.example.com 填 NONE，合并后 72h 仍然在，field_sources 标成 builtin，
        # 界面上是一个用户"确认过"的独立站，实际带着母站的保种要求。
        # 用户照此操作就是 H&R。
        #
        # 代价是父子域名同时存在时页面上会有两行。那是可接受的：两行都真实，
        # 用户一眼能看出哪个该核对。错误的合并则完全看不出来。
        base = result.get(domain)
        merged = merge_rule(base, rule)
        if merged is None:
            continue
        result[domain] = merged

    # 统一做一次时效性判定
    for domain, rule in list(result.items()):
        result[domain] = apply_staleness(rule, months=stale_months)

    return result


def _find_suffix(rules: Dict[str, SiteRule], domain: str) -> Optional[SiteRule]:
    """
    在已有规则里找域名后缀匹配的那条。

    用于处理 ``example.com`` 与 ``pt.example.com`` 这类差异。

    ## 两个必须守住的约束

    **一、单向**。只有「库里有父域、查询的是子域」才匹配。反方向
    （库里存 ``pt.example.com``，查询 ``example.com``）不匹配——那不是
    同一个站点的两种写法，而是两个不同的站。原先这里写成
    ``a.endswith("." + b) or b.endswith("." + a)``，于是内置的
    ``pt.btschool.club`` 会去回答 ``btschool.club`` 的查询，把一个具体子域
    的 336 小时保种要求套到范围更大的母域上。

    **二、最长优先**。库里有 ``example.com`` 和 ``pt.example.com`` 两条时，
    ``a.pt.example.com`` 两个都命中。原先按字典顺序取第一个命中，于是
    **结果取决于用户先录哪个站**：父域先录得到母站规则，子域先录得到子站
    规则。这比"选错"更糟，因为它意味着同样的数据在不同环境下给出不同答案。

    :param rules: 规则库
    :param domain: 要查询的域名（已归一化）
    :return: 匹配到的规则；没有则 None
    """
    parent = longest_parent(domain, rules)
    if parent is None:
        return None
    return rules[parent]


def find_rule(rules: Dict[str, SiteRule], domain: str, site_name: str = "") -> Optional[SiteRule]:
    """
    在规则库里找一条规则。

    匹配顺序：全等 → 后缀 → 中文名。越靠后越可能是巧合，所以放最后。

    :param rules: 规则库
    :param domain: 站点域名
    :param site_name: 站点名，用于兜底
    :return: 匹配到的规则；没有则 None
    """
    target = normalize_domain(domain)
    if target:
        exact = rules.get(target)
        if exact is not None:
            return exact
        suffix = _find_suffix(rules, target)
        if suffix is not None:
            return suffix

    name = (site_name or "").strip()
    if name:
        for rule in rules.values():
            if rule.name and rule.name == name:
                return rule
    return None


def search_rules(
    rules: Dict[str, SiteRule],
    keyword: str,
    search_text: bool = True,
) -> List[SiteRule]:
    """
    按关键词搜索规则。

    搜索范围包括域名、中文名、补充说明，可选包含规则原文——用户常记得
    "那个说要保种两天的站"，但不记得域名。

    :param rules: 规则库
    :param keyword: 关键词
    :param search_text: 是否搜索 rule_text 原文
    :return: 匹配的规则列表
    """
    text = (keyword or "").strip().lower()
    if not text:
        return list(rules.values())

    matched: List[SiteRule] = []
    for rule in rules.values():
        haystack = [
            rule.domain.lower(),
            rule.name.lower(),
            rule.special_note.lower(),
            rule.box_note.lower(),
            rule.multi_ip_note.lower(),
            rule.checkin_note.lower(),
            rule.upload_limit_note.lower(),
        ]
        if search_text:
            haystack.append(rule.rule_text.lower())
        if any(text in field for field in haystack if field):
            matched.append(rule)
    return matched


def ruleset_stats(rules: Dict[str, SiteRule]) -> Dict[str, Any]:
    """
    统计规则库状况，用于页面顶部概览和通知摘要。

    ``incomplete`` 与 ``stale`` 是重点：这两个数字直接告诉用户
    "你的规则库有多少地方靠不住"。
    """
    total = len(rules)
    by_source: Dict[str, int] = {}
    by_confidence: Dict[str, int] = {}
    incomplete: List[str] = []
    hr_partial = hr_full = 0
    checkin_available = 0
    force_manual: List[str] = []

    for domain, rule in rules.items():
        by_source[rule.source.value] = by_source.get(rule.source.value, 0) + 1
        by_confidence[rule.confidence.value] = by_confidence.get(rule.confidence.value, 0) + 1
        if not rule.is_complete():
            incomplete.append(domain)
        if rule.hr_mode is HrMode.PARTIAL:
            hr_partial += 1
        elif rule.hr_mode is HrMode.FULL:
            hr_full += 1
        if rule.checkin is not None and rule.checkin.value != "none":
            checkin_available += 1
        if rule.force_manual_login:
            force_manual.append(domain)

    return {
        "total": total,
        "by_source": by_source,
        "by_confidence": by_confidence,
        "incomplete": incomplete,
        "incomplete_count": len(incomplete),
        "hr_partial": hr_partial,
        "hr_full": hr_full,
        "checkin_available": checkin_available,
        "force_manual_login": force_manual,
        "data_version": DATA_VERSION,
        "data_updated_at": DATA_UPDATED_AT,
    }
