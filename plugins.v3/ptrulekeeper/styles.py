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
.ptrk { display: flex; flex-direction: column; gap: 14px; }

/* ---- 顶部：单一锚点 + 参考指标 ---- */
.ptrk-hero { display: grid; grid-template-columns: minmax(200px, 0.9fr) 2.4fr; gap: 10px; }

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
.ptrk-sec { display: flex; align-items: center; gap: 8px; margin-top: 2px; }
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
.ptrk .v-expansion-panel { border-radius: 10px !important;
                           border: 1px solid rgba(var(--v-theme-on-surface), .08); }
.ptrk .v-expansion-panel + .v-expansion-panel { margin-top: 6px; }
.ptrk .v-expansion-panel-title { min-height: 46px !important; padding-inline: 12px !important; }
.ptrk .v-expansion-panel-title__overlay { border-radius: 10px; }
.ptrk .v-expansion-panel-text__wrapper { padding: 0 12px 12px !important; }
.ptrk-panel-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; width: 100%; }
.ptrk-panel-title__text { font-size: .84rem; font-weight: 600;
                          color: rgb(var(--v-theme-on-surface)); }

/* ---- 风险卡片：一条风险一张卡，逐行读，不做两列表格 ---- */
.ptrk-risk { padding: 10px 12px; border-radius: 8px; margin-bottom: 6px;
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
/* 无规则档案的站：一句话代替三条硬要求，用 warning 色标出来 */
.ptrk-row__none { flex: 0 1 auto; min-width: 0; font-size: .74rem;
                  color: rgb(var(--v-theme-warning)); }
/* 可信度标签贴到行尾。auto 让它和硬要求争空间时优先收缩自己 */
.ptrk-row__state { margin-left: auto; }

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
.ptrk-actions__note { flex: 1 1 240px; font-size: .72rem; line-height: 1.45;
                      color: rgba(var(--v-theme-on-surface), .5); }

/* ---- 站点详情：账号现状的一行指标 ---- */
.ptrk-account { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: .76rem;
                color: rgba(var(--v-theme-on-surface), .62); }
.ptrk-account b { font-weight: 700; font-variant-numeric: tabular-nums;
                  color: rgb(var(--v-theme-on-surface)); }

/* ---- 窄屏：清单行改两段式，数字格降成两列 ---- */
@media (max-width: 640px) {
  /* 站名一行、三条硬要求另起一行。宽屏那套「硬要求靠右」在 287px 的容器里
     放不下：站名 nowrap 要 90px，三条硬要求加起来约 210px，剩给它们的只有
     不到 100px，标签会被压成一字一行。换行后每段拿到整行宽度，读起来是
     「站名 / 要求」两行，符合手机上的扫读习惯。 */
  .ptrk-row__keys { margin-left: 0; flex-basis: 100%; }
  /* 可信度标签不参与挤压：它是这一行「要不要点开」的主判据之一 */
  .ptrk-row__state { margin-left: 0; }
  /* 域名可以独占一行：它是唯一标识，断行不损失信息，被省略号截掉才损失 */
  .ptrk-row__domain { flex-basis: 100%; white-space: normal; overflow: visible;
                      text-overflow: clip; overflow-wrap: anywhere; }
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
