# -*- coding: utf-8 -*-
"""模板 .xlsm 自动发现（自 ``core/macro_patch.py`` 抽出的纯路径扫描 helper）。"""
from __future__ import annotations

import os


def discover_template(base_dir: str | None = None, prefer: str | None = None,
                      strict: bool = False, *, sys_obj, script_file) -> str | None:
    """在候选目录中查找 .xlsm。

    B3 修复要点：不再依赖写死的绝对路径常量作为首选，而是按优先级在
      EXE/脚本所在目录 → sys.executable 目录（打包场景）→ 传入 base_dir
    中自动扫描。DEFAULT_TEMPLATE 常量仅作为最后一搏的兜底（见 _auto_discover）。
    这样无论开发态（脚本同目录）还是打包态（exe 同目录）都能自动发现模板。

    prefer: 优先匹配的文件名关键字（如“汇总表”/“日报表”）。
    strict: True 时仅匹配 prefer，找不到即返回 None（用于日报表，避免误填汇总表）。"""
    candidates = []
    if base_dir and os.path.isdir(base_dir):
        candidates.append(base_dir)
    if getattr(sys_obj, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys_obj.executable))
        if exe_dir and exe_dir not in candidates:
            candidates.append(exe_dir)
    script_dir = os.path.dirname(os.path.abspath(script_file))
    if script_dir and script_dir not in candidates:
        candidates.append(script_dir)
    for d in candidates:
        try:
            names = [f for f in os.listdir(d)
                     if f.lower().endswith(".xlsm") and not f.startswith("~$")
                     and "宏备份" not in f and "修复" not in f
                     and not f.lower().endswith(".bak")]
        except OSError:
            continue
        if not names:
            continue
        if prefer:
            for f in names:
                if prefer in f:
                    return os.path.join(d, f)
        if strict:
            return None
        for f in names:
            if "模板" in f:
                return os.path.join(d, f)
        # 【2026-09-02 全检 P1-1】不再兜底选中目录下任意 .xlsm（names[0]）：
        # 用户把 exe 拷进"下载/桌面"等目录时，原兜底会把无关工作簿自动填进
        # 模板路径，一键「运行」就会往里追加日期列+预填数据——宁可不填。
        # 本目录无关键字命中时继续扫后续候选目录（可能后面的目录有汇总表），
        # 全部落空则由函数末尾 return None，调用方走"未找到→提示手动浏览"分支
        # （app_window._auto_discover 已实现）。
        continue
    return None
