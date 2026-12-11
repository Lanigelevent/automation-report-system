# -*- coding: utf-8 -*-
"""ADR-6 批次 1：备份/恢复守卫从「源码形状」迁移为「行为」。

被替换的旧守卫（原在 `test_gui_logic.py`，读 `app_src` 源码文本做字面断言）：
  ① `"def _restore_from_backup(self, bk: str, verb: str" in app_src` —— verb 参数存在
  ② `'self._restore_from_backup(bk, verb="撤销")' in app_src`        —— 撤销入口措辞
  ③ `_list_backups(self, path: str) -> List[str]` 签名文本（List/list 两种写法变体）

这些字面断言保的真实不变量，本套件逐一落成**运行时断言**（绝不读源码文本）：
  R1 `_restore_from_backup` 有 verb 参数，且 verb **真实驱动**文案
     （撤销 →「已撤销」/ 恢复 →「已恢复」；UAT-B 的『已撤销』断言依赖它）
  R2 `list_backups` 只认受管备份（`.自动备份_` / `.预运行_`），且**按文件名时间戳倒序**
     —— 备份是 `shutil.copy2` 复制的，mtime 会被改成复制时刻，按 mtime 排序会给出假序
  R3 `restore_from_backup` 真实恢复内容，且恢复前先保全当前版本（preBackup 文件存在）

判别力（ADR-6 验收承诺：迁移后守卫必须仍能抓住同类缺陷）：
  · R2 用 **mtime 与文件名反序**的夹具 —— 数据级注入：实现若按 mtime 排，本套件必红；
  · R1 用 **双 verb 对拍** —— verb 不生效则两种调用产出相同文案，必红；
  · 显式 signature 反射 —— verb 缺失必红。

2026-10-07 迁 pytest（R1 第八批 · 计数型 · 本地 harness）
------------------------------------------------------
原为**本地** `_ok/_bad`（未用 `_harness` 单源），**零 test 函数**，B1~B5 全在 `main()`。

* 7 条 base 全部保留为 assert msg；PASS 文案保留在 docstring。
* ⚠ 原 B1 的判定写成 `if all(...) or True:` —— **`or True` 让外层条件恒真**
  （真正的检查在下一层的 `len(names)==3 and len(managed)==3`）。迁移时保留其**实际语义**
  （只判内层），并在此**显式留痕**：这类「恒真外层」若当初被当成有效检查，
  就等于 B1 曾经不设防 —— 记下来是因为它正是本项目在消灭的形态。
* 夹具改为**函数级**：原 `main()` 里 B3 会往 `backups/` 写入 preBackup，
  若与 B1/B2 共用 module 级状态就会互相污染（顺序依赖）。函数级夹具保证用例可乱序。
"""
from __future__ import annotations

import datetime
import inspect
import os
import shutil
import sys
import tempfile
import types

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(PROJECT_ROOT, "src"), PROJECT_ROOT, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import openpyxl  # noqa: E402
import pytest  # noqa: E402


def _make_xlsm(path: str, marker: str) -> None:
    """造最小合法 .xlsm（无宏）—— backup 层只复制文件字节，内容用标记区分即可。"""
    wb = openpyxl.Workbook()
    wb.active["A1"] = marker
    wb.save(path)


def _mk_bk(backups_dir: str, stem: str, marker: str, stamp: str, seq: int,
           content: str) -> str:
    """造一份受管备份，文件名格式与 core.backup 产出一致（含 -ffffff 尾巴）。"""
    p = os.path.join(backups_dir, "%s%s%s-%06d.xlsm" % (stem, marker, stamp, seq))
    _make_xlsm(p, content)
    return p


def _set_mtime(path: str, dt: datetime.datetime) -> None:
    ts = dt.timestamp()
    os.utime(path, (ts, ts))


@pytest.fixture
def env():
    """构造 tmp 目录 + 模板 + 三份受管备份，并把 mtime 设成与文件名**反序**。

    函数级：restore_from_backup 会往 backups/ 里写 preBackup，若与 list_backups
    的用例共享 module 级状态就产生顺序依赖。
    """
    from monitor_tool.core import backup as core_backup

    tmp = tempfile.mkdtemp(prefix="backup_behavior_")
    stem = "汇总表"
    tpl = os.path.join(tmp, stem + ".xlsm")
    _make_xlsm(tpl, "CURRENT")

    bdir = core_backup.backup_dir(tpl)
    os.makedirs(bdir, exist_ok=True)
    old_auto = _mk_bk(bdir, stem + ".xlsm", ".自动备份_", "20260901-000000", 1, "OLD")
    pre_run = _mk_bk(bdir, stem + ".xlsm", ".预运行_", "20260902-000000", 2, "PRE")
    new_auto = _mk_bk(bdir, stem + ".xlsm", ".自动备份_", "20260903-000000", 3, "NEW")
    _make_xlsm(os.path.join(bdir, "手工另存_不受管.xlsm"), "STRANGER")   # 无受管标记
    _make_xlsm(os.path.join(bdir, "备注.txt"), "not xlsm")              # 非 .xlsm 后缀

    # mtime 全部反序：文件名最旧的 mtime 最新 —— 实现若按 mtime 排必露馅
    base = datetime.datetime(2026, 9, 26, 12, 0, 0)
    _set_mtime(new_auto, base)
    _set_mtime(pre_run, base + datetime.timedelta(minutes=5))
    _set_mtime(old_auto, base + datetime.timedelta(minutes=10))

    try:
        yield {"tmp": tmp, "stem": stem, "tpl": tpl, "bdir": bdir,
               "old_auto": old_auto, "pre_run": pre_run, "new_auto": new_auto}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_b1_only_managed_backups(env):
    """B1/R2a：只认受管备份、只列 .xlsm（不受管与非 .xlsm 均被排除）。

    PASS 文案（迁移前 `_ok` 记录）：
        B1 只认受管备份且只列 .xlsm（3 份，不受管/非 xlsm 均被排除）
    """
    from monitor_tool.core.backup import list_backups
    names = [os.path.basename(p) for p in list_backups(env["tpl"])]
    managed = [n for n in names if (".自动备份_" in n or ".预运行_" in n)]
    # 原判定外层写作 `if all(...) or True:`（恒真）；实际语义即下面这一条
    assert len(names) == 3 and len(managed) == 3, \
        "B1 只认受管备份且只列 .xlsm"           # 局部 names 带实得文件名


def test_b2_sorted_by_name_not_mtime(env):
    """B2/R2b：按**文件名字符串倒序**（mtime 已反序 → 按 mtime 排的实现必红）。

    口径与实现/文档一致：文件名整体字符串倒序（受管标记字符参与比较），**不是**按 mtime。

    PASS 文案（迁移前 `_ok` 记录）：
        B2 按文件名字符串倒序（mtime 已反序仍按文件名 → mtime 实现必红）
    """
    from monitor_tool.core.backup import list_backups
    names = [os.path.basename(p) for p in list_backups(env["tpl"])]
    managed_names = sorted(
        (os.path.basename(p) for p in
         (env["old_auto"], env["pre_run"], env["new_auto"])), reverse=True)
    assert names == managed_names, "B2 按文件名字符串倒序"   # 局部带期望与实得


def test_b3a_restore_content(env):
    """B3a/R3：恢复后汇总表内容真的回到备份内容（OLD）。

    PASS 文案（迁移前 `_ok` 记录）：B3a 恢复后汇总表内容回到备份内容（OLD）
    """
    from monitor_tool.core.backup import restore_from_backup
    _make_xlsm(env["tpl"], "CURRENT-V2")            # 模拟当前版本已被改写
    restore_from_backup(env["tpl"], env["old_auto"])
    got_txt = openpyxl.load_workbook(env["tpl"]).active["A1"].value
    assert got_txt == "OLD", "B3a 恢复后汇总表内容回到备份内容"    # 局部 got_txt 带实得


def test_b3b_prebackup_exists(env):
    """B3b/R3：恢复**前**已保全当前版本（preBackup 文件真实存在）。

    PASS 文案（迁移前 `_ok` 记录）：
        B3b 恢复前已保全当前版本（preBackup 文件真实存在）
    """
    from monitor_tool.core.backup import restore_from_backup
    _make_xlsm(env["tpl"], "CURRENT-V2")
    res = restore_from_backup(env["tpl"], env["old_auto"])
    pre = (res or {}).get("preBackup")
    assert pre and os.path.isfile(pre), "B3b 恢复前已保全当前版本"   # 局部 pre 带路径


def _run_gui_restore(tpl, old_auto, verb):
    """鸭子 fake self 调 App._restore_from_backup（不建 Tk 实例），返回日志+弹窗文案。"""
    from monitor_tool import app_window
    from monitor_tool.app_window import App

    logs: list[str] = []
    shown: list[str] = []

    class _FakeVar:
        def __init__(self, v: str) -> None:
            self._v = v

        def get(self) -> str:
            return self._v

    fake = types.SimpleNamespace(
        template_path=_FakeVar(tpl),
        _log=lambda s: logs.append(s),
        _load_config=lambda: None,
    )
    orig_mb = app_window.messagebox
    app_window.messagebox = types.SimpleNamespace(
        showinfo=lambda t, m: shown.append(t),
        showerror=lambda t, m: shown.append("ERR:" + t),
    )
    try:
        App._restore_from_backup(fake, old_auto, verb=verb)
    finally:
        app_window.messagebox = orig_mb
    if any(s.startswith("ERR:") for s in shown):
        return "ERR:" + (logs[0] if logs else "")
    return (logs[0] if logs else "") + "|" + (shown[0] if shown else "")


def test_b4a_verb_undo_text(env):
    """B4a/R1：verb=撤销 → 日志/弹窗文案为「已撤销」（UAT-B 断言所依赖）。

    PASS 文案（迁移前 `_ok` 记录）：
        B4a verb=撤销 → 日志/弹窗文案为「已撤销」（UAT-B 断言所依赖）
    """
    pytest.importorskip("tkinter", reason="GUI 文案断言需 tkinter")
    undo_txt = _run_gui_restore(env["tpl"], env["old_auto"], "撤销")
    assert "已撤销" in undo_txt and "已恢复" not in undo_txt.split("|")[0], \
        "B4a verb=撤销 → 文案「已撤销」"


def test_b4b_two_verbs_differ(env):
    """B4b/R1：双 verb 对拍产出**不同**文案（verb 不生效则两者相同 → 必红）。

    PASS 文案（迁移前 `_ok` 记录）：
        B4b 双 verb 对拍产出不同文案（verb 不生效则两者相同 → 此断言必红）
    """
    pytest.importorskip("tkinter", reason="GUI 文案断言需 tkinter")
    undo_txt = _run_gui_restore(env["tpl"], env["old_auto"], "撤销")
    restore_txt = _run_gui_restore(env["tpl"], env["old_auto"], "恢复")
    assert "已撤销" in undo_txt, "B4b 双 verb 对拍区分 verb"     # 局部双文案
    assert "已恢复" in restore_txt, "B4b 双 verb 对拍区分 verb"


def _run_gui_restore_capture(tpl, old_auto, verb):
    """跑一次桌面端恢复，返回 ``(日志列表, [(弹窗标题, 弹窗正文), ...])``。

    ⚠ 为什么不能直接用 ``_run_gui_restore``：那个辅助函数只捕获弹窗**标题**
    （``showinfo=lambda t, m: shown.append(t)``）⇒ 弹窗**正文**根本没进断言范围。
    而 B6/B7 要盯的正是**正文里那句话**（「可再次撤销回到」）⇒ 用它断言等于
    「查了一个根本没被捕获的字段」，会判成**假绿**。
    """
    from monitor_tool import app_window
    from monitor_tool.app_window import App

    logs: list[str] = []
    shown: list[tuple[str, str]] = []

    class _FakeVar:
        def __init__(self, v: str) -> None:
            self._v = v

        def get(self) -> str:
            return self._v

    fake = types.SimpleNamespace(
        template_path=_FakeVar(tpl),
        _log=lambda s: logs.append(s),
        _load_config=lambda: None,
    )
    orig_mb = app_window.messagebox
    app_window.messagebox = types.SimpleNamespace(
        showinfo=lambda t, m: shown.append((t, m)),
        showerror=lambda t, m: shown.append(("ERR:" + t, m)),
    )
    try:
        App._restore_from_backup(fake, old_auto, verb=verb)
    finally:
        app_window.messagebox = orig_mb
    return logs, shown


def test_b5_signature_has_verb(env):
    """B5：signature 反射 —— verb 参数存在且默认「恢复」（缺参数必红）。

    PASS 文案（迁移前 `_ok` 记录）：
        B5 signature 反射：verb 参数存在且默认「恢复」（缺参数本断言直接红）
    """
    pytest.importorskip("tkinter", reason="signature 反射需 app_window")
    from monitor_tool.app_window import App
    sig = inspect.signature(App._restore_from_backup)
    params = list(sig.parameters)
    has_verb = "verb" in params and sig.parameters["verb"].default == "恢复"
    assert has_verb, "B5 signature 反射：verb 参数存在且默认「恢复」"  # 局部 params


def test_b6_message_is_honest_when_prebackup_failed(env, monkeypatch):
    """B6（2026-10-22 新增）：恢复前的自动备份**没能生成**时，弹窗正文**不得**再说
    「可再次撤销回到」—— 那是**说谎**：用户以为还有退路，实际已经撤不回了。

    ⚠ 此前桌面端是**无条件**弹那句成功文案；Web 端却已按 ``preBackup`` 分支处理
    ⇒ 同一件事两个界面两种说法，桌面端在说谎。现文案下沉 core（``restore_result_message``），
    两端同源。

    判别力：把 ``restore_result_message`` 换回"永远返回成功文案" ⇒ 本用例必红。
    """
    pytest.importorskip("tkinter", reason="GUI 文案断言需 tkinter")
    from monitor_tool.core import backup as core_backup

    # 让"恢复前的自动备份"失败（磁盘满 / 备份目录不可写时的真实情形）
    monkeypatch.setattr(core_backup, "_backup_template_before_write",
                        lambda p, **k: None)   # protect= 关键字由恢复路径传入

    _logs, shown = _run_gui_restore_capture(env["tpl"], env["old_auto"], "恢复")
    body = "\n".join(m for _t, m in shown)
    assert shown and shown[0][0] == "已恢复", "恢复仍应成功：%r" % (shown,)
    assert "可再次撤销" not in body, \
        "保全副本没生成却仍承诺'可再次撤销'＝说谎：%s" % body
    assert "无法再撤销" in body, "必须明说本次无法再撤销：%s" % body


def test_b7_message_claims_undoable_when_prebackup_ok(env):
    """B7（2026-10-22 新增）：反例 —— 保全**成功**时必须说"可再次撤销"。

    与 B6 成对：只钉住"失败时不许撒谎"会放过"成功时也不提"这种退化。
    """
    pytest.importorskip("tkinter", reason="GUI 文案断言需 tkinter")
    _logs, shown = _run_gui_restore_capture(env["tpl"], env["old_auto"], "恢复")
    body = "\n".join(m for _t, m in shown)
    assert "可再次撤销" in body, "保全成功时应明说可再次撤销：%s" % body


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))