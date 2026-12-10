# MoviePilot 插件仓库

个人维护的 [MoviePilot](https://github.com/jxxghp/MoviePilot) V3 插件集合。

## 插件列表

| 插件 | ID | 版本 | 说明 |
|---|---|---|---|
| [影库体检](plugins.v3/mediabutler/README.md) | `MediaButler` | 0.0.18 | 巡检订阅进度、整理失败、服务连通性与磁盘余量 |
| [PT规则助手](plugins.v3/ptrulekeeper/README.md) | `PTRuleKeeper` | 0.0.11 | 整理 PT 站点规则档案，提醒保号风险 |

两个插件的界面都用宿主默认的 **Vuetify JSON 模式**渲染：后端返回组件树，
没有任何前端构建产物，也就不需要 npm 工具链。

---

## 安装方式

### 方式一：作为插件市场添加（推荐）

1. MoviePilot → **设置** → **插件** → 插件市场仓库地址（`PLUGIN_MARKET`）
2. 追加本仓库地址，多个地址用英文逗号分隔：

```
https://github.com/yzmdc/MoviePilot-Plugins
```

3. 保存后回到插件页刷新，即可在市场中看到本仓库的插件

### 方式二：本地仓库安装

若网络无法访问 GitHub，可把本仓库下载解压到本地，在 `PLUGIN_LOCAL_REPO_PATHS` 中指向该目录。详见各插件 README。

---

## 仓库结构

```
.
├── package.json          # 基础索引（兼容 V1/V2/V3 读取）
├── package.v3.json       # V3 索引，V3 宿主优先读取
├── icons/                # 插件图标
└── plugins.v3/           # V3 插件源码，目录名为插件 ID 小写
    ├── mediabutler/
    └── ptrulekeeper/
```

**目录命名约定**：`plugins.v3/<插件ID小写>/`。宿主按 `插件ID.lower()` 定位目录，大小写或拼写不符会被静默跳过。

---

## 版本号约定

格式 `MAJOR.MINOR.PATCH`，与语义化版本一致。三位的含义：

| 位 | 含义 | 何时递增 |
|---|---|---|
| `MAJOR` 首位 | 功能完善、准备正式上线 | 到这一步才用 1.0.0 |
| `MINOR` 中间位 | 阶段性小版本 | **需要维护者确认**，不自行决定 |
| `PATCH` 末位 | 开发测试阶段的常规迭代 | 修 bug、调界面，可直接发布 |

**两个插件各自独立演进，版本号不需要对齐。** 官方仓库 60 个 V3 插件的版本从
`0.0.1`（TunnelYield）到 `6.1.7`（BrushFlow）都有，没有任何插件因为「别人版本号高」
去追平。

**版本号只能增大。** 这不是风格问题：宿主的更新判定是
`compare_version(installed, "<", online)`（`app/runtime/extensions/plugin/metadata.py`），
已装 `0.0.17` 而市场发布 `0.0.16` 时比较结果为假——市场页显示「已是最新」，
实际代码已经改了，只有升级链路静默失效。守卫见
`tests/v3/test_market_manifest.py::test_version_never_goes_backwards`。

改版本号要同步六处，漏掉任何一处都不会报错：

1. 插件类属性 `plugin_version`（运行时唯一真正生效的地方）
2. `package.v3.json` 的 `version` 与 `history` 键
3. `package.json` 的 `version` 与 `history` 键（兜底路径才读，漏改静默失效）
4. 本文件上方插件表的版本列
5. 插件自身 README 的更新记录小节标题
6. `tests/host/test_host_contract.py` 里的版本断言

---

## 许可

[MIT](LICENSE)

---

## 相关链接

- [MoviePilot 主程序](https://github.com/jxxghp/MoviePilot)
- [官方插件市场](https://github.com/jxxghp/MoviePilot-Plugins)
- [插件开发文档](https://github.com/jxxghp/MoviePilot/blob/v3/docs/PLUGIN_DEV.md)
