"""tools/release.py 的行为守卫（2026-10-11 P2-g 整改补齐）。

为什么补：`dist_archive_plan` / `archive_stale_dist` 是本轮 E9 新增的**带
`shutil.move` 副作用**的归档逻辑，此前全仓只有 `release.py` 自身与注释引用它
——**零测试**。`_verify_dist_hygiene.py --selftest` 走的是 `hygiene_problems`，
并不是这条归档路径；`release.py --selftest` 也只跑 `check_manual_version`。
无判别力的归档代码一旦失准，会把**当前交付件**卷走（比不归档严重得多）。

另外钉住「README 计算必须先于任何副作用」这条次序不变量（见 release.py 内注释）。
"""
from __future__ import annotations

import os
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from tools import _gen_release_artifacts as gen  # noqa: E402 — 发版产物生成器
from tools import _lib as lib  # noqa: E402 — 版本段比对口径的单一源（§161）
from tools import release as rel  # noqa: E402


def _mk_dist(tmp_path, names):
    dist = tmp_path / "dist"
    dist.mkdir()
    for n in names:
        (dist / n).write_bytes(b"MZ")
    return dist


def test_render_manual_uses_usage_source_and_injects_build_version(tmp_path):
    """随包手册必须来自 docs/USAGE.md，并带上本次 exe 构建版本。"""
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "USAGE.md").write_text("# 使用手册\n\n正文内容\n", encoding="utf-8")
    text = rel.render_manual(str(tmp_path), "2026.12.5.2012", "2026-12-05")
    assert "对应 exe" in text and "2026.12.5.2012" in text
    assert "正文内容" in text
    assert text.count("# 使用手册") == 0, "生成手册不应保留源文档的重复 H1"
    assert rel.check_manual_text(text, "2026.12.5.2012") == []


def test_render_manual_missing_source_is_explicit(tmp_path):
    """手册源缺失必须显式失败，不能回落陈旧副本。"""
    try:
        rel.render_manual(str(tmp_path), "2026.12.5.2012")
    except RuntimeError as exc:
        message = str(exc).replace("\\", "/")
        assert "docs/USAGE.md" in message
    else:
        raise AssertionError("手册源缺失时未显式失败")


def test_blocked_build_is_refused_before_packaging(tmp_path):
    """已证伪的 .1606 构建必须在读手册/出包前被显式拒绝。"""
    version = tmp_path / "src" / "monitor_tool" / "utils" / "version.py"
    version.parent.mkdir(parents=True)
    version.write_text('__version__ = "2026.10.21"\n', encoding="utf-8")
    assert rel.blocked_build_reason("2026.10.21.1606")
    assert rel.blocked_build_reason("2026.10.21.2251") is None
    assert rel.main(["--root", str(tmp_path), "--build-hhmm", "1606"]) == 2


def test_update_manifest_uses_real_installer_and_requires_https(tmp_path):
    """更新清单从真实安装包取哈希/大小，且拒绝明文 HTTP。"""
    installer = tmp_path / "setup.exe"
    installer.write_bytes(b"signed-installer")
    manifest = gen.build_update_manifest(
        "2026.12.5.2221", str(installer),
        installer_url="https://updates.example.test/setup.exe",
        notes_url="https://updates.example.test/notes.html",
        published_at="2026-12-05T22:21:00+08:00")
    assert manifest["installer"]["size"] == len(b"signed-installer")
    assert manifest["installer"]["sha256"] == gen.hashlib.sha256(b"signed-installer").hexdigest()
    try:
        gen.build_update_manifest(
            "2026.12.5.2221", str(installer),
            installer_url="http://updates.example.test/setup.exe",
            notes_url="https://updates.example.test/notes.html")
    except ValueError:
        pass
    else:
        raise AssertionError("更新清单接受了明文 HTTP 安装包地址")


def test_archive_plan_keeps_current_deliverables(tmp_path):
    """白名单内的**当前 exe 与同构建号安装器**绝不可被归档（卷走=交付灾难）。"""
    exe = rel.EXE_NAME
    installer = "%s_安装器_%s.exe" % (exe[:-4], "2026.10.11.2139")
    dist = _mk_dist(tmp_path, [exe, installer])
    plan = rel.dist_archive_plan(str(dist), "2026.10.11.2139")
    assert plan == [], f"白名单内的当前交付件不得出现在归档计划里：{plan}"
    # 归档执行后两者必须仍在原位
    moved = rel.archive_stale_dist(str(dist), "2026.10.11.2139")
    assert moved == []
    assert (dist / exe).exists() and (dist / installer).exists(), \
        "当前交付 exe / 安装器被归档了（= 发版产物丢失）"


def test_archive_plan_archives_stale_and_old(tmp_path):
    """白名单外的历史安装器与 _OLD勿交付 改名件都必须进归档计划。"""
    exe = rel.EXE_NAME
    installer = "%s_安装器_%s.exe" % (exe[:-4], "2026.10.11.2139")
    old_installer = "%s_安装器_%s.exe" % (exe[:-4], "2026.10.11.1656")
    old_marked = "%s_OLD勿交付.exe" % exe[:-4]
    dist = _mk_dist(tmp_path, [exe, installer, old_installer, old_marked, "readme.txt"])
    full = "2026.10.11.2139"
    plan = rel.dist_archive_plan(str(dist), full)
    names = sorted(os.path.basename(s) for s, _ in plan)
    assert names == sorted([old_installer, old_marked]), \
        f"归档计划不对：{names}（非 exe 与白名单项都应被排除）"
    for _, dst in plan:
        assert os.path.join("archive", full) in dst, \
            f"归档目标必须在 dist/archive/<构建号>/ 下：{dst}"

    moved = rel.archive_stale_dist(str(dist), full)
    assert len(moved) == 2
    for src, dst in moved:
        assert not os.path.exists(src), f"归档后源文件应已移走：{src}"
        assert os.path.exists(dst), f"归档后目标文件必须存在：{dst}"
    assert (dist / exe).exists() and (dist / installer).exists()


def test_archive_plan_is_side_effect_free(tmp_path):
    """dist_archive_plan 是**纯函数**：算计划不得动磁盘（守卫与 --dry-run 复用它）。"""
    exe = rel.EXE_NAME
    stale = "%s_OLD勿交付.exe" % exe[:-4]
    dist = _mk_dist(tmp_path, [exe, stale])
    before = sorted(os.listdir(dist))
    rel.dist_archive_plan(str(dist), "2026.10.11.2139")
    assert sorted(os.listdir(dist)) == before, \
        "dist_archive_plan 竟然有 IO 副作用（守卫与 dry-run 会误伤磁盘）"


def test_archive_plan_missing_dir_is_not_crash(tmp_path):
    """dist 不存在时返回空计划而不是抛异常（首次构建 / 干净 clone 的常态）。"""
    assert rel.dist_archive_plan(str(tmp_path / "nope"), "2026.10.11.2139") == []


# --------------------------------------------------------------------------- #
# E9b（§123 轮 P2-5）：非交付物隔离器
#
# 为什么这批用例必须存在：``non_deliverable_plan`` / ``quarantine_non_deliverables``
# 带 `shutil.move`，搬的是**用户汇总表备份**这类不可再生数据。搬错方向（把交付件
# 卷走）或根本没搬（只判红不清理）都是事故，而守卫自己的 --selftest 走的是
# ``hygiene_problems``，不覆盖执行路径。
# --------------------------------------------------------------------------- #

def _mk_dirty_dist(tmp_path, full):
    """造一个"刚跑完真机 E2E 的 dist"：两件产物 + 归档区 + 业务数据 + 运行痕迹。"""
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / rel.EXE_NAME).write_bytes(b"MZ")
    (dist / ("%s_安装器_%s.exe" % (rel.EXE_NAME[:-4], full))).write_bytes(b"MZ")
    (dist / rel.ARCHIVE_DIR_NAME).mkdir()
    (dist / "backups").mkdir()
    (dist / "backups" / "汇总表_外壳E2E.自动备份_20261026-094800.xlsm").write_bytes(b"PK")
    (dist / "logs").mkdir()
    (dist / "logs" / "crash-125700.log").write_bytes(b"x")
    (dist / "随手记.txt").write_text("note", encoding="utf-8")
    return dist


def test_non_deliverable_plan_whitelist_is_exactly_three(tmp_path):
    """计划项 = **一切白名单外条目**：交付 exe / 当版安装器 / archive/ 之外的都算。"""
    full = "2026.10.26.0948"
    dist = _mk_dirty_dist(tmp_path, full)
    plan = rel.non_deliverable_plan(str(dist), full)
    names = sorted(os.path.basename(s) for s, _ in plan)
    assert names == ["backups", "logs", "随手记.txt"], f"隔离计划不对：{names}"
    for _, dst in plan:
        assert os.path.join(rel.ARCHIVE_DIR_NAME, rel.QUARANTINE_DIR_NAME, full) in dst, \
            f"隔离目标必须在 dist/{rel.ARCHIVE_DIR_NAME}/{rel.QUARANTINE_DIR_NAME}/<构建号>/ 下：{dst}"


def test_non_deliverable_plan_is_side_effect_free(tmp_path):
    """算计划不得动磁盘（守卫、--dry-run、--quarantine 预览都复用它）。"""
    dist = _mk_dirty_dist(tmp_path, "2026.10.26.0948")
    before = sorted(os.listdir(dist))
    rel.non_deliverable_plan(str(dist), "2026.10.26.0948")
    assert sorted(os.listdir(dist)) == before, "non_deliverable_plan 有 IO 副作用"


def test_quarantine_moves_business_data_off_the_deliverable_surface(tmp_path):
    """执行后：业务数据离开顶层但**一个都没丢**，交付两件与 archive/ 原封不动。"""
    full = "2026.10.26.0948"
    dist = _mk_dirty_dist(tmp_path, full)
    moved = rel.quarantine_non_deliverables(str(dist), full)
    assert len(moved) == 3
    assert sorted(os.listdir(dist)) == sorted([
        rel.EXE_NAME, "%s_安装器_%s.exe" % (rel.EXE_NAME[:-4], full), rel.ARCHIVE_DIR_NAME])
    q = dist / rel.ARCHIVE_DIR_NAME / rel.QUARANTINE_DIR_NAME / full
    assert (q / "backups" / "汇总表_外壳E2E.自动备份_20261026-094800.xlsm").is_file(), \
        "自动备份被搬走却没落到隔离区（= 用户数据丢失）"
    assert (q / "logs" / "crash-125700.log").is_file()
    assert (q / "随手记.txt").is_file()


def test_quarantine_runs_after_stale_archive_so_history_stays_in_build_dir(tmp_path):
    """流水线次序判据：历史 exe 归 ``archive/<构建号>/``，本隔离器不得把它抢进 ``_非交付物/``。"""
    full = "2026.10.26.0948"
    dist = _mk_dirty_dist(tmp_path, full)
    stale = dist / ("%s_安装器_2026.10.20.2130.exe" % rel.EXE_NAME[:-4])
    stale.write_bytes(b"MZ")
    rel.archive_stale_dist(str(dist), full)
    moved = rel.quarantine_non_deliverables(str(dist), full)
    assert stale.name not in [os.path.basename(s) for s, _ in moved], \
        "历史 exe 已被归档，却又被隔离器搬了一次（去处口径分家）"
    assert (dist / rel.ARCHIVE_DIR_NAME / full / stale.name).is_file()


def test_quarantine_plan_never_double_books_archive_claimed_entries(tmp_path):
    """计划口径一致（§123 轮 dry-run 实测踩到）：归档计划**认领过**的源路径，
    隔离计划**不得**再列 —— 否则 `--dry-run` 把同一个文件报成两笔「要搬」，
    而真实执行靠「归档先跑、隔离再算」的时间差兜底，计划与执行对不上。
    （归档**失败留原位**的那条也由同一 skip 兜底：宁可让卫生守卫继续大声判红，
    也不许换个地方悄悄藏起来。）"""
    full = "2026.10.26.0948"
    dist = _mk_dirty_dist(tmp_path, full)
    stale = dist / ("%s_安装器_2026.10.20.2130.exe" % rel.EXE_NAME[:-4])
    stale.write_bytes(b"MZ")
    arch = rel.dist_archive_plan(str(dist), full)
    assert [os.path.basename(s) for s, _ in arch] == [stale.name], f"归档计划不对：{arch}"
    q = rel.non_deliverable_plan(str(dist), full, skip={s for s, _ in arch})
    assert stale.name not in [os.path.basename(s) for s, _ in q], \
        f"归档已认领的条目又被隔离计划列了一次：{q}"
    # 没被归档认领的条目照常在隔离计划里（backups/ logs/ 随手记.txt）
    assert sorted(os.path.basename(s) for s, _ in q) == ["backups", "logs", "随手记.txt"]
    # 不传 skip ⇒ 行为不变（两处执行路径与旧调用兼容）
    q0 = rel.non_deliverable_plan(str(dist), full)
    assert stale.name in [os.path.basename(s) for s, _ in q0]


def test_quarantine_is_idempotent_when_target_dir_already_exists(tmp_path):
    """同名条目二次隔离：不得抛 FileExistsError 中断发版（shutil.move 会并入既有目录）。"""
    full = "2026.10.26.0948"
    dist = _mk_dirty_dist(tmp_path, full)
    assert len(rel.quarantine_non_deliverables(str(dist), full)) == 3
    (dist / "backups").mkdir()                      # 又跑了一次真机 E2E，备份重新长出来
    (dist / "backups" / "新的.自动备份.xlsm").write_bytes(b"PK")
    moved = rel.quarantine_non_deliverables(str(dist), full)
    assert [os.path.basename(s) for s, _ in moved] == ["backups"], f"二次隔离计划不对：{moved}"
    assert not (dist / "backups").exists(), "顶层还留着业务数据目录"


def test_quarantine_missing_dir_is_not_crash(tmp_path):
    """dist 不存在（CI 干净 clone）⇒ 空计划，不抛。"""
    assert rel.quarantine_non_deliverables(str(tmp_path / "nope"), "2026.10.26.0948") == []


def test_quarantine_tolerates_a_locked_entry(monkeypatch, tmp_path):
    """搬不动（文件被占用 / WinError 5）⇒ 留痕 + 保留原位，**不得**炸掉发版第 ⑦ 步。

    真实场景：exe 正从 dist/ 启动着，``dist/logs/*.txt`` 被持有句柄。
    判据用 monkeypatch 注入 OSError，不依赖真实锁（否则用例本身不稳）。
    """
    full = "2026.10.26.0948"
    dist = _mk_dirty_dist(tmp_path, full)
    real_move = rel.shutil.move

    def _boom(src, dst, *a, **kw):
        if os.path.basename(src) == "logs":
            raise OSError(13, "Permission denied", src)
        return real_move(src, dst, *a, **kw)

    monkeypatch.setattr(rel.shutil, "move", _boom)
    moved = rel.quarantine_non_deliverables(str(dist), full)          # 不抛
    assert [os.path.basename(s) for s, _ in moved] == ["backups", "随手记.txt"], \
        f"锁住一项就把其它项也带崩了：{moved}"
    assert (dist / "logs").is_dir(), "搬不动的条目必须留在原位（静默消失 = 数据丢失）"


def test_readme_computed_before_side_effects():
    """【P2-g 修复】update_readme() 必须**先于**任何副作用调用。

    原顺序：归档旧 zip → 写新 zip → 归档 dist → update_readme()（会抛
    RuntimeError）。一旦最后一步抛错，现场就是「旧 zip 已移走 + 新 zip 已生成 +
    dist 历史件已归档 + README 未更新」——不可逆副作用已发生，状态自相矛盾。
    本用例钉住次序：源码中 update_readme 的调用行号必须**小于**第一个产生
    副作用的行号（归档 zip / 写 zip / 归档 dist）。

    判别力：把 `new_readme = update_readme(...)` 挪回原位（dist 归档之后）即变红。
    """
    import re
    src_path = rel.__file__
    with open(src_path, encoding="utf-8") as fh:
        lines = fh.readlines()

    # 只在**真实执行段**（最后一个顶层 def 之后 = main）里比对次序：
    # 更早的 helper（archive_stale_dist 等）本来就含 shutil.move，与本断言无关。
    exec_start = max(i for i, l in enumerate(lines, 1) if l.startswith("def "))

    side_effect_pats = [
        r"^\s*shutil\.move\(src, dst\)",                     # 归档上一版 zip
        r"^\s*zf\.write\(exe_path",                          # 写新 zip
        r"^\s*for src, dst in archive_stale_dist\(",         # 归档 dist 历史件
    ]
    first_side = next((i for i, l in enumerate(lines, 1)
                       if i > exec_start
                       and any(re.search(p, l) for p in side_effect_pats)), None)
    assert first_side is not None, "未找到真实执行段的副作用行（release.py 结构变了？）"

    calls = [i for i, l in enumerate(lines, 1)
             if i > exec_start and re.search(r"=\s*update_readme\(", l)]
    assert len(calls) == 1, f"真实执行段应只有一处 update_readme 调用，实际 {calls}"
    assert calls[0] < first_side, (
        f"update_readme() 在第 {calls[0]} 行调用，但第一个副作用在第 {first_side} 行"
        "——README 计算失败会留下『zip 已写、归档已做、README 未更新』的半完成状态")


def test_dry_run_plan_prints_the_version_the_writer_writes():
    """--dry-run 的「README 更新」计划必须与 `update_readme` **真写的字节**同号（§191）。

    为什么钉这条：发版前操作者核对的就是这几行（A31 之后更把它当"人读一遍"的依据），
    而原实现打的是三段语义版本（`v2026.11.04`）、真写的是四段全版本（`v2026.11.4.0906`）
    ⇒ 计划与产出不是同一个号 ⇒ 照计划核对现场必然核对不上。
    判别力：把 `readme_plan_lines` 里的 `new_full` 改回 `sem` ⇒ 本用例判红。
    """
    import re
    readme = rel.load_readme(_ROOT)            # 发版第⑦步真正要改的那本（release/README.md）
    old = rel.parse_current_version_block(readme)
    sem, full = "2026.11.99", "2026.11.99.1234"
    date, desc = "2026-11-99", "计划核对用例"
    plan = "\n".join(rel.readme_plan_lines(old, full, date, desc,
                                           rel.ZIP_PREFIX + full + ".zip", readme))
    # ① 计划里出现的版本号**只允许两种**：新全版本、旧语义版本（三段形态一出现就说明
    #    计划又在用另一种尺子说话）
    # 只认**至少两段**的版本号：发版摘要里出现「《升级路线图》v4」这类**版本代次**是正常散文，
    # 把它当成"第三种号形态"会让这条判据变成对文案的禁令（§369 实测误红）。
    # 判据要守的不变量不变：计划里的**版本号**只能是「新全版本」与「旧全版本」两种形态。
    toks = set(re.findall(r"v(\d+\.\d+(?:\.\d+)*)", plan))
    assert toks == {full, old["sem"]}, f"计划里的版本号形态不对：{sorted(toks)}"
    # ② 计划印的那个号 == 真写进 README 头行的号
    written = rel.update_readme(readme, old, sem, full, desc, date)
    label = old.get("label") or rel.HEADER_LABELS[0]
    assert "**%s：v%s**" % (label, full) in written, written[:400]
    # ③ 历史表那一条：**按前缀定位，不按行号**。
    #    §266 实测教训：原来写死 `splitlines()[2]`，而计划在"同号重发"分支下第 3 行是
    #    「不插入」提示、数量也可能不同 ⇒ 一旦真实 README 的历史表里恰好已有当前头行那一版，
    #    这行就 IndexError（**那是合法状态**，出包后跑主套件才会遇到 ⇒ 长期没被看见）。
    hist = [x for x in plan.splitlines() if "历史版本表" in x]
    assert len(hist) == 1, hist
    if "插入：" in hist[0]:
        row = hist[0].split("插入：", 1)[1].strip()
        assert row in written, f"计划承诺的历史表行没被真写出来：{row}"
    else:
        # 去重分支：计划说「不插入」⇒ 写侧不得多出该版本行（④ 另有一份计数对账）
        assert "不插入" in hist[0], hist[0]

    # ③b **数据卫生：当前版不得出现在历史表里**（§266 自抓）
    #    起因：出包前手工把头行改成新版本 ⇒ release.py 把"旧版"读成新版
    #    ⇒ 历史表被插进一条「| v新版 | … | archive/（已被 v新版 取代） |」——**自我取代**。
    #    这条判据只读真实 README，不动任何文件；命中即判红并点名那一行。
    _hist_rows = [ln for ln in readme.splitlines()
                  if ln.strip().startswith("| v") and "archive/" in ln]
    _self = [ln for ln in _hist_rows if ("| v%s |" % old["sem"]) in ln]
    assert not _self, ("当前版出现在历史表里（自我取代 —— 出包前手改头行的后果）：%s"
                       % (_self[0][:120],))

    # ④ 去重分支也要同形：拿**刚被写过一遍**的 README 再算一次计划 ⇒
    #    计划必须说「不插入」，而写侧真的不再多插一行（原 dry-run 在这里会承诺一行
    #    「v2026.11.4.0906 已被 v2026.11.4.0906 取代」——写侧根本不会写它）
    full2 = "2026.11.99.2359"
    again = rel.readme_plan_lines(old, full2, date, desc,
                                 rel.ZIP_PREFIX + full2 + ".zip", written)
    assert any("不插入" in x for x in again), again
    key = "| v%s |" % old["sem"]
    assert rel.update_readme(written, old, sem, full2, desc, date).count(key) \
        == written.count(key), "写侧去重与计划说的不一致"
# ---------------------------------------------------------------------------
# §192 · OPT-1：版本轴判定进机器（陷阱 A31 的机制化）
#
# 起因：本仓口径是「语义版本 = 发布日期」⇒ 同一天再发**只换构建号**。§190 我把它当
# patch 递增 bump 成 `2026.11.05` 并真构建 + 签出一枚 `2026.11.5.0851`（版本资源写着
# 未来的一天），而 `_verify_installer_version` / `_verify_doc_meta` 当时全绿 ——
# 它们守"一致"，不守"口径"。⇒ 口径必须交给机器判，人读只是最后一道复核。
# ---------------------------------------------------------------------------

def test_same_day_release_state_is_the_axis_not_a_patch_bump():
    """同日再发：语义版本**不变**；两个形态（补零 / 不补零）必须不同。"""
    st = rel.same_day_release_state("2026-11-04", ["2026-11-04", "2026-11-03"])
    assert st["already_today"] is True and "只换构建号" in st["why"], st
    assert st["semantic"] == "2026.11.04", st          # 文档口径：日补零
    assert st["build_prefix"] == "2026.11.4", st       # exe 版本资源：日**不**补零（陷阱 A15）
    assert st["semantic"] != st["build_prefix"], "两个形态相等 ⇒ 迟早写出一枚未来一天的产物"
    st2 = rel.same_day_release_state("2026-11-05", ["2026-11-04"])
    assert st2["already_today"] is False and st2["semantic"] == "2026.11.05", st2
    st3 = rel.same_day_release_state("2026-12-01", [])
    assert st3["semantic"] == "2026.12.01" and st3["build_prefix"] == "2026.12.1", st3


def test_tag_dates_come_from_tags_not_commit_text(monkeypatch):
    """取数走 `git tag`（不是 `git log --grep`），且只认发版形态的 tag。"""
    seen: dict = {}

    class _P:
        stdout = ("v2026.11.4.0906\t2026-11-04\n"
                  "v2026.11.4.0149\t2026-11-04\n"
                  "v-not-a-release\t2026-10-01\n"
                  "notes-2026\t2026-09-09\n")
        returncode = 0

    def fake_run(cmd, **kw):
        seen["cmd"] = list(cmd)
        return _P()

    monkeypatch.setattr(subprocess, "run", fake_run)
    dates = rel.tag_creation_dates(_ROOT)
    assert dates == ["2026-11-04", "2026-11-04"], dates
    assert "tag" in seen["cmd"], "没走 git tag ⇒ 又变成靠提交文案判（改文案即静默失明）"
    assert not any("--grep" in a for a in seen["cmd"]), seen["cmd"]

# ---------------------------------------------------------------------------
# §161 轮：版本段比对口径（前导零假红的根治）—— 单源在 tools/_lib.py
#
# 起因：exe 的 FileVersion 是 Windows **数值**四段，存不下前导零 ⇒ 语义源 `2026.11.01`
# 打进 exe 必然变成 `2026.11.1`。此前 `_verify_exe_icon` 与 `_verify_dist_freshness`
# 各按**字符串**比前三段 ⇒ 日号 <10 的那天**两条守卫同时假红**（本轮构建时实测撞到，
# 记入工程陷阱清单 A15）。这里钉三件事：数值化、真漂移仍判红、读不出判红不判绿。
# ---------------------------------------------------------------------------


def test_release_date_parts_is_numeric(tmp_path):
    """版本段按**数值**取：前导零差异必须同段相等，段数不足/非数字必须取不出。"""
    assert lib.release_date_parts("2026.11.01") == (2026, 11, 1)
    assert lib.release_date_parts("2026.11.1.1214") == (2026, 11, 1), \
        "exe 侧（去零）与源侧（补零）必须折成同一三元组"
    assert lib.release_date_parts("2026.10.31.2006") == (2026, 10, 31)
    assert lib.release_date_parts("2026.11") is None, "不足三段 ⇒ 判不出，不许补零猜"
    assert lib.release_date_parts("2026.-11.1") is None, "非数字段 ⇒ 判不出"
    assert lib.release_date_parts("2026.11.1.x") == (2026, 11, 1), \
        "第四段（构建时分）不参与版本段判定 —— 只有前三段里的坏值才算读不出"
    assert lib.release_date_parts("2026.11.x.1214") is None, "前三段混进字母 ⇒ 判不出"
    assert lib.release_date_parts("") is None
    assert lib.release_date_parts(str(tmp_path / "不存在")) is None


def test_same_release_date_three_states():
    """三态必须可区分：一致 / 不一致 / **读不出**（读不出不是通过）。"""
    assert lib.same_release_date("2026.11.1.1214", "2026.11.01") is True
    assert lib.same_release_date("2026.11.2.1214", "2026.11.01") is False, \
        "日号差一天是真漂移，必须判不一致"
    assert lib.same_release_date("2026.10.31.2006", "2026.11.01") is False
    assert lib.same_release_date("乱写", "2026.11.01") is None
    assert lib.same_release_date("2026.11.1", "") is None


def test_freshness_guard_selftest_passes():
    """`_verify_dist_freshness --selftest` 是本判据的判别力载体：必须 rc=0。

    它内部对「同一版本（无前导零）/ 真漂移 / 源读不出」三支各有一次期望断言 ⇒
    把 `_lib` 的比较改回字符串比、或短路成恒真，都会让这里判红（变异实证见 §161 日志）。
    """
    import subprocess
    p = subprocess.run([sys.executable, os.path.join(_ROOT, "tools", "_verify_dist_freshness.py"),
                        "--selftest"], capture_output=True, cwd=_ROOT)
    assert p.returncode == 0, (
        "新鲜度守卫自检判红：%s" % p.stdout.decode("utf-8", "replace")[-400:])


def test_real_exe_version_agrees_with_source_numerically():
    """真实产物对账：本机 dist/ 的 exe 版本段必须与 version.py 数值一致。

    ⚠ 干净 clone（CI）没有 dist/ ⇒ 显式 SKIP（不等于通过）。
    """
    import pytest

    from tools import _verify_dist_freshness as fresh
    from tools import _verify_exe_icon as icon

    exe = os.path.join(_ROOT, "dist", rel.EXE_NAME)
    if not os.path.isfile(exe):
        # 四要素内联（A-37 · WP-05）：干净检出 / CI runner 没有 dist ⇒ 部分跳过须自带凭据。
        pytest.skip("本机未构建 dist/%s ⇒ 无产物可对账（**跳过 ≠ 通过**）"
                    " | 四要素：原因=本机未构建 dist 产物（干净检出 / CI runner 常态）；"
                    "责任人=维护者；补跑=发版列车重建后跑 PACK 套件（或完整门禁 --with-pack）；"
                    "复核=2027-06-30" % rel.EXE_NAME)
    got = icon.pe_file_version(exe)
    src = fresh._source_release_version()
    assert lib.same_release_date(got, src) is True, \
        "exe 版本段 %s 与源 %s 数值不一致（构建号或 version.py 漂移）" % (got, src)


def test_ver_seg_sees_both_spellings_of_the_same_release():
    """A15 的**第二形态**：正则按"两位月/日"写 ⇒ 不补零的构建号一个都匹配不到 ⇒ 对账静默失明。

    本轮实测（§161 发版当天）：`\\d{4}\\.\\d{2}\\.\\d{2}` 对 `2026.11.1.1214` **不匹配**
    ⇒ `_verify_doc_meta` 的"最近正式发版 / 构建版本 / 构建号"三轴命中数掉到 **0**，
    `actual_last_release()` 停在上一版 `2026.10.31.2006`，而守卫照样打 **PASS**
    —— 「一条都没查」被读成「全查过且一致」，比判红坏得多（台账 N13 的 `live_hits ≥ 1`
    正是这条的兜底，本轮就是它把问题顶出来的）。
    ⇒ 本用例把"两种写法都必须看得见"钉成测试；口径单源 `tools/_lib.py::VER_SEG`。
    """
    import re

    rx = re.compile(lib.VER_SEG)
    for spelling in ("2026.11.01",            # 语义源侧：补零（给人读）
                     "2026.11.1",             # exe / 产物名侧：不补零（数值段存不下前导零）
                     "2026.11.1.1214",        # 全构建号
                     "2026.10.31.2006",       # 两位数那一支（旧写法也必须继续看得见）
                     "2026.9.6.1452"):        # 一位月份（历史上真实存在过）
        assert rx.fullmatch(spelling), "VER_SEG 看不见 %r ⇒ 版本指针对账又会失明" % spelling
    # 反面：旧的"两位"写法确实看不见不补零那一支（这条断言的意义是**证明根因**，不是摆设）
    old = re.compile(r"\d{4}\.\d{2}\.\d{2}(?:\.\d+)?")
    assert not old.fullmatch("2026.11.1.1214"), "根因已变（Windows 数值段会补零？）⇒ 这条断言该撤"
    # ⚠ `VER_SEG` 只管**形状**（几段、点分、全数字），不管**取值范围**：`2026.13.1` 会被它放行，
    #   真正拒它的是产品侧 `app/updates.parse_version`（月 1~12 / 日 1~31，`test_update.py` 里
    #   `2026.13.1` / `2026.10.32` 都在非法值参数表里）。两边职责不同，别把这份片段当校验器用。
    for bad in ("2026.11", "v2026.11.1", "2026.11.1.", "2026-11-01", "2026.11.1a", "乱写", ""):
        assert not rx.fullmatch(bad), "VER_SEG 把坏形状 %r 也放行了" % bad


def test_same_version_is_numeric_and_three_state():
    """文档侧的版本相等判断也按**数值**：补零与不补零是同一版；读不出是第三态。"""
    assert lib.same_version("2026.11.1.1214", "2026.11.1.1214") is True
    assert lib.same_version("2026.11.01", "2026.11.1") is True
    assert lib.same_version("2026.10.31.2006", "2026.11.1.1214") is False
    assert lib.same_version("2026.11.1.1214", "2026.11.2.1214") is False
    assert lib.same_version("v2026.11.1", "2026.11.1") is None
    assert lib.version_segments("2026.11.01.1214") == (2026, 11, 1, 1214)


def test_doc_meta_version_axis_is_actually_live():
    """「命中数 ≥ 1」而不是「零发现」才算查过：把失明本身当成被测对象。

    为什么单独立一条（而不是靠 `_verify_doc_meta` 打 PASS）：它打 PASS 有两种完全不同的原因
    —— 每条指针都对，**或者一条指针都没找到**。本轮实测发生在后者。
    """
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_dm_live", os.path.join(_ROOT, "tools", "_verify_doc_meta.py"))
    dm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dm)
    dev, rel = dm.actual_dev_version(), dm.actual_last_release()
    assert dev and rel, "读不到单一源开发版本 / 最近发版 ⇒ 无从对账"
    # ★ 2026-12-03 文档重构：现行版本指针**只剩** `release/README.md` 头行
    #   （`**最近正式发版：v<全版本>**` 是 `release.py` 依赖的机器可解析形态）。
    #   日常文档按新纪律「会变的数字一律现取」，不再抄写版本号 ⇒ 本用例的活靶随之搬家。
    text = open(os.path.join(_ROOT, "release", "README.md"), encoding="utf-8").read()
    names = [n for n, _m in dm._version_hits(text)]
    assert len(names) >= 2, "release/README.md 的版本指针命中数掉到 %d ⇒ 锚点又看不见现行文案了" % len(names)
    assert "最近正式发版" in names, \
        "「已发版」那一轴没被命中（%s）⇒ 发版号写法一变就对账失明" % names
    assert dm.check_versions(text, "release/README.md") == [], "release 头行与单一源不一致"
    # 反向锁：日常文档**不得**再抄写版本号（抄了就是新纪律被破，且必然漂）
    for rel_doc in ("README.md", "docs/INDEX.md", "docs/OPERATIONS.md"):
        doc = open(os.path.join(_ROOT, *rel_doc.split("/")), encoding="utf-8").read()
        hits = [n for n, _m in dm._version_hits(doc)]
        assert hits == [], \
            "%s 又抄写了版本号（%s）⇒ 违反「会变的数字一律现取」" % (rel_doc, hits)


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))


def test_exe_file_version_names_missing_pywin32(monkeypatch, tmp_path):
    """§509 / DOC-7：缺 pywin32 时必须**点名解释器**，不能写成「版本资源缺失」。

    旧实现两个失败分支都返回 None ⇒ 写入器统一写「版本资源缺失或格式异常」，
    §507 实测把「解释器不对」误诊成「产物有问题」（白查一圈）。
    """
    exe = tmp_path / "x.exe"
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(rel, "_win32api", lambda: None)
    ver, why = rel.exe_file_version(str(exe))
    assert ver is None
    assert "pywin32" in why and "venv" in why, why


def test_exe_file_version_reports_missing_exe_and_reader_error(monkeypatch, tmp_path):
    """另两条分支各说各的原因：文件不存在 / 读资源抛错（不许混成一句）。"""
    ver, why = rel.exe_file_version(str(tmp_path / "nope.exe"))
    assert ver is None and "不存在" in why, why

    exe = tmp_path / "y.exe"
    exe.write_bytes(b"MZ")

    class _Boom:
        @staticmethod
        def GetFileVersionInfo(*_a, **_k):
            raise OSError("bad resource")

    monkeypatch.setattr(rel, "_win32api", lambda: _Boom)
    ver, why = rel.exe_file_version(str(exe))
    assert ver is None and "读版本资源失败" in why and "OSError" in why, why
    # 薄壳契约不变：旧调用方仍拿到 None
    assert rel._exe_file_version(str(exe)) is None
