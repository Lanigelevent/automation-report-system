# -*- coding: utf-8 -*-
"""守卫判别力普查（2026-10-06）：逐个注入缺陷，验证 P0 套件**真的会红**。

NOT_IN_SUITES —— 本脚本**不可注册进 ``tests/run_all_tests.py`` 的 SUITES**。
原因：它会临时改写生产源码，若被总入口收录，则「跑套件」这个动作本身会污染
被测对象，且总入口会递归调用 ``run_all_tests.main()``。手跑方式：

    PYTHONPATH= py -3 tests/_verify_guard_discrimination.py
    PYTHONPATH= py -3 tests/_verify_guard_discrimination.py --only macro_lost   # 单项
    PYTHONPATH= py -3 tests/_verify_guard_discrimination.py --list

为什么需要它
------------
主套件 46 个，但**只有 13 个**在文件内写明了判别力自检（注入缺陷须判红）。
其余 33 个从未验证过「注入缺陷时会不会红」—— 这意味着"全绿"这个结论里，
有一部分套件可能是**恒真断言**（怎么改都不红），属于项目历史上反复抓的那类假绿。

本脚本不试图证明"守卫很严格"，只回答一个可判定的问题：
**把被守行为改坏之后，这个套件会不会自己发现？** 会 → 记 ✔；不会 → 记 ✘。

2026-10-07 普查扩展轮（TODO 行 G 收口）：清单 14 → 22 条 —— 新增
识别/同步/追加基准/宏转义/PDF 魔数/K11 等 8 条，另把 3 条旧锚点换成**断言级翻红**：
readback_summary 原锚点靠「改函数名」触发 ImportError（红得不干净，违反选点纪律②）、
safe_com_op_dismiss 原锚点触发 NameError 同理，均改为语义反转锚点。
**结构性不覆盖（2026-10-08 已消解，如实记录结论）**：test_append_batch / test_append_calc /
test_batch_func 三个「模板仿真」套件不import 任何生产模块（纯 openpyxl 对
`data/templates/模板.xlsm` 的结构仿真，守的是**模板数据文件**的不变量而非代码行为）——
源码文本替换对它们恒绿（本工具范畴内）。
✅ **已另建通道补上**：`tests/_verify_template_guard_discrimination.py` 用
**模板副本结构变异**证明它们的判别力（三个套件现已支持 `MONITOR_TOOL_TEMPLATE`
指向副本）。实测：删表 / 破坏日期表头 / 注入 INDIRECT / 改O2Q 链四个维度
**判红且归因成立**；另有 3 个维度（改 RAND / 改 $I$ 绝对引用 / 造合并单元格）
**实测恒绿或红而无归因 —— 如实登记为仍未覆盖**，根因是这些套件的断言多为
「用复刻 detect_profile 从被测模板**自推导** → 再断言」，结构变异被复刻品一并吸收。
手跑：`PYTHONPATH= py -3 tests/_verify_template_guard_discrimination.py`
（`--selftest` 做判别力自检）。详见 docs/TODO.md §四。
⚠ 它们的 `detect_profile` 是测试内复刻制品、与生产 MF_DetectSheet 无联动
（后者只以JSA 宏字符串存在于 `src/monitor_tool/core/template_patch.py`，
Python 侧无法调用对拍）。**2026-10-08 已补一条与生产侧
`monitor_tool.core.readback._header_row_dates` 的交叉验证**：两者口径本就不同
（复刻只看第 1 行 + 只取连续段 + 用 XL 序列值区间；生产扫前 3 行取日期最多行 +
不限连续段 + 另接受文本日期），故 `date_cols` 列表**不可直接相等比较**，
只对拍「末列日期」这一语义不变量（实测 10/10 张表相等）。生产算法演进时仍需人工对拍。

2026-10-09 新增第 21 条（D3 收口连带）：run_core_fake @ run_core.py —— 变异打
统一出口的收口判据（`_payload is None and getattr(ctx.result, "pdf_files", None)`
→ `and False`），还原「S16 之前异常又丢载荷」这一退化。本轮先做了 R2 重构普查
（原 20 条在 run_core 543→221 行抽取后**仍全数判红**，含锚在 run_core.py 上的
find_open_workbook 一条），确认抽取没打穿任何守卫，再把新收口的 D3 维度纳入台账。

⚠ 判红的因果链是"被测行为变了 + 套件真的在守它"。若套件因为**别的原因**红
（依赖缺失 / 环境异常），本脚本会一并报出，避免把"环境问题"误记成"判别力已证"。

安全性
------
复用 ``tests/_mutation.py`` 的既有安全机制（这也是本项目既有铁律）：

  1. 注入前断言锚点**唯一命中**，否则抛 ``RuntimeError`` 中断 —— 杜绝"变异没注入
     却跑出一片 PASS"的假绿（2026-09-01 教训）；
  2. 注入后写 ``MUTATION-TEST`` 标记，还原后断言**零残留**；
  3. 结束时（正常 / 异常 / Ctrl-C 全部路径）经 ``atexit`` 强制还原，绝不把变异
     留在工作区 —— 带残留跑主套件是最危险的假绿，故 ``run_all_tests.py`` 启动即拒绝。

本脚本**不调用** ``run_all_tests.main()``：每个套件以子进程直接跑
（``py -3 tests/<套件>.py``），与总入口同口径但无编排副作用。
"""
from __future__ import annotations

import atexit
import os
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
if os.path.join(_ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(_ROOT, "src"))

from _mutation import (  # noqa: E402
    MARKER,
    inject_mutation,
    precheck_no_residue,
    restore_mutation,
)

# --------------------------------------------------------------------------- #
# 注入清单：每项 = (套件名, 目标文件相对路径, 锚点原文, 替换为, 该套件应守住的缺陷)
#
# 选点纪律（三条，缺一则该条目无意义）：
#   ① 锚点必须**唯一命中**（由 inject_mutation 强制，不唯一即抛错中断）；
#   ② 替换必须是**语义劣化**而非语法错误 —— 语法错会让套件崩在 import 阶段，
#      那样"红"证明不了任何事（套件只是没跑起来，不是守住了判据）；
#   ③ 每个锚点对应一条**该套件 docstring 里写明要守的不变量**。
# --------------------------------------------------------------------------- #
CASES = [
    # ---- P0 数据安全：写盘 / 宏保全 ----
    ("write_parts_preserved", "src/monitor_tool/core/macro_patch.py",
     "        with zipfile.ZipFile(path) as z:\n            orig_names = set(z.namelist())",
     "        with zipfile.ZipFile(path) as z:\n            orig_names = set()  # 变异: 部件比对基准清空",
     "openpyxl 往返写盘会静默销毁 drawings/charts/media；写盘前必须比对部件集合"),

    ("save_config_preserves_macro", "src/monitor_tool/core/config_io.py",
     "    _save_xlsm_preserve_macro(wb, path)\n    return upd, appd, cs, cc",
     "    wb.save(path)  # 变异: 绕过宏保全，走裸 openpyxl 写盘\n    return upd, appd, cs, cc",
     "配置写回必须走 zip 原地保全宏，不能用裸 wb.save() 销毁 xl/JDEData.bin"),

    ("macro_lost", "src/monitor_tool/core/template_recog.py",
     "    if _BIN_MACRO in names:\n        return None",
     "    if _BIN_MACRO in names:\n        pass  # 变异: 检出宏缺失却继续往下走（语法合法，语义放行）",
     "运行前必须硬校验 xl/JDEData.bin 存在（Excel 另存会静默剥离宏）"),

    # 【§582 锚点随迁】实现随 §572 拆分搬到 template_patch_ops.py（参数名为 trusted_hashes）。
    ("donor_integrity", "src/monitor_tool/core/template_patch_ops.py",
     '            if trusted_hashes and sha not in trusted_hashes:',
     '            if False:',
     "配置哈希白名单后，命中才注入、未命中即拒绝（宏供应链信任加固）"),

    ("repair_donor_selection", "src/monitor_tool/core/template_patch_ops.py",
     "    usable = [p for p in candidates if _has_macro_bin(p)]",
     "    usable = list(candidates)  # 变异: 跳过「确实含宏」校验（语法合法，回到 mtime 选最新）",
     "宏供体必须逐个校验确实含宏后再选用（原实现只按 mtime 取最新）"),

    # ---- P0 弹窗 / 看门狗：绝不替用户做未授权确认 ----
    ("watcher_session_scope", "src/monitor_tool/wps/wps_window_ui.py",
     "    if hwnd == main_hwnd:\n        return True",
     "    if hwnd == main_hwnd:\n        return True\n    return True  # 变异: 任何窗口都算本会话",
     "看门狗只处理本次会话的弹窗，不得代用户确认同一 WPS 内其它文档的对话框"),

    ("safe_com_op_dismiss", "src/monitor_tool/wps/wps_com.py",
     "            if not _is_com_busy_error(e):",
     "            if _is_com_busy_error(e):  # 变异: 忙/被拒判定反转，重试+清弹窗分支不再执行",
     "COM 忙/被拒时的重试与清弹窗自愈分支必须真正被调用（曾因 NameError 静默失效）"),

    ("alert_audit_trail", "src/monitor_tool/wps/wps_registry.py",
     '    "ERROR_DIALOG_KEYWORDS": ("错误", "失败", "异常", "中止", "中断", "无法", "无效"),',
     '    "ERROR_DIALOG_KEYWORDS": (),  # 变异: 错误类关键字清空（语法合法）',
     "消纳留痕必须把「错误/失败」类弹窗与正常弹窗区分开（错误类进告警、正常类不误报）"),

    # ---- P0 并发 / 占用：写回不得被静默回滚 ----
    ("write_path_guards", "src/monitor_tool/core/config_io.py",
     "    if file_is_locked(path):\n        raise RuntimeError(",
     "    if False and file_is_locked(path):  # 变异: 占用拦截被短路\n        raise RuntimeError(",
     "写回前必须做文件占用检查（否则本次写回被 WPS 内存旧版静默覆写）"),

    # 【§103 行数债轮 · 2026-10-24】锚点文件随定义搬家：`_find_open_workbook`
    #   已从 core/run_core.py 搬到 core/run_session.py（纯搬移）⇒ 注入目标必须同步，
    #   否则「变异锚点出现 0 次」⇒ 注入根本没落地（判红的是脚本自己，不是被守卫的缺陷）。
    # 【§130 轮 LINE-22 重挂 · 2026-10-29】搬完之后函数体**又改过**（2026-10-23 为
    #   「同名不同路径」新增识别 ⇒ 循环里先安全取 `name`、再统一比对），旧锚点那串
    #   `_norm_path(str(w.FullName))` 已不在文件里 ⇒ 这条记录退化成「恒绿」≠「已证」。
    #   现锚取比对那一行（全文件唯一命中），变异把 `==` 翻成 `!=` = 复用判据反转。
    # 【§582 锚点随迁】§578 把 `_find_open_workbook` 搬到 run_session_diag.py，按动态
    #   `_rs()` 解析 run_session 模块（patch 面不变）。
    ("find_open_workbook", "src/monitor_tool/core/run_session_diag.py",
     "            if name is not None and _rs()._norm_path(name) == target:",
     "            if name is not None and _rs()._norm_path(name) != target:  # 变异: 复用判据反转",
     "已打开的工作簿必须复用而非重复 Open（重复 Open 会让看门狗点「是」丢数据）"),

    # ---- P0 结果真实性：不得谎报完成 ----
    # 【锚点更新 · 2026-10-14】原锚点 ``s.last_date < rpt.max_date]`` 是 O2 修复
    # **之前**的旧代码串；O2 改为按表族取基准后该串已不存在，注入必然失败
    # （"变异锚点出现 0 次"）。改用当前代码的语义反转：``<`` → ``<=``。
    ("readback_summary", "src/monitor_tool/core/readback.py",
     "            rpt.behind = [s.name for s in rpt.sheets\n"
     "                          if s.last_date is not None\n"
     "                          and s.last_date < rpt._family_max.get(s.name, s.last_date)]",
     "            rpt.behind = [s.name for s in rpt.sheets\n"
     "                          if s.last_date is not None\n"
     "                          and s.last_date <= rpt._family_max.get(s.name, s.last_date)]  # 变异: 把等于族内最晚的也算落后",
     "落后表识别须精确：只认**严格小于**族内最晚的表（改成 <= 会把已推进到位的表全判成落后 ⇒ 逐轮必误报）"),

    # ---- P0 数据正确性：识别 / 同步 / 追加（2026-10-07 普查扩展轮，锚点逐字验证唯一）----
    # 【§582 锚点随迁】§575 把识别层搬到 random_inject_detect.py。
    ("recognition", "src/monitor_tool/core/random_inject_detect.py",
     '            if "_xlpm.Noise" in formula:',
     '            if "_xlpm.NoiseX" in formula:  # 变异: 参数名识别失配',
     "表结构自动识别必须按参数名解析 let 表（识别错表类=写错地方）"),

    ("save_unify", "src/monitor_tool/core/sheet_sync.py",
     "        if k in managed:",
     "        if True:  # 变异: 未管理开关也被写入",
     "保存路径统一：只写受管开关，未管理项不得动（范围外写入=越权改模板）"),

    ("write_switches_no_overwrite", "src/monitor_tool/core/sheet_sync.py",
     "        maxr = last",
     "        maxr = _last_row(ws, (1,))  # 变异: 追加基准退回仅 A 列末行（历史缺陷形态）",
     "开关追加必须以 B 列末行为基准，不得覆盖既有 NOTE（B 列数据保全）"),

    # 【§582 锚点随迁】§575 把计划/写入后端搬到 random_inject_plan.py。
    ("gui_random", "src/monitor_tool/core/random_inject_plan.py",
     "                        out[sheet][p[0]] = float(v)",
     "                        out[sheet][p[0]] = float(v) + 1.0  # 变异: 读出值整体 +1",
     "随机注入读出值必须与表内参数一致（错值注入=数据污染）"),

    # 【§582 锚点随迁】§572 把 codetext 编解码/转义抽到 template_bin.py。
    ("template_macro", "src/monitor_tool/core/template_bin.py",
     '    s = body.replace("&", "&amp;")',
     '    s = body  # 变异: 跳过 & 转义',
     "宏补丁 codetext 必须转义 & 等字符（JSA/宿主 XML 完整性）"),

    ("comsheet_maxrow_alignment", "src/monitor_tool/core/sheet_sync.py",
     "        return _last_row(self.ws)",
     "        return self.ws.Cells(self.ws.Rows.Count, 1).End(XL_UP).Row  # 变异: 回退仅 A 列末行",
     "COM/openpyxl 双后端末行口径必须对齐（B 列末行，而非 A 列）"),

    # 【§582 锚点随迁】§577 把 PDF 校验搬到 wps_pdf_files.py。
    ("pdf_target_guard", "src/monitor_tool/wps/wps_pdf_files.py",
     '    if not head.startswith(b"%PDF-"):',
     '    if head.startswith(b"%PDF-"):  # 变异: 魔数校验反转',
     "PDF 导出目标必须是真实 PDF（伪造拒绝、旧文件允许覆盖，不得谎报）"),

    # 【§582 锚点随迁】§576 把 _is_dialog 搬到 wps_window_ui.py（主窗口类经 `_ww()` 动态解析）。
    ("wps_main_window_class", "src/monitor_tool/wps/wps_window_ui.py",
     "        if cls in _ww().WPS_MAIN_WINDOW_CLASSES:\n            return False",
     "        if cls not in _ww().WPS_MAIN_WINDOW_CLASSES:\n            return False  # 变异: 主窗口类一票否决反转",
     "主窗口类识别：用户文档窗口不得被判为弹窗（K11 一票否决）"),

    # ---- P0 产物登记：异常也必须带回「已落盘产物」的事实（D3 收口，2026-10-09）----
    # 变异打的是 run_core 统一出口的收口判据：判据一失效，S16 之前的异常又丢载荷，
    # 盘上确有 N 份逐轮 PDF 却在引擎/界面侧报成「没有」。守它的套件是 run_core_fake
    # （test_s12_abort_after_pdfs_carries_payload / test_early_failure_carries_no_payload
    #   两条钉子各管一条路径，故本条目验的是「有产物 → 带载荷」那半）。
    ("run_core_fake", "src/monitor_tool/core/run_core.py",
     "    _payload = result\n    if _payload is None and getattr(ctx.result, \"pdf_files\", None):\n        _payload = ctx.result\n",
     "    _payload = result\n    if _payload is None and False:  # 变异: D3 收口判据被旁路，S16 前异常又丢载荷\n        _payload = ctx.result\n",
     "S16 之前的异常在已有 PDF 落盘时必须带 run_result 载荷（盘上产物不得报成没有）"),

    # ---- TZFIX 未打补丁硬闸（E13 · P1，2026-10-14 升级为硬闸；2026-10-15 补注入点）----
    # 变异打的是 run_core 入口把 check_tzfix_patch 的非空返回从「raise 硬闸」退回
    # 「print 告警」——即 2026-10-14 之前的旧行为。守它的套件是 run_core_fake 的
    # test_s0b_unpatched_macro_rejected_before_start_app（未打补丁模板必须就地拦下、
    # 不启动 WPS；放行则真机会令 WPS 崩溃 + COM 永久阻塞）。
    ("run_core_fake", "src/monitor_tool/core/run_core_prep.py",
     "    _tzfix_warn = check_tzfix_patch(template_path)\n    if _tzfix_warn:\n        raise RuntimeError(_tzfix_warn)",
     "    _tzfix_warn = check_tzfix_patch(template_path)\n    if _tzfix_warn:\n        print(_tzfix_warn)  # 变异: 未打补丁硬闸退回告警（E13 旧行为）",
     "未打补丁模板必须在入口就地拦下（raise），绝不退化为告警后放行（E13：放行=WPS 崩溃）"),
]

# 已登记的等价名（套件名 -> 同义注入目标），便于 --only 用短名查。
_ALIAS = {
    "write_parts": "write_parts_preserved",
    "macro_lost": "macro_lost",
    "get_wps_pids": "get_wps_pids",   # 占位，见 _P0_EXTRA
}

# 额外条目：K10 PID 归属校验（Excel 进程不得被纳入看门狗作用域）。
# 单列是因为它的注入点与上面几条共用文件，但**必须独立跑**：
# 锚点不同、若与 wps_window 的其他注入同批会被残留扫描拦下（一次只注入一处）。
# 锚点选 K10 主准入闸（非 WPS 映像名 → rejected），2026-10-07 普查实测判红。
# 原锚点（K11 shell 分支 `if spid and _is_wps_pid(...)` → `if spid:`）注入后套件
# 仍全绿 —— 该分支的「shell pid 也须过映像名校验」这条次级不变量套件目前没有
# 断言，属已知残留观察项；待给 test_get_wps_pids 补 shell_pids 组成断言后再纳。
_P0_EXTRA = [
    ("get_wps_pids", "src/monitor_tool/wps/wps_window.py",
     "        if not _is_wps_pid(pid, ref_image):",
     "        if _is_wps_pid(pid, ref_image):  # 变异: K10 准入反转，Excel PID 被收进看门狗集合",
     "PID 必须校验映像名归属（本机装有 Excel 时不得跨应用点击用户窗口）"),

    # ---- 2026-10-14 修复轮四项（独立验收补齐）------------------------------
    # 这四项此前只存在于一次性脚本里，仓内判别力工具**零覆盖** —— 其中 O2
    # 的守卫本身复制被测逻辑、对生产零判别力，正是在这次补齐后才暴露。
    # 【§582 锚点随迁】§572 把 verify/关系判定搬到 template_patch_ops.py。
    ("macro_rel_guard", "src/monitor_tool/core/template_patch_ops.py",
     '            rep["has_rels_rid"] = _has_macro_relationship(rl)',
     '            rep["has_rels_rid"] = "rIdJDEData" in rl  # 变异: 退回只认 rIdJDEData',
     "WPS 认的是 jdeExtension；判据须接受任一指向 JDEData.bin 的关系（只认 rIdJDEData ⇒ 用户模板常态被判「宏不完整」且点修补也修不好）"),

    # 【§130 轮 LINE-22 重挂 · 2026-10-29】2026-10-21 的 P7-3 方向② 给这条早退条件
    #   **又加了第四项** `_needs_step_refresh` ⇒ 旧锚（只含三项的那行）0 命中 ⇒ 注入
    #   根本没落地，记录只是"没报错"而不是"守住了"。现锚取**整行**（唯一命中），
    #   变异只摘掉 `not needs_rels` 这一项 ⇒ 正对 O1 立的不变量，别的分支不受影响。
    ("macro_rel_guard", "src/monitor_tool/core/template_patch.py",
     "    if not needs_inject and not needs_patch and not needs_rels and not _needs_step_refresh:",
     "    if not needs_inject and not needs_patch and not _needs_step_refresh:  # 变异: 早退漏掉「关系缺失」",
     "repair 早退必须把「宏关系缺失」算作需要修复（C 型 = 已打补丁但关系被剥离，正是 WPS 每次保存后的用户常态）"),

    ("readback_family_guard", "src/monitor_tool/core/readback.py",
     "            rpt.behind = [s.name for s in rpt.sheets\n"
     "                          if s.last_date is not None\n"
     "                          and s.last_date < rpt._family_max.get(s.name, s.last_date)]",
     "            rpt.behind = [s.name for s in rpt.sheets\n"
     "                          if s.last_date is not None and s.last_date < rpt.max_date]  # 变异: 退回跨表最晚基准",
     "behind 必须按表族（同起始日期）比较（真实模板各表起始日期本就不同 ⇒ 退回跨表基准会让逐轮每轮都误报「漏写」）"),

    ("resolve_macro_entry", "src/monitor_tool/core/template_macro_checks.py",
     "    if preferred and preferred in _zero_arg_funcs(bin_text):",
     "    if preferred and (f\"function {preferred}(\" in bin_text):  # 变异: 不看参数表",
     "app.Run 只能调零参函数；带参内部 API 不得被原样放行（否则静默无效 ⇒ 显示完成但零产出）"),

    # 【§130 轮 LINE-22 重挂 · 2026-10-29】§103 行数债轮把 `_diagnose_open_failure`
    #   连同会话生命周期搬进 core/run_session.py，本条锚却还写在 core/run_core.py
    #   ⇒ 0 命中 = 注入从未发生（套件文件里明写「把诊断恒返回 None ⇒ 用例①立即判红」，
    #   但那条判别力此前**从没被真验过**）。现锚取僵尸判据段入口 `healthy = False`
    #   （唯一命中），变异紧随其后 `return None` = 恒不判僵尸；DISP_E 取证分支在它
    #   **之前** ⇒ 只有用例①红，不掺别的原因（归因干净）。
    # 【§582 锚点随迁】§578 把开簿诊断搬到 run_session_diag.py。
    ("zombie_diagnose", "src/monitor_tool/core/run_session_diag.py",
     "    healthy = False",
     "    healthy = False\n    return None                   # 变异: 恒不判僵尸",
     "Dispatch 连上无窗口残留 WPS 时必须给出「结束残留进程」的可执行归因，不得沿用「文件被占用/损坏/无权限」这类与真相无关的报错"),

    # ---- §350 扩面（2026-11-19）：三条此前未被总审计覆盖的安全/数据判据 ----
    #   每条都先经一次性探针实证「基线绿 ⇒ 注入红 ⇒ 还原绿」三态，工作树零残留，
    #   再落为永久 case（报告 §五.2：总审计是抽查，新增守卫优先自身文件 selftest；
    #   这里补的是总审计这条抽查通道此前完全没覆盖的高价值面）。
    # 【§582 锚点随迁】§570 把 `_round_pdf_name` 搬到 run_rounds_pure.py。
    ("run_core_pdf_name", "src/monitor_tool/core/run_rounds_pure.py",
     "    date_ok = bool(appended_date\n                   and _DATE_RE.fullmatch(str(appended_date).strip()))",
     "    date_ok = bool(appended_date\n                   and _DATE_RE.search(str(appended_date).strip()))  # 变异: 白名单 fullmatch 退化为局部匹配",
     "逐轮 PDF 名对宏返回的日期串必须做**全串**白名单；fullmatch→search 会让 '2026-09-01/../../x' 局部命中 ⇒ 危险串拼进文件名（路径穿越）"),

    ("date_plan", "src/monitor_tool/core/date_plan.py",
     "    if not (_MO_RANGE[0] <= mo <= _MO_RANGE[1] and _DAY_RANGE[0] <= d <= _DAY_RANGE[1]):\n        return None, False",
     "    if False:\n        return None, False  # 变异: 月/日范围校验恒通过",
     "日期清单解析必须按 _MO_RANGE/_DAY_RANGE 拒非法月日（四份实现同口径）；去掉范围闸会让 13 月 45 日进入生成链"),

    ("rerun_period", "src/monitor_tool/core/rerun_period.py",
     '    if not snapshot_path_is_valid(template_path, snapshot):\n        raise RuntimeError("重跑快照不可信（不在本汇总表的备份目录内）：%s" % snapshot)',
     '    if False:\n        raise RuntimeError("重跑快照不可信（不在本汇总表的备份目录内）：%s" % snapshot)  # 变异: 快照路径校验恒通过',
     "重跑恢复前必须校验快照在本汇总表的备份目录内（防路径穿越读错文件）；去掉校验会让伪造快照被当成可信来源覆盖数据"),

    # ---- §351 扩面第二批（2026-11-19）：备份列表顺序（数据可恢复性的前提）----
    ("backup_behavior", "src/monitor_tool/core/backup.py",
     "    out.sort(key=lambda p: os.path.basename(p), reverse=True)",
     "    out.sort(key=os.path.getmtime, reverse=True)  # 变异: 按 mtime 排（copy2 会让 mtime=复制时刻）",
     "备份列表必须按**文件名**倒序（文件名含时间戳），不能用 mtime——备份是 copy2 复制的、mtime 会被改成复制时刻 ⇒ 按 mtime 排会给出错误的新旧序"),

    # ---- §353 扩面第三批（2026-11-19）：表结构画像（追加列避让 / 分析区边界）----
    #   第二条曾"注入后仍全绿"⇒ 查出套件缺「日期列与分析区表头之间有空列」的用例，
    #   已补 test_analysis_boundary_skips_empty_header_cells 后才判红（真实覆盖缺口，非恒真）。
    ("sheet_profile", "src/monitor_tool/core/sheet_profile.py",
     "    if not _is_empty(snap.value(1, cand)) or snap.is_merged(1, cand):",
     "    if False:  # 变异: 追加列不再避让已占用/合并格",
     "追加列位置必须避让「已占用或合并」的格，否则自动填充会覆盖已有表头/数据（绝不覆盖是硬约束）"),

    ("sheet_profile", "src/monitor_tool/core/sheet_profile.py",
     "        if not _is_empty(v) and not is_date_cell(v):",
     "        if not is_date_cell(v):  # 变异: 空单元格也算分析区边界",
     "分析区边界必须是「非空且非日期」的列；把空表头也算边界会让边界左移到空列（§353 补用例钉住）"),
]

_ALL_CASES = CASES + _P0_EXTRA


def check_anchor_freshness(cases=None, root=None):
    """只读预检：所有注入条目的目标文件存在、锚点原文唯一命中（不注入、不改文件）。

    §582 的教训：模块拆分搬走实现后，本清单的锚点会退化成 0 命中，但只有夜间
    `guard-discrimination` 才会暴露（本地 `dev.py guards` 不含本工具）。主套件的
    `test_gate_coverage.py` 会调用本函数，把「锚点随拆分迁移」提前到每次 push 轮。
    """
    base = root or _ROOT
    items = _ALL_CASES if cases is None else list(cases)
    if not items:
        return ["CASES 为空：锚点预检失去判别力"]
    problems = []
    for name, rel, old, new, _inv in items:
        path = os.path.join(base, rel)
        if not os.path.isfile(path):
            problems.append("%s: 目标文件不存在：%s" % (name, rel))
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as exc:
            problems.append("%s: 读取失败 %s：%r" % (name, rel, exc))
            continue
        hits = text.count(old)
        if hits != 1:
            problems.append("%s: 锚点命中 %d 次（期望 1）@ %s：%r" % (name, hits, rel, old[:80]))
        if old == new:
            problems.append("%s: 替换串与锚点相同 @ %s" % (name, rel))
    return problems

# --------------------------------------------------------------------------- #
# 强制还原：无论正常结束、异常还是 Ctrl-C，都不留变异残留
# --------------------------------------------------------------------------- #
_PENDING: list[tuple[str, bytes]] = []


def _force_restore_all() -> None:
    while _PENDING:
        path, blob = _PENDING.pop()
        try:
            restore_mutation(path, blob)
        except Exception as exc:                      # noqa: BLE001
            print("  [FATAL] 还原失败 %s：%s" % (path, exc))
            print("          工作区可能残留 %s 标记，请手工核对！" % MARKER)


atexit.register(_force_restore_all)


def run_suite(script: str) -> tuple[bool, str]:
    """跑一个套件，返回 (是否判红, 摘要)。与总入口同口径：退出码非 0 即红。"""
    path = os.path.join(_HERE, script)
    if not os.path.exists(path):
        return False, "套件文件不存在"
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([
        os.path.join(_ROOT, "src"), _ROOT, os.path.join(_ROOT, "tools"),
        env.get("PYTHONPATH", ""),
    ]).strip(os.pathsep)
    try:
        proc = subprocess.run(
            [sys.executable, path], cwd=_ROOT, capture_output=True, text=True,
            env=env, timeout=300, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return False, "超时 300s"
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode != 0:
        tail = [ln for ln in out.splitlines() if ln.strip()][-3:]
        return True, "rc=%d | %s" % (proc.returncode, " / ".join(tail)[:180])
    return False, "rc=0（未判红）"


def audit_one(name: str, rel: str, old: str, new: str, invariant: str) -> tuple[bool, str]:
    """注入一处缺陷 → 跑套件 → 还原 → 返回 (是否判红, 详情)。"""
    path = os.path.join(_ROOT, rel)
    if not os.path.exists(path):
        return False, "目标文件不存在：%s" % rel
    # 显式补 MARKER：inject_mutation 仅在 new=None 时自动追加，而本脚本的替换串
    # 都自带「变异:」注释。标记是"变异确已落盘"的唯一证据（残留扫描据此兜底），
    # 缺了它就可能出现"注入没生效却跑出一片 PASS"的假绿。
    marked = new if MARKER in new else "%s  # %s" % (new, MARKER)
    try:
        blob = inject_mutation(path, old, marked)
    except (RuntimeError, AssertionError) as exc:
        return False, "注入失败（锚点不唯一/已含残留/标记未写入）：%s" % str(exc)[:120]
    _PENDING.append((path, blob))
    try:
        red, detail = run_suite("test_%s.py" % name)
    finally:
        p, b = _PENDING.pop()
        restore_mutation(p, b)
    return red, detail


def main(argv: list[str]) -> int:
    args = list(argv)
    if "--list" in args:
        print("可注入条目（%d 条）：" % len(_ALL_CASES))
        for name, rel, _o, _n, inv in _ALL_CASES:
            print("  %-32s %s" % (name, rel))
            print("      守：%s" % inv)
        return 0

    residue = precheck_no_residue([os.path.join(_ROOT, "src", "monitor_tool"), _HERE])
    if residue:
        print("[FATAL] 检测到变异残留 %s，拒绝执行：%s" % (MARKER, residue))
        print("         请先手工还原再运行。")
        return 2

    only = None
    for i, a in enumerate(args):
        if a.startswith("--only="):
            only = a.split("=", 1)[1]
        elif a == "--only" and i + 1 < len(args):
            # 【§130 轮 · 2026-10-29】本文件开头的手跑示例写的是**空格**形态
            #   （`--only macro_lost`），而旧解析只认 `--only=` ⇒ 照示例敲会被**静默**
            #   当成"没指定单项"，于是跑成全量 27 条（≈2 分钟）还以为只跑了一条。
            #   注释与事实不符 ⇒ 让**两种形态都成立**（比改文档更实在）。
            only = args[i + 1]
    cases = _ALL_CASES
    if only:
        cases = [c for c in _ALL_CASES
                 if only in (c[0], _ALIAS.get(c[0], ""), c[0].split("_")[0])]
        if not cases:
            print("[FATAL] --only %s 未匹配任何条目；用 --list 看清单" % only)
            return 2

    print("=" * 100)
    print("守卫判别力普查 · 逐个注入缺陷，验证 P0 套件会红（%d 条）" % len(cases))
    print("=" * 100)
    rows = []
    t0 = time.time()
    for name, rel, old, new, invariant in cases:
        red, detail = audit_one(name, rel, old, new, invariant)
        rows.append((name, rel, red, detail, invariant))
        print("  [%s] %-30s %s" % ("✔" if red else "✘", name, detail))

    # ---- 汇总表 ----
    print()
    print("=" * 100)
    print("%-30s %-46s %-8s %s" % ("套件", "注入点", "是否判红", "详情"))
    print("-" * 100)
    for name, rel, red, detail, _inv in rows:
        print("%-30s %-46s %-8s %s"
              % (name, os.path.basename(rel), "✔ 是" if red else "✘ 否", detail))
    good = sum(1 for r in rows if r[2])
    print("-" * 100)
    print("判别力已证 %d / %d　（耗时 %.1fs）" % (good, len(rows), time.time() - t0))
    if good < len(rows):
        print()
        print("⚠ 以下套件注入缺陷后仍全绿 —— 属恒真断言或守的不是这条不变量：")
        for name, rel, red, detail, inv in rows:
            if not red:
                print("  · %-30s 应守：%s" % (name, inv))
        print()
        print("  这不代表套件无价值（它可能守的是别的不变量），但**这条**不变量没有它。")
        print("  修法二选一：① 给套件补断言；② 若该不变量已由别处守住，")
        print("  则在本文件里改锚点指向真正的守点，不要留一条恒绿记录。")
    print("=" * 100)

    # ---- 收尾：零残留（双保险：atexit + 显式）----
    _force_restore_all()
    left = precheck_no_residue([os.path.join(_ROOT, "src", "monitor_tool"), _HERE])
    if left:
        print("[FATAL] 结束时仍有残留：%s" % left)
        return 2
    print("收尾检查：工作区零 %s 残留 ✔" % MARKER)
    return 0 if good == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
