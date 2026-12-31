# -*- coding: utf-8 -*-
"""结构化日志字段 + 崩溃转储（2026-10-17 P0-1）。

业界的可观测性共识是三者互补：**崩溃转储（事后）+ 结构化日志（过程）+ 指标（趋势）**，
单靠任一项都不足以定位现场问题（WER 实践：post-failure telemetry 不能替代
metrics / logging / tracing）。本文件钉住前两项的最小闭环：

* 结构化**字段前缀**（`task=` / `stage=`）：让"一条任务的完整轨迹"可被机器切出来；
* **阶段耗时行**：区分「秒失败」与「卡 8 分钟才失败」—— 这两种故障指向完全不同的根因；
* **崩溃转储**：段错误/栈溢出这类 Python 无法 try/except 的信号，窗口化 exe 里原本零留痕。

两条不可妥协的约束（都有用例）：
  ① **无上下文时输出逐字不变** —— 既有日志断言与人工阅读习惯不能被"加字段"破坏；
  ② 字段值必须**脱敏 + 可无歧义切分**（含空格的加引号），否则日志会既泄用户名又解析不了。
"""
import os
import sys
import threading

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "src"),
           os.path.dirname(os.path.abspath(__file__))):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

from monitor_tool.utils.log import (  # noqa: E402
    current_log_fields,
    log_context,
    log_prefix,
    log_stage,
)

# --------------------------------------------------------------------------- #
# ① 向后兼容：没有上下文时必须逐字不变
# --------------------------------------------------------------------------- #

def test_no_context_produces_no_prefix():
    """无上下文 ⇒ 空前缀（否则所有既有日志文案都会被动改动）。"""
    assert log_prefix() == ""
    assert current_log_fields() == {}


def test_stamp_line_unchanged_without_context():
    """`_stamp_line` 在无上下文时仍是 `[HH:MM:SS] 正文`，一字不多。"""
    from monitor_tool.utils.log_redirect import _stamp_line
    out = _stamp_line("开始执行宏：MF_AppendData\n")
    assert out.startswith("[")
    assert out.endswith("] 开始执行宏：MF_AppendData\n")
    assert "|" not in out


def test_stamp_line_carries_fields_into_output():
    """⚠ 关键：字段必须真的进入**落盘/界面那一行**，而不只是 `log_prefix()` 自己算得对。

    这条是判别力自检逼出来的：最初只测了 `log_prefix()` 的返回值，
    把 `_stamp_line` 里的 `{log_prefix()}` 删掉后**全部用例仍绿** ——
    也就是说「配了字段但日志里根本没有」这种失效完全测不出来，整个 P0-1 等于白做。
    """
    from monitor_tool.utils.log_redirect import _stamp_line
    with log_context(task="t-1", stage="append"):
        out = _stamp_line("开始执行宏：MF_AppendData\n")
    assert "task=t-1 stage=append | " in out
    assert out.endswith("| 开始执行宏：MF_AppendData\n")


def test_stamp_line_skips_fields_on_separator():
    """分隔头（`=====`）是视觉分隔不是事件，不叠字段；裸换行也不加前缀。"""
    from monitor_tool.utils.log_redirect import _stamp_line
    with log_context(task="t-1"):
        assert _stamp_line("===== 运行开始 =====\n") == "===== 运行开始 =====\n"
        assert _stamp_line("\n") == "\n"


# --------------------------------------------------------------------------- #
# ② 字段格式
# --------------------------------------------------------------------------- #

def test_context_renders_key_value_prefix():
    with log_context(task="t-7", stage="append"):
        assert log_prefix() == "task=t-7 stage=append | "
        assert current_log_fields() == {"task": "t-7", "stage": "append"}
    assert log_prefix() == ""


def test_nested_context_restores_outer_fields():
    """嵌套：内层覆盖同名，退出后**外层必须原样回来**（否则 task 会在第一个内层结束时丢失）。"""
    with log_context(task="t-7", stage="outer"):
        with log_context(stage="inner"):
            assert log_prefix() == "task=t-7 stage=inner | "
        assert log_prefix() == "task=t-7 stage=outer | "
    assert log_prefix() == ""


def test_none_value_is_skipped():
    """值为 None 视为「本层不设置该字段」，而不是渲染成 `task=None`。"""
    with log_context(task="t-1"):
        with log_context(task=None):
            assert "task=t-1" in log_prefix()


def test_value_with_space_is_quoted():
    """含空格的值必须加引号，否则 `macro=MF Append Data` 会被误解析成两个字段。"""
    with log_context(macro="MF Append Data"):
        assert log_prefix() == 'macro="MF Append Data" | '


def test_value_path_is_masked():
    """路径类字段同样走脱敏：日志会随程序分发，不能把机主用户名带出去。"""
    with log_context(file=r"<user>\Desktop\汇总表.xlsm"):
        prefix = log_prefix()
    assert "someuser" not in prefix
    assert "~" in prefix


def test_thread_isolation():
    """字段是**按线程**的：B 线程不能继承 A 线程的 task 字段（否则并发任务日志互相串）。"""
    seen = {}

    def worker():
        seen["prefix"] = log_prefix()

    with log_context(task="t-main"):
        th = threading.Thread(target=worker)
        th.start()
        th.join()
    assert seen["prefix"] == ""


# --------------------------------------------------------------------------- #
# ③ 阶段耗时行
# --------------------------------------------------------------------------- #

def test_stage_writes_elapsed_line_with_ok(tmp_path, monkeypatch):
    """阶段结束必须落一条耗时行，且带 `ok=1`；行内同时保留 stage 字段。"""
    monkeypatch.setenv("WB_RUN_LOG", str(tmp_path / "run.log"))
    with log_stage("append", task="t-9"):
        pass
    text = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "task=t-9" in text
    assert "⟨append⟩" in text
    assert "耗时" in text
    assert "ok=1" in text


def test_stage_on_exception_records_ok0_and_reraises(tmp_path, monkeypatch):
    """异常退出也写耗时（`ok=0`），并把异常继续抛出 —— 失败的阶段更需要知道跑了多久。"""
    monkeypatch.setenv("WB_RUN_LOG", str(tmp_path / "run.log"))
    with pytest.raises(RuntimeError):
        with log_stage("macro", task="t-10"):
            raise RuntimeError("宏挂了")
    text = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "⟨macro⟩" in text
    assert "ok=0" in text


# --------------------------------------------------------------------------- #
# ④ 崩溃转储
# --------------------------------------------------------------------------- #

def test_enable_crash_dump_creates_file(tmp_path, monkeypatch):
    """崩溃转储必须真的建出文件并写进备注；返回路径供日志引用。"""
    from monitor_tool.utils import log as logmod
    monkeypatch.setattr(logmod, "_LOG_BASE", str(tmp_path))
    path = logmod.enable_crash_dump("单元测试")
    assert path is not None
    assert os.path.isfile(path)
    content = open(path, encoding="utf-8").read()
    assert "单元测试" in content
    # 句柄必须被模块持有：否则被 GC 关掉后，崩溃时写不进去（表现为"配了却没有文件"）
    assert logmod._CRASH_FH is not None
    logmod._CRASH_FH.close()
    logmod._CRASH_FH = None


if __name__ == "__main__":
    # 脚本通道入口（2026-10-18 P0 batch-1）：本文件被 run_all_tests 以
    # `py -3 tests/<f>.py` 调用。此前无本入口 ⇒ 只定义函数即退出 0、零输出，
    # 总入口把 `rc=0` 读成 PASS（21/78 空跑）。改走 pytest.main 后，
    # 「零收集」由 pytest 自己返回 5 ⇒ 结构上不再可能空转。
    import os as _os
    import sys as _sys

    import pytest as _pytest
    _sys.exit(_pytest.main([_os.path.abspath(__file__), "-q"]))


# --------------------------------------------------------------------------- #
# §554 · OPS-11：崩溃转储数量上限（crash-*.log 防无限增长）
# --------------------------------------------------------------------------- #
def test_enable_crash_dump_prunes_old_dumps(tmp_path, monkeypatch):
    """开启转储时只保留最近 CRASH_DUMP_KEEP 份旧文件 + 当前进程新文件。"""
    import faulthandler

    from monitor_tool.utils import log as logmod

    monkeypatch.setattr(logmod, "_LOG_BASE", str(tmp_path))
    monkeypatch.setattr(logmod, "_CRASH_FH", None)
    logs = tmp_path / "logs"
    logs.mkdir()
    other = logs / "other.log"
    other.write_text("not a crash dump\n", encoding="utf-8")
    os.utime(other, (500, 500))                    # 比所有 crash-* 都旧
    for i in range(25):
        p = logs / ("crash-%d.log" % (10000 + i))
        p.write_text("old\n", encoding="utf-8")
        os.utime(p, (1000 + i, 1000 + i))          # 10000 最旧 / 10024 最新
    out = logmod.enable_crash_dump("prune-test")
    try:
        assert out is not None
        names = sorted(p.name for p in logs.glob("crash-*.log"))
        assert len(names) == logmod.CRASH_DUMP_KEEP + 1, names
        assert "crash-10000.log" not in names and "crash-10004.log" not in names
        assert "crash-10024.log" in names
        assert other.exists(), "清理只认 crash-*.log，不得误删其它日志"
    finally:
        if logmod._CRASH_FH is not None:
            logmod._CRASH_FH.close()
        logmod._CRASH_FH = None
        faulthandler.disable()
