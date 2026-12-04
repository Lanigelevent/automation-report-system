# -*- coding: utf-8 -*-
r"""真机夹具的**唯一命名** + 外链重定向（``tests/_e2e_fixture.py``）—— 行为守卫。

为什么要有这一层（2026-10-23 · 测试者审查 F4 的**预防层**）
----------------------------------------------------------
AGENTS.md 明文红线：**同名文件不能同时打开 —— 会导致 WPS 报错**。
真机套件的副本历来都叫**同一个 basename**（``汇总表.xlsm`` / ``日报表.xlsm``），
只是躺在各自 ``mkdtemp`` 出来的不同目录里 ⇒ 上一套的 WPS 实例还开着同名簿时，
本套再开同名文件就撞名 ⇒ COM 永久阻塞 ⇒ 整批一路挂到超时上限；
生产侧的「同名闸」也会把它变成一条**与真实原因无关**的报错。

⇒ 治本的办法是**根本不同名**：每个副本都带唯一文件名。
⇒ 但改名会**打断日报表外链** ⇒ 内容级判据会**假红** ⇒ 必须**跟着重定向**。

判别力（每条都要能"打坏它必红"，共 **20 条**）
----------------------------------------------
  ① 两次造夹具 ⇒ 文件名**互不相同**（否则预防层等于没做）
  ② 副本名**不等于**原名；扩展名**保留**（.xlsm 改了类型就变了）
  ③ 标签里的非法字符被规整；超长名被截断；保留设备名的**词干**被转义
  ④ 外链被重定向到**本次副本** ⇒ 内容级判据的前提成立
     （默认**不**重定向 ⇒ 保持现状行为；仓内兜底对链接不兼容 ⇒ 活链会让封面 #REF!）
  ⑤ ⚠ **反向用例语义**：把副本改名 ⇒ 外链**断链**（解析到的文件已不存在）
     ⇒ "改名 ⇒ 断链"这一事实**照旧复现**（若被顺手修好 ⇒ 判据假绿）
  ⑥ **规范名冻结**：改名后 ``tpl_name`` 仍指向原规范名
  ⑦ 断链（``xlPathMissing``，"动态图标"）⇒ **逐字节**不被改写
  ⑧ 重定向不到（外链指向真实存在的别的文件）⇒ **如实上报**（不静默当已对齐）
  ⑨ **源文件绝不改动**（只读复制 ⇒ 不污染基准）
  ⑩ 没有日报表时也造得出（只要汇总表的套件也能用）；源文件不在场 ⇒ **响亮报错**
  ⑪ **真机套件真实代码路径**（``verify_rounds_spec.prepare``，零 COM）两条：
     规范名**不跟着改名走** + 改名后外链**仍然断**
  ⑫ 批次**收尾清扫**的安全边界：只删本仓前缀 / 只删目录（同名**文件**跳过）/
     只发生在传入的根里 / 删不掉**如实计数**（不谎报已清干净）
  ⑬ **失败套件保留现场**（§172 · `keep_since`）：本轮造的保留且**路径原样列出** ‖
     批次之前的遗留照删（保留窗口 = 一轮，不许滚雪球）‖ 不传时行为**逐字不变** ‖
     非本仓前缀**永不进射程**（保留线只收窄、不放大）
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
import time
import zipfile
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_HERE = Path(__file__).resolve().parent
for _p in (_ROOT, _ROOT / "src", _HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _e2e_fixture as fx  # noqa: E402

_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPE_LINK = ("http://schemas.openxmlformats.org/officeDocument/2006/"
              "relationships/externalLinkPath")
_TYPE_MISSING = ("http://schemas.microsoft.com/office/2006/relationships/"
                 "xlExternalLinkPath/xlPathMissing")


def _rels(*rels: str) -> str:
    """拼一个 rels 文件内容。"""
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="%s">%s</Relationships>' % (_NS, "".join(rels)))


def _rel(rid: str, typ: str, target: str) -> str:
    """一条外部关系（``TargetMode="External"``）。"""
    return ('<Relationship Id="%s" Type="%s" Target="%s" TargetMode="External"/>'
            % (rid, typ, target))


def _make_daily(path: Path, *, link2_target: str,
                link1_target: str = "动态图标") -> Path:
    """造一份"日报表"zip：外链1 = 断链（动态图标），外链2 = 待重定向的汇总表外链。"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
                    'content-types"/>')
        zf.writestr("xl/workbook.xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<workbook xmlns="http://schemas.openxmlformats.org/'
                    'spreadsheetml/2006/main"/>')
        zf.writestr("xl/externalLinks/_rels/externalLink1.xml.rels",
                    _rels(_rel("rId1", _TYPE_MISSING, link1_target)))
        zf.writestr("xl/externalLinks/_rels/externalLink2.xml.rels",
                    _rels(_rel("rId1", _TYPE_LINK, link2_target)))
    return path


def _make_summary(path: Path) -> Path:
    """造一份"汇总表"zip（内容无所谓，这里只关心**文件**）。"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml",
                    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                    '<workbook xmlns="http://schemas.openxmlformats.org/'
                    'spreadsheetml/2006/main"><sheet name="垂直位移"/></workbook>')
    return path


def _sha(path: str | Path) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _pair(tmp_path: Path, tag: str = "guard", *, daily_target: str | None = None):
    """造一对源文件（汇总表 + 带陈旧外链的日报表），返回 (src_tpl, src_daily)。"""
    src_tpl = _make_summary(tmp_path / "汇总表.xlsm")
    src_daily = _make_daily(tmp_path / "日报表.xlsm",
                            link2_target=daily_target if daily_target is not None
                            else "一区二段缓冲区附属三号出入口汇总表.xlsm")
    return src_tpl, src_daily


# --------------------------------------------------------------------------- #
# ① 唯一命名（预防层的本体）
# --------------------------------------------------------------------------- #
def test_two_pairs_get_different_names(tmp_path: Path) -> None:
    """两次造夹具 ⇒ 汇总表/日报表文件名**互不相同**（否则预防层等于没做）。"""
    src_tpl, src_daily = _pair(tmp_path)
    a = fx.make_pair(str(src_tpl), str(src_daily), "same")
    b = fx.make_pair(str(src_tpl), str(src_daily), "same")
    assert os.path.basename(a.tpl) != os.path.basename(b.tpl), \
        "两次造夹具的汇总表副本同名 ⇒ WPS 会当成同名文档 ⇒ 冲突照旧"
    assert os.path.basename(a.daily) != os.path.basename(b.daily), \
        "两次造夹件的日报表副本同名 ⇒ 同上"


def test_copy_name_differs_from_source_name(tmp_path: Path) -> None:
    """副本名**不得**等于原名（否则还是"同名同目录"的老问题）。"""
    src_tpl, src_daily = _pair(tmp_path)
    pair = fx.make_pair(str(src_tpl), str(src_daily), "guard")
    assert os.path.basename(pair.tpl) != "汇总表.xlsm", \
        "副本沿用原名 ⇒ 与其它套件的副本同名 ⇒ 预防层失效：%r" % (pair.tpl,)
    assert os.path.basename(pair.daily) != "日报表.xlsm", \
        "日报表副本沿用原名 ⇒ 预防层失效：%r" % (pair.daily,)


def test_extension_is_preserved(tmp_path: Path) -> None:
    """扩展名必须保留（``.xlsm`` 改成别的 ⇒ 宏与格式行为都变了）。"""
    src_tpl = _make_summary(tmp_path / "汇总表.xlsm")
    name = fx.unique_filename("汇总表.xlsm", "guard")
    assert name.endswith(".xlsm"), name
    assert fx.unique_filename("表.xlsx", "guard").endswith(".xlsx")


def test_tag_with_illegal_chars_is_sanitized() -> None:
    """标签里的非法字符必须被规整（否则 Windows 根本建不出这个文件）。"""
    name = fx.unique_filename("汇总表.xlsm", r'a/b:c*d?e"f<g>h|i')
    for bad in '<>:"/\\|?*':
        assert bad not in name, "非法字符 %r 留在文件名里：%r" % (bad, name)


def test_overlong_name_is_truncated() -> None:
    """超长原名必须被截断（撞 260 全路径上限 ⇒ 建不出文件）。"""
    name = fx.unique_filename("汇" * 300 + ".xlsm", "guard")
    assert len(name) <= fx.MAX_NAME_LEN, len(name)
    assert name.endswith(".xlsm"), name


def test_reserved_device_name_is_escaped() -> None:
    """``CON``/``NUL`` 这类**保留设备名**的词干必须被转义。

    ⚠ 判据取"名字里**分隔符之前**的那一段"（= 词干），不是整名：
    实测本机 ``CON__guard_x.xlsm`` **能正常建文件**（唯一后缀已经让它不再是
    设备名），所以"整名不是设备名"这条判据**恒绿**（打坏了也判不出来）。
    ⇒ 真正要守的是**词干**没被绕过去：词干若仍是 ``CON``，说明这条防线
    被跳过了（换台机器/换个后缀策略就会撞上）。
    """
    for base in ("CON.xlsm", "NUL.xlsm", "com1.xlsm"):
        name = fx.unique_filename(base, "guard")
        stem = name.split(fx.UNIQUE_SEP)[0].upper()
        assert stem not in fx._RESERVED, \
            "保留设备名未被转义（词干=%r，名字=%r）" % (stem, name)


# --------------------------------------------------------------------------- #
# ② 外链必须跟着改名（否则改出新的假红）
# --------------------------------------------------------------------------- #
def test_link_is_repointed_to_this_copy(tmp_path: Path) -> None:
    """日报表外链必须**解析到本次副本**（否则 PDF 封面停在旧值 ⇒ 内容级判据假红）。"""
    src_tpl, src_daily = _pair(tmp_path)
    pair = fx.make_pair(str(src_tpl), str(src_daily), "guard", repoint=True)
    assert pair.link_count >= 1, "日报表压根没有工作簿外链 ⇒ 判据无从谈起：%r" % (pair,)
    assert pair.aligned, "外链没解析到副本：%r" % (pair.bad_links,)
    assert fx.link_points_to(pair.daily, pair.tpl)


def test_default_does_not_repoint(tmp_path: Path) -> None:
    """默认**不**重定向（= 保持现状行为）。

    理由：仓内兜底对（模板.xlsm + 日报表.xlsm）**链接不兼容** ⇒ 顺手接上活链
    ⇒ WPS 刷新后封面必然 ``#REF!`` ⇒ 日报表被写坏（脏数据）。
    ⇒ 需要内容级对齐的套件**显式**传 ``repoint=True``。
    """
    src_tpl, src_daily = _pair(tmp_path)
    pair = fx.make_pair(str(src_tpl), str(src_daily), "guard")
    assert pair.repoint == {}, "默认不该做重定向：%r" % (pair.repoint,)
    assert not pair.aligned, "默认不重定向 ⇒ 外链仍指着旧名 ⇒ 必须**如实报未对齐**"
    assert pair.bad_links, "未对齐必须指名道姓报出来"


def test_renaming_the_copy_breaks_the_link(tmp_path: Path) -> None:
    """⚠ **反向用例语义**：把副本改名 ⇒ 外链**断链**（解析到的文件不存在）。

    这条是本层最容易写坏的地方：若重定向目标取"副本的**当前**名"，
    改名之后会被**顺手修好** ⇒ 反向对照被**中和** ⇒ 判据假绿。
    """
    src_tpl, src_daily = _pair(tmp_path)
    pair = fx.make_pair(str(src_tpl), str(src_daily), "guard", repoint=True)
    renamed = os.path.join(pair.work, "换名汇总表.xlsm")
    os.replace(pair.tpl, renamed)
    assert not fx.link_points_to(pair.daily, renamed), \
        "改名后外链居然还指着它 ⇒ 反向用例被中和 ⇒ 判据假绿"
    assert fx.broken_links(pair.daily), \
        "改名后外链解析到的文件已不存在 ⇒ 断链这一事实**必须**复现"
    assert pair.bad_links, "改名后必须**如实报出**未对齐的外链"


def test_canonical_name_is_frozen(tmp_path: Path) -> None:
    """**规范名**在创建时冻结：改名后 ``tpl_name`` 仍指原规范名。

    ⇒ 调用方（反向用例）可以放心改名，而外链目标不被"跟着修好"。
    """
    src_tpl, src_daily = _pair(tmp_path)
    pair = fx.make_pair(str(src_tpl), str(src_daily), "guard")
    frozen = pair.tpl_name
    os.replace(pair.tpl, os.path.join(pair.work, "换名汇总表.xlsm"))
    assert pair.tpl_name == frozen, "规范名被改名带跑了 ⇒ 反向用例会失去断链事实"


def test_broken_link_entry_is_never_rewritten(tmp_path: Path) -> None:
    """``xlPathMissing``（"动态图标"断链）必须**逐字节**保持原样。"""
    src_tpl, src_daily = _pair(tmp_path)
    before = zipfile.ZipFile(str(src_daily)).read(
        "xl/externalLinks/_rels/externalLink1.xml.rels")
    pair = fx.make_pair(str(src_tpl), str(src_daily), "guard")
    after = zipfile.ZipFile(pair.daily).read(
        "xl/externalLinks/_rels/externalLink1.xml.rels")
    assert after == before, "断链那条被改写了 ⇒ 把『缺图标』伪装成『有图标』"


def test_unaligned_link_is_reported_not_silently_accepted(tmp_path: Path) -> None:
    """外链指向**真实存在**的别的文件 ⇒ 绝不劫持，但必须**如实上报**未对齐。"""
    other = tmp_path / "别的目录的汇总表.xlsm"
    _make_summary(other)
    h_other = _sha(other)
    src_tpl, src_daily = _pair(tmp_path, daily_target=str(other))
    pair = fx.make_pair(str(src_tpl), str(src_daily), "guard")
    assert not pair.aligned, "外链没解析到副本却报『已对齐』⇒ 静默假绿"
    assert pair.bad_links, "未对齐必须**指名道姓**报出来"
    assert _sha(other) == h_other, "别人的文件被改动了 ⇒ 绝不能劫持"
    with zipfile.ZipFile(pair.daily) as zf:
        rels = zf.read("xl/externalLinks/_rels/externalLink2.xml.rels").decode("utf-8")
    assert str(other) in rels, "真实存在的别的文件被劫持了：%r" % rels


def test_source_files_are_not_modified(tmp_path: Path) -> None:
    """**源文件绝不改动**（只读复制 ⇒ 夹具跑坏了也不污染基准）。"""
    src_tpl, src_daily = _pair(tmp_path)
    h_tpl, h_daily = _sha(src_tpl), _sha(src_daily)
    fx.make_pair(str(src_tpl), str(src_daily), "guard")
    assert _sha(src_tpl) == h_tpl, "源汇总表被改了"
    assert _sha(src_daily) == h_daily, "源日报表被改了（外链重定向只能改**副本**）"


def test_pair_without_daily_is_allowed(tmp_path: Path) -> None:
    """只要汇总表的套件也能用（``src_daily=None``）。"""
    src_tpl = _make_summary(tmp_path / "汇总表.xlsm")
    pair = fx.make_pair(str(src_tpl), None, "guard")
    assert pair.daily == "" and pair.daily_name == ""
    assert pair.link_count == 0 and pair.aligned
    assert os.path.exists(pair.tpl)


def test_missing_source_raises(tmp_path: Path) -> None:
    """源文件不在场 ⇒ **响亮报错**（不得静默造出一个空夹具）。"""
    with pytest.raises(FileNotFoundError):
        fx.make_pair(str(tmp_path / "没有这个.xlsm"), None, "guard")


def test_unique_path_gives_different_names_and_copies_nothing(tmp_path: Path) -> None:
    """``unique_path``：**只给唯一路径、不复制**（供"稍后才复制"的套件用）。

    ⇒ 两条性质：① 两次调用给出的路径**互不相同**；
    ② **不落文件**（目录里不应凭空出现那个工作簿）。
    """
    a = fx.unique_path(str(tmp_path), "开开关_汇总表.xlsm", "sw_on")
    b = fx.unique_path(str(tmp_path), "开开关_汇总表.xlsm", "sw_off")
    assert a != b, "两次 unique_path 给出了同一个路径 ⇒ 副本会同名 ⇒ 撞名"
    assert not os.path.exists(a), "unique_path **不得**复制文件（复制是套件自己的事）"
    assert os.path.basename(a).endswith(".xlsm"), a


# --------------------------------------------------------------------------- #
# ③ 真机套件的**真实代码路径**（``verify_rounds_spec.prepare``）
#    —— 上面几条守的是助手本身；这一段守的是**真机套件怎么用它**
# --------------------------------------------------------------------------- #
def _uat_pair() -> tuple[str, str] | None:
    """仓内 UAT 生产对（链接兼容 ✓）；不在场 ⇒ 返回 None（显式跳过）。"""
    root = Path(__file__).resolve().parents[1]
    tpl = root / "data" / "_uat_user" / "汇总表.xlsm"
    daily = root / "data" / "_uat_user" / "日报表.xlsm"
    if not (tpl.exists() and daily.exists()):
        return None
    return str(tpl), str(daily)


def test_real_prepare_returns_a_frozen_canonical_name() -> None:
    """真机套件的 ``prepare()`` 必须交出**冻结的规范名**（不是改名后的名字）。

    为什么这条要紧：反向用例 N 故意把汇总表副本改名。若 ``prepare()`` 交出的是
    改名后的名字，外链就会**跟着改名走** ⇒ "改名 ⇒ 断链"不复现 ⇒ 反向对照被
    **中和** ⇒ 判据假绿（比假红更难查）。
    """
    pair = _uat_pair()
    if pair is None:
        pytest.skip("仓内 UAT 生产对不在场（data/ 不入仓）")
    import verify_rounds_spec as V

    _work, tpl, _daily, canon = V.prepare(pair[0], pair[1], "GUARD",
                                          tpl_basename="换名汇总表.xlsm")
    assert canon != os.path.basename(tpl), \
        "规范名跟着改名走了 ⇒ 反向用例会被顺手修好 ⇒ 判据假绿"
    assert canon.endswith(".xlsm") and "换名汇总表" not in canon


def test_real_prepare_reverse_case_keeps_the_link_broken() -> None:
    """真机套件的反向用例：改名后外链**必须仍然断**（内容级判据得红）。"""
    pair = _uat_pair()
    if pair is None:
        pytest.skip("仓内 UAT 生产对不在场（data/ 不入仓）")
    import verify_rounds_spec as V

    work, tpl, daily, canon = V.prepare(pair[0], pair[1], "GUARDN",
                                        tpl_basename="换名汇总表.xlsm")
    V.align_daily_links(daily=daily, tpl=tpl, tag="GUARDN", target_name=canon,
                        allow_changelink=False)
    assert not fx.link_points_to(daily, tpl), \
        "改名后外链竟仍指着它 ⇒ 反向用例被中和 ⇒ 判据假绿"
    assert fx.broken_links(daily), \
        "改名后外链解析到的文件不存在 ⇒ 断链事实必须复现（否则内容级判据假绿）"
    shutil.rmtree(work, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 夹具工作目录的**收尾清理**（2026-10-24 · F8 轮）
# --------------------------------------------------------------------------- #
# 为什么补这一组：真机夹具的工作目录（``tempfile.mkdtemp(prefix="_e2e_")``）
# **历来从不清理** ⇒ 实测 %TEMP% 里堆积 1163 个目录 / 687 MB ⇒ 清理机制
# 本身也必须**有守卫**：否则它悄悄失效 ⇒ 堆积悄悄回来 ⇒ 没人知道。
#
# ⚠ 判据必须钉住**安全边界**（只删本仓前缀、只删目录、不删临时目录本身）——
#    这是「会删文件」的代码 ⇒ 边界判据比"删得掉"更关键。


def test_cleanup_removes_only_prefixed_workdirs(tmp_path) -> None:
    """只删**本仓前缀**的目录；同级的其它目录**一个都不许动**。"""
    root = tmp_path / "temp"
    root.mkdir()
    (root / (fx.WORKDIR_PREFIX + "abc123")).mkdir()
    (root / (fx.WORKDIR_PREFIX + "def456")).mkdir()
    keep_dir = root / "别的程序的东西"
    keep_dir.mkdir()
    (keep_dir / "重要文件.txt").write_text("不要动我", encoding="utf-8")
    keep_file = root / (fx.WORKDIR_PREFIX + "是个文件不是目录")
    keep_file.write_text("也不是夹具目录", encoding="utf-8")

    res = fx.cleanup_temp_workdirs(temp_root=str(root))

    assert res["removed"] == 2, res
    assert res["failed"] == 0, res
    assert res["skipped"] == 1, "同名**文件**不是工作目录 ⇒ 必须跳过而非误删"
    assert not (root / (fx.WORKDIR_PREFIX + "abc123")).exists()
    assert not (root / (fx.WORKDIR_PREFIX + "def456")).exists()
    assert keep_dir.exists() and (keep_dir / "重要文件.txt").exists(), \
        "非本仓前缀的目录绝不许被删"
    assert keep_file.exists(), "非目录条目绝不许被删"
    assert root.exists(), "临时目录**本身**绝不许被删"


def test_cleanup_only_touches_the_given_root(tmp_path) -> None:
    """清理**只发生在传入的根目录下**（绝不会跑到别处去）。"""
    root = tmp_path / "temp"
    root.mkdir()
    (root / (fx.WORKDIR_PREFIX + "in_root")).mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / (fx.WORKDIR_PREFIX + "not_in_root")).mkdir()

    res = fx.cleanup_temp_workdirs(temp_root=str(root))

    assert res["removed"] == 1, res
    assert (outside / (fx.WORKDIR_PREFIX + "not_in_root")).exists(), \
        "根目录之外的同名目录绝不许被删"


def test_cleanup_reports_unremovable_instead_of_claiming_clean(tmp_path) -> None:
    """删不掉（被占用）的目录必须**如实计数**（``failed``）⇒ 不得谎报"已清干净"。"""
    root = tmp_path / "temp"
    root.mkdir()
    locked = root / (fx.WORKDIR_PREFIX + "locked")
    locked.mkdir()
    (locked / "占用.bin").write_bytes(b"x")

    # 模拟"删不掉"：把 rmtree 换成抛错
    def _boom(path):
        raise OSError("文件被另一个进程占用")

    orig_rmtree = fx.shutil.rmtree
    fx.shutil.rmtree = _boom
    try:
        res = fx.cleanup_temp_workdirs(temp_root=str(root))
    finally:
        fx.shutil.rmtree = orig_rmtree

    assert res["removed"] == 0, res
    assert res["failed"] == 1, "删不掉必须计入 failed（否则堆积会被误当成已解决）"
    assert locked.exists(), "删不掉时目录必须还在（不许半删）"


def test_workdir_prefix_is_the_single_source(tmp_path) -> None:
    """造目录与清目录**用同一个前缀常量** ⇒ 不会出现"造得出来、清不掉"。"""
    assert fx.WORKDIR_PREFIX == "_e2e_"
    work = tmp_path / (fx.WORKDIR_PREFIX + "sso")
    work.mkdir()
    res = fx.cleanup_temp_workdirs(temp_root=str(tmp_path))
    assert res["removed"] == 1, res


# --------------------------------------------------------------------------- #
# 失败套件**保留现场**（§172 · `keep_since`）
#
# 为什么这三条必须存在：§170 实测「真机套件判红 ⇒ 它的工作目录被同一批次的收尾清扫一并删掉」
# ⇒ 事后取证无从下手。保留语义必须**可判**，不能是口头纪律。
# --------------------------------------------------------------------------- #


def _mk_work(root, name, mtime):
    """造一个夹具前缀目录并把 mtime 钉到给定时刻（**不靠 sleep**，时间必须可注入）。"""
    d = root / (fx.WORKDIR_PREFIX + name)
    d.mkdir()
    (d / "副本.xlsm").write_bytes(b"x")
    os.utime(d, (mtime, mtime))
    return d


def test_keep_since_preserves_this_runs_workdirs_but_not_old_ones(tmp_path) -> None:
    """`keep_since` = 批次开始时刻 ⇒ **本轮造的**保留（取证用）、**上一轮遗留的**照删（不堆积）。"""
    root = tmp_path / "temp"
    root.mkdir()
    now = time.time()
    old = _mk_work(root, "上一轮遗留", now - 3600)
    fresh = _mk_work(root, "本轮造的", now)

    res = fx.cleanup_temp_workdirs(temp_root=str(root), keep_since=now - 2.0)

    assert not old.exists(), "批次之前的遗留目录仍须清掉（保留窗口只有一轮，不许滚雪球）"
    assert fresh.exists(), "本轮造的目录是失败现场的取证材料 ⇒ 这一轮绝不许删"
    assert res["removed"] == 1 and res["kept"] == 1, res
    assert res["kept_paths"] == [str(fresh)], "保留清单必须把路径**原样列出来**，否则人找不到现场"


def test_keep_since_default_none_keeps_old_behavior(tmp_path) -> None:
    """不传 `keep_since` ⇒ 行为与今天逐字一致（新参数**只收窄**，不许放大删除面也不许改变默认）。"""
    root = tmp_path / "temp"
    root.mkdir()
    now = time.time()
    fresh = _mk_work(root, "本轮造的", now)

    res = fx.cleanup_temp_workdirs(temp_root=str(root))

    assert res["removed"] == 1 and res["kept"] == 0, res
    assert res["kept_paths"] == [], res
    assert not fresh.exists(), "全绿的批次照旧全清（保留只由调用方按『有失败』显式触发）"


def test_keep_since_never_touches_foreign_names(tmp_path) -> None:
    """保留线**不扩大射程**：非本仓前缀的目录即使在窗口内也既不被删、也不进保留清单。"""
    root = tmp_path / "temp"
    root.mkdir()
    now = time.time()
    foreign = root / "别人的程序"
    foreign.mkdir()
    (foreign / "重要.txt").write_text("别动", encoding="utf-8")
    os.utime(foreign, (now, now))

    res = fx.cleanup_temp_workdirs(temp_root=str(root), keep_since=now - 2.0)

    assert foreign.exists() and (foreign / "重要.txt").exists(), "非本仓前缀永不进射程"
    assert res["kept"] == 0 and res["kept_paths"] == [], "保留清单只统计本仓前缀的夹具工作目录"


# --------------------------------------------------------------------------- #
# 子进程入口（`run_all_tests.run_one()` 以子进程跑本脚本并取退出码）
# ⚠ 缺这段 = 主套件里本套件**零输出** ⇒ 被判 EMPTY（红）。
# --------------------------------------------------------------------------- #
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))