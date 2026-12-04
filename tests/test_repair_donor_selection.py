# -*- coding: utf-8 -*-
"""宏供体(donor)选取与「一键修补宏」失败可诊断性回归（2026-09-05 P0）。

背景（多视角审查交叉证实的真实 P0）：
``repair_macro`` 在**注入之前**就把当前（尚无宏的）文件备份进 ``backups/``，
备份命名同样带「自动备份」；而 ``_find_donor`` 原实现只按 mtime 取最新候选，
**从不校验候选是否真的含宏** → 最新者恒为这份刚生成的**无宏副本** →
donor 无 bin → 注入静默失败 → ``_read_bin_js`` 抛 ``KeyError``，
而 ``except`` 只捕 ``FileNotFoundError`` → 异常穿透到 GUI，用户看到英文原始报错。

假绿根因：唯一的既有测试 ``test_template_macro.py`` 显式传 ``donor=TPL``，
**绕过了 ``_find_donor`` 的自动选取逻辑** —— 真实 GUI 路径从不传 donor，
于是这条 100% 失败的路径一直全绿。

本测试钉死四件事：
  1. 自动选取**必须跳过无宏的备份**，选中真正含宏的那份（哪怕它更旧）；
  2. 同目录其它 .xlsm 也必须逐个校验含宏后才可作为 donor；
  3. 确实没有可用 donor 时返回 None（而不是返回一个无宏的文件）；
  4. ``repair_macro`` 在无 donor 时**返回带 error 的报告**，绝不抛异常穿透到 GUI。

刻意不传 ``donor=`` —— 只有走真实默认路径，才守得住这个 P0。

2026-10-07 迁 pytest（R1 第八批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 6 条 base 全部保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...`**。
* 原「第一条不过就 `_bad` + return」的串联改成**多条独立 assert** ——
  原来第一条不过就 return，后面几条**永不检查**（恒真失效形态）。拆开是有意加强。
* 第 4 段的「抛异常」分支原为 `_bad` + return，改为显式记录 `raised` 再 assert。
"""
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


def _make_xlsm(path, with_macro, bin_content=None):
    """造一个最小可打开的 .xlsm；with_macro=True 时含 xl/JDEData.bin。

    bin_content 可覆盖 bin 字节——A16 守卫需要一份**合法 JSA 宏** donor
    （``_is_valid_jdedata_bin`` 要求含非空 ``<codetext>``），否则注入在
    donor 校验阶段就失败，走不到目标包读取（那就不是 A16 的复现路径）。
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?>'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="xml" ContentType="application/xml"/></Types>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0" encoding="UTF-8"?><workbook/>')
        if with_macro:
            z.writestr("xl/JDEData.bin",
                       bin_content or b"function MF_DetectSheet(){return 1;}\n")


# 合法 JSA 宏最小形态（通过 _is_valid_jdedata_bin：含非空 <codetext>）
_VALID_JSA_BIN = (b'<?xml version="1.0" encoding="UTF-8"?>'
                  b'<document><codemodule name="Module1">'
                  b'<codetext>function MF_DetectSheet(){return 1;}</codetext>'
                  b'</codemodule></document>')


def test_donor_skips_macro_less_backup():
    """最新备份无宏、较旧备份有宏 → 必须选有宏的那份（本 P0 的核心断言）。

    PASS 文案（迁移前 `_ok` 记录）：自动 donor 选取跳过无宏备份，选中真正含宏者（P0 核心）
    """
    from monitor_tool.core.template_patch import _find_donor

    tmp = tempfile.mkdtemp(prefix="donor_case1_")
    try:
        target = os.path.join(tmp, "汇总表.xlsm")
        _make_xlsm(target, with_macro=False)

        bak_dir = os.path.join(tmp, "backups")
        old_with_macro = os.path.join(bak_dir, "汇总表.自动备份_20260101-000000-000001.xlsm")
        fresh_no_macro = os.path.join(bak_dir, "汇总表.自动备份_20260905-120000-000002.xlsm")
        _make_xlsm(old_with_macro, with_macro=True)
        _make_xlsm(fresh_no_macro, with_macro=False)
        # 确保"无宏副本"的 mtime 确实更新（正是 repair_macro 注入前的现场）
        os.utime(old_with_macro, (1000000, 1000000))
        os.utime(fresh_no_macro, (2000000, 2000000))

        got = _find_donor(target)     # 刻意不传 donor=，走真实默认路径
        assert got is not None, "自动 donor 选取跳过无宏备份"      # 未找到本应命中的含宏备份
        assert os.path.basename(got) == os.path.basename(old_with_macro), \
            "自动 donor 选取跳过无宏备份"                            # 局部 got 带实际选中项
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_donor_fallback_requires_macro():
    """回退到同目录其它 .xlsm 时，同样必须逐个校验含宏。

    PASS 文案（迁移前 `_ok` 记录）：同目录回退 donor 逐个校验含宏后才选用
    """
    from monitor_tool.core.template_patch import _find_donor

    tmp = tempfile.mkdtemp(prefix="donor_case2_")
    try:
        target = os.path.join(tmp, "汇总表.xlsm")
        _make_xlsm(target, with_macro=False)
        # 同目录两份：排在前面的无宏、排在后面的有宏
        _make_xlsm(os.path.join(tmp, "aaa_无宏.xlsm"), with_macro=False)
        good = os.path.join(tmp, "zzz_带宏.xlsm")
        _make_xlsm(good, with_macro=True)

        got = _find_donor(target)
        picked = os.path.basename(got) if got else None
        assert got is not None and picked == "zzz_带宏.xlsm", "同目录回退 donor 需含宏"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_donor_none_when_no_macro_anywhere():
    """任何候选都不含宏 → 返回 None（绝不返回一个无宏文件充数）。

    PASS 文案（迁移前 `_ok` 记录）：无可用 donor 时返回 None（不拿无宏文件充数）
    """
    from monitor_tool.core.template_patch import _find_donor

    tmp = tempfile.mkdtemp(prefix="donor_case3_")
    try:
        target = os.path.join(tmp, "汇总表.xlsm")
        _make_xlsm(target, with_macro=False)
        _make_xlsm(os.path.join(tmp, "backups", "汇总表.自动备份_20260905-120000.xlsm"),
                   with_macro=False)
        _make_xlsm(os.path.join(tmp, "其它.xlsm"), with_macro=False)

        got = _find_donor(target)
        assert got is None, "无可用 donor 时返回 None"          # 局部 got 带实际返回
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_repair_macro_no_donor_returns_error_not_raise():
    """无 donor 时 repair_macro 必须返回带 error 的报告，绝不抛异常穿透到 GUI。

    原实现会让 KeyError 穿透（except 只捕 FileNotFoundError），
    GUI 层于是弹出英文原始异常，用户完全无从下手。

    PASS 文案（迁移前 `_ok` 记录）：无 donor 时返回带 error 的报告并给出可读原因
    """
    from monitor_tool.core.template_patch import repair_macro

    tmp = tempfile.mkdtemp(prefix="donor_case4_")
    try:
        target = os.path.join(tmp, "汇总表.xlsm")
        _make_xlsm(target, with_macro=False)
        rep, raised = None, None
        try:
            rep = repair_macro(target)      # 不传 donor=
        except Exception as e:  # noqa: BLE001
            raised = e
        assert raised is None, "无 donor 时不抛异常"           # 局部 raised 带异常
        assert isinstance(rep, dict), "repair_macro 返回报告字典"   # 局部 rep 带类型
        assert rep.get("error"), "无 donor 时报告含 error"     # 缺少可读的失败原因
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 【A16/C32/D19 同族 · P2】损坏包必须归一为中文 RuntimeError，且不留孤儿临时文件
#
# 缺陷形态（全功能回归实测复现，三种损坏场景）：
#   · 头部 200 字节清零（central directory 可读、局部头损坏）：
#     verify 能读出 bin → 走「有 bin 仅打补丁」分支 → safe_rewrite_zip 透读
#     成员时炸出**裸** zipfile.BadZipFile("Bad magic number for file header")，
#     并在目录留下 991 字节孤儿 <file>.__macrofix__；
#   · 文本改名 .xlsm / 尾部截断（central directory 损坏）：
#     verify 读不出 bin → 走注入分支 → inject_macro_from_donor 读目标包时
#     炸出**裸** zipfile.BadZipFile("File is not a zip file")。
# 裸异常穿透到调用方：GUI 弹英文原始报错，Web repair-macro 表现为 500 +
# 英文原文（D19，上游同一根因的 API 表现）。
#
# 本组守卫钉死：坏包 → 中文 RuntimeError（不是裸 BadZipFile/PermissionError）、
# 原文件 sha256 不变、目录无 .__macrofix__ 孤儿。目录里刻意放一份**含宏的
# 正常 .xlsm** 作 donor —— 否则 text/trunc 场景会提前止步于「找不到 donor」
# 的报告分支，根本走不到真正炸裸异常的写入路径（那是另一条已覆盖的路径）。
# --------------------------------------------------------------------------- #
def _sha256(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


# 仓库基准模板（已打补丁、rels 完好）——坏包场景的复制源
TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")


def _unpatched_copy(dst):
    """复制 TPL 到 dst，并剥掉 bin 里 BATCH-STRUCTURE 的标记
    （is_patched=False，其余部件原样）。

    为什么剥**单个标记**：A16 的 header 场景必须走到「有 bin 仅打补丁」
    写分支，包得处于未打补丁态（已打补丁的包 verify ok=True 会早退、
    根本不写，损坏的局部头碰都没被碰到）。不能剥全部 marker——
    _dcF/_bdF 等标记本身就是注入代码的锚点，全剥会让 patch_macro_incr
    半途而废（test_template_macro.py A08 夹具注释有实测记录）；本守卫只
    需要 is_patched=False 让写分支可达，不需要重打成功。

    剥的是**裸标记串**（清单 MACRO_PATCH_MARKERS 的口径）：仓库模板现存
    的是 P1-4 之前的旧行注释形态 `// [BATCH-STRUCTURE-V1]`，而常量
    BATCH_STRUCTURE_VER 已改为块注释——按裸串剥对两种形态都生效
    （行注释残留 `// `、块注释残留 `/*  */`，均无害）。
    """
    from monitor_tool.core.common import MACRO_PATCH_MARKERS
    from tools import template_macro as _tm

    struct_tok = "[BATCH-STRUCTURE-V1]"
    assert struct_tok in {tok for tok, _ in MACRO_PATCH_MARKERS}, \
        "A16 夹具：BATCH-STRUCTURE 标记未登记进 MACRO_PATCH_MARKERS（口径已变？）"

    with zipfile.ZipFile(TPL) as zin, \
            zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == _tm.BIN:
                js = _tm.decode_bin(data)
                assert struct_tok in js, \
                    "A16 夹具：模板 bin 应含 BATCH-STRUCTURE 标记（结构已变？）"
                data = _tm.encode_bin(js.replace(struct_tok, ""))
            zout.writestr(it, data)
    v = _tm.verify_macro(dst)
    assert v.get("has_bin") is True and v.get("patched") is False, \
        "A16 夹具：副本必须「有 bin 且未打补丁」（走仅打补丁写分支）"
    return dst


def _corrupt_variant(kind, path):
    """按 kind 造损坏副本（返回 path）。kind ∈ header/text/trunc。"""
    import shutil

    if kind == "text":
        with Path(path).open("w", encoding="utf-8") as f:
            f.write("这不是一个 zip 文件，只是一段中文文本。" * 20)
        return path
    if kind == "header":
        # 未打补丁副本 + 毁首个局部头（central directory 仍可读，
        # 直到写路径透读成员才炸——正是绕过步骤 1 护栏的形态）
        _unpatched_copy(path)
        with open(path, "r+b") as f:
            f.seek(0)
            f.write(b"\x00" * 200)
        return path
    shutil.copy2(TPL, path)
    data = Path(path).open("rb").read()
    with Path(path).open("wb") as f:
        f.write(data[: len(data) // 2])  # 毁 central directory
    return path


@pytest.mark.parametrize("kind", ["header", "text", "trunc"])
def test_repair_macro_corrupt_package_raises_chinese_runtime_error(kind):
    """坏包走 repair_macro：中文 RuntimeError + 原文件不变 + 无孤儿 tmp。

    判别力自检：把 safe_rewrite_zip / repair_macro 的归一化 except 子句临时
    删掉，本组三例立即判红（裸 zipfile.BadZipFile 穿透，header 例还留下
    .__macrofix__ 孤儿）——修复前实测正是如此；复原后复绿。
    """
    import zipfile as _zipfile

    from monitor_tool.core.template_patch import repair_macro

    if not os.path.exists(TPL):
        pytest.skip("样本不存在：%s（未验证，非通过）" % TPL)
    tmp = tempfile.mkdtemp(prefix="corrupt_%s_" % kind)
    try:
        target = os.path.join(tmp, "汇总表.xlsm")
        _corrupt_variant(kind, target)
        # 同目录放一份含宏正常模板作 donor：保证 text/trunc 场景能走到注入分支
        # （bin 必须是合法 JSA 宏，否则注入在 donor 校验阶段就失败，
        #  走不到目标包读取——那就不是 A16 的复现路径）
        _make_xlsm(os.path.join(tmp, "donor_带宏.xlsm"), with_macro=True,
                   bin_content=_VALID_JSA_BIN)
        before = _sha256(target)

        raised = None
        try:
            repair_macro(target)      # 不传 donor=：走真实默认路径
        except Exception as e:  # noqa: BLE001
            raised = e

        # ① 必须是中文 RuntimeError，绝不是裸 BadZipFile / PermissionError
        assert raised is not None, "[%s] 坏包必须抛错（不得静默返回）" % kind
        assert isinstance(raised, RuntimeError), (
            "[%s] 必须归一为 RuntimeError，实际 %s: %s"
            % (kind, type(raised).__module__ + "." + type(raised).__name__, raised))
        assert not isinstance(raised, _zipfile.BadZipFile), (
            "[%s] 不得透出裸 zipfile.BadZipFile（GUI/Web 会显示英文原文）" % kind)
        msg = str(raised)
        assert ("损坏" in msg) or ("占用" in msg), (
            "[%s] 异常文案必须中文可读（损坏/占用），实际：%r" % (kind, msg))
        # ② 原始文件一个字节都不能被动过（含 backups/ 里的修复前备份）
        assert _sha256(target) == before, "[%s] 原文件 sha256 必须不变" % kind
        # ③ 目录（含 backups/）不得留下 .__macrofix__ 孤儿临时文件
        orphans = []
        for root, _dirs, files in os.walk(tmp):
            orphans += [os.path.join(root, f) for f in files
                        if f.endswith(".__macrofix__")]
        assert not orphans, "[%s] 失败路径必须回收临时文件，孤儿：%s" % (kind, orphans)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))