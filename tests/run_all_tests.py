# -*- coding: utf-8 -*-
"""统一测试入口：一次性跑完全部测试套件并汇总。

项目此前有三个独立测试文件、无统一入口，需分别记忆命令。本脚本汇总执行：

  1. tests/test_template_macro.py  —— 宏补丁回归（T7/T8/T9 等）
  2. tests/test_run_core_pure.py   —— 纯函数真断言
  3. tests/test_run_core_fake.py   —— 主链路行为测试（fake 注入，无需 WPS）
  4. tests/test_gui_logic.py       —— GUI 纯逻辑 + run_core 结构守卫（需 tkinter）

全套 **无需 WPS / 无需人工判读**，可在 CI 或本地一键运行。

【2026-08-31】SUITES 曾长期漏收 test_gui_logic.py，导致该文件崩溃期间
总入口仍报「全部 N 个套件通过」——**假 ALL PASS**。为杜绝复发，判定采用双通道：
既看退出码，也解析输出里的「N PASS / M FAIL」，任一通道判红即红。
注意：真实 WPS COM 端到端（verify_irregular/dup/rename/rounds/随机注入等价 5 个
verify_*.py）耗时较长（约 0.5~3 分钟/个）且依赖本机 WPS，**默认不在本入口内**，
需 --with-e2e 启用。（旧诊断脚本 _diag_com.py 已归档至 archive/一次性脚本_20260906/）

运行： py -3 tests/run_all_tests.py
       py -3 tests/run_all_tests.py --with-e2e    # 追加真实 WPS COM 端到端（慢，需装 WPS）
       py -3 tests/run_all_tests.py --with-pack   # 追加打包产物校验（需 dist/*.exe）
       py -3 tests/run_all_tests.py --with-e2e --with-pack
       py -3 tests/run_all_tests.py --only-scripts=a.py,b.py
                                       # 选跑（W1-7）：只跑 SUITES 里的这几支；
                                       # 由 ``dev.py test --affected`` 派生，**不是全量**
退出码：0 = 全部通过；1 = 有失败；2 = 守卫拒绝执行（变异残留 / 孤儿套件）

【2026-09-02 全检 P1-2】此前 tests/verify_*.py 共 5 个脚本既不在 SUITES 里、
也不被孤儿闸门扫描（闸门只认 test_ 前缀）→ **既没跑也没人管**，静默腐烂：
真实 WPS 路径长期无回归、打包产物校验只在手敲时才生效。
现拆成 E2E_SUITES（需 WPS）与 PACK_SUITES（需 exe）两组，用开关显式启用，
并把 verify_ 前缀一并纳入孤儿扫描——新增脚本必须注册或显式声明否决。
【2026-10-06（C 项落地）】新增 --with-web：追加 Web 后端契约（pytest
web/backend/tests，经工程 venv 解释器）——「一键全绿」自此覆盖主交付路径
（Flask 后端）。venv 缺失时**判 FAIL**（显式请求的检查绝不静默跳过）。
"""
import hashlib
import io
import os
import re
import subprocess
import sys
import tempfile
import time

# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，
# 打印 "↔/⇒/✓" 这类字符会 UnicodeEncodeError ⇒ **主入口自己崩在打印上**
# （实测：`py -3 tests/run_all_tests.py` 在 cp936 控制台直接崩，退出码 1，
#   崩点还发生在"汇总 tools 说明"那一段 ⇒ 看起来像"套件挂了"，实则是编码问题）。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    for _st in (sys.stdout, sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

_HERE = os.path.dirname(os.path.abspath(__file__))

def _guard_registry_entries() -> dict:
    """守卫登记条目（**由 `tools/_guards.toml` 派生**）。

    单一事实源在注册表（声明式），本函数只负责读它 ——
    详见 `tools/_guards.toml` 头部与 `tools/_verify_guard_registry.py`（元守卫）。
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "_guard_registry", os.path.join(_ROOT, "tools", "_guard_registry.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.guard_entries()
_ROOT = os.path.dirname(_HERE)

# 变异测试安全前置：带着 MUTATION-TEST 残留跑全套 = 最危险的假绿（2026-09-01 教训）。
# 复用 tests/_mutation.py 的扫描逻辑；该文件在 tests 下，直接可 import。
try:
    from _mutation import MARKER as _MUTATION_MARKER
    from _mutation import precheck_no_residue as _precheck_no_residue
except ImportError:  # 允许以不同 cwd 运行时回退
    sys.path.insert(0, _HERE)
    from _mutation import MARKER as _MUTATION_MARKER
    from _mutation import precheck_no_residue as _precheck_no_residue

# 逐套件结果的**格式单一事实源**（写侧 = 本文件，读侧 = tools/_write_e2e_evidence.py）。
# ⚠ 两侧各写一份 ⇒ 改一处漏一处没有告警（§86 轮 F3「COM 展平双份实现」同型教训）。
try:
    from _run_records import (
        RUN_RECORDS_ARCHIVE_REL,
        RUN_RECORDS_REL,
        archive_run_records,
        build_rows,
        new_identity,
        write_run_records,
    )
except ImportError:  # 允许以不同 cwd 运行时回退
    sys.path.insert(0, _HERE)
    from _run_records import (
        RUN_RECORDS_ARCHIVE_REL,
        RUN_RECORDS_REL,
        archive_run_records,
        build_rows,
        new_identity,
        write_run_records,
    )

# 真机批次**互斥锁**（Windows 文件锁；进程崩溃时由 OS 自动释放 ⇒ 不会留
# "锁还在、人已死"的坑）。⚠ 只依赖标准库（msvcrt），导入无副作用。
try:
    from _batch_lock import BatchLock, BatchLockError
except ImportError:  # 允许以不同 cwd 运行时回退
    sys.path.insert(0, _HERE)
    from _batch_lock import BatchLock, BatchLockError

SUITES = [
    # 2026-12-27 §530 A-37 WP-04：openpyxl 建树路径的 XML 实体加固——默认环境与回落环境
    # （缺 defusedxml，或被 OPENPYXL_DEFUSEDXML 关掉）各经生产入口（台账导入吃上传字节）
    # 喂外部实体与实体放大：外部实体和 10⁷ 倍放大必须被拒、正常工作簿照旧能读；
    # 载荷自带「活」自证（换一个会解析外部实体的解析器，诱饵就真的出来）。
    ("XML实体加固(三环境·五载荷)", "test_xml_entity_hardening.py", 300),
    # 2026-11-08 §274 天气文本口径：码表 / 描述归一 / 风向收回 src，并与宏逐条对账。
    ("天气文本口径(码表·风向·归一)", "test_weather_text.py", 10),
    # 2026-11-08 §273 日期清单解析：四份实现（宏 / 配置校验 / 提示条 / 导入）收成一份。
    # §393：12 → 15（区间闭区间边界 2 条 + `_build` 进位标志 1 条；变异扩面逼出来的缺口）
    ("日期清单解析(单一实现)", "test_date_plan.py", 15),
    # 2026-11-08 §272 表结构画像：宏 MF_DetectSheet 的九步搬成纯函数（离线可判）。
    ("表结构画像(结构检测纯函数)", "test_sheet_profile.py", 16),
    # 2026-11-26 §417 逐测点参数扫描：`point_scan` 的扫描主干（选表 / 合并判据 /
    # 最小行数 / 单位来源 / LET 参数合并 / mtime 缓存）此前**零判据**，
    # 算子级变异首跑 10/41 ⇒ 本套件把它补到 37/41（余 4 条：1 等价 + 3 不可达）。
    ("逐测点参数扫描(§417)", "test_point_scan.py", 11),
    # 2026-10-22 模板模块补全 + 时程图源行：纯 zip 手术（openpyxl 存盘会丢 40 个 chart）
    # ⇒ 判据钉在「部件零丢失 / 补全真落盘 / 外链序号动态取自 externalLinks」。
    ("模板模块补全与时程源行", "test_module_autofill.py", 90),
    # 2026-10-23 天气表激活与回写：跑宏前激活天气表（宏的天气步取 app.ActiveSheet）
    # + 天气回写按内容指纹认表 + COM 1×N 形状回归。判据全为行为级（激活次数、
    # 落盘值、留痕文本），不看源码字面（ADR-6）。
    ("天气表激活与回写", "test_weather_sync.py", 60),
    ("天气缓存失败条目边界", "test_weather_cache_edges.py", 60),
    ("天气取数日期对齐(A-17)", "test_weather_date_align.py", 60),
    # 2026-10-23 「测试统一用南京」口径守卫：夹具城市必须是南京（数据级：读
    # data/ 下的**真实城市格**）+ 构建脚本产出城市（行为级：真跑脚本看产物）
    # + 缺省常量。判据不 grep 源码（ADR-6），且自带「打坏必红」自检。
    ("天气城市统一南京", "test_weather_city_nanjing.py", 120),
    # 2026-10-17 P2-2 第二阶段：写入流水代理（纯 CPU，毫秒级；尚未接入快照，见 TODO R7）
    ("工作表写入流水代理", "test_recording_proxy.py", 60),
    # 2026-10-17 P2-2 第一阶段：真机路径的行为快照（秒级反馈环，供 _run/_run_rounds 拆分）
    ("运行行为快照", "test_run_snapshot.py", 120),
    # 2026-10-17 P1-1：性能预算基线（纯 stdlib，毫秒级；Store 的真实基线在契约套件）
    ("性能预算基线", "test_perf_budget.py", 60),
    # 2026-10-17 P0-1：结构化日志字段 + 阶段耗时 + 崩溃转储（纯 CPU，秒级）
    ("结构化日志与崩溃转储", "test_log_structured.py", 60),
    ("宏补丁回归", "test_template_macro.py", 180),
    ("纯函数真断言", "test_run_core_pure.py", 120),
    ("逐轮PDF文件名(路径穿越白名单)", "test_run_core_pdf_name.py", 60),
    ("主链路行为(fake)", "test_run_core_fake.py", 180),
    ("GUI逻辑与结构守卫", "test_gui_logic.py", 180),
    ("全模块导入冒烟", "test_import_smoke.py", 120),
    ("批量追加(实证)", "test_append_batch.py", 300),
    ("插入列公式平移", "test_append_calc.py", 300),
    ("批量函数位序", "test_batch_func.py", 300),
    ("GUI美化冒烟", "test_gui_beautify.py", 180),
    # 2026-09-17 新增：布局溢出守卫。修前实测默认窗口「③ 运行参数」区需求
    # 1195px > 可用 961px（右侧 4 个控件被裁出可视区、点不到）；最小窗口下
    # 「① 数据源」区 912px > 781px（「恢复默认…」按钮被裁）。
    # headless 冒烟只测"控件存在且不崩"，测不到"控件是否落在可视区内"，故独立成套件。
    # 内置判别力自检：注入人为超宽区块必须被检出，防止断言恒真（假绿）。
    ("布局溢出守卫", "test_ui_layout_overflow.py", 180),
    ("日志重定向器行为", "test_log_redirect.py", 60),
    ("日志收敛路径覆盖", "test_logging_convergence.py", 60),
    ("随机注入与宏保全", "test_gui_random.py", 300),
    # 2026-09-26 新增（ADR-1 残留项背书）：`save_full_config` 的配置部分走 openpyxl
    # 是 ADR-1 里「已知、可接受」的残留，但此前**没有任何闸门盯住这条业务路径本身**
    # —— 既有守卫测的都是底层 `_save_xlsm_preserve_macro`，即「函数对了」，
    # 而非「这条路径对了」。一旦有人在 save_full_config 内绕过保全改回 `wb.save()`，
    # openpyxl 会重建整个 OOXML 包、静默销毁宏容器，而底层守卫仍然全绿。
    # 本套件直接调用 save_full_config 断言：宏容器仍在 + 配置真的写进去 + 开关正确；
    # 并带 S1 判别力自检（把保全换成裸 wb.save() 后必须判红），防断言恒真。
    ("配置写宏保全(ADR-1背书)", "test_save_config_preserves_macro.py", 180),
    # 2026-09-26 新增（ADR-6 批次1）：备份/恢复守卫从「源码形状」迁移为「行为」——
    # 原 test_gui_logic 里的三条字面断言（verb 签名 / 撤销调用点措辞 / _list_backups
    # 签名）删除，改由本套件以**运行时真值**覆盖：list_backups 只认受管备份且按文件名
    # 倒序（mtime 反序夹具内置判别力）、restore_from_backup 真实恢复且 preBackup 落盘、
    # GUI verb 双向对拍（文案真实随 verb 变化）+ signature 反射。
    # 迁移依据与新旧判别力对照见 docs/ADR-6_结构守卫迁移为行为守卫.md §3。
    ("备份恢复行为守卫(ADR-6批次1)", "test_backup_behavior.py", 120),
    # 2026-10-24 §96 新增：「重跑某一期」的**行为级**守卫（纯 CPU，毫秒级）。
    # 判据钉在行为上：计划算对（回到第 N 期之前的快照 + 重跑该期及其后续）、
    # 快照真落盘、运行前恢复**先关 WPS 再覆盖文件**、有未保存改动 ⇒ 拒绝且**不动数据**、
    # 快照路径不在备份目录内 ⇒ 拒绝（防路径穿越）、文案诚实（无可重跑时明说，
    # 恢复前备份没生成时不许说「可再撤销」）。**读不到 ≠ 可以重跑**这条也钉住。
    ("重跑某一期(行为级)", "test_rerun_period.py", 120),
    # 2026-10-22 新增：core/backup.py 的**数据安全路径**补测。
    # 覆盖率口径诚实化后实测该文件只有 61.24%，缺口恰好落在**最要命的语义**上：
    # 恢复（restore_from_backup）/ 撤销（undo_last_append）/ 摘要（describe_backup、
    # backup_info）/「汇总表被占用时拒绝恢复」这道防数据丢失闸门 —— 全部零覆盖。
    # 本轮同时查出并修掉三处**真实缺陷**（不是补覆盖率，是补出来的）：
    #   ① 桌面端**说谎**：恢复前的自动备份没生成，却仍弹「当前版本已额外备份，可再次撤销回到」；
    #   ② 桌面时间轴只认生产**从不产出**的 ``.预操作_`` 标记 ⇒ 真实的预运行快照
    #      在时间轴上显示「**时间未知**」⇒ 用户无法按时间挑备份；
    #   ③ 预运行快照的「来源文件」显示成整串文件名（不是来源文件名）。
    # 判别力：6 处**变异实证**（打坏必红 ⇒ 还原复绿），含"把 sourceName 改成带扩展名"
    # 这条 —— 它会让 Web 端的 sameSource 恒为 False（每份备份都被标成「来源不同」）。
    ("备份数据安全路径(2026-10-22)", "test_backup_restore_safety.py", 120),
    # 2026-09-26 新增（ADR-6 批次4）：偏好持久化从 getsource 字面断言迁移为**真实调用**
    # （monkeypatch SETTINGS_PATH 到临时目录）：写读回一致 / 无 .tmp 残留（原子性直接
    # 证据）/ PII 折叠往返（磁盘字节不含用户目录）/ 损坏注入→空配置+告警+.corrupt 备份 /
    # save 失败告警且不抛断主流程。替换 test_gui_logic 原 test_settings_atomic_write。
    ("偏好持久化行为守卫(ADR-6批次4)", "test_settings_behavior.py", 90),
    ("表结构自动识别", "test_recognition.py", 300),
    # 2026-09-17 新增（#61-b）：识别层在「普通加载」与「read_only=True 加载」下操作相关结果
    # 必须字节等价。含 ~18s 只读路径（每表多遍 wb[s]/ws[cell] 访问致只读重解析，实测数百倍慢）；
    # 锁定不变量防止未来误翻 _do_load 只读开关时静默破坏操作相关识别。
    ("识别层只读字节等价(#61-b)", "test_recognition_readonly_equivalence.py", 120),
    # 2026-10-18 P8-1：识别层 COM 批量读（Range.Value2）与逐格读（.Cells）语义等价。
    # 批量读是纯优化（实测 69×），但读错不抛异常 —— 只会让指纹少几条 ⇒ 数据表清单少一张
    # ⇒ 对账假绿。本套件用「有 Range / 只有 Cells」两套 fake 驱动同一批**生产函数**逐字比对，
    # 另含 COM 返回形状矩阵与"批量读失败必须回退逐格"两组判据。判别力 5/5（见提交说明）。
    ("识别层批量读等价(P8-1)", "test_template_recog_bulk.py", 60),
    ("保存路径统一", "test_save_unify.py", 300),
    ("UIA降级守卫", "test_uia_fallback.py", 120),
    ("COM末行口径对齐", "test_comsheet_maxrow_alignment.py", 120),
    ("开关追加不覆盖B列", "test_write_switches_no_overwrite.py", 120),
    ("弹窗关键字守卫", "test_dialog_keywords.py", 120),
    # 2026-09-02 新增：锁定「启动 WPS 失败」的归因文案（Excel/LibreOffice 无法执行
    # 模板内嵌的 WPS 专有 JSA 宏，属硬阻断，必须给用户明确归因而非笼统提示）。
    ("启动失败归因提示", "test_start_failure_hint.py", 120),
    # 2026-09-05 未覆盖维度加强：便携版/未注册 ProgID 的 WPS 启动兜底。
    # Dispatch 全部失败（便携版常见）的最后兜底——探测本机 WPS exe 并启动使其
    # 自注册 ProgID 后重试，避免直接报「无法启动 WPS」而实际装了 WPS。
    ("便携WPS启动兜底", "test_start_app_portable_fallback.py", 120),
    # 2026-09-02 新增：P0 数据丢失防护专项（_find_open_workbook 此前零测试覆盖，
    # 重复 Open 会让看门狗自动点「是」丢弃用户未保存的修改）。
    ("已打开工作簿复用", "test_find_open_workbook.py", 120),
    # 2026-09-02 新增：K8「弹窗消纳留痕」——消纳保不挂死 + 留痕消除假成功。
    ("弹窗消纳留痕(K8)", "test_alert_audit_trail.py", 120),
    # 2026-09-02 新增：K10「PID 归属校验」——本机装有 Excel，文件名子串匹配
    # 会把 Excel 的 PID 收进看门狗集合，导致跨应用点击用户窗口。
    ("PID归属校验(K10)", "test_get_wps_pids.py", 120),
    # 2026-09-02 新增：K11「主窗口类识别」——既防误点用户文档窗口，
    # 又让看门狗覆盖真正承载 UI/弹窗的 WPS 外壳进程（真机实测得出）。
    ("主窗口类识别(K11)", "test_wps_main_window_class.py", 120),
    # 2026-09-02 新增：K12「运行前宏丢失硬校验」——Excel 另存会静默剥离
    # xl/JDEData.bin，此前 run_core 完全不察觉，用户只看到一个无关的报错。
    # 套件重点钉死「防误报边界」：非 xlsm 一律放行，绝不能打挂 fake 套件。
    ("宏丢失硬校验(K12)", "test_macro_lost.py", 120),
    # 2026-09-02 全检 P0-D 新增：_safe_com_op 的「清弹窗」分支回归。
    # 此前 COMPLETION_DIALOG_TITLES 漏导入 → NameError 被 except: pass 吞掉，
    # 该函数唯一的自愈手段静默失效，5 次重试退化为空等。
    ("COM重试清弹窗(P0-D)", "test_safe_com_op_dismiss.py", 120),
    # 【W0-3 · 2026-10-30】生产 COM 超时护栏（R-1）的单元层判据：超时 ⇒ 抛
    # ComCallTimeout + 标记 wedged + 后续调用**短路**（不再触达 WPS）；
    # 接线点不得把超时降级成"重试"或"宏失败后继续 Save"。全部假对象，不碰 WPS。
    # 真机侧另有 verify_com_guard.py（E2E 组）：证明封送/超时在真实 WPS 上成立。
    ("生产COM超时护栏(W0-3)", "test_com_guard.py", 120),
    # 【§381】M1-a 路径1 job_tree 的 pytest 侧单测。§375 落地时只靠 `--selftest`，
    # 而自检跑在 `__main__` 路径上、不算 pytest 覆盖 ⇒ CI 增量覆盖率 17.82%（< 90%）判红。
    # 本套件用假 win32 覆盖 CSV/PS 解析、双来源交叉核对四条 fail-closed 分支、flag 真值表
    # 与 kill 链（建 Job → 逐 assign → 核成员 → 关句柄），全程不碰真 WPS、不 kill 任何进程。
    ("M1-a 进程树 Job 管控(job_tree)", "test_job_tree.py", 120),
    # 【2026-10-22】覆盖率口径诚实化后的补测：把真机段（wps_com）从覆盖率**分母**
    # 里放回后，实测该文件真实覆盖率只有 48.86%，缺口集中在
    # ① `_to_date`（**序列号**形态 —— COM 读回来的真实形态 —— 完全没测）
    # ② `_get_query_date`（天气表 → 查询日期 = PDF 封面期号的来源，**整个函数零覆盖**）
    # ③ `_safe_com_op` 的**重试耗尽**与防御分支。
    # 全部用假对象，不碰真机 WPS。
    ("真机段日期与查询日期语义", "test_wps_com_date_query.py", 120),
    # 【2026-10-22】同上：ADR-7 冻结层（app_helpers）实测只有 52.38%，缺口全在
    # **用户直接看到的文案**上（错误映射 / 卡片说明 / 打开文件夹的提示）。
    # ⚠ 本套件查出并修掉一处真实缺陷：`"errno 2" in low` 会命中 `"errno 28"`
    # ⇒ **磁盘满被误报成「文件不存在」**（该分支实际不可达）。
    ("冻结层用户文案与错误映射", "test_app_helpers_user_text.py", 120),
    # 2026-09-02 全检 P0-A 新增：openpyxl 往返写盘会静默销毁 drawings/charts/
    # media/externalLinks。本套件钉死「写盘前部件集合比对」兜底闸门。
    ("写盘部件保全(P0-A)", "test_write_parts_preserved.py", 180),
    # 2026-09-02 全检 P0-C 新增：看门狗必须只处理「本次会话」的弹窗，
    # 不得代用户确认同一 WPS 内其它文档的对话框。
    ("看门狗会话归属(P0-C)", "test_watcher_session_scope.py", 120),
    # 2026-09-05 多视角审查 P0 新增：_find_donor 必须逐个校验候选「确实含宏」后再选用。
    # 原实现只按 mtime 取最新备份，而 repair_macro 在注入**之前**就把无宏的当前文件
    # 备份进 backups/ → 恒选中这份无宏副本 → 注入静默失败 → KeyError 穿透到 GUI。
    # 既有测试因显式传 donor= 绕过了自动选取路径，故本套件**刻意不传 donor=**。
    ("宏供体选取(2026-09-05 P0)", "test_repair_donor_selection.py", 120),
    # 2026-09-02 全检 P1 新增：运行日志脱敏（落盘不得含用户名）+ 按大小轮转
    # （原实现只追加不轮转，会无限增长）。
    ("日志脱敏与轮转", "test_log_sanitize_rotate.py", 120),
    # 2026-09-02 全检 P1-6 新增：PDF 导出前无条件 os.remove 目标路径，用户误选
    # .docx 会被直接删除。守卫 = 扩展名 + %PDF- 魔数双校验，且必须防过度收紧。
    ("PDF导出目标守卫", "test_pdf_target_guard.py", 120),
    # 2026-10-06 新增：PDF 导出兜底不得「谎报成功」。wps_pdf 的 dialog 导出是
    # COM 直出失败后的唯一兜底；三处失败路径（对话框打不开 / 找不到开始输出按钮 /
    # 未找到有效 PDF）实测**本来就是 raise**，但此前无任何测试守着 —— 判别力实测：
    # 把「找不到按钮」的 raise 换成 return pdf_path，test_pdf_target_guard 与
    # test_uia_fallback **两个套件全绿**。
    # 【2026-10-23 · F8 迁出 ADR-6 违规】原 `test_pdf_dialog_guard.py` 用 **ast 锚定
    #   `raise` 的消息文本**来守它 ⇒ 属 ADR-6 明令禁止的形态（且建于 2026-10-06，
    #   **晚于** ADR-6 的 2026-09-26）⇒ 它守的是「源码里有没有那句话」，
    #   **不是**「运行起来会不会谎报成功」⇒ 已由**行为级**套件取代（假 UIA 打桩
    #   三条失败路径 ⇒ 真跑导出 ⇒ 断言**抛异常**而非返回路径）。
    ("PDF导出失败不谎报成功(行为级)", "test_pdf_export_failure.py", 120),
    # 【2026-10-24 · F8 收口】PDF **主链路**（948 行 wps_pdf.py）此前只有失败分支
    #   与字面锚点覆盖 ⇒ **默认路径**（run_core：pdf_mode != "dialog" ⇒ COM 直出）
    #   零行为覆盖。⇒ 补 19 条**行为级**：COM 直出主流程 6 条 + dialog 未覆盖分支
    #   7 条 + 纯函数与作用域红线 6 条。判据是**产物级**（真 %PDF- 文件），
    #   **不替换** `_is_valid_pdf` / `_guard_pdf_target` 的真实语义（只用 wrapper 计数）。
    #   变异实证 M41–M49：9/9 打坏必红 + 还原复绿（见 docs/开发日志.md §94）。
    ("PDF主链路行为覆盖(F8)", "test_pdf_mainline_behavior.py", 120),
    # 2026-09-02 全检 P1-5 新增：备份保留份数 10 → 30（并加总容量上限与最小保留地板）。
    ("备份保留策略", "test_backup_retention.py", 120),
    # 2026-09-02 全检 P1 新增：撤销确认框必须讲清「要回到哪个版本」
    # （来源/时间/距今/大小/类型），否则用户是在盲签一个覆盖操作。
    ("备份描述守卫", "test_backup_describe.py", 120),
    # 2026-09-02 全面工程审查 🟠 新增：P0-B「文件占用保护」同根因扩散收口回归网。
    # ① save_full_config 补占用拦截（GUI「保存配置」此前漏用会静默回滚）；
    # ② 运行期并发双写守卫：看门狗只解锁只读按钮 + _save_config/_set_busy 运行中禁用；
    # ③ _copy_log 复制前脱敏（文本外发不得带用户名）。
    ("审查🟠写回路径守卫", "test_write_path_guards.py", 120),
    # 2026-09-05 多视角审查②🟠 新增：工作线程异常完整堆栈落盘守卫。
    # 主线程崩溃钩子只覆盖未捕获异常；读取线程(_work)/运行线程(_run_thread)主动捕获处
    # 此前仅回传 str(e)，堆栈永不落盘 → 用户失败报告无堆栈。本套件钉死模块级
    # _log_thread_exc 把完整 traceback 经唯一落盘口 _disk_log 写出（含脱敏）。
    ("工作线程堆栈落盘(审查②🟠)", "test_thread_exc_logging.py", 120),
    # 2026-09-05 多视角审查①🟠 新增：宏供应链信任加固守卫。
    # donor bin 此前被逐字节无校验注入：损坏/错投宏会静默污染目标。本套件钉死
    # ① 合法 JSA 宏可注入且报告记录 bin_sha256；② 损坏/错投 bin 被拒绝且不污染目标；
    # ③ 配置了 TRUSTED_DONOR_MACRO_HASHES 白名单时命中才注入、未命中即拒绝。
    ("宏供应链信任加固(审查①🟠)", "test_donor_integrity.py", 120),
    # 2026-09-05 多视角审查③🟡 新增：偏好文件 PII 脱敏 + 配置版本守卫。
    # last_* 绝对路径落盘前折叠为 ~（磁盘配置不含用户名），读回展开还原；
    # 写入钉死 config_version（未来迁移钩子可依赖）；非用户目录路径原样保留。
    ("偏好PII脱敏与版本(审查③🟡)", "test_settings_pii.py", 120),
    # 2026-09-02 架构债 I1（ADR-4）新增：WPS 窗口特征清单外置 + 升级自检守护。
    # 值守卫（wps_window 绑定 == registry profile）+ 结构守卫（wps_window 不得回滚
    # 硬编码字面量）+ 自检四分支 + barrel/spec 打包面守卫。
    ("WPS特征清单外置(I1/ADR-4)", "test_wps_registry.py", 120),
    # 2026-09-02 架构债 I2+I6（ADR-3）新增：依赖方向与末尾 import 治理守护。
    # ast 结构守卫（core 不纯常量经 barrel / 末尾 import 清零 / wps→core 反向边界）
    # + 运行时同一对象守卫（直连 core.constants 的值与语义哨兵）。
    ("依赖方向治理(I2+I6/ADR-3)", "test_dep_direction.py", 120),
    # 2026-11-15 新增（§333 · A-35 闭环）：批次三态判定的契约与判别力 ——
    # failed 只收 FAIL、SKIPPED 单独成列且可放行（但半数以上被跳过要判红）、
    # 以及一条"主流程真的调用了 _classify_batch"的接线守卫。
    ("批次三态判定(A-35)", "test_batch_verdict_tristate.py", 120),
    # 2026-10-17 新增（工程保障团队审计）：参数完整性守卫 ——
    # TM-01a「面板承诺的参数是否沿引用链走到最终表达式」（抓死参数；
    #  等价夹具的 MaxDeviation/CorrectionStep 正是死参数，是判别力锚点）；
    # TM-19「零变更重跑后噪声区间必须不变」（抓读侧/写侧口径不一致导致的
    #  "用户什么都没改、数据却被平移"；用**独立解析器**，不复用被测函数）。
    ("参数完整性(TM-01a/TM-19)", "test_param_integrity.py", 120),
    # 2026-09-02 架构债 I4+I11（ADR-2）新增：UI token 单源化 + constants 拆解 + shim 治理守护。
    # ast 结构守卫（constants 收敛 / token 全集归 theme / 叶子不反向依赖 core /
    #   src 无 star-import）+ 运行时同一对象守卫（消费方绑定 token 与 theme 同一对象）。
    ("UI token 单源(I4+I11/ADR-2)", "test_token_single_source.py", 120),
    # 2026-09-05 审查 #60 新增：GUI 按钮 a11y 助记符（underline + takefocus）全部锁定
    # + 主题 WCAG AA 对比度守护。纯源码 AST 解析（不 import app_window），无 tkinter 可跑。
    ("GUI按钮a11y助记符(#60)", "test_gui_a11y.py", 120),
    # 2026-09-06 全量审查优化新增：① 回读对账（保存后逐表核对末列日期表头，
    # 补上校验闭环缺失的一环）；② RunResult 结构化结果与摘要（零追加/部分失败/
    # 保存失败绝不再只报绿色「完成」）；③ 校验错误中文文案（「中文标签 (KEY)」
    # 格式 + _focus_first_error 结构化提取）；④ TZFIX 修复标记检测（用户侧模板
    # 未打补丁的部署风险运行前告警）。
    ("回读对账与结果摘要(2026-09-06 P0)", "test_readback_summary.py", 120),
    # 2026-09-17 新增：CI 的 ruff 硬门禁**覆盖面**自检。
    # 起因：pyproject 的 `include` 原只写 `src/**`，整个 `web/`（随 exe 发布的后端
    # 与外壳）零静态分析 → `web/backend/run.py` 里 `os` 用了没导入，
    # NameError 被 `except Exception: pass` 吞掉，「防 GBK 崩」防护从未生效，
    # 而 CI 一路绿灯。实测把 web/ 纳入后 ruff F821 立刻命中该行。
    # 本套件用**行为断言**（拿 include 规则去匹配磁盘上真实的交付物文件），
    # 而不是匹配"include 字符串里有没有 web"—— 后者没有判别力。
    # 内置三条判别力自检并已实测：把 include 改窄 → 变红（12 个 web 文件未覆盖）。
    ("门禁覆盖面自检(ruff范围)", "test_gate_coverage.py", 120),
    # 2026-10-06（A 项）：逐轮中间保存 / 看门狗 deadline 动态化。
    # 只覆盖 A1 与 A3 —— 两者只依赖 monitor_tool，`py -3` 即可跑。
    # A2（任务超时+心跳）在 web/backend/tests/test_task_timeout.py：`app.engine`
    # 经 `app/__init__.py` 依赖 flask，而 flask 只装在 web/backend/.venv，
    # 放这里会得到 6 条 ModuleNotFoundError 的假红。
    ("中间保存+看门狗deadline(A1/A3)", "test_run_core_resilience.py", 120),
    # 2026-10-11 新增（O5 最优冲刺轮）：paths.py 行为守卫——数据落点总闸
    # （模板发现/日志/settings/crash 落盘全从 _resolve_base_dir 取基目录），
    # 此前 43% 覆盖率下「冻结态不可写回退（P2-6）」「上溯不误停 src/」两条
    # 关键分支零覆盖。纯 CPU、无需 WPS：`py -3` 即可跑。
    ("路径解析行为守卫(O5)", "test_utils_paths.py", 60),
    # 2026-10-11 新增（R4 收口）：stdlib logging 映射层行为守卫——幂等/路由/静默/
    # 级别闸门/脱敏/第三方库汇入五条不变量。纯 CPU、无需 WPS：`py -3` 即可跑。
    ("logging映射层守卫(R4)", "test_logging_bridge.py", 60),
    # 2026-10-11 新增（P2-g 整改补齐）：release.py 的 dist 归档逻辑此前**零测试**
    # —— `dist_archive_plan` / `archive_stale_dist` 带 shutil.move 副作用却无判别力
    # 守卫（_verify_dist_hygiene 走的是另一条路径，release.py --selftest 只跑
    # check_manual_version）。本套件钉住：白名单（当前 exe + 同构建号安装器）绝不可
    # 被归档、纯函数无副作用、以及「README 计算先于一切副作用」的次序不变量。
    ("发版脚本归档守卫(P2-g)", "test_release_tool.py", 60),
    ("P1 COM 执行器离线判据", "test_p1_formula_apply.py", 60),
    # S4 宏侧 COM 批量化：关键是钉住「批量化等价性前提」
    #（fNJ 的绝对行引用 + 单列目标），预防未来改动把它变成静默写错。
    ("宏侧 COM 批量化(S4)", "test_macro_com_batching.py", 120),
    # S5 审查复核：实测执行层已是单一的，故不做提案中的重构；
    # 改为把已成立的不变式钉住。
    ("执行层唯一性架卫(S5)", "test_execution_layer_uniqueness.py", 120),
    # ---- 2026-10-13 覆盖率缺口收口 ----
    # 这三个守卫生在同一个主题上：它们防的都是"失败了会静默损坏用户数据"的那类
    # 缺陷 —— 坏 PDF 不报错、误移用户 PDF 不报错、备份类型判错也不报错。
    # 三者此前零覆盖：wps_pdf.py 19%、ui/backup_dialog.py 16%。
    ("PDF导出防误移守卫(缺口收口)", "test_pdf_guard_behavior.py", 120),
    ("备份行摘要与对话框分岔(缺口收口)", "test_backup_line_summary.py", 90),
    ("备份对话框前置分岔(缺口收口)", "test_backup_dialog_branches.py", 90),
    # C4 回归守卫（真机 E2E 暴露后补）：模板必须以 trust_macros=True 打开，
    # 否则 AutomationSecurity 按工作簿禁用宏、主功能瘫（真机已复现）。
    ("模板宏信任分界守卫(C4回归)", "test_template_macro_trust.py", 90),
    # ------------------------------------------------------------------ #
    # 【2026-10-14 全量测试修复轮新增】四处修复各自的回归闸：
    #   · macro_rel_guard      —— 堵「已打补丁」维度零覆盖的盲区（C 型夹具）
    #   · readback_family_guard—— behind 按表族比对，消除跨起始日期误报
    #   · resolve_macro_entry  —— app.Run 只能调零参函数，拒绝带参内部 API
    #   · zombie_diagnose      —— 残留 WPS 实例的可执行归因文案
    # 四组均带判别力自检（注入缺陷必判红）：四个注入点已并入全仓普查工具
    # tests/_verify_guard_discrimination.py（--only macro_rel_guard / readback_family_guard
    # / resolve_macro_entry / zombie_diagnose），2026-10-14 实测 4/4 判红；
    # 取证结论的入库副本见 docs/reports/真机取证结论入库_20261028.md §四。
    ("宏关系C型守卫(2026-10-14)", "test_macro_rel_guard.py", 90),
    ("回读对账表族守卫(2026-10-14)", "test_readback_family_guard.py", 90),
    # 【2026-10-17 K2】verify_append_readback 拆分（cc39/125 行 → cc15/53 行）后，
    # 五个纯函数各有直接单测：边界（空表 / 读失败 / 族键退化 / expected 解析不出）
    # 原先只能在集成路径上"顺带碰到"，不可达即不可测。
    # 判别力：注入「behind 基准改回跨表」「expected 缺日期改判『不判』」实测 3/3 判红。
    ("回读对账纯函数(2026-10-17 K2)", "test_readback_pure.py", 90),
    # 【2026-10-19 R2-1】值级回读判官（观察期）：把"新一期列里的**值**"也纳入核对
    #   （漏写 / Excel 错误值 / 平推拷贝）。日期级对账只验结构（表头最末日期），
    #   而本工具的交付物是一张**数据报表** ⇒ 值级是缺的那一半。
    #   观察期语义：只报告、不改 outcome（前提待真机数据验证）。
    ("值级回读判官(R2-1 观察期)", "test_value_readback.py", 90),
    # 【2026-10-20 E1】限差判官（core/limit_judge.py）：判"落盘值还能不能由
    #   模板公式产生"（不自洽 ⇒ 数据/公式被改坏）+ "抽样被模板夹取的概率"。
    #   ⚠ **不判**"这一轮是否触发了修正" —— 回读侧**可证不可判定**
    #   （模板的修正是多对一映射，抽样/修正的拆分信息在落盘时已丢失）；
    #   用例里用"两个不同历史落到同一落盘值 ⇒ 判官结论相同"做了行为级实证。
    #   判别力：6 项变异实测全部判红（抹掉夹取概率 / 去掉不自洽分支 /
    #   改用银行家舍入 / 只判第一个 LET 块 / 档位写死 / 忽略量化区间）。
    ("限差判官(E1 观察期)", "test_limit_judge.py", 90),
    # 【2026-10-20 T3-a】规模护栏：G2 公式总量 / G3 写入量预算（补 P7-2 实测的
    #   "行数 × 轮数"这一维——此前只有幻影列那一维有判据）。阈值取生产模板
    #   实测分布的 2 倍（公式 6950 条 / 行数 2540，2026-10-20 只读实测）。
    #   接线守卫在 tests/test_run_core_fake.py（告警必须进 RunResult.template_warnings
    #   + 日志；顺带补上 P7-1② 幻影列告警**长期无守卫**的那条路径）。
    ("规模护栏(T3-a)", "test_scale_budget.py", 90),
    # 【2026-10-23】模板契约（core/template_contract.py）：吸收外部经验
    #   「Templates are a contract」⇒ 把"模板必须长成什么样"写成**可执行契约**，
    #   在宏之前断言一次（只告警不阻断）。
    #   ⚠ 核心是**接线守卫**：契约结论必须进 RunResult.template_warnings，
    #   且 template_warnings 必须出现在 summary_lines() 里 ——
    #   否则又是一次"判据只接到测试、没接到产品"（F1 同类）。
    ("模板契约(前置断言)", "test_template_contract.py", 90),
    # 【2026-10-23】运行记录（core/run_record.py）：每次运行落一份**可导出的 JSON**
    #   （审计留痕，吸收外部经验「always save a dated copy, never overwrite」）。
    #   接线守卫：真跑一次 run_core ⇒ 记录必须真的落盘且内容与结果对象对得上。
    ("运行记录(审计留痕)", "test_run_record.py", 90),
    # 【2026-10-23】时程源行**在线**路径（core/chart_rows.py::apply_series_rows）：
    #   三方审查 F3 抓出「生产路径却零用例」，而它的**形状 bug 恰好在 2026-10-22
    #   复发过一次**（行 1 的 Range.Value2 是 1×N 二维数组 ⇒ 展平错 ⇒ 只认第 1 列
    #   ⇒ 时程同步从来没真正生效过）。本套件钉死**形状**与**旁路**两类判据；
    #   ⚠ 刻意**不固化**「基线列 ↔ 累计变量列」的业务语义（尚未真机复核）。
    ("时程源行(在线)", "test_chart_rows_online.py", 90),
    # 【2026-10-20 T2 阶段 0】双轨等价闸（core/dual_track.py）：比较"同一输入、
    #   两条产出路径"的产品。**双模式**是 T2 最关键的设计约束：RAND 不可复现 ⇒
    #   确定性格（日期表头 / 上一期列）逐格精确比，抽样格（本期新增列）只能统计比
    #   （容差按抽样误差给）。11 条用例 + 6 项变异实测全部判红。
    #   ⚠ 跨轨 oracle 证不了"抽样格逐格相同" ⇒ T2 阶段 1 必须让 Python 轨自己拥有抽样。
    ("双轨等价闸(T2 阶段0)", "test_dual_track.py", 90),
    # 【2026-10-20 T2 阶段 1 A 层 · 切片①】Python 轨自算抽样的**可判定内核**
    #   （core/sampling.py）：形态识别 + Excel 语义求值 + 修正判定 + 确定性抽样。
    #   它是 E1-b「本轮是否施加了修正」**唯一本仓路径**的前提（回读侧已被证明
    #   不可判定：修正是多对一映射 ⇒ 抽样与修正的拆分信息在落盘时已丢失）。
    #   ⚠ 期望值是**手算**的（tests/fixtures/sampling_shapes.json，由
    #     tools/_gen_sampling_shapes.py 从真模板抽原文 + 手算期望生成）
    #     ⇒ 与被测求值器**互不依赖** ⇒ 不一致时必有一方错 ⇒ 用例判红。
    #   ⚠ 真机对拍（WPS 算一遍 vs 本模块算一遍）在 E2E 组：
    #     verify_sampling_eval.py（把 RAND() 换成常量后逐格精确比对）。
    ("A层自算抽样内核(T2阶段1)", "test_sampling.py", 90),
    # 【2026-10-20 T2 阶段 1 A 层 · 切片②准备件】"写入计划层"
    #   （core/sampling_plan.py）：把"**新列该写什么值**"做成**纯函数**
    #   （读工作簿 → 定位抽样格 → 校验形态 → 求值 → 产出 (行, 值, 修正判定) 计划）。
    #   ⚠ **不写任何文件**（接线已实现，但 2026-10-21 验收回退为默认关）
    #   ⇒ 现有行为零变化。
    #   守卫覆盖：形态未登记⇒**拒绝算、如实跳过**（不猜）/ 确定性（同 seed 同值）/
    #   基线取自**值版**工作簿 / 计划值与**手算**一致（期望值独立写一遍公式）/
    #   **真模板**上的计划完整且与手算一致（真实模板不在场时**显式跳过**）。
    ("A层写入计划层(T2切片②准备)", "test_sampling_plan.py", 90),
    # 【2026-10-20 T2 阶段 1 A 层 · 切片②准备件】"写值"半边
    #   （core/sampling_apply.py）：把计划里的值**写进** WPS 会话。
    #   ✅ **默认关**（T2_SAMPLING_ENABLED=False）⇒ 开关关时**一个字节都不写**
    #   ⇒ 现有行为零变化；⚠ 2026-10-21 验收发现升档版**写错列**（计划列 G、
    #   输出列 E，43/48 不一致；且覆写生成列公式）⇒ 已回退，修复前不得开启。
    #   ⚠ **fail-closed**：计划不完整 ⇒ 拒绝写（半接管会让
    #   E1-b 在那些行上不可判）；⚠ 写值会**清掉该格公式** ⇒ 计划里留原公式以便回滚。
    #   守卫 5 条（假 COM，不碰 WPS）：默认不写 / 不完整拒写 / 写值与"被修正"计数 /
    #   回滚还原公式 / 灰度名单。
    ("A层写值模块(T2切片②准备)", "test_sampling_apply.py", 90),
    # 【2026-10-22 产出级加固轮】A 层**失败安全（fail-safe）**分支的补测。
    # 为什么补：A 层自 2026-10-22 起**默认开 + 单表灰度** ⇒ 它**会写用户的汇总表**；
    #   而 A 层最要紧的性质不是"算得准"，是「**读不到 / 算不出 / 写不进 ⇒ 一格都不写、
    #   如实留痕**」—— 这些异常分支此前**零覆盖**（实测 sampling_plan 81% /
    #   sampling_apply 80%，缺口几乎全在异常分支上）⇒ 一旦被"顺手优化"掉，
    #   后果是**半接管**（工具以为接管了、实际某些格仍由 WPS 的 RAND() 决定）。
    # 覆盖：计划层 6 条（读公式抛异常只跳过该行 / 增量基值读失败记 skipped /
    #   UnsupportedShape / 求值出错 / 基线读失败不崩 / 工作簿打不开记 skipped）
    #   + 写入层 3 条（整块写失败退回逐格 / 全失败则恢复原值且**如实少计数** /
    #   计划不完整 ⇒ 一格不写）。
    # 判别力：5 处**变异实证**（把 fail-safe 分支逐个优化掉）⇒ **5/5 判红**，
    #   还原后复绿（其中"恢复失败却谎报恢复成功"那处，最初是**假绿**，
    #   补上「如实少计数」断言后才抓住 ⇒ 断言必须钉"不谎报"，不只钉"数值对"）。
    ("A层失败安全分支(2026-10-22)", "test_sampling_fail_safe.py", 90),
    # 【2026-10-21】A 层**接线**的行为守卫（core/sampling_wiring.py）：
    #   ① **种子必须随期次变化** —— 抽样数只依赖 (seed, 表, 格) ⇒ seed 每轮相同
    #      ⇒ 每期抽样都一样 ⇒ "抽样"退化成**固定偏移**（这个缺陷是**真机批次日志**
    #      发现的：种子 a2-default ⇒ 之前无守卫 ⇒ 本守卫补上）；
    #   ② ⚠ **已知缺陷**：定位函数找到的是 LET+RAND **生成列**，不是本期新列
    #      ⇒ 接线已于 2026-10-21 验收回退为默认关；本守卫只钉"唯一性/不猜"，
    #      **不**证明输出列正确；修复后须补"输出列逐格"行为判据。
    ("A层接线守卫(T2切片②)", "test_sampling_wiring.py", 90),
    # 【§105 轮 · 2026-10-25】T2 阶段 2 · B 层**切片①**（core/column_insert.py）：
    #   Python 轨自己插列（检测 + WPS 原生 Insert + 写表头序列号）。
    #   守卫钉三件"只在真机暴露"的坑：① 表头必须写**序列号**（写 datetime 会被
    #   WPS 当 UTC 偏移一天）② 必须用「列:列」范围调 `EntireColumn.Insert()`
    #   （单格写法真机报 DISP_E_EXCEPTION「参数错误」）③ **默认关**（关时一个字节
    #   都不许动 ⇒ 阶段纪律"默认走现路径、回退一行开关"的可执行形态）。
    ("B层插列守卫(T2阶段2切片①)", "test_column_insert.py", 60),
    # 【§110 轮 · 2026-10-25】T2 阶段 2 · B 层**切片③**（core/column_prefill.py）：
    #   新列的「值」由 **Python 侧**填 ⇒ B 轨**不再依赖宏的预填**
    #   （落点复用 A 层既有的 sampling_plan/sampling_apply ⇒ 一条新语义都不加）。
    #   守卫钉四件"错了就写坏用户表"的坑：① **默认关**（关时一个字节都不写）
    #   ② **双块表拒绝**（块 2 的块头行日期本轮未实现 ⇒ 拒绝，而不是写半残表）
    #   ③ **fail-closed**（形态未登记 / 增量族缺基值 ⇒ 一格都不写 + 原因留痕）
    #   ④ **只写目标列**（生成列的公式一个字节都不许动）。
    ("B层填值守卫(T2阶段2切片③)", "test_column_prefill.py", 60),
    # 【§115 轮 · 2026-10-25】A3 **结构拆分**的落点（core/block_header.py）：
    #   双块表块头行语义（定位/写入/校验）原先**内联在两个模块**里
    #   （写入在 column_insert、定位与校验在 column_prefill）
    #   ⇒ 本仓头号禁忌「同一语义两处实现」⇒ 现全部下沉到本模块。
    #   守卫钉五件"错了就写坏用户表"的坑：① **子串**匹配（宏是 /方向/.test(a)，
    #   改成"整格等于方向"会漏掉「北方向」这类版式）② **同一个序列号**写进
    #   **各块**块头行 + 数字格式 yyyy-mm-dd（与宏 [BLOCK-HDR-V1] 同款）
    #   ③ **写失败如实报**（静默 ⇒ 块 2 认不出本期 ⇒ 宏会再插一列）
    #   ④ **不一致 ⇒ 判不就位**（填值侧 fail-closed，不写半残表）
    #   ⑤ **单一真源**（column_prefill / column_insert 里的同名名字必须是同一个函数对象）。
    ("双块表块头行守卫(A3结构拆分)", "test_block_header.py", 60),
    # 【2026-10-20 T3-b】历史归档清理工具的**行为守卫**（tools/_plan_archive_cleanup.py）：
    #   该工具**会删用户磁盘上的文件** ⇒ 判据错一次就可能删掉**最新**的产物。
    #   本守卫钉住：① 排序按**版本号数值**（字符串排序下 "2026.9.6" >
    #   "2026.10.13" ⇒ "保留最近 N 个"会**删掉十月的、留下九月的** ⇒ 与语义相反）；
    #   ② 红线（不碰 data/、真机证据永不删）；③ 默认只预演、--apply 先留清单再删。
    #   ⚠ 守卫里**必须把工具的路径常量重定向到临时目录** ⇒ 否则守卫自己就是事故源。
    #   守卫首次运行即抓到工具的真缺陷：`--apply` 的删除循环**漏了 logs 计划**
    #   （清单写着"要删"、实际没删）⇒ 已修。
    # 【2026-10-25 · T3-b 拍板后**追加**】归档保留期**口径**的行为守卫（纯 CPU，不碰真实归档）：
    #   ④ 同一版本的安装器**同进同出**（按版本号分组 ⇒ 不留半残版本，回退拿到完整套）；
    #   ⑤ 候选认「.exe **或** PE 文件头(MZ)」⇒ 无扩展名的旧安装器（实测 24 MB 漏网件）也进计划；
    #   ⑥ 已拍板口径（dist 5 / release 3 / logs 不删）**被钉死** ⇒ 改口径必被看见；
    #   ⑦ 发版流水线的自动清理**行为级**验证：按口径清归档，且**绝不碰** data/ 与 logs/。
    ("T3-b归档清理守卫", "test_archive_cleanup_plan.py", 60),
    # 【2026-10-20】真机 E2E 之间的 **WPS 静默化**助手（tests/_wps_quiesce.py）：
    #   生产侧**故意**不关汇总表（用户要在 WPS 里看结果）⇒ WPS 实例跨用例存活
    #   ⇒ 下一用例打开**同名**文件即触发 WPS 同名冲突 ⇒ 三个真机套件连续超时
    #   （1800s/600s/900s，空机器两轮复现 ⇒ 非负载问题）。
    #   契约（用户 2026-10-20 明确要求）：**单个测试完毕后必须先完全关闭 WPS
    #   进程，再进行下一步测试**。本守卫覆盖它的三条安全规则：只关本测试的工作簿、
    #   实例非空**不**退出（绝不误关用户文档）、关不掉不得崩也不得谎报已清干净。
    ("WPS静默化助手(真机E2E)", "test_wps_quiesce.py", 60),
    # 【2026-10-26 · §124 轮 · 台账 S6-12】**安全看门狗**的行为守卫
    #   （tests/_wps_quiesce.py::SafeWatchdog）：旧的真机看门狗是
    #   ``taskkill /F /IM wps.exe`` ⇒ **按映像名**杀 ⇒ 连用户自己正开着的文档
    #   一起杀（未保存内容直接丢）。新看门狗三级降级：只关本测试副本 →
    #   只按 PID 结束本次自己拉起的实例 → 归属不明就不强杀并留痕。
    #   本守卫钉住 9 条（其中第 ① 条是"绝不发 taskkill"的行为级兜底）。
    ("真机安全看门狗(§124/S6-12)", "test_safe_watchdog.py", 60),
    # 【2026-10-23 · F5】失败证据链的**不可覆盖性**守卫：此前失败证据按套件名
    #   **固定命名** ⇒ 同套件下一次失败**覆盖**上一次 ⇒ **复现动作抹掉了复现现场**
    #   （实测：logs/_suite_failures/ 当时已是空的 ⇒ 前两次整批失败的证据已灭失）。
    #   4 条：两次失败不互相覆盖 / 文件名带时间戳 / 证据量有界且不牵连别的套件 /
    #   真机套件判红时另存带时间戳的副本。
    ("失败证据不可覆盖", "test_failure_evidence.py", 60),
    # 【2026-10-23 · F9】逐套件结果**落盘**的行为守卫：真机证据链要能回答
    #   「18 个真机套件真跑过吗、哪几个没过」⇒ 跑者必须真的落盘一份逐套件结果，
    #   证据工具据此给出 suites 摘要。
    #   ⚠ 守卫的是"**写**"那一半：落盘若被删/改坏，证据文件仍会生成，
    #   只是 suites 静默变空 ⇒ **看起来还是绿的** ⇒ 与 F9 要修的病同一种。
    #   8 条：跑者真落盘 / 往返一致 / 摘要指名道姓失败项 / 状态大小写不敏感
    #   （漏判 ⇒ 失败被静默放过）/ 读不到返回空而非抛错 / 超长现场截断
    #   / 两种粒度都保留 / 写侧读侧共用同一份格式（单一事实源）。
    ("逐套件结果落盘", "test_run_records.py", 60),
    # 【2026-10-20】真机套件的**夹具地基**：日报表外链的读取与**重定向**
    #   （tests/_daily_links.py，纯 zip 层、零 COM）。
    #   起因：兜底日报表 data/日报表.xlsm 的外链是**盘根绝对**路径
    #   （\Users\ZCX\Desktop\...）且该目录在本机**已不存在** ⇒ "同名同目录"
    #   对它无效 ⇒ 内容级判据**假红**（三份 PDF 都停在运行前缓存值）。
    #   ⇒ 夹具必须主动改写 rels 的 Target，把外链指向**原文件名**（同目录相对名）。
    #   本守卫覆盖它的四条安全规则：陈旧外链必被改写、断链(xlPathMissing)绝不改、
    #   真实存在的别的文件绝不劫持、zip 其它条目逐字节不变。
    ("日报表外链重定向(真机夹具)", "test_daily_link_repoint.py", 60),
    # 【2026-10-23 · F4 预防层】真机夹具副本的**唯一命名** + 外链跟着改名
    # （tests/_e2e_fixture.py）。真机红线「同名文件不能同时打开 ⇒ WPS 报错」
    # 的**治本**办法：每个副本都带唯一文件名 ⇒ WPS 认不出同名文档 ⇒ 冲突不可能发生。
    # 守卫覆盖 15 条（含**反向用例语义**：改名 ⇒ 断链必须照旧复现，
    # 否则反向对照被"顺手修好" ⇒ 判据假绿）。
    ("真机夹具唯一命名(F4预防层)", "test_e2e_fixture.py", 60),
    # 【2026-10-24 · §八 P3】日报表的**内容级识别**（外链指向）——
    # FR-01 原先只按文件名发现日报表 ⇒ 用户改名就「永久扫不到」。
    # ⇒ 本套件钉住 core 侧判据：外链取**文件名**（跨机器路径照样命中）、
    # 非 zip 判不了就不算、序号对得上公式 `[N]`，以及
    # ⚠ **外链解析只有一份实现**（chart_rows 与 module_autofill 曾各写一份）。
    ("日报表内容级识别(§八P3)", "test_daily_discovery.py", 60),
    # 【2026-10-23 · §91 轮】双限差**判据**的 CPU 级守卫：判据从真机套件里抽成
    # 纯函数（`verify_dual_tolerance_live.judge_limits`）⇒ 主套件里就能逐条验
    # 它的判别力，不必等一整轮真机批次。
    # 6 条：正常数据通过 / 本次限差没作用 ⇒ 红 / 累计限差没作用 ⇒ 红 /
    # 跨配置该列完全相同 ⇒ 红 / 样本不足 ⇒ 红 /
    # ⚠ **老口径的"擦边红"场景必须判绿**（本轮要消除的概率性红的回归防护）。
    ("双限差判据(确定性)", "test_dual_limit_judgement.py", 60),
    # 【2026-10-23】真机批次**互斥锁**（tests/_batch_lock.py）：同机两个会话并发跑
    # `--with-e2e` ⇒ 抢 COM + **抢同一条残留清理层** ⇒ 两批次互相破坏 ⇒
    # 现象是「整批红、单跑绿」且**失败套件会游走**（实测两轮各挂 1 个）。
    # ⇒ 带 --with-e2e 时**开跑前抢一把 Windows 文件锁**（进程崩溃时 OS 自动释放）
    # ⇒ 抢不到就**响亮拒绝**（退出码 2），不让两批次互踩。
    # 守卫 8 条（第二次抢锁必失败 / 释放后可再抢 / 释放幂等 / 接线抛异常 /
    # 非 E2E 不抢锁 / 锁文件不入库）。
    ("真机批次互斥锁", "test_batch_lock.py", 60),
    # 【2026-11-05 §219 · A-18】编排器的**进度可见性**：CI 把那一步的 stdout 接进管道，
    # 而 Python 文本 stdout 在管道上是块缓冲 ⇒ 真机批次跑到一半被砍时日志里**零进度行**
    # （run 2011 实测），事后无从定性。⇒ `_enable_line_buffered_stdout()` 改行缓冲，
    # 本套件用"子进程还在跑就必须读到进度行"这条**行为判据**钉住（摘掉那句调用即红）。
    ("批次进度可见性(A-18)", "test_batch_progress_visibility.py", 90),
    ("逐套件记录半程快照(A-18②)", "test_records_incremental.py", 240),
    # 【2026-10-20】T1 预平移**写入路径**的行为守卫（真机前置③）：
    #   预平移是**唯一**一条"工具自己写值"的路径（将来让 E1-b「本轮是否触发修正」
    #   可判的那条），但它此前**零用例覆盖** ⇒ 一旦启用，写错就是「上次」列永久
    #   停在错值且无任何报错。本守卫用**假 COM** 覆盖写入行为：逐行复制 / null
    #   语义 / 前缀两态 / 后缀配对 / 相同不写 / 二维写 / 长度补齐 / 闸门 fail-closed
    #   / T1 状态三态。**9 项变异实测全部判红**。
    ("T1预平移写路径(真机前置③)", "test_prefill_shift.py", 60),
    # 【2026-10-19 R4-1】desktop_shell 的**本地 API 鉴权**契约：交付 exe 此前
    #   全程无凭证，而 /api 里有破坏性端点（purge 清库 / restore 覆盖汇总表）；
    #   Host/Origin 白名单只拦浏览器，拦不住不带 Origin 的脚本请求。
    ("桌面外壳本地API鉴权(R4-1)", "test_desktop_shell_token.py", 60),
    # 【2026-10-31 W1-2】外壳「退出时静默安装」钩子：selftest/--no-browser 不触发、
    #   正常退出调用一次、任何异常只留痕不改退出码、无更新时不刷屏。
    #   （下载/双验/三次复核由契约 test_update.py 守，本套件只管外壳这一层。）
    ("外壳退出安装钩子(W1-2)", "test_shell_update_exit.py", 60),
    ("宏入口可编程性守卫(2026-10-14)", "test_resolve_macro_entry.py", 90),
    ("残留WPS归因守卫(2026-10-14)", "test_zombie_diagnose.py", 90),
    # 【2026-10-15】Tk 根重试语义：_tkroot 此前**零行为测试**，导致瞬时签名只认
    # init.tcl、漏掉 tk.tcl 变体 —— CI 单进程口径（pytest tests）因此偶发假红
    # （FAILED test_readback_summary::test_validation_messages 实测）。
    ("Tk根重试语义守卫(2026-10-15)", "test_tkroot_retry.py", 120),
    # 【2026-10-15】O5 残留收口：wps_window 看门狗状态机 52% → 行为测试。
    # 反向按钮一票否决 / 四级点击降级 / 会话归属(SEC-03) / 超时留痕(A3) /
    # K10 PID 归属全部用可脚本化 fake win32 驱动（绝不触碰真实系统窗口）。
    ("看门狗状态机行为(2026-10-15)", "test_wps_window_behavior.py", 120),
    # 【2026-10-15】O5 残留收口：random_inject 双写后端 71% → 行为测试。
    # P0 数据安全闸门（block 列判定 / sane 纵深防御）+ COM 写后端全链路
    # （ProgID 回退 / 前缀剥离 / Save-Close-Quit 条款）fake COM 驱动。
    ("随机注入双写后端(2026-10-15)", "test_random_inject_write_backend.py", 120),
    # 【2026-10-15 长尾轮】template_patch 七步补丁三态（patched/already/锚点缺失）
    # + 纯文本工具失败形态；合成 JSA 驱动，零 WPS。「锚点缺失 → abort 上报」
    # 是数据安全关键分支，此前只能靠意外触达。
    ("补丁七步三态(2026-10-15)", "test_template_patch_steps.py", 120),
    # 【2026-10-15 长尾轮】wps_window 异常路径 / DEBUG 分支 / HAS_COM=False 降级根
    # （子进程注入 import 失败验证）。看门狗是守护线程：任何 Win32 查询失败
    # 必须吞掉且可观测。
    ("看门狗异常路径(2026-10-15)", "test_wps_window_edge_paths.py", 120),
    # 【2026-10-15 优化轮 S14】静默吞异常留痕五处（P0-D 家族）：wps_window 点击
    # 三策略全败/看门狗点击失败、wps_pdf 导出对话框关闭失败、run_core 磁盘基线
    # 刷新失败——行为守卫判据写死留痕前缀，注入 print→pass 必须判红。
    ("静默异常留痕(2026-10-15)", "test_silent_except_logging.py", 60),
    # 【2026-10-15 长尾轮】random_inject COM 写异常吞咽（late-binding/Count/Quit）
    # + 计划/读取守卫分支 + 家族推断名称兜底链。
    ("随机注入异常路径(2026-10-15)", "test_random_inject_edge_paths.py", 120),
    # 【2026-10-15 外壳几何修复】save_geometry 改为「已采集字典落盘、零窗口
    # Invoke」。真机实证旧实现销毁期读 win.x 必抛 TypeError 被吞 → 窗口记忆
    # 死亡（见套件 docstring）；本套件守纯函数行为，判别力：旧实现收到
    # dict 在 win.x 处 AttributeError → 不落盘 → 用例 1 必红。
    ("外壳几何记忆(2026-10-15)", "test_shell_geometry.py", 60),
    # 2026-11-22 §389：运行中关闭保护的三态判定（数据安全项）。
    # 判别力：旧实现「查不到后端队列就 running=[]」⇒ 保护在最需要它时无声消失；
    # 本套件对 unknown / 空列表 / 终态三条分界线各自钉一条。
    ("关闭保护三态判定(2026-11-22)", "test_shell_closing_guard.py", 60),
    # 2026-10-19（CI 首通后连踩三次的收口）：把**只挂在 CI 里**的两个守卫
    # 拉到本地门禁跑。它们（可观测性棘轮 / 冻结层预算）此前 `run_all_tests`
    # 不跑，而 CI 的 clone 一直间歇认证失败 ⇒ **从未真正执行过** ⇒ 棘轮基线
    # 陈旧 3 天、冻结层判别力探针被实测追过后失效，都没人发现。
    # 根因：**没有消费者的守卫等于没有守卫**。本套件即补本地消费者。
    # 纳入标准：纯静态（不碰 WPS/网络/磁盘写）、秒级、自带 --selftest。
    ("CI专属守卫的本地消费者", "test_ci_only_guards_locally.py", 120),
    # 【2026-10-30 · W1-7 · Q-4】影响面选跑（``dev.py test --affected``）的行为守卫：
    #   归因真的在起作用（模块 → 判定它的套件）/ 归因不可信时退回全量 /
    #   依赖图打空时必须降级为"只有结构冒烟"而**不是**窄口径绿灯 /
    #   CLI 只许说 SCOPED PASS 且不覆写发布证据记录。
    #   为什么必须有它：选跑器一旦失效，最坏形态是"选中 0 个套件却退出 0"
    #   —— 那正是本仓最忌讳的假绿；而它**不在**任何其它套件的判定面里。
    ("影响面选跑守卫(W1-7)", "test_affected_selection.py", 180),
    # 【2026-10-30 · W2-3 · §144】JSA 步骤机拆分后的**结构契约**：
    #   ① ``_PATCH_STEPS`` 的名字与顺序冻结（顺序即语义，交换两项行为测试多半仍绿）；
    #   ② 门面上的步骤/助手必须与子模块里是**同一函数对象**（防门面里再抄一份
    #      ⇒ 同一语义两处实现，本仓头号禁忌）；
    #   ③ 步骤子模块互不 import、门面不定义函数（AST 判据，ADR-6）。
    #   黄金基线与 test_template_macro 只守行为等价，这三类**新**回归点它们看不见。
    ("步骤机拆分结构契约(W2-3)", "test_template_steps_split.py", 60),
    # 【2026-10-31 · W1-1】内部 CA 代码签名的**行为守卫**：
    #   注入层钉住 signtool 参数形态 / 失败聚合 / 信任门槛 / 指纹比对 / 退出码
    #   （2=无产物 SKIP、1=任一失败）；真实层现场生成一次性 CA 签一份真实 PE，
    #   再改一个字节 ⇒ 验签必须判红；未部署根证书的机器上严格 /pa 必须判红
    #   （本机已部署则显式 SKIP 该分支）。环境缺失（openssl/signtool/PE）显式 SKIP。
    #   为什么必须有：签名失败的历史形态全是静默假绿（签 0 个文件也 rc=0 / 密码
    #   从未接线 / 验签不过当成功），而这些分支不在任何其它套件的判定面里。
    ("代码签名(W1-1)", "test_signing.py", 180),
    # §154 契约批次互斥锁（陷阱清单 B-n14 的处置）：判"会拒 + 会放"两个方向 ——
    # 只测"会拒"的话，把命令改成"永远返回 2"也能全绿；所以反向那条是防恒真的主力。
    # 另含跨进程互斥（真子进程去抢已被占用的锁）与"异常后仍释放"（否则一次崩溃永久挡住）。
    #   为什么必须有：本轮实测两批契约并发 ⇒ 354 errors 的假红，签名是环境自撞却长得像产品回归。
    ("契约批次互斥锁", "test_contract_batch_lock.py", 120),
    # §159 CI 夹具显式同步器（维护者拍板「保持人触发，只加一条 dev.py sync-fixtures」）：
    # 六条口径逐条钉 —— 默认不写盘 / 覆盖前必备份 / 多余文件不删 / 运行产物目录永不同步 /
    # 环境缺失 rc=2 / dev.py 是透传。全部在 tmp_path 里造两份树 ⇒ **不碰**真实镜像目录。
    #   为什么必须有：判据（§11）与可见性（§158）都有了，缺的是"动手那一步可回退、不越界"；
    #   本套件也顺带钉住 Windows 的 isabs 认不出 /abs 与 UNC 这个坑（自检当场抓出过）。
    ("CI 夹具显式同步器", "test_sync_ci_fixtures.py", 90),
    # §165 交互式 runner 的守护重拉（还 §163 登记的那笔债）。判据全为**行为级**：
    # 真子进程真持锁 ⇒ HELD/释放 ⇒ FREE；归属由**映像路径前缀**认定（同映像名的别的目录
    # 不算、命令行里写着目录也不算 —— A19 第五张脸的对症解法）；任一条信号说活就绝不交棒
    # （用 marker 实证「真的没起进程」）；窗口内到上限就停手且**不再调用 launcher**。
    #   为什么必须有：上一代 `GiteaRunnerGuard` 是**没人看的死循环**（累计 663 条
    #   `unregistered runner`）⇒ 这一版把「会停手、会留痕、会被测」钉成机器判据。
    #   ⚠ 全程临时目录 + 持锁桩，绝不碰真实实例。
    # 2026-11-12 §310：预算 120 → 180。实测基线（不含本轮新增的判别力自检）**115.06s**
    # ⇒ 原来只剩 4% 余量，而该套件含「真子进程持锁」这类**真等待**（不是空转）；
    # 本轮只加 0.08s，但余量这么窄会让「机器稍慢」直接变成超时假红。
    # 放宽的是**预算**，不是判据；判据一条没动（§211 同族口径：先量实测再动数）。
    ("runner 守护重拉(§165)", "test_runner_guard.py", 180),
    # §181 A-11：跳过凭据的**内联通道**（本地半边）。判据全为**行为级** ——
    # 真起子进程跑「假套件」，四种退出码 × 有无凭据 ⇒ 三态各自落位；
    # 核心那条是 `rc=1 + 凭据` 仍判红（本通道**没有**把红洗成灰的能力）。
    #   为什么必须有：`.2034` 那晚第三方 503 被本地通道读成"我们的回归"，
    #   整批红 + 证据只能写 EXECUTED-FAILED + 发版停摆，全因为「跑不了」与「跑挂了」
    #   在结论里长得一模一样（详见 tests/verify_weather_live.py 的模块 docstring）。
    ("跳过凭据内联通道(§181)", "test_inline_skip_credential.py", 120),
    # §229 A-24：`tools/dev.py` 的**退出码词汇** —— 一条通道能不能返回 2，取决于这个码由谁定义。
    # 判据全为**行为级**：真调用 `cmd_fe` / `cmd_lint` / `_contract_run_locked` / `cmd_build`
    # / `_summary`（替身 `_run` 只负责给出各工具**实测过**的退出码），外加一格**真起 tsc** 钉住
    # 「有编译错误 ⇒ rc=2」这条前提（环境缺失显式 skip）。
    #   为什么必须有：tsc 的 2 = 编译错误、ruff 的 2 = 用法错、mypy 的 2 = 参数不认、
    #   eslint 的 2 = 模式匹配不到文件、pytest 的 2 = **收集中断**（本轮五条现场实测）
    #   ⇒ 旧口径把这些一律读成「显式跳过」，于是**提交前门禁可以在类型错误 / ruff 配置坏掉 /
    #   契约文件 import 崩掉时以 rc=0 结束**（静默假绿）。判别力 9 头，见该文件 docstring。
    ("dev.py 退出码词汇(§229)", "test_dev_exit_vocabulary.py", 90),
    # §464：变异执行器必须有「变异体真的被导入过」的凭据。
    # 判错的方向：钩子没拦截（这套测试没导入目标模块 / 名字写错）时 `rc == 0` 只说明
    # **原模块**测试全绿，与变异体无关 —— 判 survived 就等于在基线上写下"已证等价"，
    # 而这句最不会被人复核。两个用例各守一个方向：不导入 ⇒ 必须 error 且明说；
    # 导入了 ⇒ 该杀照杀（防"一律报 error"的假严谨）。
    ("变异导入凭据(§464)", "test_mutation_hook_marker.py", 120),
    # §478：模板预检（G-4①）—— 宏部件缺失 / 配置表缺失 / 报警阈值与限差对账。
    # 判错方向都是"静默错数"（报警显示正常但夹取按另一套数）或"跑到一半才失败"（无宏）。
    ("模板预检(G-4①)", "test_template_precheck.py", 10),
    # 【2026-12-11 · R0-1】「独族表整列静默漏写」复现判据：现状下必须**全绿**
    # （= 缺口在场：日期级任一族命中即过、值级按各表自身最大日期定位旧列）。
    # F1-1′（步骤 12）落地后，本套件反转为「必须判出未推进」。
    ("回读单表静默漏写(复现)", "test_readback_single_sheet_silent_skip.py", 60),
    # 【2026-12-11 · R0-2】「截断备份成为恢复源」复现判据：现状下必须**全绿**
    # （创建侧无原子性 / 选择侧按名倒序 / 恢复侧无完整性校验）。
    # F1-2（步骤 9）反转第一支，F1-3（步骤 10）反转第二支。
    ("截断备份成为恢复源(复现)", "test_backup_truncated_source.py", 60),
    # 【2026-12-11 · R0-3′】「窗口枚举失败 ⇒ 用户 WPS 被判可强杀」复现判据：
    # 现状下必须**全绿**（EnumWindows 失败返回 0 而不抛 ⇒ 空集 ⇒ 全部残留可杀）。
    # F1-6 落地后反转为「枚举失败必须 fail-safe」。
    ("WPS枚举失败误杀(复现)", "test_wps_quiesce_enum_failure.py", 60),
    # 【2026-12-11 · R0-4′】`.zwork/` 三守卫联立：archive_scope 不认 .gitignore、
    # doc_links 认、N15 间接 ⇒ 两处登记缺一不可。在临时小仓里跑，绝不污染真仓。
    ("zwork三守卫联立(回归锚)", "test_archive_scope_zwork.py", 60),
    # 【2026-12-11 · R0-5】「写前备份失败静默」复现判据：单趟预运行（对照）已进结果
    # 对象；逐轮预运行 / 收尾保存 / 中间落盘三条**只 print**。F1-5′（步骤 8）反转。
    ("写前备份失败静默(复现)", "test_backup_failure_visibility.py", 120),
    # 【A-37 · WP-07（2026-12-28）】超长函数拆分前置覆盖：_run_single 31 行 /
    # _prepare_execution 10 行未覆盖分支 + run_core 变异存活体击杀（独立新文件：
    # 改 test_run_core_fake.py 会连锁作废 run_rounds/run_shift 等未动模块的变异基线）。
    ("WP-07拆分前置覆盖", "test_wp07_coverage.py", 60),
    # 【A-37 · WP-07（2026-12-28）】template_patch 显式 donor 判据（默认模板路径存在时也不许覆盖）。
    ("WP-07模板donor判据", "test_wp07_template_donor.py", 30),
]

# 需要**真实 WPS**（COM 自动化）的端到端套件。默认不跑：单机 2~5 分钟/个，
# 且依赖本机装了 WPS。用 --with-e2e 启用。
E2E_SUITES = [
    # 2026-10-18 A1 判据：平移不变量（运行后「上次」列 == 运行前「本次」列缓存值）。
    # 不依赖 RAND 确定性，故不受 block 表字面量区间影响；--a1 时验证 A1 开启路径。
    ("E2E 平移不变量(A1)", "verify_shift_invariant.py", 900),
    # 2026-10-18 确定性随机：同种子两次必须逐格相同；换种子必须不同（防假绿）。
    # 默认用用户项目模板对；不存在时回落标准模板对。
    ("E2E 确定性随机(种子)", "verify_seed_determinism.py", 900),
    ("E2E 生成值复算(种子化)", "verify_gen_value_live.py", 600),
    ("E2E 滚动/预填计划(真机)", "verify_fill_plan_live.py", 600),
    ("E2E P1 两臂验收(真机)", "verify_p1_two_arm.py", 900),
    # 2026-10-18 连续多期规格（内容级）：第 k 份 PDF 首页「监测日期」== 第 k 轮追加日期、
    # 期号严格递增（不断言等于轮次——期数由模板公式决定）、三份文本互不相同、
    # 夹具外链对齐（含反向对照 Case N）。第二轮 8 项已由 Tessa 逐项定性：
    # 其中 6 项是我方并发污染（两个 WPS 自动化抢 COM）、1 项判据缺陷已修、
    # J 的 2036/2046 属钳制后**正确**落点。
    # ⚠ 本套件独占 WPS：与其它 WPS 自动化并发会得到 -2147418111，切勿并行。
    ("E2E 多期规格(期数·间隔)", "verify_rounds_spec.py", 1800),
    # 【2026-10-20】**T1 启用前的最后一道闸**：同一夹具跑两遍（T1 关 / T1 开）⇒
    #   ① 双轨等价（确定性格逐格 + 抽样格统计等价，复用 core/dual_track.py）；
    #   ② A1 平移不变量（运行后「上次」列 == 运行前「本次」列）。
    #   T1 关着时它恒绿（两轨同一条路径）⇒ 它的价值在**启用 T1 的那一版**才开始显现。
    #   默认只跑标准模板（约 1.5 分钟）；生产汇总表用 `--prod` 手动跑（启用前必跑）。
    ("E2E T1双轨等价闸(启用前)", "verify_t1_dual_track.py", 600),
    # 【2026-10-21 P7-3 方向②】**宏整块化等价闸**：旧宏 vs 新宏（把 MF_FixRateFormula
    #   的 NJ/NI/NA 逐格写改成整块写）⇒ **公式层逐格相等**（强判据，且对 RAND 免疫：
    #   两轨不共享抽样 ⇒ dual_track 的"上一期列逐格相等"必假红，故不用那条）。
    #   另含三条：② 行 1 表头逐格相等（结构层）；③ 新宏留痕 `[VEC] 整块写 NJ/NA ≥1
    #   且 fb=0` ⇒ **证明整块路径真被走到**（否则"等价"可能只是压根没走新路径）；
    #   ④ 日期表头序列相同。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）。
    ("E2E 宏整块化等价闸(旧宏vs新宏)", "verify_macro_vectorize_equiv.py", 1800),
    # 【2026-10-21 · 块头行同步】**双块表**（立柱水平位移：块1 表头行 1、块2 表头行 47）
    #   在**批量入口**（多日期追加）下，块2 的表头行拿不到新日期 ⇒ 块2 认不出新日期
    #   ⇒ 自动填充路径会再插一列（同日期两列）。
    #   闸门判据：① 块2 表头行在新列上等于新日期；② _mfFindDateCol(块2, 新日期) > 0；
    #   ③ 只多 2 列。**内建反向对照**（删掉两处同步机制 ⇒ 必须判出缺口）⇒ 判别力自证。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）。
    ("E2E 双块表块头行同步闸(批量入口)", "verify_block_hdr_sync.py", 900),
    # 【2026-10-20 T2 阶段 1 A 层】**求值器真机对拍**：把被测格公式里的 RAND()
    #   换成常量 ⇒ WPS 的结果确定 ⇒ 与 Python 求值器**逐格精确比对**。
    #   ⚠ 这是 A 层唯一的**真证据**（CPU 侧的手算期望值是"同一个人的两份理解"，
    #     唯有 WPS 才是独立真源）⇒ 判红即说明求值器与 WPS 不等价。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）。
    ("E2E A层求值器对拍(对WPS)", "verify_sampling_eval.py", 900),
    # 【2026-10-24 · §96】「重跑某一期」：跑完 K 期后只重跑某一期（及其后续）——
    #   判据：① 该期**之前**逐格未变；② 该期至少一格变了（真重新抽样）；
    #   ③ 期次总数没增加（重跑是"替换"不是"再追加"）；④ 快照是完整副本（含宏容器）；
    #   ⑤ 该期 PDF 被重新导出（同名覆盖）。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）。
    ("E2E 重跑某一期(替换而非追加)", "verify_rerun_period.py", 1800),
    # 【2026-10-24 · §97 · U1】天气判据改读天气表的**「日志」列**（真机权威标记）：
    #   ① 失败态（日期超范围）三格**留着上一期旧值** ⇒ 只看三格会把上一期天气当本期
    #      （静默错数据）⇒ 必须读日志列；
    #   ② 失败态**绝不回写**那三格旧值（written 必须为 0）；
    #   ③ 成功态（日志列='OK'）不得被无端地拒。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）。
    ("E2E 天气判据(读日志列·不写旧值)", "verify_weather_log_verdict.py", 900),
    # 【§181 轮 · 2026-11-03 · A-11】**天气取数本身**归位到此（原先寄生在「多期规格」的
    #   `outcome != "ok"` 里 ⇒ 厂商 503 会把一条期数/间隔的判据拖成整格红 + 1800s 超时）。
    #   判据四条：① 运行前探上游（不通 ⇒ **一次 WPS 都不起**，整批 SKIPPED + 四要素凭据）；
    #   ② 「天气查询」日志列 OK 且**日期就是本次追加那一天**（防 §97 那类"沿用上一期"）；
    #   ③ 表上的气温/风速/阵风/降水量 == `_WeatherCache` 同日条目（面板与宏两套数即红）；
    #   ④ 缓存里标着 OM 的字段 == 我们自己从上游探到的读数（按 `sources` 分派，不拿错尺子）。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）。
    ("E2E 天气取数(上游预检·表↔缓存↔厂商)", "verify_weather_live.py", 900),
    # 【2026-10-20 T2 阶段 1 A 层 · 切片②】A 层**接线**的真机验收：
    #   ① 开开关 ⇒ 落盘值必须**逐格等于**计划值（否则"工具以为它知道抽样"是假绿）
    #      ⇒ 真机实测 12 格逐格一致（其中 3 格判出"被修正"）；
    #   ② 关开关 ⇒ 抽样列必须**仍是公式**（默认关 ⇒ 行为逐字不变）。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）。
    ("E2E A层回退验收(默认关·公式保留)", "verify_sampling_wiring.py", 900),
    # 【§105 轮 · 2026-10-25】T2 阶段 2 · B 层**切片①**的真机对照：
    #   同一夹具两跑（宏插列 vs Python 插列）⇒ 三条硬判据：日期段序列逐项一致
    #   / **公式逐格一致**（证明"原生 Insert 够用"）/ 字面值差异只落在新插入列。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）。
    ("E2E B层插列对照(宏vsPython)", "verify_b_layer_insert.py", 1200),
    # 【§104 轮 · 2026-10-25】A 层**双轨**等价闸（T2-0 的**可执行部分**）：
    #   同一夹具两跑（A 层关 / A 层开）⇒ 四条判据：
    #     ① 结构等价（日期表头逐项相同 + 历史未改 + 确有追加）；
    #     ② A1 不变量（Python 写值未动历史）；
    #     ③ 落盘值 == 计划值（E1-b 的事实基础：工具知道本次抽样）；
    #     ④ 抽样**分布**等价（跨轨只能统计比：RAND 不可复现 ⇒ 逐格比必假红）。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）。
    ("E2E A层双轨等价闸", "verify_sampling_dual_track.py", 1200),
    # 2026-10-18 A1/A2 回退路径：故意造空洞 / 合并单元格 / 稀疏行，
    # 强制触发「数组写失败→回退逐格」。常规模板永远走不到这两条回退分支。
    ("E2E 批量化边缘用例", "verify_batch_edge_cases.py", 900),
    ("E2E 不规则日期多轮", "verify_irregular.py", 600),
    ("E2E 重复配置表", "verify_dup_e2e.py", 600),
    ("E2E 改名变体", "verify_rename_e2e.py", 600),
    ("E2E 逐轮+PDF导出", "verify_rounds_e2e.py", 900),
    # 2026-09-05 新增（I3 前置）：openpyxl 写后端 与 WPS COM 写后端对随机注入产物
    # 逐格等价。迁移前必须全绿；迁移后作为回归守卫，防止两后端漂移。
    ("E2E 随机注入等价(openpyxl↔COM)", "verify_random_inject_equivalence.py", 300),
    # 2026-10-17 新增（ADR-1 决策① 落地）：`write_in_session` 的三条真机契约 ——
    #   ① 写进**调用方已打开**的 wb（内存态立刻可见）；
    #   ② **不 Save**（生命周期归 run_core，Save 前磁盘必须仍是旧值）；
    #   ③ Save 后产物与 openpyxl 后端**逐格等价**（同一套 6 表/42 参数夹具）。
    # 这三条是"消除跨实例接缝"的可验证定义，缺一条就等于没落地。
    ("E2E 会话内写入契约(ADR-1)", "verify_session_write_live.py", 300),
    # 2026-10-17 新增（数据正确性）：不只问"有没有数据"，而是问"数据对不对"。
    # 同模板两组参数（±0.5 / ±5）各跑一期，验证：
    #   · 分析公式的**实际噪声区间**精确等于参数、偏移链只有一项（残留会整体平移）；
    #   · 端到端：`分析值 − 同期数据值` 必须落在 [min, max]；
    #   · 数据区实测值不受随机参数污染（两组必须相同）。
    # 本闸门正是发现 inline 双份偏移残留缺陷的那一个。
    # 【2026-10-23】超时上限 600 → 900：实测该套件单跑 125~130s，但**整批里**
    #   （前面已跑过 100+ 套件、含 18 个真机套件各起过 WPS）曾出现
    #   ① 超时 600s、② rc=1 失败 —— 而**单跑与连跑都 ALL PASS**
    #   ⇒ 批次内资源压力会显著拖慢它（每个 case 都要起/退一次 WPS）。
    #   ⇒ 给它更宽的时限，避免"机器忙"被误判成"产品坏了"。
    #   ⚠ 判红**不会**因此被放过：失败时该套件自己会把完整输出落到
    #   `logs/_verify_data_correctness_live.last.log`（主入口只留尾部 10 行 ⇒ 看不到原因）。
    ("E2E 数据正确性(参数→分布)", "verify_data_correctness_live.py", 900),
    # 2026-10-17 新增（双限差维度）：用户口径 —— 6 张 let + 墙身测斜要有
    # 「本次变化量」与「累计变化量」两个限差；3 张 inline 只有本次维度。
    # 本闸门跑真实 run_core（含宏）再读产出数据，判据必须**两维各自被夹**：
    # 只验被夹那一维，会把"两维被同一个参数控制"当成正确（单维度模板正是如此）。
    ("E2E 双限差维度(本次/累计)", "verify_dual_tolerance_live.py", 900),
    # 2026-10-15 新增（真机外壳）：Tk 拖放回放 + WebView2 外壳启动 + WM_CLOSE
    # 干净退出 + 几何落盘。此前两项 GUI 交互修复（拖放假成功 / 运行中关窗保护）
    # 登记为「须手跑 UAT」，本轮自动化回放纳入 E2E 档。需显示器在场。
    ("E2E 外壳真机(拖放+关窗+几何)", "verify_shell_real_machine.py", 300),
    # 【W0-3 · 2026-10-30】生产 COM 超时护栏（R-1）的真机判据：**WPS 忙 ⇒ 任务干净失败**。
    #   单元层（test_com_guard.py）只能证明"传了护栏"，证明不了"护栏对真 COM 有效"：
    #   跨线程必须 marshal（裸调会 RPC_E_WRONG_THREAD）、超时后必须能收尾而不二次挂死。
    #   做法：往夹具 JSA 里注入一个**纯忙循环**宏（不弹窗、不碰文件）⇒ 护栏必须：
    #     ① 打开的工作簿拿回来的是**真 COM 对象**（marshal 往返没把对象弄坏）；
    #     ② 宏调用在**小于忙时长**的时刻抛 ComCallTimeout（不是等 WPS 自己回来）；
    #     ③ 超时后**同线程**再调任何 COM 立即短路（不重新阻塞）；
    #     ④ `reset_guard()` + 等宏自然结束 ⇒ WPS 恢复可用（护栏没有把进程弄死）。
    #   ⚠ 独占 WPS（与其它真机套件同纪律：不得并发）；超时上限 600s 含收尾。
    ("E2E COM超时护栏(忙⇒干净失败)", "verify_com_guard.py", 600),
    # 【W2-6 · 2026-10-31】定时执行调度触发链的真机判据：调度到点 ⇒ 经
    #   services.tasks.create_task 建真实任务（engine=com）⇒ 真机跑通产出报表，
    #   证明触发链与手动建任务等价、同日幂等不建第二个。测试钩子仅缩短 tick 间隔。
    ("E2E 定时执行调度触发链(W2-6)", "verify_schedule_e2e.py", 900),
    # 【§294 二轮 · 2026-11-10】模板体检（幻影 UsedRange）进批次：幻影列**不报错、只变慢**
    #   （实测水压力 15511 列 / 立柱垂直位移 16384 列 ⇒ 单期多花 7.4s；清掉 55.3s→47.9s）
    #   ⇒ 靠"运行时日志里那句 ⚠"根本守不住（上一轮我就是先忽略了它）。
    #   体检走 COM 读 WPS 真实 UsedRange（openpyxl 看不见幻影，纯 XML 判据会误报）。
    #   ⚠ 只体检**权威模板** data/templates/模板.xlsm；用户自有模板不在本条管辖内。
    ("E2E 模板体检(幻影列)", "verify_template_health_live.py", 300),
    # 【2026-12-02 §493 · M1-a】真机判据：Job 路径（枚举全机 WPS 家族 + 逐个 assign +
    # KILL_ON_JOB_CLOSE）能把**父子一起**收掉。⚠ 它会杀掉本机全部 WPS 家族进程（含用户文档）
    # ⇒ 只准在真机批次里独占跑，绝不可进主套件。
    ("E2E Job收进程树(M1-a)", "verify_job_tree_real.py", 300),
]

# 【2026-10-14 · E2E 基准污染守卫】五个 E2E 套件共享 data/fixtures/_测试基准/ 下的
# 基准与派生夹具（只读），但套件间曾出现基准被前序套件状态残留污染的顺序敏感
# 假红（2026-10-14 v2 轮实测：逐轮套件读到的「原最大日期」与前套件写入值纠缠，
# 同条件 v3 复跑即绿、单跑亦绿）。故对每份夹具文件做 sha256 快照，**每套件跑完
# 即复核**：谁污染基准，谁背上 FAIL——而不是让下一个套件背锅。
# 快照只含夹具文件本体；`__e2e_run/`（工作副本）与 `backups/`（写前备份）是各套件
# 的合法输出，排除。
_E2E_FIXTURE_ROOT = os.path.join(_ROOT, "data", "fixtures", "_测试基准")
_E2E_FIXTURE_EXCLUDE_DIRS = frozenset({"__e2e_run", "backups"})


def _e2e_fixture_snapshot():
    snap = {}
    for dirpath, dirnames, filenames in os.walk(_E2E_FIXTURE_ROOT):
        dirnames[:] = [d for d in dirnames if d not in _E2E_FIXTURE_EXCLUDE_DIRS]
        for fn in filenames:
            if not fn.lower().endswith((".xlsm", ".xlsx")):
                continue
            p = os.path.join(dirpath, fn)
            h = hashlib.sha256()
            with open(p, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            snap[os.path.relpath(p, _E2E_FIXTURE_ROOT)] = h.hexdigest()
    return snap

# 需要**打包产物**（dist/*.exe）的校验套件。默认不跑：无 exe 时该脚本返回 2，
# 直接进默认轮次会让「没打包」误伤为「测试失败」。用 --with-pack 启用。
PACK_SUITES = [
    ("打包产物符号校验", "verify_exe_pyz.py", 300),
    # 【2026-10-22 产出级加固轮】交付物**内容级**校验：exe 里的代码 == 工作区源码。
    # 为什么必须补这一条：`verify_exe_pyz.py` 的新鲜度判据只比**顶层 def/class 名**
    #   ⇒ 改**函数体 / 改常量值**测不出来；而本仓红线是「改了 src/web 必须重建 exe」，
    #   现实中有两个**测不出**的漏洞：
    #     ① **未提交**的改动 —— `tools/_verify_dist_freshness.py` 比的是「exe 构建时刻」与
    #        「**最后一次改动 src/web 的提交**时刻」⇒ 工作区里没提交的改动**完全不在视野内**；
    #     ② **改常量** —— 把 `T2_SAMPLING_ENABLED` 从 False 改成 True **不新增任何函数**
    #        ⇒ 既有判据照样 PASS。⚠ 本轮恰恰改了它（A 层「开 + 单表灰度」）⇒
    #        交付的 exe 里那个开关是开是关，此前**没有任何机器能判**。
    # 判据：① 模块级常量（T2_SAMPLING_ENABLED / T2_SAMPLING_SHEETS / __version__）
    #   用 dis 从 exe 的 code object 取**实际值**与工作区 AST 比对；
    #   ② 模块 docstring 逐字比对（覆盖**全部**模块的通用护栏）；
    #   ③ exe 文件版本 vs version.py。
    # 判别力：--selftest 纯内存合成（值不同⇒判红 / 相同⇒判绿 / docstring 两向）+
    #   **真实变异实证**（改工作区 docstring ⇒ 判红 ⇒ 还原复绿）。
    ("交付物内容级校验(exe⇄源码)", "verify_exe_payload.py", 600),
]

# 孤儿闸门扫描的文件前缀。verify_ 与 test_ 同权：都是可被静默漏跑的测试资产。
_SCAN_PREFIXES = ("test_", "verify_")

# 读文件头/索引内容的统一截断长度：工作区（open）与索引（git show）两条通道
# 必须一致，否则"标记写在 4096 之后"的文件会在两条通道上得到相反结论。
_HEAD_LIMIT = 4096

# ---------------------------------------------------------------------------
# 【2026-09-05 P1】孤儿闸门从 tests/ 扩展到 tests/ + tools/
#
# 原问题：闸门只扫 tests/，而 tools/ 下躺着 6 个 UAT 与 2 个发版校验脚本
# （UAT-A/B/C/D、_smoke_exe、_verify_manifest、_golden_patch_macro、
#   _uat_backup_restore_drill）。实测往 tools/ 塞一个注定失败的孤儿脚本，
# 闸门全程零反应 —— 这些交付资产「不在任何闸门内」。
# 直接后果：UAT-C（tools/_uat_exe_run_click.py）因用了废止的旧窗口标题而
# **第一步即恒失败**，且恒红这件事无人知晓（同批修复，见该文件 TITLE_MARK）。
#
# 扫描范围的选择（避免误报的关键）：tools/ 下 45 个 .py 里绝大多数是**一次性**
# 探测/分析/构建辅助（_probe_* / _analyze_* / _split_* / build_* / apply_* …），
# 跑一次即弃、无回归价值；把它们全纳入只会逼人到处贴 NOT_IN_SUITES，
# 反而稀释闸门信号（真孤儿淹没在噪声里）。故 tools/ 只扫**需要被反复跑**的
# 交付资产前缀：_uat_ / _smoke_ / _verify_ / _golden_。
#
# 登记方式二选一，二者等价、都必须在 [SKIP] 段可见：
#   ① 文件内写 NOT_IN_SUITES 标记并注明原因（tests/ 沿用已久的既有机制）；
#   ② 在下方 _TOOLS_DECLARED 里显式登记（写清「为什么不跑 + 谁负责手跑」）。
#      用 ② 是因为本轮可修改范围不含那些 tools/ 脚本，无法给它们逐个加标记。
# 二者都没有 → 判红（REFUSE，退出码 2）。
# ---------------------------------------------------------------------------
_TOOLS_DIR = os.path.join(_ROOT, "tools")
_TOOLS_SCAN_PREFIXES = ("_uat_", "_smoke_", "_verify_", "_golden_")

# tools/ 下已显式登记的脚本：文件名 -> 「不由本入口执行」的原因与手跑方式。
# 新增一个 _uat_*.py / _smoke_*.py / _verify_*.py 而忘了登记 → 闸门直接 REFUSE。
# 【ADR-6 指引（2026-09-26）】新增**守卫类**脚本一律写成行为守卫（真实调用/产物读回/
# 数据级判别），禁止新增"读源码文本做字面断言"的守卫；确属防误删锚点的字面断言，
# 必须在断言旁注明理由。决策依据见 docs/ADR-6_结构守卫迁移为行为守卫.md。
_TOOLS_DECLARED = {
    # 守卫条目（`_verify_*.py` / `_write_e2e_evidence.py`）**由注册表派生**
    # ⇒ 新增守卫只需在 `tools/_guards.toml` 加一条，不必在此手抄一遍。
    **_guard_registry_entries(),
    "_verify_weather_upstream.py": (
        "天气上游可用性探针（open-meteo forecast / archive；判据 = HTTP 200 **且** JSON 里 daily 非空）："
        "真机批次判红时第一步取证、以及「上游恢复了没有」的判定，按需手跑、**不进门禁**"
        "（把第三方健康度做成门禁 = 又一格「环境绑架产品判据」，口径见 docs/TODO.md A-11）；"
        "出口走单源 netguard.open_guarded ⇒ 不新增裸 urlopen（由 _verify_egress_single_source 数到）。"
        "手跑：py -3 tools/_verify_weather_upstream.py [--start YYYY-MM-DD --end YYYY-MM-DD] [--record] ‖ "
        "判别力自检：--selftest"),
    "_verify_evidence_reconciliation.py": (
        "真机凭据三方对账（§183 结 TODO A-10）：凭据写盘时的产物快照（交付 exe 的 FileVersion + "
        "sha256 + 当时最新发布说明）⇄ 现在的 dist ⇄ 现在的 docs/release ⇄ 逐套件记录"
        "（live 或归档，复用写侧 resolve_run_records 同一口径）；任一条对不上判红，"
        "没有 dist / 没有凭据 ⇒ 显式 SKIP(rc=2)。**不进门禁阻断面（CI 里没有 dist/logs）**，"
        "由 dev.py guards 在本机跑。手跑：py -3 tools/_verify_evidence_reconciliation.py ‖ "
        "判别力自检：--selftest"),
    "assertion_discrimination.py": (
        "判据判别力核对（断言级，§499/§500）：按**显式站点表**对判据自身做运行时注入（逐个 return→None / 制造非确定性 / 拦断代理透传），要求「还原绿 + 注入红 + 变异确已生效（imported.ok）」三件同时成立；`--selftest` 走四格（有牙 / 无牙 / 未生效 / 基线红 / 源码缺失）。"
        "跑一轮约 40s、起十几个 pytest 子进程 ⇒ **过程判据、不进 _guards.toml**（与 tools/_mutation_pilot.py 同族）。⚠ 文件名**刻意不带** `_verify_` 前缀：带了就会被 _verify_ci_static_guard_coverage 要求登记进 tools/_guards.toml ⇒ 被 dev.py guards 当门禁跑。"
        "手跑：py -3 tools/dev.py assertions [--site <子串>] ‖ 自检：--selftest"),
    "point_params_csv.py": (
        "逐测点参数 CSV（§295）：对模板导出一张「表/块/行/点号/副键 + 噪声上下限 + 报警线 + "
        "修正步长」的清单，改完用 --check 与当前模板逐点核对（行号漂了/点号变了/副键变了都判红并"
        "点名）。识别口径单源在 core.point_params（复用 sheet_profile.detect_sheet，不另立块识别）；"
        "**按需手跑、不进门禁**（要读用户模板，且属配置准备步骤，不是每次提成都该跑的判据）。"
        "手跑：py -3 tools/point_params_csv.py --out <csv> ‖ --template <xlsm> --check <csv>"),
    "_scan_duplicate_blocks.py": (
        "重复代码块扫描（AST 语句级），按需手跑、不进门禁："
        "py -3 tools/_scan_duplicate_blocks.py [--n 3] [--min-uses 2] [--root src]；"
        "判别力自检：--selftest"),
    "_ledger_open_markers.py": (
        "台账「活状态行」扫描器（§195 立，根因 = §194 那轮我手写的整理版漏了 `W0-5`/`R15-2`/`B3` "
        "三条过期状态词 ⇒「清单说开着几条」必须由扫描得出而不是回忆）。按 GFM 表头定位状态列、只看"
        "那一格，纯活词行的编号必须在 §〇之二 整理版里归类，否则判红(rc=1)；混写与无编号观察行只列出"
        "不判红（把正常措辞判红 = 下一班为了变绿改词而不是改事实），归档段整段排除但计入覆盖读数。"
        "**刻意不进门禁**：它判的是文档措辞与归类，语义级「这行其实早做完了」它看不见（那归 "
        "_verify_ledger_claims 逐条绑定）。手跑：py -3 -X utf8 tools/_ledger_open_markers.py ‖ "
        "判别力自检：--selftest（**格数不在这里抄写**——那是会腐烂的抄写，看输出末行现取值）；本工具现含四把尺子："
        "① 归类缺失 ‖ ② 语义级过期 `disk_claim_findings` ‖ ③ 标题断言 ⇄ 节内实况（§220）‖ "
        "④ 组标题计数句 ⇄ 状态列现数（§227：「抹掉列名 ⇒ 点名不可核而不是跳过」「计数句掉到下限以下 ⇒ 报面塌"
        "不读成通过」两组关键对照）"),
    "_smoke_exe.py": "需 dist/*.exe；发版流水线第 4 步手跑：py -3 tools/_smoke_exe.py 30",
    "_measure_perf.py": (
        "§300 A 档性能测量（手跑工具，不进门禁）：startup 串行测 exe 冷启动 N 遍、"
        "report 汇总旁路 JSONL 中位数与配对差值、selftest 合成注入验证判别力。"
        "被测对象是 exe 进程与真机批次，单遍不可比 ⇒ 必须多遍取中位数。"
        "手跑：py -3 -X utf8 tools/_measure_perf.py startup --n 7 [--sink DIR] ‖ report DIR ‖ selftest"),
    "_probe_import_time.py": (
        "§300 A 档 importtime 解析（手跑工具，不进门禁）：按 cumulative 排序列出启动导入链，"
        "用于定位「哪个顶层 import 拉起 openpyxl」。"
        "手跑：py -3 -X utf8 tools/_probe_import_time.py [--file <importtime.txt>]"),
    # 【2026-10-23 · §90 轮】真机偶发失败的**逐格诊断**工具（手跑、不进门禁）：
    #   列出/对比系统临时目录里的真机工作副本（%TEMP%\_e2e_* / _rounds_* …）。
    #   为什么需要：真机套件偶发判红时，光看日志**不够** —— 要判"是产品行为不同，
    #   还是判据本身不可判定"，必须逐格对比两次运行的副本。
    #   用法：py -3 tools/_diagnose_dual_flake.py --list | --a <目录> --b <目录>
    "_diagnose_dual_flake.py": (
        "真机偶发失败逐格诊断（手跑，不进门禁）："
        "py -3 tools/_diagnose_dual_flake.py --list / --a <目录> --b <目录>"),
    # 与 _smoke_exe 对拍用：源码直跑出窗口而 exe 不出 → 问题在打包，反之在代码。
    "_smoke_src.py": "打包排障用（不测 exe）：py -3 tools/_smoke_src.py 15",
    # 【2026-10-22 修复】此处原先还有**第二条** `_verify_diff_coverage.py` 登记
    #   （与上面 R1-1 那条**同键**）⇒ Python 字典字面量里后写的**静默覆盖**先写的
    #   ⇒ 孤儿闸门给这个工具显示的是"尚未接入 CI"的**陈旧**描述（而它其实**已**接入
    #   ci.yml 的「增量覆盖率」步）。
    #   为什么一直没人发现：ruff 的扫描范围是 `include = ["src/**/*.py","web/**/*.py"]`
    #   （tests/ tools/ 不在内），而 pre-commit 的 tests/tools 钩子**只**查 F401+F821
    #   ⇒ **F601（重复字典键）没有任何门禁覆盖**。
    #   ⇒ 本条删除重复登记，并把 F601 补进 pre-commit 的 tests/tools ruff 范围。
    #
    # 【2026-10-19 R2-1】真机 WPS 上的**值级回读**观测：R2-1 的值级判官是**观察期**
    #   （只报告、不改 outcome），因为它依赖两条尚未被真机数据验证的前提
    #   （「上一期」= 表头次大日期列？测点集合恒等？）。本脚本在**真模板 + 真 WPS**上
    #   跑一轮并逐表打印结论，供人工把这两条前提**测实** —— 只有测实了才允许升为判红。
    #   模板与日报表都复制到临时目录再跑，**绝不碰产品模板**。
    #   退出码：0=跑完（不是"通过"）/ 2=环境缺失显式 SKIP（WPS 被占用或缺夹具）。
    "_uat_value_readback.py": (
        "真机 WPS 值级回读观测（R2-1 观察期的真机验证；需真机 WPS + 基准模板）："
        "web/backend/.venv/Scripts/python.exe tools/_uat_value_readback.py"),
    # 【2026-10-19 R2-1】真机**批次**：连续 N 次跑值级回读观测，统计「零误报」轮数。
    #   手册 T14c 口径：观察期升第②档（V1/V2 判红）要求**连续 30 次真机零误报**；
    #   本脚本是那个计数的执行体（串行 —— 真机 WPS 独占，并发会得到 -2147418111）。
    "_uat_value_readback_batch.py": (
        "真机 WPS 值级回读零误报批次（R2-1 观察期→第②档的判据执行体；需真机 WPS + 基准模板，串行）："
        "web/backend/.venv/Scripts/python.exe tools/_uat_value_readback_batch.py"),
    # 2026-10-20 新增：T3-b 历史归档清理的**预演/执行**工具（默认只预演，不删）。
    # 🔴 删用户磁盘上的东西 ⇒ 保留人工确认位：默认只列清单，**真删必须显式 --apply**，
    # 且先写清单到 logs/ 留痕；**不碰 data/**（用户业务数据）、不碰当前版本产物、
    # 真机证据文件永不删。口径与建议值见 docs/analysis/T2T3立项提案_20261020.md §三。
    "_plan_archive_cleanup.py": "T3-b 历史归档清理（**默认预演不删**；--apply 才真删，先留清单）：web/backend/.venv/Scripts/python.exe tools/_plan_archive_cleanup.py",
    # 2026-10-20 新增：T2 阶段 1 A 层（Python 侧自算抽样）的**成本探针**。
    # 只读扫描模板里的抽样式公式（形态数 / 函数子集 / 条数）⇒ 把"自研公式引擎"
    # 这个定性判断变成可排期的事实（实测：生产 3 种 / 标准 6 种形态，每表 1 种）。
    # 纯静态、秒级、**不碰用户数据**（openpyxl read_only）；结论见
    # docs/analysis/T2阶段1可行性探针_20261020.md。
    "_scan_let_formulas.py": "T2 阶段 1 可行性探针（只读扫描模板抽样式公式的形态数与函数子集，秒级）：web/backend/.venv/Scripts/python.exe tools/_scan_let_formulas.py",
    # 【2026-10-16 G6】依赖锁生成器（需网络走镜像源，不进 CI；依赖变更后手跑）。
    "_gen_requirements_lock.py": "生成 requirements.lock（全量传递依赖 + sha256）：需网络，依赖变更后手跑 py -3 tools/_gen_requirements_lock.py",
    "_golden_patch_macro.py": "宏补丁黄金基线，需真机 WPS + 基准模板，发版前手跑",
    "_uat_exe_first_launch.py": "UAT-A，需 dist/*.exe，发版前手跑",
    "_uat_exe_run_click.py": "UAT-C，需 dist/*.exe + 真机 WPS（2~3 分钟），发版前手跑",
    "_uat_small_screen.py": "UAT-D，需 tkinter GUI 真机跑（不测打包 exe）",
    # 【2026-10-19 R3-2】发版产物**生成器**：由 tools/release.py 第⑦步自动调用，
    # 产出 SBOM（按 requirements.lock 的 78 包 + 逐包 sha256）与 SHA256SUMS（交付四件套 + zip）。
    # 不由主入口执行（发版时随打包调用），登记在此以免被当孤儿。
    "_gen_release_artifacts.py": "发版产物生成器（SBOM + SHA256SUMS；由 tools/release.py 第⑦步自动调用）。--selftest 四类自检。手跑：py -3 tools/_gen_release_artifacts.py --selftest",
    # 2026-09-18 新增（产品测试视角的客户端能力 UAT）：不测函数、不 import 业务模块，
    # **只用 HTTP** 走 11 段真实用户旅程（首启/导入/校验正反例/配置一致性/每表参数/
    # 任务生命周期/产物下载红线/失败路径可读/防误操作/重复提交/边界与恢复）。
    # 为什么要有它：既有 49 套件 + 多道 UI/真机闸门都是"按模块"组织的，
    # **没有一条按"用户能不能把事办成"组织**。
    # MONITOR_WEB_DATA=<临时目录> web/backend/.venv/Scripts/python web/backend/run.py --port 8794 --wps simulated
    # PYTHONPATH= py -3 tools/_uat_product_capability.py --base http://127.0.0.1:8794
    "_uat_product_capability.py": "客户端能力 UAT（11 段用户旅程，需先起后端，约 10s）",
    # 2026-09-18 新增（排版审计）：用**渲染后实测**定位「过于密集」与「跨页不统一」，
    # 不靠观感。量字号分布/行高比/文本块间距/卡片文本密度，并带**前提自检**（路由指纹必须互异，
    # 否则判"测量失败"）—— 第一版没做这步，把「导入数据」量成了「工作台」的副本。
    # PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_audit_typography.py --base http://127.0.0.1:8790
    "_audit_typography.py": "排版密度与统一性审计（需 venv 解释器 + 后端，约 20s）",
    # 2026-09-18 新增（多视角全量审查取证）：安全（注入面/明文凭据/敏感 localStorage/路径穿越/依赖）
    # · 可维护性（调试残留/TODO/any/魔法尺寸/重复样式串/超大文件/文档引用真实性）
    # · 一致性（术语混用/半角标点）· 性能（实测 FCP/TTFB/DOM/请求/产物字节 + 前提自检）。
    # 配合 docs/reports/全量审查标准_冻结版v1_20260918.md 使用：标准是尺子，本工具只取证。
    # PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_audit_multi_perspective.py --base http://127.0.0.1:8790
    "_audit_multi_perspective.py": "多视角全量审查取证（安全/可维护/一致性/性能，含 --static-only）",
    # 2026-09-18 新增（图标渲染）：画布导出会按内容 bbox 把节点拉高约 5%（导出 PNG 非正方形，
    # 见 docs/reports/图标体系规格_多平台_20260918.md §9），故改为**按几何本地精确渲染**：
    # 4× 超采样抗锯齿、天然正方形、多尺寸 .ico 内嵌全档，并做写后校验（读回 IHDR/ico 档位）。
    # ⚠ 必须用 WorkBuddy 隔离 venv 跑（项目 venv 不装 Pillow）：
    # <user>/.workbuddy/binaries/python/envs/default/Scripts/python.exe tools/_build_icons.py
    "_build_icons.py": "应用图标渲染（PNG 10 档 + 多尺寸 .ico，需隔离 venv 的 Pillow）",
    "_build_icons_platform.py": "各平台图标形态打包（appiconset/icns/hicolor/托盘/文件图标，需隔离 venv）",
    "_uat_user_journey.py": "UAT-B，需真机 WPS（1~2 分钟），发版前手跑",
    "_uat_backup_restore_drill.py": "备份恢复演练，需真机环境，发版前手跑",
    # 2026-09-25 新增（全键盘端到端走查）：补 `docs/reports/新角度审查与双向验证报告_20260925.md`
    # §二.6 / §三 登记的最后一个 ⏳ 未覆盖项。与既有 a11y 门禁的分工：那些验**静态**属性
    # （命中区 / 可访问名 / 对比度），本闸门用**真实按键**走 —— 且必须走浏览器原生输入管道
    # （playwright → CDP Input.dispatchKeyEvent，驱动本机 Edge 故无需下载 chromium），
    # 因为程序化 `el.focus()` 与页面内合成 KeyboardEvent 都不被判为键盘交互，
    # `matches(':focus-visible')` 会给假阴性，把"焦点根本看不见"判成通过。
    # ⚠ 必须用 backend venv 解释器跑（只有那里装了 playwright）：
    # web/backend/.venv/Scripts/python web/backend/run.py --port 8783 --wps simulated
    # web/backend/.venv/Scripts/python.exe tools/_uat_keyboard.py --base http://127.0.0.1:8783
    "_uat_keyboard.py": "全键盘端到端走查（真实按键 + 判别力自检，需 playwright + 后端，约 40s）",
    # 2026-09-06 残留清理：_verify_chart_preserve_real.py / _verify_p0a_fix.py 两个
    # 一次性真机取证脚本（结论已沉淀进测试与 ADR/报告）移入 archive/一次性脚本_20260906/。
}

# (目录, 前缀) 扫描根。tests/ 用原前缀；tools/ 用交付资产前缀。
_SCAN_ROOTS = ((_HERE, _SCAN_PREFIXES), (_TOOLS_DIR, _TOOLS_SCAN_PREFIXES))

# 新增套件时**必须**加进上面的 SUITES。漏收会让该文件即使崩溃也无人知晓
# （2026-08-31 教训：7 个测试文件长期未收录，其中 test_gui_logic.py 崩溃数轮，
#   总入口仍报 ALL PASS）。check_no_orphan_suites() 会在漏收时直接判红。


# ---------------------------------------------------------------------------
# 跳过凭据登记（_SKIP_DECLARED，2026-10-18 P0「假绿通道批」batch-1）
#
# 【2026-10-19 R1-2 上提为单一真值源】判定口径与登记表**已移到**
# ``tests/_skip_declared.py`` —— 同一份判据现在有**两条通道**消费：
#   ① 本地子进程通道（本文件：逐套件子进程 + 退出码/输出计数）；
#   ② CI 单进程通道（``tools/_verify_ci_executed_count.py``：junit 逐文件统计）。
# 两处各写一份 = 同一语义两处漂移的起点（本仓已有同型教训：_TOOLS_DECLARED）。
# 本节只保留**薄包装**（既有调用点与 monkeypatch 能力都不动）。
#
# 裁决口径（主理人 2026-10-18，X 版，`rc=5` 恒红）：
#   failed+error > 0                      → 红
#   rc != 0（含 rc=5）                     → 红
#   executed > 0 & skipped==0            → 绿
#   executed > 0 & skipped>0             → 每条 skip 文案**须带凭据**（A-37 · WP-05）；否则红
#   executed==0 & skipped>0 & rc==0        → 有凭据 SKIPPED；无凭据 红
#   executed==0 & skipped==0               → 红（零用例）
#   executed = passed + failed（**不含 error**：error 是「没跑成的」，不是「跑过的」）
#
# 键必须是**仓库相对路径**（"tests/xxx.py"）：`run_one` 拿到的只有 basename，
# 按 basename 查会让 tests/sub/test_x.py 与 tests/test_x.py 互相遮蔽
# （与 _TOOLS_DECLARED 同一课）。
#
# 缺省为空：登记一条「实际并没全 skip」的凭据会立刻触发过期检查判红
# （校验①是双向的），所以凭据必须由真实的全 skip 现场倒推着填。
# ---------------------------------------------------------------------------
try:
    import _skip_declared as _skip_decl
except ImportError:  # 允许以不同 cwd 运行时回退
    sys.path.insert(0, _HERE)
    import _skip_declared as _skip_decl

# 同一张表对象（不是副本）⇒ 本地通道与 CI 通道看到的登记**永远一致**。
_SKIP_DECLARED: dict[str, dict] = _skip_decl.SKIP_DECLARED
# 四要素：缺一即「从未合格」（与手册 SKIPPED 四要素同构）
_SKIP_FIELDS = _skip_decl.SKIP_FIELDS
# 「环境类」原因的判定词。非环境原因（如「还没写完」）不得登记为跳过凭据——
# 那是覆盖缺口，必须红着，不能用凭据盖住。
_SKIP_ENV_HINTS = _skip_decl.SKIP_ENV_HINTS

# 【§181 轮 · 2026-11-03 · A-11】**本轮**走过内联凭据通道的套件（rel -> 四要素 dict）。
# 与 `SKIP_DECLARED` 那张**长期登记表**分开：内联凭据只对"产生它的那一轮"有效
# （原因往往是第三方的、会自愈的），落进表里就会在下一轮真跑时被判「过期凭据」红。
# 下面的双向对账要认它，`SKIP_REASON=` 留痕行也要复用它 ⇒ 存一份、两处读。
_INLINE_SKIP_DECLARED: dict[str, dict] = {}


def _today():
    """当前日期（唯一时间源；测试 monkeypatch 本函数，禁止读墙钟）。"""
    return _skip_decl.today()


def _skip_declared_verdict(rel_path):
    """返回 ``(verdict, why)``：verdict ∈ {"SKIPPED", "RED", "NONE"}。

    NONE = 未登记；RED = 登记了但不合格（缺字段 / 非环境原因 / 已过期）。

    ⚠ 这里**显式传 now=_today()**：判定实现在共享模块里，若让它自己去读
    自己的时间源，测试对本模块 ``_today`` 的 monkeypatch 就会失效
    （"注入 now 仍过期" 这类用例会假绿）。
    """
    return _skip_decl.skip_declared_verdict(rel_path, now=_today(),
                                             registry=_SKIP_DECLARED)


def _skip_reconcile(all_skip, declared, inline_map):
    """跳过凭据**双向对账**（纯函数，汇总段与测试共用一份口径）⇒ ``(stale, undeclared, inline_ok)``。

    · `stale` = 登记在表里、本轮却**没有**全 skip ⇒ 过期凭据（凭据会腐烂成静默角落，必须红）；
    · `undeclared` = 全 skip 了、但**两条凭据通道都没有** ⇒ 无凭据放行风险，红；
    · `inline_ok` = 走内联通道且**本轮真的全 skip** 的那些 —— 只对当轮有效，不进长期表。

    ⚠ `inline_map` 里"自报了凭据但本轮并没有全 skip"的条目**不进** `inline_ok`
      （那种套件本来就已经 executed>0 判绿/判红了，凭据行只是它顺带打的）⇒
      不存在"自报一行就白拿一个跳过名额"的口子。
    """
    inline_ok = {k for k in inline_map if k in all_skip}
    stale = sorted(set(declared) - set(all_skip))
    undeclared = sorted(set(all_skip) - set(declared) - inline_ok)
    return stale, undeclared, sorted(inline_ok)   # 三值同形（排序列表）：好比对、好打印


def _all_skip_verdict(rel, out):
    """整批跳过（executed==0 且 skipped>0）时的三态判定 ⇒ ``(status, why, entry)``。

    凭据有**两条通道**（口径单源在 `tests/_skip_declared.py`，这里不另写一份）：

      ① 共享登记表 `SKIP_DECLARED`（按文件路径）—— 表达"这个文件在任何环境都全跳过"；
      ② **本轮输出里自报的内联凭据**（§181，与 §104 给 CI 通道那条对称）—— 表达
         "本机常执行、本轮因环境（天气厂商 503 / 夹具不在场）整批跳过"，
         这种形态**表表达不了**：登记 ⇒ 真跑那轮红「过期凭据」；不登记 ⇒ 红「无凭据」。

    两条都拿不到 ⇒ **FAIL**（无凭据的整文件跳过按未覆盖计，铁律②）。
    表里有登记但**不合格**（缺字段 / 非环境原因 / 已过期）⇒ 也 FAIL，**不再**用内联通道救它
    —— 那是我们自己登记错了，必须看得见。
    `entry` 只在走②时非空（四要素原样交给留痕行与对账段复用同一形状）。
    """
    verdict, decl_why = _skip_declared_verdict(rel)
    if verdict == "SKIPPED":
        return "SKIPPED", decl_why, {}
    if verdict == "RED":
        return "FAIL", "all_skipped：" + decl_why, {}
    v2, why2 = _skip_decl.inline_skip_credential(out)
    if v2 == "SKIPPED":
        return "SKIPPED", why2, _skip_decl.parse_inline_skip_credential(out)
    return "FAIL", "all_skipped：" + why2, {}


# pytest 各计数词。**不能用 `(\d+)\s+failed`** 抓失败数：`1 xfailed` 里
# 「xfailed」含「failed」，宽松正则会把 xfail 读成 fail。故一律加 `(?<![a-z])`。
_PYTEST_COUNT_PATTERNS = (
    ("passed", re.compile(r"(\d+)\s+passed")),
    ("failed", re.compile(r"(\d+)\s+(?<![a-z])failed")),
    ("error", re.compile(r"(\d+)\s+errors?\b")),
    ("skipped", re.compile(r"(\d+)\s+skipped")),
    ("xfailed", re.compile(r"(\d+)\s+xfailed")),
    ("xpassed", re.compile(r"(\d+)\s+xpassed")),
)
_LEGACY_COUNT = re.compile(r"(\d+)\s*PASS\s*/\s*(\d+)\s*FAIL")
_LEGACY_COUNT_CN = re.compile(r"(\d+)\s*通过\s*/\s*(\d+)\s*失败")


# pytest 的 `-rs` 摘要行：``SKIPPED [n] <路径>:<行>: <文案>``（同位置同文案的多条合成一行）。
_RE_SKIP_LINE = re.compile(r"^SKIPPED \[(\d+)\] (.+?):(\d+): ?(.*)$")


def _partial_skip_uncredentialed(rel, out, skipped_n):
    """「部分跳过」里没有凭据的 skip 文案 ⇒ ``[(条数, 文案), ...]``；空表 = 每条都有凭据。

    【A-37 · WP-05】此前 ``executed > 0`` 一律绿，skip 只在明细里留一句「非全绿」。
    现在逐条看 ``-rs`` 摘要里**本套件文件**的 skip 文案：内联四要素，或
    ``SKIP_REASON_PREFIXES`` 里登记过的文案前缀，二者任一才算有凭据
    （判定单源在 ``_skip_declared.skip_site_verdict``，这里不另写一套）。
    ⚠ 只认内联与前缀、**不查** ``SKIP_SITES``：摘要行只有 ``文件:行号``、没有用例名。
    ⚠ 取不到摘要行 / 条数对不上 ⇒ 返回一条「无法核对」：判红不猜（无法核对 ≠ 没问题）。
    """
    lines = out.replace("\r\n", "\n").split("\n")
    found, total = [], 0
    for line in lines:
        m = _RE_SKIP_LINE.match(line)
        if not m:
            continue
        n, loc, msg = int(m.group(1)), m.group(2), m.group(4)
        norm = loc.replace("\\", "/")
        if norm != rel and not norm.endswith("/" + rel):
            continue  # 别的文件（如嵌套 pytest 的产物）不归本套件管
        total += n
        found.append((n, msg))
    if not found or total != skipped_n:
        return [(0, "取不到逐条 skip 摘要，或条数对不上（口径 skipped=%d，摘要 %d 条）—— 无法核对凭据"
                % (skipped_n, total))]
    return [(n, msg) for n, msg in found
            if _skip_decl.skip_site_verdict(rel, None, msg)[0] != "SKIPPED"]


def parse_counts_line(text):
    """把套件输出解析成计数 dict；无任何计数行返回 None。

    返回键：passed / failed / error / skipped / xfailed / xpassed / executed / form。

    **`executed` 由本函数从分项重算**（`passed + failed`），不解析输出里的
    `executed=` 字段——否则输出把 executed 算错（含了 error/skipped）时，
    解析器照抄会把错误带进判据。输出行里的 executed 只作展示。

    `warning` 不计入任何计数（`1 passed, 1 warning` 必须解析成 passed=1）。
    """
    if not text:
        return None
    m = _LEGACY_COUNT.search(text) or _LEGACY_COUNT_CN.search(text)
    if m:
        p, f = int(m.group(1)), int(m.group(2))
        return {"passed": p, "failed": f, "error": 0, "skipped": 0,
                "xfailed": 0, "xpassed": 0, "executed": p + f, "form": "legacy"}
    got = {}
    for key, pat in _PYTEST_COUNT_PATTERNS:
        mm = pat.search(text)
        if mm:
            got[key] = int(mm.group(1))
    if got:
        p, f = got.get("passed", 0), got.get("failed", 0)
        return {"passed": p, "failed": f, "error": got.get("error", 0),
                "skipped": got.get("skipped", 0),
                "xfailed": got.get("xfailed", 0), "xpassed": got.get("xpassed", 0),
                "executed": p + f, "form": "pytest"}
    if "no tests ran" in text:
        return {"passed": 0, "failed": 0, "error": 0, "skipped": 0,
                "xfailed": 0, "xpassed": 0, "executed": 0, "form": "pytest-empty"}
    return None


def _parse_counts(out):
    """兼容旧签名：返回 ``(passed, failed)`` 或 None。实现在 parse_counts_line。"""
    d = parse_counts_line(out)
    if d is None:
        return None
    return d["passed"], d["failed"]


# 本轮每个套件的判定记录（run_one 写、main 读）。用于汇总段的**双向对账**：
# 「登记了却没全 skip」= 过期凭据；「全 skip 了却没登记」= 无凭据放行风险。
# 反向校验只能放汇总段：run_one 只看单套件，看不到别的套件是否真的 skip。
_RUN_RECORDS: list[dict] = []


def _dump_suite_output(rel: str, out: str | None) -> str:
    """把套件的**完整输出**落盘到 ``logs/_suite_failures/``（失败时用）。

    为什么需要（2026-10-23）
    ----------------------
    主入口只保留子进程输出的**尾部 10 行** ⇒ 真机套件一旦在整批里失败，
    **失败原因（哪一条判据红了）根本看不到** ⇒ 只能判成"环境性"而无法定位。
    实测：某真机套件在整批里失败过两次、单跑与连跑都全过 ⇒ 每次都只能靠猜。

    ⚠ 【2026-10-23 · F5】文件名**带时间戳**且**保留最近 N 份**
    （此前是**按套件名固定命名** ⇒ 同套件下一次失败**覆盖**上一次
    ⇒ **复现动作会抹掉失败现场**；实测当时 ``logs/_suite_failures/`` 已是空的
    ⇒ 前两次整批失败的证据**已灭失**，无从复盘）。

    :param rel: 套件的仓库相对路径（用作文件名）
    :param out: 完整输出（超时场景为 None ⇒ 只记一行提示）
    :return: 落盘路径（失败也不抛异常 —— 取证不得影响判据）
    """
    try:
        d = os.path.join(_ROOT, "logs", "_suite_failures")
        os.makedirs(d, exist_ok=True)
        base = re.sub(r"[^A-Za-z0-9_.-]", "_", rel)
        p = _unique_log_path(d, base)
        with io.open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("套件：%s\n时间：%s\n" % (rel, time.strftime("%Y-%m-%d %H:%M:%S")))
            fh.write("=" * 60 + "\n")
            fh.write(out if out else "（子进程超时，未取到输出）\n")
        _prune_suite_failures(d)
        return p
    except Exception:  # noqa: BLE001 - 取证失败**绝不能**影响判据
        return ""


def _unique_log_path(d: str, base: str) -> str:
    """生成一个**保证不与既有文件重名**的证据文件路径。

    ⚠ **秒级时间戳不够**（2026-10-23 实测踩到）：同一秒内连续两次失败会落到
    **同一个文件名** ⇒ 后者覆盖前者 ⇒ "不覆盖"这条承诺当场失效。
    ⇒ 时间戳精确到**毫秒**（定长 ⇒ 仍可按名字排序取"最新在前"），
    万一仍撞名再加 ``-2`` / ``-3`` 后缀 ⇒ **绝不覆盖**。
    """
    stamp = "%s-%03d" % (time.strftime("%Y%m%d-%H%M%S"),
                         int(time.time() * 1000) % 1000)
    name = "%s__%s.log" % (base, stamp)
    p = os.path.join(d, name)
    n = 2
    while os.path.exists(p):
        p = os.path.join(d, "%s__%s-%d.log" % (base, stamp, n))
        n += 1
    return p


def _prune_suite_failures(d: str, keep: int = 20) -> int:
    """只保留最近 ``keep`` 份失败证据（按文件名里的时间戳倒序），返回被删份数。

    ⚠ **不得删掉别的套件的证据**：按**完整文件名**排序，**只删同一套件前缀**的旧件
    （每个套件各留 ``keep`` 份）⇒ 证据量有界，且不会"清 A 套件时把 B 套件的现场删了"。
    """
    try:
        names = [n for n in os.listdir(d) if n.endswith(".log")]
    except Exception:  # noqa: BLE001
        return 0
    by_prefix: dict[str, list[str]] = {}
    for n in names:
        prefix = n.rsplit("__", 1)[0] if "__" in n else n
        by_prefix.setdefault(prefix, []).append(n)
    removed = 0
    for prefix, group in by_prefix.items():
        if len(group) <= keep:
            continue
        # 文件名里的时间戳是定长且可比较 ⇒ 直接按名字倒序即"最新在前"
        for old in sorted(group, reverse=True)[keep:]:
            try:
                os.remove(os.path.join(d, old))
                removed += 1
            except Exception:  # noqa: BLE001
                continue
    return removed


def _quiesce_test_copies(phase: str) -> dict:
    """清掉 WPS 实例里**位于系统临时目录**的测试副本残留（F4 治根因）。

    为什么要有它（2026-10-23 · 测试者审查 F4 的**治根因**版）
    ------------------------------------------------------
    真机套件的副本**都叫同一个 basename**（`汇总表.xlsm` / `日报表.xlsm`），
    但在各自 ``mkdtemp`` 出来的**不同目录**里 ⇒ 各套件自己的
    「按本套件路径关簿」**匹配不上上一套留下的副本** ⇒ 残留实例跨套件存活
    ⇒ 下一套打开**同名**文件即触发 WPS 同名冲突（AGENTS.md 明文红线）。

    实测代价（2026-10-23 四轮整批）：每轮 **0~3 套**随机失败，形态是
    「RPC 服务器不可用 / 0 个已保存的工作簿 / 无法枚举工作表」这类
    **与真实原因完全无关**的错误；而**每一套隔离复跑都 ALL PASS**
    ⇒ 典型的「整批红、单跑绿」⇒ 根因在**跨套件残留**，不在产品。

    ⇒ 在**每个真机套件的前后**各清一次：前一次清"上一套留下的"，后一次清
    "本套件可能没关干净的"（超时被杀时尤其重要）。
    ⚠ 判据是**归属**（位于系统临时目录 ⇒ 是测试副本）⇒ **不碰用户自己的文档**
    （它们不在临时目录里）；且实例非空**不**退出（与 run_core 同口径）。
    """
    try:
        from _wps_quiesce import quiesce_test_copies
    except Exception as exc:  # noqa: BLE001 - 助手不可用不得阻断主入口
        return {"closed": [], "ok": False, "error": repr(exc)}
    try:
        res = quiesce_test_copies(timeout=20.0)
    except Exception as exc:  # noqa: BLE001 - 同上
        return {"closed": [], "ok": False, "error": repr(exc)}
    closed = res.get("closed") or []
    if closed:
        print("     [静默化-%s] 清掉残留测试副本 %d 个：%s"
              % (phase, len(closed),
                 "、".join(os.path.basename(str(p)) for p in closed[:3])))
    return res


def run_one(name, script, timeout):
    """跑单个套件，返回 ``(ok, detail, status)``。

    ``status`` ∈ ``{"PASS", "SKIPPED", "FAIL"}``；``ok`` 仅为兼容旧调用保留，
    **只有在 status == "PASS" 时才为 True**。SKIPPED 不是 PASS：
    它表示"一条用例都没执行、但有四要素环境凭据"，必须与 PASS 分开计数
    （B1：三态折叠成布尔会让 SKIPPED 混进"全部 N 个套件通过"，产出假绿）。
    """
    path = os.path.join(_HERE, script)
    if not os.path.exists(path):
        return False, "文件不存在", "FAIL"
    # 重构后包驻 src/monitor_tool：把 src 与项目根一并注入 PYTHONPATH，
    # 各套件 `import monitor_tool` 才能解析（无论以 root 还是 src 为 cwd）。
    _env = os.environ.copy()
    _env["PYTHONPATH"] = os.pathsep.join([
        os.path.join(_ROOT, "src"), _ROOT, os.path.join(_ROOT, "tools"),
        _env.get("PYTHONPATH", ""),
    ]).strip(os.pathsep)
    # 【R0-1 修复 2026-10-19】给每个子进程注入 --basetemp。
    # 为什么（本机实测复现 3/3）：不指定时 pytest 用默认 basetemp
    # （%TEMP%\pytest-of-<user>），收尾阶段 `tmp_path_factory._exit_stack.close()`
    # 会去清理父目录里的 `pytest-current` **目录符号链接**；Windows 上 `os.unlink`
    # 对该链接抛 `PermissionError: [WinError 5]`（_pytest/pathlib.py:353-357 的
    # `cleanup_dead_symlinks` **没有 try/except** —— pytest 9.1.1 在 Windows 上的缺陷）。
    # 该异常穿透 terminal reporter 的 `result = yield`（_pytest/terminal.py:961）
    # ⇒ `pytest_terminal_summary` 永不执行 ⇒ **pytest-cov 的 --cov-fail-under
    # 永不判定**，且连 "N passed" 都不打印（实测 COVERAGE_TABLE: MISSING /
    # SUMMARY_LINE: MISSING / exit=1）—— 一条纯环境性收尾崩溃会把判据变成摆设。
    # 这里走 PYTEST_ADDOPTS 而非改各套件的 __main__ shim：79 个 shim 各改一遍
    # 是 79 个同步点，而 PYTEST_ADDOPTS 是**一处**注入点。
    #
    # ⚠ **按套件给不同路径**（不是共用一个）：--basetemp 指向的目录在 pytest 启动时
    #   会被 `rm_rf` 后重建；共用同一路径时，若某个套件内部又 spawn 了嵌套 pytest
    #   （test_gate_coverage.py 有两处探针），嵌套那次会把**外层正在用的** basetemp
    #   整个删掉 ⇒ 外层的 tmp_path fixture 连带消失 ⇒ 用例假红。
    #   按套件分路径后，嵌套影响被限制在"该套件自己的"目录内。
    # ⚠ 父目录必须**已存在**：pytest 的 `getbasetemp` 用 `basetemp.mkdir(mode=0o700)`
    #   而**不带 parents=True** ⇒ 父目录不存在时直接 FileNotFoundError（实测）。
    #   故用系统临时目录（其本身必然存在）而不是仓库内的相对路径。
    #
    # ⚠⚠ **必须用正斜杠**（`_bt.replace("\\", "/")`）：`PYTEST_ADDOPTS` 是被
    #   `shlex.split()` 按 **POSIX 模式**切的（_pytest/config.py:
    #   `self._validate_args(shlex.split(env_addopts), "via PYTEST_ADDOPTS")`），
    #   POSIX 模式下**反斜杠是转义符** ⇒ `<user>\AppData\Local\Temp\x`
    #   会被切成 `C:UsersZCXAppDataLocalTempx`（分隔符全被吃掉）。
    #   实测后果：basetemp 变成一个**相对路径**，pytest 就在 **cwd（仓库根）**
    #   里建出 `CUsersZCXAppDataLocalTemppytest_suite_xxx` 这样的垃圾目录，
    #   每次跑全套都留一地垃圾（且 `git status` 会被污染）。
    #   正斜杠在 POSIX shlex 下**不转义**（实测原样保留），且 Windows 同样接受。
    _bt = os.path.join(tempfile.gettempdir(),
                       "pytest_suite_" + re.sub(r"[^A-Za-z0-9_.-]", "_", script))
    # 【A-37 · WP-05】再注入 ``-rs``：部分跳过要逐条核对 skip 文案（见
    #   ``_partial_skip_uncredentialed``）。同走这一处注入点，不改各套件的垫片。
    #   实测（pytest 9.1.1）：摘要行**不按终端宽度截断**，长文案里的四要素读得全；
    #   哪天截断了，四要素缺「复核=」⇒ 这条判据判红（fail-closed），不会被读成通过。
    _env["PYTEST_ADDOPTS"] = (
        (_env.get("PYTEST_ADDOPTS", "") + " ")
        + "--basetemp=" + _bt.replace("\\", "/") + " -rs"
    ).strip()
    # 【2026-10-23】子进程输出**强制 UTF-8**：父进程按 UTF-8 解码，
    # 而中文 Windows 控制台默认 **cp936(GBK)** ⇒ 子进程吐 GBK 字节
    # ⇒ 父进程解码成 `U+FFFD` ⇒ **失败现场里的中文全成乱码、读不回来**
    # （实测：真机偶发失败的现场只剩乱码 ⇒ 根因永远查不了）。
    # ⇒ 让子进程**直接吐 UTF-8** ⇒ 父子两侧编码一致 ⇒ 现场可读。
    # ⚠ 各真机套件自带"控制台编码兜底"（errors="replace"）⇒ 改编码不会让它们崩。
    _env["PYTHONIOENCODING"] = "utf-8"
    _env["PYTHONUTF8"] = "1"
    # 【2026-11-03 §177】子进程**无缓冲**：输出走管道时默认是**块缓冲** ⇒ 套件 print 出来
    #   但没 flush 的字节还留在**子进程自己的缓冲区**里，被 kill 的那一刻就随它没了。
    #   超时取证要接的正是这批字节 ⇒ 让子进程边跑边吐（配套判据见
    #   tests/test_failure_evidence.py::test_timeout_dumps_partial_output）。
    _env["PYTHONUNBUFFERED"] = "1"
    t0 = time.time()
    rel = os.path.relpath(path, _ROOT).replace("\\", "/")
    try:
        proc = subprocess.run(
            [sys.executable, path],
            cwd=_ROOT, capture_output=True, text=True, env=_env,
            timeout=timeout, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        # 【2026-10-23】超时时也**留证据**：主入口只保留尾部 10 行
        #   ⇒ 超时的套件根本看不到它停在哪一步。
        # 【2026-11-03 §177 修】此前这里传的是 **None** ⇒ "留证据"只留下一行标题，
        #   而 `.2034` 首红恰恰是"超时 1800s"这一类：没有子进程已产生的输出，
        #   只能重跑 70 分钟才定性出来是上游 503（判据本身没问题，是取证被丢了）。
        #   Windows 下 `subprocess.run` 超时分支会先 `kill()` 再 `communicate()`，
        #   **把残留输出挂回异常对象**（见 CPython run() 源码），所以货一直在，是我们没接。
        _dump_suite_output(rel, ((exc.stdout or "") + (exc.stderr or ""))
                           or "(超时且子进程未产生任何输出)")
        return False, "超时 %ds" % timeout, "FAIL"
    out = (proc.stdout or "") + (proc.stderr or "")
    rc = proc.returncode
    counts = parse_counts_line(out)
    # 【2026-10-23】**失败时把完整输出落盘**（普适修法）。
    #   为什么：主入口只留尾部 10 行 ⇒ 真机套件一旦失败，**失败原因看不到**
    #   （2026-10-23 实测：某真机套件在整批里失败，单跑却全过 ⇒ 因看不到原因
    #    只能判成"环境性"而无法定位）。
    #   ⇒ 落盘全文到 logs/_suite_failures/ ⇒ 失败时直接看那个文件。
    if rc != 0 or (counts and (counts.get("failed", 0) or counts.get("error", 0))):
        _dump_suite_output(rel, out)

    # ------------------------------------------------------------------
    # 判红判序（主理人 2026-10-18 定稿，顺序不可调换）：
    #   ① failed+error>0 → 红   ② rc!=0 → 红   ③ executed>0 → 绿（skipped>0 时每条 skip 须有凭据）
    #   ④ executed==0 & skipped>0 → 凭据决定 SKIPPED/红
    #   ⑤ executed==0 & skipped==0 → 红
    # ①在②之前：「部分失败但 passed>0」若先看 rc 会被 rc=0 的假象放过；
    # ④的 rc==0 看着与②冗余，但它是**模块级 skip（rc=5）不放行**的唯一开关，勿删。
    # ------------------------------------------------------------------
    status, why = "PASS", ""
    if counts is None:
        # 无计数行：只有「空产出」与「非 pytest 形态输出」两种可能
        if not out.strip():
            # 【2026-10-20 补可执行提示】本项目已因此栽过多次：新增套件
            # **漏了 `__main__` 垫片** ⇒ 子进程跑它只定义函数就退出 ⇒ 零输出
            # ⇒ 这里判 EMPTY（红）。而 `pytest tests` 聚合跑**看不出**（用例照跑）
            # ⇒ 两条入口给出相反结论，极易误判成"代码问题"。
            return False, ("EMPTY（进程退出 %d 但零输出）—— 新增 tests/test_*.py "
                           "**必须**带 `__main__` 垫片（pytest.main([__file__, ...])），"
                           "否则本入口逐套件子进程跑它时零输出" % rc), "FAIL"
        else:
            status = "PASS" if rc == 0 else "FAIL"
            why = "" if rc == 0 else "rc=%d" % rc
            if rc == 2:
                # 【§181 · A-11】脚本套件按铁律②用 **rc=2** 表达「环境不具备 ⇒ 显式 SKIP」，
                # 但本通道此前只有 rc==0 / 非 0 两态 ⇒ "天气厂商 503"与"我把产品改坏了"
                # 在门禁里长得**一模一样**（`.2034` 那晚真机批次整批红、证据只能写
                # EXECUTED-FAILED，根子就在这条折叠上）。
                # ⇒ 只有**自带四要素凭据**的 rc=2 才升成 SKIPPED（三态，绝不等于 PASS）；
                #   没凭据的 rc=2 照旧红 ⇒ 本改动**没有**把红洗成灰的能力，只把
                #   「确实无法在本机判定的那一格」从红里摘出来、并四要素留痕。
                v2, why2 = _skip_decl.inline_skip_credential(out)
                if v2 == "SKIPPED":
                    status = "SKIPPED"
                    why = why2
                    _INLINE_SKIP_DECLARED[rel] = _skip_decl.parse_inline_skip_credential(out)
    elif counts["failed"] + counts["error"] > 0:
        status, why = "FAIL", "失败 %d / 收集错误 %d" % (counts["failed"], counts["error"])
    elif rc != 0:
        status, why = "FAIL", {
            5: "零收集或模块级跳过（rc=5，不放宽）",
            2: "收集中断", 3: "内部错误", 4: "用法错误",
        }.get(rc, "rc=%d" % rc)
    elif counts["executed"] > 0 and counts["skipped"] > 0:
        # 【A-37 · WP-05】部分跳过也要凭据：此前「只要有一条执行」就绿，skip 只留一句
        #   「非全绿」。现在逐条看 skip 文案；没有凭据 ⇒ 红（与整文件无凭据跳过同口径）。
        #   凭据齐全 ⇒ 仍 PASS，但明细照旧写明「非全绿」（不是 ALL GREEN）。
        bad = _partial_skip_uncredentialed(rel, out, counts["skipped"])
        if bad:
            status = "FAIL"
            why = ("部分跳过 %d 条无凭据：%s —— 跳过必须带凭据：把四要素"
                   "（原因=…；责任人=…；补跑=…；复核=…）内联进 skip 文案；"
                   "只有 CI 环境的结构性缺失才登记 tests/_skip_declared.py::SKIP_SITES"
                   % (sum(n for n, _m in bad),
                      " ¦ ".join("%d×%s" % (n, m[:70]) for n, m in bad[:3])))
        else:
            status = "PASS"
            why = "非全绿：%d passed / %d skipped（跳过逐条有凭据）" % (
                counts["passed"], counts["skipped"])
    elif counts["executed"] > 0:
        status = "PASS"
        why = ""
    elif counts["skipped"] > 0:
        status, why, _entry2 = _all_skip_verdict(rel, out)
        if _entry2:
            _INLINE_SKIP_DECLARED[rel] = _entry2
    else:
        status, why = "FAIL", "零用例（executed=0 & skipped=0）"
    if (status == "FAIL" and rc == 0 and counts is not None
            and not (counts["failed"] or counts["error"])):
        _dump_suite_output(rel, out)  # 无凭据的部分跳过：退出码 0 但判红，全文留证
    ok = (status == "PASS")

    dt = time.time() - t0
    n = ""
    if counts is not None and counts["executed"] > 0:
        n = "%d passed / %d skipped" % (counts["passed"], counts["skipped"])
    detail = "%s%s  (%.1fs)" % (n or ("rc=%d" % rc), ("  " + why) if why else "", dt)
    if counts is not None:
        detail += ("\n         COUNTS=passed=%d failed=%d error=%d skipped=%d "
                   "executed=%d form=%s"
                   % (counts["passed"], counts["failed"], counts["error"],
                      counts["skipped"], counts["executed"], counts["form"]))
        if counts["executed"] == 0 and counts["skipped"] > 0:
            # B2：红态与 SKIPPED 态**都输出**本行，只改字段值——batch-2 接凭据时
            # 不再改格式（钩子才接得上）。SKIPPED 填真实 who/compensation，
            # 红态明确 evidence=none / compensation=none。
            _entry = ({} if status != "SKIPPED" else
                      (_SKIP_DECLARED.get(rel) or _INLINE_SKIP_DECLARED.get(rel) or {}))
            detail += ("\n         SKIP_REASON=all_skipped evidence=%s compensation=%s"
                       % (_entry.get("who", "none"), _entry.get("compensation", "none")))
    _RUN_RECORDS.append({"name": name, "rel": rel, "ok": ok,
                         "status": status, "counts": counts})
    if status == "FAIL" and rc == 0:
        detail += "  [退出码为 0 但判据判红]"
    if status == "FAIL":
        # 崩溃套件的失败原因只写在它自己的 stdout/stderr 里；不回传几行，
        # 总入口就只会显示一个光秃秃的 rc=1，排查还要再跑一次（2026-09-01 亲历）。
        tail = [ln for ln in out.splitlines() if ln.strip()][-6:]
        if tail:
            detail += "\n         " + "\n         ".join(tail)
    return ok, detail, status


def _listed_suite_basenames():
    """SUITES / E2E_SUITES / PACK_SUITES 的 basename 集合（判定"已收录"的唯一来源）。"""
    listed = {s for _, s, _ in SUITES}
    listed |= {s for _, s, _ in E2E_SUITES}
    listed |= {s for _, s, _ in PACK_SUITES}
    return frozenset(listed)


def _read_repo_text(rel):
    """读取仓库相对路径的前 ``_HEAD_LIMIT`` 字符（工作区通道）。

    ⚠ 只读前 4096 字符是**有意**的：全量闸门会扫 tests/ + tools/ 全部候选文件，
    改成 ``fh.read()`` 会让大文件拖慢每一次跑批。重构时勿"顺手"改掉。
    """
    try:
        with open(os.path.join(_ROOT, *rel.split("/")), encoding="utf-8",
                  errors="replace") as fh:
            return fh.read(_HEAD_LIMIT)
    except OSError:
        return ""


class _IndexReadError(RuntimeError):
    """暂存区内容不可判定（git show 失败/超时）。必须 REFUSE，不得当成空内容。"""


def _git_show_index(rel):
    """读取**暂存区（索引）**里 ``rel`` 的前 ``_HEAD_LIMIT`` 字符。

    F1：staged 检查的路径来自 `git diff --cached`（索引），内容也必须来自索引。
    旧实现用 `_read_repo_text` 读工作区，于是"索引里没标记、工作区补了但忘了
    `git add`"会被放行——而 pre-commit 之外的直接调用没有 stash 兜底。

    三态：正常返回 str（**空文件也是 ""**）；git 失败/超时抛
    ``_IndexReadError``，由调用方转成 REFUSE。判据看 **rc**，不看内容是否为空：
    0 字节文件 `git show` 返回空串且 rc=0，把它当"读失败"会制造假红。
    """
    try:
        proc = subprocess.run(
            ("git", "show", ":" + rel),
            cwd=_ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30, check=False,
        )
    except Exception as e:                                  # noqa: BLE001
        raise _IndexReadError("git show :%s 异常：%r" % (rel, e)) from e
    if proc.returncode != 0:
        err = " ".join((proc.stderr or "").split())[:200]
        raise _IndexReadError("git show :%s 失败 rc=%d：%s"
                              % (rel, proc.returncode, err))
    return (proc.stdout or "")[:_HEAD_LIMIT]


def _classify_paths(paths, *, read_text, suites, tools_declared):
    """把「仓库相对路径」分类为 orphans / declared，并返回被检查的测试资产数。

    **纯函数**：不读磁盘、不调 git；文件内容经 ``read_text(rel)`` 注入，
    收录集合经 ``suites`` / ``tools_declared`` 注入。这样 ``tmp_path`` 就能测，
    不需要 subprocess，也不会出现"测试里再造一个扫描器"的双真源。

    F2：**basename 只在顶层（``tests/x.py`` / ``tools/x.py``）算数**。子目录里
    同名文件（``tests/sub/x.py``）不得因 basename 命中 SUITES 而被判"已登记"——
    `run_one` 只跑顶层，子目录文件"已登记但永不执行"正是遮蔽形态。
    子目录文件必须**相对路径**本身出现在登记表里（``tests/sub/x.py``）才算 declared。

    返回 ``(orphans, declared, examined)``：
      · orphans  —— 既未收录、也未显式声明的真孤儿；
      · declared —— 已声明（``_TOOLS_DECLARED`` 或文件内 ``NOT_IN_SUITES``）；
      · examined —— 被扫过的**测试资产**数（前缀匹配的 .py），
                    不含 ``src/x.py`` 这类非测试路径——否则 SKIP 的
                    ``examined=0`` 会被非测试文件污染。
    """
    # 用 _SCAN_ROOTS 的目录名建 map（不读 _HERE 当前值）：测试 monkeypatch
    # `_HERE` 时不会把 prefix_map 打空，避免"没检查"伪装成"没有孤儿"。
    prefix_map = {os.path.basename(d): p for d, p in _SCAN_ROOTS}
    orphans, declared, examined = [], [], 0
    for raw in paths:
        rel = (raw or "").replace("\\", "/").strip()
        if not rel:
            continue
        parts = [p for p in rel.split("/") if p not in ("", ".")]
        if not parts:
            continue
        # 目录层排除：__pycache__ / 隐藏目录（与 _scan_dir 的 dirs[:] 过滤同源）
        if any(p == "__pycache__" or p.startswith(".") for p in parts[:-1]):
            continue
        prefixes = prefix_map.get(parts[0])
        if prefixes is None:                    # 不在扫描根内（src/ docs/ web/…）
            continue
        fn = parts[-1]
        if not fn.endswith(".py") or not fn.startswith(prefixes):
            continue
        examined += 1
        # F2：顶层才允许 basename 命中；子目录必须相对路径在表内。
        top_level = len(parts) == 2
        registered = (
            (top_level and fn in suites)
            or rel in suites
            or (top_level and fn in tools_declared)
            or rel in tools_declared
        )
        if registered:
            declared.append(rel)
            continue
        if "NOT_IN_SUITES" in read_text(rel):
            declared.append(rel)
            continue
        orphans.append(rel)
    return orphans, declared, examined


def _classify_orphans(paths, *, read_text, suites, tools_declared):
    """``_classify_paths`` 的薄包装：只返回孤儿（供 pre-commit / 单元测试使用）。"""
    orphans, _declared, _examined = _classify_paths(
        paths, read_text=read_text, suites=suites, tools_declared=tools_declared)
    return orphans


def _scan_dir(directory, prefixes):
    """递归扫描目录下（含子目录）的候选脚本，返回 (orphans, declared)。

    ``orphans``  —— 既不在任何套件清单、也没有显式声明的「真孤儿」；
    ``declared`` —— 已显式声明「不由本入口执行」的脚本（必须在 [SKIP] 段列出，
                    否则「声明」就成了新的静默角落：登记了等于跑了）。

    【2026-09-17 改造】``os.listdir`` → ``os.walk``：支持 tests/ 与 tools/
    下沉子目录后仍能发现所有 test_*/verify_*/_uat_* 文件，避免门禁静默削弱。
    【2026-10-18 batch-2】分类规则收敛到 ``_classify_paths``：磁盘扫描、
    暂存区检查、tools 登记检查三处共用同一套前缀/声明判定，避免"钩子判绿、
    全量判红"的双真源分裂。报告用相对路径。
    """
    if not os.path.isdir(directory):
        return [], []
    top = os.path.basename(directory)
    repo_paths, labels = [], {}
    for root, dirs, files in os.walk(directory):
        # 跳过缓存与隐藏目录，避免误扫 __pycache__ / .git 等
        dirs[:] = [d for d in dirs if d != "__pycache__" and not d.startswith(".")]
        for fn in sorted(files):
            if not fn.endswith(".py") or not fn.startswith(prefixes):
                continue
            rel = os.path.relpath(os.path.join(root, fn), directory).replace("\\", "/")
            repo_rel = "%s/%s" % (top, rel)
            repo_paths.append(repo_rel)
            labels[repo_rel] = rel
    orphans, declared, _examined = _classify_paths(
        repo_paths,
        read_text=_read_repo_text,
        suites=_listed_suite_basenames(),
        tools_declared=_TOOLS_DECLARED,
    )
    return [labels[p] for p in orphans], [labels[p] for p in declared]


def check_no_orphan_suites():
    """结构性防漏：扫描 tests/ + tools/ 下未被任何套件清单收录的测试资产。

    【2026-09-05 P1】扫描范围从 tests/ 扩到 tests/ + tools/（各目录前缀见
    _SCAN_ROOTS）。tools/ 下的 UAT/校验脚本此前完全不在任何闸门内。

    返回未收录文件列表（tools/ 的以 "tools/<名>" 标注）。存在孤儿套件时总判定
    直接判红——宁可吵闹，也不要再出现「某套件崩溃数轮而总入口报 ALL PASS」的假绿。
    """
    orphans = []
    for directory, prefixes in _SCAN_ROOTS:
        found, _declared = _scan_dir(directory, prefixes)
        for fn in found:
            orphans.append(fn if directory == _HERE else "tools/%s" % fn)
    return orphans


def check_suite_main_shims():
    """``SUITES`` 里每个脚本都必须带 ``if __name__ == "__main__":`` 垫片。

    返回缺垫片的脚本名列表（空 = 全都有）。

    为什么要在**开跑前**判：本入口以 ``py -3 tests/<f>.py`` 逐套件起子进程
    （``_run`` 的路径解析就是 ``os.path.join(_HERE, script)``）。缺垫片的文件
    **只定义函数就退出 0、零输出** —— 子进程层虽已能识别 EMPTY 并判红
    （见 ``_run`` 里的 EMPTY 分支，2026-10-18 P0 batch-1 立），但那要等**整批跑完**
    才暴露：真机批次约 1 小时。2026-11-22 §389 新增套件漏垫片，就是这么白跑一轮。

    开跑前判一遍 ≈ 1 秒，代价几乎为零；这不是替代 EMPTY 判据，而是把同一缺陷
    的发现点前移到**代价最小**的位置（EMPTY 仍是最后一道网）。

    ⚠ 只查"有没有这个字符串"，不做 AST 判定：垫片形态在本仓高度统一
    （``import pytest; sys.exit(pytest.main([__file__, "-q"]))``），而字符串判据的
    漏报方向是"有字符串但没真跑"—— 那种情况仍会被子进程 EMPTY 判据咬住。
    """
    missing = []
    for _name, script, *_rest in SUITES:
        p = os.path.join(_HERE, script)
        try:
            with open(p, encoding="utf-8") as f:
                src = f.read()
        except OSError:
            # 文件缺失由「文件不存在」分支与孤儿闸门负责，不在这里重复报同一件事。
            continue
        if 'if __name__ == "__main__":' not in src:
            missing.append(script)
    return missing


def check_runtime_deps():
    """开跑前的**解释器依赖**检查：缺 pytest ⇒ 返回指路文案（否则返回 None）。

    为什么必须在开跑前判（2026-11-23 §392 实测）：本入口用 ``sys.executable`` 逐套件起
    子进程。系统 Python 从 3.14.6 漂到 3.14.9 后**没装项目依赖** ⇒ 每个套件都
    ``ModuleNotFoundError: No module named pytest`` ⇒ **134 个套件同时红、0 passed**。
    那种读数与代码无关，却最容易被误读成"我的改动炸了整批"（本仓既有纪律：
    整批红先取证再定性）—— 而真因只是一句依赖缺失。

    ⇒ 与孤儿套件 / 垫片闸门同款：**开跑前 1 秒显式 REFUSE(2) 并指路**，不制造 134 连红。
    判据取 ``import pytest`` 的**真实可导入性**（不看 ``pip list`` 文本、不看路径约定）。
    """
    try:
        import pytest  # noqa: F401  —— 这里只判"能不能 import"
    except Exception as exc:
        return ("当前解释器没有 pytest（%r）：%s" % (sys.executable, exc)
                + chr(10) + "         本入口逐套件起子进程 ⇒ 全部套件都会以"
                " `No module named pytest` 判红，红因与代码无关。" + chr(10)
                + "         请改用 venv 解释器："
                "web/backend/.venv/Scripts/python.exe tests/run_all_tests.py" + chr(10)
                + "         或统一走入口：py -3 tools/dev.py test")
    return None


def check_tools_declared():
    """tools/ 下应登记却未进 ``_TOOLS_DECLARED`` 的脚本（返回仓库相对路径）。

    与孤儿检查同源（``_classify_paths``），只是把视角放在 tools/ 的登记完整性上。
    纯文件系统扫描，无 ``None`` 三态——目录读不到就是空列表，不需要调用方处理
    "不可判定"分支（那是 ``_staged_paths`` 的语义，别套用到不适用处）。

    返回值用 ``tools/<相对路径>`` 而不是 basename：``_TOOLS_DECLARED`` 以 basename
    为键，两个子目录同名文件会互相遮蔽，报错只给 basename 会让人找错文件。
    """
    if not os.path.isdir(_TOOLS_DIR):
        return []
    top = os.path.basename(_TOOLS_DIR)
    repo_paths = []
    for root, dirs, files in os.walk(_TOOLS_DIR):
        dirs[:] = [d for d in dirs if d != "__pycache__" and not d.startswith(".")]
        for fn in sorted(files):
            if not fn.endswith(".py") or not fn.startswith(_TOOLS_SCAN_PREFIXES):
                continue
            rel = os.path.relpath(os.path.join(root, fn), _TOOLS_DIR).replace("\\", "/")
            repo_paths.append("%s/%s" % (top, rel))
    orphans, _declared, _examined = _classify_paths(
        repo_paths,
        read_text=_read_repo_text,
        suites=_listed_suite_basenames(),
        tools_declared=_TOOLS_DECLARED,
    )
    return orphans


def _staged_paths():
    """本次提交（暂存区）涉及的文件列表，相对仓库根、正斜杠分隔。

    只取 ACMR（新增/新增副本/修改/重命名）—— 删除的文件没有"漏登记"问题。
    读暂存区而非工作区：这正是 pre-commit 的语义（钩子跑在提交那一刻）。

    三态（**不要把 "" 与 "读不到" 混为一谈**）：
      · ``list``（可空）—— git 可判定；空列表 = 本次没有暂存文件；
      · ``None``        —— 无法判定（异常 / 超时 / returncode != 0）。
    ``check=False`` 是显式的：旧实现丢弃 stderr 且把失败当空列表，钩子会
    静默放行（2026-10-06 留痕的那类"最坏失效形态"）。
    """
    try:
        proc = subprocess.run(
            ("git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"),
            cwd=_ROOT, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30, check=False,
        )
    except Exception as e:                                  # noqa: BLE001
        print(f"! 孤儿套件前置检查：git 暂存区读取失败，无法判定（拒绝静默放行）：{e!r}")
        return None
    if proc.returncode != 0:
        err = " ".join((proc.stderr or "").split())[:200]
        print("! 孤儿套件前置检查：git diff --cached 失败 rc=%d：%s"
              % (proc.returncode, err))
        return None
    return [ln.strip().replace("\\", "/") for ln in proc.stdout.splitlines() if ln.strip()]


def check_no_orphan_in_staged(staged_paths):
    """**只**检查本次提交涉及的测试资产是否未收录（pre-commit 钩子用）。

    返回 ``(orphans, examined)``；内容不可判定时返回 ``(None, 0)`` 由调用方 REFUSE。
    ``examined`` 是本次暂存里被扫过的**测试资产数**，不是 orphans 数——调用方靠它
    区分「本次没有测试资产」（纯文档提交，正常 SKIP）与「查了 N 个、干净」（PASS）。
    只看 orphans 是否为空无法区分两者。

    F1：内容读**索引**（`git show :rel`），不读工作区。否则"索引里没标记、工作区
    补了但忘了 `git add`"会被放行；而 pre-commit 之外的直接调用没有 stash 兜底。

    ## 为什么不用 check_no_orphan_suites()（全量）直接挂钩子

    全量版扫的是**磁盘当前状态**，不问"这些文件是否与本次提交有关"。挂到
    pre-commit 上会造成严重误报：**只要磁盘上存在任何一个未暂存的孤儿测试文件，
    任何无关提交都会被拦死**。本项目是多人并行协作（同一时刻有人在写新测试、
    有人在改文档），半成品测试文件几乎一直存在 —— 实测（一次性仓库，8 场景）
    提交一个完全无关的 .md 也会被判红，全队提交通道直接堵死。

    而全量检查的**价值**恰恰在于"提交那一刻就拦住漏登记"，全量搬进钩子等于
    把这个价值连同误报一起放大。故本函数按提交范围收窄：
    **本次提交涉及 且 未收录** 才判红。

    ## 刻意不覆盖的场景（取舍，勿当 bug 去"修坏"）

    写好了孤儿文件却**一直不提交** —— 钩子不会拦它。此时兜底靠的是：
      · `py -3 tests/run_all_tests.py`（全量，每次跑批都查）
      · 发版前的 `release-gate`（它跑 `run_all_tests.py --with-e2e --with-pack`）
    **没有第三层**：`CI quick-gate` 是 `pytest tests`，不执行本函数，不要写
    「CI 兜住孤儿」——那句话在 2026-10-07 迁移后就不成立了。
    这是**有意取舍**：宁可漏一个长期孤儿（会被全量入口抓到），也不误伤全队
    每一次提交。

    判红时同样区分"刚新建"与"历史遗留"两种情形，给出对应动作（见 main 的打印）。
    """
    try:
        orphans, _declared, examined = _classify_paths(
            staged_paths,
            read_text=_git_show_index,
            suites=_listed_suite_basenames(),
            tools_declared=_TOOLS_DECLARED,
        )
    except _IndexReadError as e:
        # 不可判定 ≠ 干净：返回 None，由 main 转 REFUSE(2)。
        print("! 孤儿套件前置检查：索引内容不可判定（拒绝静默放行）：%s" % e)
        return None, 0
    return orphans, examined


def declared_scripts():
    """返回已显式声明「不由本入口执行」的脚本清单 [(显示名, 原因)]。

    与 check_no_orphan_suites() 成对使用：一个管「没登记的判红」，
    一个管「登记了的必须可见」——否则声明就成了新的静默角落。
    """
    out = []
    for directory, prefixes in _SCAN_ROOTS:
        _orphans, declared = _scan_dir(directory, prefixes)
        for fn in declared:
            why = _TOOLS_DECLARED.get(fn, "文件内 NOT_IN_SUITES 标记")
            out.append(("tools/%s" % fn if directory != _HERE else fn, why))
    return out


def _git_head() -> str | None:
    """取当前 HEAD 的**全长**哈希；拿不到 ⇒ ``None``（**绝不编造**）。

    【§265 · A-32②】批次身份里的 ``head`` 就是它。为什么必须是**全长**：
    读侧拿 `git_state()` 的 40 位去比，短哈希只能在**比较函数**里做前缀兼容；
    反过来（这里写短的、那边写长的）会让"看起来不同"混进判据。

    ⚠ 拿不到 git（源码包 / CI 浅克隆 / git 不在 PATH）⇒ 返回 None，
      身份里就**少这个键** ⇒ 读侧据此报「这一格靠不住」，而不是报「不一致」。
    """
    try:
        cp = subprocess.run(["git", "rev-parse", "HEAD"], cwd=_ROOT,
                            capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=30)
        if cp.returncode == 0:
            return (cp.stdout or "").strip() or None
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _persist_run_records(results, run_records, path=None, *,
                         exit_code=None, with_e2e=None,
                         archive_to=None, identity=None) -> str:
    """把逐套件结果落盘（``logs/e2e_run_records.json``）；返回写入的路径。

    【2026-10-23 · F9】抽成独立函数的理由：落盘是本轮 F9 证据链的**写**那一半，
    若它只以「``main()`` 里的一段内联代码」存在 ⇒ **无法被行为级守卫直接测到**
    （读源码找字面量是 ADR-6 明令禁止的写法）⇒ 那条缺口会一直敞着：
    有人把落盘删掉，证据文件仍会生成，只是 ``suites`` 静默变空 ⇒ **看起来还是绿的**。
    ⇒ 故必须能被**直接调用**并观察产物。

    ⚠ 格式在 ``tests/_run_records.py``（与读侧共用一份 ⇒ 单一事实源）。
    ⚠ ``exit_code`` / ``with_e2e`` 是**本轮身份**：读侧靠它交叉核对
    "这份记录是不是本轮产生的" ⇒ 防"上一轮的记录"被贴到"本轮的 rc"上。

    【§265 · A-32②】``identity`` 是**更细一层的身份**（:func:`_run_records.new_identity`
    产出：runId / head / startedAt）。上一段那两个键只能区分"结果类别"——
    **两次都是 rc=0 的批次在上面完全重合** ⇒ 换了代码再跑一批也看不出来。
    ``identity`` 缺省 ⇒ 不写这个键（旧格式逐字不变）。

    【2026-10-30 · F-3】**真机批次顺手归档**：``path`` 指向的实时文件会被**下一轮
    任何批次**覆写（主套件重跑 ⇒ ``withE2E=false``）⇒ 若之后才写 E2E 证据，
    读侧只能看到"与本轮不符" ⇒ 摘要被置空 ⇒ 这一轮的真机覆盖**永久丢失**。
    ⇒ ``with_e2e=True`` 时另存一份 ``e2e_run_records.withE2E.json``：
      · 生产调用（``path=None``）默认存到仓库 ``logs/``；
      · 测试传了自定义 ``path`` ⇒ 只有显式给 ``archive_to`` 才归档
        （否则跑测试会去写仓库里那份真实归档，污染证据链）。
    """
    p = path or os.path.join(_ROOT, RUN_RECORDS_REL)
    rows = build_rows(results, run_records)
    write_run_records(rows, p, exit_code=exit_code, with_e2e=with_e2e,
                      identity=identity)
    if with_e2e:
        dst = archive_to
        if dst is None and path is None:
            dst = os.path.join(_ROOT, RUN_RECORDS_ARCHIVE_REL)
        if dst is not None:
            # 归档是旁路（archive_run_records 自己吞掉失败）：取证不该打断批次
            archive_run_records(src=p, dst=dst)
    return p


def _classify_batch(results, *, stale, undeclared, orphans):
    """三态汇总：把逐套件结果 + 凭据类问题折算成「退出码 + 三组名单」。

    返回 ``(rc, passed_n, failed, skipped_suites, veto)``：

    * ``failed`` 只收 ``status == "FAIL"``，外加**凭据类问题**（过期跳过凭据 /
      未登记的整文件跳过 / 未收录套件）—— 后者本来就是门禁漏洞，必须与真失败同列。
    * ``skipped_suites`` 只收 ``status == "SKIPPED"``：一条用例都没执行、但**自带
      四要素凭据**。按 B1 它不进通过数、也不给 ALL PASS；按设计它**可放行**
      （rc=0），但文案必须标"非全绿"。
    * ``veto``：**半数及以上被跳过** ⇒ 这批实际上没验到什么 ⇒ 判红并说明。
      没有这条护栏时「160/163 跳过」也会绿（只有 3 个套件真跑过），而调用方
      会拿 rc=0 去写凭据、进而放行发版 —— 那是本仓最忌讳的假绿。

    为什么抽成纯函数：三条判定（真失败 / 有凭据跳过 / 多数跳过）互相耦合，埋在
    ``main()`` 的百余行里既无法单测、也无法注入缺陷做判别力实证
    （ADR-6：行为判据优先 —— 纯函数能被真实调用，不是"读源码做字面断言"）。

    【§333 · A-35 闭环】此前 ``failed`` 用 ``not ok`` 收集，而 ``ok`` 按设计只在
    PASS 时为 True ⇒ SKIPPED 恒被计入 failed ⇒ 下面那条"有凭据可放行"的分支
    成了**不可达的死代码**，日志还把"环境不具备"与"改坏了"混成同一句失败套件。
    """
    failed = [n for n, _ok, _d, _s in results if _s == "FAIL"]
    skipped = [n for n, _ok, _d, _s in results if _s == "SKIPPED"]
    passed_n = sum(1 for _n, _ok, _d, _s in results if _s == "PASS")
    if stale:
        failed.append("过期跳过凭据(%s)" % "、".join(stale))
    if undeclared:
        failed.append("未登记的整文件跳过(%s)" % "、".join(undeclared))
    if orphans:
        failed.append("未收录套件(%s)" % "、".join(orphans))
    if failed:
        return 1, passed_n, failed, skipped, None
    total = len(results)
    if skipped and total and len(skipped) * 2 >= total:
        return (1, passed_n, failed, skipped,
                "%d/%d 套件被跳过（≥一半）⇒ 这批没验到什么" % (len(skipped), total))
    return 0, passed_n, failed, skipped, None


def _run_suites(plan, e2e_names, partial_sink=None):
    """按计划跑套件并逐条汇报；返回 ``[(name, ok, detail, status), ...]``。

    抽成独立函数（2026-10-23 · F4）的原因：真机套件**前后**要各调一次
    「测试副本残留清理」⇒ 这条**接线**必须有**行为级**守卫钉住
    （读源码找字面量是 ADR-6 明令禁止的写法）⇒ 接线必须能被**直接调用**。

    :param partial_sink: 可选回调 ``(results, run_records) -> None``，**每跑完一个套件
        调一次**（§237 · A-18 ②：把半程快照原子落盘 ⇒ 批次被砍也有读数）。
        ``None`` = 不落半程（选跑模式默认如此：局部结果不该覆盖全量证据链）。
    """
    results = []
    _e2e_snap = None          # E2E 基准夹具哈希快照（首套件前建立，逐套件复核）
    for name, script, timeout in plan:
        is_e2e = name in e2e_names
        if is_e2e and _e2e_snap is None:
            _e2e_snap = _e2e_fixture_snapshot()
        if is_e2e:
            # 【2026-10-23 · F4 治根因】套件**之前**先清掉上一套留下的测试副本残留
            # （上一套超时被杀 ⇒ 残留实例跨套件存活 ⇒ 下一套打开**同名**文件即冲突）。
            _quiesce_test_copies("前")
        ok, detail, status = run_one(name, script, timeout)
        if is_e2e:
            # 套件**之后**再清一次：把本套件可能没关干净的残留（含超时被杀的情形）
            # 带走 ⇒ 不让它连累后面的套件（一个残留能毁掉后面一串）。
            _quiesce_test_copies("后")
        if is_e2e and _e2e_snap is not None:
            # 【E2E 基准污染守卫】谁污染基准，谁背上 FAIL——而不是让下一个套件背锅。
            drifted = sorted(k for k, v in _e2e_fixture_snapshot().items()
                             if _e2e_snap.get(k) != v)
            if drifted:
                ok, status = False, "FAIL"
                detail = (detail + ";" if detail else "") + (
                    "基准夹具被本套件污染（sha256 变化）：%s"
                    % "、".join(drifted[:6]))
                print("  ! 基准污染：以上列出的夹具文件在本次套件运行后哈希变化，"
                      "请从该套件排查工作目录逃逸/误写基准。")
        results.append((name, ok, detail, status))
        _tag = {"PASS": "OK  ", "SKIPPED": "SKIP", "FAIL": "FAIL"}[status]
        print("  [%s] %-16s %s" % (_tag, name, detail))
        if partial_sink is not None:
            # §237 · 台账 A-18 ②：每跑完一个套件就把**半程快照**原子落盘一次。
            # 为什么：原来只在批次末尾写一次 ⇒ 批次被砍（超时 / 断网 / 被杀）= **零读数**
            # ⇒ "跑到第几个、哪几个过了"永久丢失。落盘是**旁路**：失败只打印，不改判据。
            try:
                partial_sink(results, _RUN_RECORDS)
            except Exception as _e:  # noqa: BLE001 - 取证失败不影响判据
                print("  [提示] 半程快照落盘失败（不影响判据）：%r" % (_e,))
    return results


def _acquire_batch_lock(with_e2e: bool):
    """带 ``--with-e2e`` 时抢一把**真机批次互斥锁**。

    为什么需要（2026-10-23 实测，两轮整批各挂 1 个套件）
    --------------------------------------------------
    同机**两个会话**并发跑真机批次 ⇒ ① 抢 COM（``RPC 服务器不可用``）；
    ② **共用同一条残留清理层**（``_quiesce_test_copies`` 按「位于系统临时目录」
    判副本归属）⇒ **A 批次的清理会关掉 B 批次正开着的副本** ⇒ 两批次**互相破坏**。
    ⇒ 现象：整批红、单跑绿，且**失败套件会「游走」**。

    ⇒ 这里**响亮拒绝**，而不是让两个批次互相踩到最后一秒。

    ⚠ **只在带 ``--with-e2e`` 时才抢**：主套件是纯 CPU、不碰 WPS ⇒
    不该被"有人在跑真机"挡住（否则一个真机批次会让所有开发者都跑不了主套件）。

    :returns: 已持有的锁对象；**不需要锁**时返回 ``None``。
    :raises BatchLockError: 抢不到锁（= 已有一个真机批次在跑）。
    """
    if not with_e2e:
        return None
    try:
        lock = BatchLock.acquire()
    except BatchLockError as exc:
        print("  [FATAL] %s" % exc)
        print("         ==== 总判定: REFUSE（已有真机批次在跑）====")
        raise
    print("  [LOCK] 真机批次互斥锁已持有：%s" % lock.path)
    # 进程退出时释放（atexit 覆盖所有 return 路径；进程被杀时由 OS 兜底）
    import atexit
    atexit.register(lock.release)
    return lock


_ONLY_SCRIPTS_PREFIX = "--only-scripts="
#: 【§237 · A-18 ②】测试用逃生口：把逐套件记录写到**别处**（等号形态，理由同下）。
_RECORDS_PATH_PREFIX = "--records-path="


def _parse_records_path(argv):
    """取 ``--records-path=<文件>``；未给返回 ``None``（= 用仓库默认的 ``logs/e2e_run_records.json``）。

    为什么会有这个开关（§237）：守「半程快照」的行为判据必须**真跑一次编排器并中途杀掉它**，
    而那一跑若写仓库默认路径 ⇒ 会覆写真实证据文件（`logs/e2e_run_records.json` 是证据链的输入）。
    ⇒ 只给测试一个显式出口，**默认行为一个字不变**；重复给 ⇒ 返回 ``""``（用法错误，见调用方）。
    """
    vals = [a[len(_RECORDS_PATH_PREFIX):] for a in argv
            if a.startswith(_RECORDS_PATH_PREFIX)]
    if not vals:
        return None
    return vals[0] if len(vals) == 1 else ""


def _parse_only_scripts(argv):
    """取 ``--only-scripts=a.py,b.py`` 的值；未给返回 None，重复给返回 ""（用法错误）。

    为什么是**等号形态**而非 ``--only-scripts a.py``：本入口历来手工解析 argv
    （见下方 ``unknown`` 过滤），空格形态会让值看起来像一个未知位置参数；
    等号形态一处解析、一处报错，不会出现"--only-scripts 被吞、结果跑成全量"的
    静默歧义（开发日志_卷7 记过一次同类事故：``--only X`` 被吞）。
    """
    vals = [a[len(_ONLY_SCRIPTS_PREFIX):] for a in argv
            if a.startswith(_ONLY_SCRIPTS_PREFIX)]
    if not vals:
        return None
    return vals[0] if len(vals) == 1 else ""


#: 「本轮造的目录」与「上一轮遗留的」之间的判定余量（秒）。
#: 为什么要有余量：批次开始时刻与各套件真正 ``mkdtemp`` 之间隔着锁、注入、前序套件，
#: 而文件系统时间戳精度有限 ⇒ 取 2 秒**只往「多保留一点」的方向偏**（宁可留现场，不可删掉证据）。
EVIDENCE_SLACK_SECONDS = 2.0


def fixture_cleanup_keep_since(results, e2e_names, batch_t0,
                               slack=EVIDENCE_SLACK_SECONDS):
    """真机批次**有套件判红** ⇒ 返回「保留线」时间戳（收尾清扫**不许**删本轮造的夹具工作目录）；
    没有真机失败 ⇒ 返回 ``None``（照旧全清，堆积不跨轮累积）。

    为什么需要这条判据（2026-11-02 §170 实测）
    -----------------------------------------
    那一轮 CI 上 ``E2E 多期规格`` 判红，日志里明写「现场保留：…\\_e2e_rounds_A_r5iw_afa」，
    但同一个批次的收尾那句 ``[CLEAN] 真机夹具临时目录：已删 222 个`` 把那个目录**一并扫掉**
    ⇒ 事后取证无从下手，只能靠「本机重跑一次」定性。
    ⇒ 「有失败就保留现场」不能是口头纪律 —— 摘掉它必须让测试变红（见
    ``tests/test_failure_evidence.py`` 的五格与那条变异）。

    ⚠ **只认 ``status == "FAIL"``，不认 ``not ok``**（独立复核 §172 当场抓出来的）：
    ``run_one`` 的 ``ok`` 在 ``SKIPPED`` 时也是 False，而 SKIPPED 的语义是「**没有四要素凭据的一条跳过**」
    —— 它既不是失败、也没有产生任何现场。按 ``not ok`` 判会同时犯两条错：
    ① 把"跳过"当"判红"报出来（AGENTS 铁律：SKIPPED ≠ FAIL 必须可区分）；
    ② 在结构性跑不了真机的那台机器上（§163 ``WPS_IDLE=NOT_DRIVEABLE`` 那一族）**每一轮都开保留窗口**
    ⇒ 收尾永远清不干净 ⇒ 本条要防的 %TEMP% 堆积被我们自己重新造出来。

    :param results: ``_run_suites`` 的产出，逐项 ``(套件名, ok, 详情, status)``
        —— 判定只看第四项 ``status`` ∈ ``{"PASS", "SKIPPED", "FAIL"}``
    :param e2e_names: ``E2E_SUITES`` 的套件名集合（**只有真机套件的失败才值得留现场**：
        纯 CPU 套件失败时留下的目录里没有任何 WPS 侧产物，留着只会变成堆积）
    :param batch_t0: 本轮批次开始时刻（``time.time()``）
    :return: ``(keep_since | None, 判红的真机套件名 list)``
    """
    failed = [str(name) for name, _ok, _d, status in results
              if name in e2e_names and status == "FAIL"]
    if not failed:
        return None, []
    return batch_t0 - slack, failed


def _enable_line_buffered_stdout() -> None:
    """把本进程的文本流切成**行缓冲**（A-18 的根因修法 · §219）。

    为什么（本地 A/B 实测，不是推测）：CI 的「发版门禁」那一步把编排器的输出接进**管道**
    （不是 TTY），而 Python 的文本 stdout 在管道上是**块缓冲**（约 8KB）⇒ 真机批次跑到一半
    被 runner 砍掉时，缓冲区里那几十条逐套件进度行**一个字都没落进日志** —— 这正是 run 2011
    「批次之后零进度行、事后无法定性」的成因（A-18）。
    本机同形复现：`python tests/run_all_tests.py --only-scripts=test_run_core_fake.py > 文件`
    ⇒ 前 28 秒文件恒为 **0 字节**，进程一退出立刻跳到 35771 字节（§219 现取）。
    ⇒ 行缓冲之后每条进度**当场可见**；这条改动的判别力由
    `tests/test_batch_progress_visibility.py` 守住（要求"子进程还在跑就必须读到进度行"）。

    拿不到可重配置的文本流（例如被别的测试替换过 sys.stdout）时**什么都不做**：
    没有判定依赖这里，静默降级比把编排器弄炸更符合本仓口径。
    """
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(line_buffering=True)
        except (AttributeError, ValueError):
            pass


def main(argv=None):
    _enable_line_buffered_stdout()
    argv = list(sys.argv[1:] if argv is None else argv)
    with_e2e = "--with-e2e" in argv
    with_pack = "--with-pack" in argv
    # 2026-10-06（C 项落地）：--with-web 追加 Web 后端契约（pytest，经工程 venv）。
    with_web = "--with-web" in argv
    # 批次开始时刻：给「有真机套件判红 ⇒ 保留现场」那条判定当分界（本轮造的夹具工作目录不删、
    # 上一轮遗留的照删）—— 理由与口径见 `fixture_cleanup_keep_since` 的 docstring。
    _batch_t0 = time.time()
    # 【2026-10-30 · W1-7/Q-4】按脚本清单选跑（由 ``tools/dev.py test --affected`` 传入）。
    #   ⚠ 只过滤**主套件计划**（SUITES）。E2E/PACK 不接受清单：真机批次必须整批跑，
    #     否则互斥锁与夹具清理层的"整套件前后各清一次"语义会变形。
    #   ⚠ 选跑 ≠ 全量：下面的汇总文案专门写成 SCOPED PASS，绝不给出 ALL PASS。
    only_scripts = _parse_only_scripts(argv)
    # 【§237 · A-18 ②】逐套件记录的落盘路径（默认仓库 logs/；显式给则写到别处，供半程快照判据用）。
    records_path = _parse_records_path(argv)
    if records_path == "":
        print("  [FATAL] --records-path 用法错误（只能给一次，且必须是 --records-path=<文件>）")
        return 2
    # 提交前钩子专用入口：只查本次提交范围（见 check_no_orphan_in_staged 的
    # docstring 里的取舍说明）。提前 return，不进入下面的全量回归。
    if "--check-orphans-staged" in argv:
        staged = _staged_paths()
        if staged is None:
            # 无法判定 ≠ 干净：git 读不到时必须 REFUSE，不能当作空列表放行。
            print("  [FATAL] 无法读取 git 暂存区 —— 孤儿检查不可判定，拒绝放行。")
            print("  ORPHAN_CHECK=ERROR examined=0")
            print("         ==== 判定: REFUSE（孤儿套件·无法判定）====")
            return 2
        orphans, examined = check_no_orphan_in_staged(staged)
        if orphans is None:
            # F1：索引内容读不到（git show 失败/超时）≠ 干净，也 ≠ 空内容。
            # 不能落进下面的 SKIP/PASS——那会把"没检查"当成"检查过"。
            print("  [FATAL] 索引内容不可判定（git show 失败）—— 孤儿检查拒绝放行。")
            print("  ORPHAN_CHECK=ERROR reason=index-unreadable examined=0")
            print("         ==== 判定: REFUSE（孤儿套件·索引不可判定）====")
            return 2
        if orphans:
            print("  [FATAL] 本次提交引入了未收录进 SUITES / _TOOLS_DECLARED 的测试文件：")
            for fn in orphans:
                print("          %s" % fn)
            print("         请把它加入 SUITES / _TOOLS_DECLARED，或在文件内加")
            print("         NOT_IN_SUITES 标记说明它为何不由本入口执行。")
            print("  ORPHAN_CHECK=REFUSE examined=%d orphans=%s"
                  % (examined, ",".join(orphans)))
            print("         ==== 判定: REFUSE（孤儿套件·本次提交范围）====")
            return 2
        if examined == 0:
            # 区分「判定了、但本次提交没有测试资产」与「查了 N 个、干净」：
            # 纯文档提交是合法高频场景，不能判红（会重演全量挂钩子堵死提交的坑），
            # 但也不能只打印 PASS —— 那会让"没检查"看起来像"检查过"。
            print("  [SKIP] 本次提交无测试资产（纯文档/源码提交属正常）")
            print("  ORPHAN_CHECK=SKIP reason=no-staged-test-assets examined=0")
            return 0
        print("孤儿套件（本次提交范围）：无 —— PASS（examined=%d）" % examined)
        print("  ORPHAN_CHECK=PASS examined=%d orphans=0" % examined)
        return 0

    unknown = [a for a in argv if a.startswith("-")]
    unknown = [a for a in unknown
               if a not in ("--with-e2e", "--with-pack", "--with-web",
                            "--check-orphans-staged")
               and not a.startswith(_ONLY_SCRIPTS_PREFIX)
               and not a.startswith(_RECORDS_PATH_PREFIX)]
    if unknown:
        print("  [FATAL] 未知参数：%s（仅支持 --with-e2e / --with-pack / --with-web /"
              " --check-orphans-staged / --only-scripts=a.py,b.py / --records-path=<文件>）"
              % "、".join(unknown))
        return 2

    # ------------------------------------------------------------------
    # 选跑清单**先验证再干任何事**：未知脚本名 = 用法错误（退出码 2），
    # 绝不能"过滤后剩几个跑几个"——那会把拼错的脚本名静默变成"没选中"，
    # 而"没选中"又会被读成"不用跑" ⇒ 正是本仓最忌讳的假绿通道。
    # ------------------------------------------------------------------
    scoped = only_scripts is not None
    chosen_scripts: list[str] = []
    if scoped:
        if with_e2e or with_pack:
            print("  [FATAL] --only-scripts 不能与 --with-e2e / --with-pack 同用："
                  "真机批次必须整批跑（互斥锁 + 夹具清理层的语义按整批设计）。")
            return 2
        chosen_scripts = [s.strip() for s in only_scripts.split(",") if s.strip()]
        _known_scripts = {s for _n, s, _t in SUITES}
        _bad_scripts = [s for s in chosen_scripts if s not in _known_scripts]
        _dup_scripts = sorted({s for s in chosen_scripts
                               if chosen_scripts.count(s) > 1})
        if not chosen_scripts or _bad_scripts or _dup_scripts:
            print("  [FATAL] --only-scripts 用法错误："
                  "空清单=%r 未知脚本=%s 重复=%s"
                  % (not chosen_scripts, _bad_scripts or "无", _dup_scripts or "无"))
            print("         脚本名必须与 SUITES 里的第二列逐字一致（含 .py）。")
            return 2

    print("=" * 62)
    print("监测数据自动添加工具 · 测试总入口")
    print("=" * 62)
    # 前置硬守卫：变异残留 → 拒绝跑全套（避免假绿）。扫描生产代码与 tests。
    _residue = _precheck_no_residue([os.path.join(_ROOT, "src", "monitor_tool"), _HERE])
    if _residue:
        print("  [FATAL] 检测到变异残留 %s，拒绝跑全套（假绿风险）：" % _MUTATION_MARKER)
        for f in _residue:
            print("          %s" % f)
        print("          请先还原变异再运行。==== 总判定: REFUSE ====")
        return 2
    orphans = check_no_orphan_suites()
    if orphans:
        # 【2026-09-02 全检 P1-1】原先只 print("[WARN]") 后继续跑，与本函数
        # docstring 承诺的「存在孤儿套件时总判定直接判红」相反——纸糊的闸门。
        # 新增一个 test_*.py 忘了进 SUITES 时照样 ALL PASS，正是本闸门要防的假绿。
        # 改为与变异残留守卫同款的硬失败（退出码 2）。
        print("  [FATAL] 以下测试文件未收录进 SUITES：%s" % "、".join(orphans))
        print("         请把它们加入 SUITES，或在文件内加 NOT_IN_SUITES 标记说明原因。")
        # 【2026-10-06】加一句可执行建议，而不是打印文件 mtime。
        # 为什么不是 mtime：撞上这个 REFUSE 的人真正想区分的是「我漏了登记」与
        # 「别人正在写、登记还没跟上」两种情况 —— 而 mtime 要人去比对绝对时间戳，
        # 反而要多一轮。改成直接把两种可能与对应动作写出来，读者当场就能对号入座。
        # 真实背景：本轮出现过两次同类 REFUSE（新增 _verify_doc_index.py 漏登记、
        # 另一会话在「落盘 → 写入登记」的窗口内撞批），两次都白白跨人排查了一轮。
        print("         若该文件是**刚新建**的：请确认登记是否已随同提交 ——")
        print("           提交前钩子会当场拦住（见 .pre-commit-config.yaml 的 orphan-staged）。")
        print("         若该文件是**历史遗留**的：本次改动与它无关，可先把它登记/标记，")
        print("           或确认它确实该由本入口执行后再一并提交。")
        print("         ==== 总判定: REFUSE（孤儿套件）====")
        return 2
    # 垫片闸门（§389）：把「新增套件漏写 __main__ ⇒ 零输出被当 PASS」的发现点
    # 从"整批跑完"（真机约 1 小时）前移到"开跑前 1 秒"。EMPTY 判据仍保留作最后一道网。
    missing_shims = check_suite_main_shims()
    if missing_shims:
        print("  [FATAL] 以下套件缺 `if __name__ == \"__main__\":` 垫片：%s"
              % "、".join(missing_shims))
        print("         本入口逐套件起子进程（py -3 tests/<f>.py）：缺垫片 ⇒ 只定义函数")
        print("         就退出 0、零输出 ⇒ 子进程层判 EMPTY、总判定判红（假绿已被挡住，")
        print("         但要等整批跑完才发现）。")
        print("         补法（同 test_shell_geometry.py 末尾）：")
        print("             if __name__ == \"__main__\":")
        print("                 import pytest, sys")
        print("                 sys.exit(pytest.main([__file__, \"-q\"]))")
        print("         ==== 总判定: REFUSE（缺 __main__ 垫片）====")
        return 2
    dep_problem = check_runtime_deps()
    if dep_problem:
        print("  [FATAL] %s" % dep_problem)
        print("         ==== 总判定: REFUSE（解释器缺依赖）====")
        return 2
    # 开关组未启用时静默跳过 = 新的假绿来源（用户以为跑全了，其实 E2E 从未执行）。
    # 必须显式打印跳过数量，让「本次没覆盖真实 WPS 路径」这件事可见。
    skipped = []
    if not with_e2e:
        skipped.append("E2E（%d 个，需 --with-e2e）" % len(E2E_SUITES))
    if not with_pack:
        skipped.append("打包校验（%d 个，需 --with-pack）" % len(PACK_SUITES))
    # 2026-10-06（C 项落地）：本入口现支持 --with-web 显式启用后端契约；
    # 未加开关时仍显式标注，让"本次没覆盖后端契约"成为**看得见的事实**。
    if not with_web:
        skipped.append("Web 后端契约（pytest web/backend/tests，venv 解释器；加 --with-web 启用）")
    # 【2026-09-05 P1】tools/ 下已登记的 UAT/校验脚本：本入口**不执行**它们。
    # 「登记了」不等于「跑过了」——必须把数量与手跑方式显式打出来，
    # 否则这份登记表本身就会变成一个新的静默角落（登记即遗忘）。
    declared = declared_scripts()
    if declared:
        skipped.append("tools/ 已登记 %d 个（不由本入口执行）" % len(declared))
    if skipped:
        print("  [SKIP] 未启用：" + "；".join(skipped))
    for name, why in declared:
        print("         - %-28s %s" % (name, why))

    plan = list(SUITES)
    if scoped:
        # 顺序保持 SUITES 的权威顺序（不按传入清单重排）⇒ 两次选跑的输出可逐行比对。
        _chosen = set(chosen_scripts)
        plan = [t for t in plan if t[1] in _chosen]
        print("  [SCOPE] 选跑模式：%d / %d 个主套件（--only-scripts）"
              % (len(plan), len(SUITES)))
        print("          **这不是全量**；提交前仍须跑全量（py -3 tools/dev.py gate）。")
    if with_e2e:
        plan += E2E_SUITES
    if with_pack:
        plan += PACK_SUITES
    # 【2026-10-23】真机批次**互斥**：同机并发跑批会互相破坏（抢 COM + 抢清理层）
    # ⇒ 这里抢不到锁就**响亮拒绝**（退出码 2），不让两批次互相踩。
    if with_e2e:
        try:
            _acquire_batch_lock(True)
        except BatchLockError:
            return 2
    results = []
    _e2e_names = {n for n, _, _ in E2E_SUITES}
    # 【§265 · A-32②】**本轮批次身份**在起点一次算定（不逐套件重取 git ⇒ 一个 30ms 的子进程
    #   乘上 150+ 个套件就是白白多花几秒，而且"每个套件各算一次"会造出前后不一致的身份）。
    #   它答的是原来答不了的那个问题：「这份逐套件记录属于**哪一次**批次」——
    #   `exitCode` 只答"哪一类结果"，两次都是 rc=0 的批次在它上面完全重合。
    _identity = new_identity(head=_git_head())
    print("  [ID   ] 本轮批次身份：runId=%s head=%s startedAt=%s"
          % (_identity.get("runId"), (_identity.get("head") or "未知（非 git 工作副本）")[:12],
             _identity.get("startedAt")))
    # 【§237 · A-18 ②】半程快照：每跑完一个套件就把「到目前为止」的结果原子落盘一次。
    #   为什么只在**不选跑、或显式给了 --records-path** 时开：选跑是局部结果，
    #   覆写全量证据链 = 用半张试卷冒充全部成绩（与下方 SCOPE 那段同一个理由）。
    _partial_sink = None
    if (not scoped) or records_path:
        _effective_records_path = records_path or os.path.join(_ROOT, RUN_RECORDS_REL)

        def _partial_sink(_results, _run_records, _p=_effective_records_path):
            write_run_records(build_rows(_results, _run_records), _p, partial=True,
                              identity=_identity)
    results = _run_suites(plan, _e2e_names, partial_sink=_partial_sink)

    # 2026-10-06（C 项落地）：--with-web 追加 Web 后端契约（pytest，经工程 venv）。
    # venv 缺失即 FAIL：显式请求的检查不能静默跳过——那正是 C 项要堵的
    # 「看不见的未覆盖」。这也不是本入口唯一的 venv 消费方：mypy/打包配置门禁
    # 同样依赖它（见 web/backend/.venv 的构建说明）。
    if with_web:
        venv_py = os.path.join(_ROOT, "web", "backend", ".venv",
                               "Scripts", "python.exe")
        if not os.path.isfile(venv_py):
            print("  [FATAL] --with-web 已显式请求，但工程 venv 缺失：%s" % venv_py)
            print("         绝不静默跳过（那正是 C 项要堵的「看不见的未覆盖」）。")
            print("         请先构建：py -3 -m venv web\\backend\\.venv && "
                  "web\\backend\\.venv\\Scripts\\python.exe -m pip install "
                  "-r requirements.txt")
            print("         ==== 总判定: FAIL（环境缺失）====")
            return 1
        print("  [WEB ] Web 后端契约（pytest web/backend/tests，venv 解释器）")
        proc = subprocess.run(
            # 【R0-1 修复 2026-10-19】--basetemp：与 run_one 同一理由
            # （Windows 收尾阶段 `pytest-current` 符号链接 unlink 抛
            # PermissionError ⇒ pytest_terminal_summary 永不执行 ⇒ 覆盖率判定被跳过）。
            # 此处是直接调 pytest（非 __main__ shim），故直接传参。
            # 父目录用系统临时目录（必然存在）：pytest 的 mkdir 不带 parents=True。
            [venv_py, "-m", "pytest", os.path.join("web", "backend", "tests"), "-q",
             "--basetemp=" + os.path.join(tempfile.gettempdir(), "pytest_web")],
            cwd=_ROOT, capture_output=True, text=True, timeout=600,
        )
        tail = "\n".join((proc.stdout or "").splitlines()[-2:])
        for ln in tail.splitlines():
            print("         " + ln)
        results.append(("Web后端契约", proc.returncode == 0,
                        "rc=%d" % proc.returncode,
                        "PASS" if proc.returncode == 0 else "FAIL"))

    # ------------------------------------------------------------------
    # 真机夹具**工作目录收尾清理**（2026-10-24 · F8 轮实测后补）
    # ------------------------------------------------------------------
    # 为什么：夹具工作目录（``tempfile.mkdtemp(prefix="_e2e_")``）**历来从不清理**
    # ⇒ 实测一轮批次后 %TEMP% 里已堆积 **1163 个目录 / 687 MB**（跨多轮累积，
    # 每个目录里还躺着模板/日报表副本与备份）⇒ 临时目录被同名前缀副本塞满
    # ⇒ WPS 侧「同名文档」判定与磁盘 IO 负担持续上升。
    # ⇒ 批次**收尾**清一次；只清本仓约定前缀，**删不掉的如实计数**（不谎报已清干净）。
    # ⚠ §172 起：本轮**有真机套件判红**时，本轮造的目录一律**保留**（事后取证要靠它）——
    #   §170 实测踩过「失败套件的工作目录被同一批次的收尾清扫一并扫掉 ⇒ 只能靠重跑定性」。
    #   保留窗口 = 一轮：下一次全绿批次不传保留线 ⇒ 那些目录在那一轮被清掉，堆积不跨轮滚雪球。
    if with_e2e:
        try:
            try:
                import _e2e_fixture as _fx
            except ImportError:      # 允许以不同 cwd 运行时回退（与本文件其它模块同款）
                sys.path.insert(0, _HERE)
                import _e2e_fixture as _fx
            _keep_since, _failed_e2e = fixture_cleanup_keep_since(
                results, _e2e_names, _batch_t0)
            _clean = _fx.cleanup_temp_workdirs(keep_since=_keep_since)
            print("  [CLEAN] 真机夹具临时目录：已删 %d 个 · 删不掉 %d 个 · 未动 %d 个 · 保留现场 %d 个"
                  % (_clean["removed"], _clean["failed"], _clean["skipped"], _clean["kept"]))
            if _clean["kept"]:
                print("         ⚠ 本轮有 %d 个真机套件判红（%s）⇒ 本轮新造的 %d 个夹具工作目录"
                      "**不删**，供事后取证：" % (len(_failed_e2e), "、".join(_failed_e2e),
                                                  _clean["kept"]))
                for _p in _clean["kept_paths"][:5]:
                    print("           %s" % _p)
                if _clean["kept"] > 5:
                    print("           …另 %d 个（同一临时根目录下 %s* ）"
                          % (_clean["kept"] - 5, _fx.WORKDIR_PREFIX))
                print("         ⚠ 它们由**下一次全绿的真机批次**收尾清掉；要现在清："
                      "`py -3 -X utf8 -c \"import sys;sys.path[:0]=['tests'];"
                      "import _e2e_fixture as f;print(f.cleanup_temp_workdirs())\"`")
            if _clean["failed"]:
                print("         ⚠ 有 %d 个目录删不掉（多半被 WPS 占着）⇒ 堆积未清干净"
                      % _clean["failed"])
        except Exception as exc:  # noqa: BLE001 - 清理失败**不得**影响批次判定
            print("  [CLEAN] 真机夹具临时目录清理失败（不影响本轮判定）：%r" % (exc,))

    print("-" * 62)
    # ------------------------------------------------------------------
    # 汇总段①：全量计数（单套件 COUNTS= 只解决局部；executed==0 必须在总入口可见）
    # ------------------------------------------------------------------
    _tot = {"passed": 0, "failed": 0, "error": 0, "skipped": 0, "executed": 0}
    for _r in _RUN_RECORDS:
        if _r["counts"]:
            for _k in _tot:
                _tot[_k] += _r["counts"][_k]
    print("TOTAL=passed=%d failed=%d error=%d skipped=%d executed=%d"
          % (_tot["passed"], _tot["failed"], _tot["error"],
             _tot["skipped"], _tot["executed"]))

    # ------------------------------------------------------------------
    # 汇总段②：跳过凭据**双向对账**（与孤儿闸门同构）
    #   声明 → 实际：登记了却没全 skip ⇒ 过期凭据（凭据会腐烂成静默角落）
    #   实际 → 声明：全 skip 了却没登记 ⇒ 无凭据放行风险（本该红）
    # 只做一个方向，登记表会往两个方向腐烂。
    # ------------------------------------------------------------------
    _all_skip = {r["rel"] for r in _RUN_RECORDS
                 if r["counts"] and r["counts"]["executed"] == 0
                 and r["counts"]["skipped"] > 0}
    _declared = set(_SKIP_DECLARED)
    if scoped:
        # 【2026-10-30 · W1-7】**选跑模式只对本轮实际执行的套件对账**：
        #   "本轮没跑" ≠ "凭据过期"。整表对账会让任何选跑都必然红（未选中的
        #   登记项全被判成 stale）⇒ 选跑门禁永远不可用 ⇒ 人又会绕回不跑测试。
        #   仍在跑的那部分照常双向对账（跑了但没 skip ⇒ 过期；skip 了没登记 ⇒ 红）。
        _ran_rels = {r["rel"] for r in _RUN_RECORDS}
        _declared = {p for p in _declared if p in _ran_rels}
    # 【§181】口径抽进 `_skip_reconcile`（汇总段与 `tests/test_inline_skip_credential.py`
    # 共用同一份集合运算 —— 写两处的下场本仓已反复验过）。
    _stale, _undeclared, _inline_ok = _skip_reconcile(_all_skip, _declared,
                                                      _INLINE_SKIP_DECLARED)
    if _stale:
        print("  [FAIL] 过期跳过凭据（登记了但本轮并未全 skip）：%s" % "、".join(_stale))
    if _undeclared:
        print("  [FAIL] 未登记的整文件跳过（无凭据不得放行）：%s" % "、".join(_undeclared))
    for _p in sorted(_inline_ok):
        print("  [SKIP] %s —— 整批跳过，凭据内联在本轮输出里（原因=%s ‖ 补跑=%s）"
              % (_p, _INLINE_SKIP_DECLARED[_p].get("reason", ""),
                 _INLINE_SKIP_DECLARED[_p].get("compensation", "")))

    # 【§333 · A-35 闭环】三态**分开计**：`failed` 只收 ``status == "FAIL"``。
    #
    # 旧写法 `if not ok` 把 SKIPPED 也算进 failed —— 而 `ok` 按设计只在 PASS 时为
    # True（B1：SKIPPED 不是 PASS）⇒ 于是 `:2484` 那条「SKIPPED 有凭据可放行、但
    # 文案标非全绿」的分支**永远不可达**（死代码），同时日志把「环境不具备」和
    # 「我把产品改坏了」混成同一句"失败套件"（2026-11-15 §331 实测：
    # `逐轮+PDF导出` rc=1 与 `定时调度` rc=2 并列成"失败套件：A、B"，读的人分不清）。
    #
    # ⚠ **这不是放宽**：能放行的只有**自带四要素凭据**的 SKIP（`_skip_reconcile`
    #   已把「过期凭据」「未登记整文件跳过」判进 failed），且 `_classify_batch`
    #   另加「半数以上被跳过 ⇒ 判红」的护栏 —— 否则 160/163 跳过也能绿。
    _rc, passed_n, failed, skipped_suites, _veto = _classify_batch(
        results, stale=_stale, undeclared=_undeclared, orphans=orphans)

    # ------------------------------------------------------------------
    # 【2026-10-23 · F9】**逐套件结果落盘**（`logs/e2e_run_records.json`）
    #
    # 为什么：此前逐套件记录只活在内存（`_RUN_RECORDS`）⇒ 证据文件只有 exitCode
    # 与由**命令行字符串**推导的 verdict ⇒ 答不了「18 个真机套件真跑过吗、
    # 哪几个没过」⇒ 证据链**无法用于审计**。
    # ⇒ 现在落盘；`tools/_write_e2e_evidence.py` 据此给出可审计的摘要。
    # ⚠ 落盘失败**不得**影响判据（取证是旁路）。
    # ⚠ 格式（行结构 / 落盘 / 读回 / 摘要）**单一事实源**在 `tests/_run_records.py`
    #    —— 写侧与读侧共用一份 ⇒ 改一处漏一处不会没有告警（§86 轮 F3 同型教训）。
    # ⚠ **必须带上本轮身份**（exitCode / withE2E）：读侧靠它交叉核对
    #    "这份记录是不是本轮产生的" ⇒ 否则"上一轮的记录"会被贴到"本轮的 rc"上
    #    ⇒ 证据链**看起来是绿的**（这正是 F9 要修的病）。
    #    ⇒ 故落盘必须发生在**本轮 rc 算出来之后**（这里）。
    # ------------------------------------------------------------------
    # ⚠ `_rc` 已在上面由 `_classify_batch` 算出（含「多数跳过 ⇒ 判红」护栏），
    #   此处**不得重算** —— 否则落盘的 exitCode 与最终 return 值会不一致，
    #   而 `_write_e2e_evidence.py` 正是按 exitCode 判 verdict 的。
    if scoped and not records_path:
        # 【2026-10-30 · W1-7】选跑**不落盘**逐套件记录：
        #   那份记录是全量证据链的输入（`tools/_write_e2e_evidence.py` 会据它判定
        #   "本轮真机套件跑没跑"）。用局部结果覆盖它 = 用半张试卷冒充全部成绩 ⇒
        #   下游会把"没跑"读成"没通过"或反之。落盘只由全量批次负责。
        print("  [SCOPE] 选跑模式**不落盘** logs/e2e_run_records.json"
              "（避免用局部结果覆盖全量证据链）")
    else:
        if scoped and records_path:
            print("  [SCOPE] 选跑模式：逐套件记录只写显式指定的 %s"
                  "（不触碰仓库里的全量证据链）" % records_path)
        try:
            _rec_path = _persist_run_records(results, _RUN_RECORDS, exit_code=_rc,
                                             with_e2e=with_e2e, path=records_path,
                                             identity=_identity)
            print("逐套件结果已落盘：%s（%d 条，exitCode=%d，runId=%s）" % (
                os.path.relpath(_rec_path, _ROOT) if records_path is None
                else _rec_path,
                len(build_rows(results, _RUN_RECORDS)), _rc,
                _identity.get("runId")))
        except Exception as _e:  # noqa: BLE001 - 取证失败不影响判据
            print("  [提示] 逐套件结果落盘失败（不影响判据）：%r" % (_e,))

    if failed:
        print("通过 %d / 跳过 %d / 失败 %d"
              % (passed_n, len(skipped_suites), len(failed)))
        print("失败套件：%s" % "、".join(failed))
        print("==== 总判定: FAIL ====")
        return 1
    # B1：SKIPPED 不得并入通过数，也不得给出 ALL PASS。
    # 它表示"一条用例都没执行、但有环境凭据"——可放行（return 0），但必须
    # 在文案上明确"非全绿"，否则下一个读日志的人会把它当 PASS。
    if _veto:
        # 护栏：半数以上被跳过 ⇒ 这批没验到什么 ⇒ 判红（不给"绿"）。
        print("通过 %d / 跳过 %d / 失败 0" % (passed_n, len(skipped_suites)))
        print("跳过套件：%s" % "、".join(skipped_suites))
        print("==== 总判定: FAIL（%s）====" % _veto)
        return 1
    if skipped_suites:
        print("通过 %d / 跳过 %d / 失败 0" % (passed_n, len(skipped_suites)))
        print("跳过套件（凭据有效，非全绿）：%s" % "、".join(skipped_suites))
        print("==== 总判定: PASS（%d 个套件 SKIPPED，非全绿）===="
              % len(skipped_suites))
        return 0
    if scoped:
        # 选跑**绝不**输出 ALL PASS：那是全量的判词。这里给出的是"选中的这一片绿"，
        # 且必须点名剩余面由谁负责（否则读者会把它当提交门禁的结论）。
        print("选跑的 %d / %d 个主套件通过 —— **不是全量**"
              "（全量 %d 个；提交前请跑 py -3 tools/dev.py gate）"
              % (len(results), len(SUITES), len(SUITES)))
        print("==== 总判定: SCOPED PASS（选跑，不等于全量 ALL PASS）====")
        return 0
    if skipped:
        print("全部 %d 个套件通过（另有 %s 未启用）" % (len(results), "；".join(skipped)))
    else:
        print("全部 %d 个套件通过" % len(results))
    print("==== 总判定: ALL PASS ====")
    return 0


if __name__ == "__main__":
    sys.exit(main())
