"""套件判定 harness 的单一来源（2026-10-07 审查 H4 首阶段收口）。

此前 18 个套件各自逐字复制 ``_ok/_bad + PASS/FAIL 计数器``（另有 3 个异款
暂留本地：test_backup_behavior / test_save_config_preserves_macro /
test_settings_behavior / test_write_parts_preserved —— 各带本地扩展，待逐套件
迁 pytest 时一并消化）。收敛后计数状态单源在 ``_STATE``，套件经 ``counts()``
读回；输出格式（"N PASS / M FAIL"）与 ``run_all_tests._parse_counts`` 的
正则口径保持兼容，套件退出码语义不变（FAIL>0 → 非 0 退出）。

后续批次（TODO「tests 迁 pytest」）：逐套件改用 pytest fixture/parametrize，
本模块随迁移逐步退役 —— 但在迁移完成前，它消除的是「同一段 harness 在 18 个
文件里各自漂移」的维护面。
"""

_STATE = {"pass": 0, "fail": 0}


def _ok(name: str) -> None:
    """记录一条通过（套件内 ``_ok("描述")``）。"""
    _STATE["pass"] += 1
    print("  PASS  %s" % name)


def _bad(name: str, msg: str) -> None:
    """记录一条失败并打印期望差异线索。"""
    _STATE["fail"] += 1
    print("  FAIL  %s  -> %s" % (name, msg))


def counts() -> tuple[int, int]:
    """返回 (通过数, 失败数) —— 套件结尾汇总行与退出码的唯一读取口。"""
    return _STATE["pass"], _STATE["fail"]
