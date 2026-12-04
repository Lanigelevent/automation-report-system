"""监测数据自动添加工具 · 模块化包。

包结构（行为中立拆分自原 3219 行 god module）：
  monitor_tool.app_window   —— Tkinter 主窗口与 App 类（唯一 GUI 入口）
  monitor_tool.core         —— 业务逻辑：运行(run_core)/设置(settings)/
                               配置同步(sheet_sync)/宏补丁(macro_patch)/
                               随机注入(random_inject)/COM 容错(com_support)/
                               常量(constants)
  monitor_tool.ui           —— 纯 UI 组件(widgets)/主题(theme)
  monitor_tool.utils        —— 路径解析(paths)/磁盘日志(log)

公共出口（稳定、供 app.py / 测试 / 外部调用）：App、run_core。

=====================================================================
本文件只做一件事：让「导入包」这件事本身**零副作用**
=====================================================================
两个公共出口 App / run_core 全部走 PEP 562 模块级 ``__getattr__`` 惰性导出。
模块体**不 import 任何子模块** —— 这是三条实证教训换来的：

【2026-09-02 全检 P1-3 · tkinter】
  原实现顶层 ``from monitor_tool.app_window import App``，于是**任何**
  ``import monitor_tool.<anything>``（哪怕只想要一个纯函数常量）都会拉起
  tkinter。在无 tkinter 的解释器上（本机默认 python 3.13.14 即如此），
  ``tests/run_all_tests.py`` 当时的 22 个套件（**现为 34 个**）会**全部**以
  ``ModuleNotFoundError: No module named 'tkinter'`` 失败。
  这不影响 exe（PyInstaller 自带 tkinter），但制造了一个「总入口全红」的常态——
  人在这种状态下最容易做的事就是放宽判定条件，那就是下一次假绿。

【2026-09-05 架构债 P1-3 · win32com】——同一个坑的另一半，本轮补齐
  tkinter 避开了，win32com 却没避开：顶层
  ``from monitor_tool.core.run_core import run_core`` → ``run_core.py:13``
  → ``wps_automation`` → ``wps_pdf`` / ``wps_com`` / ``wps_window`` /
  ``wps_registry``，顺带把 ``pythoncom / pywintypes / win32com`` 一并拉起。
  实测 ``import monitor_tool.core.constants``（一个纯常量叶子模块）会连带
  **17 个 monitor_tool 模块 + 3 个 pywin32 包**进 ``sys.modules``；
  对 core.common / sheet_sync / random_inject 等每个目标探测结果完全相同。
  后果：pywin32 一旦缺失或损坏，爆炸半径 = 全部 **34 个套件**，而其中
  日志脱敏、备份保留、GUI 美化、批量位序等绝大多数套件与 COM 毫无关系。
  修法：把 ``run_core`` 也纳入同一套 PEP 562 惰性机制（不另起炉灶），
  使「纯逻辑模块」在静态上和运行期**都是**叶子。

  兼容性已核实：全仓 ``from monitor_tool import run_core`` 零命中，
  所有调用点写的都是 ``from monitor_tool.core.run_core import run_core``
  （app_window.py:41、自动添加监测数据_GUI.py:9 及 5 个测试套件）；
  即便将来有人写包级导入，``from X import name`` 也会触发 ``__getattr__``，
  语法零改动。

  验收命令（修复后必须成立，修复前输出含 win32com）：
    PYTHONPATH=src py -3 -c "import monitor_tool.core.constants, sys; \
      print([m for m in sys.modules if m.startswith('win32')])"     → []
"""
from __future__ import annotations

__all__ = ["App", "run_core"]

# 惰性导出表：只有真正访问这些名字时才导入对应模块。
#   App      —— 拉起 tkinter（无 tkinter 解释器上会 ImportError）
#   run_core —— 拉起 wps_* 全家桶 + pywin32（COM 故障会连带炸掉无关套件）
# 新增惰性出口只需在此登记，勿在模块体加顶层 import。
_LAZY = {"App": "monitor_tool.app_window",
         "run_core": "monitor_tool.core.run_core"}


def __getattr__(name):
    """PEP 562 惰性导出：仅当访问 App / run_core 时才导入对应重模块。"""
    mod = _LAZY.get(name)
    if mod is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib
    value = getattr(importlib.import_module(mod), name)
    globals()[name] = value          # 缓存，后续访问不再走本函数
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY))
