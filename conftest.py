"""
测试入口。

做两件事：

1. 安装宿主桩：只提供插件在导入期访问的 `app.*` 符号，运行期数据由用例替换。
2. 把插件目录注册成 `plugins.v3.<id>`，与宿主 `app.plugins.<id>` 的导入路径保持一致，
   避免同一插件被两套模块名重复加载。
"""
import logging
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _pkg(name):
    module = types.ModuleType(name)
    module.__path__ = []
    sys.modules[name] = module
    return module


def _mod(name, **attrs):
    module = types.ModuleType(name)
    for key, value in attrs.items():
        setattr(module, key, value)
    sys.modules[name] = module
    return module


# --- 宿主桩 ---
for _name in ("app", "app.sdk", "app.schemas"):
    _pkg(_name)

_module = types.ModuleType("app.sdk.logging")
_module.logger = logging.getLogger("mediabutler-test")
sys.modules["app.sdk.logging"] = _module

# 基类使用带真实接口的桩，集成测试才能验证真实的继承与调用方式
sys.path.insert(0, str(ROOT / "stub"))
from fake_base import FakePluginBase  # noqa: E402

_mod("app.sdk.plugin", _PluginBase=FakePluginBase, PluginManager=object,
     PluginChain=object, ModuleManager=object)
_mod("app.sdk.events", Event=object,
     eventmanager=types.SimpleNamespace(register=lambda *a, **k: (lambda f: f)))
_mod("app.sdk.config", settings=types.SimpleNamespace())
# 桩里必须存在与宿主同名的函数，测试才能用 monkeypatch 替换它们
_mod("app.sdk.queries",
     list_subscriptions=lambda *a, **k: None,
     list_download_history=lambda *a, **k: None,
     list_transfer_history=lambda *a, **k: None)
_mod("app.sdk.services")
# 富通知结构：与宿主同为 dataclass，字段一致
from dataclasses import dataclass, field  # noqa: E402


@dataclass
class NotificationBlock:
    title: None or str = None
    text: None or str = None


@dataclass
class NotificationContent:
    title: None or str = None
    blocks: list = field(default_factory=list)

    def to_dict(self):
        return {"title": self.title, "blocks": [vars(b) for b in self.blocks]}


_mod("app.schemas.message", NotificationBlock=NotificationBlock,
     NotificationContent=NotificationContent)

_mod("app.schemas.types",
     MessageType=types.SimpleNamespace(Plugin="插件"),
     EventType=types.SimpleNamespace(PluginAction="plugin.action"))

# --- 站点 Oper 桩 ---
# 只提供 PTRuleKeeper 用到的两个方法，数据由用例替换。
# 宿主真实实现在 app/db/oper/site.py，是官方 V3 插件读取站点的允许边界。
# 包的层级必须先建好，再挂子模块，否则 `from app.db.oper.site import SiteOper`
# 会因为父包没有 __path__ 而失败。
for _name in ("app.db", "app.db.oper"):
    _pkg(_name)
_oper_site = _mod("app.db.oper.site")


class _FakeSiteOper:
    """`SiteOper` 的最小替身：站点列表与用户数据都从类属性读取。"""

    sites: list = []
    userdata: list = []

    def list_order_by_pri(self):
        return list(self.sites)

    def get_userdata(self):
        return list(self.userdata)


_oper_site.SiteOper = _FakeSiteOper
setattr(sys.modules["app.db.oper"], "site", _oper_site)

# --- 插件包映射 ---
for _name, _path in (
    ("plugins", ROOT),
    ("plugins.v3", ROOT / "plugins.v3"),
):
    _p = types.ModuleType(_name)
    _p.__path__ = [str(_path)]
    sys.modules[_name] = _p
