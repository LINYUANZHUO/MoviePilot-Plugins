# MoviePilot 插件仓库

个人维护的 [MoviePilot](https://github.com/jxxghp/MoviePilot) V3 插件集合。

## 插件列表

| 插件 | ID | 版本 | 说明 |
|---|---|---|---|
| [影库体检](plugins.v3/mediabutler/README.md) | `MediaButler` | 0.0.18 | 巡检订阅进度、整理失败、服务连通性与磁盘余量 |
| [PT规则助手](plugins.v3/ptrulekeeper/README.md) | `PTRuleKeeper` | 0.0.13 | 整理 PT 站点规则档案，提醒保号风险 |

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

## 开发

### 跑测试

```bash
pip install -r requirements-test.txt
python -m pytest
```

`pytest.ini` 已经把 `testpaths` 指到 `tests/v3`，直接跑就是全量。要按文件看明细（`-q` 只打一行结果）：

```bash
python -m pytest -o addopts="" --no-header
```

不装宿主也能跑：`conftest.py` 会给插件装上宿主桩，覆盖 `app.sdk.*` 与
`app.db.oper.site`。这样插件仓库能独立验证自己，不必依赖某个 MoviePilot 检出。

### 宿主契约测试

`tests/host/` 下的两份文件要在**真实 MoviePilot** 里跑——它们验证的是"宿主真的认
这个插件"，用桩证明不了。跑法见 [`tests/host/README.md`](tests/host/README.md)。

### 持续集成

`.github/workflows/test.yml` 在每次推送与 PR 上跑一遍全量测试，覆盖 Python 3.11 与
3.13 两个版本。3.11 是插件代码实际用到的语法下限，3.13 是开发验证版本——跨版本跑
是为了抓出"本地能跑、用户机上 SyntaxError"这类只在装机时才暴露的问题。

CI 不装宿主，只跑 `tests/v3`。宿主契约测试需要在有 MoviePilot 源码的环境里手动跑。

---

## 许可

[MIT](LICENSE)

---

## 相关链接

- [MoviePilot 主程序](https://github.com/jxxghp/MoviePilot)
- [官方插件市场](https://github.com/jxxghp/MoviePilot-Plugins)
- [插件开发文档](https://github.com/jxxghp/MoviePilot/blob/v3/docs/PLUGIN_DEV.md)
