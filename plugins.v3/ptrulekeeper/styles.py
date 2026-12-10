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

/* ---- 站点总表：分配列宽，避免宽屏下各列被拉散到需要横向跳读 ---- */
/* 注意：class 挂在 ``VTable`` 根节点上，而该根节点是 ``div.v-table``，
   真正的 ``<table>`` 在它内部。``table-layout`` 必须写到内层 table 上，
   直接写 ``.ptrk-table { table-layout: fixed }`` 会落在 div 上，静默无效。 */
/* 六列都是短文本，让浏览器均分会把「站点」压窄、把空列撑宽。
   这里按内容量给一个稳定比例：站点最宽，H&R/封号次之，签到与两个标签列窄。 */
.ptrk-table--sites table { table-layout: fixed; width: 100%; }
.ptrk-table--sites table th:nth-child(1), .ptrk-table--sites table td:nth-child(1) { width: 22%; }
.ptrk-table--sites table th:nth-child(2), .ptrk-table--sites table td:nth-child(2) { width: 15%; }
.ptrk-table--sites table th:nth-child(3), .ptrk-table--sites table td:nth-child(3) { width: 15%; }
.ptrk-table--sites table th:nth-child(4), .ptrk-table--sites table td:nth-child(4) { width: 13%; }
.ptrk-table--sites table th:nth-child(5), .ptrk-table--sites table td:nth-child(5) { width: 21%; }
.ptrk-table--sites table th:nth-child(6), .ptrk-table--sites table td:nth-child(6) { width: 14%; }
/* 固定布局下 td 会按宽度换行，长文本必须允许断行而不是溢出单元格 */
.ptrk-table--sites table td { overflow-wrap: anywhere; }

/* ---- 窄屏：六列表格改回 auto 布局，交给 wrapper 横向滚动 ---- */
@media (max-width: 640px) {
  /* 宽屏那套「固定布局 + 百分比列宽」在窄屏是错的：
     容器实测只有 287px，按 22/15/15/13/21/14 分下去，最窄一列 37px，
     而「不登录封号」表头 nowrap 需要 66px、「MoviePilot」需要 71px。
     fixed 布局不会让 th 溢出，它直接把**文字裁掉**——用户看到的是
     「不登录封」和「MoviePil」，比横向滚动糟糕得多，而且看不出被裁了。

     这里改回 auto：各列按内容取宽，表格自然宽度约 373px，
     超出容器的部分由 Vuetify 自带的 .v-table__wrapper（overflow-x: auto）
     承接。宁可让用户横向滑一下，也不要给他看半截列名。
     min-width: 100% 保证内容很少时表格仍然撑满，不会缩成窄条。 */
  .ptrk-table--sites table { table-layout: auto; width: auto; min-width: 100%; }
  /* 百分比列宽必须显式清掉：auto 布局下它们退化成「建议宽度」，
     仍会把「站点」压到 22%，长域名被迫断成多行。 */
  .ptrk-table--sites table th:nth-child(1), .ptrk-table--sites table td:nth-child(1),
  .ptrk-table--sites table th:nth-child(2), .ptrk-table--sites table td:nth-child(2),
  .ptrk-table--sites table th:nth-child(3), .ptrk-table--sites table td:nth-child(3),
  .ptrk-table--sites table th:nth-child(4), .ptrk-table--sites table td:nth-child(4),
  .ptrk-table--sites table th:nth-child(5), .ptrk-table--sites table td:nth-child(5),
  .ptrk-table--sites table th:nth-child(6), .ptrk-table--sites table td:nth-child(6) {
    width: auto;
  }
  /* 「站点」列必须同时兜底和封顶。
     兜底最重要：auto 布局下这一列的最小内容宽度接近 0（域名带
     overflow-wrap: anywhere，处处可断），浏览器于是把**最窄**的宽度分给它——
     实测只剩 40px，pt1.example.com 被逐字断成 pt1/.ex/am/ple/co/m 六行，
     行高翻倍且完全读不出来。这比原来的「裁掉列名」更难读。
     min-width 取 128px：内容区 112px（128 - 左右各 8px padding），
     够放下 .75rem 的 pt13.example.com（实测 107px）。
     封顶：内容是站名 + 域名两行，不封顶会独占半张表。max-width 必须严格
     大于 min-width——两者相等时浏览器按 min-width 处理，封顶静默失效，
     浏览器还会按 min-content 语义把它当建议值，实测会跑成 460px。
     表格总宽随之变成约 462px，超出容器的部分照旧横向滚动。 */
  .ptrk-table--sites table td:nth-child(1) { min-width: 128px; max-width: 148px; }
}

/* ---- 规则原文 ---- */
.ptrk-quote { padding: 9px 12px; border-radius: 0 8px 8px 0;
              border-left: 3px solid rgba(var(--v-theme-on-surface), .18);
              background: rgba(var(--v-theme-on-surface), .025);
              font-size: .78rem; line-height: 1.7; white-space: pre-wrap;
              overflow-wrap: anywhere; }

/* ---- 操作栏 ---- */
.ptrk-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.ptrk-actions__note { flex: 1 1 240px; font-size: .72rem; line-height: 1.45;
                      color: rgba(var(--v-theme-on-surface), .5); }

/* ---- 站点详情：账号现状的一行指标 ---- */
.ptrk-account { display: flex; flex-wrap: wrap; gap: 6px 18px; font-size: .76rem;
                color: rgba(var(--v-theme-on-surface), .62); }
.ptrk-account b { font-weight: 700; font-variant-numeric: tabular-nums;
                  color: rgb(var(--v-theme-on-surface)); }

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
