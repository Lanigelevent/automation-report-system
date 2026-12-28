# -*- coding: utf-8 -*-
"""xlsx（zip）压缩包的**解析前规模闸**（防解压炸弹 / 解析资源耗尽，2026-12-25 审查）。

为什么需要
----------
``openpyxl.load_workbook`` 会把 ``sharedStrings`` 等部件整体载入内存；上传件（≤50 MB）
或台账（≤10 MB）被构造为高压缩比 zip 时，解压后可放大到 GB 级，拖垮/打爆后端进程。
本模块只读 zip 中央目录的声明大小做**前置**判定（不依赖第三方库），在载入前拒绝。

口径
----
* 非 zip（BadZipFile）**原样放过**：交给 openpyxl 给出它自己的格式错误，不掩盖；
* 上限取宽松值：正常模板最大的部件（xl/JDEData.bin、worksheet XML）都在数 MB 量级；
* 压缩比只在声明解压 ≥ 64 KiB 时检查（小部件压缩头开销会让比值虚高）。
"""
from __future__ import annotations

import zipfile
from typing import Any

MAX_ENTRIES = 4096
MAX_ENTRY_BYTES = 128 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_RATIO = 200.0
RATIO_MIN_BYTES = 64 * 1024


class ZipLimitError(ValueError):
    """zip 解压规模超过上限（疑似压缩炸弹）⇒ 拒绝解析，**不落任何数据**。"""


def check_zip_limits(source: Any, *, max_entries: int = MAX_ENTRIES,
                     max_entry_bytes: int = MAX_ENTRY_BYTES,
                     max_total_bytes: int = MAX_TOTAL_BYTES,
                     max_ratio: float = MAX_RATIO) -> None:
    """检查 zip（路径或文件对象）的解压规模；超限抛 :class:`ZipLimitError`。

    非 zip 文件（BadZipFile）直接返回，由调用方的解析器给出原有格式错误。
    """
    try:
        zf = zipfile.ZipFile(source)
    except zipfile.BadZipFile:
        return
    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise ZipLimitError(
                "工作簿 zip 条目数 %d 超过上限 %d（疑似压缩炸弹），已拒绝解析"
                % (len(infos), max_entries))
        total = 0
        for i in infos:
            size = int(getattr(i, "file_size", 0) or 0)
            if size > max_entry_bytes:
                raise ZipLimitError(
                    "工作簿部件 %s 解压后 %d 字节超过单件上限 %d（疑似压缩炸弹），已拒绝解析"
                    % (i.filename, size, max_entry_bytes))
            total += size
            if total > max_total_bytes:
                raise ZipLimitError(
                    "工作簿解压后合计超过上限 %d 字节（累计到 %s 时越界，疑似压缩炸弹），已拒绝解析"
                    % (max_total_bytes, i.filename))
            csize = int(getattr(i, "compress_size", 0) or 0)
            if size >= RATIO_MIN_BYTES and csize > 0 and (size / csize) > max_ratio:
                raise ZipLimitError(
                    "工作簿部件 %s 压缩比 %.0f× 超过上限 %.0f×（疑似压缩炸弹），已拒绝解析"
                    % (i.filename, size / csize, max_ratio))
