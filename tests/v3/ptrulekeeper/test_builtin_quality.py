"""
内置预置的数据质量契约。

内置预置是本插件唯一「不用用户动手就有内容」的部分，所以它的错不是
显示问题——用户会照着它去判断要不要下某个种子。这里的用例守两类错：

1. **自相矛盾**：同一条规则的两个字段给出不同的数字。用户点开详情会
   看到两段互相否定的话，而他无法判断哪句是真的。
2. **用词的语义颠倒**：H&R 考核的是**做种**时长，写成「上传 20 小时」
   是把「上传」和「做种」混为一谈——这两种量在 PT 站是分开统计的。
"""

from __future__ import annotations

import re

from plugins.v3.ptrulekeeper.builtin import BUILTIN_RULES


def _numbers(text: str) -> set:
    """抽出文本里的数字（含小数），用于比较两段描述是否一致。"""
    return set(re.findall(r"\d+(?:\.\d+)?", text or ""))


class TestBuiltinConsistency:
    """内置预置内部不能自相矛盾。"""

    def test_no_conflicting_hr_numbers_between_note_and_text(self):
        """
        ``special_note`` 与 ``rule_text`` 里的 H&R 数字必须一致。

        BTSchool 曾经是这样：note 说「24 小时 / 1.2」，rule_text 说
        「20 小时 / 1.0」。两个字段都展示给用户，四个数字两两不同，
        而且都标着「未核对」——用户只能二选一，等于没有数据。

        没有数字（还没查到）是允许的；有却不一致才是缺陷。
        """
        conflicts = []
        for rule in BUILTIN_RULES:
            note = rule.special_note or ""
            text = rule.rule_text or ""
            # 只比「两边都提到了 H&R」的情况，避免把登录天数之类的混进来
            if "H&R" not in note and "HR" not in note:
                continue
            if not text:
                continue
            note_nums = _numbers(note)
            text_nums = _numbers(text)
            # 两边都有数字却没有交集 → 说的是不同的事，必然有一边是错的
            if note_nums and text_nums and not (note_nums & text_nums):
                conflicts.append(
                    f"{rule.domain}: note 里的数字 {sorted(note_nums)} "
                    f"与原文里的 {sorted(text_nums)} 对不上"
                )
        assert not conflicts, "内置预置存在互相矛盾的 H&R 数字：\n" + "\n".join(conflicts)

    def test_hr_hours_not_described_as_upload_hours(self):
        """
        H&R 的时长要求说的是**做种**，不能写成「上传 N 小时」。

        PT 站把上传量和做种时长分开统计：挂着做种但没人下载时，上传量
        是 0，做种时长照涨。把要求写成「上传 24 小时」，用户会以为必须
        有上传流量才算达标，于是去下热种刷上传——完全没必要，还可能因为
        下得太多反而触发 H&R。
        """
        bad = []
        for rule in BUILTIN_RULES:
            for field in ("special_note", "rule_text"):
                text = getattr(rule, field) or ""
                for match in re.finditer(r"上传\s*\d+(?:\.\d+)?\s*(?:个)?小时", text):
                    bad.append(f"{rule.domain}.{field}: {match.group()!r}")
        assert not bad, (
            "把 H&R 做种时长写成了上传时长：\n" + "\n".join(bad)
        )

    def test_btschool_stays_unresolved_rather_than_guessed(self):
        """
        BTSchool 的具体数值**必须留空**，直到有一手出处。

        它的两个社区版本互相冲突，且都查不到官方原文。填任一个都会让用户
        以为「插件已经查清了」。留空 + 说明冲突，用户至少知道自己要去看
        站点规则页；填一个数，用户就不会去看了。
        """
        rule = next(r for r in BUILTIN_RULES if r.domain == "pt.btschool.club")

        assert rule.hr_seed_hours is None, (
            f"BTSchool 的保种时长被填成了 {rule.hr_seed_hours}，但没有一手出处"
        )
        assert rule.hr_ratio_escape is None
        # 说明里要讲清「有两种说法且冲突」，而不是含糊地说「建议以站点为准」
        assert "冲突" in (rule.special_note or "") or "两种说法" in (rule.special_note or ""), (
            "说明里必须点出数据存在冲突，否则用户不知道要不要信"
        )


class TestVerifiedNeedsFirstPartySource:
    """
    「已核对」这个标签必须指向站点自己的规则页。

    ## 为什么这条不能省

    ``Confidence.VERIFIED`` 的注释写着「已逐条比对站点规则页原文（须有
    rule_text + source_url）」。但原来的守卫只检查了「有没有 source_url」，
    **没检查那个 URL 是不是站点自己的**。结果三条二手来源被标成了「原文已核对」：

    - ``hdhome.org`` 的出处是 ptyqm.com 的转载
    - ``pterclub.com`` / ``tjupt.org`` 的出处是 GitHub 上一个第三方工具的文档

    这三条的数据大概没错，但「别人转载过」和「我对着站点原文逐条比过」是两件事。
    混用的后果不是数据错，而是**标签失真**：用户看到「已核对」就不再去查了，
    而那个标签其实只代表「某个第三方这么写过」。标签一旦失去意义，
    用户就不再相信任何标签——这比没有标签更糟。

    判据：标为 VERIFIED 的条目，``source_url`` 的主机名必须与 ``domain``
    同域（或是其子域/父域）。这条如果早就有，那三条根本进不来。
    """

    def _first_party(self, rule) -> bool:
        """source_url 的主机名是否属于该站点自己的域名。"""
        from urllib.parse import urlparse

        from plugins.v3.ptrulekeeper.domains import same_or_subdomain

        host = (urlparse(rule.source_url or "").hostname or "").lower()
        if not host:
            return False
        # 双向都算：规则页可能在 www. 前缀或某个子域上，也可能条目本身记的是子域
        return same_or_subdomain(host, rule.domain) or same_or_subdomain(rule.domain, host)

    def test_verified_entries_point_at_the_site_itself(self):
        """
        每个标为已核对的条目，出处必须是站点自己的页面。

        用数据驱动的方式列出违规项，报错时直接给出是哪几条——
        「某条不对」这种信息在十几条数据里没法定位。
        """
        bad = [
            f"{rule.name}({rule.domain}) 的出处是 {rule.source_url}"
            for rule in BUILTIN_RULES
            if rule.confidence.value == "verified" and not self._first_party(rule)
        ]
        assert not bad, (
            "这些条目标着「原文已核对」，但出处不是站点自己的规则页："
            + "; ".join(bad)
            + "。二手来源应标为 unverified，或补齐一手链接后再标已核对。"
        )

    def test_secondhand_sources_are_not_marked_verified(self):
        """
        二手来源（转载站、第三方文档、论坛帖）一律不得标已核对。

        这条与上一条是同一契约的两个方向：上一条查「已核对的是不是一手」，
        这条查「二手的是不是被标成了已核对」。分开写是因为失败信息不同——
        前者要告诉你出处不对，后者要告诉你该降级。
        """
        secondhand_markers = ("ptyqm.com", "github.com", "linux.do", "tieba", "zhihu")
        bad = [
            f"{rule.name}({rule.domain}) 出处 {rule.source_url} 是二手来源，却标着已核对"
            for rule in BUILTIN_RULES
            if rule.confidence.value == "verified"
            and any(marker in (rule.source_url or "") for marker in secondhand_markers)
        ]
        assert not bad, "; ".join(bad)

    def test_at_least_one_first_party_entry_survives(self):
        """
        全部降级成「待核对」是另一种失真。

        如果某次改动把所有条目都降成 unverified，「已核对」这个状态就永远不会
        出现，用户也无从判断「到底有没有站是真的查清了」。至少要有一条一手出处
        的条目撑着，证明这个标签在本插件里是可达的。
        """
        verified = [r for r in BUILTIN_RULES if r.confidence.value == "verified"]
        assert verified, (
            "内置预置里一条「已核对」都没有了。至少保留那些出处确实是站点规则页的条目"
            "（如 ptsbao.club/rules.php、carpt.net/rules.php），否则这个标签形同虚设。"
        )
        assert all(self._first_party(r) for r in verified)
