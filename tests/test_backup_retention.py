# -*- coding: utf-8 -*-
"""自动备份保留策略守卫（2026-09-02 全检 P1-5）。

背景：原 `keep=10`。在「每天跑一次 + 偶尔保存配置」的实际频率下，回滚窗口只有
约 5~7 天——用户隔一周发现数据错了，备份已被轮转删除，备份形同虚设。

改为 **份数与总容量双上限，触底保留 5 份**：
  · 份数 AUTO_BACKUP_KEEP=30 —— 覆盖约一个月；
  · 总容量 AUTO_BACKUP_MAX_TOTAL_BYTES=2GB —— 单个汇总表动辄数 MB~数十 MB，
    纯按份数在超大文件上会吃满磁盘；
  · 地板 AUTO_BACKUP_MIN_KEEP=5 —— 两个上限再紧也至少留 5 份，绝不清空。

本测试同时钉死「删的是最老的」——轮转删错方向（删成最新的）比不轮转更糟，
因为留下的全是无用的近期副本，真正需要的老版本反被清掉。

2026-10-07 迁 pytest（R1 第八批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 5 条 base 全部保留为 assert msg；PASS 文案保留在 docstring，**不写成 `assert True, ...`**。
* `test_rotation_caps_total_bytes` 原本是 `if/elif/else` **三分支**（未裁剪 / 裁剪到位 /
  跌破地板），迁移为**两条独立 assert**：原写法第一条命中即短路，
  「跌破地板」那条**永远检查不到**。拆开是有意加强。
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (_ROOT, os.path.join(_ROOT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402


def _make_backups(bk, n, size=64):
    """造 n 份按名即按时间排序的假备份（名字含递增时间戳），返回文件名列表（旧→新）。"""
    names = []
    for i in range(n):
        fn = "汇总表.自动备份_20260901-%06d-000000.xlsm" % i
        with (Path(bk) / fn).open("wb") as f:
            f.write(b"X" * size)
        names.append(fn)
    return names            # 索引越大越新（名字字典序越大）


def test_keep_raised():
    """回归守卫：保留份数不得回落到 10。

    PASS 文案（迁移前 `_ok` 记录）：保留份数已提升到 >= 30（当前 30）
    """
    from monitor_tool.core import auto_backup as mp
    assert mp.AUTO_BACKUP_KEEP >= 30, "保留份数已提升到 >= 30"   # 局部带当前值


def test_rotation_caps_count():
    """40 份 → 只剩 30 份，且留下的必须**是最新的** 30 份（删对方向）。

    PASS 文案（迁移前 `_ok` 记录）：轮转按份数封顶且保留最新的 30 份
    """
    from monitor_tool.core import auto_backup as mp
    tmp = tempfile.mkdtemp(prefix="_bk_")
    try:
        names = _make_backups(tmp, 40)
        mp._rotate_auto_backups(tmp, "汇总表")
        left = sorted(f for f in os.listdir(tmp) if f.startswith("汇总表.自动备份_"))
        assert len(left) == 30, "轮转按份数封顶"                 # 局部 left 带实得份数
        # 留下的应是最新的 30 份 = 原列表后 30 个
        assert left == sorted(names[-30:]), "轮转按份数封顶"       # 删错方向
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_rotation_caps_total_bytes():
    """容量上限：阈值压到极小，30 份也必须被继续裁剪，但**不得跌破地板**。

    PASS 文案（迁移前 `_ok` 记录）：容量上限触发裁剪（剩 5 份）
    """
    from monitor_tool.core import auto_backup as mp
    tmp = tempfile.mkdtemp(prefix="_bk_")
    saved = mp.AUTO_BACKUP_MAX_TOTAL_BYTES
    try:
        _make_backups(tmp, 30, size=1000)     # 合计 30 KB
        mp.AUTO_BACKUP_MAX_TOTAL_BYTES = 5000  # 只放得下 5 KB
        mp._rotate_auto_backups(tmp, "汇总表")
        left = sorted(f for f in os.listdir(tmp) if f.startswith("汇总表.自动备份_"))
        # 原为 if/elif/else 三分支：第一条命中即短路，「跌破地板」永不检查 —— 拆开是有意加强
        assert len(left) < 30, "容量上限触发裁剪"                # 超限却未裁剪
        assert len(left) >= mp.AUTO_BACKUP_MIN_KEEP, "容量上限触发裁剪"   # 跌破地板
    finally:
        mp.AUTO_BACKUP_MAX_TOTAL_BYTES = saved
        shutil.rmtree(tmp, ignore_errors=True)


def test_rotation_floor():
    """地板：容量上限再极端也不得清空（清空 = 备份形同虚设）。

    PASS 文案（迁移前 `_ok` 记录）：极端容量上限下仍保留 >= 5 份（实际 5 份）
    """
    from monitor_tool.core import auto_backup as mp
    tmp = tempfile.mkdtemp(prefix="_bk_")
    saved = mp.AUTO_BACKUP_MAX_TOTAL_BYTES
    try:
        _make_backups(tmp, 20, size=1000)
        mp.AUTO_BACKUP_MAX_TOTAL_BYTES = 1      # 1 字节也装不下
        mp._rotate_auto_backups(tmp, "汇总表")
        left = [f for f in os.listdir(tmp) if f.startswith("汇总表.自动备份_")]
        assert len(left) >= mp.AUTO_BACKUP_MIN_KEEP, "地板保护"    # 局部 left 带实得份数
    finally:
        mp.AUTO_BACKUP_MAX_TOTAL_BYTES = saved
        shutil.rmtree(tmp, ignore_errors=True)


def test_backup_actually_created():
    """正向生效：_backup_template_before_write 必须真的产出文件且大小一致（防「什么都没做所以什么都对」）。

    PASS 文案（迁移前 `_ok` 记录）：备份确实生成且内容大小一致
    """
    from monitor_tool.core.macro_patch import _backup_template_before_write
    tmp = tempfile.mkdtemp(prefix="_bk_")
    try:
        src = os.path.join(tmp, "汇总表.xlsm")
        with Path(src).open("wb") as f:
            f.write(b"PK\x03\x04" + b"X" * 200)
        dst = _backup_template_before_write(src)
        assert dst and os.path.exists(dst), "备份确实生成"          # 局部 dst 带返回路径
        assert os.path.getsize(dst) == os.path.getsize(src), "备份确实生成"   # 大小不一致
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# ---------------------------------------------------------------------------
# §411：备份轮转的边界（算子级变异首跑 26/79，53 个存活体）
# ---------------------------------------------------------------------------
def test_rotate_deletes_oldest_by_name_and_honors_keep(tmp_path, monkeypatch):
    """按**名字倒序 = 时间倒序**，超上限时删最老那份；份数合法时不删。

    缺陷背景（§411 存活体 cmp-011 / cmp-012）：`files[keep:]` 的切片边界写反会把**最新**
    那批删掉（用户最需要的回退点没了）；`if total <= MAX` 写成 `<` ⇒ 恰好等于上限时
    仍继续删（越界删除，且 `AUTO_BACKUP_MIN_KEEP` 地板形同虚设）。
    """
    import monitor_tool.core.auto_backup as mp

    d = tmp_path / "backups"
    d.mkdir()
    names = ["S.自动备份_2026010%d-000000-00000%d.xlsm" % (i, i) for i in range(1, 5)]
    for n in names:
        (d / n).write_bytes(b"x")
    monkeypatch.setattr(mp, "AUTO_BACKUP_MAX_TOTAL_BYTES", 10 ** 9)   # 只测份数维度

    mp._rotate_auto_backups(str(d), "S", keep=3)
    left = sorted(f.name for f in d.iterdir())
    assert len(left) == 3, "keep=3 必须恰好留 3 份；实际=%r" % (left,)
    assert names[0] not in left and names[3] in left, (
        "按名倒序后从尾部删 = 删最老（名字最小的）；实际=%r" % (left,))

    # keep=0 在轮转里表示"用默认份数"，不是"全删"——默认 30 > 4 ⇒ 一份不删
    for n in names:
        (d / n).write_bytes(b"x")
    mp._rotate_auto_backups(str(d), "S", keep=None)
    assert len(list(d.iterdir())) == 4, "默认份数 30 时不得删任何一份"


def test_rotate_size_cap_never_drops_below_floor(tmp_path, monkeypatch):
    """容量上限触发时从最老往回删，但**永不低于最小保留份数**。

    缺陷背景（§411 存活体 bool-008）：`while len(files) > AUTO_BACKUP_MIN_KEEP`
    写成 `<` ⇒ 一上来就不进循环（超容量一份都不删）；写成 `>=` ⇒ 一直删到 0 份
    （把最后一份能回滚的备份也删掉，正是"无备份改宏"事故的入口）。
    """
    import monitor_tool.core.auto_backup as mp

    d = tmp_path / "backups"
    d.mkdir()
    names = ["S.自动备份_2026010%d-000000-00000%d.xlsm" % (i, i) for i in range(1, 9)]
    for i, n in enumerate(names):
        (d / n).write_bytes(b"x" * 100)
    monkeypatch.setattr(mp, "AUTO_BACKUP_MAX_TOTAL_BYTES", 250)  # 要删到 2 份，但地板 5 挡住
    mp._rotate_auto_backups(str(d), "S", keep=10)
    left = sorted(f.name for f in d.iterdir())
    assert len(left) >= mp.AUTO_BACKUP_MIN_KEEP, (
        "轮转不得低于最小保留份数；实际剩 %d 份" % (len(left),))
    assert len(left) == mp.AUTO_BACKUP_MIN_KEEP, (
        "超容量要删，但触到地板必须停；实际=%r" % (left,))


# --------------------------------------------------------------------------- #
# 【2026-12-11 · F1-2/F1-4】protect 与容量边界的**行为**判据
#
# 首跑 auto_backup 变异 0.55（9 存活）暴露的缺口：恢复源保护只测了「保护后仍在」，
# 没测「**其它旧份照常裁剪**」；容量等号侧与缺失路径的副作用也没取到。
# --------------------------------------------------------------------------- #
def _mk_backups(d, n=8):
    """造 n 份 `S.自动备份_...xlsm`（每份 100 字节），返回文件名列表（新→旧）。"""
    names = []
    d.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        name = "S.自动备份_2026010%d-000000-%06d.xlsm" % (i + 1, i + 1)
        (d / name).write_bytes(b"x" * 100)
        names.append(name)
    names.sort(reverse=True)          # 与轮转实现同口径：文件名倒序 = 新 → 旧
    return names


def test_rotate_protect_keeps_selected_and_trims_others(tmp_path):
    """protect 只保**选中的那一份**：同批其它越界旧份仍必须被裁剪。"""
    import monitor_tool.core.auto_backup as ab

    d = tmp_path / "backups"
    names = _mk_backups(d, 8)
    protect = names[-1]               # 最旧（必然落在 files[keep:] 里）
    ab._rotate_auto_backups(str(d), "S", keep=5, protect=protect)

    left = sorted(p.name for p in d.iterdir())
    assert protect in left, "选中的恢复源不得被删"
    assert len(left) == 6, "keep=5 + 被保护的 1 份 = 6；实际=%r" % (left,)
    assert names[-2] not in left and names[-3] not in left, (
        "除恢复源外，越界的最旧份仍必须被裁剪；实际=%r" % (left,))


def test_rotate_capacity_with_protect_still_trims_others(tmp_path, monkeypatch):
    """容量上限触发时：protect 只挡**它自己**，其它旧份照常删到地板。"""
    import monitor_tool.core.auto_backup as ab

    d = tmp_path / "backups"
    names = _mk_backups(d, 8)
    protect = names[0]                # 保护**最新**那份（不挡最老候选）
    monkeypatch.setattr(ab, "AUTO_BACKUP_MAX_TOTAL_BYTES", 250)   # 800 → 需删到地板 5
    ab._rotate_auto_backups(str(d), "S", keep=10, protect=protect)

    left = sorted(p.name for p in d.iterdir())
    assert protect in left, "被保护的份不得被删"
    assert len(left) == ab.AUTO_BACKUP_MIN_KEEP, (
        "容量上限必须照常裁到地板（保护一份只多留那一份）；实际=%r" % (left,))


def test_rotate_capacity_equality_boundary_does_not_trim(tmp_path, monkeypatch):
    """总容量**恰好等于**上限 ⇒ 不得裁剪（`<=` 的等号侧）。"""
    import monitor_tool.core.auto_backup as ab

    d = tmp_path / "backups"
    _mk_backups(d, 8)
    monkeypatch.setattr(ab, "AUTO_BACKUP_MAX_TOTAL_BYTES", 800)   # 8 × 100 = 恰好等于
    ab._rotate_auto_backups(str(d), "S", keep=10)

    left = list(d.iterdir())
    assert len(left) == 8, "恰好等于上限时不得裁剪（<= 的等号侧）；实际=%d" % len(left)


def test_backup_missing_path_has_no_side_effect(tmp_path):
    """不存在的路径 ⇒ 直接返回 None，**不得**顺手创建 backups/ 目录。"""
    import monitor_tool.core.auto_backup as ab

    missing = str(tmp_path / "不存在.xlsm")
    assert ab._backup_template_before_write(missing) is None
    assert not (tmp_path / "backups").exists(), "路径不存在时不得创建备份目录"
    assert ab._backup_template_prerun(missing) is None
    assert not (tmp_path / "backups").exists(), "预运行备份同样不得留下目录副作用"


def test_rotate_capacity_protect_oldest_stops_without_deleting(tmp_path, monkeypatch):
    """容量上限 + 保护的是**最老**那份 ⇒ 放回并停止，一份都不删（宁可多留）。"""
    import monitor_tool.core.auto_backup as ab

    d = tmp_path / "backups"
    names = _mk_backups(d, 8)
    protect = names[-1]               # 最老 = 容量循环第一个 pop 出来的候选
    monkeypatch.setattr(ab, "AUTO_BACKUP_MAX_TOTAL_BYTES", 250)
    ab._rotate_auto_backups(str(d), "S", keep=10, protect=protect)

    left = sorted(p.name for p in d.iterdir())
    assert protect in left, "最老的恢复源不得被删"
    assert len(left) == 8, "保护命中即停止（不再继续删后面的旧份）；实际=%r" % (left,)
