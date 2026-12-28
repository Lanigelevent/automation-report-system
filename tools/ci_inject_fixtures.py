#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""CI「注入基准夹具」步骤脚本（A-37 · WP-08：内联脚本下沉 tools/）。

行为与原先 ci.yml 内联 bash 逐条等价：
  · 源目录不存在 ⇒ 打印 ``::error::`` 并以 1 退出（绝不静默跳过）；
  · 复制 ``SRC/.`` → ``DST/``（``dirs_exist_ok=True``，等价 ``cp -r``）；
  · 统计注入文件数并打印；
  · 关键夹具 ``templates/模板.xlsm`` 与 ``fixtures/_测试基准/日报表.xlsm`` 缺任一 ⇒ 1 退出。

用法（CI）：``python tools/ci_inject_fixtures.py "$FIXTURE_DATA" "$GITHUB_WORKSPACE/repo/data"``
"""
from __future__ import annotations

try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 控制台编码兜底，失败不影响主逻辑
    pass

import os
import shutil
import sys


def inject(src: str, dst: str) -> int:
    """把 src 整树注入 dst 并校验关键夹具；返回退出码（0/1）。"""
    if not os.path.isdir(src):
        print("::error::runner 本机缺少基准夹具目录 %s —— 依赖基准模板的 9 个套件将失败。"
              "请从工程目录复制 data/ 到该位置（含 templates/ 与 fixtures/_测试基准/）。" % src)
        return 1
    os.makedirs(dst, exist_ok=True)
    for item in os.listdir(src):
        s = os.path.join(src, item)
        d = os.path.join(dst, item)
        if os.path.isdir(s):
            shutil.copytree(s, d, dirs_exist_ok=True)
        else:
            shutil.copy2(s, d)
    n = sum(len(files) for _root, _dirs, files in os.walk(dst))
    print("已注入基准夹具：%d 个文件" % n)
    for rel, label in (("templates/模板.xlsm", "templates/模板.xlsm"),
                       ("fixtures/_测试基准/日报表.xlsm", "fixtures/_测试基准/日报表.xlsm")):
        if not os.path.isfile(os.path.join(dst, rel)):
            print("::error::缺少 %s" % label)
            return 1
    print("关键夹具校验通过")
    return 0


def main(argv: list[str] | None = None) -> int:
    """命令行入口：接收 src dst 两个位置参数。"""
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print("用法：python tools/ci_inject_fixtures.py <src> <dst>")
        return 2
    return inject(args[0], args[1])


if __name__ == "__main__":
    raise SystemExit(main())
