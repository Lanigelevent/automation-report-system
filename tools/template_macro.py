# -*- coding: utf-8 -*-
"""模板宏手术统一模块 —— 兼容重导出门面。

实际逻辑（唯一数据源 / SSOT）已迁入 ``monitor_tool.core.template_patch``
（随 exe 打包，GUI 运行时可直接调用，不再依赖 dev_tools）。本文件仅作兼容层：
  · 保留 ``python template_macro.py <模板.xlsm> [donor.xlsm]`` CLI；
  · 保留 ``from tools import template_macro as tm`` / ``import template_macro as tm`` 旧导入；
  · 把 SSOT 的全部公开符号透传出来，行为不变。
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import sys

from monitor_tool.core import template_patch as _tp

# 把 SSOT 模块的全部符号（含私有名，如 _CODETEXT_RE）暴露为本模块属性，
# 保持旧导入方式（含测试直接引用 tm._CODETEXT_RE 等私有名）完全兼容；
# 仅跳过模块级 dunder（__name__/__doc__ 等），避免污染本模块自身元信息。
_this = sys.modules[__name__]
for _n in dir(_tp):
    if _n.startswith("__") and _n.endswith("__"):
        continue
    setattr(_this, _n, getattr(_tp, _n))


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if not argv:
        print("用法: python template_macro.py <模板.xlsm> [donor.xlsm]")
        return 2
    path = argv[0]
    donor = argv[1] if len(argv) > 1 else None
    rep = _tp.repair_macro(path, donor)
    print("=== 模板宏修复报告 ===")
    for k, v in rep.items():
        print("  %s: %s" % (k, v))
    after = rep.get("after") or {}
    if after.get("ok"):
        print("RESULT: OK（宏完整且已打补丁）")
        return 0
    print("RESULT: 仍有问题 ->", after.get("detail"))
    return 1


if __name__ == "__main__":
    sys.exit(main())
