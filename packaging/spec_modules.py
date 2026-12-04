"""打包 spec 的 **项目模块** hiddenimports 派生（2026-10-17，单一真源化）。

为什么有这个模块
----------------
``hiddenimports`` 里的项目模块（``monitor_tool.*`` / ``app.*``）原本是一份
**手工清单**：每加一个模块就要记得往 spec 里补一行。忘了补的后果不是报错，
是 PyInstaller 打一条 Warning 就继续 —— 产出「能启动、一 import 就
``ModuleNotFoundError``」的废 exe（真实事故：`app.engine_modes` 与
`app.semantic_fields` 于 2026-10-16 由 `_verify_spec_paths` 抓出，当时已构建好的
exe 因此整份不合格、必须重建）。

手工清单的本质毛病是**存在第二份真源**（"磁盘上的 .py" 与 "spec 里的字符串"），
两份必然漂移。故改为从源码树自动派生：

    真源 = 磁盘上的 .py 文件  →  新增模块自动登记、删除模块自动移除。

这样"漏登记"这类事故在**结构上就不可能发生**，而不只是靠守卫去抓。

边界
----
* 只派生**仓库内**的项目模块。第三方包（flask / webview / openpyxl …）不在源码树里，
  无法派生，仍需在 spec 内显式列出 —— spec 里那一份叫 `_EXTERNAL_HIDDEN`。
* 只扫**包目录内部**，不扫它的上级：``src/app.py``（Tkinter 入口）与
  ``web/backend/run.py`` 不是包内模块，且 ``src/app.py`` 与 ``web/backend/app``
  **同名**，扫上级会引入歧义。

被三方使用（都 import 本模块，不复制逻辑）：
    packaging/监测报表平台_WebView.spec      —— 构建期求值
    packaging/监测数据自动添加工具.spec      —— 构建期求值（不含 app 包）
    tools/_verify_spec_paths.py             —— 静态校验（并入 declared）
    tools/_verify_spec_hiddenimports.py     —— 守卫（派生结果须覆盖源码树）
"""
from __future__ import annotations

import os

# 包名 → 相对仓库根的包目录。（顺序即输出顺序的前缀分组，不影响集合语义）
_PROJECT_PACKAGES = (
    ("monitor_tool", os.path.join("src", "monitor_tool")),
    ("app", os.path.join("web", "backend", "app")),
)

_SKIP_DIRS = ("__pycache__", ".venv", "node_modules", ".mypy_cache", ".ruff_cache", ".git")


def pkg_modules(pkg_dir: str, prefix: str) -> set[str]:
    """枚举**包目录**下的模块名（跳过缓存目录）。

    * ``<pkg>/__init__.py``      → ``prefix``            （包自身）
    * ``<pkg>/core/__init__.py`` → ``prefix.core``       （子包自身）
    * ``<pkg>/core/run_core.py`` → ``prefix.core.run_core``

    ⚠ **包自身也算一个模块**：原手工清单里就显式列了 ``monitor_tool`` 与 ``app``
    （spec 旧注释：「父包亦显式声明」）。派生若漏掉它们，打包产物内容就变了 ——
    故这里必须与旧清单口径一致，不能"顺手精简"。
    """
    out: set[str] = set()
    if not os.path.isdir(pkg_dir):
        return out
    for dp, dn, fs in os.walk(pkg_dir):
        dn[:] = [d for d in dn if d not in _SKIP_DIRS]
        for f in fs:
            if not f.endswith(".py"):
                continue
            rel = os.path.relpath(os.path.join(dp, f), pkg_dir).replace(os.sep, "/")
            parts = rel[:-3].split("/")
            if parts[-1] == "__init__":
                parts = parts[:-1]      # 包自身：core/__init__.py → prefix.core
            out.add(".".join([prefix] + parts))   # parts 为空 → 包根自身（prefix）
    return out


def derive_project_modules(root: str, include_app: bool = True) -> list[str]:
    """从源码树派生项目模块清单（sorted，便于 diff 稳定）。

    :param root: 仓库根（spec 里的 ``ROOT``）
    :param include_app: 是否含 Web 后端 ``app`` 包。
        交付 spec（入口 ``web/desktop_shell.py``）含；
        兜底 spec（入口 ``src/app.py``，Tkinter）不含 —— 它没有 Web 后端，
        把 app 包塞进去只会让 PyInstaller 去找一个用不到的包。
    """
    out: set[str] = set()
    for prefix, rel in _PROJECT_PACKAGES:
        if prefix == "app" and not include_app:
            continue
        out |= pkg_modules(os.path.join(root, rel), prefix)
    return sorted(out)


if __name__ == "__main__":
    import sys

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    which = "all" if "--no-app" not in sys.argv else "monitor_tool only"
    mods = derive_project_modules(root, include_app="--no-app" not in sys.argv)
    print("# %s: %d modules" % (which, len(mods)))
    for m in mods:
        print(m)
