"""
详情页版式的守卫。

## 为什么这些规则需要测试

版式缺陷**不会让任何测试变红、也不会报错**——它只是让用户看不清或看错。
而这类判断（「两种东西长得像不像」「标签够不够显眼」）在代码里是几个
CSS 声明，改版时最容易顺手删掉。

这里只钉三条**有明确判据、且实测踩过**的：

1. 内容不能贴着弹窗边缘（宿主弹窗自己**没有**内边距）。
2. 分区标签必须是「控件」而不是「一行文字」——它夹在数字条与卡片之间，
   两边都比它显眼时，用户会跳过它（0.0.27 第一版的实况）。
3. 「存量」与「待办」必须是两种形状——都是「一行几个数字」，很容易被
   写成同一套样式，而形状一样之后分不出哪块需要动手。

判据都落在**声明本身**（有 border 还是没有、宽度是不是 fit-content），
不落在「看起来对不对」——后者只能靠截图。
"""

from __future__ import annotations

import re
from pathlib import Path

_PAGE = Path(__file__).resolve().parents[3] / "plugins.v3" / "ptrulekeeper" / (
    "frontend/src/components/Page.vue"
)


def _page_source() -> str:
    assert _PAGE.is_file(), f"找不到详情页组件：{_PAGE}"
    return _PAGE.read_text(encoding="utf-8")


def _rule(source: str, selector: str) -> str:
    """
    取某条 CSS 规则的声明体。

    **花括号按配对数**，不用非贪婪正则 ``\\{[^}]*\\}``：媒体查询里的规则
    嵌在 ``@media { ... }`` 内，非贪婪会在第一个 ``}`` 停，抓到的是半截。
    """
    match = re.search(rf"(?m)^\s*{re.escape(selector)}\s*\{{", source)
    assert match, f"Page.vue 里找不到 {selector} 的规则"
    depth = 0
    start = match.end() - 1
    for index in range(start, len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[start + 1:index]
    raise AssertionError(f"{selector} 的花括号没有闭合")


# ---------------------------------------------------------------- 边距


def test_root_has_horizontal_padding():
    """
    根节点左右必须有内边距。

    宿主弹窗（``PluginDataDialog``）**自己不给内边距**，内容的左右边界就是
    弹窗的边框。原来写的是 ``2px``，数字条的 1px 边框几乎贴着弹窗边缘，
    看起来像被裁掉了——用户的原话是「界面整个距边调大些」。

    判据取 12px：低于这个值视觉上仍然「贴边」，而更大的值在窄屏会明显
    压缩内容宽度。
    """
    body = _rule(_page_source(), ".ptrk-root")
    match = re.search(r"padding:\s*([^;]+);", body)
    assert match, ".ptrk-root 没有 padding"
    parts = match.group(1).split()
    assert len(parts) == 3, f"padding 应当是「上下 左右 下」三段，实际是 {parts}"
    horizontal = parts[1]
    assert horizontal.endswith("px"), f"左右内边距应当是像素值：{horizontal}"
    assert float(horizontal[:-2]) >= 12, (
        f"左右内边距只有 {horizontal}，内容会贴着弹窗边缘；至少给 12px"
    )


# ---------------------------------------------------------------- 分区标签


def test_tabs_look_like_a_control_not_plain_text():
    """
    分区标签要是一组**控件**，不是一段文字里的三个词。

    0.0.27 第一版只用 Vuetify 默认样式（一行文字 + 2px 下划线）。实测：
    上面是数字条，下面是四张白底带彩条的格子，三个标签夹在中间既没底色也
    没形状，扫视时**先看到卡片、跳过标签**。用户的原话是「没有看到卡片
    上面还有三个选项」。

    只给选中项加淡底也**不够**（试过）：剩下两个仍是纯文字，整组看起来还是
    「说明文字里的几个词」。所以判据是：整组有一条轨道底色 + 宽度跟内容
    （拉满会变成标题栏），选中项填实色。

    这三条必须同时成立——少哪一条都会退回「像文字」。
    """
    source = _page_source()
    tabs = _rule(source, ".ptrk-tabs")

    assert "background:" in tabs, (
        "标签组没有轨道底色——三个没有容器的文字并排，看起来就是一句话"
    )
    assert "fit-content" in tabs, (
        "标签组宽度必须跟内容（fit-content）。拉满整行会变成一条横幅，"
        "读起来像标题栏/分隔条，而不像可点的控件"
    )
    assert "border-radius" in tabs, "轨道没有圆角，与下面卡片的直角矩形混淆"

    selected = _rule(source, ".ptrk-tabs :deep(.v-tab--selected.v-tab)")
    assert "background:" in selected, (
        "选中项没有填色。淡底（rgba(...,.1)）在浅色主题下几乎看不出，"
        "必须填实色 + 反白字才能与下面的卡片形成完全不同的形状"
    )
    assert "on-primary" in selected, (
        "选中项填了实色却没把文字改成 on-primary，会变成深底深字"
    )


def test_tab_overrides_beat_vuetify_specificity():
    """
    覆盖 Vuetify 的 tab 样式时必须写成 ``.v-tab.v-tab``。

    Vuetify 自己的规则是 ``.v-tab.v-tab.v-btn``（含 ``border-radius: 0``），
    单写 ``.v-tab`` 压不过它——**改了不生效，也不报错**，唯一的迹象是
    圆角没出来。同类坑在这个项目里已出现过多次（组件名写错只渲空白）。
    """
    body = _rule(_page_source(), ".ptrk-tabs :deep(.v-tab.v-tab)")
    assert "border-radius" in body, "tab 覆盖里没有 border-radius"


def test_tab_slider_is_hidden():
    """
    默认的 2px 下划线要关掉。

    它在胶囊形状里会横穿两个圆角，而且与填色说的是同一件事（「这个选中了」），
    叠在一起让标签看起来像「带下划线的链接」——又退回到「像文字」。
    """
    body = _rule(_page_source(), ".ptrk-tabs :deep(.v-tab__slider)")
    assert "opacity: 0" in body or "opacity:0" in body, (
        "下划线没关掉，会在胶囊里横穿圆角"
    )


def test_tab_container_is_tall_enough_for_the_pill():
    """
    轨道高度必须容得下整颗胶囊，否则胶囊**底边会被裁掉**。

    这是 0.0.28 发出去之后用户才发现的问题（「选项样式有重叠」）。成因完全是
    隐藏的：

    - ``.v-tabs`` 是 border-box，``height: var(--v-tabs-height)``，padding 从
      里面扣；``density="compact"`` 给的是 36px。
    - ``.v-slide-group__container`` 带 ``overflow-y: hidden``。
    - 我们给胶囊设了 32px，扣掉上下各 4px 的轨道 padding，可用高度只剩 28px。

    于是 **32px 的胶囊放进 28px 的盒子，底边连同圆角被裁掉 4px**。表现不是
    「高度不对」，而是「文字看起来贴着下边缘、胶囊下方是平角，上方却空出一截
    」——从截图看像两个字压在了紫色块的下沿上。

    实测数据（改之前）：

    ```
    tab 项        | h=32.0
    slide content | h=28.0   ← 差 4px，正好是轨道上下 padding
    slide container | overflow=auto hidden
    ```

    判据不能写成「tab 高度 = 32」：那个数一直是对的，错的是容器的可用高度。
    要落在**两者的大小关系**上——胶囊高度 + 上下 padding ≤ 轨道高度。
    """
    source = _page_source()
    tabs = _rule(source, ".ptrk-tabs")
    tab = _rule(source, ".ptrk-tabs :deep(.v-tab.v-tab)")

    height_var = re.search(r"--v-tabs-height:\s*(\d+)px", tabs)
    assert height_var, (
        ".ptrk-tabs 没有设 --v-tabs-height。Vuetify 的 density=compact 给 36px，"
        "扣掉轨道 padding 后装不下 32px 的胶囊，底边会被 overflow 裁掉"
    )
    tracks = int(height_var.group(1))

    pad_match = re.search(r"(?<![-a-z])padding:\s*([^;]+);", tabs)
    assert pad_match, ".ptrk-tabs 没有 padding"
    pads = [p for p in pad_match.group(1).split() if p.endswith("px")]
    # 单值 padding 是四边同值；两段式是「上下 左右」；四段式取上下
    if len(pads) == 1:
        pad_y = float(pads[0][:-2])
    elif len(pads) == 4:
        pad_y = float(pads[0][:-2])
    else:
        pad_y = float(pads[0][:-2])

    tab_match = re.search(r"height:\s*(\d+)px", tab)
    assert tab_match, "tab 覆盖里没有 height"
    pill = int(tab_match.group(1))

    needed = pill + pad_y * 2
    assert tracks >= needed, (
        f"轨道高 {tracks}px，但胶囊 {pill}px + 上下 padding {pad_y:g}×2 "
        f"= {needed:g}px，胶囊底边会被 .v-slide-group__container 的 "
        f"overflow-y: hidden 裁掉 {needed - tracks:g}px——表现是文字贴着下边缘、"
        "胶囊下方变成平角。改胶囊高度时这个值要一起改"
    )


def test_tab_text_is_actually_centred():
    """
    胶囊里的文字要真的居中，不能只归零 letter-spacing。

    ``.v-btn`` 自带 ``letter-spacing: 0.0893em`` **与** ``text-indent`` 同值
    （后者是用来补偿前者的）。我们把 letter-spacing 归零之后，那个 indent
    没人补偿了，就变成纯偏移：实测左右留白 ``15.2 : 14.0``——每个标签都整体
    偏右一个像素级，而且**不报错、不裁切**，只是看着有点歪。

    所以这两条要成对：letter-spacing 归零时 text-indent 也必须归零。
    """
    body = _rule(_page_source(), ".ptrk-tabs :deep(.v-tab.v-tab)")
    assert re.search(r"letter-spacing:\s*0\s*;", body), "letter-spacing 没有归零"
    assert re.search(r"text-indent:\s*0\s*;", body), (
        "letter-spacing 归零了但 text-indent 没归零。.v-btn 的 text-indent "
        "本来是补偿它的 letter-spacing 的，归零后就成了纯偏移，文字整体偏右"
    )


# ---------------------------------------------------------------- 两种形状


def test_stock_figures_are_not_cards():
    """
    「账号存量」四格不能长成「待处理」卡片的样子。

    两者都是「一行几个数字」，很容易被写成同一套样式。但语义相反：
    存量是**已经采到的数据**（只读、没有下一步动作），待办是**等我处理
    的事项**。形状一样之后，用户扫视时分不出哪块需要动手。

    而且带边框 + 彩色左边条的方块，比一行纯文字更像可点的东西——0.0.27
    第一版就是这样：四张彩条卡片比标签显眼，把导航压过去了。

    判据：存量格**没有** border，四项之间用竖线分隔（竖线是「同一组的
    几项」，边框是「一张卡片」）。
    """
    source = _page_source()
    figure = _rule(source, ".ptrk-figure")
    assert "border:" not in figure and "border-left:" not in figure, (
        ".ptrk-figure 出现了边框。存量数字不是卡片：它没有「待办」的含义，"
        "带边框后与 .ptrk-cell 混淆，用户分不出哪块要动手"
    )

    divider = _rule(source, ".ptrk-figure + .ptrk-figure")
    assert "border-left" in divider, (
        "存量四项之间没有分隔线。去掉边框后若也不给竖线，四个数字会连成"
        "一条读不出分组的数字串"
    )


def test_todo_cells_keep_their_card_look():
    """
    「待处理」格子要保留边框与左侧彩条（与上一条是**一对**）。

    单独守卫「存量不能有边框」是半条守卫：把两边都删成无边框，前一条照样绿，
    而两种形状又变得一样了。所以两侧各钉一条。
    """
    body = _rule(_page_source(), ".ptrk-cell")
    assert "border:" in body, ".ptrk-cell 丢了边框，与存量数字分不开了"
    assert "border-left: 3px" in body, (
        ".ptrk-cell 丢了左侧彩条。彩条是「这一条有分类」的信号，"
        "与恒定的灰边框不是一回事"
    )


def test_single_todo_cell_does_not_stretch_full_width():
    """
    只有一个格子时不能撑满整行。

    ``flex: 1 1 0`` 在只有一个子项时会把它拉到容器全宽——1244px 宽、
    右边全空的横条，既不像摘要也不像按钮，而且比上面的标签更抢眼
    （实测正是这个现象）。四格时每格约 305px，碰不到 360px 的上限。
    """
    body = _rule(_page_source(), ".ptrk-cell")
    match = re.search(r"max-width:\s*(\d+)px", body)
    assert match, ".ptrk-cell 没有 max-width，单个格子会撑满整行"
    assert int(match.group(1)) <= 420, (
        f"max-width 是 {match.group(1)}px，单个格子仍然会拉成一条横条"
    )


# ---------------------------------------------------------------- 站点行


def test_site_row_columns_are_fixed_width():
    """
    站点清单是固定列宽的网格，不是自由换行的文字。

    站名长短差很多（中文 3~8 字、英文名更悬殊），域名也不等长。不固定列宽时
    每行的「H&R」都从不同的 x 开始，20 行以上整片清单看起来像没对齐的表格
    ——参差不齐比拥挤更影响扫视。

    判据落在**每列都有确定宽度**上，不是「看起来齐」。
    """
    source = _page_source()
    for selector, minimum in (
        (".ptrk-site__name", "width: 88px"),
        (".ptrk-site__domain", "width: 112px"),
        (".ptrk-key", "min-width: 106px"),
    ):
        body = _rule(source, selector)
        assert minimum.replace(" ", "") in body.replace(" ", ""), (
            f"{selector} 没有固定宽度（期望 {minimum}）。列宽不固定时，"
            "每行后面三项的起点都不一样"
        )


def test_site_row_falls_back_to_wrapping_on_narrow_screens():
    """
    窄屏要让固定列宽退回可换行。

    **固定列宽本身是有代价的**：各列之和超过容器时，内容会被省略号截断。
    上面那条守卫要求固定，这条要求有退路——两条缺一不可，只留前者会让
    窄屏下关键项被裁成「未查…」。
    """
    source = _page_source()
    media = re.search(
        r"@media\s*\(max-width:\s*(\d+)px\)\s*\{(.*)", source, flags=re.S
    )
    assert media, "没有窄屏媒体查询，固定列宽在窄屏会把内容截断"
    threshold = int(media.group(1))
    assert threshold >= 600, (
        f"断点是 {threshold}px。各列固定宽度之和约 520px（88+112+106×3+徽标），"
        "断点设得太小则中间那一段宽度里内容已经先被截断了"
    )
    # 媒体查询块里必须真的把宽度放开
    tail = media.group(2)
    assert re.search(r"\.ptrk-site__name[\s\S]{0,80}width:\s*auto", tail), (
        "媒体查询里没有把站名列宽度放开，窄屏仍会截断"
    )
