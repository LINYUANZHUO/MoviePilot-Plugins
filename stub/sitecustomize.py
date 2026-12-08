"""
测试用宿主桩。

只提供插件在**导入期**真正访问的宿主符号；运行期的数据访问由各测试用例
自行替换，因此这里不做任何业务模拟。
"""
import logging
import sys
import types


def _pkg(name):
    m = types.ModuleType(name)
    m.__path__ = []
    sys.modules[name] = m
    return m


def _mod(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


for pkg in ("app", "app.sdk", "app.schemas"):
    _pkg(pkg)

_mod("app.sdk.logging", logger=logging.getLogger("mediabutler-test"))
_mod("app.sdk.plugin", _PluginBase=object, PluginManager=object,
     PluginChain=object, ModuleManager=object)
_mod("app.sdk.events", Event=object,
     eventmanager=types.SimpleNamespace(register=lambda *a, **k: (lambda f: f)))
_mod("app.sdk.config", settings=types.SimpleNamespace())
_mod("app.sdk.queries")
_mod("app.sdk.services")
_mod("app.schemas.types",
     MessageType=types.SimpleNamespace(Plugin="插件"),
     EventType=types.SimpleNamespace(PluginAction="plugin.action"))
