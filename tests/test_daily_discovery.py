# -*- coding: utf-8 -*-
"""日报表的**内容级识别**（外链指向）—— core 侧行为守卫（2026-10-24 · §八 P3）。

补的是什么缺口
----------------
FR-01 原先规定日报表**只能按文件名**发现（含「日报表/日报」）⇒ 用户把日报表
叫成「监测周报.xlsm」就**永远扫不到**（真实用户审查 F7）。

⇒ 本轮给日报表加了**第二条发现依据**：日报表 = **含指向汇总表的外链**的工作簿。
判据落在 core（``module_autofill.link_target_names`` / ``points_to_any``），
因为**外链解析的单一事实源**本来就在那里。

为什么这条判据**不会**把汇总表误判成日报表
----------------------------------------------
红线（FR-01）：**绝不可误填为汇总表** —— 误配会让 run_core 把汇总表当日报表
联动 ⇒ 后果是**数据错位**。

日报表**指向**汇总表（外链），而汇总表**不指向自己** ⇒ 「外链目标里有汇总表的
文件名」在**构造上**就排除了汇总表本身。

本套件的判别力（每条都能"打坏必红"）
------------------------------------
  ① 外链 Target 取**文件名**（外链常是绝对路径、甚至指向别的机器 ⇒ 按全路径比必落空）
  ② `points_to_any` 按文件名匹配 ⇒ 跨机器的绝对路径**照样命中**
  ③ **不是 zip** 的文件（占位/损坏）⇒ 判不了 ⇒ 返回空列表且**不抛错**
     （判据是「有外链才算日报表」⇒ 判不了就不算 ⇒ 宁可漏认，不误认）
  ④ 外链序号取自 `externalLinkN.xml` ⇒ 公式里的 `[N]` 对得上
  ⑤ ⚠ **重复实现已收敛**：``chart_rows`` 与 ``module_autofill`` 曾各有一份
     **同名同逻辑**的 ``_summary_link_index`` ⇒ 改一处忘另一处 ⇒ 判断悄悄分叉
     （本仓反复在治的重复实现病）⇒ 现在**必须是同一个函数对象**
"""
from __future__ import annotations

import os
import sys
import zipfile

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import chart_rows, module_autofill  # noqa: E402

_RELS_TMPL = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLinkPath" '
    'Target="%s" TargetMode="External"/></Relationships>'
)


def _make_xlsm_with_links(path, targets):
    """造一个**只含外链 rels**的最小 xlsm（够 core 读外链即可，纯 zip）。"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<?xml version='1.0'?><Types/>")
        zf.writestr("xl/workbook.xml", "<?xml version='1.0'?><workbook/>")
        for i, t in enumerate(targets, start=1):
            zf.writestr("xl/externalLinks/_rels/externalLink%d.xml.rels" % i,
                        _RELS_TMPL % t)
    return str(path)


def test_link_target_names_returns_basenames(tmp_path):
    """外链 Target 取**文件名**（绝对路径也要能取出 basename）。"""
    p = tmp_path / "周报.xlsm"
    _make_xlsm_with_links(p, ["C:\\Users\\某人\\南京基坑汇总表.xlsm"])
    assert module_autofill.link_target_names(str(p)) == ["南京基坑汇总表.xlsm"]


def test_points_to_any_matches_across_machines(tmp_path):
    """外链指向**别的机器**的绝对路径 ⇒ 按文件名**照样命中**（按全路径比必然落空）。"""
    p = tmp_path / "周报.xlsm"
    _make_xlsm_with_links(p, ["D:\\别人的电脑\\南京基坑汇总表.xlsm"])
    assert module_autofill.points_to_any(str(p), {"南京基坑汇总表.xlsm"}) is True
    assert module_autofill.points_to_any(str(p), {"别的表.xlsm"}) is False


def test_non_zip_file_is_not_an_error(tmp_path):
    """**不是 zip** 的文件（占位/损坏）⇒ 返回空列表且**不抛错**（判不了就不算）。"""
    p = tmp_path / "占位.xlsm"
    p.write_bytes(b"placeholder")
    assert module_autofill.link_target_names(str(p)) == []
    assert module_autofill.points_to_any(str(p), {"任意.xlsm"}) is False


def test_external_link_index_matches_formula_bracket(tmp_path):
    """外链**序号**取自 ``externalLinkN.xml`` ⇒ 公式里的 ``[N]`` 对得上。"""
    p = tmp_path / "周报.xlsm"
    _make_xlsm_with_links(p, ["无关.xlsm", "南京基坑汇总表.xlsm"])
    _infos, dblobs = module_autofill._read_entries(str(p))
    assert module_autofill._summary_link_index(dblobs, "南京基坑汇总表.xlsm") == 2
    assert module_autofill._summary_link_index(dblobs, "不存在的表.xlsm") is None


def test_link_parsing_has_a_single_implementation():
    """⚠ **重复实现已收敛**：两个模块的判定函数**必须是同一个对象**。

    此前 `chart_rows.py` 与 `module_autofill.py` 各有一份**同名同逻辑**的
    `_summary_link_index` ⇒ 改一处忘另一处 ⇒ 两边对"哪个外链指向汇总表"
    的判断可能悄悄分叉（本仓反复在治的重复实现病，§86 轮已在 COM 展平上治过同型）。
    """
    assert chart_rows._summary_link_index is module_autofill._summary_link_index, \
        "两份外链判定实现又分叉了 ⇒ 必须收敛到单一事实源"


def test_empty_name_set_never_matches(tmp_path):
    """空集合 ⇒ 恒不命中（免得"没有汇总表候选"时把任何文件都当成日报表）。"""
    p = tmp_path / "周报.xlsm"
    _make_xlsm_with_links(p, ["南京基坑汇总表.xlsm"])
    assert module_autofill.points_to_any(str(p), set()) is False
    assert module_autofill.points_to_any(str(p), []) is False


if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))
