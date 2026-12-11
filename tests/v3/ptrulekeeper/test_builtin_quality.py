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
