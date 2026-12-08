# 宿主级契约验证

这里的两份文件**不属于插件运行时**，只用于在真实 MoviePilot 环境下验证插件。

插件最终是被宿主加载、由宿主基类实例化、在宿主进程里调度的。用桩做单元测试能覆盖
逻辑，但证明不了"宿主真的认这个插件"。本目录就是为了补上这一层。

## 为什么放在这里而不直接放进 MoviePilot 仓库

插件仓库应当能独立分发，不该依赖某个特定 MoviePilot 检出。所以这里只**存放**验证
文件，运行时再拷进宿主测试树——那里有宿主自己的 `conftest.py`，它会自动装配 Chain
运行上下文、数据库事务执行器、插件运行时等一整套依赖。手工用 Mock 拼凑这些依赖既不
可靠，也验证不出真问题（实际调试时就漏掉了 DataQueryService 未装配的情况）。

## 怎么跑

```bash
# 假设插件仓库与 MoviePilot 检出同级
cp tests/host/test_host_contract.py    ../MoviePilot/tests/integration/plugin/
cp tests/host/host_annotation_shim.py  ../MoviePilot/

cd ../MoviePilot
python -m pytest tests/integration/plugin/test_host_contract.py -p host_annotation_shim
```

`test_host_contract.py` 通过相对路径向上查找 `MyPlugins/plugins.v3/mediabutler`，
所以插件源码不需要复制进宿主，也不会污染宿主的代码树。

## host_annotation_shim.py 是什么

宿主 `v3` 分支 HEAD（commit `94f41ed`）有一处与插件无关的缺陷：
`app/adapters/external/server.py` 在模块顶层对只在 `TYPE_CHECKING` 分支导入的名字求值
注解，而该文件没有 `from __future__ import annotations`，于是 Python 3.13 导入时立刻
`NameError`。后果是**宿主自己的 `tests/conftest.py` 都加载失败**，跑任何一条宿主测试
都会在 collection 阶段报错。

这个垫片在 pytest 启动最早阶段解析该文件的 `TYPE_CHECKING` 块，把其中的名字预垫入
`builtins`，绕过求值失败。它不修改宿主源码。

上游修好后删掉垫片即可，其余文件不受影响。

## 覆盖内容

| 分组 | 验证点 |
| --- | --- |
| 继承与实例化 | 继承真实 `_PluginBase`、抽象方法齐全、基类 `__init__` 全流程跑通 |
| 元数据 | 名称/版本/图标大小写/配置前缀/命令声明 |
| 配置 | 表单结构合法、绑定字段都有默认值、落库后能原样读回、字符串数字被归一化 |
| 渲染 | 详情页与仪表盘返回合法 Vuetify JSON（宿主签名是 `get_dashboard(key)`） |
| 扩展点 | Service 声明完整、Agent 工具继承正确且名称不冲突、停用后不注册 |
| 端到端 | `inspect()` 真实跑完、结果落盘可读回、并发触发被拒、采集失败只记不抛 |
| 真实数据 | 插入 30 天未更新的订阅，确认停滞告警真的触发；刚更新的不误报 |

最后一项最有价值：曾经分页大小写成 500（宿主上限 200），导致每次查询都在 pydantic
校验阶段失败，插件把错误吞进 `snapshot.errors` 后继续跑——表面"巡检成功"，实际一条
数据都没采集到。只有把真实数据喂进去才暴露得出来。
