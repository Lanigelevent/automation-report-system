# -*- coding: utf-8 -*-
"""CI gate-test 自举外置 DTD 参照解析器 lxml-ref（WP-04b）。

调用 ``_bootstrap_external_tools.ensure("lxml-ref")`` 并只认 READY；自举失败、哈希不符或
目录被换过都直接非零退出（阻断），避免 ``tests/test_xml_entity_hardening.py`` 的活性用例
在 CI 上被静默跳过。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _bootstrap_external_tools as boot  # noqa: E402


def main() -> int:
    """自举 lxml-ref 并只认 READY；未就绪返回非零以阻断 CI。"""
    state = boot.ensure("lxml-ref")
    print("  lxml-ref %-14s %s" % (state["state"], state["reason"]))
    if state["state"] != "READY":
        print("::error::lxml-ref 自举失败（外网/哈希）—— 外置 DTD 活性自证不能在 CI 上静默跳过")
        return 1
    print("----- 结果：READY（lxml-ref 自举完成）-----")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
