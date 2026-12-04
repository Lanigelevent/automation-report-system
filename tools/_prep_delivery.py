# -*- coding: utf-8 -*-
"""交付前清洁：把 dist/ 恢复到「全新用户拿到手」的状态（可复用，发版必跑）。

清洁项（均不触碰 exe 本体）：
  1. config/settings.json —— 删除（含上次使用路径/窗口几何，属本机隐私；
     全新用户无此文件，exe 关闭时会自动重建，UAT 场景 A 已验证该路径）；
  2. logs/ —— 清空运行日志（含脱敏前的本机路径信息，不应随包分发）；
  3. *.uat_bak / *.tmp / __pycache__ —— 测试遗留物清除。

运行： py -3 tools/_prep_delivery.py
退出码：0 = 清洁完成。
"""
# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import os
import sys
import shutil

_HERE = os.path.dirname(os.path.abspath(__file__))
_DIST = os.path.join(os.path.dirname(_HERE), "dist")
_CFG = os.path.join(_DIST, "config", "settings.json")
_LOGS = os.path.join(_DIST, "logs")

removed = []


def _rm(path):
    if os.path.isfile(path):
        os.remove(path)
        removed.append(os.path.relpath(path, _DIST))
    elif os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
        removed.append(os.path.relpath(path, _DIST) + os.sep)


def main():
    if not os.path.exists(os.path.join(_DIST, "监测数据自动添加工具.exe")):
        print("!! dist 中未找到 exe，中止（防误删其它目录）")
        return 1
    _rm(_CFG)                                   # ① 本机偏好（含路径隐私）
    if os.path.isdir(_LOGS):                    # ② 运行日志
        for f in os.listdir(_LOGS):
            _rm(os.path.join(_LOGS, f))
    for root, dirs, files in os.walk(_DIST):    # ③ 测试遗留物
        for f in files:
            if f.endswith((".uat_bak", ".tmp")):
                _rm(os.path.join(root, f))
        for d in list(dirs):
            if d == "__pycache__":
                _rm(os.path.join(root, d))
                dirs.remove(d)
    print("已清除 %d 项：%s" % (len(removed), "、".join(removed) if removed else "（本就干净）"))
    print("交付目录就绪：dist/监测数据自动添加工具.exe 为全新用户状态。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
