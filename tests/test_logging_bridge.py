# -*- coding: utf-8 -*-
"""stdlib logging 映射层行为守卫（R4 收口，2026-10-11，TODO §1.3 O 轮后续）。

被守的行为（utils/logging_bridge.py）
------------------------------------
R4 注册评估的预设路径：「若将来出现多进程 / 多 handler 需求，再做映射层」。
本套件钉住映射层的四条行为不变量：

  B1 幂等 —— 重复 install 只装一个 handler（任意入口多次调用安全）
  B2 路由 —— logging.warning 的记录经注入 writer 落到收集器（含格式与换行）
  B3 静默 —— 记录**不**进 stdout/stderr（GUI 形态下 stderr 是 devnull，
     控制台噪声是 pyproject 豁免 BLE001/S110 时明确要避免的）
  B4 级别 —— INFO 不放行（磁盘日志面向排障）、ERROR 放行；
     记录含用户主目录路径时经 ``sanitize_path`` 脱敏后落盘（生产 writer 路径）

判别力：拆掉 install 的哨兵判断 → B1 红（handler 翻倍）；emit 去掉 writer 调用
→ B2 红；加 console StreamHandler → B3 红；级别改 INFO → B4 红。
"""
from __future__ import annotations

import logging
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(PROJECT_ROOT, "src"), PROJECT_ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

from monitor_tool.utils import logging_bridge as LB  # noqa: E402


@pytest.fixture()
def bridge():
    """每个用例独享：装桥前确保未装、结束必拆（防跨用例污染根 logger）。"""
    LB.uninstall_logging_bridge()
    collected: list[str] = []
    LB.install_logging_bridge(writer=collected.append)
    yield collected
    LB.uninstall_logging_bridge()


def _logger(name: str) -> logging.Logger:
    lg = logging.getLogger(name)
    lg.setLevel(logging.NOTSET)   # 不给子 logger 设级别：交给根（WARNING 水位）
    lg.propagate = True
    return lg


def test_b1_install_is_idempotent():
    """B1：重复 install 只有一个桥 handler（三入口各调一次也不翻倍）。"""
    LB.uninstall_logging_bridge()
    collected: list[str] = []
    LB.install_logging_bridge(writer=collected.append)
    LB.install_logging_bridge(writer=collected.append)
    LB.install_logging_bridge(writer=collected.append)
    bridges = [h for h in logging.getLogger().handlers
               if isinstance(h, LB._DiskLogHandler)]
    assert len(bridges) == 1, "重复 install 不得叠加 handler（ B1 判别点）"
    logging.getLogger().warning("幂等探针")
    assert len(collected) == 1, "重复安装下一条记录只落一次"
    LB.uninstall_logging_bridge()


def test_b2_records_route_to_writer(bridge):
    """B2：WARNING 记录进注入 writer，格式 LEVEL name: msg，单条以换行结尾。"""
    _logger("r4.test.b2").warning("路由探针 %d", 42)
    assert bridge, "记录必须进注入 writer（emit 断链=红）"
    assert len(bridge) == 1
    line = bridge[0]
    assert line.startswith("WARNING r4.test.b2: "), line
    assert line.endswith("\n"), "消息必须自带换行（_disk_log 追加写不补 \\n）"
    assert "路由探针 42" in line


def test_b3_no_console_output(bridge, capsys):
    """B3：记录不进 stdout/stderr（桌面形态 stderr=devnull，控制台噪声禁绝）。"""
    _logger("r4.test.b3").error("静默探针")
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "", \
        "logging 记录不得再进控制台（B3 判别点：加了 StreamHandler 即红）"
    assert bridge, "但必须已进磁盘日志通道"


def test_b4_level_gate_and_masking(bridge):
    """B4：INFO 不放行、ERROR 放行；生产 writer 路径经 sanitize_path 脱敏。"""
    _logger("r4.test.b4").info("低级别不应落盘")
    assert bridge == [], "INFO 不得进入磁盘日志（磁盘日志面向排障）"
    _logger("r4.test.b4").error("高级别必须落盘")
    assert len(bridge) == 1 and "高级别必须落盘" in bridge[0]

    # 生产 writer（_disk_log）路径：记录含主目录路径 → 磁盘字节须已脱敏（~）
    from monitor_tool.utils import log as log_mod
    home = os.path.expanduser("~")
    probe = os.path.join(home, "r4_mask_probe.txt")
    tmp_log = log_mod._default_run_log_path() + ".r4mask.tmp"
    old = os.environ.get("WB_RUN_LOG")
    os.environ["WB_RUN_LOG"] = tmp_log
    try:
        LB.uninstall_logging_bridge()    # 先拆 fixture 桥：install 幂等，不拆则生产 writer 装不上
        LB.install_logging_bridge()      # 生产 writer（_disk_log）
        assert LB.is_installed()
        logging.getLogger("r4.test.b4.disk").error("路径探针 %s", probe)
        disk = open(tmp_log, encoding="utf-8").read()
        assert "r4_mask_probe.txt" in disk, "探针文件名应可见"
        assert home not in disk, "主目录段必须已脱敏（sanitize_path 未生效）"
    finally:
        os.environ.pop("WB_RUN_LOG", None) if old is None else os.environ.__setitem__("WB_RUN_LOG", old)
        LB.uninstall_logging_bridge()
        try:
            os.remove(tmp_log)
        except OSError:
            pass


def test_b5_third_party_logger_flows_through(bridge):
    """真实场景：第三方库（无配置 logger）的告警经桥进磁盘日志，不静默丢失。"""
    third_party = logging.getLogger("some.thirdparty.lib")
    third_party.setLevel(logging.NOTSET)
    third_party.propagate = True
    third_party.warning("第三方库告警（此前 lastResort 只打 stderr，GUI 下丢失）")
    assert any("some.thirdparty.lib" in line for line in bridge), \
        "第三方库的 logging 记录必须经桥落盘（GUI 形态下不再丢失）"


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
# 判据补齐（§470）：根 logger 水位的三条分支
#
# 为什么重要：桥接层如果把根 logger 的水位**抬高**，用户的 INFO/DEBUG 日志会被
# 直接吞掉（第三方库的排障信息也没了）；如果**该抬的没抬**，第三方库的 DEBUG
# 洪水会灌进磁盘日志（8MB 上限很快见底，真正的现场信息被轮转掉）。
# --------------------------------------------------------------------------- #
def test_root_level_not_lowered_when_already_verbose(monkeypatch):
    """根 logger 已经比 `_LEVEL` 更宽松（DEBUG）时**不得**抬高它。

    ⚠ `root.level > _LEVEL` 写成 `<` ⇒ DEBUG(10) 命中分支 ⇒ `setLevel(WARNING)`
      ⇒ 用户/第三方库的 INFO、DEBUG 从此不落盘 —— 桥接层反向改变了全局日志水位。
    """
    LB.uninstall_logging_bridge()
    root = logging.getLogger()
    saved = root.level
    try:
        root.setLevel(logging.DEBUG)
        LB.install_logging_bridge(writer=lambda _m: None)
        assert root.level == logging.DEBUG, "已经更宽松的水位不得被抬高（实际 %d）" % root.level
    finally:
        LB.uninstall_logging_bridge()
        root.setLevel(saved)


def test_notset_root_level_is_raised_to_level(monkeypatch):
    """根 logger 为 `NOTSET`(0) 时必须显式设成 `_LEVEL`（否则第三方 DEBUG 全放行）。

    ⚠ `root.level > _LEVEL or root.level == 0` 的两条：
      · `or` 写成 `and` ⇒ 0 时前半为假 ⇒ 整体假 ⇒ 水位留在 0（NOTSET = 全放行）；
      · `== 0` 写成 `!= 0` ⇒ 0 时同样不进分支 ⇒ 同上。
      两者都会让第三方库的 DEBUG/INFO 洪水进入磁盘日志（8MB 很快被轮转掉）。
    """
    LB.uninstall_logging_bridge()
    root = logging.getLogger()
    saved = root.level
    try:
        root.setLevel(logging.NOTSET)
        LB.install_logging_bridge(writer=lambda _m: None)
        assert root.level == LB._LEVEL, "NOTSET 必须被抬到 _LEVEL（实际 %d）" % root.level
    finally:
        LB.uninstall_logging_bridge()
        root.setLevel(saved)


def test_install_with_default_writer_keeps_warning_watermark():
    """不给 writer 时必须惰性解析成 `log._disk_log`（ADR-3-lazy），水位仍是 `_LEVEL`。

    ⚠ 这条守的是"惰性导入"这条纪律本身：导入期不解析 `utils.log`（会形成环），
      安装时刻才解析。判据取"handler 指向的 writer 是 `_disk_log`"，而不是
      "能 import 成功"——后者在两种实现下都成立。
    """
    LB.uninstall_logging_bridge()
    root = logging.getLogger()
    saved = root.level
    try:
        root.setLevel(logging.NOTSET)
        LB.install_logging_bridge()          # 不传 writer
        from monitor_tool.utils.log import _disk_log
        assert LB._handler is not None and LB._handler._writer is _disk_log, \
            "默认 writer 必须是 log._disk_log（惰性解析）"
        assert root.level == LB._LEVEL
    finally:
        LB.uninstall_logging_bridge()
        root.setLevel(saved)


# --------------------------------------------------------------------------- #
# C-1 全量收敛：monitor_tool.app 应用 logger（utils/applog.py）
# --------------------------------------------------------------------------- #
def test_applog_routes_to_current_stdout_like_print(capsys):
    """应用日志按当前 sys.stdout 输出 message+换行（与迁移前 print 同字节）。"""
    from monitor_tool.utils.applog import app_logger

    app_logger.info("hello 应用日志")
    app_logger.info("")                 # 对应原 print()
    app_logger.info({"k": 1})           # 非 str 走 str()
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0] == "hello 应用日志"
    assert lines[1] == ""
    assert lines[2] == "{'k': 1}"


def test_applog_stderr_extra_routes_to_stderr(capsys):
    """单处 file=sys.stderr 的迁移：extra={'stream':'stderr'} 仍落 stderr。"""
    from monitor_tool.utils.applog import app_logger

    app_logger.warning("⚠ 仅 stderr", extra={"stream": "stderr"})
    cap = capsys.readouterr()
    assert cap.out == ""
    assert "仅 stderr" in cap.err


def test_applog_does_not_propagate_to_root_bridge(capsys):
    """propagate=False：应用日志不得经 root bridge 重复落盘（且不破坏 B3 静默）。"""
    LB.uninstall_logging_bridge()
    collected: list[str] = []
    LB.install_logging_bridge(writer=collected.append)
    try:
        from monitor_tool.utils.applog import app_logger

        app_logger.error("只走 app stdout，不进 root bridge")
        assert collected == []
        assert "只走 app stdout" in capsys.readouterr().out
    finally:
        LB.uninstall_logging_bridge()


def test_applog_single_handler_and_level():
    """幂等：重复 getLogger 不会叠加 handler；水位为 INFO、不向 root 传播。"""
    from monitor_tool.utils import applog as A

    lg = logging.getLogger(A._LOGGER_NAME)
    handlers = [h for h in lg.handlers if isinstance(h, A._CurrentStreamHandler)]
    assert len(handlers) == 1
    assert lg.level == logging.INFO
    assert lg.propagate is False
    A._ensure_logger()
    assert len([h for h in lg.handlers if isinstance(h, A._CurrentStreamHandler)]) == 1
