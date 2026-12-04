# -*- coding: utf-8 -*-
"""**用户可见的错误文案**（单一权威源）。

【2026-10-22 下沉到 core】原先这段在 ADR-7 冻结层（``app_helpers.py``）里，两个理由促使它搬走：

1. **它不该被冻结**：这段是**用户直接看到的话**（"该关掉哪个程序""该清哪个盘"），
   放在冻结层里 ⇒ 改它一次就要"上调冻结层行数预算"（要过 ADR-7 边界评审）
   ⇒ 等于把"改文案"和"解冻兜底层"绑在一起 —— **不必要的耦合**。
   搬到 core 后，冻结层只留一个**转发**，行数反而**下降**（预算可以调小）。
2. **它不该被 tkinter 绑架**：下沉后**不依赖 tkinter** ⇒ 可被纯 CPU 用例直接覆盖。
   此前它藏在冻结层里、真实覆盖率只有 52%，其中一段**用户可见的缺陷**潜伏了很久：
   ``"errno 2" in msg`` 会**同时命中** ``"errno 28"``（ENOSPC 磁盘满）
   ⇒ 磁盘满被**误报**成「文件或目录不存在」⇒ 用户被引向完全错误的方向。

⚠ 按 ADR-7 决策②「共享的必须是『口径』而非『界面代码』；单一权威源在 core/」：
本模块是**口径**，``app_helpers`` / ``app_window`` 都只是它的消费者。
"""
from __future__ import annotations

import re


def errno_in(low: str, code: int) -> bool:
    """消息里是否出现该 errno 号（**词边界**匹配）。

    ⚠ **为什么不能用子串**（2026-10-22 补测时查出的真实缺陷）：``"errno 2" in low``
    会**同时命中** ``"errno 28"``（ENOSPC 磁盘满）⇒ 磁盘满的错误被**误报**成
    「文件或目录不存在」⇒ 用户按错误指引去查"文件是不是被移走了"，永远查不出来；
    而「磁盘空间不足」那条分支因此**几乎不可达**。
    ⇒ 改为 ``\\berrno <code>\\b`` 词边界匹配：``errno 2`` 不再命中 ``errno 28``。
    """
    return re.search(r"\berrno\s+%d\b" % code, low) is not None


def friendly_error(e: BaseException) -> str:
    """把底层异常翻译成**用户可行动的话**【2026-09-06 P2-5】，原始信息保留在"详情"行。

    背景：恢复/保存/补丁失败此前直接 ``str(e)`` 弹窗——openpyxl/COM 的原始异常
    常是英文+内部细节（如 ``PermissionError: [Errno 13]``），非技术用户无从下手。
    映射只覆盖高频类型；未命中的给通用句式（类型名+原文），**绝不吞信息**。

    :param e: 底层异常
    :returns: 面向用户的中文说明（末尾附"详情：<原始信息>"）
    """
    msg = str(e)
    low = msg.lower()
    if isinstance(e, PermissionError) or "permission denied" in low \
            or "拒绝访问" in msg or "access is denied" in low:
        return ("文件被占用或没有写入权限：请关闭可能打开此文件的程序（WPS/Excel），"
                f"或右键去掉只读属性后重试。\n详情：{msg}")
    if errno_in(low, 2) or "no such file" in low or "找不到指定的文件" in msg \
            or "does not exist" in low:
        return ("文件或目录不存在：请确认文件是否被移动、重命名或删除（路径见详情）。\n"
                f"详情：{msg}")
    if "being used by another" in low or "in use" in low or "正在被另一" in msg \
            or "占用" in msg:
        return ("文件正被其它程序占用：请先关闭占用它的程序（含预览窗格）再重试。\n"
                f"详情：{msg}")
    if errno_in(low, 28) or "no space" in low or "磁盘空间不足" in msg:
        return (f"磁盘空间不足：请清理目标所在盘符的空间后重试。\n详情：{msg}")
    return f"操作失败（{type(e).__name__}）：{msg}\n更多线索请查看运行日志。"
