# -*- coding: utf-8 -*-
"""O5 · 补 C 型回归夹具 —— 堵「已打补丁」维度的测试盲区。

背景（本轮全量测试发现）：
    A08（2026-08-28）的守卫夹具**刻意**选用 pre-patch 宏备份
    （见 test_template_macro.py 注释「A08 的复现前提是『bin 在 + **未打补丁**』」），
    于是整个测试套件在「宏**已打补丁**」这一维度上**零覆盖**。
    缺陷（ensure_macro_relationship 被误放在 ``if not is_patched`` 分支内）
    精准落在该盲区里，从 2026-08-28 活到 2026-10-14 都没被抓到。

本文件用四种rels 形态 × 两种补丁态构造夹具，对应真机四变体实测结论：

    ==========  ==========  ==========  ==================================
    jdeExt      rIdJDEData  宏态        真机行为（本轮 relssem2.py 实测）
    ==========  ==========  ==========  ==================================
    有          有          已打补丁    宏可运行
    有          无          已打补丁    宏可运行 ← **用户手上的常态**
    无          有          已打补丁    需实测（未覆盖，见下方缺口声明）
    无          无          任意        HasVBProject=False / Run 失败
    ==========  ==========  ==========  ==================================

判别力要求（防「改成永远绿」）：
  · 两条关系都剥 → verify 必须判红、ensure 必须补建、repair 必须修好；
  · 只有 jdeExtension → verify 必须**判绿**（这是本次语义修订的核心）；
  · 把 ``_has_macro_relationship`` 退回只认 rIdJDEData → 用例立即判红。

缺口声明（如实记录，不假装覆盖）：
    「无 jdeExtension、只有 rIdJDEData」这一形态**本轮真机未取得干净结论**
    （relssem2.py 中该变体实测为两条都无，见其日志）。本文件因此**不**断言
    该形态下 WPS 能否加载宏，只断言工具侧判据自洽 —— 该真机问题移交
    「WPS 关系语义」专项，不在本守卫的职责范围内。
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import zipfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from monitor_tool.core import jsa_parts as jp  # noqa: E402  # A-16②：注册项净化
from monitor_tool.core import template_patch as tm  # noqa: E402

_RID_RE = re.compile(r'<Relationship\b[^>]*Id="rIdJDEData"[^>]*/?>')
_JDEEXT_RE = re.compile(r'<Relationship\b[^>]*jdeExtension[^>]*/?>', re.IGNORECASE)


# ---------------------------------------------------------------- 夹具工厂
def _make_variant(src: str, dst: str, *, drop_rid: bool, drop_jdeext: bool) -> str:
    """复制 src → dst，按开关剥离两类关系，并**同时剥掉"补丁态"标记**
    以保证「宏未打补丁」这一维度不受影响（本守卫要的是关系维度）。
    """
    shutil.copy(src, dst)
    tmp = dst + ".tmp"
    with zipfile.ZipFile(dst) as zin, \
            zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == tm.RELS:
                text = data.decode("utf-8")
                if drop_rid:
                    text = _RID_RE.sub("", text)
                if drop_jdeext:
                    text = _JDEEXT_RE.sub("", text)
                data = text.encode("utf-8")
            zout.writestr(it, data)
    os.replace(tmp, dst)
    return dst


def _rels_text(path: str) -> str:
    with zipfile.ZipFile(path) as z:
        return z.read(tm.RELS).decode("utf-8", "replace")


@pytest.fixture
def canonical_template(tmp_path):
    """基准模板：**含宏的 xlsm**，且已就地补齐为「已打补丁 + 关系完整」态。

    为什么不在 fixture 里要求现成 ok=True 的模板：仓库 ``data/`` 下的模板
    经实测均为**未打补丁**态（``patched=False``，detail「宏未打补丁」），
    直接按 ok 选会全部落空→整套守卫静默 skip（恒绿假象，最坏的一种）。
    故此处显式走 ``repair_macro`` 把基准补成完好态，**保证 C 型夹具真的
    建立在「已打补丁」这一维度上**——这正是本文件要覆盖的维度。

    缺 bin 的日报表（``has_bin=False``）不适用：那是「宏已丢失」另一议题。
    """
    for cand in ("data/汇总表.xlsm", "data/汇总表_外壳E2E.xlsm"):
        src = os.path.join(ROOT, cand)
        if not os.path.exists(src):
            continue
        if not tm.verify_macro(src).get("has_bin"):
            continue
        dst = os.path.join(str(tmp_path), "_canonical_patched.xlsm")
        shutil.copy(src, dst)
        tm.repair_macro(dst)            # 打补丁 + 补齐关系（幂等）
        v = tm.verify_macro(dst)
        assert v.get("ok") is True, (
            "基准夹具准备失败：repair 后应完好，实际 detail=%r" % v.get("detail"))
        assert v.get("patched") is True, (
            "基准夹具必须处于**已打补丁**态（否则覆盖不到本守卫的目标维度）")
        return dst
    pytest.skip("仓库 data/ 下无含宏 xlsm 基准模板（夹具缺失，不可静默跳过）")


# ---------------------------------------------------------------- 判据守卫
def test_verify_accepts_jde_extension_only(canonical_template, tmp_path):
    """★ 核心修订：只有 jdeExtension（无 rIdJDEData）时 verify 必须**判绿**。

    这是用户手上的常态 —— WPS 每次保存都会剥离合成的 rIdJDEData。
    修订前此处恒判红 ⇒ 界面永远显示「宏不完整」、点修补也修不好。

    判别力：把 ``_has_macro_relationship`` 退回成只认 rIdJDEData → 本用例红。
    """
    dst = _make_variant(canonical_template, str(tmp_path / "jdeext_only.xlsm"),
                        drop_rid=True, drop_jdeext=False)
    rels = _rels_text(dst)
    assert "rIdJDEData" not in rels, "夹具自检：rIdJDEData 应已被剥离"
    assert "jdeExtension" in rels, "夹具自检：jdeExtension 应保留"

    v = tm.verify_macro(dst)
    assert v.get("has_rels_rid") is True, (
        "只有 jdeExtension 时 has_rels_rid 必须为 True（WPS 认的是这条）；"
        "实际=%r detail=%r" % (v.get("has_rels_rid"), v.get("detail")))
    # 若模板本身已打补丁，则整体应判绿
    if v.get("patched") is True:
        assert v.get("ok") is True, (
            "已打补丁 + 有 jdeExtension 应整体判绿；实际 detail=%r" % v.get("detail"))


def test_verify_rejects_when_no_relationship_at_all(canonical_template, tmp_path):
    """反方向守卫：两类关系都剥 → 必须判红（防「改成永远绿」）。"""
    dst = _make_variant(canonical_template, str(tmp_path / "no_rel.xlsm"),
                        drop_rid=True, drop_jdeext=True)
    rels = _rels_text(dst)
    assert "rIdJDEData" not in rels and "jdeExtension" not in rels, \
        "夹具自检：两类关系都应已被剥离"

    v = tm.verify_macro(dst)
    assert v.get("has_rels_rid") is False, (
        "两类关系都无时 has_rels_rid 必须为 False；实际=%r" % v.get("has_rels_rid"))
    assert v.get("ok") is False, "两类关系都无时整体必须判红"
    assert "JDEData.bin" in str(v.get("detail")), \
        "判红文案应指明缺的是指向 JDEData.bin 的关系；实际=%r" % v.get("detail")


def test_ensure_relationship_is_idempotent_with_jdeext(canonical_template, tmp_path):
    """已有 jdeExtension 时 ensure_macro_relationship 必须是 already（零写盘）。"""
    dst = _make_variant(canonical_template, str(tmp_path / "jdeext_idem.xlsm"),
                        drop_rid=False, drop_jdeext=False)
    before = _rels_text(dst)
    rep = tm.ensure_macro_relationship(dst)
    assert rep.get("rels") == "already", (
        "已有 jdeExtension 时应返回 already；实际=%r" % rep.get("rels"))
    assert _rels_text(dst) == before, "already 路径不得改写 rels"


def test_ensure_relationship_injects_when_none(canonical_template, tmp_path):
    """两类关系都无 → ensure 必须补建，且补完后 verify 判绿。"""
    dst = _make_variant(canonical_template, str(tmp_path / "inject.xlsm"),
                        drop_rid=True, drop_jdeext=True)
    rep = tm.ensure_macro_relationship(dst)
    assert rep.get("rels") == "injected", (
        "两类关系都无时应补建；实际=%r reason=%r" % (rep.get("rels"), rep.get("reason")))
    assert "rIdJDEData" in _rels_text(dst), "补建后 rels 应含 rIdJDEData"
    assert tm.verify_macro(dst).get("has_rels_rid") is True, \
        "补建后 verify 应判绿"


# ---------------------------------------------------------------- C 型守卫
def test_repair_fixes_rel_when_macro_already_patched(canonical_template, tmp_path):
    """★ C 型守卫（本轮发现的盲区）：**宏已打补丁**但关系被剥离时，
    ``repair_macro`` 必须把它修好。

    缺陷形态：``ensure_macro_relationship`` 曾被放在
    ``if not is_patched(js):`` 分支**内** ⇒ C 型走 ``else: patch="already"``，
    永不补建，repair 后 ``verify_macro()['ok']`` 恒 False。
    而 C 型恰恰是**用户手上的常态**（WPS 保存即剥离 rIdJDEData）。

    夹具来源：canonical 模板（已打补丁）→ 剥掉**全部**宏关系
    ⇒ 「已打补丁 + 无关系」正是 C 型现场。
    判别力：把 ensure 的调用移回 ``if`` 分支内 → 本用例立即判红。
    """
    dst = _make_variant(canonical_template, str(tmp_path / "c_type.xlsm"),
                        drop_rid=True, drop_jdeext=True)
    before = tm.verify_macro(dst)
    assert before.get("patched") is True, (
        "C 型夹具前置：宏必须**已打补丁**（本守卫针对的正是这一维度），"
        "实际=%r" % before.get("patched"))
    assert before.get("has_rels_rid") is False, \
        "C 型夹具前置：关系必须已被剥空"
    assert before.get("ok") is False, "C 型夹具前置：初始 verify 应 ok=False"

    rep = tm.repair_macro(dst)
    after = rep.get("after") or {}
    assert rep.get("patch") == "already", (
        "C 型应走「宏已打补丁」分支（patch=already），"
        "确保本守卫确实覆盖的是被遗漏的那条路径；实际=%r" % rep.get("patch"))
    assert after.get("has_rels_rid") is True, (
        "★ C 型修复失败：宏已打补丁但关系缺失时，repair_macro 必须补建关系。"
        "（缺陷：ensure_macro_relationship 被放在 `if not is_patched` 分支内，"
        "C 型永远走不到）实际 after=%r" % after)
    assert after.get("ok") is True, (
        "C 型 repair 后 verify 应判绿；实际 detail=%r" % after.get("detail"))


def test_repair_fixes_rel_when_jdeext_missing_but_patched(canonical_template, tmp_path):
    """C 型变体：已打补丁、只剩 jdeExtension（无 rIdJDEData）⇒ 应判绿且幂等。"""
    dst = _make_variant(canonical_template, str(tmp_path / "c_type_jdeext.xlsm"),
                        drop_rid=True, drop_jdeext=False)
    before = tm.verify_macro(dst)
    if before.get("patched") is not True:
        pytest.skip("基准模板未打补丁，跳过 C 型变体")
    assert before.get("ok") is True, (
        "已打补丁 + 有 jdeExtension 应判绿；实际 detail=%r" % before.get("detail"))

    rep = tm.repair_macro(dst)
    assert (rep.get("after") or {}).get("ok") is True, "C 型变体 repair 后仍应判绿"
    assert rep.get("patch") == "already", "C 型变体应走 already 分支"


def test_repair_does_not_lose_parts(canonical_template, tmp_path):
    """修复不得丢部件（写盘保全的回归闸）。"""
    dst = _make_variant(canonical_template, str(tmp_path / "parts.xlsm"),
                        drop_rid=True, drop_jdeext=True)
    with zipfile.ZipFile(dst) as z:
        before_parts = {i.filename for i in z.infolist() if not i.filename.endswith("/")}
    tm.repair_macro(dst)
    with zipfile.ZipFile(dst) as z:
        after_parts = {i.filename for i in z.infolist() if not i.filename.endswith("/")}
    assert before_parts == after_parts, (
        "repair 前后部件集合必须一致；丢失=%s 新增=%s"
        % (sorted(before_parts - after_parts), sorted(after_parts - before_parts)))


# --------------------------------------------------------------------------- #
# 占用语义：写盘被占用时必须**上抛**，不得吞掉（2026-10-21）
#
# 缺陷形态：本守卫的姊妹缺陷在 ensure_macro_relationship 的回写分支 ——
#   safe_rewrite_zip 已把「文件被占用」的 PermissionError 归一成中文 RuntimeError
#   （__cause__ = PermissionError），但 ensure_macro_relationship 把它**吞进
#   rep["reason"]** ⇒ repair 明明没修成，却返回「成功 + 一句 reason」
#   ⇒ Web 层拿不到 FileBusy ⇒ 占用（可操作状态：关掉 WPS/Excel 再试）
#   被伪装成 HTTP 200 的假成功。
#
# 判别力：把回写分支的 ``except RuntimeError`` 还原成「一律吞进 reason」⇒
#   本用例立即红（未抛异常）。已实测。
# --------------------------------------------------------------------------- #
@pytest.mark.skipif(sys.platform != "win32",
                    reason="共享读句柄挡 os.replace 是 Windows 内核语义")
def test_ensure_relationship_raises_when_file_busy(canonical_template, tmp_path):
    """文件被占用时 ensure_macro_relationship 必须以 PermissionError 为因果链上抛。"""
    dst = _make_variant(canonical_template, str(tmp_path / "busy.xlsm"),
                        drop_rid=True, drop_jdeext=True)
    # 共享读句柄（与 GET /config 的 openpyxl 加载同形态）：读得到，但 os.replace 撞 WinError 5
    rh = open(dst, "rb")
    try:
        with pytest.raises(RuntimeError) as ei:
            tm.ensure_macro_relationship(dst)
    finally:
        rh.close()
    assert isinstance(ei.value.__cause__, PermissionError), (
        "占用必须以 PermissionError 为 __cause__ 上抛（上层据此归一为 409 FileBusy）；"
        "实际 cause=%r" % (ei.value.__cause__,))


if __name__ == "__main__":
    raise SystemExit(pytest.main([os.path.abspath(__file__), "-v"]))

# --------------------------------------------------------------------------- #
# A-16②（§187）：宏部件抽取**不许把客户的关系项原文搬进出品件**
#
# 为什么补：`_capture_wps_macro_parts` 旧实现只把 `Id` 换掉、其余属性**原文保留**
# ⇒ 客户表里一条 `TargetMode="External" Target="https://…"` 的关系会被原样搬进
# 我们产出的 xlsm（§179 取证）。判据打在**产物**上：抽取结果里不许出现外部地址，
# 也不许出现非白名单 Type；正常形态则必须保留它自己的 Type（WPS 那支也要能用）。
# --------------------------------------------------------------------------- #
def test_capture_sanitizes_external_jsa_relationship(tmp_path):
    from monitor_tool.core import jsa_parts as jp
    from monitor_tool.core import macro_patch as mp

    p = tmp_path / "evil.xlsm"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("xl/JDEData.bin", b"code")
        z.writestr("[Content_Types].xml",
                   '<Types><Override PartName="/xl/JDEData.bin" '
                   'ContentType="text/html"/></Types>')
        z.writestr(tm.RELS if hasattr(tm, "RELS") else "xl/_rels/workbook.xml.rels",
                   '<Relationships><Relationship Id="rId9" '
                   'Type="http://www.wps.cn/officeDocument/2018/jdeExtension" '
                   'Target="JDEData.bin" TargetMode="External"/>'
                   '</Relationships>')
    parts = mp._capture_wps_macro_parts(str(p))
    assert "evil" not in parts["rel"], parts["rel"]
    assert 'Target="JDEData.bin"' in parts["rel"], parts["rel"]
    assert parts["ct"] == jp.CT_JDE, parts["ct"]


def test_capture_keeps_whitelisted_type_and_normalises_id(tmp_path):
    from monitor_tool.core import macro_patch as mp

    for typ in ("http://www.wps.cn/officeDocument/2018/jdeExtension",
                "http://schemas.microsoft.com/office/2006/relationships/worksMacro"):
        p = tmp_path / ("ok_%d.xlsm" % abs(hash(typ)))
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/JDEData.bin", b"code")
            z.writestr("[Content_Types].xml",
                       '<Types><Override PartName="/xl/JDEData.bin" '
                       'ContentType="application/octet-stream"/></Types>')
            z.writestr("xl/_rels/workbook.xml.rels",
                       '<Relationships><Relationship Id="rId10" Type="%s" '
                       'Target="JDEData.bin"/></Relationships>' % typ)
        parts = mp._capture_wps_macro_parts(str(p))
        assert 'Id="rIdJDEData"' in parts["rel"], parts["rel"]
        assert ('Type="%s"' % typ) in parts["rel"], "白名单内的 Type 必须保留：%s" % parts["rel"]


def test_capture_rejects_unknown_type_and_absolute_target(tmp_path):
    from monitor_tool.core import macro_patch as mp

    p = tmp_path / "odd.xlsm"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("xl/JDEData.bin", b"code")
        z.writestr("[Content_Types].xml", "<Types></Types>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships><Relationship Id="rId3" Type="http://example.com/x" '
                   'Target="JDEData.bin"/></Relationships>')
    parts = mp._capture_wps_macro_parts(str(p))
    assert parts["rel"] == jp.REL_JDE, parts["rel"]
