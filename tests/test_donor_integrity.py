# -*- coding: utf-8 -*-
"""宏供应链信任加固守卫（多视角审查①🟠）。

钉死三件事：
  1) 合法 JSA 宏（含 <codetext> 且非空）的 donor 可正常注入，且报告记录 bin_sha256；
  2) 损坏 / 错投（无 <codetext>）的 donor bin 被**拒绝注入**，绝不被逐字节污染目标；
  3) 配置了 TRUSTED_DONOR_MACRO_HASHES 白名单时：命中才注入，未命中即拒绝。

不含 GUI 依赖；直接用 core 模块。tkinter 缺失时优雅 SKIP（与 test_gui_logic 等一致）。

2026-10-07 迁 pytest（R1 第七批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 4 条 base 全部保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...`**。
* 原「第一条不过就 `_bad` + return」的串联改成**多条独立 assert** ——
  原来第一条不过就 return，后面几条**永不检查**（恒真失效形态）。拆开是有意加强。
* tkinter 探测从 `sys.exit(0)`（在 pytest **收集期**会以 exit 0 结束整个进程，
  = 最危险的静默全绿）改为 `pytest.importorskip`。
"""
import hashlib
import os
import shutil
import sys
import tempfile
import zipfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

pytest.importorskip("tkinter", reason="需要 tkinter 的运行环境")
tp = pytest.importorskip("monitor_tool.core.template_patch",
                         reason="需要 core.template_patch")

# 合法 WPS 原生 JDEData.bin（含 <codetext> + 非空 JS）
_BIN_VALID = ('<?xml version="1.0" encoding="UTF-8" ?>\n'
              '<document version="2.0"><name>Project</name>'
              '<codemodule name="Module1" id="1"><codetext>'
              'function MF_DetectSheet(){return 1;}\n'
              '</codetext></codemodule><functionsdata /></document>').encode("utf-8")

# 损坏 / 错投：随机字节，无 <codetext>
_BIN_CORRUPT = b"\x00\x01\x02not-a-macro\xfe\xff"


def _make_min_xlsm(path, bin_bytes=None):
    """造最小 .xlsm；bin_bytes 非 None 时写入 xl/JDEData.bin。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="x">'
                   '<Default Extension="xml" ContentType="application/xml"/></Types>')
        z.writestr("xl/workbook.xml", '<?xml version="1.0"?><workbook/>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0"?><Relationships xmlns="x"></Relationships>')
        if bin_bytes is not None:
            z.writestr("xl/JDEData.bin", bin_bytes)


def _has_bin(path):
    try:
        with zipfile.ZipFile(path) as z:
            return "xl/JDEData.bin" in z.namelist()
    except Exception:
        return False


def test_valid_donor_injected_with_sha():
    """合法宏 donor 注入成功，且报告含 bin_sha256 审计痕迹。

    PASS 文案（迁移前 `_ok` 记录）：合法 donor 注入成功且记录 bin_sha256
    """
    tmp = tempfile.mkdtemp(prefix="donor_integ_ok_")
    try:
        target = os.path.join(tmp, "汇总表.xlsm")
        donor = os.path.join(tmp, "donor.xlsm")
        _make_min_xlsm(target, bin_bytes=None)       # 目标缺宏
        _make_min_xlsm(donor, bin_bytes=_BIN_VALID)  # donor 带合法宏
        rep = tp.inject_macro_from_donor(target, donor)
        assert rep.get("bin") == "injected", "合法 donor 注入"          # 局部 rep 带 report
        assert rep.get("bin_sha256"), "合法 donor 注入"                # 审计缺失
        assert _has_bin(target), "合法 donor 注入"                     # 目标未写入 bin
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_corrupt_donor_rejected():
    """损坏 / 错投 donor bin 必须被拒绝，不得污染目标。

    PASS 文案（迁移前 `_ok` 记录）：损坏 donor 拒绝注入且不污染目标
    """
    tmp = tempfile.mkdtemp(prefix="donor_integ_bad_")
    try:
        target = os.path.join(tmp, "汇总表.xlsm")
        donor = os.path.join(tmp, "donor.xlsm")
        _make_min_xlsm(target, bin_bytes=None)
        _make_min_xlsm(donor, bin_bytes=_BIN_CORRUPT)
        rep = tp.inject_macro_from_donor(target, donor)
        assert str(rep.get("bin", "")).startswith("error:"), "损坏 donor 拒绝"
        assert not _has_bin(target), "损坏 donor 拒绝"                 # 目标被污染
        assert rep.get("bin_sha256"), "损坏 donor 拒绝"                # 拒绝时仍须留审计
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_whitelist_enforced():
    """白名单命中才注入；未命中即拒绝（防不同项目/被篡改宏）。

    PASS 文案（迁移前 `_ok` 记录）：白名单命中才注入、未命中即拒绝
    """
    tmp = tempfile.mkdtemp(prefix="donor_integ_wl_")
    orig = tp.TRUSTED_DONOR_MACRO_HASHES
    try:
        target = os.path.join(tmp, "汇总表.xlsm")
        donor = os.path.join(tmp, "donor.xlsm")
        _make_min_xlsm(target, bin_bytes=None)
        _make_min_xlsm(donor, bin_bytes=_BIN_VALID)
        valid_sha = hashlib.sha256(_BIN_VALID).hexdigest()

        # 命中白名单 → 注入成功
        tp.TRUSTED_DONOR_MACRO_HASHES = (valid_sha,)
        try:
            rep = tp.inject_macro_from_donor(target, donor)
            assert rep.get("bin") == "injected", "白名单命中注入"       # 局部 rep
        finally:
            tp.TRUSTED_DONOR_MACRO_HASHES = orig

        # 未命中白名单 → 拒绝（重造目标再测）
        _make_min_xlsm(target, bin_bytes=None)
        tp.TRUSTED_DONOR_MACRO_HASHES = ("deadbeef" * 8,)
        try:
            rep = tp.inject_macro_from_donor(target, donor)
            assert str(rep.get("bin", "")).startswith("error:"), "白名单未命中拒绝"
            assert not _has_bin(target), "白名单未命中拒绝"            # 目标被污染
        finally:
            tp.TRUSTED_DONOR_MACRO_HASHES = orig
    finally:
        tp.TRUSTED_DONOR_MACRO_HASHES = orig
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))