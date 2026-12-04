# -*- coding: utf-8 -*-
"""zip 读写的**统一入口**（含解压前大小闸）—— A-16① 的结构拆分。

为什么单独一个模块
------------------
`module_autofill` 是受管大模块（行数预算只许降）：把「把整包读成 dict / 写回」这段
连同**压缩炸弹闸门**下沉到这里，既让闸门只有一个实现，也让受管模块腾出行数。
行为与原来逐字一致，唯一新增是两道大小闸（见 :func:`read_entries`）。

口径（§179 取证）
----------------
* 正规模板里最大的部件（`xl/JDEData.bin`、各 worksheet XML）都在几 MB 量级；
* 一支 100KB 的压缩体可以放大到 57MB+（实测 574×）⇒ **解压前**就要按声明大小拒。
"""
from __future__ import annotations

import os
import zipfile

#: 单个部件**解压后**的上限（A-16① · 防压缩炸弹）。
MAX_ENTRY_UNCOMPRESSED = 64 * 1024 * 1024

#: 整包**解压后**合计上限（防"每件都不大、件数上千"的另一种放大）。
MAX_TOTAL_UNCOMPRESSED = 512 * 1024 * 1024


class ZipEntryTooLarge(ValueError):
    """某个 zip 部件解压后超过上限（疑似压缩炸弹）⇒ 拒绝读取，**原件不动**。

    为什么抛异常而不是"截断/跳过"：调用方会 `os.replace` 写回原文件 ⇒
    读到半份数据再写回 = 把用户模板写坏。宁可整趟拒做（调用方的
    "补全异常（不影响本次运行）"通道会如实留痕）。
    """


def read_entries(path: str) -> tuple[list[zipfile.ZipInfo], dict[str, bytes]]:
    """把整包读成 ``(infos, blobs)``；**解压前先按声明大小设闸**（A-16①）。

    ⚠ 两道闸都要：① 读之前看中央目录的 ``file_size``（压缩炸弹在这一步就拒掉，
    **一个字节都不解压**）；② 读之后复核实际长度（中央目录说谎/损坏时兜底）。
    """
    with zipfile.ZipFile(path) as zf:
        infos = zf.infolist()
        total = 0
        for i in infos:
            size = int(getattr(i, "file_size", 0) or 0)
            if size > MAX_ENTRY_UNCOMPRESSED:
                raise ZipEntryTooLarge(
                    "部件 %s 解压后 %d 字节 > 单件上限 %d（疑似压缩炸弹）"
                    % (i.filename, size, MAX_ENTRY_UNCOMPRESSED))
            total += size
            if total > MAX_TOTAL_UNCOMPRESSED:
                raise ZipEntryTooLarge(
                    "整包解压后合计超过 %d 字节（累计到 %s 时越界）"
                    % (MAX_TOTAL_UNCOMPRESSED, i.filename))
        blobs: dict[str, bytes] = {}
        for i in infos:
            data = zf.read(i.filename)
            if len(data) > MAX_ENTRY_UNCOMPRESSED:
                raise ZipEntryTooLarge(
                    "部件 %s 实际解压 %d 字节 > 单件上限 %d（中央目录声明与实际不符）"
                    % (i.filename, len(data), MAX_ENTRY_UNCOMPRESSED))
            blobs[i.filename] = data
    return infos, blobs


def write_entries(path: str, infos: list[zipfile.ZipInfo],
                  blobs: dict[str, bytes]) -> None:
    """原子写回（先写临时文件再 ``os.replace`` ⇒ 失败不破原件）。

    ⚠ **新增条目也要写出去**：``infos`` 是读时的列表，新加的部件不在其中
    （2026-10-22 踩过：补全后部件数不变 ⇒ 新表根本没落盘）。
    """
    tmp = path + ".autofill.tmp"
    written = set()
    with zipfile.ZipFile(tmp, "w") as zout:
        for i in infos:
            zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
            zi.compress_type = i.compress_type
            zi.external_attr = i.external_attr
            zi.internal_attr = i.internal_attr
            zi.create_system = i.create_system
            zout.writestr(zi, blobs[i.filename])
            written.add(i.filename)
        for name, data in blobs.items():
            if name not in written:
                zout.writestr(name, data)
    os.replace(tmp, path)
