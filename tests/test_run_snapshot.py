"""行为快照：`_run` / `_run_rounds` 的快速反馈环（2026-10-17 P2-2 第一阶段）。

背景见 `_run_snapshot.py` 的 docstring。一句话：**要拆那两块大函数，先要有秒级的
"行为没变"判据**；现在只有 6 分钟一次的真机 E2E，所以没人敢动。

三个场景覆盖三条最容易在拆分中走样的路径：
  · `rounds3`   —— 逐轮 3 期 + PDF 导出（`_run_rounds` 的主路径）
  · `single`    —— 单趟 1 期无 PDF（`run_core` 的单趟分支）
  · `save_fail` —— 保存失败（退出铁律：**不得 Close**，且异常必须原样抛出）

更新快照：`UPDATE_SNAPSHOTS=1 py -3 -m pytest tests/test_run_snapshot.py`
（默认模式下快照缺失/不一致一律判红 —— 绝不"没有就顺手生成"。）

【2026-10-23 · T13 快照更新说明（**有意**的行为变更）】
--------------------------------------------------------------------
本轮（F1/F2/模板契约）**新增了用户可见输出**，故快照已重生成：

* 新增 stdout 行：「⚠ 模板契约未满足：…」与摘要里的「! 模板契约未满足：…」
  「模板契约：未满足」—— 这是**模板契约前置断言**（``core/template_contract.py``）
  的产出（只告警、不阻断、不改 outcome）；
* ``result`` 新增四个**语义级**字段：``weather_ok`` / ``contract_state`` /
  ``macro_repatch_done`` / ``macro_repatch_error``（天气有没有真值 / 契约满不满足 /
  老模板宏补丁有没有自动重打 / 重打有没有失败）⇒ 快照从此**看得见**这些结论；
* ⚠ **刻意不加** ``template_warnings``（含绝对路径 ⇒ 会随 tmp_path 变而 flaky）。

**核对结论**：四个场景里除上述新增行外，宏调用次数、保存次数、PDF 导出数、
单元格写入流水、错误类型**逐条未变** ⇒ 本次快照更新**只反映有意的新增输出**，
没有掩盖任何行为漂移。

【2026-10-23 · U2 快照更新（**有意**的行为变更）】
--------------------------------------------------------------------
单趟场景的 stdout **新增一行**「预运行备份（独立于自动备份轮转池）：<PATH>」。

- **为什么**：`_backup_template_prerun` 的唯一调用点此前在**逐轮**分支
  ⇒ 单趟跑完没有「回到**本次运行开始前**」的干净起点（真实用户审查 F6）
  ⇒ 现在两条路径**对称**，运行前都建一份独立的 `.预运行_` 快照。
- **核对**：三个单趟类场景（single / rounds1_grid / save_fail）**各只多这一行**，
  其余输出**逐条未变**（宏调用次数、保存次数、PDF 导出数、写入流水、错误类型）。
- 逐轮场景（rounds3）**无变化** ⇒ 它本来就有这一行。
"""
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src", _ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import _run_snapshot as snap
import pytest


def _check(case: str, tmp_path: Path) -> None:
    actual = snap.capture(case, tmp_path)
    expected = snap.load(case)

    if expected is None:
        if snap.updating():
            p = snap.save(case, actual)
            pytest.skip("已生成快照 %s（更新模式）" % p.name)
        raise AssertionError(
            "缺少快照 %s —— 首次建立请显式运行：\n"
            "  UPDATE_SNAPSHOTS=1 py -3 -m pytest tests/test_run_snapshot.py\n"
            "（默认不自动生成：否则一次误跑就把当前行为固化成「预期」）"
            % snap.snapshot_path(case).name)

    if snap.updating():
        snap.save(case, actual)
        return

    problems = snap.diff(expected, actual)
    assert not problems, (
        "场景 %s 的行为与快照不一致 —— 若这是**有意的**行为变更，请用 "
        "UPDATE_SNAPSHOTS=1 重新生成并在提交信息里写明理由；否则说明拆分/重构改了行为：\n%s"
        % (case, problems))


def test_rounds3_behaviour_unchanged(tmp_path):
    """逐轮 3 期 + PDF：宏调用 3 次、保存 1 次、rounds_done=3、导出 1 份。

    本函数**不是零断言**：断言由 ``_check`` 的快照 diff 承载（与改前逐字一致）。
    """
    _check("rounds3", tmp_path)


def test_single_behaviour_unchanged(tmp_path):
    """单趟 1 期：宏调用 1 次、无 PDF。

    本函数**不是零断言**：断言由 ``_check`` 的快照 diff 承载（与改前逐字一致）。
    """
    _check("single", tmp_path)


def test_rounds1_grid_writes_unchanged(tmp_path):
    """带真实网格的场景：**单元格写入流水**必须与快照逐条一致（含行列与最终值）。

    本函数**不是零断言**：断言由 ``_check`` 的快照 diff 承载（含写入流水逐条比对）。

    这是本轮（TODO R7）的核心价值：其余场景只能抓"宏调了几次、result 对不对"，
    抓不到「次数都对、值却写到了别的行/列」—— 而那正是拆分 `run_core` 时最容易出的事故。
    实测暴露的真实细节：`(2,2)` 被写了 3 次（'1' → 'true' → '1'），所以顺序也是判据。
    """
    _check("rounds1_grid", tmp_path)


def test_save_fail_behaviour_unchanged(tmp_path):
    """保存失败：异常类型不变（PermissionError），且 `saved_ok` 为假（不得报纯成功）。

    本函数**不是零断言**：断言由 ``_check`` 的快照 diff 承载（与改前逐字一致）。
    """
    _check("save_fail", tmp_path)


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))
