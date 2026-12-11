"""
从 MoviePilot 采集站点与账号数据。

## 只读 MP，不请求站点

这里刻意**不发任何 HTTP 请求到 PT 站点**。理由：

1. PT 站点普遍对自动化访问敏感，额外请求会增加封号风险——本插件的目的是降低风险，
   不能自己成为风险源。
2. 页面解析一旦失效（改版、Cloudflare），得到的是错误数据而非空数据，比不采集更糟。
3. MoviePilot 本身已经在做这件事（签到、用户数据采集），重复请求毫无意义。

所以本模块只做两件事：读 MP 的站点配置，读 MP 已有的站点用户数据。

## 用 Oper 而不是 models

``app.db.models.*`` 是宿主 ORM 内部表，插件不得直接使用。这里统一走
``app.db.oper.site.SiteOper``——官方 V3 插件（如 AutoSignIn、BrushFlow、SeedStats）
都是这么写的，属于允许的边界。

## 单项失败不中断

站点表读失败、用户数据读失败都会记入 ``errors`` 并继续。用户至少能看到部分数据，
而不是整个插件页面一片空白。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.sdk.logging import logger

from .domains import sole_child
from .models import SiteRule, SiteView


def _now_text() -> str:
    """当前时间文本。"""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _credential_type(site: Any) -> str:
    """
    推断站点的认证方式。

    MoviePilot 的站点表里 cookie / apikey / token 三个字段含义不同：
    - cookie：最传统，靠浏览器登录态
    - apikey：部分站（如馒头）用 API Key，CookieCloud 同步拿不到
    - token：Authorization 头形式

    这里按"实际填了哪个"判断，比按站点名硬编码可靠。
    """
    has_cookie = bool(getattr(site, "cookie", None))
    has_apikey = bool(getattr(site, "apikey", None))
    has_token = bool(getattr(site, "token", None))
    if has_apikey and has_token:
        return "API Key + Token"
    if has_apikey:
        return "API Key"
    if has_token:
        return "Authorization"
    if has_cookie:
        return "Cookie"
    return ""


def collect_mp_sites() -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """
    读取 MoviePilot 已配置的站点。

    :return: (站点信息列表, 错误信息)。错误不为空时列表可能为空或只有部分数据
    """
    try:
        from app.db.oper.site import SiteOper

        sites = SiteOper().list_order_by_pri()
    except Exception as err:  # noqa: BLE001 - 宿主接口异常不能拖垮整个插件
        logger.error(f"PT 规则助手：读取站点列表失败：{type(err).__name__}: {err}")
        return [], f"读取 MoviePilot 站点列表失败：{err}"

    result: List[Dict[str, Any]] = []
    for site in sites or []:
        try:
            result.append({
                "id": getattr(site, "id", None),
                "name": getattr(site, "name", "") or "",
                "domain": getattr(site, "domain", "") or "",
                "url": getattr(site, "url", "") or "",
                "pri": getattr(site, "pri", None),
                "is_active": bool(getattr(site, "is_active", False)),
                "proxy": bool(getattr(site, "proxy", 0)),
                "render": bool(getattr(site, "render", 0)),
                "has_credential": bool(
                    getattr(site, "cookie", None)
                    or getattr(site, "apikey", None)
                    or getattr(site, "token", None)
                ),
                "credential_type": _credential_type(site),
            })
        except Exception as err:  # noqa: BLE001 - 单个站点异常跳过
            logger.debug(f"PT 规则助手：跳过异常站点：{err}")
            continue
    return result, None


def collect_user_data() -> Tuple[Dict[str, Dict[str, Any]], Optional[str]]:
    """
    读取 MoviePilot 已采集的站点用户数据（等级、分享率、做种数、凭据错误等）。

    这些数据由 MoviePilot 自己的定时任务采集，本插件只读不做采集。
    用域名作 key，因为站点域名比 id 稳定（删了再加 id 会变）。

    :return: (域名 → 用户数据, 错误信息)
    """
    try:
        from app.db.oper.site import SiteOper

        rows = SiteOper().get_userdata()
    except Exception as err:  # noqa: BLE001
        logger.debug(f"PT 规则助手：读取站点用户数据失败：{type(err).__name__}: {err}")
        return {}, f"读取站点用户数据失败：{err}"

    result: Dict[str, Dict[str, Any]] = {}
    for row in rows or []:
        try:
            domain = (getattr(row, "domain", "") or "").strip().lower()
            if not domain:
                continue
            # 同一域名可能有多条历史记录，只保留最新（Oper 已按时间排序，后出现的更新）
            result[domain] = {
                "user_level": getattr(row, "user_level", "") or "",
                "ratio": getattr(row, "ratio", None),
                "seeding": getattr(row, "seeding", None),
                "seeding_size": getattr(row, "seeding_size", None),
                "upload": getattr(row, "upload", None),
                "download": getattr(row, "download", None),
                "bonus": getattr(row, "bonus", None),
                "err_msg": getattr(row, "err_msg", "") or "",
                "updated_day": getattr(row, "updated_day", "") or "",
                "updated_time": getattr(row, "updated_time", "") or "",
            }
        except Exception:  # noqa: BLE001 - 单行异常跳过
            continue
    return result, None


def build_views(
    rules: Dict[str, SiteRule],
    mp_sites: List[Dict[str, Any]],
    user_data: Dict[str, Dict[str, Any]],
    include_mp_only: bool = True,
) -> List[SiteView]:
    """
    把「规则库」「MP 站点」「用户数据」三者合并成视图列表。

    合并逻辑是插件的核心价值：用户能同时看到
    - 有规则资料但 MP 没配这个站（漏配了？）
    - MP 配了但没规则资料（该补录了）
    - 两者都有（正常，展示完整信息）

    :param rules: 域名 → 规则
    :param mp_sites: MoviePilot 站点列表
    :param user_data: 域名 → 用户数据
    :param include_mp_only: 是否包含"MP 有但规则库没有"的站点
    :return: 视图列表，按"风险相关度"排序：有话可说的排前面
    """
    views: List[SiteView] = []
    seen: set[str] = set()
    # 真正被某条规则认领走的 MP 域名。不能用「是不是规则域名的子域」来判断，
    # 那会把没被认领的兄弟站也一起吞掉：库里有 example.com、MP 里有
    # pt.example.com 和 bt.example.com 时，两个都是子域，但一个都没被认领
    # （sole_child 见多候选就放弃），此时两行都必须留在页面上。
    claimed_mp: set[str] = set()

    # MP 站点域名归一化，便于与规则库匹配
    mp_by_domain: Dict[str, Dict[str, Any]] = {}
    for site in mp_sites:
        domain = (site.get("domain") or "").strip().lower()
        if domain:
            mp_by_domain[domain] = site

    # 1. 先遍历规则库（这是本插件的主体）
    for domain, rule in rules.items():
        key = domain.lower()
        seen.add(key)
        mp = mp_by_domain.get(key)
        # 域名不完全相等时尝试后缀匹配（预置库记 example.com，MP 里可能是 pt.example.com）。
        # **只认「MP 里的域名是规则域名的子域」这一个方向**：反方向意味着
        # 拿 pt.example.com 的规则去认领 example.com 这个站，那是另一个站。
        if mp is None:
            child = sole_child(key, mp_by_domain)
            if child is not None:
                mp = mp_by_domain[child]
                claimed_mp.add(child)

        view = SiteView(
            domain=domain,
            name=rule.name,
            rule=rule,
            in_mp=mp is not None,
            mp_site_id=mp.get("id") if mp else None,
            mp_url=mp.get("url", "") if mp else "",
            mp_active=mp.get("is_active", False) if mp else False,
            has_credential=mp.get("has_credential", False) if mp else False,
            credential_type=mp.get("credential_type", "") if mp else "",
            proxy=mp.get("proxy", False) if mp else False,
            render=mp.get("render", False) if mp else False,
        )
        _attach_user_data(view, user_data, mp)
        views.append(view)

    # 2. 再补充 MP 有但没有规则资料的站点
    if include_mp_only:
        for domain, site in mp_by_domain.items():
            # 已被第一段认领的跳过；`seen` 里是规则域名，不能用它做子域判断
            if domain in seen or domain in claimed_mp:
                continue
            view = SiteView(
                domain=domain,
                name=site.get("name", ""),
                rule=None,
                in_mp=True,
                mp_site_id=site.get("id"),
                mp_url=site.get("url", ""),
                mp_active=site.get("is_active", False),
                has_credential=site.get("has_credential", False),
                credential_type=site.get("credential_type", ""),
                proxy=site.get("proxy", False),
                render=site.get("render", False),
            )
            _attach_user_data(view, user_data, site)
            views.append(view)
            seen.add(domain)

    return views


def _attach_user_data(
    view: SiteView,
    user_data: Dict[str, Dict[str, Any]],
    mp_site: Optional[Dict[str, Any]],
) -> None:
    """把账号侧数据挂到视图上。找不到就留空，不猜。"""
    key = view.domain.lower()
    data = user_data.get(key)
    if data is None:
        # 单向后缀兜底：用户数据记 a.pt.example.com，规则记 example.com 时能对上；
        # 反方向不对——把 example.com 的账号数据挂到 pt.example.com 这一行上，
        # 会让用户看着一个站的等级和分享率，实际是另一个站的。
        child = sole_child(key, user_data)
        if child is not None:
            data = user_data[child]
    if data is None and mp_site:
        mp_domain = (mp_site.get("domain") or "").lower()
        data = user_data.get(mp_domain)
    if data is None:
        return

    view.user_level = data.get("user_level") or ""
    view.ratio = data.get("ratio")
    view.seeding = data.get("seeding")
    view.seeding_size = data.get("seeding_size")
    # 上传/下载量必须一起透传：MoviePilot 在 download=0 时把 ratio 写成 0.0，
    # 只看 ratio 会把「分享率 ∞」误判成「分享率 0，即将封号」。
    view.upload = data.get("upload")
    view.download = data.get("download")
    # 魔力值。collect_user_data 一直读着宿主的 ``bonus``，但模型此前没有这个字段，
    # 于是那一列数据在模型构造时被 pydantic 直接忽略——不报错、日志干净。
    view.bonus = data.get("bonus")
    view.credential_error = data.get("err_msg") or ""

    day = data.get("updated_day") or ""
    clock = data.get("updated_time") or ""
    if day:
        view.last_active = f"{day} {clock}".strip()


def collect(
    rules: Dict[str, SiteRule],
    include_mp_only: bool = True,
) -> Tuple[List[SiteView], List[str]]:
    """
    采集入口：读 MP 数据并合并成视图。

    :param rules: 当前规则库
    :param include_mp_only: 是否包含 MP 有但规则库没有的站点
    :return: (视图列表, 错误列表)
    """
    errors: List[str] = []

    mp_sites, site_err = collect_mp_sites()
    if site_err:
        errors.append(site_err)

    user_data, user_err = collect_user_data()
    if user_err:
        errors.append(user_err)

    views = build_views(rules, mp_sites, user_data, include_mp_only=include_mp_only)
    return views, errors
