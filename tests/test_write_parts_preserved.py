# -*- coding: utf-8 -*-
"""openpyxl 写回必须保全 drawings / charts / media / externalLinks（P0-A）。

背景（2026-09-02 全检 P0-A）：``_save_xlsm_preserve_macro`` 旧实现直接
``wb.save()``，让 openpyxl **重建整个 OOXML 包**，凡 openpyxl 不认识的部件
（xl/drawings/*、xl/charts/*、xl/media/*、xl/externalLinks/*、透视表、VML）
全部被静默丢弃。实测本项目样本：68 部件 → 36 部件，丢失 32 个。

由于紧接着 run_core 的 ``wb.Save`` 会把这份「已缺部件」的状态二次持久化，
用户数天后才发现图表没了，而备份（当时保留 10 份，现为 30 份/2GB）早已轮转——典型的静默失败。

修复：改为 **zip 原地替换**——以原始包为基础，只回注 openpyxl 的
**数据三件套**（worksheets / sharedStrings / styles），
**保留** 原包的 workbook.xml、[Content_Types].xml 与各 .rels（遗留部件的注册表）。

本套件钉死三条：
  1. 部件集合零缺失（含敏感部件）；
  2. 修改**确实生效**——防止「什么都没写所以才保全」的假绿；
  3. 数据三件套**同批**替换——只换 worksheets 会让 style_id 指向旧
     styles.xml 的越界下标，再次打开即 IndexError（修复过程中实测）。

2026-10-07 迁 pytest（R1 第八批 · 计数型 · 本地 harness）
------------------------------------------------------
原为**本地** `ok()/bad()`（未用 `_harness` 单源）。

* 6 条 base 全部保留为 assert msg；PASS 文案保留在 docstring。
* ⚠ `main()` 里**漏调**了 `test_sheet_ref_ids_intact`（只调了 5 个，函数却定义了 6 个）
  —— 即该用例此前**从未真正执行过**，却因函数名以 `test_` 开头而在 pytest 收集期
  被采集（会造成"它跑过了"的错觉）。迁移时**补进主门禁**并在此留痕。
* 「样本不存在 → `_bad` + return」改为 `pytest.skip`：
  原来记的是 FAIL，但语义其实是"无法验证"；skip 更诚实，且不会把缺样本当回归。
* 各用例的 `if not os.path.exists(...)` 前置检查抽成 fixture，避免 6 处重复。
"""
import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_ROOT, "src"), _ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
import pytest  # noqa: E402

# openpyxl 不认识的部件前缀——正是旧实现会吃掉的东西
SENSITIVE_PREFIX = ("xl/drawings/", "xl/charts/", "xl/media/", "xl/externalLinks/")
# 修复允许回注的数据三件套
DATA_PREFIX = ("xl/worksheets/", "xl/sharedStrings.xml", "xl/styles.xml")

# 富样本（含 charts + media + externalLinks + drawings）
RICH = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "日报表.xlsm")
# 轻量样本（默认模板）
PLAIN = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
# 引用级样本（含 drawing1.xml + vmlDrawing + comments 的 sheet rels）
SHEETREF = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "汇总表.xlsm")


def _names(path):
    with zipfile.ZipFile(path) as z:
        return set(z.namelist())


def _roundtrip(src, probe="P0A_PROBE"):
    """在临时副本上跑一次完整写回，返回 (before, after, applied, error)。"""
    from monitor_tool.core.macro_patch import _save_xlsm_preserve_macro

    tmpdir = tempfile.mkdtemp(prefix="p0a_")
    dst = os.path.join(tmpdir, os.path.basename(src))
    try:
        shutil.copy2(src, dst)
        before = _names(dst)
        wb = openpyxl.load_workbook(dst)
        ws = wb[wb.sheetnames[0]]
        ws["ZZ999"] = probe
        _save_xlsm_preserve_macro(wb, dst)
        after = _names(dst)
        wb2 = openpyxl.load_workbook(dst)
        applied = (wb2[wb2.sheetnames[0]]["ZZ999"].value == probe)
        return before, after, applied, None
    except Exception as e:  # noqa: BLE001
        return set(), set(), False, "%s: %s" % (type(e).__name__, e)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _need(path, base):
    """样本必须存在，否则无法验证（skip 而非 fail）。"""
    if not os.path.exists(path):
        pytest.skip("样本不存在：%s" % path)   # 局部 base 描述该断言身份
    return path


def test_rich_sample_no_part_loss():
    """富样本：部件零缺失**且**修改生效（防「什么都没写才保全」的假绿）。

    PASS 文案（迁移前 `_ok` 记录）：富样本部件零缺失（N 部件，修改生效）
    """
    _need(RICH, "富样本部件保全")
    before, after, applied, err = _roundtrip(RICH)
    assert err is None, "富样本部件保全"          # 局部 err 带写回异常
    lost = sorted(before - after)
    assert not lost, "富样本部件保全"             # 局部 lost 带丢失部件
    assert applied, "富样本部件保全"              # 修改未生效


def test_sensitive_parts_preserved():
    """敏感部件（drawings/charts/media/externalLinks）逐一比对。

    PASS 文案（迁移前 `_ok` 记录）：敏感部件 N 个全部保全（含 externalLinks 跨簿引用）
    """
    _need(RICH, "敏感部件保全")
    before, after, _applied, err = _roundtrip(RICH)
    assert err is None, "敏感部件保全"
    s_before = {n for n in before if n.startswith(SENSITIVE_PREFIX)}
    s_after = {n for n in after if n.startswith(SENSITIVE_PREFIX)}
    assert s_before, "敏感部件保全"                # 样本本身不含敏感部件 → 无法验证
    lost = sorted(s_before - s_after)
    assert not lost, "敏感部件保全"               # 局部 lost 带丢失项


def test_plain_still_writable():
    """轻量样本（默认模板）：同样零缺失，且修改生效。

    PASS 文案（迁移前 `_ok` 记录）：默认模板写回正常（N 部件，修改生效）
    """
    _need(PLAIN, "默认模板可写")
    before, after, applied, err = _roundtrip(PLAIN)
    assert err is None, "默认模板可写"
    lost = sorted(before - after)
    assert not lost, "默认模板可写"               # 局部 lost 带丢失部件
    assert applied, "默认模板可写"                # 修改未生效


def test_registry_parts_not_overwritten():
    """注册表类部件必须保留原包版本（否则遗留部件失去登记关系）。

    PASS 文案（迁移前 `_ok` 记录）：
        Content_Types 与 workbook.xml 保持原包版本（遗留部件登记完好）
    """
    _need(RICH, "注册表保留原包版本")
    from monitor_tool.core.macro_patch import _save_xlsm_preserve_macro

    tmpdir = tempfile.mkdtemp(prefix="p0a_")
    dst = os.path.join(tmpdir, "日报表.xlsm")
    try:
        shutil.copy2(RICH, dst)
        with zipfile.ZipFile(dst) as z:
            orig_ct = z.read("[Content_Types].xml")
            orig_wb = z.read("xl/workbook.xml")
        wb = openpyxl.load_workbook(dst)
        wb[wb.sheetnames[0]]["ZZ999"] = "X"
        _save_xlsm_preserve_macro(wb, dst)
        with zipfile.ZipFile(dst) as z:
            new_ct = z.read("[Content_Types].xml")
            new_wb = z.read("xl/workbook.xml")
        assert new_ct == orig_ct, "注册表保留原包版本"   # 遗留部件将失去 Override
        assert new_wb == orig_wb, "注册表保留原包版本"   # externalReferences 可能丢失
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_data_triad_replaced_together():
    """数据三件套必须同批替换：只换 worksheets 会导致 style_id 越界（IndexError）。

    PASS 文案（迁移前 `_ok` 记录）：数据三件套自洽（二次打开无 IndexError）
    """
    _need(RICH, "数据三件套同批替换")
    _before, _after, applied, err = _roundtrip(RICH)
    assert err is None, "数据三件套同批替换"
    # 若三件套未同批替换，_roundtrip 里的二次 load_workbook 就会 IndexError，
    # 能走到这里说明自洽性成立。再显式确认 worksheets 确实被写回了新内容。
    assert applied, "数据三件套同批替换"          # 修改未生效


def test_sheet_ref_ids_intact():
    """【2026-09-02 待办轮 P0-A 残余】引用级守护：部件在还不够，引用必须也活着。

    真机探针实证的失效形态：``xl/worksheets/_rels/`` 曾被数据白名单误覆盖
    （openpyxl 空 rels 干掉 drawing/vml/comments 关系）+ openpyxl 重写 sheet XML
    丢 ``<drawing>`` 引用且不声明 xmlns:r —— 三者叠加 = 部件齐全但 WPS 打开
    全表 Shapes 归零（天气查询 5→0、_WeatherConfig 41→0）。
    样本用汇总表（含 drawing1.xml + vmlDrawing + comments 的 sheet rels）。

    PASS 文案（迁移前 `_ok` 记录）：
        sheet rels 原包保留 + 引用元素齐全 + r:id 零悬空（N sheet）
    """
    _need(SHEETREF, "sheet 引用级保全")
    from monitor_tool.core.macro_patch import _save_xlsm_preserve_macro

    tmpdir = tempfile.mkdtemp(prefix="p0a_")
    dst = os.path.join(tmpdir, "汇总表.xlsm")
    try:
        shutil.copy2(SHEETREF, dst)
        with zipfile.ZipFile(dst) as z:
            orig_rels = {n: z.read(n) for n in z.namelist()
                         if n.startswith("xl/worksheets/_rels/") and n.endswith(".rels")}
            orig_refs = {n: sorted(re.findall(rb"<(drawing|legacyDrawing|legacyDrawingHF|picture)\b", z.read(n)))
                         for n in z.namelist()
                         if re.match(r"xl/worksheets/sheet\d+\.xml$", n)}
        wb = openpyxl.load_workbook(dst)
        wb[wb.sheetnames[0]]["ZZ999"] = "X"
        _save_xlsm_preserve_macro(wb, dst)
        problems = []
        with zipfile.ZipFile(dst) as z:
            names = set(z.namelist())
            # ① sheet rels 必须原包字节级保留（不许被 openpyxl 空 rels 覆盖）
            for n, data in orig_rels.items():
                if n not in names:
                    problems.append("sheet rels 丢失：%s" % n)
                elif z.read(n) != data:
                    problems.append("sheet rels 被改写：%s" % n)
            # ② 引用元素必须仍在（含恢复）；③ r:id 必须能在原包 rels 解析
            rid_re = re.compile(rb'(?:r:id|r:embed)="([^"]+)"')
            for n in sorted(orig_refs):
                if n not in names:
                    problems.append("sheet 丢失：%s" % n)
                    continue
                xml = z.read(n)
                for tag in orig_refs[n]:
                    if not re.search(rb"<%s\b" % tag, xml):
                        problems.append("%s 的 <%s> 引用丢失" % (n, tag.decode()))
                rel = n.replace("xl/worksheets/", "xl/worksheets/_rels/") + ".rels"
                valid = set()
                if rel in names:
                    valid = set(re.findall(rb'Id="([^"]+)"', z.read(rel)))
                for rid in sorted(set(rid_re.findall(xml))):
                    if rid not in valid:
                        problems.append("%s 悬空 r:id=%s" % (n, rid.decode()))
        assert not problems, "sheet 引用级保全"     # 局部 problems 带明细清单
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 【A16/C32/D19 同族 · P2】坏包在 _save_xlsm_preserve_macro 写路径必须抛
# 中文 RuntimeError，绝不裸抛 BadZipFile；原文件不被二次破坏、无孤儿 tmp。
#
# 缺陷形态（全功能回归实测复现，三种损坏场景）：
#   · 头部 200 字节清零：central directory 可读 → 步骤 1 的 namelist()
#     护栏**拦不住**（namelist 成功，坏的是局部头）→ 直到步骤 3 透读成员
#     才炸出**裸** zipfile.BadZipFile("Bad magic number for file header")，
#     绕过 :519-520 的中文护栏「读取原始模板失败（文件损坏或已被占用）」；
#   · 文本改名 .xlsm / 尾部截断：步骤 1 开包即失败（既有护栏已覆盖，
#     本组一并回归钉死，防该护栏被后人删改）。
# 修法要求：步骤 1–3 的成员透读纳入防护，坏包抛中文 RuntimeError，且保留
# 既有 tmp 清理语义（原文件 sha256 不变、无 .__wbsave__/.__wpsfix__ 孤儿）。
#
# wb 对象从**完好副本**加载后指向坏路径 —— 直接测写函数自身的护栏，
# 不依赖上游 load_workbook 对坏包的行为（那会先炸，测不到本函数）。
# --------------------------------------------------------------------------- #
def _corrupt_package(kind, dst, src):
    """按 kind 在 dst 造损坏副本（header=局部头清零 / text=文本改名 / trunc=尾部截断）。"""
    if kind == "text":
        with Path(dst).open("w", encoding="utf-8") as f:
            f.write("这不是一个 zip 文件，只是一段中文文本。" * 20)
        return dst
    shutil.copy2(src, dst)
    if kind == "header":
        with open(dst, "r+b") as f:
            f.seek(0)
            f.write(b"\x00" * 200)            # 毁首个局部头，central directory 仍可读
    elif kind == "trunc":
        data = Path(dst).open("rb").read()
        with Path(dst).open("wb") as f:
            f.write(data[: len(data) // 2])   # 毁 central directory
    return dst


@pytest.mark.parametrize("kind", ["header", "text", "trunc"])
def test_save_preserve_macro_corrupt_package_raises_chinese_runtime_error(kind):
    """坏包写回：中文 RuntimeError + 原文件 sha 不变 + 无孤儿 tmp。

    判别力自检：把步骤 3 透读的归一化 except 子句临时删掉，header 例立即
    判红（裸 zipfile.BadZipFile 穿透——修复前实测正是如此）；text/trunc 两例
    走步骤 1 既有护栏、修复前后均绿（它们回归钉死的是那条护栏本身）。
    复原后 header 例复绿。
    """
    import hashlib
    import zipfile as _zipfile

    from monitor_tool.core.macro_patch import _save_xlsm_preserve_macro

    _need(PLAIN, "坏包写回归一")
    tmpdir = tempfile.mkdtemp(prefix="p0a_corrupt_")
    try:
        # wb 从完好副本加载（对象合法），写路径指向坏包
        good = os.path.join(tmpdir, "good.xlsm")
        shutil.copy2(PLAIN, good)
        wb = openpyxl.load_workbook(good)
        wb[wb.sheetnames[0]]["ZZ999"] = "PROBE"

        dst = os.path.join(tmpdir, "坏包.xlsm")
        _corrupt_package(kind, dst, PLAIN)
        before = hashlib.sha256(open(dst, "rb").read()).hexdigest()

        raised = None
        try:
            _save_xlsm_preserve_macro(wb, dst)
        except Exception as e:  # noqa: BLE001
            raised = e

        # ① 中文 RuntimeError，绝不裸 BadZipFile / PermissionError
        assert raised is not None, "[%s] 坏包必须抛错（不得静默落盘）" % kind
        assert isinstance(raised, RuntimeError), (
            "[%s] 必须归一为 RuntimeError，实际 %s: %s"
            % (kind, type(raised).__module__ + "." + type(raised).__name__, raised))
        assert not isinstance(raised, _zipfile.BadZipFile), (
            "[%s] 不得透出裸 zipfile.BadZipFile（调用方只认中文 RuntimeError）" % kind)
        msg = str(raised)
        assert ("损坏" in msg) or ("占用" in msg), (
            "[%s] 异常文案必须中文可读（损坏/占用），实际：%r" % (kind, msg))
        # ② 原始坏文件一个字节都不能被动过（含 backups/ 里的写前备份）
        after = hashlib.sha256(open(dst, "rb").read()).hexdigest()
        assert after == before, "[%s] 原文件 sha256 必须不变（不被二次破坏）" % kind
        # ③ 目录（含 backups/）不得留下 .__wbsave__ / .__wpsfix__ 孤儿
        orphans = []
        for root, _dirs, files in os.walk(tmpdir):
            orphans += [os.path.join(root, f) for f in files
                        if f.endswith(".__wbsave__") or f.endswith(".__wpsfix__")]
        assert not orphans, "[%s] 失败路径必须回收临时文件，孤儿：%s" % (kind, orphans)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 本文件历史上 `main()` **漏调** `test_sheet_ref_ids_intact`（见 docstring）。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------------------
# §411：模板自动发现的边界（算子级变异首跑 26/79，53 个存活体）
# ---------------------------------------------------------------------------
def _discover_dir(tmp_path, monkeypatch, names):
    import monitor_tool.core.macro_patch as mp

    d = tmp_path / "cand"
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / n).write_bytes(b"x")
    # 屏蔽 auto-discover 的另外两个候选目录，确保只扫这里的夹具
    monkeypatch.setattr(mp.sys, "frozen", False, raising=False)
    monkeypatch.setattr(mp, "__file__", str(d / "not_a_real_module.py"))
    return mp, str(d)


def test_auto_discover_skips_backups_and_never_picks_arbitrary_xlsm(tmp_path, monkeypatch):
    """只认 .xlsm，排除临时/备份/修复文件；**无关键字命中时返回 None**（不猜）。

    缺陷背景（§411 存活体 cmp-002/003/004/005/008/009 + bool-001/002/003）：
      · `endswith(".xlsm")` / `not startswith("~$")` / `宏备份 not in f` / `修复 not in f`
        / `not endswith(".bak")` 任一写反 ⇒ 备份副本或 Excel 临时锁文件被当模板
        ⇒ 一键运行往备份里追加数据（用户以为在跑真模板）；
      · 末尾的 `continue`（不再兜底选任意 .xlsm）若丢掉 ⇒ 用户把 exe 放进"下载"目录时
        随便一份工作簿被自动填进模板路径 ⇒ **往无关文件写数据**（P1-1 修的就是这个）。
    """
    mp, d = _discover_dir(tmp_path, monkeypatch, [
        "~$汇总表.xlsm", "汇总表.宏备份_20260101.xlsm", "汇总表.修复.xlsm",
        "汇总表.xlsm.bak", "无关工作簿.xlsm",
    ])
    assert mp._auto_discover_template(d) is None, (
        "没有带「模板」关键字的候选时必须返回 None，不许猜选无关工作簿")


def test_auto_discover_strict_prefers_keyword_and_returns_none_on_miss(tmp_path, monkeypatch):
    """`prefer` 优先匹配；strict=True 时没命中必须 None，不许退化成别的候选。

    缺陷背景（§411 存活体 bool-004 / bool-005 / cmp-006 / bool-006 / cmp-007）：
      · `if not names:` / `if prefer in f` / `if "模板" in f` / `if strict:` 写反
        ⇒ strict 模式下日报表路径被填成"汇总表"（把数据追加到汇总表自己的表），
        或 prefer 没命中时静默选了另一份模板。
    """
    mp, d = _discover_dir(tmp_path, monkeypatch, ["汇总表.xlsm", "日报表2026.xlsm"])
    got = mp._auto_discover_template(d, prefer="日报表", strict=True)
    assert got and "日报表" in got, "prefer 命中优先；实际=%r" % (got,)

    got2 = mp._auto_discover_template(d, prefer="根本不存在", strict=True)
    assert got2 is None, "strict 没命中必须 None；实际=%r" % (got2,)

    # 非 strict：prefer 不命中时按「模板」关键字兜底
    mp2, d2 = _discover_dir(tmp_path / "b", monkeypatch, ["其它.xlsm", "标准模板.xlsm"])
    assert (mp2._auto_discover_template(d2) or "").endswith("标准模板.xlsm")


# ============================================================================
# §444 宏补丁保全层的算子级判据（审计 29/79，缺口集中在备份/回注/引用闸门）
# ============================================================================

def _mp():
    import monitor_tool.core.macro_patch as mp
    return mp


def _mkzip(path, entries):
    with zipfile.ZipFile(path, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data if isinstance(data, bytes) else data.encode("utf-8"))


def _ct_rel():
    from monitor_tool.core import jsa_parts as jsa
    ct = jsa.CT_JDE.strip()
    rel = jsa.REL_JDE.strip()
    return ct, rel


def _bin_with_all_markers():
    from monitor_tool.core.common import MACRO_PATCH_MARKERS
    return "\n".join(tok for tok, _desc in MACRO_PATCH_MARKERS)


def _discover_frozen(tmp_path, monkeypatch, names):
    mp = _mp()
    exe = tmp_path / "exe"
    exe.mkdir(exist_ok=True)
    for n in names:
        (exe / n).write_bytes(b"x")
    monkeypatch.setattr(mp.sys, "frozen", True, raising=False)
    monkeypatch.setattr(mp.sys, "executable", str(exe / "app.exe"))
    monkeypatch.setattr(mp, "__file__", str(tmp_path / "other" / "mod.py"))
    return mp, str(exe)


def test_discover_frozen_exe_dir_is_candidate(tmp_path, monkeypatch):
    mp, exe = _discover_frozen(tmp_path, monkeypatch, ["标准模板.xlsm"])
    assert mp._auto_discover_template() == os.path.join(exe, "标准模板.xlsm")


def test_discover_frozen_exe_dir_strict_miss_is_none(tmp_path, monkeypatch):
    mp, _exe = _discover_frozen(tmp_path, monkeypatch, ["汇总表.xlsm"])
    assert mp._auto_discover_template(prefer="日报表", strict=True) is None


def test_verify_template_reports_missing_bin(tmp_path):
    mp = _mp()
    p = tmp_path / "no_bin.xlsm"
    _mkzip(p, {"xl/workbook.xml": "<workbook/>"})
    rep = mp._verify_template_macro(str(p))
    assert rep["ok"] is False and rep["has_bin"] is False
    assert "JDEData.bin" in rep["detail"]


def test_verify_template_reports_missing_markers(tmp_path):
    mp = _mp()
    p = tmp_path / "old.xlsm"
    _mkzip(p, {"xl/JDEData.bin": "periods > 3650"})
    rep = mp._verify_template_macro(str(p))
    assert rep["has_bin"] is True and rep["patched"] is False and rep["ok"] is False
    assert rep["missing_checks"]


def test_verify_template_accepts_all_markers(tmp_path):
    mp = _mp()
    p = tmp_path / "patched.xlsm"
    _mkzip(p, {"xl/JDEData.bin": _bin_with_all_markers()})
    rep = mp._verify_template_macro(str(p))
    assert rep["has_bin"] is True and rep["patched"] is True and rep["ok"] is True


def test_verify_template_nonexistent_path_is_not_ok(tmp_path):
    mp = _mp()
    rep = mp._verify_template_macro(str(tmp_path / "absent.xlsm"))
    assert rep["ok"] is False and "不存在" in rep["detail"]


def test_capture_macro_parts_extracts_bin_ct_and_rel(tmp_path):
    mp = _mp()
    ct, rel = _ct_rel()
    p = tmp_path / "rich.xlsm"
    _mkzip(p, {"xl/JDEData.bin": b"BIN", "[Content_Types].xml": "<Types>" + ct + "</Types>",
               "xl/_rels/workbook.xml.rels": "<Relationships>" + rel + "</Relationships>"})
    parts = mp._capture_wps_macro_parts(str(p))
    assert parts["bin"] == b"BIN" and "ct" in parts and "rel" in parts


def test_capture_macro_parts_without_bin_is_empty(tmp_path):
    mp = _mp()
    p = tmp_path / "plain.xlsm"
    _mkzip(p, {"xl/workbook.xml": "<workbook/>"})
    assert mp._capture_wps_macro_parts(str(p)) == {}


def test_capture_macro_parts_ignores_unrelated_ct_line(tmp_path):
    mp = _mp()
    p = tmp_path / "other_ct.xlsm"
    _mkzip(p, {"xl/JDEData.bin": b"BIN", "[Content_Types].xml": '<Override PartName="/xl/sheet1.xml"/>'})
    assert "ct" not in mp._capture_wps_macro_parts(str(p))


def test_capture_macro_parts_ignores_unrelated_rel_line(tmp_path):
    mp = _mp()
    p = tmp_path / "other_rel.xlsm"
    _mkzip(p, {"xl/JDEData.bin": b"BIN", "xl/_rels/workbook.xml.rels": '<Relationship Target="sheet1.xml"/>'})
    assert "rel" not in mp._capture_wps_macro_parts(str(p))


def test_restore_macro_parts_noop_on_empty_parts(tmp_path):
    mp = _mp()
    p = tmp_path / "x.xlsm"
    _mkzip(p, {"xl/workbook.xml": "<workbook/>"})
    before = p.read_bytes()
    mp._restore_wps_macro_parts(str(p), {})
    assert p.read_bytes() == before


def test_restore_macro_parts_noop_without_bin(tmp_path):
    mp = _mp()
    p = tmp_path / "x.xlsm"
    _mkzip(p, {"xl/workbook.xml": "<workbook/>"})
    before = p.read_bytes()
    mp._restore_wps_macro_parts(str(p), {"ct": "<Override/>"})
    assert p.read_bytes() == before


def test_restore_macro_parts_appends_registration(tmp_path):
    mp = _mp()
    ct, rel = _ct_rel()
    p = tmp_path / "x.xlsm"
    _mkzip(p, {"xl/workbook.xml": "<workbook/>", "[Content_Types].xml": "<Types></Types>",
               "xl/_rels/workbook.xml.rels": "<Relationships></Relationships>"})
    mp._restore_wps_macro_parts(str(p), {"bin": b"BIN", "ct": ct, "rel": rel})
    with zipfile.ZipFile(p) as z:
        assert z.read("xl/JDEData.bin") == b"BIN"
        assert "JDEData.bin" in z.read("[Content_Types].xml").decode()
        assert "JDEData.bin" in z.read("xl/_rels/workbook.xml.rels").decode()


def test_restore_macro_parts_does_not_duplicate_registration(tmp_path):
    mp = _mp()
    ct, rel = _ct_rel()
    p = tmp_path / "x.xlsm"
    _mkzip(p, {"xl/workbook.xml": "<workbook/>", "[Content_Types].xml": "<Types>" + ct + "</Types>",
               "xl/_rels/workbook.xml.rels": "<Relationships>" + rel + "</Relationships>"})
    mp._restore_wps_macro_parts(str(p), {"bin": b"BIN", "ct": ct, "rel": rel})
    with zipfile.ZipFile(p) as z:
        assert z.read("[Content_Types].xml").decode().count("JDEData.bin") == 1
        assert z.read("xl/_rels/workbook.xml.rels").decode().count("JDEData.bin") == 1


def test_backup_before_write_creates_backup(tmp_path):
    mp = _mp()
    p = tmp_path / "汇总表.xlsm"
    p.write_bytes(b"DATA")
    dst = mp._backup_template_before_write(str(p))
    assert dst and os.path.isfile(dst) and Path(dst).read_bytes() == b"DATA"
    assert "自动备份" in dst


def test_backup_before_write_missing_path_is_none(tmp_path):
    mp = _mp()
    assert mp._backup_template_before_write(str(tmp_path / "absent.xlsm")) is None


def test_rotate_backups_uses_default_keep_when_none(tmp_path):
    mp = _mp()
    bk = tmp_path / "backups"
    bk.mkdir()
    for i in range(mp.AUTO_BACKUP_KEEP + 2):
        (bk / ("T.自动备份_%03d.xlsm" % i)).write_bytes(b"x")
    mp._rotate_auto_backups(str(bk), "T")
    left = [f for f in bk.iterdir() if f.name.startswith("T.")]
    assert len(left) == mp.AUTO_BACKUP_KEEP


def test_rotate_backups_respects_min_floor(tmp_path, monkeypatch):
    # 【2026-12-11 · 行数债拆分】备份轮转已搬到 core/auto_backup.py；常量在**定义模块**
    # 解析（monkeypatch 常量必须打到那里，macro_patch 只是再导出）。
    import monitor_tool.core.auto_backup as mp
    bk = tmp_path / "backups"
    bk.mkdir()
    for i in range(4):
        (bk / ("T.自动备份_%03d.xlsm" % i)).write_bytes(b"x" * 100)
    monkeypatch.setattr(mp, "AUTO_BACKUP_MAX_TOTAL_BYTES", 1)
    monkeypatch.setattr(mp, "AUTO_BACKUP_MIN_KEEP", 2)
    mp._rotate_auto_backups(str(bk), "T")
    left = [f for f in bk.iterdir() if f.name.startswith("T.")]
    assert len(left) == 2


def test_rotate_backups_stops_at_capacity_equal(tmp_path, monkeypatch):
    mp = _mp()
    bk = tmp_path / "backups"
    bk.mkdir()
    for i in range(3):
        (bk / ("T.自动备份_%03d.xlsm" % i)).write_bytes(b"x" * 100)
    monkeypatch.setattr(mp, "AUTO_BACKUP_MAX_TOTAL_BYTES", 300)
    monkeypatch.setattr(mp, "AUTO_BACKUP_MIN_KEEP", 2)
    mp._rotate_auto_backups(str(bk), "T")
    assert len(list(bk.iterdir())) == 3


def test_rotate_backups_stops_when_delete_fails(tmp_path, monkeypatch):
    mp = _mp()
    bk = tmp_path / "backups"
    bk.mkdir()
    for i in range(3):
        (bk / ("T.自动备份_%03d.xlsm" % i)).write_bytes(b"x" * 100)
    monkeypatch.setattr(mp, "AUTO_BACKUP_MAX_TOTAL_BYTES", 1)
    monkeypatch.setattr(mp, "AUTO_BACKUP_MIN_KEEP", 1)
    monkeypatch.setattr(mp.os, "remove", lambda _p: (_ for _ in ()).throw(OSError("busy")))
    mp._rotate_auto_backups(str(bk), "T")
    assert len(list(bk.iterdir())) == 3


def test_prerun_backup_missing_path_is_none(tmp_path):
    mp = _mp()
    assert mp._backup_template_prerun(str(tmp_path / "absent.xlsm")) is None


def test_prerun_backup_uses_separate_pool(tmp_path):
    mp = _mp()
    p = tmp_path / "汇总表.xlsm"
    p.write_bytes(b"RUN")
    dst = mp._backup_template_prerun(str(p))
    assert dst and "预运行" in dst and Path(dst).read_bytes() == b"RUN"


def test_restore_sheet_refs_injects_r_namespace(tmp_path):
    mp = _mp()
    p = tmp_path / "orig.xlsm"
    orig = b'<worksheet xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><drawing r:id="rId1"/></worksheet>'
    _mkzip(p, {"xl/worksheets/sheet1.xml": orig})
    repl = {"xl/worksheets/sheet1.xml": b'<worksheet foo="bar"></worksheet>'}
    mp._restore_sheet_rel_refs(str(p), repl)
    got = repl["xl/worksheets/sheet1.xml"]
    assert b"xmlns:r=" in got and b"<drawing" in got and b'r:id="rId1"' in got


def test_verify_sheet_refs_accepts_valid_relationship(tmp_path):
    mp = _mp()
    orig = tmp_path / "orig.xlsm"
    final = tmp_path / "final.xlsm"
    sheet = b'<worksheet xmlns:r="x"><drawing r:id="rId1"/></worksheet>'
    rels = b'<Relationships><Relationship Id="rId1" Target="drawing1.xml"/></Relationships>'
    _mkzip(orig, {"xl/worksheets/sheet1.xml": sheet, "xl/worksheets/_rels/sheet1.xml.rels": rels})
    _mkzip(final, {"xl/worksheets/sheet1.xml": sheet, "xl/worksheets/_rels/sheet1.xml.rels": rels})
    assert mp._verify_sheet_refs(str(orig), str(final)) is None, "合法关系必须静默通过"


def test_verify_sheet_refs_rejects_dangling_rid(tmp_path):
    mp = _mp()
    orig = tmp_path / "orig.xlsm"
    final = tmp_path / "final.xlsm"
    _mkzip(orig, {"xl/worksheets/sheet1.xml": b"<worksheet/>",
                  "xl/worksheets/_rels/sheet1.xml.rels": b'<Relationships><Relationship Id="rId1"/></Relationships>'})
    _mkzip(final, {"xl/worksheets/sheet1.xml": b'<worksheet xmlns:r="x"><drawing r:id="BAD"/></worksheet>',
                   "xl/worksheets/_rels/sheet1.xml.rels": b'<Relationships><Relationship Id="rId1"/></Relationships>'})
    with pytest.raises(RuntimeError, match="悬空"):
        mp._verify_sheet_refs(str(orig), str(final))


def test_verify_sheet_refs_rejects_missing_rels(tmp_path):
    mp = _mp()
    orig = tmp_path / "orig.xlsm"
    final = tmp_path / "final.xlsm"
    _mkzip(orig, {"xl/worksheets/sheet1.xml": b"<worksheet/>"})
    _mkzip(final, {"xl/worksheets/sheet1.xml": b'<worksheet xmlns:r="x"><drawing r:id="rId9"/></worksheet>'})
    with pytest.raises(RuntimeError, match="缺失"):
        mp._verify_sheet_refs(str(orig), str(final))


def test_verify_sheet_refs_rejects_lost_original_drawing(tmp_path):
    mp = _mp()
    orig = tmp_path / "orig.xlsm"
    final = tmp_path / "final.xlsm"
    rels = b'<Relationships><Relationship Id="rId1" Target="drawing1.xml"/></Relationships>'
    _mkzip(orig, {"xl/worksheets/sheet1.xml": b'<worksheet xmlns:r="x"><drawing r:id="rId1"/></worksheet>',
                  "xl/worksheets/_rels/sheet1.xml.rels": rels})
    _mkzip(final, {"xl/worksheets/sheet1.xml": b'<worksheet xmlns:r="x"><legacyDrawing r:id="rId1"/></worksheet>',
                   "xl/worksheets/_rels/sheet1.xml.rels": rels})
    with pytest.raises(RuntimeError, match="恢复失败"):
        mp._verify_sheet_refs(str(orig), str(final))


def test_changed_parts_only_data_triad_and_never_rels(tmp_path):
    """回注白名单只收数据三件套，且排除各类 _rels 注册表。"""
    mp = _mp()
    p = tmp_path / "out.xlsm"
    _mkzip(p, {
        "xl/worksheets/sheet1.xml": "<worksheet/>",
        "xl/worksheets/_rels/sheet1.xml.rels": "<Relationships/>",
        "xl/sharedStrings.xml": "<sst/>",
        "xl/styles.xml": "<styleSheet/>",
        "xl/workbook.xml": "<workbook/>",
        "[Content_Types].xml": "<Types/>",
    })
    got = mp._openpyxl_changed_parts(str(p), set(_names(p)))
    assert set(got) == {"xl/worksheets/sheet1.xml", "xl/sharedStrings.xml", "xl/styles.xml"}


def test_changed_parts_skips_new_parts_not_in_original(tmp_path):
    """原包没有的部件不许凭空新增（防 openpyxl 臆造条目混入）。"""
    mp = _mp()
    p = tmp_path / "out.xlsm"
    _mkzip(p, {"xl/worksheets/sheet2.xml": "<worksheet/>", "xl/styles.xml": "<styleSheet/>"})
    got = mp._openpyxl_changed_parts(str(p), {"xl/styles.xml"})
    assert set(got) == {"xl/styles.xml"}


def test_discover_excludes_temp_lock_even_with_template_keyword(tmp_path, monkeypatch):
    """Excel 锁文件 `~$标准模板.xlsm` 必须排除（不能因为含"模板"就被选中）。"""
    mp, d = _discover_dir(tmp_path, monkeypatch, ["~$标准模板.xlsm"])
    assert mp._auto_discover_template(d) is None


def test_verify_missing_bin_does_not_also_claim_unpatched(tmp_path):
    """没有 JDEData.bin 时只报"宏已丢失"，不能同时报"宏未打补丁"（归因要单一）。"""
    mp = _mp()
    p = tmp_path / "no_bin.xlsm"
    _mkzip(p, {"xl/workbook.xml": "<workbook/>"})
    rep = mp._verify_template_macro(str(p))
    assert "JDEData.bin" in rep["detail"]
    assert "宏未打补丁" not in rep["detail"]


def test_rotate_ignores_non_xlsm_backup_files(tmp_path):
    """轮转只处理 .xlsm；同前缀的 .txt/.tmp 不许被算进份数。"""
    mp = _mp()
    bk = tmp_path / "backups"
    bk.mkdir()
    for i in range(3):
        (bk / ("T.自动备份_%03d.xlsm" % i)).write_bytes(b"x")
    (bk / "T.自动备份_note.txt").write_text("note")
    mp._rotate_auto_backups(str(bk), "T", keep=2)
    assert len([f for f in bk.iterdir() if f.suffix == ".xlsm"]) == 2
    assert (bk / "T.自动备份_note.txt").exists()


def test_restore_sheet_refs_no_duplicate_namespace(tmp_path):
    """原包与新包都有 xmlns:r 时不得再插一次（root 声明保持原样）。"""
    mp = _mp()
    p = tmp_path / "orig.xlsm"
    root = b'<worksheet xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    _mkzip(p, {"xl/worksheets/sheet1.xml": root + b'<drawing r:id="rId1"/></worksheet>'})
    repl = {"xl/worksheets/sheet1.xml": root + b'<drawing r:id="rId1"/></worksheet>'}
    mp._restore_sheet_rel_refs(str(p), repl)
    assert repl["xl/worksheets/sheet1.xml"].count(b"xmlns:r=") == 1


def test_verify_unpatched_lists_exact_missing_count(tmp_path):
    """缺一项标记就要报「缺失 N 项」的准确数（`or []` 写成 `and []` 会把数吃掉）。"""
    from monitor_tool.core.common import MACRO_PATCH_MARKERS
    mp = _mp()
    p = tmp_path / "partial.xlsm"
    _mkzip(p, {"xl/JDEData.bin": MACRO_PATCH_MARKERS[0][0]})
    rep = mp._verify_template_macro(str(p))
    expected = len(MACRO_PATCH_MARKERS) - 1
    assert ("缺失 %d 项" % expected) in rep["detail"], rep["detail"]
