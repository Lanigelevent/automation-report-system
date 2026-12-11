# -*- coding: utf-8 -*-
"""``core/backup.py`` 的**数据安全路径**补测（2026-10-22 · 覆盖率口径诚实化轮）。

为什么补这一块
--------------
2026-10-22 把覆盖率分母口径诚实化（取消 omit）后，实测暴露出一处**高风险盲区**：
``core/backup.py`` 真实覆盖率只有 **61.24%**，而缺口恰好落在**最要命的语义**上：

  · ``restore_from_backup``（**用备份覆盖汇总表**）—— 整个函数**零覆盖**；
  · ``undo_last_append``（**撤销上次追加**）—— 零覆盖；
  · ``backup_info`` / ``describe_backup``（**给用户看的备份摘要**）—— 零覆盖；
  · 「汇总表**被占用**时拒绝恢复」这道**防数据丢失**的闸门 —— 零覆盖。

这四条一旦坏掉，用户侧的表现是「**模板被悄悄覆盖**」或「**恢复到了错误的文件**」，
且**没有任何报错** ⇒ 比覆盖率数字难看得多的问题。

本套件把上述语义**逐条钉死**，全部**纯 CPU**（临时目录 + 假文件，不需要真机 WPS）。

⚠ 夹具一律用**生产命名**
------------------------
生产备份文件名由 ``core/macro_patch._backup_template_before_write`` 产出，形如
``<stem>.自动备份_<YYYYMMDD-HHMMSS-ffffff><ext>``（**stem 不带扩展名**，
扩展名只在末尾出现一次）。本套件曾误用 ``<stem>.xlsm.自动备份_...``（扩展名出现两次）
⇒ ``latest_auto_backup`` 的前缀匹配（``splitext(stem) + MARKER_AUTO``）认不出它，
用例红了却指向"实现坏了"。**夹具必须反映生产命名**，否则测的是想象中的世界。
"""
from __future__ import annotations

import datetime
import os
import sys
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

from monitor_tool.core import backup as bk  # noqa: E402
from monitor_tool.core import backup as bk_mod  # noqa: E402  （原子替换用例直接打桩其 shutil）

STEM = "汇总表"
TPL = STEM + ".xlsm"


def _mk(path: str, content: str = "x") -> str:
    """写一个文件（自动建目录），返回路径。"""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with Path(path).open("w", encoding="utf-8") as fh:
        fh.write(content)
    return path


def _stamp(dt: datetime.datetime) -> str:
    """备份文件名里的时间戳（与生产命名同源）。"""
    return dt.strftime("%Y%m%d-%H%M%S-%f")


def _bk_name(marker: str, stamp: str) -> str:
    """**生产**备份文件名：``<stem><marker><时间戳><ext>``（扩展名只在末尾一次）。"""
    return "%s%s%s.xlsm" % (STEM, marker, stamp)


def _mk_bk(backups_dir: str, marker: str, stamp: str, content: str = "b") -> str:
    """在 backups/ 里造一份受管备份，返回完整路径。"""
    return _mk(os.path.join(backups_dir, _bk_name(marker, stamp)), content)


def _mk_zip(path: str, token: str) -> str:
    """写一个**合法 zip**（``payload.txt`` 装 token），返回路径。

    【2026-12-11 · F1-3】恢复路径新增 zip 结构完整性校验 ⇒ 走恢复链的夹具
    必须是合法 zip；文本「内容」用 payload 承载，断言仍按内容语义比对。
    """
    import zipfile

    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("payload.txt", token)
    return path


def _zip_token(path: str) -> str:
    """读回 ``_mk_zip`` 写入的内容 token（恢复后按内容断言）。"""
    import zipfile

    with zipfile.ZipFile(path) as zf:
        return zf.read("payload.txt").decode("utf-8")


def _mk_zip_bk(backups_dir: str, marker: str, stamp: str, token: str) -> str:
    """在 backups/ 里造一份**合法 zip** 形态的受管备份。"""
    return _mk_zip(os.path.join(backups_dir, _bk_name(marker, stamp)), token)


# --------------------------------------------------------------------------- #
# list_backups：**只**列受管备份 —— 用户的其它 .xlsm 绝不能被当成备份
# --------------------------------------------------------------------------- #

def test_list_backups_only_managed(tmp_path):
    """非受管命名的 .xlsm（用户自己的文件）**绝不**被列出来。

    ⚠ 这是数据安全红线：把用户自己的文件当"备份"恢复 ⇒ 可能把模板覆盖成别的表。
    """
    tpl = str(tmp_path / TPL)
    d = os.path.join(str(tmp_path), "backups")
    managed = _mk_bk(d, bk.MARKER_AUTO, "20260901-143512-000001")
    _mk_bk(d, bk.MARKER_PRERUN, "20260901-140000-000002")
    _mk(os.path.join(d, "我自己的表.xlsm"))                 # ← 用户文件：不该被列
    _mk(os.path.join(d, "readme.txt"))                     # ← 非 xlsm：不该被列

    listed = bk.list_backups(tpl)
    names = sorted(os.path.basename(p) for p in listed)
    assert managed in listed, "受管的自动备份必须被列出"
    assert not any("我自己的表" in os.path.basename(p) for p in listed), \
        "用户的其它 .xlsm 绝不能被当成备份列出来：%s" % names
    assert not any(p.endswith(".txt") for p in listed), names


def test_list_backups_newest_first(tmp_path):
    """备份按**文件名倒序**（新 → 旧），不是 mtime（copy2 会把 mtime 改成复制时刻）。"""
    tpl = str(tmp_path / TPL)
    d = os.path.join(str(tmp_path), "backups")
    old = _mk_bk(d, bk.MARKER_AUTO, "20260901-100000-000001")
    new = _mk_bk(d, bk.MARKER_AUTO, "20260902-100000-000002")
    listed = bk.list_backups(tpl)
    assert listed.index(new) < listed.index(old), "必须新在前：%s" % listed


def test_list_backups_without_dir(tmp_path):
    """backups/ 目录不存在 ⇒ 空列表（**不是**异常）。"""
    assert bk.list_backups(str(tmp_path / TPL)) == []


def test_list_backups_ignores_directory_named_like_backup(tmp_path):
    """**目录**（不是文件）即使名字像备份也不列 —— 否则点"恢复"会对着目录报错。"""
    tpl = str(tmp_path / TPL)
    d = os.path.join(str(tmp_path), "backups")
    os.makedirs(os.path.join(d, _bk_name(bk.MARKER_AUTO, "20260901-143512-000001")))
    assert bk.list_backups(tpl) == []


def test_list_backups_survives_unreadable_dir(tmp_path, monkeypatch):
    """backups/ **读不动**（权限/句柄异常）⇒ 返回空列表，**不得**把异常抛给用户。"""
    tpl = str(tmp_path / TPL)
    d = os.path.join(str(tmp_path), "backups")
    _mk_bk(d, bk.MARKER_AUTO, "20260901-143512-000001")

    real_listdir = os.listdir

    def _boom(path):
        if os.path.basename(str(path)) == "backups":
            raise OSError("boom")
        return real_listdir(path)

    monkeypatch.setattr(os, "listdir", _boom)
    assert bk.list_backups(tpl) == []


def test_backup_dir_is_next_to_template(tmp_path):
    """备份目录 = 汇总表**同目录**下的 backups/（与写盘备份落点一致）。"""
    tpl = str(tmp_path / TPL)
    assert bk.backup_dir(tpl) == os.path.join(str(tmp_path), "backups")


# --------------------------------------------------------------------------- #
# latest_auto_backup：**只**认自动备份（不含预运行快照）
# --------------------------------------------------------------------------- #

def test_latest_auto_backup_excludes_prerun(tmp_path):
    """「撤销上次追加」的回退目标只认**自动备份**；预运行快照不算。"""
    tpl = str(tmp_path / TPL)
    d = os.path.join(str(tmp_path), "backups")
    auto = _mk_bk(d, bk.MARKER_AUTO, "20260901-100000-000001")
    _mk_bk(d, bk.MARKER_PRERUN, "20260902-200000-000002")   # 更新，但不该被选
    assert bk.latest_auto_backup(tpl) == auto


def test_latest_auto_backup_none(tmp_path):
    """没有自动备份 ⇒ None（调用方据此给"未找到任何自动备份"）。"""
    tpl = str(tmp_path / TPL)
    assert bk.latest_auto_backup(tpl) is None
    d = os.path.join(str(tmp_path), "backups")
    _mk_bk(d, bk.MARKER_PRERUN, "20260902-200000-000002")
    assert bk.latest_auto_backup(tpl) is None, "只有预运行快照时仍应是无"


def test_latest_auto_backup_survives_unreadable_dir(tmp_path, monkeypatch):
    """backups/ 读不动 ⇒ None（不得抛异常打断"撤销"入口）。"""
    tpl = str(tmp_path / TPL)
    d = os.path.join(str(tmp_path), "backups")
    _mk_bk(d, bk.MARKER_AUTO, "20260901-143512-000001")

    real_listdir = os.listdir

    def _boom(path):
        if os.path.basename(str(path)) == "backups":
            raise OSError("boom")
        return real_listdir(path)

    monkeypatch.setattr(os, "listdir", _boom)
    assert bk.latest_auto_backup(tpl) is None


# --------------------------------------------------------------------------- #
# parse_backup_stamp：名字怪**不得**成为拒绝恢复的理由
# --------------------------------------------------------------------------- #

def test_parse_backup_stamp_normal():
    """正常文件名 ⇒ 解析出时间。"""
    ts = bk.parse_backup_stamp("/x/汇总表.自动备份_20260901-143512-887431.xlsm")
    assert ts == datetime.datetime(2026, 9, 1, 14, 35, 12), ts


@pytest.mark.parametrize("name", [
    "汇总表.自动备份_不是时间戳.xlsm",
    "汇总表.自动备份_20261332-999999-1.xlsm",      # 非法日历日
    "汇总表.xlsm",
])
def test_parse_backup_stamp_unparsable_is_none(name):
    """解析不出 ⇒ None（调用方回退 mtime，**绝不**因为名字怪就拒绝恢复）。"""
    assert bk.parse_backup_stamp("/x/" + name) is None


# --------------------------------------------------------------------------- #
# backup_kind / source_name：**单一事实源**（2026-10-22 新增）
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name,expect", [
    ("汇总表.自动备份_20260901-143512-000001.xlsm", "写前自动备份"),
    ("汇总表.预运行_20260901-143512-000001.xlsm", "预运行快照"),
    ("汇总表.xlsm", "备份"),
    ("随便起的名字.xlsm", "备份"),
])
def test_backup_kind_three_states(name, expect):
    """类型只由**受管标记**决定；三档取值与 core 的登记一致。"""
    assert bk.backup_kind("/x/" + name) == expect


@pytest.mark.parametrize("name", [
    "汇总表.自动备份_20260901-143512-000001.xlsm",
    "汇总表.预运行_20260901-143512-000001.xlsm",
])
def test_source_name_strips_either_marker(name):
    """来源文件名 = 受管标记之前的那一段（**两种标记都要能切**）。"""
    assert bk.source_name("/x/" + name) == STEM
    assert bk.source_name("/x/" + name, with_ext=True) == TPL


def test_source_name_is_comparison_key_without_extension(tmp_path):
    """``backup_info["sourceName"]`` 是**比较键** ⇒ 不带扩展名。

    ⚠ 这是与 Web 端 ``tplops.list_backups`` 的**硬耦合**：那边用
    ``splitext(os.path.basename(template_path))[0]`` 与它比对来算 ``sameSource``。
    两处口径若不一致（一个带扩展名、一个不带）⇒ ``sameSource`` **恒为 False**
    ⇒ 前端把**每一份**备份都标成「来源不同」⇒ 用户被无谓地警告。
    """
    tpl = str(tmp_path / TPL)
    p = _mk_bk(os.path.join(str(tmp_path), "backups"), bk.MARKER_AUTO,
               "20260901-143512-000001")
    cur = os.path.splitext(os.path.basename(tpl))[0]
    assert bk.backup_info(p)["sourceName"] == cur, \
        "sourceName 必须与 tplops 的 cur 同口径（都是去扩展名的 stem）"


# --------------------------------------------------------------------------- #
# describe_backup / backup_info：给用户看的摘要 —— **不虚构**
# --------------------------------------------------------------------------- #

def test_describe_backup_empty():
    """空路径 ⇒ 「（无备份）」。"""
    assert bk.describe_backup("") == "（无备份）"


def test_describe_backup_contains_decidable_facts(tmp_path):
    """摘要必须含"来源文件 / 备份时间 / 距今 / 大小 / 类型"—— 缺了用户就是盲签破坏性操作。"""
    p = _mk(str(tmp_path / _bk_name(bk.MARKER_AUTO, _stamp(datetime.datetime.now()))),
            "x" * 2048)
    txt = bk.describe_backup(p)
    for frag in ("来源文件", "备份时间", "距今", "大小", "类型"):
        assert frag in txt, "摘要缺 %r：\n%s" % (frag, txt)
    assert TPL in txt, txt


@pytest.mark.parametrize("delta_secs,expect", [
    (5, "刚刚"),
    (5 * 60, "分钟前"),
    (3 * 3600, "小时前"),
    (2 * 86400, "天前"),
])
def test_describe_backup_age_branches(tmp_path, delta_secs, expect):
    """「距今」的四种档位都要说人话。"""
    when = datetime.datetime.now() - datetime.timedelta(seconds=delta_secs)
    p = _mk(str(tmp_path / _bk_name(bk.MARKER_AUTO, _stamp(when))))
    txt = bk.describe_backup(p)
    assert expect in txt, "「距今」应含 %r：\n%s" % (expect, txt)


def test_describe_backup_falls_back_to_mtime(tmp_path):
    """文件名里没有时间戳 ⇒ 回退到**文件 mtime**（不是丢弃这条信息）。"""
    p = _mk(str(tmp_path / ("%s%s非时间戳.xlsm" % (STEM, bk.MARKER_AUTO))))
    txt = bk.describe_backup(p)
    assert "备份时间" in txt, "应回退到 mtime：\n%s" % txt


def test_describe_backup_omits_unreadable_facts(tmp_path):
    """文件不存在 **且** 文件名里没有时间戳 ⇒ 取不到的就**省略**（**不虚构**）。"""
    txt = bk.describe_backup(str(tmp_path / ("%s%s非时间戳.xlsm" % (STEM, bk.MARKER_AUTO))))
    assert "来源文件" in txt
    assert "备份时间" not in txt, "取不到时间就不该出现该行：\n%s" % txt
    assert "大小" not in txt, "取不到大小就不该出现该行：\n%s" % txt


def test_describe_backup_prerun_shows_real_source_name(tmp_path):
    """预运行快照的「来源文件」必须是**真正的来源文件名**。

    ⚠ 2026-10-22 修掉的缺陷：此前只按 ``MARKER_AUTO`` 切分 ⇒ 预运行快照的
    「来源文件」显示成整串文件名（「汇总表.预运行_20261022-153432-768954」），
    根本不是来源文件名 —— 用户据此判断"这是哪张表的备份"时会被误导。
    """
    p = _mk(str(tmp_path / _bk_name(bk.MARKER_PRERUN, "20260901-143512-000001")))
    txt = bk.describe_backup(p)
    assert "来源文件：%s" % TPL in txt, txt
    assert "预运行_" not in txt.split("来源文件：")[1].split("\n")[0], \
        "来源文件里混进了备份自身的标记：\n%s" % txt


def test_describe_backup_prerun_kind(tmp_path):
    """预运行快照的「类型」必须是「预运行快照」（与 backup_info 同口径）。"""
    p = _mk(str(tmp_path / _bk_name(bk.MARKER_PRERUN, "20260901-143512-000001")))
    txt = bk.describe_backup(p)
    assert "类型：预运行快照" in txt, txt


def test_backup_info_structured_fields(tmp_path):
    """结构化摘要（供 JSON 接口）：kind 区分受管类型，sourceName 从标记前截取。"""
    p = _mk(str(tmp_path / _bk_name(bk.MARKER_AUTO, _stamp(datetime.datetime.now()))),
            "x" * 1024)
    info = bk.backup_info(p)
    assert info["name"] == os.path.basename(p)
    assert info["kind"] == "写前自动备份", info
    assert info["sourceName"] == STEM, info
    assert info["sizeMb"] and info["sizeMb"] > 0, info
    assert info["at"], info
    assert "来源文件" in info["describe"]


def test_backup_info_kind_prerun(tmp_path):
    """预运行快照的 kind 与自动备份不同。"""
    p = _mk(str(tmp_path / _bk_name(bk.MARKER_PRERUN, _stamp(datetime.datetime.now()))))
    assert bk.backup_info(p)["kind"] == "预运行快照"


def test_backup_info_unmanaged_kind_is_plain_backup(tmp_path):
    """**不受管**的文件不该被说成「预运行快照」（此前一律 else → 预运行快照）。"""
    p = _mk(str(tmp_path / "手工另存_不受管.xlsm"))
    assert bk.backup_info(p)["kind"] == "备份"


def test_backup_info_missing_file_has_no_facts(tmp_path):
    """文件不存在 **且** 文件名里没有时间戳 ⇒ at / sizeMb 都是 None（**不编造**）。"""
    info = bk.backup_info(str(tmp_path / ("%s%s非时间戳.xlsm" % (STEM, bk.MARKER_AUTO))))
    assert info["at"] is None, info
    assert info["sizeMb"] is None, info
    assert info["kind"] == "写前自动备份", info


# --------------------------------------------------------------------------- #
# restore_from_backup：**破坏性操作** ⇒ 逐条钉死
# --------------------------------------------------------------------------- #

def test_restore_missing_backup_raises(tmp_path):
    """备份不存在 ⇒ 明确报错（不是静默成功）。"""
    tpl = _mk(str(tmp_path / TPL), "current")
    with pytest.raises(FileNotFoundError) as ei:
        bk.restore_from_backup(tpl, str(tmp_path / "没有这个备份.xlsm"))
    assert "备份文件不存在" in str(ei.value), str(ei.value)


def test_restore_missing_template_raises(tmp_path):
    """汇总表本身不存在 ⇒ 明确报错。"""
    b = _mk_bk(os.path.join(str(tmp_path), "backups"), bk.MARKER_AUTO,
               "20260901-143512-000001")
    with pytest.raises(FileNotFoundError) as ei:
        bk.restore_from_backup(str(tmp_path / TPL), b)
    assert "汇总表不存在" in str(ei.value), str(ei.value)


def test_restore_refuses_when_template_locked(tmp_path, monkeypatch):
    """汇总表**被占用**（在 WPS 里开着且有未保存改动）⇒ **拒绝恢复**。

    ⚠ 这是防数据丢失的关键闸门：`shutil.copy2` 在共享句柄下会**成功** ⇒
    恢复会**静默覆盖** WPS 里尚未保存的改动。
    """
    from monitor_tool.core import common

    tpl = _mk(str(tmp_path / TPL), "current")
    d = os.path.join(str(tmp_path), "backups")
    b = _mk_bk(d, bk.MARKER_AUTO, "20260901-143512-000001", "backup")
    before = sorted(os.listdir(d))
    monkeypatch.setattr(common, "file_is_locked", lambda p: True)

    with pytest.raises(RuntimeError) as ei:
        bk.restore_from_backup(tpl, b)
    assert "请先关闭该文件后重试" in str(ei.value), str(ei.value)
    assert open(tpl, encoding="utf-8").read() == "current", "被占用时**绝不能**动文件"
    assert sorted(os.listdir(d)) == before, "被占用时**不得**留下任何备份副作用"


def test_restore_replaces_content_and_keeps_pre_backup(tmp_path):
    """正常恢复：内容被备份覆盖，且**恢复前的版本被另存一份**（可链式回退）。"""
    tpl = _mk_zip(str(tmp_path / TPL), "current-content")
    b = _mk_zip_bk(os.path.join(str(tmp_path), "backups"), bk.MARKER_AUTO,
                   "20260901-143512-000001", "backup-content")

    res = bk.restore_from_backup(tpl, b)

    assert _zip_token(tpl) == "backup-content", "恢复后内容应是备份内容"
    assert res["restored"] is True, res
    assert res["backup"] == os.path.basename(b), res
    pre = res["preBackup"]
    assert pre and os.path.isfile(pre), "恢复前必须另存一份：%r" % res
    assert _zip_token(pre) == "current-content", "preBackup 应是恢复前的内容"


# --------------------------------------------------------------------------- #
# undo_last_append：「撤销上次追加」= 取最新自动备份恢复
# --------------------------------------------------------------------------- #

def test_undo_last_append_restores_latest_auto_backup(tmp_path):
    """「撤销上次追加」= 取最新自动备份恢复（与历史恢复是同一个核心）。"""
    tpl = _mk_zip(str(tmp_path / TPL), "after-append")
    d = os.path.join(str(tmp_path), "backups")
    old = _mk_zip_bk(d, bk.MARKER_AUTO, "20260901-100000-000001", "old")
    new = _mk_zip_bk(d, bk.MARKER_AUTO, "20260902-100000-000002", "new")

    res = bk.undo_last_append(tpl)

    assert res["verb"] == "撤销", res
    assert res["backup"] == os.path.basename(new), res
    assert _zip_token(tpl) == "new", "应恢复到**最新**那份自动备份"
    assert os.path.isfile(old), "旧备份不应被删"


def test_undo_last_append_without_backup_raises(tmp_path):
    """没有自动备份 ⇒ 明确报错（**不**静默成功）。"""
    tpl = _mk(str(tmp_path / TPL), "x")
    with pytest.raises(FileNotFoundError) as ei:
        bk.undo_last_append(tpl)
    msg = str(ei.value)
    assert "未找到" in msg, msg
    # ⚠ 原话「（backups/ 为空）」在多数失败场景里是**错的**：backups/ 里可能
    # 躺着**别的表**的备份（用户给汇总表改过文件名就会这样）⇒ 报错必须提到这一种。
    assert "其它表" in msg, "报错必须点出'可能只有其它表的备份'这一真实场景：%s" % msg


# --------------------------------------------------------------------------- #
# restore_result_message：恢复完成后的**用户提示**（单一权威源）
# --------------------------------------------------------------------------- #

def test_restore_result_message_success_mentions_undo():
    """保全成功 ⇒ 明说"可再次撤销"。"""
    txt = bk.restore_result_message("汇总表.自动备份_20261022-153432-000001.xlsm")
    assert "可再次撤销" in txt, txt


def test_restore_result_message_failure_does_not_claim_undoable():
    """保全失败 ⇒ **绝不能**再说"可再次撤销"（2026-10-22 修掉的"说谎"缺陷）。

    ⚠ 桌面端此前**无条件**弹「当前版本已额外备份，可再次撤销回到。」——
    而恢复前的自动备份**没能生成**时（磁盘满 / 备份目录不可写）这句话是假的：
    用户以为还有退路，实际已经撤不回了。本用例即那道闸门。
    """
    txt = bk.restore_result_message(None)
    assert "可再次撤销" not in txt, "保全失败时不得承诺可撤销：%s" % txt
    assert "无法再撤销" in txt, "必须明说本次无法再撤销：%s" % txt


# --------------------------------------------------------------------------- #
# 【2026-10-23 · U1】撤销的**范围**：必须回到「本次运行开始前」，而不是只撤最后一期
#
# 缺陷形态（真实用户审查 F5 · 实测确认）：多期运行时**每次写盘前**都会生成一份
# ``.自动备份_`` ⇒ 滚动池里全是**运行中途**的状态 ⇒ 旧口径「撤销上次追加」取
# **最新一份自动备份** ⇒ 实际只回退**最后一期**，前面 29 期还在文件里
# ⇒ 用户**误以为已回滚** ⇒ 继续叠加操作。
#
# ⇒ 修法：优先用 ``.预运行_`` 快照（= 本次运行**开始前**的干净起点）；
#   没有它才退回旧口径，并**明说**只撤到了最后一次写盘前。
# --------------------------------------------------------------------------- #

def test_latest_prerun_backup_only_matches_prerun_marker(tmp_path):
    """预运行快照的定位**只认** ``.预运行_`` 标记（不得把自动备份当它）。"""
    tpl = str(tmp_path / TPL)
    d = os.path.join(str(tmp_path), "backups")
    auto = _mk_bk(d, bk.MARKER_AUTO, "20260901-143512-000001")
    pre = _mk_bk(d, bk.MARKER_PRERUN, "20260901-140000-000002")
    got = bk.latest_prerun_backup(tpl)
    assert got == pre, "必须取到预运行快照：%r（auto=%r）" % (got, auto)
    assert got != auto, "自动备份不是预运行快照"


def test_latest_prerun_backup_returns_none_when_dir_unreadable(tmp_path, monkeypatch):
    """备份目录**读不出来**（权限 / IO 故障）⇒ 返回 None，**不崩**。

    【2026-10-25 · CI 推送时暴露】`core/backup.py` 的这条 ``except OSError``
    分支此前**零覆盖** ⇒ 该文件的逐文件覆盖率下限（98%）在 CI 实测 **97.69%**
    ⇒ **CI 判红**。⇒ 按「覆盖率棘轮**只升不降**」的纪律，**补测试把水位顶上去**
    （而不是下调下限）。

    语义要点：读不到目录 ⇒ 当作「没有预运行快照」⇒ 退回旧口径（由调用方决定）
    ⇒ 但**绝不能**把 IO 故障当成「有快照」或直接崩在用户面前。
    """
    tpl = str(tmp_path / TPL)
    d = os.path.join(str(tmp_path), "backups")
    os.makedirs(d, exist_ok=True)
    real_listdir = os.listdir

    def _boom(path):
        # ⚠ 只对**这个备份目录**抛，其它目录照常（避免影响 pytest 自身）
        if os.path.abspath(str(path)) == os.path.abspath(d):
            raise OSError("模拟备份目录不可读")
        return real_listdir(path)

    monkeypatch.setattr(bk.os, "listdir", _boom)
    assert bk.latest_prerun_backup(tpl) is None, (
        "目录读不出来时必须返回 None（不得抛异常、也不得当成有快照）")


def test_undo_prefers_prerun_snapshot_over_newer_auto_backup(tmp_path):
    """有预运行快照 ⇒ 撤销必须回到**它**（一次撤掉整轮），而不是更新的自动备份。"""
    tpl = str(tmp_path / TPL)
    _mk_zip(tpl, "当前内容")
    d = os.path.join(str(tmp_path), "backups")
    pre = _mk_zip_bk(d, bk.MARKER_PRERUN, "20260901-140000-000002", "运行前内容")
    _mk_zip_bk(d, bk.MARKER_AUTO, "20260901-143512-000001", "中途内容")

    res = bk.undo_last_append(tpl)
    assert res["restored"] is True
    assert res["backup"] == os.path.basename(pre), (
        "撤销必须回到**本次运行开始前**的预运行快照，实际回到 %r" % res["backup"])
    assert res.get("scope") == "本次运行", res
    assert _zip_token(tpl) == "运行前内容", "文件内容必须真的被回退"
    assert "scopeWarning" not in res, "整轮撤干净时不得再吓唬用户：%r" % res


def test_undo_without_prerun_snapshot_warns_not_fully_undone(tmp_path):
    """没有预运行快照 ⇒ 退回旧口径，但**必须明说**「未撤干净」。"""
    tpl = str(tmp_path / TPL)
    _mk_zip(tpl, "当前内容")
    d = os.path.join(str(tmp_path), "backups")
    auto = _mk_zip_bk(d, bk.MARKER_AUTO, "20260901-143512-000001", "中途内容")

    res = bk.undo_last_append(tpl)
    assert res["backup"] == os.path.basename(auto), res
    assert res.get("scope") == "最后一次写盘前", res
    assert res.get("scopeWarning"), "必须明说只撤到了最后一次写盘前：%r" % res
    assert "未撤干净" in res["scopeWarning"], res["scopeWarning"]


def test_restore_is_atomic_and_leaves_no_temp_file(tmp_path, monkeypatch):
    """【2026-10-23 · 开发者审查 F7】恢复必须**原子替换**，且**不留临时文件**。

    缺陷形态：此前是 ``shutil.copy2(bk, template)``（打开目标 → 逐块写）⇒
    中途断电 / 磁盘满 ⇒ 汇总表留下一个**截断文件**（用户看到的是"汇总表打不开"，
    而真正的错因是"恢复动作把文件写坏了"）。

    ⇒ 修法：先拷到**同目录**临时文件，再 ``os.replace`` 原子换名。

    ⚠ 本用例的**判别力**来自「拷贝目标不是汇总表本身」——
    非原子实现直接把汇总表当拷贝目标 ⇒ 此处必然不成立 ⇒ 打坏即判红。
    """
    tpl = str(tmp_path / TPL)
    _mk_zip(tpl, "当前内容")
    d = os.path.join(str(tmp_path), "backups")
    bk_path = _mk_zip_bk(d, bk.MARKER_AUTO, "20260901-143512-000001", "备份内容")

    seen: list[tuple[str, str]] = []
    _real_copy2 = bk_mod.shutil.copy2

    def _spy(src, dst, *a, **kw):
        seen.append((os.path.abspath(src), os.path.abspath(dst)))
        return _real_copy2(src, dst, *a, **kw)

    monkeypatch.setattr(bk_mod.shutil, "copy2", _spy)

    res = bk_mod.restore_from_backup(tpl, bk_path)
    assert res["restored"] is True, res
    assert _zip_token(tpl) == "备份内容", "恢复后内容必须是备份内容"

    # ⚠ 只看"**从待恢复备份拷出去**"的那一次（写盘前的自动备份是另一条路径，
    #   它的目标是备份目录 ⇒ 不能拿它的 dst 来判"同目录"）。
    restore_dsts = [d for (s, d) in seen if s == os.path.abspath(bk_path)]
    assert restore_dsts, "没看到恢复拷贝（守卫失去分辨力）：%r" % (seen,)
    for _d in restore_dsts:
        # ① 拷贝目标**不得**是汇总表本身 ⇒ 必须先落到独立临时文件再换名（原子）
        assert _d != os.path.abspath(tpl), \
            "拷贝目标就是汇总表本身 ⇒ **非原子**（中途失败会留下截断文件）：%r" % (restore_dsts,)
        # ② 临时文件必须与目标**同目录**（跨卷的 os.replace 不是原子操作）
        assert os.path.dirname(_d) == os.path.dirname(os.path.abspath(tpl)), \
            "临时文件必须与目标同目录：%r vs %r" % (_d, tpl)
    # ③ 不得留下 `.__restore__` 临时文件（否则盘上多一个半截的"汇总表.__restore__"）
    leftovers = [p for p in os.listdir(str(tmp_path)) if p.endswith(".__restore__")]
    assert not leftovers, "恢复后残留临时文件：%r" % (leftovers,)


def test_restore_failure_keeps_original_intact(tmp_path, monkeypatch):
    """恢复**失败**（写到一半才失败）⇒ 原文件必须**原封不动**。

    ⚠ **判别力关键**：失败必须模拟成「**写到一半**才抛错」——
    若模拟成「一开口就抛错」，则**非原子**实现（直接 ``copy2`` 覆写目标）
    同样能通过（它还没来得及碰目标文件）⇒ 守卫**没有分辨力**。

    （这条是变异实证当场抓出来的：初版守卫就是"一开始就抛错"，
    打坏原子实现后该套件**仍然全绿** ⇒ 属"恒绿守卫"，必须重写。）

    ⚠ 失败**只针对恢复拷贝**（源 = 待恢复备份）；写盘前的自动备份走正常路径，
    否则桩会把"备份动作"也打炸 ⇒ 恢复拷贝压根没发生 ⇒ 同样测不出东西。

    ⇒ 判据：``copy2`` 往目标里写了一半才炸 ⇒ 汇总表必须还是原内容。
    """
    tpl = str(tmp_path / TPL)
    _mk_zip(tpl, "当前内容")
    d = os.path.join(str(tmp_path), "backups")
    bk_path = _mk_zip_bk(d, bk.MARKER_AUTO, "20260901-143512-000001", "备份内容")

    _real_copy2 = bk_mod.shutil.copy2

    def _partial_then_fail(src, dst, *a, **kw):
        if os.path.abspath(src) == os.path.abspath(bk_path):
            # 模拟"打开目标 → 写了一半 → 磁盘满"
            with Path(dst).open("wb") as fh:
                fh.write(b"TRUNC")
            raise OSError("磁盘满")
        return _real_copy2(src, dst, *a, **kw)

    monkeypatch.setattr(bk_mod.shutil, "copy2", _partial_then_fail)
    with pytest.raises(OSError):
        bk_mod.restore_from_backup(tpl, bk_path)
    assert _zip_token(tpl) == "当前内容", \
        "恢复失败**不得**动原文件（不能留下截断文件）"
    leftovers = [p for p in os.listdir(str(tmp_path)) if p.endswith(".__restore__")]
    assert not leftovers, "失败后残留临时文件：%r" % (leftovers,)


def test_restore_protects_selected_oldest_backup_from_rotation(tmp_path):
    """F1-4：池满 30 份 + 手选**最旧**备份 ⇒ 恢复成功且恢复源仍在。

    缺陷形态（2026-12-11 审查）：``restore_from_backup`` 的 pre-backup 会触发
    ``_rotate_auto_backups``（keep=30，从**最老**开始删）；若恢复源恰是最老那份，
    它会在 ``copy2`` **之前**被删 ⇒ 恢复直接报 FileNotFoundError。
    修法：``protect=<本次选中的备份文件名>`` ⇒ 轮转跳过它（池可临时超 keep 一份）。
    """
    tpl = _mk_zip(str(tmp_path / TPL), "当前内容")
    d = os.path.join(str(tmp_path), "backups")
    names = []
    for i in range(30):
        dt = datetime.datetime(2020, 1, 1) + datetime.timedelta(minutes=i)
        names.append(_mk_zip_bk(d, bk.MARKER_AUTO, _stamp(dt), "v%d" % i))
    oldest = names[0]

    res = bk.restore_from_backup(tpl, oldest)

    assert res["restored"] is True, res
    assert os.path.isfile(oldest), "F1-4：恢复源被轮转删掉了（copy 前删除 ⇒ 恢复必失败）"
    assert _zip_token(tpl) == "v0", "应恢复到选中的**最旧**那份额"
    assert len([n for n in os.listdir(d) if n.endswith(".xlsm")]) == 31, (
        "保护命中 ⇒ 不删任何旧份（31 = 30 原有 + 1 份 pre-backup）；"
        "池临时超 keep 一份是正确代价")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))


# ============================================================================
# §453 开关键名判据（common 审计 2/3，缺口是长度上限的等号侧）
# ============================================================================

def test_is_plausible_switch_key_length_boundary():
    """50 字符合法、51 字符非法（`>` 不是 `>=`）；句读标点一律排除。"""
    from monitor_tool.core.common import is_plausible_switch_key
    assert is_plausible_switch_key("A" * 50) is True
    assert is_plausible_switch_key("A" * 51) is False
    assert is_plausible_switch_key("本次A；B") is False
    assert is_plausible_switch_key("A.") is False
