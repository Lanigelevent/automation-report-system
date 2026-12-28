# -*- coding: utf-8 -*-
"""run_core 主链路的**行为测试**（用 fake 替换 WPS COM，无需真实 WPS）。

背景：run_core 439 行主链路此前零行为测试，只能靠约 6 分钟/轮的 COM 端到端验证。
阶段 0 引入 `RunHooks` seam 后，本文件用 fake 注入，在秒级内验证编排逻辑：
轮次推进、进度回调、错误处理、保存/关闭（退出铁律）。

2026-10-07 迁 pytest（R1 第四批）
--------------------------------
原为单个大 `main()` 串 11 个「用例」，断言走本地 `check(desc, got, want)` +
`_PASS/_FAIL` + `sys.exit`。迁移要点：

* **42 条断言一条不少、描述逐字保留**（机械比对判据见开发日志 §62 与 R1 台账）。
* 11 个用例拆成 11 个 test 函数；每个用例用**自己的** `tmp_path` 造模板/日报表，
  取代原先「全用例共享同一对 tpl/daily 文件」的隐式耦合 —— 顺带消掉了
  `tempfile.mkdtemp()` 从不清理的泄漏（同批已在另两个套件修掉）。
* **堵掉一处静默跳过的空洞**：原用例 1 / 2 写成
  `if err is not None: print(...)  else: <断言>` —— 一旦 run_core 抛异常，
  那一组断言**根本不执行**，套件照样报全绿（典型的"恒真"失效形态）。
  现改为**先显式断言 `err is None`**（异常信息与 traceback 进 assert 消息），
  再逐条断言结果。此处是**有意收紧**：原写法在失败时静默放过，收紧后失败即红。

运行：
  py -3 tests/test_run_core_fake.py                # 垫片路径（run_all_tests 走这条）
  py -3 -m pytest tests/test_run_core_fake.py -q

---------------------------------------------------------------------------
阶段锚点（2026-10-08 · run_core 纯结构重构前的测试先行）
---------------------------------------------------------------------------
run_core（src/monitor_tool/core/run_core.py）即将做**纯结构重构**。按本项目
「先改测试再改实现」的纪律，先给主链路的**每个阶段**补上行为锚点：断言只落在
「fake 对象记录到的可观测事实」上（调用与时序、写入的单元格值、返回的 RunResult
字段），**不用 inspect.getsource 读 run_core 内部**——结构性断言会在重构本身
发生时一起碎掉，那是假网。

新增用例与阶段的对应（S 编号沿用 run_core 的阶段划分）：

  阶段            用例                                                    覆盖事实
  -------------  ------------------------------------------------------  ----------------------------------
  S1 打开/复用    test_s1_reuse_already_open_workbook                    已打开则复用，绝不再次 Open
  S1 占用检查     test_s1_locked_template_raises_without_open            占用即报错，不 Open、不写盘
  S3 打开方式     test_s3_daily_opened_through_hooks_seam                日报表经 hooks.open_workbook，未绕过 seam
  S3 打开次序     test_s3_template_opened_strictly_before_daily          汇总表 Open 严格早于日报表 Open
  S3 交错激活     test_s3_activation_is_interleaved_round_trip           Activate 呈 wb/dwb 交错往返（非"各激活过"）
  S4 激活/重算    test_s4_activate_calculate_before_macro                来回 Activate + Calculate + 清弹窗均在宏前
  S5 配置表定位   test_s5_config_sheet_located_by_fingerprint            按内容指纹定位（非按常量表名）
  S6 配置/开关    test_s6_switch_writeback_and_enabled_count             开关翻转、未管理开关保持、启用计数取真实启用态
  S7 静默置位     test_s7_silent_mode_forced_then_restored               宏执行时 SILENT_MODE=true
  S7 补建         test_s7_silent_mode_autocreated_row_is_cleared         缺键时补建，结束整行清空
  S8 逐轮判定     test_s8_per_round_requires_daily_workbook              缺日报表 -> 回退单趟且明示原因
  S9 ctx 装配     test_s9_ctx_mode_and_rounds_requested                  mode / rounds_requested 随装配下发
  S9 ctx 跨函数   test_s9_switch_counts_reach_rounds_context             开关真实启用态随 ctx 下发（非 S0 初值 0）
  S9 零追加归因   test_s9_zero_append_all_switches_off_is_named          开关全关闭 ≠ 日期耗尽（补此前的零覆盖分支）
  S10 分派        test_s10_dispatch_single_runs_requested_macro          单趟跑请求宏
  S10 分派        test_s10_dispatch_rounds_runs_append_next_macro        逐轮跑 MF_AppendNextDateColumn
  S11 静默还原    test_s7_silent_mode_forced_then_restored               还原回用户原值、且还原先于保存
  S12 外部改动    test_s12_external_change_aborts_before_save            中止在保存之前（S2 基线的唯一消费点）
  S13/S14/S15     test_s13_s14_s15_backup_save_close_causality           备份先于保存、汇总先于日报、只关已保存的
  S16 结果/摘要   test_s16_result_fields_and_summary                     逐轮各字段 + 摘要口径
  S16 结果/摘要   test_s16_saved_ok_false_when_save_fails                保存失败 saved_ok 为假且摘要明示
  S17 统一出口    test_s12_external_change_aborts_before_save            非 fatal 异常也挂 run_result

注：S2（磁盘基线快照）**没有独立锚点**——它唯一的消费点是 S12 的外部改动校验，
故其判别力由 S12 用例代证（注入「把快照移到宏之后采集」这一退化，S12 用例判红）。
S0（前置/setup）同样只被间接覆盖。

【ADR-6 · 2026-10-09】S3 三条结构断言已从 tests/test_gui_logic.py 迁来
------------------------------------------------------------------------
`tests/test_gui_logic.py::test_run_core_daily_linkage_structure` 的前三条是
**结构断言**：要求 `dwb = hooks.open_workbook(app, daily_path)`、
`for _ in range(2):`、`wb.Activate()`/`dwb.Activate()` 这些**字面**出现在
run_core 的函数体内。即将进行的 run_core 拆分（S1–S4 抽为 `_open_session`）
**零行为变更**，却会挪走这些字面 —— 结构断言届时会假红。

按 ADR-6「断言行为、不断言实现」，这三条已迁为本文件 S3 部分的三条行为断言
（`test_s3_daily_opened_through_hooks_seam` /
`test_s3_template_opened_strictly_before_daily` /
`test_s3_activation_is_interleaved_round_trip`），判据改为 fake 记录的运行时事实
（open 记录的内容与次序、Activate 事件的交错形态），原先的三条结构断言同时删除。
"""
import contextlib
import io
import os
import sys
import threading
import traceback
from pathlib import Path
from unittest.mock import MagicMock

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
for _p in (_PARENT, os.path.join(_PARENT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402

# ---------------------------------------------------------------------------
#  2026-09-02：密封性守卫（结构性隔离，而非靠运气）
#
#  本套件的 app / workbook 全是 fake，因此**绝不允许**触碰真实 Windows 窗口。
#  事故经过：K11 将「拥有 WPS 主窗口的进程」纳入看门狗作用域后，本机真实存在的
#  wps.exe 被收进 pid_set，_try_handle_wps_alert 于是开始对真实系统窗口执行
#  _bring_to_front / keybd_event / time.sleep —— 用例3 挂起超过 180s。
#
#  根因不是 K11（生产环境正需要覆盖承载 UI 的外壳进程），而是本套件此前从未
#  隔离 Win32：只是「碰巧」没有真实窗口标题命中 fake 工作簿文件名才没出事。
#  这里换成结构性隔离：把 wps_window 的 win32gui 换成不产出窗口的惰性实现。
#
#  ⚠ 必须留在**模块层**：它要在任何 win32 调用发生**之前**把惰性实现装上；
#     挪进 test 函数就等于「测试开始时窗口已被碰过」，失去密封性。
# ---------------------------------------------------------------------------
from _win32_stub import install_inert_win32, restore_inert_win32  # noqa: E402

import monitor_tool.core.run_core as _rc  # noqa: E402  （阶段锚点用：monkeypatch 外部副作用点）

# 【§103 行数债轮 · 2026-10-24】会话生命周期搬到 core/run_session.py ⇒ 开簿链
#   （`_file_is_locked` / `check_scale_budget` 等）在**它**的命名空间里解析 ⇒ 打桩打这里。
import monitor_tool.core.run_session as _rsn  # noqa: E402  （【§103】会话生命周期：链内调用在这里解析）

# 【§99 行数债轮 · 2026-10-24】T1 平移链已搬到 core/run_shift.py。
#   ⚠ **打桩目标是「名字被解析的那个模块的命名空间」**，不是「函数定义在哪」。
# 【§101 行数债轮 · 2026-10-24】单趟执行链已搬到 core/run_single.py ⇒
#     · `_run_single`（`_prefill_na_before_macro` 的**调用点**）与 `_drain_alerts`
#       （`_try_handle_wps_alert` 的**调用点**）现在都在 **run_single** 的命名空间里
#       解析 ⇒ 这两个打桩点必须打在 `_rs`；打在 `_rc` 上是**空转**（射针不响 ⇒
#       用例"看着绿、实际没被打桩"）。
#   ⇒ `_rc` / `_shift` 上的旧打桩**仍保留**：将来若改写调用方式，打桩不失效。
import monitor_tool.core.run_shift as _shift  # noqa: E402  （【§99】平移链的生产模块：链内调用在这里解析）
import monitor_tool.core.run_single as _rs  # noqa: E402  （【§101】单趟执行链：链内调用在这里解析）

# T1「宏期 MANUAL + 预平移」自 2026-10-20 起**生产默认开启**（前置与证据见
# run_core.T1_MACRO_MANUAL_ENABLED 注释）。本套件**不修改**这个全局：启用态用例直接
# 吃生产默认值；关闭态（回退路径）由 test_t1_flag_off_makes_zero_calculate_calls
# 用 monkeypatch 显式钉住。
from monitor_tool.core.run_core import RunConfig, run_core  # noqa: E402

# 「忙/被拒」判定走 hresult 白名单，直接取权威常量，避免测试里写死数字后与实现漂移
from monitor_tool.utils.com_hresult import RPC_E_CALL_REJECTED  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _inert_win32():
    """密封性：本套件的 app / workbook 全是 fake，本套件期间绝不允许触碰真实窗口。

    ⚠ 2026-10-16 改为 module 级 fixture（原来是模块级裸调用）：该函数当时**没有还原
    路径**，单进程 ``pytest tests`` 下**收集阶段即永久替换** ``wps_window.win32gui``，
    同进程后续套件全部跑在惰性桩上 —— 实测把 ``test_silent_except_logging.py`` 的一条
    跨模块用例判红（一文件一进程下却绿），且这种污染完全无声。
    现在：本文件首个用例执行前装上（仍早于任何 win32 调用，密封语义不变），
    本文件跑完还原，作用域不再外溢。
    """
    saved = install_inert_win32()
    yield
    restore_inert_win32(saved)


class FakeHooks:
    """替换 RunHooks：start_app / open_workbook 均返回 fake 对象。"""

    def __init__(self, macro_ret="2021-12-19", save_error=None, macro_error=None,
                 pdf_error=None, macro_error_after=None, dwb_save_error=None):
        self.macro_ret = macro_ret
        self.save_error = save_error          # 非 None -> wb.Save() 抛该异常
        self.macro_error = macro_error        # 非 None -> app.Run() 抛该异常
        self.pdf_error = pdf_error            # 非 None -> PDF 导出抛该异常
        self.macro_error_after = macro_error_after  # 前 N 次成功后开始失败
        self.dwb_save_error = dwb_save_error  # 非 None -> dwb.Save() 抛该异常
        self.app = MagicMock()
        self.wb = MagicMock()
        self.dwb = MagicMock()
        # 【2026-10-18】日报表外链清单必须是**真列表**（缺省空）。
        # 不设时 `dwb.LinkSources(1)` 返回 MagicMock，而 `_refresh_daily_links`
        # 会把它当成「1 条指向别处的外链」→ 打印「! 影响：PDF 里的期号/日期…会停在
        # 旧值」这一大段警告。真 WPS 返回的是 list（可为空）；这里不建模外链，
        # 空列表才是对「本场景没有外链」最诚实的表达。
        # ⚠ 若将来要建「有外链」的场景，应显式给出台账并**单独**产出快照，
        #   而不是靠 MagicMock 的默认值把警告喂出来。
        self.dwb.LinkSources.return_value = []
        # COM 属性（避免 MagicMock 参与算术/比较时报错）
        self.app.Hwnd = 12345
        self.app.Workbooks.Count = 1
        self.wb.Saved = True
        self.dwb.Saved = True
        # 记录调用
        self.app.Run.side_effect = self._run
        self.macro_calls = []
        self.saved = {"wb": 0, "dwb": 0}
        self.pdf_exports = []
        # 【2026-12-11 · ADR-6】分派观察点：记录每次导出入参里的 pdf_mode
        # （供「默认 com / dialog 分派 / 非法值回落 com」这类**行为**判据断言）。
        self.pdf_modes = []
        # start_app 调用计数（C21 守卫的判别力所在：模板不存在时必须为 0，
        # 证明「先启动 WPS 再报错」已除；正向对照里又须 >=1，排除恒 0 假绿）
        self.start_app_calls = 0
        # 【ADR-6】绕过 seam 的「直开」记录。run_core 只允许经 hooks.open_workbook
        # 打开工作簿：直调 app.Workbooks.Open 会让「占用检查 / 复用查重 / 测试替身」
        # 三条链路同时失效（前两条是真实丢数据路径，第三条会让本套件失去判别力）。
        self.direct_open_calls = []
        self.app.Workbooks.Open.side_effect = self._direct_open

        def _wb_save():
            if self.save_error is not None:
                raise self.save_error
            self.saved["wb"] = self.saved["wb"] + 1

        self.wb.Save.side_effect = _wb_save

        def _dwb_save():
            if self.dwb_save_error is not None:
                raise self.dwb_save_error
            self.saved["dwb"] = self.saved["dwb"] + 1

        self.dwb.Save.side_effect = _dwb_save

    def _run(self, macro_name):
        self.macro_calls.append(macro_name)
        if self.macro_error is not None:
            raise self.macro_error
        if (self.macro_error_after is not None
                and len(self.macro_calls) > self.macro_error_after):
            raise RuntimeError("模拟宏在第 %d 次调用失败" % len(self.macro_calls))
        return self.macro_ret

    def _direct_open(self, path, *args, **kwargs):
        """记录绕过 hooks.open_workbook 的 Workbooks.Open 直开（本套件视为缺陷）。

        仍返回一个可用工作簿，是为了让「直开」这一退化表现为**断言可见**而不是
        「测试崩溃」——崩溃也能判红，但会把「哪条不变量被破坏」的信息一并吞掉。
        """
        self.direct_open_calls.append(path)
        return self.open_workbook(self.app, path)

    # ---- seam ----
    def start_app(self):
        self.start_app_calls += 1
        return self.app

    def open_workbook(self, app, path, *, trust_macros=False):
        # 按路径区分：日报表返回 dwb，其余返回 wb
        return self.dwb if "日报" in os.path.basename(path) else self.wb

    def sleep(self, sec):
        """时间归零——这是 fake 测试能跑到秒级的关键。

        实测：不替换时 run_core 的 18 处 sleep 叠加 PDF 轮询等待，
        rounds=3 会把测试拖到 4 分钟以上仍不结束。
        """
        pass

    def pdf_exporter(self, pdf_mode):
        """立即"成功"：写出占位 PDF，避免 _wait_pdf_stable 跑满 6s 超时。

        pdf_error 非空时改为抛错，用于验证「导出失败不影响数据落盘」这一 fail-soft 声明。
        """
        self.pdf_modes.append(pdf_mode)
        def _fake_export(app, main_hwnd, pid_set, pdf_path, wb_target):
            if self.pdf_error is not None:
                raise self.pdf_error
            try:
                with Path(pdf_path).open("wb") as f:
                    f.write(b"%PDF-1.4\n% fake for test\n1 0 obj<</Type/Catalog>>endobj\n"
                            b"trailer<</Root 1 0 R>>\n")
            except Exception:
                pass
            self.pdf_exports.append(pdf_path)
            return True

        return _fake_export


def _make_files(tmp_path):
    """创建真实存在的临时文件（_file_is_locked 需真实路径）。返回 (tpl, daily)。"""
    tpl = str(tmp_path / "汇总表.xlsm")
    daily = str(tmp_path / "日报表.xlsm")
    for p in (tpl, daily):
        with Path(p).open("wb") as f:
            f.write(b"PK\x03\x04")  # 最小占位，仅要求文件存在
    return tpl, daily


def _run_quiet(**kw):
    """调用 run_core 并吞掉 print 输出；返回 (异常或 None, hooks, stdout)。

    方案 C 后 run_core 只接受 RunConfig：这里把测试用关键字参数**原样**
    转成 RunConfig 再传入，故各用例的调用写法无需改动。
    """
    buf = io.StringIO()
    hooks = kw.pop("hooks")
    try:
        with contextlib.redirect_stdout(buf):
            run_core(RunConfig(**kw), _hooks=hooks)
        return None, hooks, buf.getvalue()
    except Exception as e:  # noqa: BLE001
        return e, hooks, buf.getvalue()


def _run_quiet_res(**kw):
    """同 _run_quiet，但额外返回 RunResult（供断言 macro_ok 等结构化字段）。

    2026-10-03 新增：cfca6aa（逐轮分支补置 macro_ok）此前**没有任何套件断言**，
    该字段唯一的行为消费方是 tools/ 下的外壳闸门（需真机 WPS）。本套件补上
    fake 链路的直接断言，让逐轮置位逻辑在纯 CPU 门禁里也有回归守卫。
    """
    buf = io.StringIO()
    hooks = kw.pop("hooks")
    try:
        with contextlib.redirect_stdout(buf):
            res = run_core(RunConfig(**kw), _hooks=hooks)
        return None, hooks, buf.getvalue(), res
    except Exception as e:  # noqa: BLE001
        # 逐轮先成后败等路径：run_core 打印摘要后抛 RuntimeError，并把 RunResult
        # 挂在异常上（run_core P0-1 设计「部分成功的信息不能因报错而丢」）——摘回来。
        return e, hooks, buf.getvalue(), getattr(e, "run_result", None)


def _no_exception(err):
    """把「run_core 抛了异常」变成一条**带 traceback 的显式断言失败**。

    原实现是 `if err is not None: print(...); else: <断言>` —— 抛异常时那一组断言
    根本不跑，套件仍报全绿。此 helper 让它变成必红。
    """
    assert err is None, "run_core 意外抛异常：%s: %s\n%s" % (
        type(err).__name__ if err else "", err,
        "".join(traceback.format_exception(type(err), err, err.__traceback__))
        if err is not None else "")


# ================ 用例1：逐轮模式 rounds=3 ================
def test_case1_rounds_mode(tmp_path):
    tpl, daily = _make_files(tmp_path)
    hooks = FakeHooks()
    progress = []
    err, hooks, out, res1 = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=3,
        pdf_mode="com", recalc_mode="full",
        progress_cb=lambda a, b, c: progress.append((a, b, c)),
        hooks=hooks)
    _no_exception(err)
    assert len(hooks.macro_calls) == 3, "宏被调用 3 次（rounds=3）"
    assert len(progress) > 0, "进度回调被触发"
    assert hooks.saved["wb"] >= 1, "汇总表已保存"
    # 【2026-10-03】cfca6aa 回归守卫：逐轮成功路径必须置位 macro_ok
    # （此前该字段只在单趟分支置位，逐轮下恒 False，闸门只能靠真机脚本兜）。
    assert res1.macro_ok is True, "逐轮成功 macro_ok 已置位"
    assert "宏执行：完成" in out, "逐轮成功摘要含「宏执行：完成」"


# ================ 用例2：单趟模式 rounds=1（无日报表）================
def test_case2_single_round(tmp_path):
    tpl, _daily = _make_files(tmp_path)
    hooks2 = FakeHooks()
    err2, hooks2, _out2 = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1,
        hooks=hooks2)
    _no_exception(err2)
    assert len(hooks2.macro_calls) == 1, "宏被调用 1 次"
    assert hooks2.saved["wb"] >= 1, "汇总表已保存"


# ================ 用例3：退出铁律——保存失败则不得 Close ================
def test_case3_no_close_when_save_fails(tmp_path):
    tpl, _daily = _make_files(tmp_path)
    hooks3 = FakeHooks(save_error=PermissionError("模拟保存失败"))
    err3, hooks3, _ = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks3)
    assert hooks3.wb.Close.called is False, "保存失败时未调用 wb.Close（退出铁律）"


# ================ 用例4：宏失败 -> 记录 fatal_err 并最终抛出 ================
def test_case4_macro_failure_raises_after_save(tmp_path):
    tpl, _daily = _make_files(tmp_path)
    hooks4 = FakeHooks(macro_error=RuntimeError("模拟宏执行失败"))
    err4, hooks4, _ = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks4)
    assert isinstance(err4, RuntimeError) is True, "宏失败最终抛出 RuntimeError"
    assert hooks4.saved["wb"] >= 1, "抛错前仍已保存已追加数据"


# ================ 用例5：取消 -> 提前退出，不再跑满轮次 ================
def test_case5_cancel_stops_early(tmp_path):
    tpl, daily = _make_files(tmp_path)
    cancel = threading.Event()
    cancel.set()   # 一开始即取消
    hooks5 = FakeHooks()
    err5, hooks5, _ = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=5,
        cancel_event=cancel, hooks=hooks5)
    assert len(hooks5.macro_calls) < 5, "取消后宏调用次数 < rounds(5)"


# ================ 用例6：PDF 导出失败 -> fail-soft，数据仍落盘 ================
def test_case6_pdf_failure_is_soft(tmp_path):
    # 代码里逐轮导出处写着「导出 PDF 失败（不影响数据落盘）」——这条**数据安全声明
    # 此前从未被任何测试验证过**。若导出异常逃出了 try，前面几轮追加的数据就全丢了。
    tpl, daily = _make_files(tmp_path)
    hooks6 = FakeHooks(pdf_error=RuntimeError("模拟导出失败"))
    err6, hooks6, out6 = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2,
        pdf_mode="com", hooks=hooks6)
    assert err6 is None, "导出失败不导致整体抛错"
    assert hooks6.saved["wb"] >= 1, "导出失败后汇总表仍保存"
    assert hooks6.saved["dwb"] >= 1, "导出失败后日报表仍保存"
    assert "导出 PDF 失败" in out6, "导出失败被记录（日志可见）"


# ===== 用例7：逐轮中途宏失败 -> 已追加的前 N 轮必须落盘 =====
def test_case7_partial_rounds_persisted(tmp_path):
    # 这是「不在宏失败处就地 raise」那条修复的**核心场景**（用例4只测了单趟模式）。
    # 就地抛错会跳过末尾保存块 -> 前若干轮已在内存里追加的列全部丢失。
    tpl, daily = _make_files(tmp_path)
    hooks7 = FakeHooks(macro_error_after=1)      # 第 1 轮成功，第 2 轮起失败
    err7, hooks7, out7, res7 = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        # 注意：逐轮分支要求 export_pdf=True **且** 提供日报表 **且** rounds>=2，
        # 三者缺一就会回退单趟（见 run_core.per_round）。测逐轮必须三项齐备。
        daily_path=daily, export_pdf=True, rounds=5,
        hooks=hooks7)
    assert len(hooks7.macro_calls) == 2, "宏停在第 2 次调用（未跑满 5 轮）"
    assert hooks7.saved["wb"] >= 1, "中途失败仍已保存（前 1 轮数据落盘）"
    # 【2026-10-03】先成后败的口径锁定：macro_ok 保持 True（第 1 轮确实成功，
    # 数据已落盘），但摘要的「宏执行」行必须与结束原因一致显示「失败」——
    # 否则就是 cfca6aa 要根治的那族「字段与日志各说各话」。
    assert (res7 is not None and res7.macro_ok) is True, \
        "先成后败 macro_ok 保持 True（第1轮成功）"
    assert "宏执行：失败" in out7, "先成后败摘要显示「宏执行：失败」"
    assert ("宏执行：完成" in out7) is False, \
        "先成后败摘要不误报「宏执行：完成」"
    assert isinstance(err7, RuntimeError) is True, "最终仍抛出 RuntimeError 上报失败"
    assert "前 1 轮" in str(err7), "错误消息说明已保存前 1 轮"


# ===== 用例8：宏返回空（日期清单耗尽）-> 立即停止，不导 PDF =====
def test_case8_empty_macro_ret_stops(tmp_path):
    # 空转续轮会重复导出同一份 PDF，且日志无任何提示，属静默异常。
    tpl, daily = _make_files(tmp_path)
    hooks8 = FakeHooks(macro_ret="")
    err8, hooks8, _ = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=5,
        hooks=hooks8)
    assert len(hooks8.macro_calls) == 1, "返回空 -> 只调用 1 次即停"
    assert len(hooks8.pdf_exports) == 0, "返回空 -> 不导出任何 PDF"
    assert err8 is None, "返回空 -> 不视为致命错误"


# ===== 用例9：日报表保存失败 -> 该工作簿不得关闭（退出铁律另一半）====
def test_case9_daily_not_closed_when_its_save_fails(tmp_path):
    # 用例3只验证了汇总表这一半。日报表保存失败却被 Close，同样会静默丢弃改动。
    tpl, daily = _make_files(tmp_path)
    hooks9 = FakeHooks(dwb_save_error=PermissionError("模拟日报表保存失败"))
    err9, hooks9, _ = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks9)
    assert hooks9.dwb.Close.called is False, "日报表保存失败 -> 未调用 dwb.Close"
    assert hooks9.wb.Close.called is True, "汇总表保存成功 -> 正常关闭 wb"


# ===== 用例10：rounds>=2 但条件不齐 -> 回退单趟，且必须明示 =====
def test_case10_fallback_to_single_is_explicit(tmp_path):
    # 逐轮要求「K≥2 + 勾选 PDF 导出 + 提供日报表」三者齐备，否则回退单趟。
    # 此前这会**静默**发生：面板填了 rounds=5，实际只跑 1 趟，日志无任何说明，
    # 用户会以为 5 期都追完了。现已补显式提示，本用例守住不再退化。
    tpl, daily = _make_files(tmp_path)
    hooks10 = FakeHooks()
    err10, hooks10, out10 = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=5,   # 缺「勾选 PDF 导出」
        hooks=hooks10)
    assert len(hooks10.macro_calls) == 1, "条件不齐时只跑 1 次（回退单趟）"
    assert "单趟" in out10 and "rounds=5" in out10, "回退单趟时明确提示 rounds 未生效"


# ===== 用例11：逐轮重名 PDF 守卫（_exported，2026-09-02 全检）=====
def test_case11_duplicate_pdf_guard_scenario_a(tmp_path):
    # 新口径：重名判定只看「本次运行内已成功导出」，不看磁盘残留。
    # 场景 A：三轮宏返回同一天 → 文件名逐轮相同 → 第 2/3 轮必须中止导出并明示，
    #         而数据追加（宏调用）照常进行，绝不能静默覆盖第 1 轮的 PDF。
    tpl, daily = _make_files(tmp_path)
    hooks11 = FakeHooks(macro_ret="2021-12-19")
    err11, hooks11, out11 = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=3,
        pdf_mode="com", recalc_mode="full", hooks=hooks11)
    assert len(hooks11.macro_calls) == 3, "三轮同日期：宏照常被调用 3 次（数据不受影响）"
    assert len(hooks11.pdf_exports) == 1, "三轮同日期：只成功导出 1 份 PDF"
    assert out11.count("本次运行已导出过同名文件") == 2, "第 2/3 轮明示中止并说明原因"
    assert err11 is None, "中止轮不算失败（无 fatal 异常）"
    # 【2026-09-02 全检 P1-5 半项】逐轮首轮前必须另存 .预运行_ 快照（独立轮转池）
    bk_dir = os.path.join(os.path.dirname(tpl), "backups")
    pre = [f for f in os.listdir(bk_dir) if ".预运行_" in f] \
        if os.path.isdir(bk_dir) else []
    assert len(pre) >= 1, "逐轮首轮前创建 .预运行_ 快照"
    assert any(os.path.getsize(os.path.join(bk_dir, f)) == os.path.getsize(tpl)
               for f in pre), "预运行快照内容与运行前模板一致"


def test_case11_scenario_b_disk_residue(tmp_path):
    # 场景 B：【2026-09-02 全检 F-1】磁盘上存在上次运行残留的同名 PDF → 重跑必须
    #         允许覆盖重生成（这正是把 os.path.exists 判定改掉的原因），且覆盖
    #         必须留痕。rounds=2：第 1 轮覆盖残留并打 [覆盖]，第 2 轮同日期撞
    #         _exported 中止——两条路径一次覆盖。
    tpl, daily = _make_files(tmp_path)
    residue = os.path.splitext(daily)[0] + "_2021-12-19.pdf"
    with Path(residue).open("wb") as f:
        f.write(b"%PDF-1.4\n% stale residue from previous run\n")
    hooks11b = FakeHooks(macro_ret="2021-12-19")
    err11b, hooks11b, out11b = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2,
        pdf_mode="com", recalc_mode="full", hooks=hooks11b)
    assert len(hooks11b.pdf_exports) == 1, "磁盘残留不阻塞本轮导出（2 轮仅成功 1 份）"
    assert out11b.count("本次运行已导出过同名文件") == 1, \
        "残留场景无重名误判为本次运行冲突"
    assert out11b.count("[覆盖]") == 1, "覆盖残留时日志出现 [覆盖] 留痕"


def test_case11_scenario_c_illegal_date_name(tmp_path):
    # 场景 C：【2026-09-02 全检 F-2】宏返回非法日期串 → 文件名白名单拦截，
    # 退化为 _第N轮 命名，数据追加与导出均不受影响。rounds=2 两轮轮次名互异。
    tpl, daily = _make_files(tmp_path)
    hooks11c = FakeHooks(macro_ret="bad/../date:inject")
    err11c, hooks11c, out11c = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2,
        pdf_mode="com", recalc_mode="full", hooks=hooks11c)
    assert (err11c is None and len(hooks11c.pdf_exports) == 2) is True, \
        "非法日期：两轮导出均成功"
    assert all(p.endswith("_第%d轮.pdf" % i)
               for i, p in enumerate(hooks11c.pdf_exports, 1)) is True, \
        "非法日期：文件名退化为轮次命名"
    assert out11c.count("不是合法日期格式") == 2, "非法日期：日志明示退化原因"


# ===========================================================================
#  阶段锚点用的「真网格」fake（S5/S6/S7/S11 必需）
#
#  为什么不能再靠 MagicMock：``mock.Cells(1,1)`` 与 ``mock.Cells(9,9)`` 返回的是
#  **同一个** return_value 对象 —— 任何「第 R 行第 C 列被写成了什么」的断言在
#  MagicMock 上都不可判定（往哪写、读出来都一样）。而配置表定位、开关写回、
#  SILENT_MODE 置位与还原这三条链路，行为**只体现在具体单元格的值**上。
#  故另建这套最小 COM 替身：只实现 run_core 真正用到的接口
#  （Cells/Value2/End/Row/Name/Worksheets/Activate/Save/Close/RefreshAll）。
# ===========================================================================
class _End:
    """Cells(...).End(xlUp) 的返回：只带 Row。"""

    def __init__(self, row):
        self.Row = row


class _Cell:
    """最小 COM 单元格：Value2 可读可写，每次写入进所属表的 writes 流水。"""

    def __init__(self, sheet, r, c):
        self._sheet = sheet
        self._r = r
        self._c = c

    @property
    def Value2(self):  # noqa: N802 - 对齐 COM 接口命名
        return self._sheet._grid.get((self._r, self._c))

    @Value2.setter
    def Value2(self, v):  # noqa: N802
        self._sheet._grid[(self._r, self._c)] = v
        self._sheet.writes.append((self._r, self._c, v))

    @property
    def Value(self):  # noqa: N802 - 天气表路径按 .Value 读取
        return self.Value2

    @Value.setter
    def Value(self, v):  # noqa: N802
        self.Value2 = v

    def End(self, direction):  # noqa: N802 - 对齐 COM 接口命名
        return _End(self._sheet._last_in_col(self._c))


class _Rows:
    def __init__(self, count):
        self.Count = count


class _UsedRange:
    """`ws.UsedRange` 替身：只暴露预平移真正读的四个量。"""

    def __init__(self, r1, c1, r2, c2):
        self.Row, self.Column = r1, c1
        self.Rows = _Rows(r2 - r1 + 1)
        self.Columns = _Rows(c2 - c1 + 1)


class _Range:
    """`ws.Range(a, b)` 替身：Value2 读写直通网格（2D tuple，与 WPS 同形）。"""

    def __init__(self, sheet, r1, c1, r2, c2):
        self._s, self._r1, self._c1, self._r2, self._c2 = sheet, r1, c1, r2, c2

    @property
    def Value2(self):  # noqa: N802 - 对齐 COM 接口命名
        s = self._s
        if self._r1 == self._r2 and self._c1 == self._c2:
            return s._grid.get((self._r1, self._c1))     # 单格返回标量（真实行为）
        return tuple(tuple(s._grid.get((r, c)) for c in range(self._c1, self._c2 + 1))
                     for r in range(self._r1, self._r2 + 1))

    @Value2.setter
    def Value2(self, v):
        s = self._s
        if not isinstance(v, (list, tuple)):
            s._grid[(self._r1, self._c1)] = v
            return
        for i, row in enumerate(v):
            vals = list(row) if isinstance(row, (list, tuple)) else [row]
            for j, val in enumerate(vals):
                s._grid[(self._r1 + i, self._c1 + j)] = val


class FakeSheet:
    """带真实单元格网格的工作表替身。"""

    def __init__(self, name, grid=None, max_row=200):
        self.Name = name
        self._grid = dict(grid or {})
        self.writes = []          # [(row, col, value)]：写入流水（供断言）
        self.Rows = _Rows(max_row)
        self.activations = 0

    def Cells(self, r, c):        # noqa: N802 - 对齐 COM 接口命名
        return _Cell(self, r, c)

    def Range(self, c1, c2):      # noqa: N802 - 对齐 COM 接口命名
        return _Range(self, c1._r, c1._c, c2._r, c2._c)

    @property
    def UsedRange(self):          # noqa: N802 - 对齐 COM 接口命名
        if not self._grid:
            return _UsedRange(1, 1, 1, 1)
        rs = [r for (r, _) in self._grid]
        cs = [c for (_, c) in self._grid]
        return _UsedRange(1, 1, max(rs), max(cs))

    def _last_in_col(self, c):
        rows = [r for (r, cc), v in self._grid.items()
                if cc == c and v is not None and str(v).strip() != ""]
        return max(rows) if rows else 1

    def val(self, r, c):
        """测试侧读取单元格（.writes 之外的正向读取口）。"""
        return self._grid.get((r, c))

    def Activate(self):
        self.activations += 1


class _Worksheets:
    """Worksheets 集合：支持 Count / 按下标取 / 按名取 / 迭代。"""

    def __init__(self, sheets):
        self._sheets = list(sheets)

    @property
    def Count(self):
        return len(self._sheets)

    def __call__(self, key):
        if isinstance(key, int):
            return self._sheets[key - 1]
        for s in self._sheets:
            if s.Name == key:
                return s
        raise KeyError("无此工作表：%r" % (key,))

    def __iter__(self):
        return iter(self._sheets)


def _busy_com_error():
    """构造一个会被 `_safe_com_op` 判定为「忙/被拒」的 COM 异常。

    判据走 `getattr(exc, "hresult", None) in (RPC_E_CALL_REJECTED, ...)`，
    故只需挂 hresult 属性。用真实常量而非写死数字：实现侧白名单一旦收口
    （2026-10-07 已从 5 个收敛到 3 个），这里会跟着一起变，不会留下假绿。
    """
    exc = RuntimeError("模拟 WPS 暂忙：调用被拒（RPC_E_CALL_REJECTED）")
    exc.hresult = RPC_E_CALL_REJECTED
    return exc


class FakeWorkbook:
    """最小 COM 工作簿替身：Activate / Save / Close 全部计数并进时序流水。"""

    def __init__(self, name, sheets, full_name="", save_error=None, on_event=None):
        self.Name = name
        self.FullName = full_name
        self._ws = _Worksheets(sheets)
        self.activations = 0
        self.saves = 0
        self.closes = []          # 每次 Close 的 SaveChanges 实参
        self._save_error = save_error
        self._on_event = on_event
        self.pre_save_hook = None  # 在 Save 的**最开头**执行（用于观察「保存时刻」的表状态）
        # 首次 Save 抛一次「忙」COM 错误后再成功：用于验证保存确实经 _safe_com_op
        # 包装（裸调用会让它直接失败）。
        self.busy_first_save = False
        self._busy_fired = False

    @property
    def Worksheets(self):        # noqa: N802
        return self._ws

    def Activate(self):
        self.activations += 1
        self._emit("Activate")

    def Save(self):
        if self.busy_first_save and not self._busy_fired:
            self._busy_fired = True
            raise _busy_com_error()
        if self.pre_save_hook is not None:
            self.pre_save_hook()
        if self._save_error is not None:
            raise self._save_error
        self.saves += 1
        self._emit("Save")

    def Close(self, SaveChanges=False):  # noqa: N802
        self.closes.append(SaveChanges)
        self._emit("Close")

    def RefreshAll(self):        # noqa: N802
        self._emit("RefreshAll")

    def _emit(self, tag):
        if self._on_event is not None:
            self._on_event(self, tag)


def _cfg_grid(with_silent=True):
    """配置表网格：含 2 个强签名键（指纹可命中）+ 一个 3 项开关区块。

    行位（run_core 的写回基准由 _last_row 现算，故此处只需保证内容自洽）：
      1 SILENT_MODE / 2 GEN_PERIODS / 4 开关区块标题 / 5~7 三个开关
    """
    if with_silent:
        return {
            (1, 1): "SILENT_MODE", (1, 2): "false",
            (2, 1): "GEN_PERIODS", (2, 2): "5",
            (4, 1): "=== 工作表自动新增数据开关 ===",
            (5, 1): "垂直位移", (5, 2): "true",
            (6, 1): "水平位移", (6, 2): "true",
            (7, 1): "坑外水位", (7, 2): "false",
        }
    # 缺 SILENT_MODE（仍含 2 个强签名键：GEN_PERIODS / COL_CITY）
    return {(1, 1): "GEN_PERIODS", (1, 2): "5",
            (2, 1): "COL_CITY", (2, 2): "北京"}


class RichHooks(FakeHooks):
    """FakeHooks + 真网格工作簿：可断言「哪一格被写成什么值」与调用时序。

    额外记录：
      · seq                —— 统一时序流水（"wb.Activate" / "app.Calculate" /
                              "app.Run" / "wb.Save" / "dwb.Save" / "backup:xxx" …）
      · open_calls         —— 真正发生过的 Workbooks.Open（复用时不应出现）
      · macro_snapshots    —— **宏执行时刻**的表状态探针（S7：此时静默位必须已是 true）
      · save_time_values   —— **保存时刻**的表状态探针（S11：此时必须已还原）
    """

    def __init__(self, tpl_sheets=None, daily_sheets=None, **kw):
        # 本类自有参数（不属于 FakeHooks 的构造签名），先摘出来再转发
        self.macro_ret_seq = kw.pop("macro_ret_seq", None)   # 逐轮返回不同日期
        super().__init__(**kw)
        self.seq = []
        self.open_calls = []
        self.macro_snapshots = []
        self.save_time_values = []
        self.probe_at_macro = None      # callable -> 宏时刻快照
        self.probe_at_save = None       # callable -> 保存时刻快照
        self.mutate_at_macro = None     # callable -> 首个宏调用前改动磁盘（S12 用）
        if tpl_sheets is None:
            tpl_sheets = [FakeSheet("_WeatherConfig", _cfg_grid())]
        if daily_sheets is None:
            daily_sheets = [FakeSheet("日报主表")]
        self.wb = FakeWorkbook("汇总表.xlsm", tpl_sheets, "",
                               save_error=kw.get("save_error"),
                               on_event=self._on_event("wb"))
        self.dwb = FakeWorkbook("日报表.xlsm", daily_sheets, "",
                                save_error=kw.get("dwb_save_error"),
                                on_event=self._on_event("dwb"))
        self.wb.pre_save_hook = self._at_save
        self.app.Calculate.side_effect = lambda: self.seq.append("app.Calculate")

    def _on_event(self, key):
        def _cb(wbk, tag):
            self.seq.append("%s.%s" % (key, tag))
            if tag == "Save":
                self.saved[key] = self.saved[key] + 1
        return _cb

    def _at_save(self):
        if self.probe_at_save is not None:
            self.save_time_values.append(self.probe_at_save())

    def _run(self, macro_name):
        if self.probe_at_macro is not None:
            self.macro_snapshots.append(self.probe_at_macro())
        if self.mutate_at_macro is not None:
            _mut = self.mutate_at_macro
            self.mutate_at_macro = None
            _mut()
        if self.macro_ret_seq is not None:
            self.macro_ret = self.macro_ret_seq.pop(0) if self.macro_ret_seq else ""
        self.seq.append("app.Run")
        return super()._run(macro_name)

    def open_workbook(self, app, path, *, trust_macros=False):
        self.open_calls.append(path)
        return super().open_workbook(app, path)


def _rich_setup(tmp_path, grid=None, cfg_name="_WeatherConfig", extra_sheets=None, **kw):
    """造 tpl/daily 真文件 + RichHooks；返回 (tpl, daily, cfg_sheet, hooks)。

    `extra_sheets`：**追加**监测数据表（如 `_shift_grid()` 那张带「本次↔上次」表头的表）。
    不能直接传 `tpl_sheets=`——RichHooks 内部已用它装配置表，重复传会 TypeError。
    """
    tpl, daily = _make_files(tmp_path)
    cfg = FakeSheet(cfg_name, _cfg_grid() if grid is None else grid)
    hooks = RichHooks(tpl_sheets=[cfg] + list(extra_sheets or []), **kw)
    hooks.wb.FullName = tpl
    hooks.dwb.FullName = daily
    return tpl, daily, cfg, hooks


# ==================== S0：入口前置校验（模板路径存在性，C21）====================
def test_s0_missing_template_raises_before_start_app(tmp_path):
    """S0：模板路径不存在 -> 入口即抛错，且**不启动 WPS**；文案如实反映「不存在」。

    缺陷背景（C21 · P2 · 全功能回归实测复现）：传入**不存在**的模板路径时——
      1. ``start_app`` 被调用（WPS 被白启动）；
      2. 最终报错文案是「汇总表被其它进程占用（可能已在 WPS/Excel 中打开）」——**误导**，
         真实原因只是文件不存在。
    根因链条：
      · 宏丢失预检 ``check_macro_lost`` 对「文件不存在 / 非 zip / 打不开」**刻意放行**
        （防误报设计，见 template_recog.py 该函数注释），不存在的路径顺利通过；
      · 占用检查发生在 ``_open_session``——**已在 start_app 之后**；且
        ``file_is_locked`` 对不存在的文件返回 True（``open(path, "r+b")`` 抛
        FileNotFoundError，落在 OSError 分支），于是报出「被占用」这一错误归因。

    本用例钉住四点：RuntimeError；文案含「不存在」；文案**不含**「被占用」；
    ``start_app`` 零调用（「先启动再报错」这一半的直接判据）。末尾附正向对照。

    判别力自检（已实测）：把 run_core 入口的 ``os.path.isfile`` 预检临时注释掉
    → 本用例判红（err 变成「被其它进程占用」且 start_app_calls==1）；复原 → 绿。

    PASS 文案：S0 模板不存在：RuntimeError 含「不存在」、无「被占用」、start_app 零调用
    """
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    missing = str(tmp_path / "不存在的模板.xlsm")
    assert not os.path.exists(missing), "前置事实：该路径确实不存在"
    err, hooks, _out = _run_quiet(
        template_path=missing, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError) is True, \
        "S0 模板不存在时抛 RuntimeError（与生产出口一致，绝不静默继续）"
    assert "不存在" in str(err), \
        "S0 报错如实反映原因（文案含「不存在」；修复前实测为「被其它进程占用」）"
    assert "被其它进程占用" not in str(err), \
        "S0 不得把「文件不存在」误报成「被其它进程占用」（错误归因会让人去关一个根本没打开的文件）"
    assert hooks.start_app_calls == 0, (
        "S0 模板不存在必须在 start_app 之前拦下（否则白启动一个 WPS 进程）；"
        "实际 start_app 调用 %d 次" % hooks.start_app_calls)
    assert hooks.open_calls == [], "S0 入口拦截时连工作簿都不应被打开"

    # 正向对照：模板**真实存在**时 start_app 照常被调用。这条同时证明上面的
    # 「零调用」不是计数器恒 0 式的假绿 —— 同一个 hooks 对象，先 0 后 >=1。
    err2, hooks2, _out2 = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err2)
    assert hooks.start_app_calls >= 1, \
        "正向对照：模板存在时 start_app 被调用（排除计数器恒 0 的假绿可能）"


# ==================== S0b：未打补丁宏硬闸（E13 · P1）====================
def test_s0b_unpatched_macro_rejected_before_start_app(tmp_path):
    """S0b：宏健在但**未打补丁**的真实模板 -> 入口硬闸，给出「修复模板宏」指引，
    且**不启动 WPS**。

    缺陷背景（E13 · P1 · 2026-10-14 faulthandler 真机取证）：未打补丁的原装宏
    （一键合并执行 → RunAllMacros）在本世代真实模板上令 WPS **崩溃/静默退出**，
    COM 调用永久阻塞——主线程卡 app.Run 4 分钟、期间零可见窗口/零弹窗、WPS 进程
    随后消失。旧注释「单趟批量在旧宏下仍可工作、TZFIX 只告警不阻断」被证伪。
    修复：run_core 入口把 check_tzfix_patch 两级判定从「告警」升级为硬闸。

    判别力自检（已实测）：把该硬闸临时改回「print 告警」→ 本用例判红
    （start_app 被调用、无中文报错）；复原 → 绿。正向对照用**已打补丁**的真实
    模板（data/templates/模板.xlsm，存储态含全部 marker）→ start_app 照常调用，
    证明闸只对「未打补丁」发力、不误伤真实文件。

    PASS 文案：S0b 未打补丁硬闸：RuntimeError 含 TZFIX 指引、start_app 零调用、
    已打补丁正向对照 start_app>=1
    """
    import shutil
    import time
    import zipfile

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    # 夹具选取走**单一口径**（`tests/_macro_prepatch_fixture.py`）：按文件名里的 epoch 排序，
    # 不按 mtime —— CI 的 data/ 由镜像整体复制注入、所有文件时间戳相同，mtime 排序会退化成
    # 目录枚举顺序 ⇒ 「挑到哪一个」跨机/跨次都不确定（§162 实测：同一提交两次 CI 结果相反）。
    # 本用例只要求「未打补丁 + 是个真工作簿」（JS 随后会被剥标记、硬闸在 patch 之前就拦），
    # 故不要求锚点完好。
    backups_dir = os.path.join(root, "data", "backups")
    from _macro_prepatch_fixture import describe_rejections, pick_prepatch_backup

    from monitor_tool.core import template_patch as _tp_sel
    pick = pick_prepatch_backup(backups_dir, _tp_sel, require_repatchable=False)
    src = pick["path"]
    assert src is not None, (
        "S0b 夹具：data/backups/ 下找不到未打补丁的宏备份（与 T12/T13 同源依赖）‖ 明细：%s"
        % describe_rejections(pick, backups_dir))
    # 合成**老世代 TZFIX 形态**：canonical 的 pre-patch JS 原生自带 [TZFIX-BATCH-V1]
    # （它是补丁注入源），而真实崩溃场景（E13 真机 faulthandler 取证）是**老世代**
    # 模板——其批量函数从未被 TZFIX 化、无该标记。故剥掉标记行模拟老世代判定形态
    # （宏无需真正可运行：硬闸在 start_app 之前就拦截）。真实老世代原件的拦截
    # 已由真机复验独立证实（A18：check_tzfix_patch 对原件返回告警文案）。
    from monitor_tool.core import template_patch as _tp2
    with zipfile.ZipFile(src) as zb:
        js_old = _tp2.decode_bin(zb.read("xl/JDEData.bin")).replace(
            "// [TZFIX-BATCH-V1]", "// [TZFIX-STRIPPED-FOR-S0B-FIXTURE]")
    assert "[TZFIX-BATCH-V1]" not in js_old, "S0b 夹具：TZFIX 标记剥离失败"
    tpl = str(tmp_path / "未打补丁模板.xlsm")
    with zipfile.ZipFile(src) as zb:
        items = {n: zb.read(n) for n in zb.namelist()}
    items["xl/JDEData.bin"] = _tp2.encode_bin(js_old)
    tmp_x = tpl + ".rezip"
    with zipfile.ZipFile(tmp_x, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in items.items():
            z.writestr(n, b)
    os.replace(tmp_x, tpl)

    _tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)  # 借 hooks（start_app 计数）
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError) is True, \
        "S0b 未打补丁模板必须 RuntimeError（E13 实证：放行会导致 WPS 崩溃 + COM 永久阻塞）"
    assert ("修复模板宏" in str(err)) and ("TZFIX-BATCH-V1" in str(err)), \
        "S0b 文案必须含 TZFIX 标记名与「修复模板宏」指引，实际 %r" % str(err)[:120]
    assert hooks.start_app_calls == 0, (
        "S0b 硬闸必须在 start_app 之前拦下（E13 实证：放行 = WPS 崩溃 + 用户侧卡死）；"
        "实际 start_app 调用 %d 次" % hooks.start_app_calls)

    # 正向对照：**已打补丁**的真实模板（存储 canonical，含全部 32 项 marker）
    # → 硬闸放行，start_app 照常调用（证明闸只对「未打补丁」发力）。
    #
    # ⚠ 2026-10-15 假红修复：此前直接对本排他句柄敏感的**工作区真实文件**
    #   （data/templates/模板.xlsm）调 is_patched(good) 并硬断言。而
    #   is_patched(路径) 对「打不开的 zip」走 except→return False（产品语义
    #   fail-closed，**正确**）——于是当外部进程（WPS / 构建 / 杀软）**瞬时独占**
    #   该模板句柄时，正向对照会把它误判成「模板未打补丁」→ 只有本用例红 →
    #   整个套件 rc≠0 → 总入口报「失败套件：主链路行为(fake)」，句柄一释放
    #   复跑即绿（实测：先锁该文件→判红，释放→复绿，与历史瞬时 FAIL 逐字同形）。
    #   修法：先**快照到临时副本**（对瞬占做有限重试），断言与 run_core 全部
    #   作用于副本 —— 与「夹具一律走拷贝、绝不裸读真实工作区文件」一致；
    #   快照持续拿不到（文件确实被长期占用）→ 显式 skip（未验证 ≠ 通过），
    #   绝不再制造假红。
    good = os.path.join(root, "data", "templates", "模板.xlsm")
    assert os.path.isfile(good), "S0b 正向对照前置：canonical 模板在场"
    snap = str(tmp_path / "canonical_模板.xlsm")
    _ok = False
    for _try in range(6):          # 瞬时独占通常在百毫秒级释放，重试即绕过
        try:
            shutil.copyfile(good, snap)
            _ok = True
            break
        except OSError:
            time.sleep(0.3)
    if not _ok:
        pytest.skip("S0b 正向对照：canonical 模板被外部进程长期占用，"
                    "无法快照（未验证，非通过）")
    from monitor_tool.core import template_patch as _tp3
    # 【§330】新补丁标记进清单后，磁盘 canonical 模板是**旧世代** ⇒ 判未打补丁
    # 是产品正确行为（老模板运行前自动重打）。在临时副本上重打到当前世代，
    # 不重打 data/（那会让 golden 基线漂移）。
    _p3 = _tp3.patch_template(snap)
    assert (_p3.get("after") or {}).get("ok"), "S0b 前置：临时副本须重打成功"
    assert _tp3.is_patched(snap), "S0b 正向对照前置：重打后应为已打补丁态"
    _tpl2, _daily2, _cfg2, hooks2 = _rich_setup(tmp_path)
    err2, hooks2, _out2 = _run_quiet(
        template_path=snap, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks2)
    _no_exception(err2)
    assert hooks2.start_app_calls >= 1, \
        "S0b 正向对照：已打补丁的真实模板 start_app 被调用（闸不误伤）"


# ==================== F2：老模板运行前自动重打宏补丁（2026-10-23）====================
def test_f2_stale_macro_is_autopatched_before_run(tmp_path):
    """🔴 **F2 回归**：老世代模板（缺 ``[WEATHER-HISTORY-V1]``）⇒ 运行前**自动重打补丁**。

    缺陷形态（2026-10-23 三方审查实证）：发布说明 v2026.10.23.0858 承诺
    「宏会被自动重打补丁：老模板缺 ``[WEATHER-HISTORY-V1]`` ⇒ 工具自检报… ⇒
    **自动重打**（写前自动备份）」，而**运行路径从不调用**修补逻辑
    （只有手动「修补宏…」按钮会调）⇒
    老用户升级后跑**回填历史期**时，天气**仍是 N/A**，且界面**无任何提示**
    ⇒ 升级本身反而引入新坑（承诺与实现不一致，比功能缺失更伤信任）。

    判别力：**行为级**（真跑 run_core ⇒ 看**文件里的标记**是否被补齐），
    不是读源码字面（ADR-6）。⇒ 变异「注释掉自动重打」⇒ 本用例判红。

    PASS 文案：老模板缺新标记 ⇒ 运行前自动重打 ⇒ 标记补齐 + 写前有备份
    """
    import glob
    import shutil
    import time
    import zipfile

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    good = os.path.join(root, "data", "templates", "模板.xlsm")
    assert os.path.isfile(good), "F2 夹具前置：canonical 模板不在场"
    from monitor_tool.core import template_patch as _tp
    from monitor_tool.core.common import MACRO_PATCH_MARKERS

    # ① 快照 canonical 模板（对瞬时独占有限重试；拿不到 ⇒ 显式 skip）
    snap = str(tmp_path / "canonical_模板.xlsm")
    _ok = False
    for _try in range(6):
        try:
            shutil.copyfile(good, snap)
            _ok = True
            break
        except OSError:
            time.sleep(0.3)
    if not _ok:
        pytest.skip("F2 夹具：canonical 模板被外部进程长期占用，无法快照（未验证，非通过）")

    # ② 剥掉**新**标记（模拟"老世代但其它补丁都在"的模板）
    stale = str(tmp_path / "老世代模板.xlsm")
    with zipfile.ZipFile(snap) as zb:
        items = {n: zb.read(n) for n in zb.namelist()}
    js = _tp.decode_bin(items["xl/JDEData.bin"])
    assert "[WEATHER-HISTORY-V1]" in js, "F2 夹具前置：canonical 应含新标记"
    js_old = js.replace("// [WEATHER-HISTORY-V1]",
                        "// [WEATHER-HISTORY-STRIPPED-FOR-F2-FIXTURE]")
    assert "[WEATHER-HISTORY-V1]" not in js_old, "F2 夹具：新标记剥离失败"
    items["xl/JDEData.bin"] = _tp.encode_bin(js_old)
    tmp_x = stale + ".rezip"
    with zipfile.ZipFile(tmp_x, "w", zipfile.ZIP_DEFLATED) as z:
        for n, b in items.items():
            z.writestr(n, b)
    os.replace(tmp_x, stale)

    # ③ 真跑一次 run_core（fake hooks，不起 WPS）
    _tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, out = _run_quiet(
        template_path=stale, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)

    # ④ **行为判据**：文件里的标记被补齐了（真读回，不是看源码）
    with zipfile.ZipFile(stale) as zb:
        js_after = _tp.decode_bin(zb.read("xl/JDEData.bin"))
    assert "[WEATHER-HISTORY-V1]" in js_after, \
        "F2：老模板运行前**没有**被自动重打补丁 ⇒ 天气历史窗口仍不生效（发布说明承诺未兑现）"
    missing = [d for t, d in MACRO_PATCH_MARKERS if t not in js_after]
    assert not missing, "F2：自动重打后仍缺标记：%r" % (missing,)
    # ⑤ 写前有备份（可回滚）
    baks = glob.glob(os.path.join(os.path.dirname(stale), "backups", "*.xlsm"))
    assert baks, "F2：自动重打前**没有**备份（写前备份是数据安全的底线）"


def test_u2_single_run_creates_prerun_snapshot(tmp_path):
    """U2：**单趟**模式也必须建 `.预运行_` 快照（= 本次运行开始前的干净起点）。

    缺陷形态（真实用户审查 F6）：`_backup_template_prerun` 的**唯一**调用点在
    逐轮分支 ⇒ 单趟跑完只有 `.自动备份_` 滚动池可退，而那池子里全是**运行中途**的
    状态 ⇒ 用户手册写的「回到**本次运行开始前**的干净起点」在单趟场景**不存在**
    ⇒ 跑废了只能在一堆中途快照里挑。

    ⇒ 判据是**产物级**：跑一次单趟 ⇒ 盘上必须出现 `.预运行_` 备份。
    """
    import glob
    import os as _os

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    err, _hooks, _out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None
    assert res.mode == "single", "本用例必须走**单趟**分支：%r" % (res.mode,)
    pre = glob.glob(_os.path.join(_os.path.dirname(tpl), "backups", "*.预运行_*"))
    assert pre, (
        "单趟跑完**没有**预运行快照 ⇒ 用户没有『回到本次运行开始前』的干净起点：%r"
        % (_os.listdir(_os.path.join(_os.path.dirname(tpl), "backups"))
           if _os.path.isdir(_os.path.join(_os.path.dirname(tpl), "backups")) else None,))


def test_f2_autorepatch_can_be_disabled(tmp_path):
    """F2 回归：自动重打**必须可被显式关闭**（否则反面对照会被"自动修好"而失效）。

    缺陷形态（2026-10-23 真机 E2E 实测）：真机套件 `verify_block_hdr_sync` 的
    **反面对照**是**故意删掉**宏里的块头行同步机制做出来的，而那两段机制里就带着
    ``[BLOCK-HDR-V1]`` / ``[BLOCK-HDR-RESTORE-V1]`` 标记 ⇒ 自动重打看到"缺标记"
    就把机制**补了回去** ⇒ **反面对照被中和** ⇒ 该闸报「反向对照没有判出缺口
    ⇒ 本闸无分辨力」。

    ⇒ 产品**无法**区分「老模板待升级」与「反面对照刻意删机制」（标记口径同形）
    ⇒ 只能由调用方显式关闭 ⇒ 这里做**双向**断言：关 ⇒ 不补；开 ⇒ 补。

    PASS 文案：auto_repatch_macro=False 时缺标记**保持缺失**；True 时被补齐
    """
    import glob
    import shutil
    import time
    import zipfile

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    good = os.path.join(root, "data", "templates", "模板.xlsm")
    assert os.path.isfile(good), "F2 夹具前置：canonical 模板不在场"
    from monitor_tool.core import template_patch as _tp

    def _make_stale(dst: str) -> None:
        """造一份「缺 [WEATHER-HISTORY-V1]」的老世代模板。"""
        with zipfile.ZipFile(good) as zb:
            items = {n: zb.read(n) for n in zb.namelist()}
        js = _tp.decode_bin(items["xl/JDEData.bin"])
        js_old = js.replace("// [WEATHER-HISTORY-V1]",
                            "// [WEATHER-HISTORY-STRIPPED-FOR-F2-SWITCH]")
        assert "[WEATHER-HISTORY-V1]" not in js_old, "F2 夹具：新标记剥离失败"
        items["xl/JDEData.bin"] = _tp.encode_bin(js_old)
        tmp_x = dst + ".rezip"
        with zipfile.ZipFile(tmp_x, "w", zipfile.ZIP_DEFLATED) as z:
            for n, b in items.items():
                z.writestr(n, b)
        os.replace(tmp_x, dst)

    def _has_marker(path: str) -> bool:
        with zipfile.ZipFile(path) as zb:
            return "[WEATHER-HISTORY-V1]" in _tp.decode_bin(zb.read("xl/JDEData.bin"))

    # ① 关掉 ⇒ 标记**保持缺失**（宏按原样跑）
    stale_off = str(tmp_path / "老世代_关闭重打.xlsm")
    _make_stale(stale_off)
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, out = _run_quiet(
        template_path=stale_off, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks,
        auto_repatch_macro=False)
    _no_exception(err)
    assert not _has_marker(stale_off), (
        "auto_repatch_macro=False 时**不得**重打补丁 —— 反面对照会被自动修好而失效")

    # ② 打开（默认）⇒ 标记被补齐（生产行为不变）
    stale_on = str(tmp_path / "老世代_开启重打.xlsm")
    _make_stale(stale_on)
    tpl2, _daily2, _cfg2, hooks2 = _rich_setup(tmp_path)
    err2, hooks2, out2 = _run_quiet(
        template_path=stale_on, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks2)
    _no_exception(err2)
    assert _has_marker(stale_on), (
        "auto_repatch_macro=True（默认）时**必须**重打补丁（发布说明的承诺）")
    del glob, shutil, time


def test_f2_repatch_success_is_visible_to_user(tmp_path, monkeypatch):
    """F2：自动重打**成功**也必须让用户看见（重打改写了用户的模板文件）。

    ⚠ 用户有权知道自己的文件被改过；且"改了文件却不说"在下次出问题时
    会变成排查黑洞。
    """
    from monitor_tool.core import run_core as _rc_mod
    from monitor_tool.core import template_patch as _tp_mod

    monkeypatch.setattr(_rc_mod, "check_macro_current",
                        lambda path: "汇总表内嵌宏不是当前世代（缺 1 项补丁标记）")
    # ⚠ 必须用**真实契约形状**：repair_macro 的 report **没有顶层 ok**，
    #   成功判据是 after.ok。旧用例伪造 {"ok": True} ⇒ 生产判据错了一整年都没红。
    monkeypatch.setattr(_tp_mod, "patch_template",
                        lambda path: {"path": path, "after": {"ok": True},
                                      "patch": "already", "backup": None})

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    err, _hooks, _out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None
    assert res.macro_repatch_done is True, "重打成功必须置位（用户文件被改过）"
    assert res.macro_repatch_error is None
    assert "已自动重打" in "\n".join(res.summary_lines()), res.summary_lines()

    # ---- 判别力对照：判据必须是 after.ok，不是顶层 ok ----
    # 伪造一个"顶层 ok=True 但没有 after"的返回（这正是旧代码误判的形状）：
    # 若有人把判据改回 _rep.get("ok")，下面这条会立刻判 成功 ⇒ 断言红。
    monkeypatch.setattr(_tp_mod, "patch_template",
                        lambda path: {"ok": True, "path": path})
    tpl2, _d2, _c2, hooks2 = _rich_setup(tmp_path)
    err2, _h2, _o2, res2 = _run_quiet_res(
        template_path=tpl2, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks2)
    _no_exception(err2)
    assert res2 is not None
    assert res2.macro_repatch_done is False, (
        "只有顶层 ok、没有 after.ok 时必须判**未成功**（这才是生产真实形状）；"
        "判成成功说明又退回 _rep.get(\"ok\") 了")
    assert res2.macro_repatch_error, "未成功必须留原因（不许静默）"


def test_f2_repatch_error_alone_degrades_outcome():
    """F2：**只**因为重打失败，结果也必须降级为 warn（判别力守卫）。

    ⚠ 为什么必须单独写一条**纯函数**用例：集成场景里 outcome 往往**同时**被别的
    条件拉成 warn（回读对账 / 天气 N/A …）⇒ 删掉重打这一条分支，集成用例照样绿
    ⇒ 守卫就没有判别力。本用例把其它条件全部置为"正常"，只留重打失败 ⇒
    删分支必判红。

    PASS 文案：只有「重打失败」这一个异常信号时，outcome 仍是 warn；
    去掉这个信号后必须回到 ok
    """
    from monitor_tool.core.run_core import RunResult

    r = RunResult()
    r.saved_ok = True
    r.macro_ok = True
    r.macro_repatch_error = "磁盘只读"
    assert r.outcome == "warn", (
        "重打失败 ⇒ outcome 必须降级为 warn：%r" % (r.outcome,))

    # 对照组：同样"一切正常"但没有重打失败 ⇒ 必须是 ok（不许无脑 warn）
    r2 = RunResult()
    r2.saved_ok = True
    r2.macro_ok = True
    assert r2.outcome == "ok", (
        "没有重打失败时不得降级（否则所有运行都变黄，告警就没人看了）：%r" % (r2.outcome,))


def test_f2_repatch_failure_degrades_outcome_and_is_explained(tmp_path, monkeypatch):
    """F2：自动重打**失败** ⇒ 不阻断运行，但必须降级 outcome + 明说原因。

    ⚠ 失败时宏仍是旧世代 ⇒ 个别功能（如回填历史期的天气）会**静默不生效**
    ⇒ 报"完成"就是静默假绿（本仓铁律第 2 条）。
    """
    from monitor_tool.core import run_core as _rc_mod
    from monitor_tool.core import template_patch as _tp_mod

    monkeypatch.setattr(_rc_mod, "check_macro_current",
                        lambda path: "汇总表内嵌宏不是当前世代（缺 1 项补丁标记）")

    def _boom(path):
        raise RuntimeError("磁盘只读")

    monkeypatch.setattr(_tp_mod, "patch_template", _boom)

    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    err, _hooks, _out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None, "重打失败不得让运行失败（老模板也能跑）"
    assert res.macro_repatch_error, "重打失败必须留原因（不许静默）"
    assert res.outcome == "warn", (
        "重打失败 ⇒ outcome 必须降级为 warn（不能报『完成』）：%r" % (res.outcome,))
    text = "\n".join(res.summary_lines())
    assert "自动重打未成功" in text, text
    assert "修补宏" in text, "必须给出**可执行**的下一步（手动重打入口）"


# ==================== S1：打开 / 复用 / 占用检查 ====================
def test_s1_reuse_already_open_workbook(tmp_path):
    """S1：汇总表已在本实例打开 -> 复用，绝不再次 Open。

    重复 Open 会让 WPS 弹「已打开，是否重新打开？」，看门狗按 AFFIRMATIVE 关键词
    自动点「是」-> **丢弃用户未保存的修改**。这是本项目踩过的真实丢数据路径。

    PASS 文案：S1 复用已打开工作簿：不调用 Open、打印复用提示、照常保存
    """
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    hooks.app.Workbooks = [hooks.wb]      # 本实例中「已打开」的只有汇总表
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.open_calls == [], "S1 已打开的工作簿被复用，未再次 Open（防丢用户未保存修改）"
    assert "已在本 WPS 实例中打开，直接复用" in out, "S1 复用必须告知用户（不留隐式行为）"
    assert hooks.wb.saves == 1, "S1 复用的工作簿仍照常保存"


def test_s1_same_basename_other_path_raises_with_actionable_hint(tmp_path):
    """S1：实例里开着**另一个目录下的同名**汇总表 ⇒ 明确报错，绝不硬开。

    缺陷形态（2026-10-23 · AGENTS.md 明文红线「同名文件不能同时打开」）：
    `_find_open_workbook` 只按**规范化全路径**比对 ⇒ 实例里开着另一个目录下的
    `汇总表.xlsm` 时**认不出来** ⇒ 继续 Open ⇒ WPS 触发同名冲突 ⇒ 表现为
    「RPC 服务器不可用 / 打开后 0 个已保存的工作簿 / 无法枚举工作表」
    —— **都与真实原因无关**，用户会去查文件权限，方向全错。

    ⇒ 修法：显式认出「同名另一路径」⇒ 给出**可执行**的指引（关掉它，或改名）。

    PASS 文案：报错含「另一个同名」+ 两个路径、未 Open、未写盘
    """
    import os as _os
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    other_dir = _os.path.dirname(_os.path.dirname(tpl))
    same_name_other = _os.path.join(other_dir, "别的目录", "汇总表.xlsm")
    leftover = FakeWorkbook("汇总表", [], full_name=same_name_other)
    hooks.app.Workbooks = [leftover]      # ⚠ 只放**另一个**同名簿（不放目标簿）
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    assert err is not None, "同名另一路径时**必须**报错（不得硬开）"
    assert "另一个同名" in str(err), "报错必须点明是『同名』这一真实原因：%r" % (err,)
    assert same_name_other in str(err), "报错必须给出已打开那个文件的路径：%r" % (err,)
    assert tpl in str(err), "报错必须给出本次要打开的路径：%r" % (err,)
    assert hooks.open_calls == [], "同名冲突时**不得**再 Open（否则触发 WPS 模态框）"
    assert hooks.wb.saves == 0, "同名冲突时不得写盘"


def test_s1_same_basename_same_path_is_still_reused(tmp_path):
    """S1：**同一路径**的同名簿 ⇒ 仍然**复用**（新闸不得误伤原有的复用行为）。"""
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    hooks.app.Workbooks = [hooks.wb]      # hooks.wb.FullName == tpl（同路径）
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.open_calls == [], "同路径的已打开簿必须复用（不得误报同名冲突）"
    assert "已在本 WPS 实例中打开，直接复用" in out, out


def test_s1_different_name_is_not_blocked(tmp_path):
    """S1：实例里开着**不同名**的工作簿 ⇒ 不得被新闸拦下（不得误伤）。"""
    import os as _os
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    other = FakeWorkbook("别的表", [], full_name=_os.path.join(_os.path.dirname(tpl), "别的表.xlsm"))
    hooks.app.Workbooks = [other]
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert len(hooks.open_calls) == 1, "不同名的簿不得触发同名闸（应当正常打开一次）"
    assert hooks.open_calls[0].endswith("汇总表.xlsm"), hooks.open_calls


def test_s1_locked_template_raises_without_open(tmp_path, monkeypatch):
    """S1：汇总表被其它进程占用 -> 明确报错，绝不尝试 Open。

    真机独占句柄无法在 fake 下复现，故占据态由注入替身提供；锚点断言的是
    「占用时的处置」这一可观测结果（报错 + 不 Open + 不写盘）。

    PASS 文案：S1 占用检查：报错含「被其它进程占用」、未 Open、未写盘
    """
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    monkeypatch.setattr(_rsn, "_file_is_locked", lambda p: True)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError) is True, "S1 占用时抛 RuntimeError（绝不静默继续）"
    assert "被其它进程占用" in str(err), "S1 占用报错给出可执行归因（让用户去关文件）"
    assert hooks.open_calls == [], "S1 占用时绝不调用 Workbooks.Open"
    assert hooks.wb.saves == 0, "S1 占用时未发生任何写盘"


# ==================== S3：日报表打开方式 / 打开次序 / 交错激活 ====================
# 【ADR-6 迁移说明】以下三条原本是 tests/test_gui_logic.py 里的**结构断言**
# （"run_core 源码里必须出现 dwb = hooks.open_workbook(...)"、"必须出现
# for _ in range(2):"）。结构断言在 run_core 拆分（S1–S4 -> _open_session）时
# 会**假红**——行为没变，只是字面不在同一个函数体里了。按 ADR-6「断言行为、
# 不断言实现」，迁移为对 fake 记录的**运行时事实**下断言：谁被打开、以什么次序
# 被打开、Activate 事件的真实交错形态。
def _norm(p):
    """路径归一（大小写 + 分隔符），用于比对 open 记录。"""
    return os.path.normcase(os.path.abspath(p))


def _opened_seq(hooks):
    return [_norm(p) for p in hooks.open_calls]


def test_s3_daily_opened_through_hooks_seam(tmp_path):
    """S3：日报表必须经 hooks.open_workbook 打开，不得绕过 seam 直调 app.Workbooks.Open。

    为什么必须过 seam：RunHooks.open_workbook 是「占用检查 + 复用查重 + 统一
    UpdateLinks 参数」的唯一入口。绕开它直开，等于同时拆掉三道防线——最坏情况是
    WPS 弹「已打开，是否重新打开？」被看门狗自动点「是」，丢弃用户未保存修改。

    PASS 文案：S3 日报表经 hooks.open_workbook 打开，未绕过 seam 直调 Workbooks.Open
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert _norm(daily) in _opened_seq(hooks), (
        "S3 日报表必须经 hooks.open_workbook 打开（seam 是可替换与可观测的唯一入口）；"
        "实际 open 记录=%r" % (hooks.open_calls,))
    assert hooks.direct_open_calls == [], (
        "S3 打开工作簿不得绕过 hooks.open_workbook 直调 app.Workbooks.Open；"
        "实际直开记录=%r" % (hooks.direct_open_calls,))
    assert _norm(tpl) in _opened_seq(hooks), (
        "S3 汇总表同样经 hooks.open_workbook 打开（本条同时充当次序断言的前置事实）")


def test_s3_template_opened_strictly_before_daily(tmp_path):
    """S3：汇总表必须先于日报表打开。

    日报表带指向汇总表的外部链接。先开汇总表、再在同一实例开日报表，链接源才
    已在内存中可解析；反过来开，日报表解析链接时源簿尚未加载，跨簿公式会取到
    空值/旧值——这正是「先关汇总表再单独开日报表」那版实现数据偏移的根因。

    PASS 文案：S3 汇总表 Open 严格早于日报表 Open
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    _seq = _opened_seq(hooks)
    assert _norm(tpl) in _seq, "S3 汇总表被打开（次序断言的前置事实）"
    assert _norm(daily) in _seq, "S3 日报表被打开（次序断言的前置事实）"
    assert _seq.index(_norm(tpl)) < _seq.index(_norm(daily)), (
        "S3 汇总表 Open 必须严格早于日报表 Open（日报表外部链接的源簿须先加载）；"
        "实际次序=%r" % ([os.path.basename(p) for p in hooks.open_calls],))


def test_s3_activation_is_interleaved_round_trip(tmp_path):
    """S3：两份文件被**交错往返**激活，而不是「各激活过一次」就算数。

    WPS 的跨簿链接在被激活（真正加载进 UI）后才刷新。只激活一次只能保证其中一份
    完成加载，另一份仍停在「只显示未加载」状态，宏读到的链接值是旧的。故必须
    来回激活若干轮，让两份都各自完成加载。

    判别力说明（这里特意不写成"两个 Activate 都出现过"）：
      * 「都出现过」无法区分 `for _ in range(2): wb/dwb 交替` 与
        `for _ in range(2): wb.Activate(); wb.Activate()`（退化成只激活一份），
        后者照样让两条断言全绿——典型的假网。
      * 故同时断言「交替」与「日报表在往返段至少被激活 2 次」：
        前者挡住"只激活一份"，后者挡住"只来不回（range 改成 1）"。

    PASS 文案：S3 宏前 Activate 呈 wb/dwb 交错往返，日报表至少被激活 2 次
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "app.Calculate" in hooks.seq, "S3 时序基准存在（激活往返后紧接全局重算）"
    _pre = [e for e in hooks.seq[:hooks.seq.index("app.Calculate")]
            if e.endswith(".Activate")]
    assert "dwb.Activate" in _pre, (
        "S3 重算前日报表被激活过（否则其外部链接停留在未加载状态）；实际=%r" % (_pre,))
    assert "wb.Activate" in _pre, (
        "S3 重算前汇总表被激活过（否则其外部链接停留在未加载状态）；实际=%r" % (_pre,))
    _bad = [(a, b) for a, b in zip(_pre, _pre[1:]) if a == b]
    assert not _bad, (
        "S3 重算前的 Activate 必须 wb/dwb **交错往返**（连续两次激活同一份等于"
        "另一份从未被激活，链接不会刷新）；相邻重复=%r，完整序列=%r" % (_bad, _pre))
    assert _pre.count("dwb.Activate") >= 2, (
        "S3 往返段日报表至少被激活 2 次（range(2) 的往返语义：去一趟回一趟）；"
        "实际=%r" % (_pre,))
    assert _pre[0] == "wb.Activate", (
        "S3 往返从汇总表起手（先加载链接源，再切到日报表让其解析）；实际=%r" % (_pre,))


# ==================== S4：来回 Activate + Calculate + 清弹窗 ====================
def test_s4_activate_calculate_before_macro(tmp_path, monkeypatch):
    """S4：两份文件来回 Activate + app.Calculate() + 清弹窗，且全部发生在宏之前。

    顺序是这条链路的全部意义：先来回激活让两份文件都完全加载、再全局重算，
    宏才不会读到「只显示未加载」的链接；清弹窗必须早于宏，否则 Open/Activate
    阶段残留的模态框会让后续 app.Run 永久阻塞。

    PASS 文案：S4 重算与清弹窗均在宏之前，且两份文件被来回激活
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    alert_calls = []
    # ⚠ 打桩点（§101 后）：`_try_handle_wps_alert` 的**调用点**在 `_drain_alerts` 内，
    #   而 `_drain_alerts` 现在住在 **run_single** ⇒ 名字在 run_single 的命名空间里解析
    #   ⇒ 打桩必须打在 `_rs`（打在 `_rc` 上是空转，且 `_rc` 已不再有这个名字 ⇒ 直接报错）。
    monkeypatch.setattr(_rs, "_try_handle_wps_alert",
                        lambda hwnd, pids: (alert_calls.append(
                            "宏前" if not hooks.macro_calls else "宏后"), False)[1])
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "app.Calculate" in hooks.seq, "S4 打开后调用了 app.Calculate()（先全局重算再写）"
    assert "app.Run" in hooks.seq, "S4 之后确实进入了宏调用（时序基准存在）"
    assert hooks.seq.index("app.Calculate") < hooks.seq.index("app.Run"), \
        "S4 app.Calculate() 严格早于首次宏调用（宏不得读到未重算的链接）"
    _pre = hooks.seq[:hooks.seq.index("app.Run")]
    assert _pre.count("dwb.Activate") >= 2, "S4 宏前日报表被 Activate 至少 2 次（两份文件来回激活）"
    assert _pre.count("wb.Activate") >= 3, "S4 宏前汇总表被 Activate 至少 3 次（来回 + 收尾定位）"
    assert "宏前" in alert_calls, "S4 宏前执行过清弹窗（激活阶段的模态框必须被消纳）"


# ==================== S5：配置表按内容指纹定位 ====================
def test_s5_config_sheet_located_by_fingerprint(tmp_path):
    """S5：配置表按内容指纹定位，而非按写死的常量表名。

    用户把配置表改名后，按常量名定位会写进**另一张空表**：开关与配置静默不生效，
    宏照常跑完并报「完成」——这是改名鲁棒性整件事要对付的失效形态。

    PASS 文案：S5 配置写回落在指纹命中的表，常量名表未被误写
    """
    tpl, _daily = _make_files(tmp_path)
    renamed = FakeSheet("配置表已被用户改名", _cfg_grid())
    const_named = FakeSheet("_WeatherConfig")
    hooks = RichHooks(tpl_sheets=[const_named, renamed],
                      daily_sheets=[FakeSheet("日报主表")])
    hooks.wb.FullName = tpl
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={"GEN_PERIODS": "7"}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert len(renamed.writes) > 0, "S5 配置写回落在按内容指纹命中的表（用户改名后仍正确）"
    assert const_named.writes == [], "S5 常量名表未被误写（按名定位会把配置写进空表）"
    assert renamed.val(2, 2) == "7", "S5 已存在的配置键 GEN_PERIODS 被原地更新为 7"


# ==================== S6：配置写回 / 开关写回 / 启用计数 ====================
def test_s6_switch_writeback_and_enabled_count(tmp_path):
    """S6：开关按本次请求翻转、未管理的开关保持原值、启用计数取**写回后的真实启用态**。

    第三条是 2026-08-31 的真实缺陷：判据曾取「本次请求了多少启用」，
    调用方传空 dict（合法的「只跑宏、不改开关」场景）时恒为 0，于是告警
    「未启用任何工作表」——而宏侧 MF_IsSheetEnabled 是 fail-open，实际全部启用。

    PASS 文案：S6 开关翻转/未管理保持/启用计数按真实启用态（3 项中启用 1 项）
    """
    tpl, _daily, cfg, hooks = _rich_setup(tmp_path)
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={"垂直位移": False}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert cfg.val(5, 2) == "false", "S6 开关写回：面板请求关闭的「垂直位移」被翻为 false"
    assert cfg.val(6, 2) == "true", "S6 开关写回：未纳入本次请求的「水平位移」保持原值（不误关）"
    assert "工作表开关区块：3 项中启用 1 项" in out, \
        "S6 启用计数取写回后的真实启用态（而非「本次请求了多少启用」）"


# ==================== S7 置位 + S11 还原（静默模式）====================
def test_s7_silent_mode_forced_then_restored(tmp_path):
    """S7/S11：运行期强制 SILENT_MODE=true，结束还原为用户原值，且**还原先于保存**。

    还原是最容易在重构中丢失的一段：丢了之后用户文件里的 SILENT_MODE 永久停在
    true，此后手动操作时宏内诊断框不再弹出，排查方向整个失效。
    「还原先于保存」同样关键：否则落盘的是运行期值而非用户原值。

    PASS 文案：S7 宏时刻为 true / S11 结束还原为 false / 还原先于保存
    """
    tpl, _daily, cfg, hooks = _rich_setup(tmp_path)
    hooks.probe_at_macro = lambda: cfg.val(1, 2)
    hooks.probe_at_save = lambda: cfg.val(1, 2)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.macro_snapshots and hooks.macro_snapshots[0] == "true", \
        "S7 宏执行时 SILENT_MODE 已被强制置 true（抑制宏内成串诊断弹窗）"
    assert cfg.val(1, 2) == "false", "S11 运行结束把 SILENT_MODE 还原为用户原值 false"
    assert hooks.save_time_values and hooks.save_time_values[0] == "false", \
        "S11 还原发生在保存之前（落盘是用户原值，而非运行期值 true）"


def test_s7_silent_mode_autocreated_row_is_cleared(tmp_path):
    """S7/S11：配置表缺 SILENT_MODE 键时运行期补建，结束时**整行清空**回到「无此键」。

    补建是 [SILENT-KEY-AUTOBUILD-V1] 的修复（缺键文件原本静默永不起效）；
    而若还原时只把值改回 false、留下一行 SILENT_MODE，用户的文件里就多了一个
    dangling 键——运行结束不留痕迹是这里的明确约定。

    PASS 文案：S7 补建为 true / S11 结束后整行清空（不留 dangling 键）/ 补建有告知
    """
    tpl, _daily, cfg, hooks = _rich_setup(tmp_path, grid=_cfg_grid(with_silent=False))
    hooks.probe_at_macro = lambda: (cfg.val(3, 1), cfg.val(3, 2))
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.macro_snapshots and hooks.macro_snapshots[0] == ("SILENT_MODE", "true"), \
        "S7 配置表缺 SILENT_MODE 键时运行期补建并置 true"
    assert cfg.val(3, 1) == "", "S11 补建行结束后 A 列被清空（不留 dangling 键）"
    assert cfg.val(3, 2) == "", "S11 补建行结束后 B 列被清空（回到「无此键」等价态）"
    assert "运行期已补建" in out, "S7 补建 SILENT_MODE 必须告知用户（隐式改用户文件不可接受）"


# ==================== S8：逐轮判定条件 ====================
def test_s8_per_round_requires_daily_workbook(tmp_path):
    """S8：逐轮要求「K≥2 + 勾选 PDF 导出 + 提供日报表」三者齐备；缺日报表 -> 回退单趟且明示。

    用例10 守的是「未勾选 PDF 导出」这一半；本用例守「日报表缺失」这一半。
    回退本身是数据模型决定的（分析区只算最新一期），但**静默**回退会让面板上
    填了 rounds=5 的用户以为 5 期都追完了。

    PASS 文案：S8 缺日报表 -> 单趟 + 宏 1 次 + 原因入日志与结果
    """
    tpl, _daily = _make_files(tmp_path)
    missing_daily = str(tmp_path / "不存在的日报表.xlsm")
    hooks = FakeHooks()
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=missing_daily, export_pdf=True, rounds=3, hooks=hooks)
    _no_exception(err)
    assert res.mode == "single", "S8 缺日报表工作簿 -> 回退单趟（逐轮三条件不齐）"
    assert len(hooks.macro_calls) == 1, "S8 回退单趟时宏只调用 1 次（未跑满 rounds=3）"
    assert "未提供日报表路径" in out, "S8 回退原因写进日志（填了 rounds 却只跑 1 趟必须被告知）"
    assert res.pdf_skipped == "未提供日报表工作簿", "S8 无日报表工作簿时 PDF 跳过原因入结果对象"


# ==================== S9：_RunContext 装配字段 ====================
def test_s9_ctx_mode_and_rounds_requested(tmp_path):
    """S9：ctx 装配的 mode / rounds_requested 必须如实下发到结果对象。

    这两个字段是界面摘要与「落盘进度」判据的基石：mode 写反会把单趟当逐轮、
    从而误报「还有 N 轮未落盘」；rounds_requested 写错则用户无从核对请求与执行。

    PASS 文案：S9 单趟 mode=single/requested=1；逐轮 mode=rounds/requested=2
    """
    tpl, _daily, _cfg, hooks1 = _rich_setup(tmp_path)
    err1, _h1, _o1, res1 = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks1)
    _no_exception(err1)
    assert res1.mode == "single", "S9 单趟场景 mode 装配为 single"
    assert res1.rounds_requested == 1, "S9 单趟场景 rounds_requested 如实为 1"

    tpl2, daily2, _cfg2, hooks2 = _rich_setup(tmp_path)
    err2, _h2, _o2, res2 = _run_quiet_res(
        template_path=tpl2, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily2, export_pdf=True, rounds=2, pdf_mode="com", hooks=hooks2)
    _no_exception(err2)
    assert res2.mode == "rounds", "S9 逐轮场景 mode 装配为 rounds"
    assert res2.rounds_requested == 2, "S9 逐轮场景 rounds_requested 如实为 2"


def test_s9_switch_counts_reach_rounds_context(tmp_path, monkeypatch):
    """S9：开关区块的**真实启用态**必须随 ctx 下发到逐轮分支，不能停在 S0 的防御性初值 0。

    `ctx.switch_entries` / `ctx.enabled_n` 的唯一消费点是 `_run_rounds` 里
    「宏返回空时区分『开关全关闭』与『日期清单耗尽』」这一分支。两者若停留在初值 0，
    该分支永不成立 —— 用户把「所有开关都关着」误读成「数据用完了」，排查方向彻底跑偏。

    【ADR-6 抽取风险】这两个值当前是在 ctx 装配处**一次性**写入的
    （run_core.py:1331 `switch_entries=_switch_entries, enabled_n=_enabled_n`）。
    ctx 创建点提前到 S0 末之后，装配处拿到的仍是 S0 的防御性初值
    （run_core.py:1184 `_enabled_n, _switch_entries = 0, 0`），
    必须由 `_prepare_execution` 在 `_count_enabled_switches` 之后**显式回写**。
    本用例就是这条回写的守卫。

    PASS 文案：S9 开关启用态随 ctx 下发到逐轮分支（3 项中启用 2 项，非 S0 初值 0）
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    _real = _rc._run_rounds
    seen = {}

    def _spy(ctx):
        # 记录**真实运行时实参**后照常执行原逻辑（不是把它替身掉）
        seen["switch_entries"] = ctx.switch_entries
        seen["enabled_n"] = ctx.enabled_n
        return _real(ctx)

    monkeypatch.setattr(_rc, "_run_rounds", _spy)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert "switch_entries" in seen, \
        "S9 逐轮分支确实被调用（否则本用例的观察点根本不存在，断言会假绿）"
    assert seen["switch_entries"] == 3, (
        "S9 逐轮分支收到的 switch_entries 是配置表的真实区块条数（默认网格 3 项）；"
        "实际=%r（若为 0 说明装配的是 S0 防御性初值）" % (seen["switch_entries"],))
    assert seen["enabled_n"] == 2, (
        "S9 逐轮分支收到的 enabled_n 是写回后的真实启用数（默认网格 3 项中启用 2 项）；"
        "实际=%r（若为 0 说明装配的是 S0 防御性初值）" % (seen["enabled_n"],))


def test_s9_zero_append_all_switches_off_is_named(tmp_path):
    """S9：逐轮下宏零追加时，必须区分「开关全关闭」与「日期清单耗尽」。

    两者对用户的含义完全不同：前者要去「执行开关」页勾选，后者是数据真的用完了。
    混为一谈会让人在「所有开关都关着」时去改日期清单 —— 排查方向彻底跑偏。

    【本用例补的是一条此前零覆盖的生产分支】判据
    `if ctx.switch_entries > 0 and ctx.enabled_n == 0`（run_core.py:591）**读的是
    ctx 上的值**，不是本轮局部计数；全库检索其输出文案「至少勾选一张表」，此前
    只有 src 一处、测试零处 —— 这条分支从未被任何用例走过。它同时是上面那条
    ctx 跨函数传递的**端到端**验收点（不靠 monkeypatch，走完整 run_core）。

    PASS 文案：S9 开关全关闭导致零追加 -> stop_reason=all_switches_off 且给出可执行指引
    """
    _grid_all_off = {
        (1, 1): "SILENT_MODE", (1, 2): "false",
        (2, 1): "GEN_PERIODS", (2, 2): "5",
        (4, 1): "=== 工作表自动新增数据开关 ===",
        (5, 1): "垂直位移", (5, 2): "false",
        (6, 1): "水平位移", (6, 2): "false",
    }
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, grid=_grid_all_off, macro_ret="")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=3, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert res is not None, "S9 逐轮场景返回了 RunResult（观察点存在）"
    assert res.zero_append is True, "S9 宏返回空被记为 zero_append（零追加事实成立）"
    assert res.stop_reason == "all_switches_off", (
        "S9 开关区块全部关闭导致宏零追加时，stop_reason 必须点名 all_switches_off"
        "（否则用户会把「开关没勾」误读成「数据用完了」）；实际=%r" % (res.stop_reason,))
    assert "至少勾选一张表" in out, (
        "S9 该情形必须给出可执行的归因指引（去「执行开关」页勾选），而不是只报零追加")


# ==================== S9b：单趟模式对称补齐「开关全关」判定（E12a）====================
def test_s9b_single_all_switches_off_skips_macro(tmp_path):
    """S9b：**单趟**模式 + 开关全关 → 不调宏、stop_reason=all_switches_off、
    zero_append=True（outcome 派生为中性 zero）、摘要明示「跳过宏执行」。

    缺陷背景（E12a · 2026-10-14 真机实测）：逐轮分支早有 all_switches_off 判定
    （S9 守卫），单趟分支却只打 ⚠ 警告就照常跑宏并报「完成」——全关时宏必然跳过
    所有表，跑一趟纯属空转，且两条路径行为分裂（同为全关，逐轮显式终止、单趟报
    成功）。修复：分派处对称补齐——单趟 + 区块有条目且全关 → 不调宏，走正常
    保存/回读收尾（数据零改动、结束原因进摘要）。

    判别力自检（已实测）：把分派处的跳过块删掉（恢复无条件 _run_single）→ 本用例
    判红（stop_reason=None、摘要报「宏执行：完成」）；复原 → 绿。

    PASS 文案：S9b 单趟全关：stop_reason=all_switches_off、zero_append=True、
    摘要含「开关全部关闭」跳过行、outcome=zero
    """
    _grid_all_off = {
        (1, 1): "SILENT_MODE", (1, 2): "false",
        (2, 1): "GEN_PERIODS", (2, 2): "5",
        (4, 1): "=== 工作表自动新增数据开关 ===",
        (5, 1): "垂直位移", (5, 2): "false",
        (6, 1): "水平位移", (6, 2): "false",
    }
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, grid=_grid_all_off, macro_ret="")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert res is not None, "S9b 单趟场景返回了 RunResult"
    assert res.stop_reason == "all_switches_off", (
        "S9b 单趟全关必须 stop_reason=all_switches_off（与逐轮对称），实际=%r"
        % (res.stop_reason,))
    assert res.zero_append is True, "S9b 零追加事实成立（zero_append=True → outcome 中性 zero）"
    assert res.outcome == "zero", "S9b outcome 应派生为中性 zero，实际=%r" % (res.outcome,)
    assert "已按「开关全部关闭」跳过宏执行" in out, (
        "S9b 摘要必须明示宏被跳过（macro_ok=False 下报「宏执行：失败」是不诚实口径）")
    assert "至少勾选一张表" in out, (
        "S9b 必须给出可执行的归因指引（与逐轮同款文案）")
    assert res.saved_ok is True, "S9b 走正常收尾：配置仍落盘（saved_ok=True）"


# ==================== S10：分派选择 ====================
def test_s10_dispatch_single_runs_requested_macro(tmp_path):
    """S10 单趟分派：跑的是**请求（并按模板探测修正后）的宏**，不碰逐轮专用宏。

    PASS 文案：S10 单趟分派跑请求宏，未调用 MF_AppendNextDateColumn
    """
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_BatchRequested",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert any("MF_BatchRequested" in c for c in hooks.macro_calls), \
        "S10 单趟分派执行的是请求宏 MF_BatchRequested"
    assert not any("MF_AppendNextDateColumn" in c for c in hooks.macro_calls), \
        "S10 单趟分派不得调用逐轮专用宏 MF_AppendNextDateColumn"


def test_s10_dispatch_rounds_runs_append_next_macro(tmp_path):
    """S10 逐轮分派：跑的是 MF_AppendNextDateColumn（逐轮续列），而非面板请求宏。

    逐轮靠宏基于各表已有最大日期自动续列，exe 不管理日期；若这里误用面板请求宏
    （批量追加），K 轮会把同一批日期重复追加 K 次。

    PASS 文案：S10 逐轮分派跑 MF_AppendNextDateColumn，未调用请求宏
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_BatchRequested",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert any("MF_AppendNextDateColumn" in c for c in hooks.macro_calls), \
        "S10 逐轮分派执行逐轮专用宏 MF_AppendNextDateColumn"
    assert not any("MF_BatchRequested" in c for c in hooks.macro_calls), \
        "S10 逐轮分派不得回落到面板请求宏（会把同一批日期重复追加 K 次）"


# ==================== S12 外部改动校验（+ S2 基线的唯一消费点）====================
def test_s12_external_change_aborts_before_save(tmp_path):
    """S12：运行期间汇总表被外部改动 -> **在保存之前**中止，绝不覆写。

    这是 S2（磁盘基线快照）唯一的下游：基线若在宏之后才采集（或压根不采集），
    本守卫就永远不会被触发，于是「用户手动存的改动」或「别人的保存」会被静默
    覆盖/丢弃——两者都是不可逆的。

    PASS 文案：S12 抛错中止 + 报错含「被外部修改」+ 未保存 + 未关闭

    ⚠ 本条路径的载荷边界（2026-10-09 D3 收口后）：中止前**无任何产出**时异常不带载荷
      （见下方断言与 test_early_failure_carries_no_payload）；中止前**已有 PDF 落盘**时
      带载荷（test_s12_abort_after_pdfs_carries_payload）。收口前此处实测
      ``getattr(err, "run_result")`` 恒为 None，是「东西在盘上、界面说没有」的另一半入口。
    """
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)

    def _external_edit():
        with open(tpl, "ab") as _f:
            _f.write(b"external edit during run")

    hooks.mutate_at_macro = _external_edit
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError) is True, "S12 运行期间被外部改动 -> 抛错中止"
    assert "被外部修改" in str(err), "S12 中止原因明确（不静默覆盖、也不静默丢弃）"
    assert hooks.wb.saves == 0, "S12 中止发生在保存之前（外部改动未被覆写）"
    assert hooks.wb.closes == [], "S12 未保存的工作簿不得关闭（交回用户手动处理）"

    # 【2026-10-09 · D3 收口】本用例原先实测到的缺口已修：中止前**没有任何产出**时
    # （本用例 export_pdf=False），异常依旧不带载荷——见 test_early_failure_carries_no_payload
    # 钉住的 gating；而「已有 PDF 落盘后才中止」的那条路径现在带载荷，见
    # test_s12_abort_after_pdfs_carries_payload。
    assert getattr(err, "run_result", None) is None, (
        "S12 中止且无任何产出时不带载荷（引擎不应把输入模板登记成产物）")


def test_s12_abort_after_pdfs_carries_payload(tmp_path):
    """D3 收口：S12 中止若发生在逐轮 PDF 已落盘**之后**，异常必须带 run_result 载荷。

    事故形态（2026-10-06 审查#3 的**未收尾半边**）：run_core 收尾「统一出口」的注释
    声称「把 run_result 挂到**每一个**离开本函数的异常上」，但判据是
    ``if result is not None``，而 ``result`` 局部要到 S16（_finalize_session）才赋值
    —— S12 中止（在 S16 **之前**抛）一律不带载荷。危害不是"少个字段"：逐轮 PDF 在
    **跑数途中就已落盘**（``ctx.result.pdf_files`` 逐轮 append），而引擎侧只认异常上的
    ``run_result``，读不到就把盘上确有 N 份 PDF 报成"没有"——「东西在盘上、界面说没有」。

    判据（gating）：只认 **pdf_files 非空**这一"已有产物落盘"的直接证据，不是无条件挂
    ctx.result——早失败挂上去会让引擎把**输入模板**也登记成产物（引擎候选清单恒定含
    模板路径），那是纯噪音。两条路径各有钉子：本用例（有 PDF → 带载荷）、
    test_early_failure_carries_no_payload（无产出 → 不带）。

    PASS 文案：S12 中止于 PDF 落盘后：异常带载荷，pdf_files 全数真实存在
    """
    tpl, daily, _cfg, hooks = _rich_setup(
        tmp_path, macro_ret_seq=["2026-01-01", "2026-01-02", "2026-01-03"])

    def _external_edit():
        with open(tpl, "ab") as _f:
            _f.write(b"external edit during run")

    hooks.mutate_at_macro = _external_edit
    err, hooks, _out, payload = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=3, pdf_mode="com", hooks=hooks)
    assert isinstance(err, RuntimeError) is True, "S12 运行期间被外部改动 -> 抛错中止"
    assert "被外部修改" in str(err), "S12 中止原因明确"
    assert hooks.wb.saves == 0, "S12 中止仍发生在保存之前（外部改动未被覆写）"
    assert payload is not None, (
        "S12 中止前已有 PDF 落盘，异常必须带 run_result 载荷（D3 缺口已收口）")
    assert payload.pdf_files, "载荷带已落盘 PDF 清单（引擎据此登记 producedFiles）"
    assert all(os.path.isfile(p) for p in payload.pdf_files), (
        "载荷登记的 PDF 必须真实存在（与引擎侧『登记即存在』同口径）")
    assert payload.rounds_done == 3, "载荷如实记录 3 轮已跑完（界面能说清『跑到第几轮』）"
    assert payload.rounds_requested == 3, "载荷带请求轮数"
    assert payload.summary_lines(), (
        "载荷摘要可供引擎直接展示（失败也要说清跑到第几轮，而非只有一句执行失败）")


def test_early_failure_carries_no_payload(tmp_path, monkeypatch):
    """D3 收口的另一半（gating 钉住）：早失败仍**不带**载荷。

    S1 占用这类"连文件都没打开"的失败，挂载荷上去会让引擎把**输入模板**也登记成
    "产物"（引擎候选清单恒定含模板路径 + isfile 过滤恒过）——用户啥也没干就凭空多出
    一份可下载文件，比"没有"更坏。本用例把这条边界钉死，防收口时被顺手放宽。

    PASS 文案：S1 占用（无产出）：抛错但不带 run_result 载荷
    """
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    monkeypatch.setattr(_rsn, "_file_is_locked", lambda p: True)
    err, hooks, _out, payload = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError) is True, "S1 占用时抛 RuntimeError"
    assert "被其它进程占用" in str(err), "S1 占用报错给出可执行归因"
    assert payload is None, (
        "无任何产出时的早失败不带载荷（不得把输入模板登记成产物）")


# ==================== S13 / S14 / S15：备份 → 保存 → 关闭 的因果 ====================
def test_s13_s14_s15_backup_save_close_causality(tmp_path, monkeypatch):
    """S13+S14+S15：写前备份 → 汇总表先存 → 日报表后存 → 只关已保存的（且不再二次写盘）。

    三条因果各自对应一种真实事故：
      · 先备份：日报表曾「刷新外部链接 → 直接 Save」且无回滚点，写坏无从回退；
      · 汇总先存：日报表引用汇总表，反序会让日报表刷新到旧数据；
      · SaveChanges=False：Close 再写一次盘 = 把刚校验过的落盘状态又改写一遍。

    PASS 文案：S13 备份先于保存 / S14 汇总先于日报 / S15 两者均以 SaveChanges=False 关闭
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    # 【§103 行数债轮 · 2026-10-24】S13–S15 已随会话生命周期搬到 core/run_session.py
    #   ⇒ 写前备份的**调用点**在 `_finalize_session`（run_session 命名空间）
    #   ⇒ 打桩必须打在 run_session（打在 run_core 上是**空转**：射针不响）。
    monkeypatch.setattr(
        _rsn, "_backup_template_before_write",
        lambda p: (hooks.seq.append("backup:" + os.path.basename(p)), None)[1])
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "backup:汇总表.xlsm" in hooks.seq, "S13 保存汇总表前先做写前备份"
    assert hooks.seq.index("backup:汇总表.xlsm") < hooks.seq.index("wb.Save"), \
        "S13 备份严格先于保存（无回滚点不得写盘）"
    assert hooks.seq.index("wb.Save") < hooks.seq.index("dwb.Save"), \
        "S14 汇总表先保存、日报表后保存（日报表依赖已落盘的链接源）"
    assert "backup:日报表.xlsm" in hooks.seq, "S14 日报表保存前同样有写前备份"
    assert hooks.wb.saves == 1 and hooks.dwb.saves == 1, "S13/S14 两份工作簿各保存一次"
    assert hooks.wb.closes == [False], "S15 已保存的汇总表被关闭且 SaveChanges=False（不再二次写盘）"
    assert hooks.dwb.closes == [False], "S15 已保存的日报表被关闭且 SaveChanges=False"


# ==================== S16：结果字段与摘要 ====================
def test_s16_result_fields_and_summary(tmp_path):
    """S16：逐轮成功后 RunResult 各字段与摘要口径（界面与引擎都按这些字段通信）。

    2026-09-17 实测事故：pdf_exported=3、磁盘上确实有 3 份 PDF，但界面产物列表
    一份都没有——字段不进结果对象，等于用户拿不到自己刚生成的东西。

    PASS 文案：S16 逐轮 3 轮：mode/done/requested/dates/saved/saved_ok/pdf 与摘要齐备
    """
    tpl, daily, _cfg, hooks = _rich_setup(
        tmp_path, macro_ret_seq=["2026-01-01", "2026-01-02", "2026-01-03"])
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=3, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert res.mode == "rounds", "S16 结果 mode 为 rounds"
    assert res.rounds_requested == 3, "S16 结果 rounds_requested 为 3"
    assert res.rounds_done == 3, "S16 结果 rounds_done 为 3（3 轮完整走完）"
    assert res.appended_dates == ["2026-01-01", "2026-01-02", "2026-01-03"], \
        "S16 逐轮各轮宏返回的日期依次进 appended_dates"
    assert res.rounds_saved == 3, "S16 收尾保存成功后落盘进度与完成轮数对齐"
    assert res.saved_ok is True, "S16 汇总表保存成功 -> saved_ok 为真"
    assert res.pdf_exported == 3, "S16 PDF 成功导出 3 份"
    assert len(res.pdf_files) == 3, "S16 3 份 PDF 的真实路径都进了 pdf_files（界面据此登记产物）"
    assert res.fatal_err is None, "S16 全部成功时 fatal_err 为空"
    assert "执行模式：逐轮追加（请求 3 轮，实际完成 3 轮）" in out, "S16 摘要含执行模式与轮数"
    assert "本次追加日期：3 期（2026-01-01 ~ 2026-01-03）" in out, "S16 摘要含本次追加区间"
    assert "逐轮落盘进度：已落盘 3 轮（与已完成轮数一致）" in out, \
        "S16 摘要的落盘进度与内存进度对齐（不得虚报丢失）"


def test_s16_saved_ok_false_when_save_fails(tmp_path):
    """S16 反向：保存失败时 saved_ok 必须为假，且摘要明示处置（绝不报纯成功）。

    saved_ok 是「界面绝不能报纯成功」的最后一道判据；它若恒真，保存失败的运行
    会以绿色「完成」收场，而改动其实还留在 WPS 内存里。

    PASS 文案：S16 保存失败 -> saved_ok 假 + 摘要明示 + 不关闭
    """
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path, save_error=PermissionError("模拟保存失败"))
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res.saved_ok is False, "S16 保存失败时 saved_ok 为假（界面不得报纯成功）"
    assert "保存失败（文件已保留在 WPS 中，请手动保存）" in out, "S16 保存失败的处置写进摘要"
    assert hooks.wb.closes == [], "S15 保存失败的工作簿不得关闭（保留在 WPS 交用户处理）"


# ==================== S17：fatal 上报（异常挂载 run_result）====================
def test_s17_fatal_raises_with_run_result_payload(tmp_path):
    """S17：宏致命错误必须在**已落盘之后**上报，且异常上挂的 run_result 带全部事实。

    2026-10-06 实测事故：逐轮 K=5 第 3 轮宏失败，前 2 轮 PDF 已真实落盘，但引擎只从
    异常里取 payload、取不到 -> producedFiles 为空 -> 「东西在盘上、界面说没有」。

    注意（见 S12 用例的缺口说明）：挂载判据是 ``result is not None``，故本锚点
    只能建在 S16 之后的那条路径上——先成后败正是这条路径。

    PASS 文案：S17 先成后败：异常带 run_result，含已完成轮数/落盘/结束原因
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_error_after=1)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=5, pdf_mode="com", hooks=hooks)
    assert isinstance(err, RuntimeError) is True, "S17 宏致命错误最终抛出 RuntimeError"
    _payload = getattr(err, "run_result", None)
    assert _payload is not None, "S17 异常上挂载 run_result（界面据此显示已产出物）"
    assert _payload.rounds_done == 1, "S17 载荷如实记录已完成 1 轮（前 1 轮数据已落盘）"
    assert _payload.saved_ok is True, "S17 载荷记录汇总表已保存（先落盘后上报）"
    assert _payload.stop_reason == "macro_failed", "S17 载荷的结束原因为 macro_failed"
    assert _payload.fatal_err is not None, "S17 载荷携带 fatal_err 原文（供界面展示）"


# ==================== 跨切面：编排顺序 / COM 包装 / 退出铁律 ====================
# 这三条此前只有**结构断言**（在 tests/test_gui_logic.py 里按源码字面锚定），
# 没有行为守卫。按 ADR-6「断言行为、不断言实现」补运行时事实断言，为后续
# 「彻底改名 wb -> ctx.wb（去掉 shim）」铺路：改名后结构断言必然假红，
# 行为守卫不会。
def _assert_runs_before_save(seq, label):
    """断言：所有宏调用都早于首次汇总表保存。"""
    assert "app.Run" in seq, "%s 场景宏确实被调用（否则本用例的观察点不存在）" % label
    assert "wb.Save" in seq, "%s 场景汇总表确实被保存（观察点存在）" % label
    _runs = [i for i, e in enumerate(seq) if e == "app.Run"]
    _first_save = seq.index("wb.Save")
    assert max(_runs) < _first_save, (
        "%s 场景：所有宏调用必须早于首次保存（保存早于跑数 -> 落盘的是跑数前的旧内容，"
        "宏明明成功、用户打开表却发现数据没进去）；最后一次宏调用在 %d、首次保存在 %d，"
        "完整序列=%r" % (label, max(_runs), _first_save, seq))


def test_dispatch_runs_before_first_save(tmp_path):
    """跨切面：跑数（宏）必须全部发生在**首次保存之前**。

    保存是「把内存里的追加结果落盘」这一步。顺序反了，落的盘是跑数前的旧内容：
    宏照常报成功、日志照常打印「已保存」，用户打开表却发现数据没进去 —— 无异常、
    无告警，是最难被发现的一类失效。

    单趟与逐轮两种模式都要守：两者的保存块是同一段，但跑数分支不同
    （`_run_single` / `_run_rounds`），只测一种会漏掉另一条的调用点。

    PASS 文案：单趟/逐轮两种模式下，所有宏调用均早于首次汇总表保存
    """
    # ---- 单趟 ----
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.seq, "前置：fake 链路必须留下事件序列（否则顺序判据失去观察点）"
    _assert_runs_before_save(hooks.seq, "单趟")

    # ---- 逐轮（K=3，走 _run_rounds 分支）----
    tpl2, daily2, _cfg2, hooks2 = _rich_setup(tmp_path)
    err2, hooks2, _out2 = _run_quiet(
        template_path=tpl2, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily2, export_pdf=True, rounds=3, pdf_mode="com", hooks=hooks2)
    _no_exception(err2)
    _assert_runs_before_save(hooks2.seq, "逐轮")


def test_save_is_wrapped_by_safe_com_op(tmp_path):
    """跨切面：汇总表/日报表的保存必须经 `_safe_com_op` 包装（遇「忙/被拒」重试而非直接失败）。

    【本条补的是真实缺口，不是冗余】PDF 导出后 WPS 常残留模态框，Save()/Close()
    会被 RPC_E_CALL_REJECTED 拒绝，`_safe_com_op` 就是为这个场景存在的。但此前
    全库只有 `tests/test_safe_com_op_dismiss.py` 测它**自身的**单元语义
    （清弹窗 / 重试 / 忙白名单），**没有任何用例断言 run_core 的 Save 真的走了
    这个包装**。包装被悄悄摘掉（改回裸 `wb.Save()`）时，既有守卫只有按源码字面
    锚定的结构断言会红 —— 而那类断言盯的是实现不是行为。

    判别方式：让首次 Save 抛一个被白名单认定为「忙」的 COM 异常。
      · 经包装 -> 重试后成功（saves == 1、且留下重试痕迹）；
      · 裸调用 -> 异常直达 run_core 的 except，记作「保存失败」且**不关闭**。

    PASS 文案：保存经 _safe_com_op 包装：首次被拒后重试成功，两份各保存 1 次
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    hooks.wb.busy_first_save = True
    hooks.dwb.busy_first_save = True
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "COM 重试" in out, (
        "汇总表保存遇到「忙/被拒」时走了重试路径（这是 _safe_com_op 在调用链上的"
        "直接证据）；实际输出无重试留痕，说明保存是裸调用")
    assert hooks.wb.saves == 1, (
        "汇总表首次被拒后重试成功、最终保存 1 次；实际 saves=%d"
        "（若为 0 -> 保存是裸调用，被拒即判定失败）" % hooks.wb.saves)
    assert hooks.dwb.saves == 1, (
        "日报表同样经包装：首次被拒后重试成功、最终保存 1 次；实际 saves=%d"
        % hooks.dwb.saves)
    assert res is not None and res.saved_ok is True, \
        "经包装重试后 saved_ok 为真（未被首次拒绝误判为保存失败）"
    assert "汇总表已保存。" in out, "成功路径日志照常打印「汇总表已保存。」"


def test_quit_only_when_no_workbook_remains(tmp_path):
    """跨切面：仅当 WPS 实例中已无残留工作簿时才 `app.Quit()`。

    win32com 的 `Dispatch` 会**复用用户已运行的 WPS 实例**。无条件 Quit 会连带
    关闭用户自己打开的其它文档（未保存即丢失）—— 这是本项目明写的数据安全约定
    （审查第3轮）。反向也危险：永不 Quit 会留下一堆孤立 WPS 进程。故**两侧都要守**。

    另有一条隐含约定一并守住：无法判定残留数量时（`Workbooks.Count` 读不到）
    默认按「还有残留」处理 -> 不退出（宁可留进程，不误杀用户文档）。

    PASS 文案：仍有残留 -> 保留应用不 Quit 且告警；已无残留 -> 才 Quit
    """
    # ---- A：实例中仍有 2 个工作簿（含用户自行打开的）----
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    hooks.app.Workbooks.Count = 2
    err, hooks, out, _res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.app.Quit.called is False, (
        "实例中仍有 %d 个未关闭工作簿时绝不 app.Quit()（会连带关闭用户自己打开的文档"
        "且未保存即丢失）" % 2)
    assert "已保留应用不退出" in out, "不退出必须告知用户（否则 WPS 残留进程无法解释）"

    # ---- B：实例中已无工作簿 ----
    tpl2, daily2, _cfg2, hooks2 = _rich_setup(tmp_path)
    hooks2.app.Workbooks.Count = 0
    err2, hooks2, out2, _res2 = _run_quiet_res(
        template_path=tpl2, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily2, export_pdf=False, rounds=1, hooks=hooks2)
    _no_exception(err2)
    assert hooks2.app.Quit.called is True, \
        "实例中已无残留工作簿时才 app.Quit()（否则会留下孤立 WPS 进程）"
    assert "已保留应用不退出" not in out2, "无残留时不该再打印「保留应用不退出」"


# ==================== T1：宏期计算模式治理（2026-10-18）====================
# 性能背景（P7 取证轮实测）：宏的 4 个列追加步骤占单次运行 126~251s，成本三要素之一
# 是 auto-calc 全程开启——平移/占位/预填每写一格（数千格），WPS 同步重算其依赖的
# 分析列（微基准：逐格写 auto 开 32ms vs auto 关 5.1ms/格）。T1 把宏期切 MANUAL，
# 增量重算推迟到宏结束后一次全簿重算；因 MANUAL 期间写入的值不进公式缓存，
# 退出时必须显式重算，否则保存落盘陈旧缓存（静默错数据）。


def _shift_grid():
    """一张**能真正触发预平移**的数据表网格：行1 有「本次↔上次」表头对。

    为什么必须有它（Cody 2026-10-18 审查）：原先的夹具只有 `_WeatherConfig`（下划线
    前缀 ⇒ 被预平移跳过），于是 `n_sheets == 0` ⇒ 预平移返回 False ⇒ **从不进 MANUAL**，
    两个 T1 用例红；而更严重的是：**没有任何用例覆盖过预平移的写入路径**。
    修法必须是「给夹具补一张真实形态的数据表」，而不是放宽断言。
    """
    g = {}
    for i, h in enumerate(["点号", "本次高程", "上次高程", "本次时间", "上次时间"], start=1):
        g[(1, i)] = h
    for r in range(2, 6):
        g[(r, 1)] = "P%d" % r
        g[(r, 2)] = 10.0 + r        # 本次
        g[(r, 3)] = 1.0 + r         # 上次（陈旧基线）
        g[(r, 4)] = "2026-10-01"
        g[(r, 5)] = "2026-09-01"
    return g


def _t1_sheets():
    return [FakeSheet("_WeatherConfig", _cfg_grid()),
            FakeSheet("地表垂直位移", _shift_grid())]


def test_t1_calc_manual_during_macro_then_restored_with_recalc(tmp_path):
    """T1 单趟：宏时刻 Calculation=MANUAL；结束后恢复 AUTO 且宏后、Save 前有显式重算。

    三条判据各自钉一种失效：
      ① 宏时刻不是 MANUAL ⇒ 优化根本没生效（enter 丢了）；
      ② 结束未恢复**进入前的模式**（本用例设为 AUTO）⇒ 用户 WPS 会话停留在手动模式；
      ③ Run 与 Save 之间没有 app.Calculate ⇒ MANUAL 期间写的值没进缓存就落盘
         （本项目最忌的静默错数据：分析列显示旧值而无任何报错）。

    判别力自检（已实测）：临时注释 _enter_macro_calc_mode 调用 → ①判红；
    临时注释 _exit_macro_calc_mode 调用 → ②③判红；复原复绿。

    PASS 文案：T1 宏时刻 MANUAL / 结束 AUTO / 重算位于宏与保存之间
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, extra_sheets=_t1_sheets())
    hooks.app.Calculation = _rc.XL_CALC_AUTOMATIC   # 用户原本自动计算（恢复目标）
    hooks.probe_at_macro = lambda: hooks.app.Calculation
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "宏前预平移" in _out, \
        "T1 单趟宏前必须执行预平移（它是 MANUAL 的前提；无此行说明接线丢了）"
    assert hooks.macro_snapshots and hooks.macro_snapshots[0] == _rc.XL_CALC_MANUAL, \
        "T1 宏执行时刻 Calculation 必须为 MANUAL（-4135；否则增量重算照旧，优化未生效）"
    assert hooks.app.Calculation == _rc.XL_CALC_AUTOMATIC, \
        "T1 宏结束后必须恢复自动计算（-4105；否则用户会话停留在手动模式）"
    i_run = hooks.seq.index("app.Run")
    i_save = hooks.seq.index("wb.Save")
    calcs_after = [i for i, s in enumerate(hooks.seq) if s == "app.Calculate" and i > i_run]
    assert calcs_after, \
        "T1 宏结束后必须显式重算（MANUAL 期间写入的值不进公式缓存，不重算就保存=陈旧缓存落盘）"
    assert calcs_after[-1] < i_save, \
        "T1 显式重算必须早于保存（保存的是缓存值；重算在保存之后毫无意义）"


def test_t1_calc_restored_even_when_macro_fails(tmp_path):
    """T1 宏失败路径：finally 照样恢复 AUTO + 重算（fatal 上报在保存之后，不跳过退出）。

    宏失败时 run_core 的既定语义是「先落盘已写数据、再统一上报」——退出逻辑若只在
    成功路径上跑，失败路径就会带着 MANUAL 进保存，落盘陈旧缓存。

    判别力自检（已实测）：把 _exit_macro_calc_mode 调用换成 pass（保留 finally 结构）
    → 本用例判红（Calculation 停在 -4135 且宏后无 app.Calculate）；复原复绿。

    PASS 文案：T1 宏失败仍恢复 AUTO 且重算先于保存
    """
    tpl, daily, _cfg, hooks = _rich_setup(
        tmp_path, extra_sheets=_t1_sheets(),   # 有平移对 ⇒ 才会真的进 MANUAL
        macro_error=RuntimeError("模拟宏执行期失败"))
    hooks.app.Calculation = _rc.XL_CALC_AUTOMATIC
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError) and "无法执行宏" in str(err), \
        "宏失败按既定语义走 fatal 上报（先落盘后上报）——本用例要验的是上报之前退出已执行"
    assert hooks.app.Calculation == _rc.XL_CALC_AUTOMATIC, \
        "T1 宏失败也必须恢复自动计算（finally 语义；否则带 MANUAL 保存=陈旧缓存）"
    i_run = hooks.seq.index("app.Run")
    i_save = hooks.seq.index("wb.Save")
    assert any(i > i_run and i < i_save for i, s in enumerate(hooks.seq) if s == "app.Calculate"), \
        "T1 宏失败路径同样要显式重算后再保存（已写入内存的值必须进缓存）"


def test_t1_rounds_mode_keeps_auto_calc(tmp_path):
    """T1 逐轮：**不启**计算模式治理（曾接入后撤回，2026-10-18 E2E 实证）。

    撤回理由：逐轮宏（MF_AppendNextDateColumn）不走「本次→上次」平移，但其末尾的
    MF_FixRateFormula 会改「上次高程」列指向——MANUAL 下这次改变不触发重算，
    下一轮预填读到旧基线，与改前行为不同且现有 E2E 判据抓不到（双限差 E2E 的 A
    案例就是这么抓到单趟的：step=+0.6mm）。逐轮保持自动计算 ⇒ 行为与改前逐字一致。

    判别力自检（已实测）：把 _round_append 重新接上 _enter_macro_calc_mode
    → 本用例判红（逐轮出现 MANUAL / 宏后无重算的时序被破坏）；复原复绿。

    PASS 文案：T1 逐轮不设 MANUAL、轮间无多余重算、末态非手动
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_ret_seq=["2021-12-19", "2021-12-20"])
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2, hooks=hooks)
    _no_exception(err)
    run_idx = [i for i, s in enumerate(hooks.seq) if s == "app.Run"]
    assert len(run_idx) >= 2, "逐轮模式跑了至少 2 轮宏（前置事实）"
    assert hooks.app.Calculation != _rc.XL_CALC_MANUAL, \
        "T1 逐轮模式不得设置 MANUAL（FixRate 改上次列指向在 MANUAL 下不重算，会改数据）"
    for k, ri in enumerate(run_idx):
        nxt = run_idx[k + 1] if k + 1 < len(run_idx) else hooks.seq.index("wb.Save")
        assert not any(ri < i < nxt for i, s in enumerate(hooks.seq) if s == "app.Calculate"), \
            "T1 逐轮模式宏后不应插入显式重算（未设 MANUAL 就没有需要清的空窗期）"


def test_t1_prefill_failure_skips_manual(tmp_path, monkeypatch):
    """T1 预平移失败 ⇒ **不得**设 MANUAL（回退 auto-calc，正确性优先）。

    预平移是 MANUAL 的前提：它失败意味着宏内的平移改写可能让 LET 缓存变陈旧，
    此时再设 MANUAL 就是已知会错数据还要跑。判据钉住这个耦合关系。

    判别力自检（已实测）：把 _run_single 里的 `if _t1_safe:` 守卫删掉（失败也设
    MANUAL）→ 本用例判红（宏时刻 Calculation 变成 -4135）；复原复绿。

    PASS 文案：T1 预平移失败时维持自动计算、宏照常执行
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    hooks.probe_at_macro = lambda: hooks.app.Calculation

    def _fake_prefill_fail(ctx):
        print("! 宏前预平移失败：模拟失败（测试注入）")
        return False

    # ⚠ 打桩点（§101 后）：`_prefill_na_before_macro` 的**调用点**在 `_run_single` 内，
    #   而 `_run_single` 现在住在 **run_single** ⇒ 名字在 run_single 的命名空间里解析
    #   ⇒ 打桩必须打在 `_rs`（打在 `_rc` / `_shift` 上是**空转**：射针不响 ⇒
    #   用例"看着绿、实际没被打桩"）。三处都打 ⇒ 将来改写调用方式也不失效。
    monkeypatch.setattr(_rs, "_prefill_na_before_macro", _fake_prefill_fail)
    monkeypatch.setattr(_rc, "_prefill_na_before_macro", _fake_prefill_fail)
    monkeypatch.setattr(_shift, "_prefill_na_before_macro", _fake_prefill_fail)
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "宏前预平移失败" in out, "预平移失败必须响亮留痕（否则无人知道为何没加速）"
    assert hooks.macro_snapshots and hooks.macro_snapshots[0] != _rc.XL_CALC_MANUAL, \
        "T1 预平移失败不得设置 MANUAL（回退自动计算保正确，速度损失可接受）"
    assert "app.Run" in hooks.seq, "预平移失败不阻断宏执行（只是不做计算模式优化）"


def test_t1_prefill_shift_sheet_pairs_and_merges():
    """T1 预平移的配对与写入口语义（列感知替身，不碰真 WPS）。

    钉五条与宏 _mfShiftCurrentToPrevious 逐字同源的语义：
      ① 表头去前缀配对：本次X ↔ 上次X（剩余文本相等才配对）；
      ② 合并规则：**只写「本次」非空的行**；本次为 null ⇒ 目标格**完全不碰**
         （宏原文：目标格可能带公式，写回缓存值会毁掉公式）。
         ⚠ 2026-10-20 语义订正：旧用例断言"null 行写回旧「上次」值"，那正是
         f98d3a3 修掉的**不同源缺陷**——按值看结果相同，但目标格里的公式会被
         替换成静态值；这里改为"单元格写入集合里根本没有该行"。
      ③ 写入口是 N×1 **二维**数组（一维会被 WPS 静默填成同值——FixRate 注释里的坑）：
         头部连续非空段一次数组写，段后的非空行逐格写；
      ④ 方向不能反：读「本次」列、写「上次」列（替身按列号返回不同数据，
         前缀对调会读出旧值写进新列，本用例当即判红）；
      ⑤ 源空行（第 4 行）既不在数组写里、也不在逐格写里。
    """
    from unittest.mock import MagicMock

    NB_COL, NA_COL = 5, 6                      # 本次高程 / 上次高程（表头第 5/6 列）
    nb_block = [[10.0], [11.0], [None], [13.0], [14.0]]      # 本次高程（第4行为空）
    na_block = [[1.0], [2.0], [3.0], [4.0], [5.0]]           # 上次高程（陈旧）
    array_writes, cell_writes = [], {}

    class _Rng:
        """Range 替身：读走预置序列，整段写捕获到 array_writes。"""

        def __init__(self, val=None):
            self._val = val

        @property
        def Value2(self):
            return self._val

        @Value2.setter
        def Value2(self, v):
            array_writes.append(v)
            self._val = v

    class _Cell:
        """Cells 替身：带 (行,列)；逐格写（`.Value2 = v`）捕获到 cell_writes。"""

        def __init__(self, r, c):
            self._rc = (r, c)

        def __setattr__(self, name, value):
            if name == "Value2":
                if hasattr(self, "_rc"):
                    cell_writes.setdefault(self._rc, []).append(value)
                return
            object.__setattr__(self, name, value)

    def _make_ws():
        ws = MagicMock()
        ws.Name = "地表垂直位移"
        ur = ws.UsedRange
        ur.Column, ur.Rows.Count, ur.Row, ur.Columns.Count = 1, 6, 1, NA_COL

        def _cells(r, c):                      # Cells 替身：带上 (行,列) 供 Range 判读
            return _Cell(r, c)

        def _range(a, b):
            r1, c1 = a._rc
            _r2, c2 = b._rc
            if r1 == 1:                        # 表头行整行读
                return _Rng([["点号", "初始值", "d1", "d2", "本次高程", "上次高程"]])
            if c2 == NB_COL:                   # 读「本次高程」块
                return _Rng(nb_block)
            if c2 == NA_COL:                   # 读「上次高程」块
                return _Rng(na_block)
            return _Rng()                      # 写入口（捕获）

        ws.Cells.side_effect = _cells
        ws.Range.side_effect = _range
        return ws

    ws = _make_ws()
    ok = _rc._prefill_shift_sheet(ws)
    assert ok is True, "存在本次/上次配对且发生了写入时应返回 True"
    assert array_writes == [[[10.0], [11.0]]], \
        "头部连续非空段的写入口必须是二维数组且只含非空源行（got %r）" % (
            array_writes,)
    assert cell_writes == {(5, NA_COL): [13.0], (6, NA_COL): [14.0]}, \
        "段后非空源行必须逐格写回「上次」列（got %r）" % (cell_writes,)
    assert (4, NA_COL) not in cell_writes, \
        "源空行（第4行）绝不写目标格：写回旧「上次」缓存值会把该格公式换成静态值"
    # 写目标列必须是「上次高程」列（列感知判据：前缀对调会写错列）
    write_calls = [c for c in ws.Range.call_args_list]
    assert write_calls, "应有 Range 调用"
    last_write_col = write_calls[-1].args[1]._rc[1]
    assert last_write_col == NA_COL, \
        "必须写回「上次高程」列（col=%d；前缀对调/方向写反会写进 col=%d）" % (
            NA_COL, last_write_col)

    # 无配对表（表头全是普通列）→ 不写、返回 False
    ws2 = MagicMock()
    ws2.Name = "地表垂直位移"
    ur2 = ws2.UsedRange
    ur2.Column, ur2.Rows.Count, ur2.Row, ur2.Columns.Count = 1, 6, 1, 4

    def _cells2(r, c):
        m = MagicMock()
        m._rc = (r, c)
        return m

    def _range2(a, b):
        return _Rng([["点号", "初始值", "d1", "d2"]] if a._rc[0] == 1 else None)

    ws2.Cells.side_effect = _cells2
    ws2.Range.side_effect = _range2
    assert _rc._prefill_shift_sheet(ws2) is False, "无本次/上次配对的表不得写入"


def test_t1_cancel_path_never_enters_manual(tmp_path):
    """T1 取消路径：宏被跳过 ⇒ 从未设过 MANUAL（无需恢复，也不得残留手动模式）。

    取消路径在 enter 之前就返回；若把 enter 提到取消检查之前，取消后会话会停在
    MANUAL——用户此后的手动操作全部不重算，且没有任何提示。

    PASS 文案：T1 取消路径零宏调用、计算模式未被改为 MANUAL
    """
    import threading as _threading
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    cancel = _threading.Event()
    cancel.set()
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1,
        cancel_event=cancel, hooks=hooks)
    assert "跳过宏执行" in out, "取消路径按既定语义跳过宏（前置事实）"
    assert hooks.app.Calculation != _rc.XL_CALC_MANUAL, \
        "T1 取消路径不得设置 MANUAL（跳过宏就没有需要推迟的重算；残留手动模式会误导用户后续操作）"


# ---------------------------------------------------------------------------
# T1 加固（2026-10-18 审查修复）：预平移必须与宏**同源闸门**，且 fail-closed。
#
# 背景（Cody 审查 Critical）：宏的判据是四重的（MF_IsEnabled / BATCH_* /
# MF_IsSheetEnabled / 结构检测），而原实现只看表名 ⇒ 宏跳过某表、Python 却平移了它，
# 且 okCount=0 时补丁的 MF_FixRateFormula 不执行 ⇒「上次」列**永久**停在错值
# （本次变化量恒 0）而**无任何报错**。
# ---------------------------------------------------------------------------

def _gate_rows(**kw):
    """构造配置表闸门行（col A 键 / col B 值），供 `_macro_gate_allows_shift` 直调。"""
    keys = kw.pop("_keys", None) or list(_rc._GATE_KEYS)
    rows = [[k, kw.get(k, "true")] for k in keys]
    return rows


class _RngVal:
    def __init__(self, v):
        self.Value2 = v


class _CellRef:
    __slots__ = ("_r", "_c")

    def __init__(self, r, c):
        self._r, self._c = r, c


class _GateCfg:
    """只实现 `_macro_gate_allows_shift` 用到的 COM 面：末行 + 两列批量读。"""

    def __init__(self, rows, *, fail=False):
        self._rows = rows
        self._fail = fail

    def Cells(self, r, c):  # noqa: N802 - 模仿 COM
        return _CellRef(r, c)

    def Range(self, c1, c2):  # noqa: N802 - 模仿 COM
        if self._fail:
            raise RuntimeError("模拟配置表读取失败")
        col = c1._c
        # 形态必须与 WPS/COM 的 Range.Value2 一致：**元组套元组**（每行一个 1 元组）。
        # 旧夹具写成了「元组套列表套元组」⇒ `_read_col_block` 取 row[0] 得到 `(v,)`
        # 而不是 `v` ⇒ 闸门键全部匹配不上 ⇒ 恒返回"允许"（本用例此前被 skip 掩盖）。
        out = tuple((r[col - 1],) if len(r) >= col else (None,) for r in self._rows)
        return _RngVal(out)


def test_macro_gate_allows_shift_semantics(monkeypatch):
    """闸门判定必须与 JSA 的 `getVal(key,"true")` 同语义：键缺失=允许，非 true=拒绝。"""
    monkeypatch.setattr(_shift, "_last_row", lambda cfg, *a, **k: len(cfg._rows))
    ok, why = _rc._macro_gate_allows_shift(_GateCfg(_gate_rows()))
    assert ok is True, "全部 true 应允许（%s）" % why
    # 键缺失 → 宏侧 getVal 默认 true ⇒ 允许（不能因为"模板没这键"就永远不优化）
    ok, _ = _rc._macro_gate_allows_shift(_GateCfg(_gate_rows(_keys=["BATCH_WATER_LEVEL"])))
    assert ok is True, "键缺失必须按宏的默认 true 处理"
    for k in _rc._GATE_KEYS:
        ok, why = _rc._macro_gate_allows_shift(_GateCfg(_gate_rows(**{k: "false"})))
        assert ok is False, "%s=false 必须拒绝优化（否则宏跳过、Python 却平移）" % k
        assert k in why, "拒绝原因必须指名是哪个键（got %r）" % why


def test_macro_gate_read_failure_is_fail_closed(monkeypatch):
    """读不到配置表 ⇒ 不做优化。猜错的代价是写坏数据，与慢速不对等。"""
    monkeypatch.setattr(_shift, "_last_row", lambda cfg, *a, **k: len(cfg._rows))
    ok, why = _rc._macro_gate_allows_shift(_GateCfg(_gate_rows(), fail=True))
    assert ok is False and "失败" in why, "读取失败必须 fail-closed（got %r/%r）" % (ok, why)


def test_t1_prefill_skipped_when_global_gate_off(tmp_path, monkeypatch):
    """ENABLE_MONITOR_FILL=false ⇒ 不预平移、不进 MANUAL（宏会整段跳过）。"""
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    hooks.probe_at_macro = lambda: hooks.app.Calculation
    monkeypatch.setattr(_shift, "_macro_gate_allows_shift", lambda ctx: (False, "ENABLE_MONITOR_FILL 非 true"))
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.macro_snapshots and hooks.macro_snapshots[0] != _rc.XL_CALC_MANUAL, \
        "闸门关闭时宏必须仍跑在 AUTO 下（否则宏的平移会让 LET 停在旧基线）"
    assert "预平移跳过" in out, "跳过必须可见（本项目红线：跳过不许静默）"


def test_t1_restores_user_manual_calc_mode(tmp_path):
    """用户原本就是「手动计算」时，跑完必须还原成手动——不得越界改成自动。"""
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    hooks.app.Calculation = 2          # 模拟用户原本的手动模式（非本项目常量）
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.app.Calculation == 2, \
        "跑完必须还原用户原本的计算模式（got %r；硬写 AUTO 属于越界改用户设置）" % (
            hooks.app.Calculation,)


def test_t1_flag_off_makes_zero_calculate_calls(tmp_path, monkeypatch):
    """D6-6（Cody 2026-10-18）：T1 关闭时**不得出现任何** `app.Calculate`。

    为什么这不是"慢一点"的小事：`RAND()` 是 volatile，**每多一次重算就多抽一次随机数**，
    而新日期列的值是从"重算之前"的缓存预填进去的 ⇒ 数据列与分析列会差一次抽样，
    事后从产物上**无法分辨**。故"关闭优化"必须在行为上**逐字等价于改前**，
    包括重算次数为 0、且不得触碰用户的 Application 级计算模式。
    """
    monkeypatch.setattr(_rc, "T1_MACRO_MANUAL_ENABLED", False)
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path, extra_sheets=_t1_sheets())
    before = hooks.app.Calculation
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "宏前预平移" not in out, "T1 关闭时不得出现预平移"
    # 基线 = 改前就存在的那一次：`_prepare_execution` S4 在参数/开关写回后调
    # `app.Calculate()`（run_core.py:1725），目的是让宏的预填读到**新参数下的** RAND 缓存。
    # 它是**承重**的，不是 T1 引入的；T1 关闭时次数必须与基线逐字相同（不得多、不得少）。
    calcs = [i for i, x in enumerate(hooks.seq) if x == "app.Calculate"]
    assert len(calcs) == 1,         "T1 关闭时 app.Calculate 次数必须 == 改前基线 1 次（got %d；多一次=多抽一次 RAND，少一次=参数不生效）" % len(calcs)
    assert hooks.app.Calculation == before, "T1 关闭时不得改动用户的计算模式"


# ---------------------------------------------------------------------------
# 2026-10-18 P2 补测（code-reviewer V 复审提出，两条都不是假绿批的必交项）
# ---------------------------------------------------------------------------

def test_daily_link_mismatch_warns(capsys):
    """外链指向**别的文件**时必须吵：这条用户可见警告此前零覆盖。

    背景：`FakeHooks.dwb` 原先让 `LinkSources(1)` 返回 MagicMock，`_update_links_to_summary`
    把它当成「1 条指向别处的外链」→ 快照里多出一段警告。修法是让 fake 返回 `[]`
    （本场景不建模外链），但代价是**「该警告时必须警告」这一行为从此没有用例**。
    本条把它补回来，且不碰快照（纯断言）。
    """
    from types import SimpleNamespace

    from monitor_tool.core import run_core

    hooks = FakeHooks()
    tpl = os.path.join(os.sep, "proj", "汇总表.xlsm")
    hooks.dwb.LinkSources.return_value = [os.path.join(os.sep, "proj", "另一个汇总表.xlsm")]
    run_core._update_links_to_summary(SimpleNamespace(dwb=hooks.dwb, template_path=tpl))
    out = capsys.readouterr().out
    assert "条外部链接不指向本次汇总表" in out, "外链指向别处必须报条数：%r" % out
    assert "停在旧值" in out and "#REF!" in out, "必须说明影响（停在旧值 / #REF!）：%r" % out
    assert "请确认日报表链接的就是本次要处理的汇总表" in out, "必须给可照做的下一步：%r" % out


def test_daily_link_match_is_silent(capsys):
    """负向对照：外链就是本次汇总表时**不得**报警告。

    缺这一条，上面那条可以用「永远打印警告」通过——那正是把修复变成新的恒真。
    """
    from types import SimpleNamespace

    from monitor_tool.core import run_core

    hooks = FakeHooks()
    tpl = os.path.join(os.sep, "proj", "汇总表.xlsm")
    hooks.dwb.LinkSources.return_value = [tpl]
    run_core._update_links_to_summary(SimpleNamespace(dwb=hooks.dwb, template_path=tpl))
    out = capsys.readouterr().out
    assert "停在旧值" not in out, "同源外链不得报警告：%r" % out
    assert "来源与本次汇总表一致" in out, "同源应给出一致性说明：%r" % out


def test_two_range_fakes_are_equivalent():
    """两份 `Range` 假件必须同语义——「保持一致」靠人记就是第二份真源。

    `tests/_fake_book.py::FakeRange`（我 2026-10-18 补）与
    `tests/test_run_core_fake.py::_Range`（既有，被 50 个用例依赖）是两份实现。
    不合并（合并风险大于收益），但必须有一条断言把「等价」钉住：否则谁改了其中
    一份，另一份的套件会以「它自己的语义」继续通过。
    """
    from _fake_book import FakeGridSheet

    grid = {(1, 1): "A", (2, 1): "B", (1, 2): 1, (2, 2): 2}
    a, b = FakeGridSheet("s", grid), FakeSheet("s", dict(grid))

    for r1, c1, r2, c2 in ((1, 1, 2, 2), (1, 1, 1, 2), (2, 1, 2, 1), (1, 1, 1, 1)):
        va = a.Range(a.Cells(r1, c1), a.Cells(r2, c2)).Value2
        vb = b.Range(b.Cells(r1, c1), b.Cells(r2, c2)).Value2
        assert va == vb, "两份 Range 假件在 (%d,%d)-(%d,%d) 上不一致：%r vs %r" % (
            r1, c1, r2, c2, va, vb)
    # COM 语义：单格返回**标量**，多格返回 2D 元组。返回 1×1 元组会让调用方走错分支。
    single = a.Range(a.Cells(1, 1), a.Cells(1, 1)).Value2
    assert single == "A" and not isinstance(single, (tuple, list)), \
        "单格必须返回标量，实得 %r" % (single,)
    assert isinstance(a.Range(a.Cells(1, 1), a.Cells(2, 2)).Value2, tuple), "多格必须是 2D 元组"


# ---------------------------------------------------------------------------
# 规模护栏（T3-a）的**接线**守卫：判据函数单测只能证明"判得对"，
# 证不了"判完真的送到了用户眼前" —— 接线漏了，判据再对也是**静默的**。
# ---------------------------------------------------------------------------
def test_scale_budget_warning_reaches_result(tmp_path, monkeypatch):
    """规模护栏告警必须进 ``RunResult.template_warnings``（并打到日志）。

    ⚠ 这里**打桩判据函数**（``check_scale_budget``）是**故意的**：本用例要验的是
    **接线**（判完有没有送到用户眼前），不是判据本身（判据由
    ``tests/test_scale_budget.py`` 独立覆盖）。若在这里造一份"真模板"，
    反而要拆掉宏保全 / TZFIX 两道**真闸门**才能跑通 —— 那是拿被测系统当障，
    不许。
    ⚠ 顺带补上一处**长期无守卫**的缺口：P7-1② 的幻影列预检同样把告警挂在这里，
    但全仓**没有任何测试**断言过这条路径（只有判据函数的单测）。
    """
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    _fake = "规模护栏（接线自检）：伪告警"
    monkeypatch.setattr(_rsn, "check_scale_budget",
                        lambda path, rounds: [_fake])
    err, _hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None, "run_core 必须回传 RunResult（告警才有挂载点）"
    assert _fake in res.template_warnings, \
        "规模护栏告警必须进 RunResult.template_warnings：%r" % (res.template_warnings,)
    assert _fake in out, "规模护栏告警必须打到运行日志（用户看得见）"


def test_scale_budget_unreadable_template_is_reported_as_unverified(
        tmp_path, monkeypatch):
    """模板读不到 ⇒ 必须显式说"**未验证**"，不许静默（"没体检"≠"体检通过"）。"""
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    # 还原真实判据（上一个用例把它打桩了；这里要验真实路径的"未验证"分支）
    monkeypatch.undo()
    tpl, _daily, _cfg, hooks = _rich_setup(tmp_path)
    err, _hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "规模护栏未执行" in out, out
    assert "未验证" in out, out
    assert res is not None
    assert any("未验证" in w for w in res.template_warnings), res.template_warnings


# ---------------------------------------------------------------------------
# R15：跑宏前必须激活**天气表**（2026-10-23 真机根因）
# ---------------------------------------------------------------------------
def _weather_sheet_obj():
    """一张「像天气表」的工作表（表名故意**不是**标准名 ⇒ 只认内容指纹）。"""
    return FakeSheet("我的天气表", {
        (1, 1): "城市", (1, 2): "日期", (1, 3): "天气", (1, 4): "气温",
        (1, 5): "风速", (1, 6): "阵风", (1, 7): "降水量",
        (2, 1): "南京", (2, 2): 44051.0,
    })


def test_weather_sheet_activated_before_macro(tmp_path):
    """宏的天气步跑在 ``app.ActiveSheet`` 上 ⇒ 跑宏前必须把**天气表**激活。

    真机根因（2026-10-23 · 用户模板实证）：模板的 ``workbookView`` **没有**
    ``activeTab`` ⇒ WPS 打开后默认活动表 = 第 0 张（``地表垂直位移``）
    ⇒ 宏的天气步遍历了**错误的表**：逐行「日期无效或超范围」×104 行、
    「API请求总数：0 次」⇒ 报告上气温/天气/风速恒为 0。

    判据：宏执行**时刻**，天气表的激活次数必须已 ≥1
    —— 用既有 ``probe_at_macro`` 探针取「宏时刻」快照，直接证明"在宏之前"。

    判别力自检（已实测）：把 run_core 里 ``activate_weather_sheet`` 调用去掉
    → 本用例判红（宏时刻激活次数为 0）；复原 → 绿。
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path,
                                          extra_sheets=[_weather_sheet_obj()])
    weather = hooks.wb.Worksheets("我的天气表")
    hooks.probe_at_macro = lambda: weather.activations
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.macro_snapshots, "用例前提：本次运行确实执行过宏"
    assert hooks.macro_snapshots[0] >= 1, (
        "宏执行时刻天气表必须**已被激活**（宏的天气步取 app.ActiveSheet；"
        "激活缺失 ⇒ 天气写进活动表 ⇒ 报告天气恒 0）")
    assert "已激活天气表" in out, \
        "激活天气表必须**告知用户**（静默改动运行语义不可接受）：%s" % out[-800:]


def test_weather_sheet_activation_absent_is_reported_not_silent(tmp_path):
    """模板里**没有**天气表 ⇒ 如实留痕，**不激活任何表**、**不影响主流程**。"""
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "宏执行" in out or "开始执行宏" in out, \
        "没有天气表**不得**阻断主流程（宏照跑）"
    assert "已激活天气表" not in out, \
        "没有天气表时不得谎报已激活"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码；
#   pytest 形态下没有垫片则「导入即空跑、exit 0」= 看起来全绿而实际零断言运行。
# ---------------------------------------------------------------------------
# --------------------------------------------------------------------------- #
# §340 参数写回跟随每表开关：_inject_random_values 两条分支（CI 增量覆盖率抓到未覆盖）
#
# 生产在 `switches is None` / 非 None 两条路各调一次计划与写入，且**都不传开关时
# 连参数都不出现**（兼容既有 lambda 桩）。本用例用 fake ctx + monkeypatch 直接驱动，
# 钉住「两条路都真跑到」而不是靠整条 run_core 间接触达。
# --------------------------------------------------------------------------- #

def test_inject_random_values_both_switch_branches(monkeypatch, tmp_path):
    """有开关/无开关两条分支都要建计划+落笔，且开关值**原样**透传。"""
    from types import SimpleNamespace

    import monitor_tool.core.random_inject as _ri

    calls: list[tuple] = []

    def fake_plan(path, values, notes, sheet_values=None):
        calls.append(("plan", path, values, sheet_values))
        return [("S1", "A1", "x", True)]

    def fake_session(wb, path, values, notes, sheet_values=None):
        calls.append(("write", path, values, sheet_values))
        return 1, 1

    monkeypatch.setattr(_ri, "_plan_random_writes_from_disk", fake_plan)
    monkeypatch.setattr(_ri, "mismatched_cells", lambda *_a: [])
    monkeypatch.setattr(_ri, "write_in_session", fake_session)

    base = dict(template_path=str(tmp_path / "t.xlsm"), wb=object(),
                random_values={"S1": {"min": 0.0, "max": 1.0}}, random_notes=None)

    # ① 无开关 ⇒ 两个调用点都不传第 4 参数（兼容旧签名）
    _rc._inject_random_values(SimpleNamespace(**base))
    assert len(calls) == 2 and all(c[3] is None for c in calls), (
        "无开关分支必须走旧签名（实得 %r）" % (calls,))

    calls.clear()
    # ② 有开关 ⇒ 原样透传到计划与落笔两处
    switches = {"S1": False}
    _rc._inject_random_values(SimpleNamespace(**base, sheet_values=switches))
    assert len(calls) == 2, calls
    assert all(c[3] is switches for c in calls), (
        "开关未原样透传（实得 %r）" % ([c[3] for c in calls],))


def test_inject_random_values_off_sheet_empty_plan_short_circuits(monkeypatch, tmp_path):
    """全关 ⇒ 空计划直接早退：不调 mismatched_cells、不写盘、如实打印。"""
    from types import SimpleNamespace

    import monitor_tool.core.random_inject as _ri

    touched: list[str] = []
    monkeypatch.setattr(_ri, "_plan_random_writes_from_disk",
                        lambda *a, **k: touched.append("plan") or [])
    monkeypatch.setattr(_ri, "mismatched_cells", lambda *_a: touched.append("check") or [])
    monkeypatch.setattr(_ri, "write_in_session", lambda *_a, **k: touched.append("write") or (0, 0))

    ctx = SimpleNamespace(template_path=str(tmp_path / "t.xlsm"), wb=object(),
                          random_values={"S1": {"min": 0.0, "max": 1.0}},
                          random_notes=None, sheet_values={"S1": False})
    _rc._inject_random_values(ctx)
    assert touched == ["plan"], (
        "空计划后不应再做一致性校验或写盘（实得 %r）" % (touched,))


def test_value_domain_rejects_non_numeric_and_nonfinite(monkeypatch):
    """config_validate 的两种 continue 分支：非数值交给入口清洗、非有限数单独报。"""
    from monitor_tool.core.config_validate import random_params_problem

    # 非数值：本函数刻意不重复报（入口清洗负责），不能误判成"合法"
    assert random_params_problem({"S1": {"CorrectionStep": "abc"}}) == []
    # 非有限数：NaN/inf 不得让符号判据恒 False 而静默漏检
    problems = random_params_problem({"S1": {"CorrectionStep": float("nan")}})
    assert problems and "有限数" in problems[0], problems


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header", "-p", "no:cacheprovider"]))

# ==================== S0c：LIMIT_PLAN 入口校验（必须早于 start_app）====================
def test_s0c_bad_limit_plan_raises_before_start_app(tmp_path):
    """S0c：``LIMIT_PLAN`` 配错 -> 入口即拒，且**不启动 WPS**（与每表参数同规）。

    缺陷背景（§294 二轮自查发现）：初版把限差解析放在 A 层**表循环内部**，
    配错时异常在循环中途抛出，被 ``run_single``/``run_rounds`` 的兜底 ``except``
    吞掉 ⇒ 该表及其后**所有表**都不再写入 ⇒ 现象是「整体复制上一期」，
    而日志只有一行「A 层写入阶段异常」，与真实原因（配置写错一行）完全无关。

    本用例钉住三点：抛 RuntimeError（不是 ValueError）；文案含「限差计划」；
    ``start_app`` 零调用（"先启动 WPS 再报错"这一半的直接判据）。

    判别力自检：删掉 ``run_core`` 入口的 ``_la.preflight(...)`` 调用 ⇒ 配错不再被拦，
    流程会走到 ``start_app`` ⇒ ``start_app_calls == 0`` 判红；复原 ⇒ 绿。
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={"LIMIT_PLAN": "支撑轴力 = 8416, 50"},   # 把 kN 值填进 Hz 表
        sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError), \
        "S0c 限差配错必须抛 RuntimeError（与「每表参数不合法」同一出口）；实际 %r" % (err,)
    assert "限差计划" in str(err), \
        "S0c 文案要能定位到 LIMIT_PLAN；实际：%s" % (err,)
    assert hooks.start_app_calls == 0, (
        "S0c 限差配错必须在 start_app 之前拦下（否则白启动 WPS，且退化到"
        "「表循环中途抛、被兜底吞」）；实际 start_app 调用 %d 次" % hooks.start_app_calls)
    assert hooks.open_calls == [], "S0c 入口拦截时连工作簿都不应被打开"

    # 正向对照：同一夹具配一份合法 LIMIT_PLAN => 不因校验而报错（防判据恒红）
    err2, hooks2, _out2 = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={"LIMIT_PLAN": "墙身测斜 = 35, 0.5"},
        sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    assert err2 is None or "限差计划" not in str(err2), \
        "S0c 合法限差被误拦：%r" % (err2,)
    assert hooks2.start_app_calls > 0, "S0c 合法配置必须能继续走到 start_app"


def test_c2_sleep_scales_only_when_switch_is_on(monkeypatch):
    """§300 C2：开关关 ⇒ 固定等待逐字不变；开 ⇒ 0.3 系数（仍是真实等待，非零）。"""
    from monitor_tool.core import run_session as rs

    class _Hooks:
        def __init__(self):
            self.calls: list[float] = []

        def sleep(self, seconds):
            self.calls.append(seconds)

    monkeypatch.delenv("MONITOR_PERF_OPTS", raising=False)
    monkeypatch.delenv("MONITOR_PERF_ALL", raising=False)
    off = _Hooks()
    rs._c2_sleep(off, 0.4)
    assert off.calls == [0.4], "生产缺省必须逐字等价"

    monkeypatch.setenv("MONITOR_PERF_OPTS", "c2")
    on = _Hooks()
    rs._c2_sleep(on, 0.4)
    assert len(on.calls) == 1 and 0 < on.calls[0] < 0.4, "缩短但不得取消等待"
    assert abs(on.calls[0] - 0.12) < 1e-9


# ==================== §395：逐轮编排的决策分支（算子级变异逼出来的缺口）====================
# ⚠ 进入 `_run_rounds` 的门是 `per_round = export_pdf and dwb is not None and rounds >= 2`
#   （run_session.py:642）⇒ 本组用例**必须**同时给 export_pdf=True、daily_path、rounds>=2，
#   否则会落到单趟分支、观察点根本不存在（第一版就是这么写错的，跑出来 4 红 2 error）。
def test_rounds_zero_append_without_switch_block_is_date_exhausted(tmp_path):
    """配置表**没有**「工作表自动新增数据开关」区块时，零追加必须归因「日期清单耗尽」。

    缺陷背景（§395 · `run_rounds` 首跑 18 个存活体之一）：归因判据是

        if ctx.switch_entries > 0 and ctx.enabled_n == 0:   → 开关全关
        else:                                               → 日期耗尽

    此前没有任何用例走过「``switch_entries == 0``（模板根本没有开关区块）」这一形态 ——
    把 `>` 写成 `>=`、或把 `and` 写成 `or`，这类模板就会被**误判成「开关全部关闭」**，
    用户被指引去「执行开关」页找一个根本不存在的区块，而真实原因是日期清单用完了。
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, grid=_cfg_grid(with_silent=False),
                                         macro_ret="")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert res is not None and res.mode == "rounds", (
        "必须真的走逐轮分支（否则下面断言的归因来自单趟，观察点错位）")
    assert res.zero_append is True, "宏返回空 ⇒ 零追加事实成立"
    assert res.stop_reason == "date_exhausted", (
        "没有开关区块的模板零追加时，原因只能是「日期清单耗尽」；"
        "被说成 all_switches_off 会让用户去勾一个不存在的开关区块。实际=%r"
        % (res.stop_reason,))
    assert "至少勾选一张表" not in out, (
        "该形态**不得**输出「去执行开关页勾选」的指引（模板里没有那个区块）")


def test_rounds_actually_refreshes_daily_workbook(tmp_path, monkeypatch):
    """逐轮每轮都要**真的重算**日报表（联动刷新是「报告取到最新列」的前提）。

    缺陷背景（§395 存活体 cmp-006）：``_round_refresh_daily`` 的守卫写成
    ``if ctx.dwb is not None:`` —— 在逐轮分支里 dwb 恒非空（进门条件已保证），
    所以把它改成 ``is None`` 会让**整段刷新被跳过**：汇总表有了新列、日报表却没重算，
    PDF 里看到的仍是上一期数字，而且没有任何报错。

    ⚠ 观测点为什么不是 ``dwb.activations``：收尾保存块**也会**激活日报表 ⇒ 只数 Activations
    时，跳过刷新的变异体照样能凑到 1 次（第一版就是这么写的，变异体存活）。改为直接数
    ``run_rounds`` 自己那次 ``_recalc_daily`` 调用次数。
    """
    import monitor_tool.core.run_rounds as _rr

    calls = {"n": 0}
    monkeypatch.setattr(_rr, "_recalc_daily", lambda *a, **k: calls.__setitem__("n", calls["n"] + 1))

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_ret="2026-12-09")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert res is not None and res.mode == "rounds", "必须真的走逐轮分支"
    assert calls["n"] == 2, (
        "逐轮两轮应各重算日报表一次（否则 PDF 取到的是上一期数字）；实际=%d" % (calls["n"],))
    assert "日报表刷新异常" not in out, "刷新本身不该抛异常（假工作簿可正常 Activate）"


def test_rounds_weather_align_not_taken_keeps_reason_and_falls_back(tmp_path, monkeypatch):
    """天气日期对齐「未接管」时：留痕要带**真实原因**，且必须落到直写分支。

    缺陷背景（§395 存活体 bool-006 / bool-008 / bool-009）：三处都是兜底文案里的
    ``or``，写成 ``and`` 之后：① ``attempted`` 为假但 ``changed`` 为真时会误报"已对齐"
    并跳过直写；② 原因串变成 ``mode``（或空）；③ ``skipped`` 变空 ⇒ 直写失败的留痕静默消失。
    """
    import monitor_tool.core.run_rounds as _rr

    logs: list[str] = []
    monkeypatch.setattr(_rr, "_disk_log", lambda s, *a, **k: logs.append(str(s)))
    monkeypatch.setattr(_rr, "align_weather_date",
                        lambda *a, **k: {"attempted": False, "changed": True,
                                         "reason": "链认不出-R", "mode": "M"})
    monkeypatch.setattr(_rr, "set_weather_date",
                        lambda *a, **k: {"written": False, "skipped": ["S1 未找到"]})

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_ret="2026-12-09")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert res is not None and res.mode == "rounds", "必须真的走逐轮分支"
    assert "已对齐" not in out, "attempted=False 时**不得**报「已对齐」（那是假成功）"
    joined = "".join(logs)
    assert "链认不出-R" in joined, (
        "「未接管」的留痕必须带**原因**（reason），不能退化成 mode 或空串；实际=%r" % (joined,))
    assert "天气日期未写入：S1 未找到" in joined, (
        "直写失败必须逐条留痕（skipped 非空时不许静默）；实际=%r" % (joined,))


def test_rounds_weather_refresh_prints_real_sheet_name(tmp_path, monkeypatch):
    """天气刷新成功后，屏幕那句必须带**真实表名**（不是空串、也不是兜底文案）。

    缺陷背景（§395 存活体 bool-010 / bool-011）：``_wd.get("sheet") or ""`` 与
    ``_sheet or "天气表"`` 两处 ``or`` 被写成 ``and`` 后，用户看到的是「已刷新天气（天气表 …）」
    —— 若实际刷的是「天气查询」表，用户会以为刷错了表。
    """
    import monitor_tool.core.run_rounds as _rr

    monkeypatch.setattr(_rr, "_disk_log", lambda s, *a, **k: None)
    monkeypatch.setattr(_rr, "align_weather_date",
                        lambda *a, **k: {"attempted": False, "reason": "链认不出"})
    monkeypatch.setattr(_rr, "set_weather_date",
                        lambda *a, **k: {"written": True, "sheet": "天气查询"})
    # ⚠ 只让**天气刷新**那条宏成功： 也被追加宏复用，
    #   整体替成 True 会让追加宏跳过真实调用 ⇒ 本轮零追加 ⇒ 根本走不到天气刷新
    #   （第一版就是这么写错的，症状是输出里只有「执行宏…」没有轮次行）。
    _real_rmr = _rr.run_macro_robust

    def _spy_rmr(*a, **k):
        if len(a) > 3 and a[3] == _rr.WEATHER_REFRESH_MACRO:
            return True
        return _real_rmr(*a, **k)

    monkeypatch.setattr(_rr, "run_macro_robust", _spy_rmr)

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_ret="2026-12-09")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert res is not None and res.mode == "rounds", "必须真的走逐轮分支"
    assert "已刷新天气（天气查询 日期=2026-12-09）" in out, (
        "屏幕读数必须点名真实天气表；实际输出尾部=%r" % (out[-400:],))


def test_rounds_series_and_weather_row_diagnostics_are_not_silent(tmp_path, monkeypatch):
    """时程图源行同步异常、天气回写占位符与跳过项：三条留痕都必须真的出现。

    缺陷背景（§395 存活体 bool-015 / bool-016 / bool-017 / bool-018）：
    四处 ``dict.get(...) or 默认`` 被写成 ``and`` 之后 ——
    ① 源行同步 errors 变空 ⇒ 异常留痕消失；
    ② ``message or weather_failure_message(reason)`` 变成空串 ⇒ ``weather_note`` 为空
       ⇒ 摘要里「天气没取到」的归因整条消失（本仓最忌的静默）；
    ③ 回写 skipped 变空 ⇒ 逐条留痕消失。
    """
    import monitor_tool.core.run_rounds as _rr
    from monitor_tool.core.weather_sync import weather_failure_message

    logs: list[str] = []
    monkeypatch.setattr(_rr, "_disk_log", lambda s, *a, **k: logs.append(str(s)))
    monkeypatch.setattr(_rr, "apply_series_rows",
                        lambda *a, **k: {"written": 2, "errors": ["E1 行号越界"]})
    monkeypatch.setattr(_rr, "sync_weather_row",
                        lambda *a, **k: {"placeholders": True, "message": "",
                                         "reason": "日期无效或超范围", "stale": False,
                                         "skipped": ["S2 表不存在"]})

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_ret="2026-12-09")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert res is not None and res.mode == "rounds", "必须真的走逐轮分支"
    joined = "".join(logs)
    assert "时程图源行同步异常：E1 行号越界" in joined, (
        "源行同步的 errors 必须逐条留痕；实际=%r" % (joined,))
    assert "天气回写：S2 表不存在" in joined, (
        "天气回写 skipped 必须逐条留痕；实际=%r" % (joined,))
    assert res.weather_ok is False, "占位符 ⇒ weather_ok=False"
    assert res.weather_note == weather_failure_message("日期无效或超范围", stale=False), (
        "message 为空时必须回落到 weather_failure_message(reason)，不得留空；实际=%r"
        % (res.weather_note,))


def test_should_intermediate_save_boundaries():
    """中间落盘触发判据的边界与非法输入（`>=` 与 `>` 在「恰好到点」时相反）。

    缺陷背景（§395 存活体 cmp-011 / cmp-014）：``should_intermediate_save`` 是纯函数，
    但此前没取到 ``done == 0``（首轮之前）与 ``done - last == every_rounds``（恰好到点）：
    把 ``<= 0`` 写成 ``< 0``，首轮之前就会因 ``every_seconds`` 到点而空存一次；
    把 ``>=`` 写成 ``>``，「每 N 轮存一次」**永远不会**在第 N 轮存（用户以为的中途回滚点不存在）。
    """
    from monitor_tool.core.run_rounds import should_intermediate_save as f

    assert f(0, 0, 9.9, 1, 5) is False, "done 为 0（还没有完成的轮次）一律不触发，哪怕时间到点"
    assert f(2, 0, 0.0, 2, 5) is True, "完成轮数恰好等于 every_rounds 就触发（闭区间）"
    assert f(2, 0, 0.0, 3, 5) is False, "差一轮不触发"
    assert f(3, 0, 0.0, 0, 5) is False, "every_rounds<=0 ⇒ 不触发（非法配置不许写盘）"
    assert f(1, 0, -5.0, 99, 0) is True, "负 elapsed 夹到 0 ⇒ every_seconds=0 时到点"
    assert f("x", 0, 1.0, 1, 1) is False, "非法输入回落 False（宁可少存，不可算错就写盘）"


def test_rounds_weather_align_changed_path_names_sheet_and_skips_direct_write(tmp_path, monkeypatch):
    """日期对齐**接管成功**时：屏幕要说出改的是哪张表/哪一格，且**不再**直写日期格。

    缺陷背景（§395 存活体 bool-006 / bool-007）：
      · `if _al.get("attempted") and (_al.get("changed") or _al.get("already")):`
        里内层 `or` 写成 `and` ⇒ 「attempted=True 且 changed=True 但 already 缺省」时
        会被判成"没接管" ⇒ 走直写日期格 ⇒ **把公式换常量**（A-17 那条不可逆后果）；
      · `_sheet = str(_al.get("label") or "")` 的 `or` 写成 `and` ⇒ 屏幕读数丢了表名，
        用户无法判断改的是哪张表。
    """
    import monitor_tool.core.run_rounds as _rr

    written = {"called": 0}
    monkeypatch.setattr(_rr, "_disk_log", lambda s, *a, **k: None)
    monkeypatch.setattr(_rr, "align_weather_date",
                        lambda *a, **k: {"attempted": True, "changed": True,
                                         "label": "垂直位移", "before": "2026-12-08",
                                         "target": "2026-12-09"})

    def _spy_set(*a, **k):
        written["called"] += 1
        return {"written": False}

    monkeypatch.setattr(_rr, "set_weather_date", _spy_set)
    _real_rmr = _rr.run_macro_robust

    def _spy_rmr(*a, **k):
        if len(a) > 3 and a[3] == _rr.WEATHER_REFRESH_MACRO:
            return True
        return _real_rmr(*a, **k)

    monkeypatch.setattr(_rr, "run_macro_robust", _spy_rmr)

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_ret="2026-12-09")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, rounds=2, pdf_mode="com", hooks=hooks)
    _no_exception(err)
    assert res is not None and res.mode == "rounds", "必须真的走逐轮分支"
    assert "天气取数日期已对齐：2026-12-08 → 2026-12-09（改上游输入格 垂直位移" in out, (
        "接管成功必须报出「旧→新」与真实表名；实际输出尾部=%r" % (out[-400:],))
    assert "已刷新天气（垂直位移 日期=2026-12-09）" in out, (
        "刷新成功那句也必须带真实表名（`_sheet` 丢了名字时这里会变成「天气表」）；"
        "实际输出尾部=%r" % (out[-400:],))
    assert written["called"] == 0, (
        "已经对齐上游输入格时**不得**再直写日期格（会把公式换成常量，不可逆）")


def test_rounds_weather_cache_cleanup_skips_are_logged(monkeypatch):
    """天气缓存清理的跳过原因必须逐条留痕（`or` 变 `and` 会整段静默）。"""
    import monitor_tool.core.run_rounds as _rr

    logs: list[str] = []
    monkeypatch.setattr(_rr, "_disk_log", lambda s, *a, **k: logs.append(str(s)))
    monkeypatch.setattr(_rr, "align_weather_date",
                        lambda *a, **k: {"attempted": True, "changed": True,
                                         "label": "天气查询"})
    monkeypatch.setattr(_rr, "run_macro_robust", lambda *a, **k: True)
    monkeypatch.setattr(_rr, "prune_failed_weather_cache",
                        lambda *a, **k: {"removed": 0,
                                         "skipped": ["缓存表缺失", "JSON 损坏"]})
    ctx = MagicMock()
    ctx.hooks.sleep = MagicMock()
    _rr._refresh_weather_for_round(ctx, "2026-12-09")
    joined = "".join(logs)
    assert "天气缓存清理：缓存表缺失" in joined
    assert "天气缓存清理：JSON 损坏" in joined


# ==================== §400：单趟链的决策分支（变异试点首跑 8/25，17 个存活体）====================
def test_stage_timer_done_is_empty_without_marks():
    """没打点时 ``done()`` 必须返回**空串**（否则每行摘要都拖一条「| 合计 0.0s」噪声）。

    缺陷背景（§400 存活体 not-001）：``if not self._marks:`` 删掉 ``not`` ⇒
    无打点时反而进正文、返回 ``" | 合计 0.0s"``；有打点时提前返回空串 ⇒ 耗时行整条消失。
    """
    from monitor_tool.core.run_single import _StageTimer

    t = _StageTimer()
    assert t.done() == "", "无打点 ⇒ 空串；实际=%r" % (t.done(),)
    t.mark("追加")
    assert t.done() != "" and "追加" in t.done(), "有打点时必须给出耗时串；实际=%r" % (t.done(),)


def test_update_links_returns_early_without_template_path():
    """没有模板路径时**不得**去读日报表的外链清单（原实现直接 return）。

    缺陷背景（§400 存活体 bool-001）：``if dwb is None or not tpl:`` 的 ``or`` 写成 ``and`` ⇒
    只有"两者都缺"才早返回；缺模板路径时会继续去 ``LinkSources`` 并拿**当前工作目录**
    当比较基准 ⇒ 把所有外链都报成"不指向本次汇总表"（一片假告警）。
    """
    from monitor_tool.core import run_single as rs

    class _Dwb:
        def __init__(self):
            self.calls = 0

        def LinkSources(self, kind):  # noqa: N802 - 对齐 COM
            self.calls += 1
            return []

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.dwb = _Dwb()
    ctx.template_path = ""
    rs._update_links_to_summary(ctx)
    assert ctx.dwb.calls == 0, "缺模板路径时不该读链接清单；实际读了 %d 次" % (ctx.dwb.calls,)


def test_update_links_names_only_missing_sources(tmp_path, capsys):
    """「其中这些源文件已不存在」这一句必须只点**真不存在**的那几个。

    缺陷背景（§400 存活体 not-005）：``_gone = [p for p in skipped if not os.path.exists(p)]``
    删掉 ``not`` ⇒ 列出的是**还活着**的文件（用户按提示去"恢复"一个明明存在的文件），
    而真丢失的那些一条都不提 —— 排障方向直接跑偏。
    """
    from monitor_tool.core import run_single as rs

    tpl = tmp_path / "汇总表.xlsm"
    tpl.write_bytes(b"x")
    alive = tmp_path / "还在的源.xlsm"
    alive.write_bytes(b"y")
    gone = tmp_path / "已经没了.xlsm"          # 刻意不创建

    class _Dwb:
        def LinkSources(self, kind):  # noqa: N802
            return [str(tpl), str(alive), str(gone)]

    class _Ctx:
        pass

    ctx = _Ctx()
    ctx.dwb = _Dwb()
    ctx.template_path = str(tpl)
    rs._update_links_to_summary(ctx)
    out = capsys.readouterr().out
    # ⚠ 必须**按行**取那一句："已不存在" 在紧随其后的"影响"段落里还会出现一次，
    #   用 split("已不存在")[-1] 会取到后半段（判据因此恒绿 —— 本轮实测踩到）。
    gone_lines = [ln for ln in out.splitlines() if "其中这些源文件已不存在" in ln]
    assert gone_lines, "有丢失源时必须给出这一句；实际=%r" % (out,)
    assert "已经没了" in gone_lines[0], (
        "必须点名真丢失的那个源；实际那一句=%r" % (gone_lines[0],))
    assert "还在的源" not in gone_lines[0], (
        "存在的源不该被列进「已不存在」；实际那一句=%r" % (gone_lines[0],))


def _recalc_app(calc):
    class _App:
        def __init__(self, c):
            self.Calculation = c
            self.calls = []

        def CalculateFull(self):  # noqa: N802
            self.calls.append("CalculateFull")

        def Calculate(self):  # noqa: N802
            self.calls.append("Calculate")

    class _Dwb:
        def __init__(self):
            self.calls = []

        def RefreshAll(self):  # noqa: N802
            self.calls.append("RefreshAll")

    return _App(calc), _Dwb()


def test_recalc_full_does_both_calculation_and_refresh():
    """``full``：全簿重算 + 外链刷新**两件都要做**。

    缺陷背景（§400 存活体 cmp-006）：``if recalc_mode == "full":`` 写成 ``!=`` ⇒
    full 模式反而什么都不做（只剩一个空 acted）⇒ 日报表停在旧值而 PDF 照导。
    """
    from monitor_tool.core.run_single import _recalc_daily

    app, dwb = _recalc_app(-4105)
    acted = _recalc_daily(app, dwb, "full")
    assert acted == ["CalculateFull", "RefreshAll"], acted


def test_recalc_auto_on_automatic_calc_skips_full_recalculation():
    """``auto`` + WPS 处于自动重算：只刷新外链，**不做**全簿重算。

    缺陷背景（§400 存活体 cmp-007）：``elif recalc_mode == "auto":`` 写成 ``!=`` ⇒
    auto 分支永不命中 ⇒ 落到函数末尾、返回空 acted（连 RefreshAll 都不做，
    外链停在旧缓存）；同时它也是"该省的那一步有没有省"的判据。
    """
    from monitor_tool.core import run_single as rs

    app, dwb = _recalc_app(rs.XL_CALC_AUTOMATIC)
    acted = rs._recalc_daily(app, dwb, "auto")
    assert acted == ["RefreshAll"], "auto + 自动重算 ⇒ 只刷外链；实际=%r" % (acted,)
    assert app.calls == [], "不该做全簿重算；实际=%r" % (app.calls,)


def test_recalc_upgrades_to_full_when_calc_is_manual():
    """``auto``/``minimal`` 但 WPS 是**手动重算** ⇒ 必须自动升级为 full（安全闸门）。

    缺陷背景（§400 存活体 cmp-003 / cmp-004 / cmp-005 / bool-002）：这条闸门有四处算子，
    任一处写反都会让"手动重算的机器上导出陈旧数据"这条静默失效：
      · cmp-003 ``in ("auto","minimal")`` → ``not in`` ⇒ 闸门根本不进；
      · cmp-004 ``calc is None`` → ``is not None`` ⇒ 自动重算时被误判、白做一次全簿重算；
      · cmp-005 ``calc != XL_CALC_AUTOMATIC`` → ``==`` ⇒ 手动时反而不升级；
      · bool-002 ``or`` → ``and`` ⇒ 只有读不到 Calculation 时才升级。
    """
    from monitor_tool.core import run_single as rs

    app, dwb = _recalc_app(-4135)          # xlCalculationManual
    acted = rs._recalc_daily(app, dwb, "auto")
    assert acted == ["CalculateFull", "RefreshAll"], (
        "手动重算 + auto ⇒ 必须升级为 full；实际=%r" % (acted,))

    app2, dwb2 = _recalc_app(None)          # 读不到 Calculation ⇒ 也按最保守处理
    acted2 = rs._recalc_daily(app2, dwb2, "minimal")
    assert acted2 == ["CalculateFull", "RefreshAll"], (
        "读不到 Calculation + minimal ⇒ 必须升级为 full；实际=%r" % (acted2,))


def test_single_pass_without_daily_workbook_never_refreshes_daily(tmp_path):
    """单趟没有日报表工作簿时**不得**尝试联动刷新（原实现整段跳过）。

    缺陷背景（§400 存活体 cmp-010）：``if ctx.dwb is not None:`` → ``is None`` ⇒
    没有日报表时反而进刷新段 ⇒ 每轮抛一次属性错误并被兜成"联动刷新阶段异常"告警，
    把真正的失败埋在噪声里。
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_ret="2021-12-19")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None, "场景返回了 RunResult（观察点存在）"
    assert "联动刷新阶段异常" not in out, (
        "没有日报表工作簿时不该进刷新段；实际输出尾部=%r" % (out[-300:],))


def test_single_pass_logs_weather_activation_skips(tmp_path, monkeypatch):
    """天气表激活阶段的 ``skipped`` 必须**逐条留痕**。

    缺陷背景（§400 存活体 bool-003）：``(_aw.get("skipped") or [])[:2]`` 写成 ``and`` ⇒
    有跳过项时反而得到空表 ⇒ "天气表为什么没激活"这条线索完全消失（只剩宏照跑、天气为空）。
    """
    import monitor_tool.core.run_single as rs

    logs: list[str] = []
    monkeypatch.setattr(rs, "_disk_log", lambda s, *a, **k: logs.append(str(s)))
    monkeypatch.setattr(rs, "activate_weather_sheet",
                        lambda ctx: {"activated": False, "skipped": ["WX 指纹歧义"]})

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_ret="2021-12-19")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert any("WX 指纹歧义" in s for s in logs), (
        "激活跳过项必须留痕；实际日志=%r" % (logs[-5:],))


def test_single_pass_logs_series_and_weather_row_skips(tmp_path, monkeypatch):
    """时程图源行同步与天气回写的 ``skipped`` / ``errors`` 都必须逐条留痕。

    缺陷背景（§400 存活体 bool-005 / bool-006）：``(_sr.get("skipped") or [])[:3]`` 与
    ``(_sr.get("errors") or [])[:3]`` 两处 ``or`` 写成 ``and`` ⇒ 有内容时反而变空
    ⇒ 两条链的异常只发生在"没人看得见"的地方（数据落盘照旧、报告照出）。
    """
    import monitor_tool.core.run_single as rs

    logs: list[str] = []
    monkeypatch.setattr(rs, "_disk_log", lambda s, *a, **k: logs.append(str(s)))
    monkeypatch.setattr(rs, "apply_series_rows",
                        lambda ctx: {"written": 0, "skipped": ["SR 跳过项"],
                                     "errors": ["SR 错误项"]})

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_ret="2021-12-19")
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    joined = "".join(logs)
    assert "SR 跳过项" in joined, "源行同步 skipped 必须留痕；实际=%r" % (joined,)
    assert "SR 错误项" in joined, "源行同步 errors 必须留痕；实际=%r" % (joined,)


def test_t1_restore_receives_actual_shift_plan(tmp_path, monkeypatch):
    """T1 预平移的**事后校正**必须拿到真实的平移计划（不是空表）。

    缺陷背景（§400 存活体 bool-004）：``getattr(ctx, "_t1_shift_plan", None) or []``
    的 ``or`` 写成 ``and`` ⇒ 有计划时反而传空表 ⇒ 校正变成 no-op：
    宏把「上次」二次推进后没人改回来，落盘的模板从此"上次=本次"（下一轮增量算 0）。
    """
    import monitor_tool.core.run_single as rs

    seen: list = []
    monkeypatch.setattr(rs, "_restore_shift_plan",
                        lambda plan, macro_ok=False: seen.append(list(plan)))

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, extra_sheets=_t1_sheets())
    hooks.app.Calculation = _rc.XL_CALC_AUTOMATIC
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_X",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "宏前预平移" in out, "T1 单趟必须执行预平移（否则本用例的观察点不存在）"
    assert seen, "宏后必须调用 _restore_shift_plan"
    assert seen[0], "传给校正的计划不能是空表（空表 = 校正白做）"


def test_single_pass_uses_requested_pdf_path(tmp_path):
    """单趟导出必须落在**用户指定的** PDF 路径上（不是日报表同名路径）。

    缺陷背景（§400 存活体 bool-008）：``_pdf_out = ctx.pdf_path or (同名默认)`` 的 ``or``
    写成 ``and`` ⇒ 指定了路径时反而取"日报表同目录同名 .pdf" ⇒ 用户设的输出被静默忽略，
    覆盖掉同目录下那份可能带人工批注的旧 PDF（而且没有任何提示）。
    """
    custom = tmp_path / "用户指定的名字.pdf"
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=True, pdf_path=str(custom),
        pdf_mode="com", rounds=1, hooks=hooks)
    _no_exception(err)
    assert hooks.pdf_exports, "场景必须真的导出了 PDF（否则下面的断言无观察点）"
    assert hooks.pdf_exports[0] == str(custom), (
        "导出路径必须是用户指定的那个；实际=%r" % (hooks.pdf_exports[0],))


def test_single_pass_macro_failure_names_original_request(tmp_path, monkeypatch):
    """宏名被"按内容探测"替换后失败：报错必须**同时**给出实际宏与原请求宏。

    缺陷背景（§400 存活体 cmp-009）：``if ctx._macro != ctx.macro:`` 写成 ``==`` ⇒
    只有"两者相同"时才追加那句说明 —— 恰好完全反了：真正需要解释的正是"两者不同"的情形。
    后果是用户看到「无法执行宏：MF_由指纹探测得出」，而他从没请求过这个名字，
    排查方向直接偏到"宏名是不是写错了"。
    """
    import monitor_tool.core.run_core as _rcore

    monkeypatch.setattr(_rcore, "resolve_run_macro_from_file",
                        lambda path, macro: "MF_由指纹探测得出")
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_error=RuntimeError("模拟宏执行失败"))
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_用户请求的宏",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    assert "MF_由指纹探测得出" in out, "报错必须点名**实际执行**的宏；实际输出=%r" % (out[-400:],)
    assert "原请求" in out and "MF_用户请求的宏" in out, (
        "宏名被替换时必须说明「原请求是谁」；实际输出=%r" % (out[-400:],))


def test_single_pass_prerun_backup_failure_reaches_user_channel(tmp_path, monkeypatch):
    """预运行备份失败必须进**用户可见通道**（``RunResult.template_warnings``），不能只进磁盘日志。

    缺陷背景（§400 存活体 cmp-008）：``if ctx.result is not None:`` 写成 ``is`` ⇒
    这条告警永远不写进结果对象 ⇒ console=False 的交付形态里用户完全看不到
    "本次运行的更早几期无法一键回到起点"（磁盘日志没人会去翻）。
    注：``run_core`` 建 ctx 时**无条件**传 ``result=RunResult()``，所以"结果对象缺失"这一侧
    在原实现里本就走不到 —— 真正承重的是"**有**结果对象时必须写进去"。
    """
    import monitor_tool.core.run_single as rs

    monkeypatch.setattr(rs, "_backup_template_prerun", lambda p: None)
    monkeypatch.setattr(rs, "_disk_log", lambda s, *a, **k: None)

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert res is not None, "场景返回了 RunResult（观察点存在）"
    assert any("预运行备份创建失败" in w for w in res.template_warnings), (
        "备份失败必须进用户可见通道；实际 warnings=%r" % (res.template_warnings,))


# ---------------------------------------------------------------------------
# §410：run_core 主链路的宏名替换说明 / PDF 模式文案 / 结果载荷 ok 判定
#   （算子级变异首跑 24/65，41 个存活体；这三条必须端到端驱动）
# ---------------------------------------------------------------------------
def test_run_core_names_original_macro_when_resolved_name_differs(tmp_path, monkeypatch):
    """宏名被按内容探测替换后，执行摘要必须同时给出实际名与原请求名。

    缺陷背景（§410 存活体 cmp-014）：``if _macro != macro:`` 写成 `==` ⇒
    只有"两者相同"时才打印替换说明 —— 恰好完全反了：真正需要解释的正是不同时。
    """
    import monitor_tool.core.run_core as _rc

    monkeypatch.setattr(_rc, "resolve_run_macro_from_file",
                        lambda _p, _m: "MF_探测得出的宏")
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_用户请求的宏",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "MF_探测得出的宏" in out, "必须点名实际执行的宏；实际=%r" % (out[-400:],)
    assert "MF_用户请求的宏" in out, "必须说明原请求是谁；实际=%r" % (out[-400:],)



def test_run_core_surfaces_invalid_random_seed_in_summary(tmp_path):
    """非法随机种子必须**出现在摘要里**（不许只 print 到不可见的 stdout）。

    缺陷背景（bool-024 待决项的真实形态）：此前 `getattr(cfg,"random_seed",0) or …`
    把非法值静默归 0 —— 用户以为"我设了种子 ⇒ 数值可复现"，实际拿到的是真随机，
    且运行摘要里一个字都没有。
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={"RANDOM_SEED": "abc"}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "确定性随机种子" in out, "非法种子必须进摘要：%r" % (out[-600:],)
    assert "abc" in out, "摘要里要带原值，用户才知道改哪一格"

def test_run_core_pdf_mode_banner_matches_export_backend(tmp_path):
    """PDF 摘要文案必须和真实导出后端一致（对话框 vs COM 直出）。

    缺陷背景（§410 存活体 cmp-015）：``\"dialog\" if ... else ...`` 的 `==` 写成 `!=`
    ⇒ 用户勾了原生对话框却看到"COM 直出（无弹窗）"（实际走的是对话框，界面会弹窗）
    ⇒ 无人值守任务被"预期无弹窗"误导。
    """
    tpl, daily, _cfg, hooks = _rich_setup(tmp_path)
    err, hooks, out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=daily, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert "COM 直出（无弹窗）" in out, "默认 com 模式必须这么报；实际=%r" % (out[-400:])
    assert "WPS 原生对话框" not in out


def test_run_record_ok_reflects_fatal_error_not_just_result_presence(tmp_path, monkeypatch):
    """运行记录的 `ok` 必须看 `fatal_err`，不能只看 result 是否存在。

    缺陷背景（§410 存活体 cmp-021 / cmp-022 / bool-029 / not-015）：
      · `result if result is not None else ctx.result` 的 `is not`→`is` ⇒ 有结果时反而取空壳；
      · `result is not None and not fatal_err` 的 `is not`→`is`、`and`→`or`、删 `not`
        ⇒ 带致命错误的运行被记成 ok=True（审计记录与真实结果相矛盾，
        用户按"成功"归档后在下游才发现数据没落盘）。
    """
    import monitor_tool.core.run_core as _rc
    from monitor_tool.core.run_core import RunConfig

    records: list = []
    monkeypatch.setattr(_rc, "build_run_record", lambda *a, **k: records.append(k) or {})
    monkeypatch.setattr(_rc, "write_run_record", lambda rec: "X:/记录.json")

    tpl, daily, _cfg, hooks = _rich_setup(tmp_path, macro_error=RuntimeError("模拟致命失败"))
    try:
        _rc.run_core(RunConfig(
            template_path=tpl, macro="MF_AppendNextDateColumn",
            config_values={}, sheet_values={}, config_label_map={},
            daily_path=daily, export_pdf=False, rounds=1), _hooks=hooks)
    except Exception:
        pass
    assert records, "致命失败路径也要写运行记录（否则审计缺一段）"
    assert records[-1]["ok"] is False, (
        "致命失败不得被记成 ok=True；实际=%r" % (records[-1],))


# ================ 2026-12-25 审查轮：启动清理与开簿前写盘保护 ================
def test_startup_exception_after_start_app_still_winds_down(tmp_path, monkeypatch):
    """start_app 之后、主执行块之前的装配异常也必须走 _wind_down 收尾。

    判别力：去掉启动装配段的 try/except ⇒ `_wind_down` 不会被调用（WPS 残留/看门狗泄漏）。
    """
    from monitor_tool.core import run_core as rc

    tpl, _daily = _make_files(tmp_path)
    hooks = FakeHooks()
    winds = []
    monkeypatch.setattr(rc, "_wind_down",
                        lambda app, result, stop_all, watch_all: winds.append(app))

    def _boom(app, paths):
        raise RuntimeError("模拟句柄探查失败")

    monkeypatch.setattr(rc, "_get_wps_pids", _boom)
    err, _hooks, _out = _run_quiet(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    assert isinstance(err, RuntimeError) and "模拟句柄探查失败" in str(err), err
    assert winds == [hooks.app], "启动段异常必须调用 _wind_down 收尾（实际 %r）" % (winds,)


def test_autofill_skipped_when_template_open_in_wps(tmp_path, monkeypatch):
    """模板已在 WPS 实例打开 ⇒ 跳过开簿前模块自动补全（避免被 wb.Save 旧态覆盖）。"""
    from monitor_tool.core import run_core as rc

    tpl, _daily = _make_files(tmp_path)
    hooks = FakeHooks()
    monkeypatch.setattr(rc, "_find_open_workbook", lambda app, path: object())
    called = []
    monkeypatch.setattr(rc, "_autofill_modules",
                        lambda *a, **k: called.append(1) or {})
    err, _hooks, _out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert not called, "已在 WPS 打开的模板不得在开簿前写盘补全"
    assert any("模块自动补全" in w for w in res.template_warnings), res.template_warnings


def test_macro_repatch_skipped_when_template_locked(tmp_path, monkeypatch):
    """模板被占用/已在 WPS 打开 ⇒ 跳过开簿前宏自动重打并把原因挂进结果。"""
    from monitor_tool.core import run_core as rc
    from monitor_tool.core import template_patch as tp

    tpl, _daily = _make_files(tmp_path)
    hooks = FakeHooks()
    monkeypatch.setattr(rc, "check_macro_current", lambda path: "缺少补丁标记")
    monkeypatch.setattr(rc, "_file_is_locked", lambda path: True)
    called = []
    monkeypatch.setattr(tp, "patch_template", lambda path: called.append(1) or {})
    err, _hooks, _out, res = _run_quiet_res(
        template_path=tpl, macro="MF_AppendNextDateColumn",
        config_values={}, sheet_values={}, config_label_map={},
        daily_path=None, export_pdf=False, rounds=1, hooks=hooks)
    _no_exception(err)
    assert not called, "被占用的模板不得在开簿前写盘打补丁"
    assert res.macro_repatch_done is False
    assert "跳过" in (res.macro_repatch_error or ""), res.macro_repatch_error
