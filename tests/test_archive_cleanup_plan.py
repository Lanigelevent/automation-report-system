# -*- coding: utf-8 -*-
"""T3-b 历史归档清理工具的**行为守卫**（`tools/_plan_archive_cleanup.py`）。

为什么这个工具要有守卫
----------------------
它**会删用户磁盘上的文件** ⇒ 判据错一次就可能删掉**最新**的产物。
本守卫钉住三条最容易出事的性质：

1. **排序按版本号数值**（不是字符串）—— 实测坑：字符串比较下
   ``"2026.9.6" > "2026.10.13"``（'9' > '1'）⇒ "保留最近 N 个"会**删掉十月
   的、留下九月的** ⇒ 与"保留最近"语义**相反**。
2. **红线不可越过**：不碰 ``data/``、不碰当前版本产物、**真机证据永不删**。
3. **默认只预演**：不加 ``--apply`` ⇒ 磁盘**一个字节都不动**；加 ``--apply``
   ⇒ **先写清单**再删 ⇒ 事后可查"删了什么"。

守卫是**行为级**（真的造临时目录、真跑脚本、真看磁盘），不是读源码断言（ADR-6）。
"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import time
from pathlib import Path

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_TOOL = os.path.join(_ROOT, "tools", "_plan_archive_cleanup.py")

_spec = importlib.util.spec_from_file_location("_plan_archive_cleanup", _TOOL)
assert _spec is not None and _spec.loader is not None
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


def _build_tree(base: str) -> tuple[str, str]:
    """造一个"归档 + 证据 + data/" 的临时目录，返回 (dist_archive, release_archive)。"""
    dist_archive = os.path.join(base, "dist", "archive")
    release_archive = os.path.join(base, "release", "archive")
    logs = os.path.join(base, "logs")
    data = os.path.join(base, "data")
    for d in (dist_archive, release_archive, logs, data):
        os.makedirs(d, exist_ok=True)
    # 6 个旧安装器版本目录（含"字符串排序陷阱"：2026.9.6 > 2026.10.13）
    for v in ("2026.10.20.2130", "2026.10.20.1743", "2026.10.13.1226",
              "2026.9.6.1014", "2026.9.17.2341", "2026.9.2.2156"):
        d = os.path.join(dist_archive, v)
        os.makedirs(d, exist_ok=True)
        with (Path(d) / ("监测数据自动添加工具_安装器_%s.exe" % v)).open("wb") as fh:
            fh.write(b"x" * 1024)
    # 4 个旧发版 zip
    for v in ("2026.10.20.1743", "2026.10.13.1226", "2026.9.6.1014", "2026.9.2.2156"):
        with (Path(release_archive) / ("监测数据自动添加工具_v%s.zip" % v)).open("wb") as fh:
            fh.write(b"x" * 1024)
    # 真机证据（**永不删**）+ 一个用户数据文件（**永不碰**）
    with (Path(logs) / "e2e_evidence.json").open("w", encoding="utf-8") as fh:
        fh.write("{}")
    with (Path(logs) / "old_run.log").open("w", encoding="utf-8") as fh:
        fh.write("old")
    # 把这个日志的 mtime 拨到 30 天前（否则"过期日志"判据不成立）
    old = time.time() - 30 * 86400
    os.utime(os.path.join(logs, "old_run.log"), (old, old))
    with (Path(data) / "汇总表.xlsm").open("wb") as fh:
        fh.write(b"user-data")
    return dist_archive, release_archive


def _redirect(monkeypatch, base: str) -> tuple[str, str]:
    """把工具的路径常量**重定向到临时目录**。

    🔴 **必须重定向**：工具的模块级常量指向**真实** ``dist/archive`` 与
    ``release/archive`` ⇒ 若在测试里直接调 ``main()``，就会**真的删用户磁盘上的
    旧产物**（守卫自己成了事故源）。⇒ 每次调用前都指向临时树。
    """
    dist_archive, release_archive = _build_tree(base)
    monkeypatch.setattr(mod, "_ROOT", base)
    monkeypatch.setattr(mod, "DIST_ARCHIVE", dist_archive)
    monkeypatch.setattr(mod, "RELEASE_ARCHIVE", release_archive)
    return dist_archive, release_archive


def test_sort_key_is_numeric_not_lexicographic():
    """排序必须按**版本号数值**（字符串排序会把九月排在十月之后）。"""
    assert mod._sort_key("2026.10.20.2130") > mod._sort_key("2026.9.6.1014")
    assert mod._sort_key("2026.10.13.1226") > mod._sort_key("2026.9.17.2341")
    assert mod._sort_key("2026.10.20.2130") > mod._sort_key("2026.10.20.1743")
    # 数字段个数不同也能比较
    assert mod._sort_key("2026.10.20") < mod._sort_key("2026.10.20.2130")


def test_plan_keeps_the_newest_versions(monkeypatch):
    """预演计划里**不含**最新版本，只含超出保留期的旧版本。

    ⚠ **口径（2026-10-20 订正）**：条目是**安装器文件**（``*.exe``）本身，
      不是版本目录 ⇒ 目录里散装着的旧安装器**同样在计划内**
      （原口径只算目录 ⇒ 26 个散装安装器 ≈ 841 MB 会"留在原地"而报告说清了）。
    """
    with tempfile.TemporaryDirectory(prefix="_arch_plan_") as td:
        _redirect(monkeypatch, td)
        dist_plan = mod.plan_dist(5)
        rel_plan = mod.plan_release(3)
        dist_drop = {os.path.basename(p) for p, _sz in dist_plan}
        rel_drop = {os.path.basename(p) for p, _sz in rel_plan}
        # 保留最近 5 个 ⇒ 只丢最旧的 1 个（2026.9.2.2156）
        assert dist_drop == {"监测数据自动添加工具_安装器_2026.9.2.2156.exe"}
        # release/archive 共 4 个 zip、留最近 3 个 ⇒ 只丢最旧的 1 个
        assert rel_drop == {"监测数据自动添加工具_v2026.9.2.2156.zip"}
        # ⚠ 字符串排序会把 2026.9.x 当"更新"⇒ 这里逐个点名钉住
        assert "监测数据自动添加工具_安装器_2026.10.20.2130.exe" not in dist_drop
        assert "监测数据自动添加工具_安装器_2026.10.20.1743.exe" not in dist_drop
        assert "监测数据自动添加工具_安装器_2026.9.17.2341.exe" not in dist_drop


def test_loose_installers_in_archive_are_planned(monkeypatch):
    """**散装**在 dist/archive 里的旧安装器也必须进计划（回归：曾被整目录口径漏掉）。"""
    with tempfile.TemporaryDirectory(prefix="_arch_loose_") as td:
        dist_archive, _release_archive = _redirect(monkeypatch, td)
        # 用一个**明确很旧**的版本号（它落在"最近 5 个"之外 ⇒ 必被删）
        loose = os.path.join(dist_archive, "监测数据自动添加工具_安装器_2026.8.1.0001.exe")
        with Path(loose).open("wb") as fh:
            fh.write(b"x" * 1024)
        drop = {os.path.basename(p) for p, _sz in mod.plan_dist(5)}
        assert "监测数据自动添加工具_安装器_2026.8.1.0001.exe" in drop, (
            "散装旧安装器没进删除计划 ⇒ 又会留下几百 MB 没人管")


def test_dry_run_touches_nothing(monkeypatch):
    """默认（预演）**一个字节都不删**。"""
    with tempfile.TemporaryDirectory(prefix="_arch_dry_") as td:
        dist_archive, release_archive = _redirect(monkeypatch, td)
        before = sorted(os.listdir(dist_archive))
        rc = mod.main([])
        assert rc == 0
        assert sorted(os.listdir(dist_archive)) == before
        assert os.path.isfile(os.path.join(release_archive,
                                           "监测数据自动添加工具_v2026.9.2.2156.zip"))


def test_apply_writes_manifest_then_deletes(monkeypatch):
    """``--apply`` ⇒ **先留清单**再删；清单里逐条记录删了什么。"""
    with tempfile.TemporaryDirectory(prefix="_arch_apply_") as td:
        dist_archive, release_archive = _redirect(monkeypatch, td)
        manifest_path = os.path.join(td, "manifest.json")
        rc = mod.main(["--apply", "--out", manifest_path])
        assert rc == 0
        assert os.path.isfile(manifest_path)
        with open(manifest_path, encoding="utf-8") as fh:
            manifest = json.load(fh)
        assert manifest["mode"] == "apply"
        assert manifest["would_delete"], "清单为空 ⇒ 实际也删不到东西（自相矛盾）"
        # 旧的最多的被删，最新的还在
        assert not os.path.isdir(os.path.join(dist_archive, "2026.9.2.2156"))
        assert os.path.isdir(os.path.join(dist_archive, "2026.10.20.2130"))
        assert os.path.isdir(os.path.join(dist_archive, "2026.10.20.1743"))
        # 保留期内的 5 个都在
        assert len([d for d in os.listdir(dist_archive)
                    if os.path.isdir(os.path.join(dist_archive, d))]) == 5


def test_redlines_never_touched(monkeypatch):
    """红线：``data/`` 与**真机证据**永不删。"""
    with tempfile.TemporaryDirectory(prefix="_arch_redline_") as td:
        _redirect(monkeypatch, td)
        logs = os.path.join(td, "logs")
        evidence = os.path.join(logs, "e2e_evidence.json")
        data_file = os.path.join(td, "data", "汇总表.xlsm")
        rc = mod.main(["--apply", "--keep-logs-days", "1",
                       "--out", os.path.join(td, "m.json")])
        assert rc == 0
        assert os.path.isfile(evidence), "真机证据被删了（它是判定凭据）"
        assert os.path.isfile(data_file), "用户数据被删了（红线）"
        assert not os.path.isfile(os.path.join(logs, "old_run.log")), "过期日志应被删"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))

# --------------------------------------------------------------------------- #
# 【2026-10-25 · T3-b 拍板后新增】版本分组 · 已拍板口径 · 发版钩子行为
# --------------------------------------------------------------------------- #


def _redirect_minimal(monkeypatch, base: str) -> tuple[str, str]:
    """只建**空的**归档目录并重定向路径常量（口径专属用例用）。

    与 ``_redirect`` 的区别：``_redirect`` 会铺一套"6 个旧版本"的树（供"排序 /
    保留期"用例用），本函数只给**需要精确构造**的用例用（否则树里多出来的条目
    会把断言搅浑 ⇒ 用例就变成"碰巧通过"）。
    """
    dist_archive = os.path.join(base, "dist", "archive")
    release_archive = os.path.join(base, "release", "archive")
    os.makedirs(dist_archive, exist_ok=True)
    os.makedirs(release_archive, exist_ok=True)
    monkeypatch.setattr(mod, "_ROOT", base)
    monkeypatch.setattr(mod, "DIST_ARCHIVE", dist_archive)
    monkeypatch.setattr(mod, "RELEASE_ARCHIVE", release_archive)
    return dist_archive, release_archive


def _write_installer(path: str) -> None:
    """造一个 1 KB 的假安装器（**PE 头 MZ** + 填充）。

    ⚠ 必须写 MZ 头：本工具的候选判定是「扩展名 .exe **或** PE 文件头」
    ⇒ 只写填充字节的文件会被判成"不是安装器"⇒ 用例就成了在测别的东西。
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with Path(path).open("wb") as fh:
        fh.write(b"MZ" + b"x" * 1022)


def test_same_version_installers_are_kept_or_dropped_together(monkeypatch):
    """同一版本的安装器**同进同出**（不留半残版本 ⇒ 回退拿到的是完整套）。

    ⚠ 按「文件数」保留会把某个版本**拆散**：同一版本号的两个安装器
      （一个在版本目录里、一个散装在 archive 根），按文件数保留可能只留下
      其中一个 ⇒ 那一版**回退不完整** ⇒ 与「保留最近 N 个**版本**」的本意不符。

    ⚠ 用例的树是**精确构造**的（不是复用标准树）⇒ 否则树里多出来的条目
      会把断言搅浑，用例就变成"碰巧通过"。
    """
    with tempfile.TemporaryDirectory(prefix="_arch_group_") as td:
        dist_archive, _rel = _redirect_minimal(monkeypatch, td)
        v = "2026.10.22.1033"
        # 版本 10.22 有**两个**安装器：一个在版本目录里、一个散装在 archive 根
        _write_installer(os.path.join(dist_archive, "2026.10.25.0714",
                                      "监测数据自动添加工具_安装器_%s.exe" % v))
        _write_installer(os.path.join(dist_archive,
                                      "监测数据自动添加工具_安装器_%s.exe" % v))
        # 更旧的版本（更旧 ⇒ 按版本分组时它被**整版**删掉）
        _write_installer(os.path.join(dist_archive, "2026.10.21.0900",
                                      "监测数据自动添加工具_安装器_2026.10.21.0900.exe"))
        # 最新的版本
        _write_installer(os.path.join(dist_archive, "2026.10.23.0001",
                                      "监测数据自动添加工具_安装器_2026.10.23.0001.exe"))

        drop = {os.path.relpath(p, dist_archive) for p, _sz in mod.plan_dist(2)}
        # 留最近 2 个版本（10.23 / 10.22）⇒ 只整版删掉 10.21
        assert drop == {os.path.join("2026.10.21.0900",
                                    "监测数据自动添加工具_安装器_2026.10.21.0900.exe")}, drop
        # ⚠ 若实现退化成"按文件数保留"⇒ 版本 10.22 会被拆散（只剩 1 个文件）
        #   ⇒ 上面这条断言就红（本用例即**判别力**所在）。


def test_extensionless_pe_installer_is_planned(monkeypatch):
    """**无扩展名的 PE**（MZ 头）旧安装器也要进删除计划（回归：24 MB 漏网件）。

    实测（2026-10-25）：``dist/archive/2026.10.14.1630`` 是 24.2 MB 的
    **无扩展名** PE 文件（早期流程改名留下的旧安装器）⇒ 原口径只认 ``*.exe``
    ⇒ 它**永远不在计划内** ⇒ 工具"清掉了 1.6 GB 却把这个漏网件留在原地"
    ⇒ 与本工具的存在意义**正好相反**。
    """
    with tempfile.TemporaryDirectory(prefix="_arch_mz_") as td:
        dist_archive, _rel = _redirect_minimal(monkeypatch, td)
        _write_installer(os.path.join(dist_archive, "2026.10.14.1630"))
        # 一个**更新的**版本（保证 mz 那个确实落在保留期之外）
        _write_installer(os.path.join(dist_archive, "2026.10.25.0714",
                                      "监测数据自动添加工具_安装器_2026.10.25.0714.exe"))
        drop = {os.path.basename(p) for p, _sz in mod.plan_dist(1)}
        assert drop == {"2026.10.14.1630"}, drop


def test_ratified_policy_constants_are_pinned(monkeypatch, capsys):
    """已拍板的保留期口径**被钉死** ⇒ 改口径必然被看见（不会"悄悄变了"）。

    2026-10-25 维护者拍板：① dist/archive 留最近 **5 个版本**；
    ② release/archive 留最近 **3 个**；③ logs/ 不设上限（真机证据永不删）。

    ⚠ 判据是**行为级**（ADR-6：禁"读源码文本做字面断言"）：
      真的跑一次工具，看它**打印的口径**是不是已拍板的数字 ⇒ CLI 默认值与常量
      一旦分家（有人把默认值写死成别的数）立刻判红，而不是靠"grep 到某串常量"。
    """
    assert mod.KEEP_DIST == 5, "dist/archive 的保留期被改了（已拍板 5）"
    assert mod.KEEP_RELEASE == 3, "release/archive 的保留期被改了（已拍板 3）"
    assert mod.KEEP_LOGS_DAYS == 0, "logs 的保留期被改了（已拍板：不删）"
    with tempfile.TemporaryDirectory(prefix="_arch_policy_") as td:
        _redirect_minimal(monkeypatch, td)
        assert mod.main([]) == 0   # 预演（不删任何东西）
    out = capsys.readouterr().out
    assert "留最近 5 个" in out, out
    assert "留最近 3 个" in out, out
    assert "logs 保留 不设上限" in out, out


def test_cleanup_history_is_append_only(monkeypatch):
    """执行留痕是**追加式** ⇒ 上一轮删了什么不会被下一轮覆盖。

    实测（2026-10-25）：规范清单 ``logs/_archive_cleanup_manifest.json`` 是**单份**
    文件、每次执行覆盖 ⇒ 第一轮删掉 **3212.4 MB** 的明细被第二轮（删 23.1 MB）
    覆盖 ⇒ **查不到了** ⇒ 工具自己宣传的"先写清单再删 ⇒ 事后可查"在**自动模式**
    下只成立一半 ⇒ 必须有追加式历史兜底。
    """
    with tempfile.TemporaryDirectory(prefix="_arch_hist_") as td:
        dist_archive, _rel = _redirect_minimal(monkeypatch, td)
        # 造 6 个版本（保留期 5 ⇒ 至少有一个会被删）
        for i in range(1, 7):
            v = "2026.10.%02d.0001" % i
            _write_installer(os.path.join(dist_archive, v,
                                          "监测数据自动添加工具_安装器_%s.exe" % v))
        assert mod.main(["--apply"]) == 0
        # 再造一个更旧的版本 ⇒ 第二次执行仍有东西可删（否则"无需清理"分支会提前返回）
        _write_installer(os.path.join(dist_archive, "2026.9.6.1014"))
        assert mod.main(["--apply"]) == 0
        hist = os.path.join(td, "logs", "_archive_cleanup_history.jsonl")
        assert os.path.isfile(hist), "执行历史未落盘（事后查不到删了什么）"
        with open(hist, encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        assert len(lines) == 2, "追加式历史应有两行（每轮一行）⇒ 实际 %s" % lines
        # **预演不写历史**（只有真删才留痕）
        assert mod.main([]) == 0
        with open(hist, encoding="utf-8") as fh:
            lines2 = [ln for ln in fh.read().splitlines() if ln.strip()]
        assert len(lines2) == 2, "预演不该写执行历史 ⇒ 实际 %s" % lines2


def test_release_hook_cleans_to_policy_and_spares_data_and_logs(tmp_path):
    """发版流水线的自动清理：**按口径清归档**，且**绝不碰** `data/` 与 `logs/`。

    这是「拍板：自动」的实现面 ⇒ **行为级**验证（不读源码文本）：
    造一棵临时树 → 调 `release.run_archive_cleanup(root)` → 断言
    ① 归档里只剩保留期内的版本；② `data/` 原封不动；③ `logs/` 原封不动；
    ④ 清单落盘（可追溯）。
    """
    import importlib.util as _iu
    root = str(tmp_path)
    for i in range(7):
        d = os.path.join(root, "dist", "archive", "2026.10.%02d.0001" % (i + 1))
        os.makedirs(d, exist_ok=True)
        with (Path(d) / ("监测数据自动添加工具_安装器_2026.10.%02d.0001.exe" % (i + 1))).open("wb") as fh:
            fh.write(b"x" * 1024)
    for i in range(5):
        d = os.path.join(root, "release", "archive")
        os.makedirs(d, exist_ok=True)
        with (Path(d) / ("监测数据自动添加工具_v2026.10.%02d.0001.zip" % (i + 1))).open("wb") as fh:
            fh.write(b"x" * 1024)
    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    for rel in ("data/汇总表.xlsm", "logs/run.log", "logs/e2e_evidence.json"):
        with (Path(root) / rel).open("w", encoding="utf-8") as fh:
            fh.write("x")

    spec = _iu.spec_from_file_location("_release_under_test", mod.__file__.replace(
        "_plan_archive_cleanup.py", "release.py"))
    rel_mod = _iu.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(rel_mod)

    rc = rel_mod.run_archive_cleanup(root)
    assert rc == 0, "清理钩子应成功（rc=%s）" % rc
    installers = sorted(os.listdir(os.path.join(root, "dist", "archive")))
    assert installers == ["2026.10.%02d.0001" % i for i in (3, 4, 5, 6, 7)], installers
    zips = sorted(os.listdir(os.path.join(root, "release", "archive")))
    assert zips == ["监测数据自动添加工具_v2026.10.%02d.0001.zip" % i for i in (3, 4, 5)], zips
    assert os.path.isfile(os.path.join(root, "data", "汇总表.xlsm")), "data/ 被动过了"
    assert os.path.isfile(os.path.join(root, "logs", "run.log")), "logs/ 被动过了"
    assert os.path.isfile(os.path.join(root, "logs", "e2e_evidence.json")), "真机证据被动过了"
    man = os.path.join(root, "logs", "_archive_cleanup_manifest.json")
    assert os.path.isfile(man), "清理清单必须落盘留痕"
    data = json.load(open(man, encoding="utf-8"))
    assert data["mode"] == "apply" and data["keep_dist"] == 5 and data["keep_release"] == 3, data


def test_quarantined_business_data_is_never_a_deletion_candidate(monkeypatch):
    """§123 轮 P2-5 的**跨守卫红线**：隔离区正好落在被递归扫描的 ``dist/archive`` 里面。

    背景：非交付物隔离器把 ``dist/backups``（**用户汇总表自动备份**）搬进
    ``dist/archive/_非交付物/<构建号>/``，而 ``plan_dist`` 自 2026-10-20 订正后是
    ``os.walk`` **整棵树** ⇒ 业务数据从此待在"删除工具会路过"的地方。
    两边各自都对，但**没人钉住交界处** —— 万一候选口径被放宽（比如去掉
    ``.exe``/PE 头的过滤），下一次发版自动清理就会顺手删掉用户数据。

    判据（行为级，两侧都钉）：
      · ``.xlsm`` / ``.log`` 隔离条目**永不入选**，且 ``--apply`` 后**仍在**；
      · 隔离区里的陌生 ``*.exe`` **是**候选（它不是业务数据，留着只占归档位）
        ⇒ 证明"没入选"不是因为"递归没走到"那种假绿。
    """
    with tempfile.TemporaryDirectory(prefix="_arch_quar_") as td:
        dist_archive, _rel = _redirect_minimal(monkeypatch, td)
        q = os.path.join(dist_archive, "_非交付物", "2026.10.26.0948")
        biz = os.path.join(q, "backups", "汇总表_外壳E2E.自动备份_20261026-094800.xlsm")
        log = os.path.join(q, "logs", "crash-125700.log")
        stray_exe = os.path.join(q, "说明文档.exe")
        for p in (biz, log):
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with Path(p).open("wb") as fh:
                fh.write(b"user-data-not-pe")
        _write_installer(stray_exe)
        # 铺**保留期内**的 5 个版本安装器：陌生 exe 无数字段 ⇒ 排序键 (0,) = 最旧 ⇒
        # 恰好被挤出保留期。少了这 5 个，候选集为空，"没入选"就成了假绿。
        for v in ("2026.10.20.0001", "2026.10.21.0001", "2026.10.22.0001",
                  "2026.10.23.0001", "2026.10.26.0948"):
            _write_installer(os.path.join(
                dist_archive, "监测数据自动添加工具_安装器_%s.exe" % v))

        planned = {p for p, _mb in mod.plan_dist(mod.KEEP_DIST)}
        assert biz not in planned, "业务数据进了删除候选（红线）"
        assert log not in planned, "运行日志进了删除候选（红线）"
        assert stray_exe in planned, "陌生 exe 没进候选 ⇒ 递归压根没扫到隔离区，用例是假绿"

        rc = mod.main(["--apply", "--out", os.path.join(td, "m.json")])
        assert rc == 0
        assert os.path.isfile(biz), "发版自动清理把用户汇总表备份删了（事故级）"
        assert os.path.isfile(log), "发版自动清理把日志删了（红线）"
        assert not os.path.isfile(stray_exe), "陌生 exe 应按口径清掉"
