# -*- coding: utf-8 -*-
"""变异测试安全助手：把『故意改坏源码 → 跑全套 → 看变红 → 还原』工序默认做成失败安全。

背景（2026-09-01 验收轮教训）：一次变异脚本用 ``assert`` 断言锚点，但锚点没匹配上，
``assert`` 抛错后替换根本没发生，后面跑出的却全是 PASS——差点当成"验证通过"写进报告。
根因是"变异是否真的注入"没有任何确认。本助手固化两条铁律：

  1) 注入前断言锚点**唯一命中** (``count(old) == expected``)，否则抛 ``RuntimeError``，
     调用方因此在"变异未注入"的状态下令无法继续跑测试（脚本会中断，而非静默出假绿）。
  2) 注入后写入 ``MUTATION-TEST`` 标记、还原后断言**零残留**，配合 ``run_all_tests.py``
     的前置扫描，杜绝"带着残留变异跑全套"这类最危险的假绿。

`run_all_tests.py` 在跑任何套件之前会调用 :func:`precheck_no_residue`；一旦在
被扫描目录里发现残留标记，直接拒绝执行（退出码 2），宁可吵闹也不假绿。
"""
import io
import os

MARKER = "MUTATION-TEST"

# 这些 harness 文件自身合法引用 MARKER（定义/文档），扫描时跳过，
# 避免把"助手自己提到 MUTATION"误判成"生产代码残留变异"。
# 【2026-10-06 增补】_verify_guard_discrimination.py 是判别力普查工具，其文档字符串
# 必须写明 MARKER 才能讲清安全机制；它同样只引用标记、不注入标记，故一并跳过。
# 【2026-10-08 增补】_verify_template_guard_discrimination.py 是同族的模板副本变异
# 判别力工具，docstring 同样必须写明 MARKER（且它的标记写在 tmpdir 副本的旁证文件上，
# 收尾随 tmpdir 回收），同样只引用、不注入。
_SKIP_FILES = {"_mutation.py", "run_all_tests.py", "_verify_guard_discrimination.py",
               "_verify_template_guard_discrimination.py"}


def inject_mutation(path, old, new=None, expected=1):
    """在原文件里把 ``old`` 替换为 ``new``（``new`` 末尾自动补 MARKER 注释），断言锚点唯一命中。

    参数
    ----
    path : str
        目标源码路径（生产模块，如 ``monitor_tool/core/run_core.py``）。
    old : str
        要改坏的原文片段；必须**唯一出现** ``expected`` 次，否则拒绝注入。
    new : str | None
        替换后的片段；为 ``None`` 时退化为 ``old + "  # MUTATION-TEST"``
        （适合"注释掉某行/改成恒等"类变异）。
    expected : int
        期望 ``old`` 出现次数，默认 1。多出现说明锚点不够具体，必须收紧。

    返回
    ----
    bytes
        原文件**原始字节**，供 :func:`restore_mutation` 逐字节还原。
        任何断言失败都抛 ``RuntimeError``，调用方不应捕获后继续。

    注意（2026-10-14 修订 · 换行保真）
    ----
    旧实现用 ``io.open(path, encoding="utf-8").read()`` 读、**文本模式**写
    （``newline="\\n"``）：读取时通用换行把 CRLF 翻成 LF，而返回值是翻过之后的
    ``src.encode()`` ⇒ 还原时写回的是 **LF 版**。内容一字不差、换行却被改写，
    于是跑完判别力自检后 `git status` 会冒出一批"已修改"的 src 文件，并告警
    "LF will be replaced by CRLF"——**还原是假的，只是看不出来**。

    现改为：保存**原始字节**，比对/替换时临时归一为 LF，写回时按该文件原本的
    换行风格还原（原本 CRLF 则转回 CRLF）。
    """
    if new is None:
        new = old + "  # %s" % MARKER
    raw = io.open(path, "rb").read()
    src = raw.decode("utf-8")
    _crlf = "\r\n" in src
    work = src.replace("\r\n", "\n")
    n = work.count(old)
    if n != expected:
        raise RuntimeError(
            "变异锚点出现 %d 次（期望 %d），拒绝注入：%r" % (n, expected, old[:48]))
    if MARKER in work:
        raise RuntimeError("源文件已含 %s 残留，请先还原再注入" % MARKER)
    new_src = work.replace(old, new, expected)
    assert new_src.count(MARKER) >= 1, "标记未写入，注入逻辑异常"
    out = new_src.replace("\n", "\r\n") if _crlf else new_src
    io.open(path, "wb").write(out.encode("utf-8"))
    print("[变异] 已注入 %s（锚点唯一命中 %d 处，已落 %s 标记）" % (path, expected, MARKER))
    return raw


def restore_mutation(path, original_bytes):
    """用 ``original_bytes`` 还原原文件，并断言零 ``MUTATION-TEST`` 残留。

    还原后会在 ``path`` 所在目录树扫描残留；若仍发现标记（例如还原写错文件），
    抛 ``RuntimeError`` 提醒，避免"以为还原了其实没还原"的假安全。
    """
    io.open(path, "wb").write(original_bytes)
    leftover = _scan_residue(os.path.dirname(path))
    if leftover:
        raise RuntimeError("还原后仍有 %s 残留：%s" % (MARKER, leftover))
    print("[变异] 已还原 %s（零残留）" % path)


def _scan_residue(root):
    """扫描 ``root`` 下所有 ``.py``，返回含 ``MARKER`` 的文件路径列表（跳过 harness 自身）。"""
    hits = []
    for dirpath, _, fnames in os.walk(root):
        for fn in sorted(fnames):
            if not fn.endswith(".py") or fn in _SKIP_FILES:
                continue
            fp = os.path.join(dirpath, fn)
            try:
                if MARKER in io.open(fp, encoding="utf-8", errors="replace").read():
                    hits.append(fp)
            except OSError:
                pass
    return hits


def precheck_no_residue(roots):
    """供 ``run_all_tests.py`` 前置调用：任一 root 含残留即返回文件列表，空列表=干净。"""
    hits = []
    for r in roots:
        if not os.path.isdir(r):
            continue
        hits.extend(_scan_residue(r))
    return hits
