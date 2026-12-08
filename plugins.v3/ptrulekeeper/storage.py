"""
规则库的持久化。

## 为什么用 ``get_data()/save_data()`` 而不是插件自有数据库

宿主提供了两种落盘方式：``get_data()``（JSON 文件）和 ``get_database()``（插件自有表）。
这里选前者，理由是本插件的数据形态决定的：

1. **数据量极小**：几十到几百条规则，每条不到 1KB，JSON 完全够用。
2. **需要人能直接看和改**：规则写错了用户想自己修 JSON，落成表就做不到了。
3. **需要能导出分享**：规则库是社区知识，用户之间应该能互相交换。JSON 天然可导出，
   数据库表还得另写序列化。
4. **不需要并发写**：只有用户在页面上点保存时写，不存在多进程竞争。

``get_database()`` 适合的是"有查询需求、有增长预期、需要事务"的数据，本插件都不沾。

## 读失败不能抛

存储里的 JSON 可能来自旧版本、可能被用户手改坏。这里全部走"能读多少读多少"：
坏掉的单条规则跳过并记日志，整体结构损坏则回落空库。插件页面永远能打开。
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.sdk.logging import logger

from .models import Confidence, RuleSource, SiteRule

# 存储键。改成常量而不是散落的字符串，避免写错一处就静默丢数据。
KEY_RULES = "rules"        # 用户录入与导入的规则
KEY_META = "meta"          # 元信息：上次盘点时间、数据版本等
KEY_STATE = "notify_state"  # 通知去重状态

# 元信息的当前结构版本。将来改结构时靠它判断要不要迁移。
META_SCHEMA = 2


class RuleStore:
    """
    规则库读写。

    刻意不依赖插件实例：宿主方法通过构造参数注入。这样单元测试里可以用字典模拟，
    不需要起整个 MoviePilot。
    """

    def __init__(
        self,
        getter: Callable[[str], Any],
        setter: Callable[[str, Any], None],
    ) -> None:
        """
        :param getter: 读取函数，签名 ``(key) -> Any``
        :param setter: 写入函数，签名 ``(key, value) -> None``
        """
        self._getter = getter
        self._setter = setter

    # ------------------------------------------------------------------ 规则

    def load_rules(self) -> Tuple[Dict[str, SiteRule], List[str]]:
        """
        读取用户录入与导入的规则。

        :return: (域名 → 规则, 警告列表)。结构损坏时返回空库并附警告
        """
        warnings: List[str] = []
        raw = self._safe_get(KEY_RULES, warnings)
        if raw is None:
            return {}, warnings
        if not isinstance(raw, dict):
            warnings.append("规则库数据结构异常（应为字典），已按空库处理")
            return {}, warnings

        rules: Dict[str, SiteRule] = {}
        for domain, item in raw.items():
            if not isinstance(item, dict):
                warnings.append(f"跳过规则 {domain}：内容不是对象")
                continue
            try:
                payload = dict(item)
                # 域名以 key 为准，防止内容里写错导致索引与内容不一致
                payload["domain"] = str(domain).strip().lower()
                rule = SiteRule(**payload)
            except Exception as err:  # noqa: BLE001 - 单条坏数据不能整库拖死
                logger.warning(f"PT 规则助手：规则 {domain} 解析失败：{err}")
                warnings.append(f"跳过规则 {domain}：字段不合法")
                continue
            rules[rule.domain] = rule

        return rules, warnings

    def save_rules(self, rules: Dict[str, SiteRule]) -> None:
        """整库覆盖写入。"""
        payload = {domain: _dump_rule(rule) for domain, rule in rules.items()}
        self._setter(KEY_RULES, payload)

    # ------------------------------------------------------------------ 元信息

    def load_meta(self) -> Dict[str, Any]:
        """读取元信息。缺失或损坏时返回带默认值的字典。"""
        warnings: List[str] = []
        raw = self._safe_get(KEY_META, warnings)
        meta = raw if isinstance(raw, dict) else {}
        meta.setdefault("schema", META_SCHEMA)
        meta.setdefault("last_check_at", "")
        meta.setdefault("last_notify_at", "")
        meta.setdefault("data_version", "")
        return meta

    def save_meta(self, meta: Dict[str, Any]) -> None:
        """写入元信息。"""
        payload = dict(meta)
        payload["schema"] = META_SCHEMA
        self._setter(KEY_META, payload)

    # ------------------------------------------------------------------ 通知状态

    def load_notify_state(self) -> Dict[str, Any]:
        """读取通知去重状态。"""
        warnings: List[str] = []
        raw = self._safe_get(KEY_STATE, warnings)
        return raw if isinstance(raw, dict) else {}

    def save_notify_state(self, state: Dict[str, Any]) -> None:
        """写入通知去重状态。"""
        self._setter(KEY_STATE, dict(state))

    # ------------------------------------------------------------------ 内部

    def _safe_get(self, key: str, warnings: List[str]) -> Any:
        """读一个键，把宿主异常转成警告而不是抛出。"""
        try:
            return self._getter(key)
        except Exception as err:  # noqa: BLE001 - 宿主存储异常不阻断页面
            logger.error(f"PT 规则助手：读取数据 {key} 失败：{type(err).__name__}: {err}")
            warnings.append(f"读取数据 {key} 失败：{err}")
            return None


def _dump_rule(rule: SiteRule) -> Dict[str, Any]:
    """
    把规则序列化成可 JSON 落盘的结构。

    用 ``mode="json"`` 让枚举落成字符串值，避免下次读回来时 pydantic 对 Enum
    做二次转换时出错（直接 json.dumps 一个 Enum 会 TypeError）。
    """
    return rule.model_dump(mode="json", exclude_none=False)


# ---------------------------------------------------------------------- 导入导出


def export_bundle(rules: Dict[str, SiteRule], meta: Optional[Dict[str, Any]] = None) -> str:
    """
    导出为可分享的 JSON 文本。

    导出内容包含 ``source``/``confidence``，接收方能看出哪条是别人手填的、
    哪条来自内置预置。不带这两个字段的分享包等于让别人盲目相信一堆来路不明的数字。

    :param rules: 要导出的规则
    :param meta: 可选的元信息
    :return: JSON 文本
    """
    bundle = {
        "format": "ptrulekeeper.rules",
        "version": 1,
        "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "meta": dict(meta or {}),
        "rules": [_dump_rule(rule) for rule in rules.values()],
    }
    return json.dumps(bundle, ensure_ascii=False, indent=2)


def import_bundle(
    text: str,
    mark_source: RuleSource = RuleSource.IMPORTED,
) -> Tuple[Dict[str, SiteRule], List[str]]:
    """
    解析导入包。

    两种格式都接受：本插件导出的 ``{"rules": [...]}`` 结构，以及赤裸的
    ``{"域名": {...}}`` 字典。后者是为了让用户能直接粘贴别人手写的片段。

    导入的规则一律打上 ``IMPORTED`` 并降级为 ``UNVERIFIED``——别人分享的规则
    没有理由比内置预置更可信，用户得自己核对过才算数。

    :param text: JSON 文本
    :param mark_source: 导入后的来源标记
    :return: (规则字典, 问题列表)
    """
    problems: List[str] = []
    try:
        data = json.loads(text)
    except json.JSONDecodeError as err:
        return {}, [f"JSON 解析失败（第 {err.lineno} 行）：{err.msg}"]

    if isinstance(data, dict) and isinstance(data.get("rules"), list):
        items: List[Any] = data["rules"]
    elif isinstance(data, dict):
        # 赤裸的 域名→规则 字典
        items = [
            {**value, "domain": key}
            for key, value in data.items()
            if isinstance(value, dict)
        ]
    elif isinstance(data, list):
        items = data
    else:
        return {}, ["导入内容格式无法识别：需要规则数组或 域名→规则 字典"]

    rules: Dict[str, SiteRule] = {}
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            problems.append(f"第 {index} 条：不是对象，已跳过")
            continue
        payload = dict(item)
        domain = str(payload.get("domain") or "").strip().lower()
        if not domain:
            problems.append(f"第 {index} 条：缺少 domain，已跳过")
            continue
        payload["domain"] = domain
        payload["source"] = mark_source.value
        payload["confidence"] = Confidence.UNVERIFIED.value
        try:
            rules[domain] = SiteRule(**payload)
        except Exception as err:  # noqa: BLE001
            problems.append(f"第 {index} 条（{domain}）：{_brief_error(err)}")
            continue

    if not rules and not problems:
        problems.append("导入包里没有规则")
    return rules, problems


def _brief_error(err: Exception) -> str:
    """
    把 pydantic 校验错误压成一行人话。

    完整错误有几十行，直接塞进页面或通知里没法看。这里只取字段名和原因。
    """
    errors = getattr(err, "errors", None)
    if callable(errors):
        try:
            parts = []
            for item in errors()[:3]:
                loc = ".".join(str(x) for x in item.get("loc", ()))
                msg = str(item.get("msg", "")).split("\n")[0]
                parts.append(f"{loc} {msg}".strip())
            if parts:
                return "；".join(parts)
        except Exception:  # noqa: BLE001 - 格式化失败就回落到 str(err)
            pass
    return str(err).split("\n")[0]
