# -*- coding: utf-8 -*-
"""日报表外链的**重定向**（``tests/_daily_links.py``）—— 行为守卫。

为什么要有这一层（2026-10-20 真机实测）
--------------------------------------
真机套件要验"日报表内容随汇总表逐轮前进"，前提是日报表副本的外链**指着副本**。
实测外链形态**因来源而异**，仓库兜底日报表 ``data/日报表.xlsm`` 的外链是
**盘根绝对**路径（``\\Users\\ZCX\\Desktop\\...``）且该目录**已不存在**
⇒ "同名同目录"对它无效 ⇒ 内容级判据**假红**（三份 PDF 都停在运行前缓存值）。
⇒ 夹具必须**主动重定向**外链（改 rels 的 Target，零 COM、可单测）。

判别力（每条都要能"打坏它必红"）
--------------------------------
  ① 盘根绝对的**陈旧**外链 ⇒ 必须被改写成**同目录相对名**（解析到副本）
  ② ``xlPathMissing``（"动态图标"断链）⇒ **绝不能**被改写
  ③ 真实存在且异名的外链 ⇒ **绝不劫持**（可能是用户自己的另一个汇总表）
  ④ 已经是同名 ⇒ 幂等（不改写、不重复计数）
  ④b basename 相同但解析到别处：路径**已失效** ⇒ 重写；**真实存在** ⇒ skipped 不劫持
  ⑤ zip 里**其它条目必须逐字节不变**（不能顺手把工作簿改坏）
  ⑥ 相对外链按**工作簿所在目录**解析；盘根外链按**工作簿所在盘**解析
"""
from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _ROOT / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _daily_links as dl  # noqa: E402

_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPE_LINK = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLinkPath"
_TYPE_MISSING = ("http://schemas.microsoft.com/office/2006/relationships/"
                 "xlExternalLinkPath/xlPathMissing")


def _rels(*rels: str) -> str:
    """拼一个 rels 文件内容（每个关系一个自闭合标签）。"""
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="%s">%s</Relationships>' % (_NS, "".join(rels)))


def _rel(rid: str, typ: str, target: str) -> str:
    return ('<Relationship Id="%s" Type="%s" Target="%s" TargetMode="External"/>'
            % (rid, typ, target))


def _make_daily(path: Path, *, link2_target: str,
                link1_target: str = "动态图标",
                link2_sheets: list[str] | None = None) -> Path:
    """造一份"日报表"zip：外链1 = 断链（动态图标），外链2 = 待重定向的汇总表外链。

    ``link2_sheets``：外链 2 **缓存**的工作表名（＝日报表公式依赖的那几张表）。
    """
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        zf.writestr("xl/workbook.xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"/>')
        zf.writestr("xl/externalLinks/_rels/externalLink1.xml.rels",
                    _rels(_rel("rId1", _TYPE_MISSING, link1_target)))
        zf.writestr("xl/externalLinks/_rels/externalLink2.xml.rels",
                    _rels(_rel("rId1", _TYPE_LINK, link2_target)))
        if link2_sheets is not None:
            zf.writestr("xl/externalLinks/externalLink2.xml",
                        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                        '<externalLink xmlns="http://schemas.openxmlformats.org/'
                        'spreadsheetml/2006/main"><externalBook>'
                        + "".join('<sheetName val="%s"/>' % s for s in link2_sheets)
                        + "</externalBook></externalLink>")
    return path


def _make_summary(path: Path, sheets: list[str]) -> Path:
    """造一份"汇总表"zip：只有工作簿部件（工作表名）。"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    + "".join('<sheet name="%s"/>' % s for s in sheets)
                    + "</workbook>")
    return path


def _read(path: Path, name: str) -> bytes:
    with zipfile.ZipFile(path) as zf:
        return zf.read(name)


def _same(a: str, b: str) -> bool:
    """路径比较（Windows 大小写不敏感）。"""
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


# --------------------------------------------------------------------------- #
# ① 陈旧外链 ⇒ 被重定向到同目录相对名
# --------------------------------------------------------------------------- #
def test_stale_drive_root_link_is_repointed(tmp_path: Path) -> None:
    """盘根绝对的陈旧外链必须被改写成**原文件名**（相对 ⇒ 解析到工作簿同目录）。"""
    daily = _make_daily(tmp_path / "日报表.xlsm",
                        link2_target=r"\Users\ZCX\Desktop\缓冲区附属三号出入口"
                                     r"\一区二段缓冲区附属三号出入口汇总表.xlsm")
    before = dl.daily_link_targets(str(daily))
    assert len(before) == 1, "只应有 1 条工作簿外链（断链『动态图标』不参与）：%r" % (before,)
    drive = os.path.splitdrive(os.path.abspath(str(tmp_path)))[0]
    want = drive + os.sep + os.path.join("Users", "ZCX", "Desktop", "缓冲区附属三号出入口",
                                         "一区二段缓冲区附属三号出入口汇总表.xlsm")
    assert _same(before[0][1], want), \
        "盘根外链必须按**工作簿所在盘**解析（不得拼到工作簿目录下）：%r != %r" % (before[0][1], want)

    rep = dl.repoint_daily_links(str(daily), "模板.xlsm")
    assert rep["repointed"] == 1, "必须改写 1 条：%r" % (rep,)
    after = dl.daily_link_targets(str(daily))
    assert len(after) == 1
    assert _same(after[0][1], str(tmp_path / "模板.xlsm")), \
        "重定向后必须解析到工作簿同目录的同名文件：%r" % (after[0][1],)
    assert after[0][0] == "模板.xlsm", "原始 Target 应变成裸文件名：%r" % (after[0][0],)


# --------------------------------------------------------------------------- #
# ② 断链（xlPathMissing）绝不能被改写
# --------------------------------------------------------------------------- #
def test_missing_path_link_is_never_touched(tmp_path: Path) -> None:
    """『动态图标』那条断链必须**逐字节**保持原样（改了就是伪装成有图标）。"""
    daily = _make_daily(tmp_path / "日报表.xlsm",
                        link2_target=r"\Users\ZCX\Desktop\x\一区二段汇总表.xlsm")
    rels1_before = _read(daily, "xl/externalLinks/_rels/externalLink1.xml.rels")
    dl.repoint_daily_links(str(daily), "模板.xlsm")
    rels1_after = _read(daily, "xl/externalLinks/_rels/externalLink1.xml.rels")
    assert rels1_after == rels1_before, "断链 rels 不得被改写"
    assert b"xlPathMissing" in rels1_after
    assert b"xlPathMissing" not in _read(daily, "xl/externalLinks/_rels/externalLink2.xml.rels")


def test_missing_path_link_kept_even_when_target_is_workbook(tmp_path: Path) -> None:
    """``xlPathMissing`` 的外链**即使目标是 .xlsm**也不得被改写。

    为什么单列这一条：Excel 用 ``xlPathMissing`` 标记"源文件已不在"，
    它的语义与"陈旧但仍按工作簿解析"的 ``externalLinkPath`` **不同** ⇒
    改写它等于篡改用户文件里"这条链接已失效"的既有事实。
    （读侧同样不把它算进对齐判据 ⇒ 改写了也没人认。）
    """
    daily = _make_daily(
        tmp_path / "日报表.xlsm",
        link2_target=r"\Users\ZCX\Desktop\x\一区二段汇总表.xlsm",
        link1_target="一区二段缓冲区附属三号出入口汇总表.xlsm")
    rels1_before = _read(daily, "xl/externalLinks/_rels/externalLink1.xml.rels")
    rep = dl.repoint_daily_links(str(daily), "模板.xlsm")
    assert rep["repointed"] == 1, "只该改 externalLinkPath 那条：%r" % (rep,)
    assert _read(daily, "xl/externalLinks/_rels/externalLink1.xml.rels") == rels1_before, \
        "xlPathMissing 的外链不得被改写"
    got = dl.daily_link_targets(str(daily))
    assert len(got) == 1, "断链不参与对齐判据：%r" % (got,)


# --------------------------------------------------------------------------- #
# ③ 真实存在且异名的外链 ⇒ 绝不劫持
# --------------------------------------------------------------------------- #
def test_existing_other_workbook_is_not_hijacked(tmp_path: Path) -> None:
    """存在的**别的**工作簿（可能是用户自己的另一个汇总表）绝不能被改写。"""
    other = tmp_path / "别的汇总表.xlsm"
    other.write_bytes(b"x")
    daily = _make_daily(tmp_path / "日报表.xlsm", link2_target="别的汇总表.xlsm")
    rels2_before = _read(daily, "xl/externalLinks/_rels/externalLink2.xml.rels")
    rep = dl.repoint_daily_links(str(daily), "模板.xlsm")
    assert rep["repointed"] == 0, "不该改写：%r" % (rep,)
    assert rep["skipped"], "必须如实上报跳过的外链：%r" % (rep,)
    assert _read(daily, "xl/externalLinks/_rels/externalLink2.xml.rels") == rels2_before


# --------------------------------------------------------------------------- #
# ④ 幂等
# --------------------------------------------------------------------------- #
def test_repoint_is_idempotent(tmp_path: Path) -> None:
    """已是同名 ⇒ 不改写（``already``），重复调用不产生副作用。"""
    daily = _make_daily(tmp_path / "日报表.xlsm", link2_target=r"\Users\ZCX\Desktop\x\汇总表.xlsm")
    first = dl.repoint_daily_links(str(daily), "模板.xlsm")
    assert first["repointed"] == 1
    snapshot = _read(daily, "xl/externalLinks/_rels/externalLink2.xml.rels")
    second = dl.repoint_daily_links(str(daily), "模板.xlsm")
    assert second["repointed"] == 0 and second["already"] == 1, "第二次不应再改：%r" % (second,)
    assert _read(daily, "xl/externalLinks/_rels/externalLink2.xml.rels") == snapshot


def test_dead_link_with_same_basename_is_repointed(tmp_path: Path) -> None:
    """🔴 绝对路径**已失效**但 basename 恰好等于目标名 ⇒ 必须重写，不得记 already。

    2026-10-20 审查查实：旧实现只看 `basename(resolved) == target_name` ⇒ 盘根外链
    ``\\Users\\...\\已不存在\\模板.xlsm`` 被误判成"已经指着模板.xlsm"⇒ 不重写 ⇒
    副本继续指向死路径（PDF 封面仍停在旧值，判据假红）。
    正确判据是**完整解析路径**等于「工作簿同目录 + 目标名」。
    """
    dead = tmp_path / "不存在的目录" / "模板.xlsm"
    daily = _make_daily(tmp_path / "日报表.xlsm", link2_target=str(dead))
    rep = dl.repoint_daily_links(str(daily), "模板.xlsm")
    assert rep["repointed"] == 1 and rep["already"] == 0, \
        "同名但解析到已失效的别处 ⇒ 必须重写：%r" % (rep,)
    after = dl.daily_link_targets(str(daily))
    assert len(after) == 1 and _same(after[0][1], str(tmp_path / "模板.xlsm")), \
        "重写后必须解析到工作簿同目录：%r" % (after,)


def test_existing_same_basename_elsewhere_is_not_hijacked(tmp_path: Path) -> None:
    """同名文件**真实存在于别的目录** ⇒ 也不得劫持（那是用户另一份工作簿）。"""
    other = tmp_path / "别处" / "模板.xlsm"
    other.parent.mkdir(parents=True, exist_ok=True)
    other.write_bytes(b"x")
    daily = _make_daily(tmp_path / "日报表.xlsm", link2_target="别处/模板.xlsm")
    rels2_before = _read(daily, "xl/externalLinks/_rels/externalLink2.xml.rels")
    rep = dl.repoint_daily_links(str(daily), "模板.xlsm")
    assert rep["repointed"] == 0 and rep["already"] == 0, \
        "同名但在别处且真实存在 ⇒ 应记 skipped（不是 already、更不能改写）：%r" % (rep,)
    assert rep["skipped"] and _same(rep["skipped"][0], str(other)), \
        "必须如实上报被跳过的真实文件：%r" % (rep,)
    assert _read(daily, "xl/externalLinks/_rels/externalLink2.xml.rels") == rels2_before


# --------------------------------------------------------------------------- #
# ⑤ 其它条目逐字节不变
# --------------------------------------------------------------------------- #
def test_other_zip_entries_are_untouched(tmp_path: Path) -> None:
    """重定向只改 rels ⇒ 其它条目（含 vbaProject.bin 之类）必须**逐字节**不变。"""
    daily = tmp_path / "日报表.xlsm"
    _make_daily(daily, link2_target=r"\Users\ZCX\Desktop\x\汇总表.xlsm")
    with zipfile.ZipFile(daily, "a") as zf:
        zf.writestr("xl/vbaProject.bin", b"\x00\x01\x02BINARY")
    before = {n: _read(daily, n) for n in
              ("[Content_Types].xml", "xl/workbook.xml", "xl/vbaProject.bin")}
    dl.repoint_daily_links(str(daily), "模板.xlsm")
    for name, blob in before.items():
        assert _read(daily, name) == blob, "条目被改动了：%s" % name
    with zipfile.ZipFile(daily) as zf:
        assert zf.testzip() is None, "重定向后 zip 必须仍然完好"


# --------------------------------------------------------------------------- #
# ⑥ 解析口径
# --------------------------------------------------------------------------- #
def test_relative_link_resolves_against_workbook_dir(tmp_path: Path) -> None:
    """相对外链按**工作簿所在目录**解析（不是 CWD、也不是盘根）。"""
    daily = _make_daily(tmp_path / "日报表.xlsm", link2_target="模板.xlsm")
    got = dl.daily_link_targets(str(daily))
    assert len(got) == 1
    assert _same(got[0][1], str(tmp_path / "模板.xlsm"))


def test_file_url_prefix_is_stripped(tmp_path: Path) -> None:
    """``file:///C:/...`` 形态必须能解析成绝对路径。"""
    daily = _make_daily(tmp_path / "日报表.xlsm",
                        link2_target="file:///" + str(tmp_path / "模板.xlsm").replace("\\", "/"))
    got = dl.daily_link_targets(str(daily))
    assert len(got) == 1
    assert _same(got[0][1], str(tmp_path / "模板.xlsm"))


def test_non_workbook_target_is_ignored(tmp_path: Path) -> None:
    """图片/网页等非工作簿目标不参与对齐判据。"""
    daily = _make_daily(tmp_path / "日报表.xlsm", link2_target="图片.png")
    assert dl.daily_link_targets(str(daily)) == []


# --------------------------------------------------------------------------- #
# ⑦ 链接兼容性（内容级判据的**前提**）
# --------------------------------------------------------------------------- #
def test_link_compatible_when_summary_has_all_referenced_sheets(tmp_path: Path) -> None:
    """汇总表含日报表公式依赖的全部表 ⇒ 兼容（内容级判据前提成立）。"""
    daily = _make_daily(tmp_path / "日报表.xlsm", link2_target="汇总表.xlsm",
                        link2_sheets=["垂直位移", "水平位移", "坑外水位"])
    tpl = _make_summary(tmp_path / "汇总表.xlsm",
                        ["垂直位移", "水平位移", "坑外水位", "_WeatherConfig"])
    rep = dl.link_compatible(str(daily), str(tpl))
    assert rep["ok"], "应兼容：%r" % (rep,)
    assert rep["missing"] == []
    assert "垂直位移" in rep["need"]


def test_link_incompatible_when_summary_lacks_referenced_sheet(tmp_path: Path) -> None:
    """汇总表**缺**日报表引用的表 ⇒ 不兼容（刷新后封面必 #REF! ⇒ 判据前提不成立）。"""
    daily = _make_daily(tmp_path / "日报表.xlsm", link2_target="汇总表.xlsm",
                        link2_sheets=["垂直位移", "水平位移"])
    tpl = _make_summary(tmp_path / "汇总表.xlsm",
                        ["地表垂直位移", "墙顶垂直位移", "_WeatherConfig"])
    rep = dl.link_compatible(str(daily), str(tpl))
    assert not rep["ok"], "必须判不兼容：%r" % (rep,)
    assert rep["missing"] == ["垂直位移", "水平位移"], "缺哪几张要如实报：%r" % (rep,)


def test_broken_link_cache_does_not_break_compatibility(tmp_path: Path) -> None:
    """断链（``xlPathMissing``，如"动态图标"）的缓存名**不得**参与兼容性判据。

    否则一条本来就失效的图标引用会把"其实兼容"的夹具对误判成不兼容
    （实测：仓内 UAT 生产对就因为"动态图标"被误判过一轮）。
    """
    daily = tmp_path / "日报表.xlsm"
    _make_daily(daily, link2_target="汇总表.xlsm", link2_sheets=["垂直位移"])
    # 给断链那条补上缓存名（模拟"动态图标"那条外链的缓存）
    with zipfile.ZipFile(daily, "a") as zf:
        zf.writestr("xl/externalLinks/externalLink1.xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<externalLink xmlns="http://schemas.openxmlformats.org/'
                    'spreadsheetml/2006/main"><externalBook>'
                    '<sheetName val="动态图标"/></externalBook></externalLink>')
    tpl = _make_summary(tmp_path / "汇总表.xlsm", ["垂直位移", "水平位移"])
    rep = dl.link_compatible(str(daily), str(tpl))
    assert rep["ok"], "断链的缓存名不应参与判据：%r" % (rep,)
    assert "动态图标" not in rep["need"], "断链的表名不该出现在需求里：%r" % (rep,)


def test_workbook_sheet_names_reads_real_workbook() -> None:
    """能读出真实工作簿的工作表名（兜底模板：10 张监测表 + 天气配置）。"""
    root = Path(__file__).resolve().parents[1]
    tpl = root / "data" / "templates" / "模板.xlsm"
    if not tpl.exists():
        pytest.skip("仓库兜底模板不在场（data/ 不入仓）")
    names = dl.workbook_sheet_names(str(tpl))
    assert "地表垂直位移" in names, "读不到兜底模板的工作表：%r" % (names,)
    assert "垂直位移" not in names, \
        "兜底模板**没有**日报表封面引用的『垂直位移』表 ⇒ 内容级判据前提不成立"


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
