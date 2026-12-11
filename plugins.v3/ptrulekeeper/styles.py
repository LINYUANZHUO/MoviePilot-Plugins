"""
PTRuleKeeper 页面样式。

这段 CSS 通过 ``{"component": "style"}`` 插进**宿主主文档的 <head>**，
因此有一条不可让步的约束：

**所有选择器必须限定在 ``.ptrk`` 下**。裸选择器（``.v-card``、``html``、
``body``）会改到整个 MoviePilot 主程序，而不只是这个插件的页面。

另外两处容易踩的地方：

1. ``VTable`` 的 class 挂在 ``div.v-table`` 上，真正的 ``<table>`` 在里面。
   所以 ``table-layout`` 必须写成 ``.ptrk-table--sites table { ... }``，
   直接写 ``.ptrk-table { table-layout: fixed }`` 会落在 div 上、静默无效。
2. 窄屏行为由下面的 ``@media`` 决定，不是 Vuetify 默认样式。改版式时
   一定要连着这两段媒体查询一起看，否则宽屏正常、手机上塌掉。

从 ``page.py`` 搬出来的原因：214 行样式混在组件树代码里，改样式时要在
几百行 dict 里翻找，而且看不出「这段 CSS 管哪些类」。
"""

PAGE_CSS = """
/* 全部规则限定在 .ptrk 下：这段 CSS 会被插进宿主主文档的 <head>，
   裸选择器（.v-card / html / body）会改到整个主程序。 */
/* 子项之间**不能统一 14px**：这一页有 16 个子项，统一 14px 就是 15 段、
   合计 224px 纯空白——比整个顶部数字条还高。而真正需要「隔开」的只有区块
   之间那两三处，组头与它自己的卡片之间、面板与面板之间本来就该贴紧。
   所以默认 5px（同组内元素的呼吸感），区块标题自己带上方间距（见 .ptrk-sec）。 */
.ptrk { display: flex; flex-direction: column; gap: 5px; }

/* ---- 顶部：单一锚点 + 参考指标 ---- */
.ptrk-hero { display: grid; grid-template-columns: minmax(200px, 0.9fr) 2.4fr; gap: 10px;
              align-items: stretch; }
/* 右侧上下两段：四格指标 + 一条可信度。min-width:0 让网格列能被压缩，
   否则「规则库可信度」这类 nowrap 文本会把整列撑开。 */
.ptrk-hero__right { display: flex; flex-direction: column; gap: 8px; min-width: 0; }

/* ---- 顶部释义：一行小字，紧跟数字 ----
   它解释的是「已核对 / 未核对」两个标签，所以必须贴着可信度图例，
   不能落成页面底部的一段免责声明。overflow-wrap 保证长句在窄屏折行
   而不是横向溢出。 */
.ptrk-hero-note { font-size: .72rem; line-height: 1.5;
                  color: rgba(var(--v-theme-on-surface), .5);
                  overflow-wrap: anywhere; }

/* ---- 可信度：分段条 + 图例 ----
   原来它是一整段独立模块（131px），讲的和数字条同一件事。并进 hero 后
   只保留条与图例，标题「规则库可信度」由结论文字承担。 */
.ptrk-trust { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.ptrk-trust__bar { display: flex; height: 6px; border-radius: 3px; overflow: hidden;
                   background: rgba(var(--v-theme-on-surface), .08); }
.ptrk-trust__seg { height: 100%; }
.ptrk-trust__seg--ok { background: rgb(var(--v-theme-success)); }
.ptrk-trust__seg--warn { background: rgb(var(--v-theme-warning)); }
.ptrk-trust__seg--bad { background: rgb(var(--v-theme-error)); }
.ptrk-trust__legend { display: flex; align-items: center; flex-wrap: wrap;
                      gap: 2px 12px; font-size: .71rem; line-height: 1.4;
                      color: rgba(var(--v-theme-on-surface), .55); }
.ptrk-trust__item { display: inline-flex; align-items: center; gap: 4px;
                    white-space: nowrap; }
.ptrk-trust__verdict { font-size: .71rem; font-weight: 600; white-space: nowrap; }
/* 「另有 N 条规则缺字段」：它**不是**比例条的一段，而是正交维度的一句补充。
   用斜线分隔 + 更淡的颜色，让它看起来像注解而不是第三个数字。 */
.ptrk-trust__aside { font-size: .7rem;
                     color: rgba(var(--v-theme-on-surface), .42);
                     padding-left: 10px;
                     border-left: 1px solid rgba(var(--v-theme-on-surface), .14); }
.ptrk-trust__verdict--ok { color: rgb(var(--v-theme-success)); }
.ptrk-trust__verdict--warn { color: rgb(var(--v-theme-warning)); }
.ptrk-trust__verdict--bad { color: rgb(var(--v-theme-error)); }
.ptrk-trust__verdict--idle { color: rgba(var(--v-theme-on-surface), .5); }

.ptrk-anchor { position: relative; display: flex; flex-direction: column;
               padding: 14px 16px; border-radius: 12px; overflow: hidden;
               border: 1px solid rgba(var(--v-theme-error), .28);
               background: rgba(var(--v-theme-error), .06); }
.ptrk-anchor--clear { border-color: rgba(var(--v-theme-success), .28);
                      background: rgba(var(--v-theme-success), .06); }
.ptrk-anchor__label { display: flex; align-items: center; gap: 6px;
                      font-size: .75rem; font-weight: 600; letter-spacing: .03em;
                      color: rgba(var(--v-theme-on-surface), .62); }
.ptrk-anchor__value { margin-top: 4px; font-size: 2.75rem; font-weight: 700;
                      line-height: 1; letter-spacing: -.03em;
                      font-variant-numeric: tabular-nums;
                      color: rgb(var(--v-theme-error)); }
.ptrk-anchor--clear .ptrk-anchor__value { color: rgb(var(--v-theme-success)); }
.ptrk-anchor__hint { margin-top: auto; padding-top: 8px; font-size: .74rem;
                     line-height: 1.45; color: rgba(var(--v-theme-on-surface), .55); }

.ptrk-metrics { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; }
.ptrk-metric { display: flex; flex-direction: column; min-width: 0;
               padding: 10px 12px; border-radius: 12px;
               border: 1px solid rgba(var(--v-theme-on-surface), .10);
               background: rgba(var(--v-theme-on-surface), .035); }
.ptrk-metric__name { font-size: .72rem; font-weight: 600; letter-spacing: .02em;
                     color: rgba(var(--v-theme-on-surface), .6);
                     white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ptrk-metric__value { margin-top: 8px; font-size: 1.5rem; font-weight: 700;
                      line-height: 1.05; font-variant-numeric: tabular-nums;
                      color: rgb(var(--v-theme-on-surface)); }
.ptrk-metric--warn .ptrk-metric__value { color: rgb(var(--v-theme-warning)); }
.ptrk-metric--ok .ptrk-metric__value { color: rgb(var(--v-theme-success)); }
.ptrk-metric__meta { margin-top: auto; padding-top: 6px; font-size: .7rem;
                     line-height: 1.35; color: rgba(var(--v-theme-on-surface), .48);
                     /* 允许换行：窄屏两列布局下卡片只有约 190px，
                        「MP 内 34 · 仅规则库 8」实测 client=187 scroll=197，
                        不给换行机会就会顶出卡片。中文换行不破坏可读性，
                        因为这里每一段本身就是完整短语，断在「·」处也自然。 */
                     overflow-wrap: anywhere; }

/* ---- 规则库可信度：分段条，不依赖 VProgressLinear（宿主未实现） ---- */
.ptrk-meter { padding: 12px 14px; border-radius: 12px;
              border: 1px solid rgba(var(--v-theme-on-surface), .10);
              background: rgba(var(--v-theme-on-surface), .025); }
.ptrk-meter__head { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 8px; }
.ptrk-meter__title { font-size: .82rem; font-weight: 600; white-space: nowrap; }
.ptrk-meter__verdict { font-size: .74rem; font-weight: 600; white-space: nowrap; }
.ptrk-meter__verdict--ok { color: rgb(var(--v-theme-success)); }
.ptrk-meter__verdict--warn { color: rgb(var(--v-theme-warning)); }
.ptrk-meter__verdict--bad { color: rgb(var(--v-theme-error)); }
.ptrk-meter__verdict--idle { color: rgba(var(--v-theme-on-surface), .5); }
/* 比例靠右，但**窄屏下要能落到下一行**：margin-left:auto 在 flex-wrap 里
   会把这一项推到行尾，行内放不下时换行而不是溢出。 */
.ptrk-meter__ratio { margin-left: auto; font-size: .78rem; font-weight: 700;
                     font-variant-numeric: tabular-nums; white-space: nowrap;
                     color: rgba(var(--v-theme-on-surface), .75); }
.ptrk-meter__bar { display: flex; height: 8px; margin: 10px 0 9px;
                   border-radius: 999px; overflow: hidden;
                   background: rgba(var(--v-theme-on-surface), .09); }
.ptrk-meter__seg { height: 100%; }
.ptrk-meter__seg--ok { background: rgb(var(--v-theme-success)); }
.ptrk-meter__seg--warn { background: rgb(var(--v-theme-warning)); }
.ptrk-meter__seg--bad { background: rgb(var(--v-theme-error)); }
.ptrk-meter__legend { display: flex; flex-wrap: wrap; gap: 4px 14px;
                      font-size: .72rem; color: rgba(var(--v-theme-on-surface), .6); }
.ptrk-meter__legend b { font-weight: 700; font-variant-numeric: tabular-nums;
                        color: rgba(var(--v-theme-on-surface), .85); }
.ptrk-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%;
            margin-inline-end: 6px; vertical-align: middle; }
.ptrk-dot--ok { background: rgb(var(--v-theme-success)); }
.ptrk-dot--warn { background: rgb(var(--v-theme-warning)); }
.ptrk-dot--bad { background: rgb(var(--v-theme-error)); }
.ptrk-dot--idle { background: rgba(var(--v-theme-on-surface), .3); }

/* ---- 区块标题：竖线 + 标题 + 数量 + 一条延伸到右边的细线 ---- */
/* 区块标题承担「换一个话题」的信号，间距给在这里而不是根容器的 gap 上：
   只有三处需要这么大的间隔，根容器统一给就会变成 16 处都空 14px。 */
.ptrk-sec { display: flex; align-items: center; gap: 8px; margin-top: 12px; }
/* 配置表单里 VRow 之间没有 gap，分区标题必须自己撑开上方空白，
   否则会紧贴上一个输入框的说明文字，被读成那段说明的一部分。 */
.ptrk-sec--spaced { margin-top: 26px; margin-bottom: 4px; }
.ptrk-sec__bar { flex: none; width: 3px; height: 15px; border-radius: 2px;
                 background: rgb(var(--v-theme-primary)); }
.ptrk-sec__title { font-size: .92rem; font-weight: 700; letter-spacing: -.01em; }
.ptrk-sec__count { font-size: .72rem; font-weight: 600; font-variant-numeric: tabular-nums;
                   color: rgba(var(--v-theme-on-surface), .45); }
.ptrk-sec__rule { flex: 1 1 auto; height: 1px; min-width: 12px;
                  background: rgba(var(--v-theme-on-surface), .12); }

/* ---- 折叠面板：标题行高度与字重，让分组读起来像"分组" ---- */
/* 面板高度是整个页面最大的成本：20 个站 × 每站 54px = 1080px，占全页 57%。
   46px 是 Vuetify 的默认触摸下限，站点行内容只有 23px —— 也就是说一半高度
   是外壳。宽屏把标题压到 34，靠上下内边距而不是 min-height 撑开；
   **窄屏媒体查询里恢复 44**：手指点击与鼠标点击不是一个标准。 */
.ptrk .v-expansion-panel { border-radius: 10px !important;
                           border: 1px solid rgba(var(--v-theme-on-surface), .07); }
.ptrk .v-expansion-panel + .v-expansion-panel { margin-top: 1px; }
.ptrk .v-expansion-panel-title { min-height: 34px !important;
                                 padding-inline: 12px !important;
                                 padding-block: 4px !important; }
.ptrk .v-expansion-panel-title__overlay { border-radius: 10px; }
.ptrk .v-expansion-panel-text__wrapper { padding: 0 12px 12px !important; }
.ptrk-panel-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; width: 100%; }
.ptrk-panel-title__text { font-size: .84rem; font-weight: 600;
                          color: rgb(var(--v-theme-on-surface)); }

/* ---- 待处理：组头 + 直排卡片 ----
   不再套折叠外壳。折叠只做了一件事——把最该被读到的内容藏起来，
   代价是每个面板 46px 标题行 + 一圈边框。 */
.ptrk-risk-group { display: flex; align-items: baseline; flex-wrap: wrap;
                   gap: 2px 8px; margin-top: 2px; }
.ptrk-risk-group__title { font-size: .84rem; font-weight: 700; letter-spacing: -.01em;
                          white-space: nowrap; }
/* 说明吃掉剩余宽度并允许换行：它是一句解释，不是标签 */
.ptrk-risk-group__hint { flex: 1 1 auto; min-width: 0; font-size: .72rem; line-height: 1.45;
                         color: rgba(var(--v-theme-on-surface), .5); }

/* ---- 风险卡片：一条风险一张卡，逐行读，不做两列表格 ---- */
.ptrk-risk { padding: 8px 12px; border-radius: 8px;
             border: 1px solid rgba(var(--v-theme-on-surface), .08);
             border-left-width: 3px;
             background: rgba(var(--v-theme-on-surface), .02); }
.ptrk-risk--critical { border-left-color: rgb(var(--v-theme-error)); }
.ptrk-risk--warning { border-left-color: rgb(var(--v-theme-warning)); }
.ptrk-risk--info { border-left-color: rgb(var(--v-theme-info)); }
.ptrk-risk__head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.ptrk-risk__title { font-size: .85rem; font-weight: 600; }
.ptrk-risk__site { font-size: .72rem; color: rgba(var(--v-theme-on-surface), .45); }
.ptrk-risk__line { margin-top: 5px; font-size: .78rem; line-height: 1.55;
                   color: rgba(var(--v-theme-on-surface), .68); }
.ptrk-risk__act { display: flex; align-items: flex-start; gap: 6px;
                  margin-top: 7px; font-size: .78rem; line-height: 1.5;
                  color: rgb(var(--v-theme-primary)); }

/* ---- 表格：只压高度与内边距，不改颜色 ---- */
.ptrk-table th { height: 34px !important; padding: 0 8px !important;
                 font-size: .72rem; font-weight: 600; white-space: nowrap;
                 color: rgba(var(--v-theme-on-surface), .58); }
.ptrk-table td { padding: 7px 8px !important; font-size: .8rem; vertical-align: middle; }
.ptrk-table td.ptrk-kv__k { width: 92px; font-size: .74rem; font-weight: 600;
                            white-space: nowrap;
                            color: rgba(var(--v-theme-on-surface), .55); }
.ptrk-table tbody tr:hover { background: rgba(var(--v-theme-on-surface), .03); }

/* ---- 小表：只剩「项目 / 要求」两列（展开后的其余条款） ---- */
/* 这条注释留在这里是因为它解释了一个反复踩的坑：class 挂在 ``VTable`` 根节点上，
   而该根节点是 ``div.v-table``，真正的 ``<table>`` 在它内部。
   ``table-layout`` 这类属于 table 的属性必须写到内层，写在 div 上静默无效。 */
.ptrk-kv__k--emph { color: rgb(var(--v-theme-primary)) !important; }

/* ---- 站点清单：一行一站，默认全部收起 ---- */
/* 改版前这里是「三个分组 × 一张 6 列表格」。20 个站 = 20 行 × 6 列，每列都被
   压到刚够塞下最长的值，眼睛要在列之间来回跳；手机上六列放不进一行，只能横滑。

   现在一行只放「哪个站 / 三条硬要求 / 数据可不可信」。**一屏 12~14 个站**，
   这是这次改版的全部目的：先能扫完，再决定点开哪个。

   中文竖排的根因是 CJK 最小内容宽度 = 1 个汉字：flex 子项的 ``min-width``
   默认是 ``auto``，容器一挤，短标签就被压成一字一行的窄条。所以站名与标签
   一律 ``text-no-wrap`` 语义（``white-space: nowrap``），可伸缩的只有域名。 */
.ptrk-group { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 8px;
              margin-top: 10px; }
.ptrk-group__title { font-size: .84rem; font-weight: 700; letter-spacing: -.01em;
                     white-space: nowrap; }
/* 说明允许换行并吃掉剩余宽度：它是一句解释，不是标签 */
.ptrk-group__hint { flex: 1 1 auto; min-width: 0; font-size: .72rem; line-height: 1.45;
                    color: rgba(var(--v-theme-on-surface), .5); }

/* ---- 分类总览条：几格等宽并排，把「分类」横着摆出来 ----

   用途有两处：站点清单顶部（无规则 / 已齐 / 未加入 MP），待处理区顶部
   （账号风险 / 规则待补充 / 可选优化）。两处都是「分类横着看、内容竖着排」。

   为什么不用 VRow/VCol：VCol 走的是断点栅格，窄屏会把三格折成三行，
   正好抵消「一眼看全」这个目的。这里用 flex + 最小宽度控制换行阈值：
   宽度够就一行三格，不够才换行，且换行后仍是等宽。

   min-width 是关键：CJK 的最小内容宽度是 1 个汉字，不给下限时窄屏会把
   每格压成一字宽的长条。 */
.ptrk-ov { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 10px; }
.ptrk-ov__cell { flex: 1 1 0; min-width: 116px; display: flex; align-items: baseline;
                 flex-wrap: wrap; gap: 2px 6px; padding: 6px 9px; border-radius: 6px;
                 background: rgba(var(--v-theme-on-surface), .035);
                 border-left: 3px solid rgba(var(--v-theme-on-surface), .18); }
.ptrk-ov__num { font-size: 1.02rem; font-weight: 800; line-height: 1.1;
                font-variant-numeric: tabular-nums; white-space: nowrap; }
.ptrk-ov__title { font-size: .76rem; font-weight: 600; white-space: nowrap; }
/* 说明吃掉整行并允许换行：它是一句解释，不是标签 */
.ptrk-ov__hint { flex: 1 1 100%; min-width: 0; font-size: .68rem; line-height: 1.4;
                 color: rgba(var(--v-theme-on-surface), .52); }
/* 颜色只上到左侧竖线：整格铺色会让三格抢戏，而它们只是导航 */
.ptrk-ov__cell--error { border-left-color: rgb(var(--v-theme-error)); }
.ptrk-ov__cell--warning { border-left-color: rgb(var(--v-theme-warning)); }
.ptrk-ov__cell--info { border-left-color: rgb(var(--v-theme-info)); }
.ptrk-ov__cell--success { border-left-color: rgb(var(--v-theme-success)); }
.ptrk-ov__cell--grey { border-left-color: rgba(var(--v-theme-on-surface), .32); }

/* 窄屏：三格排不下就两格一行，格子内边距收紧。字号不动——
   这些数字是页面上最该被读到的，缩小等于降级。 */
@media (max-width: 600px) {
  .ptrk-ov { gap: 4px; }
  .ptrk-ov__cell { flex: 1 1 46%; min-width: 0; padding: 5px 7px; }
}

/* ---- 账号存量块 ----
   与上面那组 .ptrk-ov 共用同一套格子样式（四格、等宽、左竖线配色），
   只多一层包裹和一个标题行。共用是刻意的：两块总览在页面上上下相邻，
   间距或字号只要差一点，看着就像两个不同来源拼起来的。

   为什么需要外层 .ptrk-ov-wrap：没有它，这块和上面的 hero 之间、以及和
   下面的采集错误之间就没有统一的垂直间距，只能靠每个调用点自己加 margin，
   迟早不一致。 */
.ptrk-ov-wrap { margin: 2px 0 12px; }
.ptrk-ov-head { display: flex; align-items: baseline; flex-wrap: wrap;
                gap: 2px 8px; margin: 0 0 4px; }
.ptrk-ov-head__title { font-size: .82rem; font-weight: 700; white-space: nowrap; }
/* 标题的说明可以换行，但不要挤掉标题本身 */
.ptrk-ov-head__hint { flex: 1 1 auto; min-width: 0; font-size: .7rem; line-height: 1.4;
                      color: rgba(var(--v-theme-on-surface), .52); }
/* 四格的数字比三格的长（「148.31T」），最小宽度要略大一点，
   否则窄屏下会先被压成一字宽的长条 */
.ptrk-ov-wrap .ptrk-ov__cell { min-width: 128px; }
@media (max-width: 600px) {
  .ptrk-ov-wrap .ptrk-ov__cell { min-width: 0; }
}

/* 站点清单的每一行就是折叠面板的标题。面板本身已经有一圈边框，行内只做排布。 */
.ptrk-row { display: flex; align-items: center; flex-wrap: wrap;
            gap: 4px 8px; width: 100%; min-width: 0; }
.ptrk-row__name { font-size: .85rem; font-weight: 600; white-space: nowrap;
                  color: rgb(var(--v-theme-on-surface)); }
/* 域名是唯一标识，但扫读靠的是站名——所以它小一档、让出剩余宽度。
   min-width: 0 必须有，否则 CJK/域名的最小内容宽度会把同一行的其它项挤扁。 */
.ptrk-row__domain { flex: 0 1 auto; min-width: 0; font-size: .72rem;
                    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
                    color: rgba(var(--v-theme-on-surface), .42); }

/* 三条硬要求：标签 + 值，中间不留大间距。整体靠右前先给一个自动 margin，
   放不下时整块换行——父容器 flex-wrap 已经开了，换行后拿到整行宽度，
   不会出现「标签被压成一字一行」。 */
/* 硬要求紧邻状态码向左排；把剩余空间交给它前面的 auto，**只留一个 auto**。
   这样「待补充」和「原文已核对」两种行里，状态码都停在行尾同一列——
   扫读时眼睛有固定落点。原来 keys 与 state 各有一个 auto，两个 auto 平分
   剩余空间：两条行尾分别在 397 与 1259，相差 835px。 */
.ptrk-row__keys { display: flex; align-items: center; flex-wrap: wrap;
                  gap: 2px 12px; margin-left: auto; }
.ptrk-row__key { display: inline-flex; align-items: baseline; gap: 4px;
                 font-size: .74rem; white-space: nowrap;
                 color: rgba(var(--v-theme-on-surface), .55); }
.ptrk-row__key b { font-weight: 600; font-variant-numeric: tabular-nums;
                   color: rgb(var(--v-theme-on-surface)); }
/* 插件没有这项资料。**不能显示成空白或「无」**——那等于把「不知道」说成
   「没有要求」，两者后果完全相反。用 warning 色 + 虚线下划线，扫一眼就能
   看出「这里缺东西」，而不是「这里没事」。 */
.ptrk-row__key--missing b { color: rgb(var(--v-theme-warning)); font-weight: 500;
                            text-decoration: underline dotted; text-underline-offset: 3px; }
/* 无规则档案的站：一句话代替三条硬要求，用 warning 色标出来。
   margin-left: auto 让它吃掉剩余空间，把状态码顶到行尾——和上面有规则的
   行保持一致。少了这一句，这一行的状态码会停在 x≈354，而上一行的在 1259，
   同一张清单里两种落点，扫读时视线要来回跑。 */
.ptrk-row__none { flex: 0 1 auto; min-width: 0; font-size: .74rem;
                  color: rgb(var(--v-theme-warning)); margin-left: auto; }
/* 可信度标签紧跟在硬要求后面，**不能再写 margin-left: auto**。
   两个 auto 会平分剩余空间：硬要求被推到行中间、状态码贴到行尾，
   两者之间空出半行宽（1280px 下实测 470px）。截图里看起来像「右边掉了一块」。
   只让硬要求吃剩余空间（它那个 auto），状态码自然紧跟其后。 */
.ptrk-row__state { margin-left: 10px; flex: none; }

/* ---- 展开后：四个硬要求的数字格 ---- */
/* auto-fit + minmax 让格数自己适应：有盒子条款时 4 格、没有时 3 格，
   窄屏自动降成 2 列，不需要为每种格数单独写媒体查询。 */
.ptrk-reqs { display: grid; gap: 8px; margin-top: 12px;
             grid-template-columns: repeat(auto-fit, minmax(132px, 1fr)); }
.ptrk-req { display: flex; flex-direction: column; min-width: 0;
            padding: 9px 11px; border-radius: 10px;
            border: 1px solid rgba(var(--v-theme-on-surface), .10);
            background: rgba(var(--v-theme-on-surface), .025); }
.ptrk-req__name { font-size: .72rem; font-weight: 600; white-space: nowrap;
                  color: rgba(var(--v-theme-on-surface), .55); }
.ptrk-req__value { margin-top: 4px; font-size: 1.02rem; font-weight: 700;
                   line-height: 1.25; font-variant-numeric: tabular-nums;
                   overflow-wrap: anywhere; }
.ptrk-req__note { margin-top: auto; padding-top: 6px; font-size: .7rem;
                  line-height: 1.4; overflow-wrap: anywhere;
                  color: rgba(var(--v-theme-on-surface), .5); }
/* 缺资料的格子换一种底色和值的颜色，让它从「有要求」的格子里跳出来 */
.ptrk-req--missing { border-style: dashed;
                     border-color: rgba(var(--v-theme-warning), .45);
                     background: rgba(var(--v-theme-warning), .06); }
.ptrk-req--missing .ptrk-req__value { color: rgb(var(--v-theme-warning)); font-weight: 600; }

/* ---- 展开后：来源与归属的一行标签 ---- */
.ptrk-tagline { display: flex; flex-wrap: wrap; gap: 4px 6px; margin-bottom: 2px; }

/* ---- 规则原文 ---- */
.ptrk-quote { padding: 9px 12px; border-radius: 0 8px 8px 0;
              border-left: 3px solid rgba(var(--v-theme-on-surface), .18);
              background: rgba(var(--v-theme-on-surface), .025);
              font-size: .78rem; line-height: 1.7; white-space: pre-wrap;
              overflow-wrap: anywhere; }
/* 原文长度不可控（有的站一整页）。给高度上限 + 内部滚动，**不再套一层折叠面板**：
   面板套面板要点三次才看到原文，内层点击还会冒泡到外层把整块收起来。
   滚动条本身就是「还有内容」的信号，比一个「展开原文」的按钮更省事。
   max-height 用 rem 而不是 px：用户调大字号时窗口跟着长，不会把文字切掉。 */
.ptrk-quote--scroll { max-height: 15rem; overflow-y: auto; }

/* ---- 操作栏 ---- */
.ptrk-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
/* 三条说明**纵向排列、各占整行**，不要并成三列。
   flex: 1 1 240px 让它们在 1280px 下挤成三列、每列 329px、各折 2~3 行
   （实测三条并排的样子像三张互不相干的卡片）。它们其实是「依次阅读」的
   三条注意事项，并排时读者要横着扫，容易读串行。
   flex-basis: 100% 才是确定让它们各占一行——只靠 flex-wrap 能不能换行
   取决于剩余宽度，是碰运气。 */
.ptrk-actions__note { flex: 1 1 100%; min-width: 0;
                      font-size: .72rem; line-height: 1.45;
                      color: rgba(var(--v-theme-on-surface), .5); }

/* ---- 站点详情：账号现状的指标格 ----
   0.0.25 起从「一段空格分隔的文字」改成「标签 + 值」成对分格：七项横排时
   前者会连成一片（`等级 Power User 分享率 2.34 做种 102 …`），标签和数值
   同样大小同样颜色，一眼扫过去是一串词，没法快速定位某一项。
   成对之后每格只有一个数字要看，标签退成小号灰字只做说明。
   用 flex + min-width 而不是 VCol：VCol 走断点栅格，窄屏会折成七行，
   正好抵消「一眼看全」的目的。 */
.ptrk-account { display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: .76rem;
                color: rgba(var(--v-theme-on-surface), .62); }
/* min-width:0 是防竖排的：flex 子项默认 min-width:auto，中文的最小内容宽度
   是「一个字」，容器一窄就把「做种体积」压成四行单字。 */
.ptrk-account__item { display: inline-flex; align-items: baseline; gap: 4px;
                      min-width: 0; }
.ptrk-account__k { white-space: nowrap;
                   color: rgba(var(--v-theme-on-surface), .48); }
.ptrk-account b { font-weight: 700; font-variant-numeric: tabular-nums;
                  white-space: nowrap;
                  color: rgb(var(--v-theme-on-surface)); }

/* ---- 窄屏：清单行改两段式，数字格降成两列 ---- */
@media (max-width: 640px) {
  /* 宽屏把面板标题压到 34px（鼠标点击不吃 44px 的触摸标准），窄屏必须还回来：
     手指比鼠标粗得多，34px 高的行在手机上很容易点错相邻的站。 */
  .ptrk .v-expansion-panel-title { min-height: 44px !important; }
  /* 站名一行、三条硬要求另起一行。宽屏那套「硬要求靠右」在 287px 的容器里
     放不下：站名 nowrap 要 90px，三条硬要求加起来约 210px，剩给它们的只有
     不到 100px，标签会被压成一字一行。换行后每段拿到整行宽度，读起来是
     「站名 / 要求」两行，符合手机上的扫读习惯。 */
  .ptrk-row__keys { margin-left: 0; flex-basis: 100%; }
  /* 可信度标签在同组里独占一行，左边的 10px 在这里会把整行推得不对齐 */
  .ptrk-row__state { margin-left: 0; }
  /* 「另有 N 条规则缺字段」在 373px 里和前面三项挤一行会被挤到贴右边缘。
     整块换行 + 去掉左边框与缩进：换行后它独占一行，那条竖线反而成了
     一个没有左邻的孤立竖条。 */
  .ptrk-trust__aside { flex-basis: 100%; padding-left: 0; border-left: 0; }
  /* 域名**不**独占一行：站名通常只有 3~8 个字符（pt / ourbits / lemonhd），
     373px 的容器里放下「站名 + 域名」绰绰有余。让它 flex-basis:100% 会白占
     一整行——20 个站就是 20 行、约 500px。窄屏下真正该做的是允许它换行
     （不截断），而不是强行让它换行。 */
  .ptrk-row__domain { flex: 0 1 auto; min-width: 0; white-space: normal;
                      overflow: visible; text-overflow: clip;
                      overflow-wrap: anywhere; }
  /* 数字格里「不登录封号」四个字 nowrap 需要 78px，两列布局下每格约 132px，
     放得下；再窄就退成一列。 */
  .ptrk-reqs { grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); }
}

/* ---- 窄屏：锚点与指标各自独占整行 ---- */
@media (max-width: 820px) {
  /* 必须写 minmax(0, 1fr)，不能写 1fr。
     1fr 等价于 minmax(auto, 1fr)，下限是**内容的最小宽度**；而这里的内容
     最小宽度由 .ptrk-metrics 的四个指标卡决定，实测 453px，于是单列被撑到
     453px，在 403px 的容器里横向溢出 50px（实测 client=403 scroll=453）。
     只有显式把下限写成 0，列宽才会真正跟着容器收缩。 */
  .ptrk-hero { grid-template-columns: minmax(0, 1fr); }
  .ptrk-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .ptrk-anchor__value { font-size: 2.2rem; }
}
"""
