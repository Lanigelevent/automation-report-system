# -*- coding: utf-8 -*-
"""功能覆盖度对账闸门（双向验证用）。

回答一个问题：**「需求规格里的每一条功能，在交付物里真的都有实现、且有守卫吗？」**

为什么需要它：项目有 49 个套件、UI/分辨率/真机多道闸门，但**没有一条闸门做过"FR ↔ 实现 ↔ 守卫"
的三方对账** —— 于是完全可能出现"某条 FR 只在文档里被引用、代码里其实没有"，
或"某条验收项在规格里挂着未勾、其实早被套件覆盖"。本工具就是补这个横切面。

判据（三条，都要过）：
  ① **实现证据**：每条 FR 声明的实现锚点（文件 + 关键符号）必须**真实存在**；
  ② **守卫证据**：每条 FR 至少有一个套件/工具文件真实存在（"有实现无守卫"要标出来）；
  ③ **台账一致**：规格里勾选的验收项，其引用的套件必须真实存在（防"勾了但套件没了"）。

反假绿：
  · 锚点用"文件存在 + 内容含指定符号"双重判定，**不匹配就判红**（不是先信再查）；
  · 故意写一条假锚点 → 必须判红（本工具自带 `--selftest` 做这件事）。

用法
----
  # 正向：对当前工作区
  PYTHONPATH= py -3 tools/_verify_feature_coverage.py
  # 反向：对**改动前**的提交（在临时 worktree 里跑同一套判据）
  git worktree add --detach C:/tmp/before <旧提交>
  PYTHONPATH= py -3 tools/_verify_feature_coverage.py --root C:/tmp/before
  # 判别力自检：注入一条假锚点，必须判红
  PYTHONPATH= py -3 tools/_verify_feature_coverage.py --selftest

退出码：0 = 全覆盖；1 = 有缺口；2 = 用法/环境错误。
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import argparse
import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT_DEFAULT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# --------------------------------------------------------------------------- #
# FR → 实现锚点（文件, 必须含有的符号） + 守卫（套件/工具文件）
# 锚点写的是**功能真正落地的地方**，不是文档；存在性由本工具运行时校验。
# --------------------------------------------------------------------------- #
FR_EVIDENCE = {
    "FR-01 文件输入与自动发现": {
        "impl": [("web/backend/app/config.py", "def find_templates"),
                 ("src/monitor_tool/core/template_recog.py", "def detect_data_sheets")],
        "guard": ["tests/test_recognition.py", "tests/test_recognition_readonly_equivalence.py"],
    },
    "FR-02 双文件同实例打开": {
        "impl": [("src/monitor_tool/core/run_core.py", "daily_path"),],
        "guard": ["tests/verify_rounds_e2e.py"],
    },
    "FR-03 配置写回（仅单趟模式）": {
        "impl": [("src/monitor_tool/core/config_io.py", "def read_full_config"),
                 ("web/backend/app/tplconfig.py", "def read_config")],
        "guard": ["tests/test_write_path_guards.py", "web/backend/tests/test_api_contract.py"],
    },
    "FR-04 单趟模式": {
        "impl": [("src/monitor_tool/core/run_core.py", "rounds"),],
        "guard": ["tests/test_run_core_pure.py", "tests/test_run_core_fake.py"],
    },
    "FR-05 逐轮模式": {
        "impl": [("src/monitor_tool/core/run_core.py", "rounds"),],
        "guard": ["tests/verify_rounds_e2e.py", "tests/verify_irregular.py"],
    },
    "FR-06 PDF 导出": {
        "impl": [("src/monitor_tool/core/run_core.py", "pdf_mode"),],
        "guard": ["tests/test_pdf_target_guard.py"],
    },
    "FR-07 弹窗自动确认": {
        "impl": [("src/monitor_tool/core/com_support.py", "def "),],
        "guard": ["tests/test_safe_com_op_dismiss.py", "tests/test_watcher_session_scope.py"],
    },
    "FR-08 保存与关闭": {
        "impl": [("src/monitor_tool/core/common.py", "def file_is_locked"),],
        "guard": ["tests/test_write_path_guards.py", "tests/test_save_unify.py"],
    },
    "FR-09 汇总表内嵌宏自检": {
        "impl": [("src/monitor_tool/core/macro_patch.py", "def "),],
        "guard": ["tests/test_template_macro.py", "tests/test_macro_lost.py",
                  "tests/test_donor_integrity.py", "tests/test_repair_donor_selection.py"],
    },
    "FR-10 参数持久化": {
        "impl": [("src/monitor_tool/core/settings.py", "def save_settings"),
                 # 锚点随 api.py → api/ 包拆分同步（2026-10-03 a083c90）；
                 # 旧路径 web/backend/app/api.py 已不存在，指它会恒定假红。
                 # 【2026-10-30 · §144 W2-3③】参数归一搬到 ``app/params.py``
                 # （服务层要用它 ⇒ 不能留在接口层；见该模块 docstring）⇒ 锚点同步。
                 ("web/backend/app/params.py", "def _clean_run_params")],
        "guard": ["tests/test_settings_pii.py", "web/backend/tests/test_api_contract.py"],
    },
    "FR-11 运行反馈": {
        "impl": [("web/backend/app/engine_runtime.py", "def _emit"),],
        "guard": ["tests/test_readback_summary.py", "tests/test_log_sanitize_rotate.py"],
    },
    "FR-12 降级与容错": {
        "impl": [("web/backend/app/engine_com.py", "def _run_com"),],
        "guard": ["tests/test_comsheet_maxrow_alignment.py", "tests/test_start_failure_hint.py"],
    },
    # —— 以下为 2026-09-17/18 两轮新增/重做的能力，一并纳入对账 ——
    "左侧固定导航（一级导航入侧栏）": {
        "impl": [("web/frontend/src/components/ShellNav.tsx", "function SideNav"),
                 ("web/frontend/src/index.css", ".side-link")],
        "guard": ["tools/_verify_ui_web.py", "tools/_verify_res_matrix.py"],
    },
    "折叠态适配（自动 + 手动偏好）": {
        "impl": [("web/frontend/src/components/ShellNav.tsx", "useNavCollapsed"),
                 ("web/frontend/src/components/ShellNav.tsx", "monitor.nav.collapsed")],
        "guard": ["tools/_verify_res_matrix.py"],
    },
    "每表参数（新增列取值）": {
        "impl": [("web/backend/app/tplconfig.py", "randomParams"),
                 ("web/backend/app/engine_com.py", "random_values=rand_values"),
                 ("web/frontend/src/components/TemplateConfigPanel.tsx", "新增列取值")],
        "guard": ["tools/_verify_random_com.py", "web/backend/tests/test_api_contract.py"],
    },
    "重新执行沿用原任务参数": {
        "impl": [("web/frontend/src/useTaskActions.ts", "runParams: task.runParams"),],
        "guard": ["web/backend/tests/test_api_contract.py"],
    },
    # ======================================================================= #
    # 【2026-10-16 补】FR-13~FR-22 —— 这 10 条此前**从未被对账**。
    #   原因：本清单是硬编码的，而规格里这两段的标题格式与 FR-01~12 不同
    #   （FR-13~16 是合并标题 `### FR-13~FR-16 …`；FR-17~22 是四级标题
    #   `#### FR-17 …`），旧解析器只认 `### FR-XX …` ⇒ 报「规格里 FR 条目 12 条」，
    #   与实际 22 条不符，对账覆盖率虚高。
    #   本轮同时修了解析器与清单，并新增「规格有 FR 但清单未覆盖 → 判红」的双向校验，
    #   使以后新增 FR 未登记会**立刻判红**（机制，不靠纪律）。
    # ======================================================================= #
    "FR-13 历史备份列举与恢复": {
        "impl": [("web/backend/app/api/templates.py", "def template_backups"),
                 ("web/backend/app/api/templates.py",
                  '@bp.post("/templates/<template_id>/restore")')],
        # 2026-10-17 L1：原第二项写作 tests/test_template_backup_variants.py —— **该文件不存在**。
        # 存在的那个守卫文件被静默保留、不存在的被静默丢弃，于是这条假证据活了很久
        # （本轮加「守卫声明必须指向真实文件」判据后当场判红）。真实覆盖：
        # tests/test_backup_behavior.py 直接断言 list_backups 只认受管备份、按时间戳倒序、
        # restore 内容与预运行备份语义。
        "guard": ["web/backend/tests/test_api_contract.py",
                  "tests/test_backup_behavior.py",
                  # 【2026-10-22 新增】core/backup.py 数据安全路径的**行为**守卫
                  # （恢复/撤销/摘要/占用闸门全零覆盖那块的补测）。
                  "tests/test_backup_restore_safety.py"],
    },
    "FR-14 恢复默认配置": {
        "impl": [("web/frontend/src/components/useTemplateConfigPanel.ts", "#14 恢复默认"),],
        "guard": ["web/backend/tests/test_api_contract.py"],
    },
    "FR-15 撤销上次追加": {
        "impl": [("web/backend/app/api/templates.py", "@bp.post(\"/templates/<template_id>/undo-last\")"),],
        # 【2026-10-22 新增】core 侧「撤销」核心（取最新自动备份 + 恢复 + 保全副本）
        # 的行为守卫；此前 Web 契约只覆盖到 API 形状，core 的语义零覆盖。
        "guard": ["web/backend/tests/test_api_contract.py",
                  "tests/test_backup_restore_safety.py"],
    },
    "FR-16 运维动作（打开目录/复制日志/导入清单）": {
        "impl": [("web/backend/app/api/common.py", "def _open_folder("),
                 # §234 · A-22 后半：EventLog（含「打开日志目录」这条运维动作）从 `blocks.tsx`
                 # 平移到 `blocks-panels.tsx` ⇒ **登记表跟着实现走**，不是为了让守卫变绿而回头挪代码。
                 ("web/frontend/src/components/blocks-panels.tsx", "openFolder")],
        "guard": ["web/backend/tests/test_api_contract.py"],
    },
    "FR-17 数据批次上传与解析": {
        "impl": [("web/backend/app/api/datasets.py", "def upload_dataset("),
                 ("web/backend/app/parser.py", "def parse_uploaded(")],
        "guard": ["web/backend/tests/test_parser_characterization.py",
                  "web/backend/tests/test_upload_orphan_and_race.py"],
    },
    "FR-18 数据校验（阈值/缺列/台账比对）": {
        "impl": [("web/backend/app/validator.py", "def validate("),],
        "guard": ["web/backend/tests/test_config_validate_cross.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    "FR-19 测点台账导入与比对": {
        # §144 W2-3③：台账导入（含公式注入防线）搬到 api/ledger.py ⇒ 锚点同步
        "impl": [("web/backend/app/api/ledger.py", '@bp.post("/settings/ledger-import")'),],
        "guard": ["web/backend/tests/test_api_contract.py"],
    },
    "FR-20 列映射（自动建议 + 人工指认 + 学习闭环）": {
        "impl": [("web/backend/app/api/datasets.py", '@bp.post("/datasets/<dataset_id>/remap")'),
                 ("web/backend/app/parser.py", "HEADER_SYNONYMS")],
        "guard": ["web/backend/tests/test_parser_characterization.py",
                  "web/backend/tests/test_api_contract.py"],
    },
    "FR-21 数据快照（只读浏览）": {
        "impl": [("web/backend/app/api/templates.py",
                  '@bp.get("/templates/<template_id>/data-preview")'),],
        "guard": ["web/backend/tests/test_api_contract.py"],
    },
    "FR-22 历史曲线（曲线/表格双视图）": {
        "impl": [("web/frontend/src/components/LineChart.tsx", "export function LineChart("),
                 ("web/backend/app/api/templates.py", "matrix")],
        "guard": ["web/backend/tests/test_api_contract.py"],
    },
    # 【2026-10-24 · §96 轮】FR-23「重跑某一期」：规格新增 ⇒ 必须登记，
    # 否则「规格有 FR 但清单未覆盖」这条反向判据会判红（机制，不靠纪律）。
    "FR-23 重跑某一期": {
        "impl": [("src/monitor_tool/core/rerun_period.py", "def plan_rerun("),
                 ("web/backend/app/api/templates.py", "rerun-options"),
                 ("web/frontend/src/components/RerunPeriodDialog.tsx",
                  "export function RerunPeriodDialog(")],
        "guard": ["tests/test_rerun_period.py",
                  "web/backend/tests/test_rerun_api.py",
                  "web/frontend/src/components/RerunPeriodDialog.test.tsx"],
    },
}

# §502 文档重构：FR 逐条定义只保留在原文（日常文档只收结论）⇒ 权威仍是原文，
# 随说明性文档归入 records/archive-2026-12-03-doc-restructure/。
SPEC = ("records/archive-2026-12-03-doc-restructure/"
        "需求规格_监测数据自动添加工具.md")


def _frs_in_spec(spec: str) -> list[str]:
    """从规格正文提取**全部** FR 编号（规范化、排序、去重）。

    ⚠ 必须支持三种真实书写形态 —— 旧版只认第一种，这正是 FR-13~22 共 10 条
    长期漏检的成因（守卫报「规格里 FR 条目 12 条」，而规格实有 22 条）：
      · ``### FR-01 文件输入与自动发现``      —— 三级标题
      · ``### FR-13~FR-16 汇总表运维（…）``   —— **合并标题**，需展开成逐条
      · ``#### FR-17 数据批次上传与解析``     —— **四级标题**
    """
    out: list[str] = []
    for h in re.findall(r"^#{3,4} (FR-\d+(?:~FR-\d+)?[^\n]*)$", spec, re.M):
        m = re.match(r"FR-(\d+)~FR-(\d+)", h)
        if m:
            out.extend("FR-%02d" % n for n in range(int(m.group(1)), int(m.group(2)) + 1))
        else:
            out.append(h.split(" ", 1)[0])
    return sorted(set(out))


def _has(root, rel, needle):
    path = os.path.join(root, rel.replace("/", os.sep))
    if not os.path.isfile(path):
        return False, "文件不存在"
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            txt = fh.read()
    except OSError as exc:
        return False, "读取失败：%s" % exc
    if needle not in txt:
        return False, "文件在，但不含锚点符号 %r" % needle
    return True, ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT_DEFAULT, help="被检根目录（可用旧提交的 worktree 做反向验证）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检：注入假锚点必须判红")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    print("===== 功能覆盖度对账（%s）=====" % root)

    spec_path = os.path.join(root, SPEC.replace("/", os.sep))
    if not os.path.isfile(spec_path):
        print("  FAIL  规格文件不存在：%s" % spec_path)
        return 2
    with open(spec_path, encoding="utf-8", errors="replace") as fh:
        spec = fh.read()
    fr_in_spec = _frs_in_spec(spec)
    a_items = re.findall(r"^- \[([ x])\] \*\*(A\d+)\*\* ([^\n—-]+)", spec, re.M)
    print("  规格里 FR 条目 %d 条 · 验收项 %d 条（已勾 %d / 未勾 %d）"
          % (len(fr_in_spec), len(a_items),
             sum(1 for c, _, _ in a_items if c == "x"),
             sum(1 for c, _, _ in a_items if c == " ")))

    # ---- ⓿ 反向判据：规格里的每条 FR 都必须被本清单覆盖 ----
    # 【2026-10-16 新增】只做「清单 → 规格」是单向的：规格新增一条 FR 而清单没跟上时，
    # 旧版守卫**完全不会响**（它只遍历自己的硬编码清单）—— 这正是 FR-13~FR-22 十条
    # 长期漏检的成因。补上反向判据后，规格加 FR 而未登记会**立刻判红**（机制而非纪律）。
    covered = {k.split(" ", 1)[0] for k in FR_EVIDENCE}
    uncovered = [f for f in fr_in_spec if f not in covered]
    if uncovered:
        print("  FAIL  规格里有 %d 条 FR **未被对账清单覆盖**：%s"
              % (len(uncovered), "、".join(uncovered)))

    # ---- ① FR ↔ 实现 对账 ----
    print("\n  -- FR ↔ 实现 ↔ 守卫 --")
    missing_impl, no_guard, ok_cnt = [], [], 0
    ghost_guards: list[tuple[str, list[str]]] = []
    for label, ev in FR_EVIDENCE.items():
        bad = []
        for rel, needle in ev["impl"]:
            if args.selftest and label.startswith("FR-01"):
                rel, needle = "src/不存在_自检用.py", "一定没有这个符号"   # 注入假锚点
            ok, why = _has(root, rel, needle)
            if not ok:
                bad.append("%s（%s）" % (rel, why))
        # 【2026-10-17 L1】守卫声明必须指向**真实存在**的文件。
        # 原先写作 `guards = [g for g in ev["guard"] if os.path.isfile(...)]` —— 不存在的
        # 名字被**静默丢弃**：只要该条还有别的守卫文件在，整条判据照样 PASS。
        # 于是 FR-13 声明的 tests/test_template_backup_variants.py（早已不存在）长期存活，
        # 形成"看起来有测试盯着、其实没有"的假证据 —— 与本项目最忌的假绿同源。
        guard_list = list(ev["guard"])
        if args.selftest and label.startswith("FR-01"):
            # 第三条判别力：注入一个**不存在的**守卫文件，必须判红
            guard_list.append("tests/__自检用的幽灵守卫__.py")
        ghost = [g for g in guard_list
                 if not os.path.isfile(os.path.join(root, g.replace("/", os.sep)))]
        guards = [g for g in guard_list if g not in ghost]
        if ghost:
            ghost_guards.append((label, ghost))
            print("  FAIL  %-34s 守卫声明指向**不存在的文件**：%s"
                  % (label, "、".join(ghost)))
        if bad:
            missing_impl.append((label, bad))
            print("  FAIL  %-34s 实现锚点缺失：%s" % (label, "；".join(bad[:2])))
        elif not guards:
            no_guard.append(label)
            print("  WARN  %-34s 有实现但**无守卫套件**" % label)
        else:
            ok_cnt += 1
            print("  PASS  %-34s 实现锚点齐备 · 守卫 %d 个" % (label, len(guards)))

    # ---- ② 规格勾选项 ↔ 套件 对账 ----
    print("\n  -- 验收项台账 --")
    checked = [(a, t) for c, a, t in a_items if c == "x"]
    unchecked = [(a, t) for c, a, t in a_items if c == " "]
    print("  已勾 %d 条：%s" % (len(checked), "、".join(a for a, _ in checked)))
    print("  未勾 %d 条：%s" % (len(unchecked), "、".join(a for a, _ in unchecked)))
    if unchecked:
        print("  ⚠ 未勾项需逐条确认是「真未验」还是「台账过期」（项目已有真机套件，很可能过期）")

    print("-" * 62)
    print("  实现齐备 %d / 应检 %d；实现缺失 %d；有实现无守卫 %d；守卫声明失效 %d；规格未覆盖 %d"
          % (ok_cnt, len(FR_EVIDENCE), len(missing_impl), len(no_guard),
             len(ghost_guards), len(uncovered)))
    verdict = "ALL PASS" if not (missing_impl or uncovered or ghost_guards) else "有缺口"
    print("===== 总判定：%s =====" % verdict)
    if args.selftest:
        # 【2026-10-15 修正 · 自检退出码语义】此前的 --selftest 让流程继续走到下面
        # `return 0 if not missing_impl else 1`：注入假锚点**必然**造成缺口 ⇒ 恒定
        # 返回 1。两个后果：① 无法进 CI（会永久红）；② 更糟的是这个"红"会被读成
        # "FR-01 真缺实现"——恰恰与自检想证明的事相反。
        # 自检的退出码必须反映**自检本身是否通过**（假锚点有没有被判红），
        # 而不是注入态的审计结论。
        detected = any(lb.startswith("FR-01") for lb, _ in missing_impl)
        # 第三条判别力：幽灵守卫（声明了不存在的文件）必须判红
        ghost_detected = any(lb.startswith("FR-01") for lb, _ in ghost_guards)
        # 第二条判别力：往规格**注入一条新 FR**（模拟「规格加了、清单没跟」），
        # 反向判据必须判红；同时在**真规格**上必须零误报（防止判据过宽）。
        fake_spec = spec + "\n### FR-99 自检用假条目（不应存在于真规格）\n"
        cover_detected = "FR-99" in _frs_in_spec(fake_spec)
        no_false_alarm = not uncovered
        if detected and cover_detected and ghost_detected and no_false_alarm:
            print("  [自检] 通过：假锚点**被判红** ✓ · 注入新 FR 亦判红 ✓ · "
                  "幽灵守卫亦判红 ✓ · 真规格零误报 ✓")
            return 0
        print("  [自检] 失败：假锚点判红=%s · 新 FR 判红=%s · 幽灵守卫判红=%s · 真规格零误报=%s ✗"
              % (detected, cover_detected, ghost_detected, no_false_alarm))
        return 3
    return 0 if not (missing_impl or uncovered or ghost_guards) else 1


if __name__ == "__main__":
    sys.exit(main())
