# MoviePilot 插件仓库

个人维护的 [MoviePilot](https://github.com/jxxghp/MoviePilot) V3 插件集合。

## 插件列表

| 插件 | ID | 版本 | 说明 |
|---|---|---|---|
| [影库体检](plugins.v3/mediabutler/README.md) | `MediaButler` | 0.0.26 | 巡检订阅进度、整理失败、服务连通性与磁盘余量 |
| [PT规则助手](plugins.v3/ptrulekeeper/README.md) | `PTRuleKeeper` | 0.0.29 | 整理 PT 站点规则档案，提醒保号风险 |

影库体检的界面用宿主默认的 **Vuetify JSON 模式**渲染（后端返回组件树，没有前端
构建产物）。PT规则助手的详情页要用标签页，JSON 模式做不到（点标签换的只是
`modelValue`，内容区不跟着变），所以它的两个页面都走 **Vue 联邦组件**，
仓库里带着 `plugins.v3/ptrulekeeper/dist/` 产物。

---

## 安装方式

### 方式一：作为插件市场添加（推荐）

1. MoviePilot → **设置** → **插件** → 插件市场仓库地址（`PLUGIN_MARKET`）
2. 追加本仓库地址，多个地址用英文逗号分隔：

```
https://github.com/linyz1130/MoviePilot-Plugins
```

3. 保存后回到插件页刷新，即可在市场中看到本仓库的插件

> **已经装过旧版的，请在升级后重新选一次来源。** 本仓库改过两次名
> （`linyuanzhuo` → `yzmdc` → `linyz1130`），宿主把已装插件的来源记在数据库里，
> 是个不会随改名更新的字符串。旧绑定会让插件卡片出现「版本号是新的、仓库地址
> 却是旧用户名、并提示已绑定仓库中暂无可用插件包」——这不缓存，等下去不会好。
>
> 修法：在插件页对该插件重新选择一次来源（指向上面的地址），**不要卸载重装**
> ——卸载不删绑定记录，重装只会把旧值原样复用。两个插件各做一次。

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

## 许可

[MIT](LICENSE)

---

## 相关链接

- [MoviePilot 主程序](https://github.com/jxxghp/MoviePilot)
- [官方插件市场](https://github.com/jxxghp/MoviePilot-Plugins)
- [插件开发文档](https://github.com/jxxghp/MoviePilot/blob/v3/docs/PLUGIN_DEV.md)
