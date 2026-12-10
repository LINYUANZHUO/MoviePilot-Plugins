"""
域名归属判定，全插件唯一一份。

## 为什么单独成模块

这套「``pt.example.com`` 算不算 ``example.com``」的判断，原先在五个地方
各写了一遍，而且每一份都写错了同一个地方：

- ``ruleset._find_suffix``
- ``collector.build_views``（两处）
- ``collector._attach_user_data``
- ``builtin.match_builtin``

复制本身不是主要问题，**错法一致**才是：五份都用了双向匹配
``a.endswith("." + b) or b.endswith("." + a)``。

## 双向匹配错在哪

``pt.example.com`` 是 ``example.com`` 的子域，两者**可能**是同一个站点，
也可能不是（母域放门户页、子域才是 tracker 的站很常见）。但反过来，
拿子域的规则去回答母域的查询，无论如何都是错的——那是在说
「``example.com`` 的规则就是 ``pt.example.com`` 的规则」，把一个更具体的
结论套用到范围更大的名字上。

这个错误的后果不是"差一点"，是**给出错误数据**：内置库把
``pt.btschool.club`` 记为 336 小时保种，用户查询 ``btschool.club`` 时
命中它，于是用户按 336 小时操作——即使那个母域根本不是学校。

所以方向必须单向：**已知的更宽（父域），查询的更具体（子域）**，才允许匹配。

## 为什么还要「最长后缀优先」

单向还不够。库里有 ``example.com`` 和 ``pt.example.com`` 两条时，查询
``a.pt.example.com`` 两个都命中。谁先被遍历到就返回谁，于是**结果取决于
字典插入顺序**——用户先录哪个站，就得到哪个答案。

正确行为是取最长的那条：``pt.example.com`` 比 ``example.com`` 更具体，
它才是对这个查询有发言权的规则。
"""

from __future__ import annotations

from typing import Iterable, Optional


def normalize_domain(domain: str) -> str:
    """
    域名归一化：去空白、转小写、去协议与路径、去 www 前缀。

    用户从浏览器地址栏复制过来的常带 ``https://`` 和尾部斜杠，
    MoviePilot 站点表里却只有裸域名。不归一化就匹配不上。

    放在本模块而不是 ``ruleset``：``builtin`` 也要用它，而 ``ruleset``
    是从 ``builtin`` 导入的，反向导入会构成循环。
    """
    text = (domain or "").strip().lower()
    for prefix in ("https://", "http://", "//"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    text = text.split("/")[0].split("?")[0].split("#")[0]
    text = text.split(":")[0]
    if text.startswith("www."):
        text = text[4:]
    return text.strip(".")


def is_subdomain(child: str, parent: str) -> bool:
    """
    ``child`` 是否是 ``parent`` 的子域（整段匹配，要求点号分隔）。

    点号前缀是必需的：没有它，``myteam.io`` 会被 ``team.io`` 误匹配。

    全等不算子域，用 :func:`same_or_subdomain` 判等价。

    :param child: 更具体的域名，如 ``pt.example.com``
    :param parent: 更宽的域名，如 ``example.com``
    :return: 是子域则为 True
    """
    if not child or not parent:
        return False
    return child != parent and child.endswith("." + parent)


def same_or_subdomain(site: str, rule: str) -> bool:
    """
    ``site`` 是否属于 ``rule`` 这条规则覆盖的域名。

    等价于「同一站点，或是它的子域」。**单向**：反方向不成立。

    :param site: 要判断的域名，如 MoviePilot 里的 ``pt.example.com``
    :param rule: 规则的域名，如 ``example.com``
    :return: 属于则为 True
    """
    if not site or not rule:
        return False
    return site == rule or is_subdomain(site, rule)


def longest_parent(target: str, candidates: Iterable[str]) -> Optional[str]:
    """
    在候选域名里找 ``target`` 最长的那个父域。

    用于「查询一个域名，看库里哪条规则管它」：库里同时有 ``example.com``
    和 ``pt.example.com`` 时，``a.pt.example.com`` 应当归 ``pt.example.com``。

    长度相同时取字典序最小者，保证结果与遍历顺序无关——同一个输入永远
    得到同一个答案，这比"哪个更对"更重要，因为顺序依赖就意味着结果不可预期。

    :param target: 被查询的域名，如 ``a.pt.example.com``
    :param candidates: 候选域名集合
    :return: 最长的父域；没有则 None
    """
    matched = [c for c in candidates if is_subdomain(target, c)]
    if not matched:
        return None
    return min(matched, key=lambda c: (-len(c), c))


def sole_child(parent: str, candidates: Iterable[str]) -> Optional[str]:
    """
    在候选里找 ``parent`` 的**唯一**子域；多于一个时返回 ``None``。

    与 :func:`longest_parent` 方向相反：这里 ``parent`` 是已知的规则域名，
    ``candidates`` 是待认领的域名（如 MoviePilot 站点表）。

    ## 为什么多个候选时返回 None 而不是挑一个

    库里有 ``example.com`` 一条规则，MP 里同时配了 ``pt.example.com`` 和
    ``bt.example.com``。谁才是那条规则说的站？**没法判断。** 这两个域名都
    可能是 tracker，也可能都不是。

    早先这里取「最长、同长取字典序最小」，于是 ``bt.example.com`` 被认领
    （b 在 p 前面），页面显示母站「已接入」，而真正相关的 ``pt.example.com``
    另起一行写着「该补录规则」——用户看到的结论恰好是反的。

    猜错比不猜更糟，所以多候选一律放弃：全都走「MP 有、规则库没有」那一行，
    让用户自己判断哪个站需要补录。
    """
    matched = [c for c in candidates if is_subdomain(c, parent)]
    if len(matched) != 1:
        return None
    return matched[0]
