"""
站名与中文说明之间的空格：只在该有的时候有。

## 这组用例守什么

风险标题的模板是「站名 + 补充说明」，例如「家园要求手动登录」「CarPT 的规则
已过时」。中文排版里汉字之间不加空格，所以 ``家园 的规则`` 中间那个空格读起来
像排版事故；但站名也可能是拉丁文，``CarPT的规则`` 又粘成一坨。**同一个字符串
模板满足不了两种**，判断只能落在运行时。

三个层次：

1. ``join_name`` 本身的边界（中文 / 拉丁 / 域名 / 全角括号 / 空值）。
2. **真实调用点的产物**——不是测辅助函数就够。标题是 ``Risk.title`` 拼出来的，
   要断言生成出来的那句话，因为「各自都正确、拼起来才错」是本项目踩过多次的坑。
3. **扫描全包，禁止回到 f-string 硬编码空格**。``join_name`` 收得住的前提是
   没人绕过它。新加一个风险标题时，「拼个字符串」看起来毫无风险，一定会漏。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from plugins.v3.ptrulekeeper.models import (
    Confidence,
    SiteRule,
    SiteView,
    join_name,
)


# ------------------------------------------------------------------ 辅助


def _view(name: str, **rule_kw) -> SiteView:
    """造一个带规则的最小站点视图。"""
    rule_kw.setdefault("confidence", Confidence.UNVERIFIED)
    rule = SiteRule(domain="x.example", **rule_kw)
    return SiteView(domain="x.example", name=name, rule=rule, in_mp=True)


def _has_space_before_cjk(text: str, name: str) -> bool:
    """站名之后是否紧跟一个多余空格。"""
    idx = text.find(name)
    assert idx >= 0, f"标题里没有站名：{text!r}"
    rest = text[idx + len(name):]
    return rest.startswith(" ")


# ------------------------------------------------------------------ 单元


@pytest.mark.parametrize("name,rest,expected", [
    # 中文站名：不加空格
    ("家园", "的规则", "家园的规则"),
    ("猫站", "要求手动登录", "猫站要求手动登录"),
    # 拉丁站名：必须加空格，否则两个词粘在一起
    ("CarPT", "的规则", "CarPT 的规则"),
    ("HDSky", "有签到", "HDSky 有签到"),
    # 回落成域名时也是拉丁，同样要空格
    ("pterclub.com", "已过时", "pterclub.com 已过时"),
    # 全角右括号已带足视觉间隙，不再补空格
    ("家园（新）", "的规则", "家园（新）的规则"),
    # 空值退化
    ("", "的规则", "的规则"),
    ("家园", "", "家园"),
    ("   ", "的规则", "的规则"),
])
def test_join_name_spacing(name, rest, expected):
    assert join_name(name, rest) == expected


def test_join_name_never_produces_double_space():
    """
    不会出现两个连续空格。

    单独看很挑剔，但它是「rest 自带前导空格」这个分支能不能省掉的判据：
    如果实现先判断 ``rest[0] == " "`` 再决定补不补，那么 ``lstrip`` 一旦漏写，
    ``CarPT  的规则`` 就会出现在通知里。
    """
    for name in ("家园", "CarPT", "x.example"):
        for rest in ("的规则", " 的规则", "\t的规则"):
            out = join_name(name, rest)
            assert "  " not in out, f"{name!r} + {rest!r} -> {out!r} 有连续空格"
            assert not out.endswith(" ")


# ------------------------------------------------------------------ 真实调用点


def test_login_risk_title_has_no_space_for_chinese_name():
    """中文站名的登录提醒标题：站名与说明之间没有空格。"""
    risks = check_login_risks(_view("家园", force_manual_login=True, login_ban_days=60))
    assert risks, "没有产出登录提醒"
    title = risks[0].title

    assert not title.startswith("家园 "), f"中文站名后多了空格：{title!r}"
    assert "家园要求手动登录" in title


def test_login_risk_title_keeps_space_for_latin_name():
    """拉丁站名反过来必须有空格，否则两个词粘在一起。"""
    risks = check_login_risks(_view("CarPT", force_manual_login=True, login_ban_days=60))
    assert risks
    title = risks[0].title

    assert "CarPT 要求手动登录" in title, (
        f"拉丁站名后没留空格，两个词粘住了：{title!r}"
    )


def check_login_risks(view):
    """薄封装，避免在用例里重复 import。"""
    from plugins.v3.ptrulekeeper.alerts import check_login_risk
    return check_login_risk(view)


# ------------------------------------------------------------------ 全包扫描


PACKAGE = Path(__file__).resolve().parents[3] / "plugins.v3" / "ptrulekeeper"

# 「站名变量 + 空白 + 汉字」——按 **AST 结构**判断，不做字符串拼接再正则。
#
# ## 为什么要改掉原来那版
#
# 第一版把 JoinedStr 还原成 ``f"{...} 有签到"`` 这样的模板，再用正则匹配
# ``\{\.\.\.\}``。**这条守卫是假的**：占位符还原后自带右括号，正则又要求一个
# ``}``，于是永远不匹配；扫描「没发现违规」只是因为它什么都匹配不到。
# 变异验证时把一处退回旧写法，测试照样全绿，才暴露出来。
#
# 结构判断没有这个问题：直接看「这个 f-string 里，某个 FormattedValue 之后
# 紧跟着的常量是不是以『空格 + 汉字』开头」。
_SITE_EXPR_TOKENS = ("display_name", "site", "name")


def _is_site_expr(node: ast.AST) -> bool:
    """
    占位符里是不是「单个站名」。

    只认三种形态，不含变量名子串比对：

    - ``view.display_name()`` / ``x.display_name()`` —— 属性调用
    - ``site`` —— agent.py 里的局部变量
    - ``name`` —— 少数局部变量

    **不能用「dump 里含 site 这个子串」判断**：``{site_count}``、``{site_total}``
    都会命中，第一版就是这样误报了 render.py 一行正确的统计输出。
    判据是「这个表达式本身是站名」，不是「名字里带站名」。
    """
    if isinstance(node, ast.Call):
        func = node.func
        return isinstance(func, ast.Attribute) and func.attr == "display_name"
    if isinstance(node, ast.Name):
        return node.id in ("site", "name")
    return False


def _scan_hardcoded_spaces(path: Path) -> list:
    """返回 [(行号, 源码片段)]：站名占位符后紧跟「空格 + 汉字」的位置。"""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    lines = source.splitlines()
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.JoinedStr):
            continue
        values = node.values
        for left, right in zip(values, values[1:]):
            if not isinstance(left, ast.FormattedValue):
                continue
            if not _is_site_expr(left.value):
                continue
            if not isinstance(right, ast.Constant):
                continue
            text = str(right.value or "")
            # 「空格 + 汉字」= 硬编码了中文排版不该有的间隙
            if re.match(r"\s+[\u4e00-\u9fff]", text):
                snippet = lines[node.lineno - 1].strip() if node.lineno <= len(lines) else ""
                hits.append((node.lineno, snippet))
    return hits


def test_no_hardcoded_space_after_site_name():
    """
    包里不允许再出现 `f"{站名} 汉字…"` 这种硬编码。

    这条是给**以后**写的，不是给现在：0.0.25 之前这种写法有十几处，
    逐个改完之后，如果没人守着，下一个风险标题还是会照着旁边那行抄一个
    f-string——因为它看起来只是拼个字符串，而出错的后果（中文站名多一个空格）
    只有截图或者看到真实通知才发现，测试和日志都不会报。

    用 AST 而不是 grep：注释里写着「不能写 f"{站名} 的规则"」这种话，
    grep 会把它当成违规。
    """
    offenders = []
    for path in sorted(PACKAGE.glob("*.py")):
        for lineno, snippet in _scan_hardcoded_spaces(path):
            offenders.append(f"{path.name}:{lineno}: {snippet[:70]}")

    assert not offenders, (
        "这些地方还用 f-string 硬编码了站名后的空格，应改用 join_name()：\n  "
        + "\n  ".join(offenders)
    )


def test_scan_actually_catches_the_old_pattern(tmp_path):
    """
    反向守卫：上面那条扫描**真的能抓到**旧写法。

    一条「什么都不允许」的扫描，在规则写错（匹配不到）时也是全绿——
    和「把标签全部降级」的守卫是同一类失效。这里把源码写进临时文件，
    走**和正式扫描完全相同的函数**，确认四个样例的判定都对。

    第一版这条用例测的是一个纯正则，而正式扫描用的是「AST 还原成模板再套正则」，
    两者根本不是同一条路径——玩法上是「用自己的样本测自己的正则」，
    所以它当时是绿的，正式扫描却是假的。
    **反向守卫必须走与被守护代码相同的入口**。
    """
    good_and_bad = [
        # (源码, 期望被抓到)
        ('x = f"{view.display_name()} 的规则可能已过时"', True),
        ('x = f"{view.display_name()} 有签到但未配置"', True),
        ('x = f"{site} 的站点规则"', True),
        # 正确写法：走 join_name
        ('x = join_name(view.display_name(), "的规则可能已过时")', False),
        # 数字与量词之间的空格是正确的中文排版
        ('x = f"{days} 天"', False),
        ('x = f"{len(views)} 个站点"', False),
        # 站名后面直接接中文、没有空格（中文站名的正确产物）
        ('x = f"{view.display_name()}的规则"', False),
    ]
    for source, should_hit in good_and_bad:
        p = tmp_path / "sample.py"
        p.write_text(source + "\n", encoding="utf-8")
        hits = _scan_hardcoded_spaces(p)
        if should_hit:
            assert hits, f"扫描漏掉了旧写法：{source}"
        else:
            assert not hits, f"扫描误报了正确写法：{source}（命中 {hits}）"
