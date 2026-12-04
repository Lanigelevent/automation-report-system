# -*- coding: utf-8 -*-
"""审查 🟠 修复回归网：写回路径一致性（2026-09-02 全面工程审查）。

覆盖三处同根因（P0-B「文件占用保护未扩散到 GUI 写回路径」）修复：

  1. 🟠-1 config_io.save_full_config 补 file_is_locked 占用拦截
     （此前只有 random_inject._apply_random_values 有；本函数漏用导致
      GUI「保存配置」在文件已打开时会被 WPS 旧版 wb.Save 静默回滚。）
  2. 🟠-2 看门狗「疑似卡住」解锁范围收紧 + _save_config 运行中守卫
     （save_btn 不得在 run 线程存活时解锁/触发：openpyxl 写模板与 COM
      wb.Save 并发双写；_set_busy 兜底保持 run/save 禁用直至 _on_run_done。）
  3. 🟠-3 _copy_log 复制前脱敏
     （GUI 文本框保留完整路径是设计使然，但「复制发给他人」恰好绕过
      落盘脱敏外发用户名——复制内容必须先过 sanitize_path。）

除行为断言外含结构守卫（剥注释/docstring 后匹配），防止实现漂移假绿。

2026-10-07 迁 pytest（R1 第六批 · 计数型）
-------------------------------------------
原为 `_harness._ok/_bad` 计数式：有 `test_*` 函数、**零 assert**，pytest 路径恒真。

* 计数 harness 的一次检查带**两个**字符串：`_ok(base + "（通过细化文案）")` 与
  `_bad(base, "失败细节")`。pytest 一条检查只有一个结局，故：
    - **base** 是断言身份 → 一条 base 对应一条 assert（msg 逐字保留）；
    - **PASS 文案** 只是通过时的报告语（pytest 通过时根本不打印消息）→
      保留为 docstring/注释里的**字符串字面量**，**刻意不写成 `assert True, ...`**
      （那正是本项目在消灭的恒真断言）。
* 13 条 base 全部保留为 assert msg；8 条 PASS 文案全部仍以字面量存在。
* 结构守卫里的 `if body is None: _bad(...)` 原本是「方法缺失即失败」，
  现改为 `assert body is not None, ...`（不再靠 return 提前退出）。
"""
import ast
import io
import os
import shutil
import sys
import tempfile
import tokenize

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (os.path.join(ROOT, "src"), ROOT, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _strip_docstrings_and_comments(src):
    """剔除注释与 docstring，只保留可执行代码（防伪满足，与 test_gui_logic 同法）。"""
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
        src = tokenize.untokenize(
            [t._replace(string=" " * len(t.string)) if t.type == tokenize.COMMENT else t
             for t in toks])
    except Exception:
        pass
    lines = src.splitlines()
    blank = set()
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return src
    node_types = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    for node in ast.walk(tree):
        if not isinstance(node, node_types):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant) \
                and isinstance(first.value.value, str):
            n = getattr(first.value, "end_lineno", None) or first.value.lineno
            for ln in range(first.value.lineno, n + 1):
                blank.add(ln)
    return "\n".join("" if (i + 1) in blank else ln for i, ln in enumerate(lines))


def _app_window_exec_src():
    """app_window.py 剥离注释/docstring 后的可执行源码（App 类迁移到本文件后，源码断言须读它）。"""
    p = os.path.join(ROOT, "src", "monitor_tool", "app_window.py")
    with open(p, encoding="utf-8") as fh:
        return _strip_docstrings_and_comments(fh.read())


def _method_body(method: str, cls: str = "App") -> str:
    """抽取 App 类指定方法的剥离后源码（注释/docstring 已剔除，防伪满足）。

    返回 None 表示类/方法缺失（结构已变，必须显式失败而非静默放过）。
    """
    src = _app_window_exec_src()
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for fn in node.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == method:
                    lines = src.splitlines()
                    return "\n".join(lines[fn.lineno - 1:(fn.end_lineno or fn.lineno)])
    return None


# =====================================================================
# 🟠-1：save_full_config 占用拦截
# =====================================================================
def test_save_full_config_locked_aborts():
    """文件被占用时 save_full_config 必须抛 RuntimeError 明确中止，而非静默写盘。

    PASS 文案（迁移前 `_ok` 记录）：
        save_full_config 锁定中止(RuntimeError 含占用归因)
    """
    from monitor_tool.core import config_io
    src = os.path.join(ROOT, "data", "templates", "模板.xlsm")
    if not os.path.exists(src):
        pytest.skip("save_full_config 锁定中止(skip: 无模板)")
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "_locked.xlsm")
        shutil.copyfile(src, p)
        real = config_io.file_is_locked
        raised = None
        try:
            # 模拟占用：无论路径如何都返回"已锁定"
            config_io.file_is_locked = lambda path: True
            config_io.save_full_config(p, {"GEN_PERIODS": "5"}, {},
                                       {"GEN_PERIODS": "连续生成期数"})
        except Exception as e:  # noqa: BLE001
            raised = e
        finally:
            config_io.file_is_locked = real
        assert isinstance(raised, RuntimeError), "save_full_config 锁定中止"
        assert "占用" in str(raised), "save_full_config 锁定中止"
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_save_full_config_locked_no_partial_write():
    """占用拦截必须在 openpyxl 打开/写盘之前：中止后文件不得被触碰（内容字节不变）。

    PASS 文案（迁移前 `_ok` 记录）：
        save_full_config 拦截前置(中止后文件未被写)
    """
    from monitor_tool.core import config_io
    src = os.path.join(ROOT, "data", "templates", "模板.xlsm")
    if not os.path.exists(src):
        pytest.skip("save_full_config 拦截前置(skip: 无模板)")
    d = tempfile.mkdtemp()
    try:
        p = os.path.join(d, "_locked2.xlsm")
        shutil.copyfile(src, p)
        real = config_io.file_is_locked
        try:
            config_io.file_is_locked = lambda path: True
            try:
                config_io.save_full_config(p, {"GEN_PERIODS": "5"}, {}, {})
            except RuntimeError:
                pass
            with open(p, "rb") as fh:
                head = fh.read(512)
            with open(src, "rb") as fh:
                orig_head = fh.read(512)
            assert head == orig_head, "save_full_config 拦截前置"
        finally:
            config_io.file_is_locked = real
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_save_full_config_structure_guard():
    """结构守卫：save_full_config 函数体内必须真实调用 file_is_locked（防漏用复发）。

    PASS 文案（迁移前 `_ok` 记录）：
        save_full_config 结构守卫(file_is_locked 调用先于开簿)
    """
    import inspect

    from monitor_tool.core import config_io
    src = _strip_docstrings_and_comments(inspect.getsource(config_io.save_full_config))
    # 关键：调用必须发生在 openpyxl.load_workbook **之前**（先拦截后开簿）
    i_lock = src.find("file_is_locked(path)")
    i_load = src.find("openpyxl.load_workbook(path)")
    ok = i_lock >= 0 and i_load >= 0 and i_lock < i_load
    assert ok, "save_full_config 结构守卫"        # 局部 i_lock/i_load 带位置


# =====================================================================
# 🟠-2：看门狗解锁范围 + 运行中保存守卫
# =====================================================================
def test_watchdog_no_save_btn_unlock():
    """结构守卫：_run_watchdog「疑似卡住」只解锁只读按钮(read/rescan)，
    不得触碰写模板按钮(save_btn)与运行按钮(run_btn)。

    语义：疑似卡住 ≠ 运行已结束——后台 run 线程仍在跑，弹窗消纳后仍会
    wb.Save(COM)。此时解锁保存 → openpyxl 与 COM 并发双写（与 P0-B 同源）。

    PASS 文案（迁移前 `_ok` 记录）：
        看门狗解锁集合只含 read/rescan，不含写模板按钮
    """
    body = _method_body("_run_watchdog")
    assert body is not None, "看门狗不解锁保存(结构)"
    ok_loop = "for b in (self.read_btn, self.rescan_btn)" in body
    ok_no_write = ("self.save_btn" not in body) and ("self.run_btn" not in body)
    assert ok_loop and ok_no_write, "看门狗解锁集合只含 read/rescan"


def test_set_busy_keeps_run_save_disabled_while_running():
    """结构守卫：_set_busy 非忙态放行(busy=False)时，若 self.running 仍为真，
    run_btn/save_btn 必须强制 disabled——只有 _on_run_done 收尾后才真正放行。

    PASS 文案（迁移前 `_ok` 记录）：
        _set_busy running 兜底(run/save 保持禁用直至收尾)
    """
    body = _method_body("_set_busy")
    assert body is not None, "_set_busy running 兜底(结构)"
    guard = "(not busy) and self.running and b in (self.run_btn, self.save_btn)"
    ok = (guard in body
          and 'b.configure(state="disabled")' in body)
    assert ok, "_set_busy running 兜底"


def test_save_config_has_running_guard():
    """行为级结构守卫：_save_config 必须在 running 时拒绝保存（方法级双保险）。

    PASS 文案（迁移前 `_ok` 记录）：
        _save_config running 守卫(先于写回)
    """
    body = _method_body("_save_config")
    assert body is not None, "_save_config running 守卫(结构)"
    # 守卫必须在收集/写回之前：running 判断应出现在 save_full_config 调用之前
    i_guard = body.find("if self.running:")
    i_save = body.find("save_full_config(")
    assert i_guard >= 0 and i_save >= 0 and i_guard < i_save, "_save_config running 守卫"


# =====================================================================
# 🟠-3：_copy_log 复制前脱敏
# =====================================================================
def test_copy_log_sanitizes_clipboard():
    """行为断言：复制到剪贴板的日志不得含用户主目录用户名段（脱敏已生效）。

    PASS 文案（迁移前 `_ok` 记录）：
        _copy_log 剪贴板脱敏(不含用户名且保留目录结构)
    """
    from monitor_tool.app_window import App
    home = os.path.expanduser("~")
    user = os.path.basename(home.rstrip("\\/"))

    class _ClipRoot:
        def __init__(self):
            self.text = None

        def clipboard_clear(self):
            self.text = ""

        def clipboard_append(self, t):
            self.text = (self.text or "") + t

    class _LogBox:
        def get(self, a, b):
            return ("写前自动备份：%s\n运行完成。\n"
                    % os.path.join(home, "Desktop", "汇总表.xlsm"))

    class _Fake:
        def __init__(self):
            self.root = _ClipRoot()
            self.log = _LogBox()

        def _set_status(self, *a, **k):
            pass

    f = _Fake()
    App._copy_log(f)
    got = f.root.text or ""
    no_user = not (user and user in got)
    assert no_user, "_copy_log 剪贴板脱敏"
    assert "Desktop" in got, "_copy_log 剪贴板脱敏"     # 局部 got 带原文


def test_copy_log_structure_guard():
    """结构守卫：_copy_log 内必须调用 sanitize_path（防未来误删脱敏）。

    PASS 文案（迁移前 `_ok` 记录）：
        _copy_log 脱敏结构守卫(sanitize 先于 append)
    """
    body = _method_body("_copy_log")
    assert body is not None, "_copy_log 脱敏结构守卫"
    # 脱敏必须先于 clipboard_append（对剪贴板内容生效，而非事后）
    i_san = body.find("sanitize_path(text)")
    i_append = body.find("clipboard_append(text)")
    assert i_san >= 0 and i_append >= 0 and i_san < i_append, "_copy_log 脱敏结构守卫"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))