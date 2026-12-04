# -*- coding: utf-8 -*-
"""§159 · CI 夹具显式同步器（``tools/_sync_ci_fixtures.py`` + ``dev.py sync-fixtures``）的判据。

案情（为什么值得单独一个套件）
------------------------------
判据 ``tools/_verify_ci_fixture_sync.py`` 早在 2026-10-11 那次「工程模板改了、CI 夹具没跟上
⇒ 新鲜 clone 重放 5 个宏补丁套件全红」的事故后就立了；§158 又让漂移在真机轮收尾那一刻**可见**。
但"处理"一直是人肉动作（复制四个文件 + 手工备份旧的那份），口径只写在 ``memory/工作现场.md``。
本套件守的是这个新工具**唯一的价值来源**：它替你动手，但**必须**由你显式决定动手。

六条判据（缺一条就不该上生产）
------------------------------
① 默认 dry：不加 ``--apply`` ⇒ 一个字节都不写，计划照样打全（含两侧 sha256 前缀）。
② 覆盖前先备份：镜像侧旧副本必须原样落进备份目录，否则不可回退。
③ 多余文件默认**不删**（删仓库外的文件比复制风险高一级），要删得显式 ``--prune``。
④ 运行产物目录（``__e2e_run`` / ``backups``）永不被同步 —— 那等于把测试痕迹洗成 CI 基准。
⑤ 环境缺失 ⇒ rc=2 显式 SKIP（**不等于成功**）：工程 ``data/`` 或镜像目录不在场都要响。
⑥ ``dev.py sync-fixtures`` 是**透传**：下游参数原样到达，本入口不得自己再解析一遍语义。

⚠ 所有用例都在 ``tmp_path`` 里造两份目录树 ⇒ **绝不**碰真实的
``C:\\Users\\ZCX\\<ci-fixtures>\\data``（那台机的镜像是 CI 的唯一数据源，测试不该动它）。
"""
from __future__ import annotations

import os
import sys

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(_ROOT, "tools"), os.path.join(_ROOT, "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import _sync_ci_fixtures as sync  # noqa: E402  被检对象
import _verify_ci_fixture_sync as guard  # noqa: E402  同源判据（同步器不得自夸一致）


def _tree(base, files: dict[str, str]) -> str:
    """按「相对路径 → 内容」造一棵目录树，返回根路径。

    ⚠ 空 `files` 也要把根目录建出来 —— 同步器把"镜像目录不存在"当成**环境缺失**（rc=2
    显式 SKIP），第一版忘了这条 ⇒ 两个用例被误判成"工具坏了"，其实是用例自己在骗自己。
    """
    os.makedirs(base, exist_ok=True)
    for rel, content in files.items():
        fp = os.path.join(base, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(fp) or base, exist_ok=True)
        with open(fp, "wb") as fh:
            fh.write(content.encode("utf-8"))
    return base


def _text_at(path: str) -> str:
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8")


def _pair(tmp_path, proj_files, fix_files):
    proj = _tree(str(tmp_path / "data"), proj_files)
    fix = _tree(str(tmp_path / "mirror"), fix_files)
    return proj, fix


def _argv(root: str, fixture: str, *extra: str) -> list[str]:
    return ["--root", root, "--fixture-dir", fixture, *extra]


# --------------------------------------------------------------------------- #
# ① 默认 dry：不写盘
# --------------------------------------------------------------------------- #
def test_default_is_dry_and_still_prints_full_plan(tmp_path, capsys) -> None:
    proj, fix = _pair(tmp_path, {"templates/模板.xlsm": "NEW", "b.txt": "same"},
                      {"b.txt": "same"})
    rc = sync.main(_argv(str(tmp_path), fix))
    out = capsys.readouterr().out

    assert rc == 0, out
    assert "未写盘" in out, "默认模式必须明说自己没写"
    assert "补 1" in out and "templates/模板.xlsm" in out, "计划要点名到文件"
    assert not os.path.exists(os.path.join(fix, "templates", "模板.xlsm")), "dry 却写进了镜像"


# --------------------------------------------------------------------------- #
# ② 覆盖前先备份（可回退）
# --------------------------------------------------------------------------- #
def test_apply_copies_and_backs_up_the_old_mirror_copy(tmp_path) -> None:
    proj, fix = _pair(tmp_path, {"_uat_user/日报表.xlsm": "NEW"},
                      {"_uat_user/日报表.xlsm": "OLD"})
    backup = str(tmp_path / "bk")
    rc = sync.main(_argv(str(tmp_path), fix, "--apply", "--backup-dir", backup))
    assert rc == 0, "同步后与守卫口径一致 ⇒ 应当 0"
    assert _text_at(os.path.join(fix, "_uat_user", "日报表.xlsm")) == "NEW"
    assert _text_at(os.path.join(backup, "_uat_user", "日报表.xlsm")) == "OLD", \
        "覆盖前没备份旧镜像 ⇒ 这次动作不可回退"
    assert guard.sync_problems(proj, fix) == [], "同步器自称一致而守卫不认 ⇒ 两边各一套口径"


# --------------------------------------------------------------------------- #
# ③ 多余文件：默认不删，--prune 才删（且同样先备份）
# --------------------------------------------------------------------------- #
def test_extra_files_are_reported_not_deleted_by_default(tmp_path, capsys) -> None:
    _tree(str(tmp_path / "data"), {"a.txt": "A"})
    fix = _tree(str(tmp_path / "mirror"), {"a.txt": "A", "stray.log": "X"})

    rc = sync.main(_argv(str(tmp_path), fix, "--apply", "--backup-dir", str(tmp_path / "bk1")))
    out = capsys.readouterr().out
    assert "--prune" in out, "报告必须把「要真一致请加 --prune」说出来"
    assert os.path.isfile(os.path.join(fix, "stray.log")), "没给 --prune 就删了仓库外的文件"
    assert rc == 1, "镜像里还留着工程侧没有的文件 ⇒ 守卫仍判红，同步器不得自称成功"

    rc = sync.main(_argv(str(tmp_path), fix, "--apply", "--prune",
                         "--backup-dir", str(tmp_path / "bk2")))
    out2 = capsys.readouterr().out
    assert rc == 0, out2
    assert not os.path.exists(os.path.join(fix, "stray.log"))
    assert _text_at(str(tmp_path / "bk2" / "stray.log")) == "X", "删除前必须留底"


# --------------------------------------------------------------------------- #
# ④ 运行产物目录永不被同步（白名单与守卫同源）
# --------------------------------------------------------------------------- #
def test_run_product_directories_are_never_synced(tmp_path) -> None:
    proj = _tree(str(tmp_path / "data"), {
        "templates/模板.xlsm": "BASE",
        "fixtures/_测试基准/__e2e_run/副本.xlsm": "RUN",
        "backups/汇总表_自动备份_20261101.xlsm": "BAK",
    })
    fix = _tree(str(tmp_path / "mirror"), {"templates/模板.xlsm": "BASE"})
    pl = sync.plan(proj, fix)
    rels = [r for r, _a, _b in pl["missing"] + pl["drift"] + pl["extra"]]
    assert rels == [], "运行产物目录被列进同步计划 ⇒ 会把测试痕迹当 CI 基准推出去"
    assert not os.path.exists(os.path.join(fix, "__e2e_run"))


# --------------------------------------------------------------------------- #
# ⑤ 环境缺失 = 显式 SKIP，不是成功
# --------------------------------------------------------------------------- #
def test_missing_environment_skips_loudly(tmp_path, capsys) -> None:
    """⚠ 两个方向的"环境缺失"都得单独验 —— 变异实证 M5 实测咬出过：只测"工程 data/ 不在场"
    时，把"镜像目录不在场"那一支改成 `return 0` 照样全绿（用例根本没走到那支）。"""
    empty_root = str(tmp_path / "no_repo")
    os.makedirs(empty_root)
    assert sync.main(_argv(empty_root, str(tmp_path / "no_mirror"))) == 2, \
        "工程 data/ 不在场却返回 0 = 把「没验」读成「过了」"
    out = capsys.readouterr().out
    assert "SKIP" in out and "无从取真值" in out, out

    # 另一支：工程 data/ 在、镜像不在 ⇒ 也必须 rc=2 且明说"不等于已同步"
    _tree(str(tmp_path / "data"), {"a.txt": "A"})
    missing_mirror = str(tmp_path / "镜像还没建")
    assert sync.main(_argv(str(tmp_path), missing_mirror)) == 2, \
        "镜像目录不在场却返回 0 = 把「没同步」读成「已同步」"
    out2 = capsys.readouterr().out
    assert "SKIP" in out2 and "不等于已同步" in out2, out2


# --------------------------------------------------------------------------- #
# ⑥ dev.py 是透传，不自己解析下游语义
# --------------------------------------------------------------------------- #
def test_dev_passthrough_forwards_flags_without_reinterpreting(tmp_path) -> None:
    """``dev.py sync-fixtures`` 必须把 ``--root/--fixture-dir/--apply`` 原样送到下游。

    判据是**行为**的：走一次真实子进程，看镜像有没有被写 —— 如果 ``dev.py`` 自己吞掉了
    ``--apply``（或 argparse 抢去解析），下游只会收到被改写的参数 ⇒ 镜像不动 / rc 非 0。
    """
    import dev as dev_mod  # noqa: PLC0415

    _tree(str(tmp_path / "data"), {"x.txt": "NEW"})
    fix = _tree(str(tmp_path / "mirror"), {})

    rc = dev_mod.cmd_sync_fixtures(type(
        "A", (), {"sync_args": _argv(str(tmp_path), fix, "--apply",
                                     "--backup-dir", str(tmp_path / "bk"))})())
    assert rc == 0, "透传链路（dev.py → _sync_ci_fixtures.py --apply）应当跑通"
    assert os.path.isfile(os.path.join(fix, "x.txt")), "--apply 被吞掉了 ⇒ 镜像没动"
    assert _text_at(os.path.join(fix, "x.txt")) == "NEW"
    assert guard.sync_problems(os.path.join(str(tmp_path), "data"), fix) == []


# --------------------------------------------------------------------------- #
# 路径护栏（⑤ 的补充：Windows 的 isabs 认不出 /abs 与 UNC）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("evil", ["/etc/passwd", "//server/share/x", "../out.txt",
                                  "C:/Windows/x", "..\\out.txt", "a/../../b", ""])
def test_unsafe_relative_paths_are_refused(evil: str) -> None:
    assert not sync._safe_rel(evil), "非法相对路径被放行 ⇒ 可能写到镜像目录之外"


@pytest.mark.parametrize("good", ["templates/模板.xlsm", "a/b/c.txt", "a/./b.txt"])
def test_safe_relative_paths_are_accepted(good: str) -> None:
    assert sync._safe_rel(good), "合法相对路径被误拒 ⇒ 同步器会漏文件"


def test_selftest_reports_no_problems() -> None:
    """守卫自己也得有牙：``--selftest`` 的五类注入必须全过（它本轮真抓出过一处缺陷）。"""
    assert sync.selftest() == 0, "同步器的判别力自检判红 ⇒ 别把工具当可信手段用"


if __name__ == "__main__":  # pragma: no cover - 允许直接跑本文件
    raise SystemExit(pytest.main([__file__, "-q", "--no-header", "-p", "no:cacheprovider"]))
