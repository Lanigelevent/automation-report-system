"""跳过凭据登记表（**单一真值源**）。

**为什么上提到独立模块**（2026-10-19，R1-2）：同一份「整文件全跳过」的判据要
**两处**消费：

  ① **本地子进程通道** —— ``tests/run_all_tests.py``：每个套件一个进程，
     靠**退出码 + 输出计数**判红（``rc=5`` 不放宽）；
  ② **CI 单进程通道** —— ``tools/_verify_ci_executed_count.py``：CI 直接跑
     ``pytest tests``，只能靠 **junit XML 的逐文件统计**判红。

两处各写一份判据 = 同一语义两处漂移的起点（本仓已有同型教训：
``_TOOLS_DECLARED`` 当年两处各写、直到守卫出现才暴露漂移）。
故**登记与判定口径只写这里**，两处 import。

**判据口径**（与《质量流程手册》T14b/T14c/T14g 同构）：

  · ``executed = passed + failed``（**不含 error**：error 是「没跑成的」，
    不是「跑过的」；``skipped`` 亦不计入）—— 与 ``run_all_tests.parse_counts_line``
    完全同口径。
  · ``executed == 0 & skipped > 0`` ⇒ 允许登记为 SKIPPED，但**凭据必须齐全**：
    四要素（reason / who / compensation / when）缺一即「从未合格」。
  · **原因必须是环境类**（缺 Tk / 缺 WPS / 缺夹具…）：「还没写完」是**覆盖缺口**，
    不得用凭据盖住 —— 那正是本机制要暴露的东西。
  · ``when`` 过期即失效（凭据的**全部意义**是「到期有人补跑」）。

**键必须是仓库相对路径**（``"tests/test_x.py"``）：按 basename 查会让
``tests/sub/test_x.py`` 与 ``tests/test_x.py`` 互相遮蔽（``_TOOLS_DECLARED`` 同坑）。
"""
from __future__ import annotations

import re
from datetime import date

# --------------------------------------------------------------------------- #
# 跳过凭据登记（2026-10-18 P0「假绿通道批」batch-1 引入）
# --------------------------------------------------------------------------- #
#
# 缺省为空：登记一条「实际并没全 skip」的凭据会立刻触发过期/反向检查判红
# （校验是**双向**的），所以凭据必须由真实的全 skip 现场倒推着填。
#
# ⚠ 本表由**两条通道共用**（本地 run_all_tests + CI _verify_ci_executed_count）：
# 在这里登记一条，本地与 CI 的判定会**同时**改变 —— 这正是"单一真值源"的意义，
# 也是"两处各写一份"会出事的地方。
SKIP_DECLARED: dict[str, dict] = {}

# 四要素：缺一即「从未合格」（与手册 SKIPPED 四要素同构）
SKIP_FIELDS = ("reason", "who", "compensation", "when")

# 「环境类」原因的判定词。非环境原因（如「还没写完」）不得登记为跳过凭据——
# 那是覆盖缺口，必须红着，不能用凭据盖住。
SKIP_ENV_HINTS = ("缺", "无", "未安装", "未装", "不存在", "Tk", "WPS", "夹具")

# --------------------------------------------------------------------------- #
# 【§104 轮 · 2026-10-25】**内联凭据**（四要素写在 skip 文案里）
# --------------------------------------------------------------------------- #
# 为什么需要这一条通道（2026-10-25 实测踩到）
# ----------------------------------------------
# 共享登记表 ``SKIP_DECLARED`` 只能表达「**这个文件在任何环境都全跳过**」。
# 但存在第三种形态：**同一个文件在 A 环境执行、在 B 环境全跳过** ——
#   · 本机（有 WPS）：``tests/test_gui_random.py`` 跑 3 passed、
#     ``tests/test_save_unify.py`` 跑 5 passed ⇒ 它们**不在**「全跳过」集合里；
#   · CI runner（SYSTEM 账户 / 非交互会话）：WPS 起不来 ⇒ 两个文件**整文件全跳过**。
# ⇒ 登记进表 ⇒ **本地**通道的反向校验判红（「登记了但本轮并未全 skip」）；
#    不登记 ⇒ **CI** 通道判红（「全部跳过且无有效凭据」）。
# ⇒ 共享表**表达不了**这种形态 ⇒ 这不是「谁忘了登记」，是**机制缺口**。
#
# 正解（与 2026-10-19 主理人批准的 conftest 转换同一口径）：**凭据跟着 skip 走** ——
# ``tests/conftest.py`` 把 WPS-COM 环境失败转成 skip 时，四要素**内联进 skip 文案**
# ⇒ 凭据随产物走 ⇒ 谁在什么环境跳过、谁负责补跑、什么时候复核，都在**日志里**，
# 不依赖某张表。而 CI 的 junit XML **完整携带 skip reason**（2026-10-25 实测：
# ``<skipped message="【环境跳过】…四要素：原因=…责任人=…补跑=…复核=…">``）
# ⇒ CI 守卫直接读它即可判定「这个整文件跳过**有凭据**」。
#
# ⚠ 为什么不把这四个标记塞进 ``SKIP_ENV_HINTS``：那是给**表里的 reason 字段**判
# 「环境类原因」用的，与「内联文案里四要素齐不齐」是**两件事** ⇒ 两种判定分开写。
SKIP_REASON_MARKERS = ("原因=", "责任人=", "补跑=", "复核=")

#: ``tests/conftest.py`` 用的环境跳过文案模板（**四要素只此一处** ⇒ 打印出来的与
#: 守卫判定用的标记词不可能漂移）。
WPS_COM_ENV_SKIP_MSG = (
    "【环境跳过】WPS COM 在当前运行环境下不可用（%s）"
    " | 四要素：原因=runner 以 SYSTEM 账户运行，WPS 在非交互会话里起不来"
    "（HKCR 已注册 Ket.Application，DispatchEx 仍返回 CO_E_CLASSSTRING）；"
    "责任人=改动 WPS 拉起路径（monitor_tool.wps / core.random_inject / run_core）的引入者；"
    "补跑=在有 WPS 的开发机上跑本套件（或 run_all_tests --with-e2e，真机 WPS 口径）；"
    "复核=每轮发版 Go/No-Go 核对 skipped 数与定向覆盖项"
)


def skip_reason_verdict(reason: str) -> tuple[str, str]:
    """判定一条 **skip 文案** 是否**自带**四要素凭据。

    返回 ``(verdict, why)``：verdict ∈ {"SKIPPED", "RED"}。
    「RED」= 缺标记 ⇒ 这条 skip **没有凭据** ⇒ 不得据此放行「整文件空转」。

    与 :func:`skip_declared_verdict` **同构但不同源**：那个查**表**（按文件路径），
    这个查**文案**（跟着产物走）。两者都过一遍才能放行。
    """
    if not isinstance(reason, str) or not reason.strip():
        return "RED", "skip 文案为空：没有凭据"
    missing = [m for m in SKIP_REASON_MARKERS if m not in reason]
    if missing:
        return "RED", "skip 文案缺四要素标记：%s" % "、".join(missing)
    return "SKIPPED", "凭据内联在 skip 文案里（四要素齐）"


def today():
    """当前日期（唯一时间源；测试 monkeypatch 本函数，禁止读墙钟）。"""
    return date.today()


def skip_declared_verdict(rel_path: str, now=None, registry=None) -> tuple[str, str]:
    """返回 ``(verdict, why)``：verdict ∈ {"SKIPPED", "RED", "NONE"}。

    NONE = 未登记；RED = 登记了但不合格（缺字段 / 非环境原因 / 已过期）；
    SKIPPED = 凭据有效。

    ``now`` 可注入（默认 ``today()``）—— 边界用例必须能测"刚过期"那一刻，
    否则只能靠改系统日期来测（不可接受）。

    ``registry`` 可注入（默认模块级 ``SKIP_DECLARED``）—— 调用方若持有自己的
    登记副本（如守卫的判别力自检临时注入凭据），必须能传进来；
    否则本函数会去读**模块级**那张表，注入的凭据根本看不见（自检会假红）。
    """
    table = SKIP_DECLARED if registry is None else registry
    entry = table.get(rel_path)
    if entry is None:
        return "NONE", "未登记 SKIP_DECLARED"
    missing = [k for k in SKIP_FIELDS if not str(entry.get(k, "")).strip()]
    if missing:
        return "RED", "凭据缺字段：%s" % "、".join(missing)
    reason = str(entry["reason"])
    if not any(h in reason for h in SKIP_ENV_HINTS):
        return "RED", "原因非环境类（%r），覆盖缺口不得用凭据放行" % reason
    when = str(entry["when"]).strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", when):
        y, m, d = (int(x) for x in when.split("-"))
        if date(y, m, d) < (now or today()):
            return "RED", "凭据已过期（when=%s）" % when
    elif not re.match(r"^v?\d{4}\.\d+", when):
        return "RED", "when 不是日期或发版号形态：%r" % when
    return "SKIPPED", "凭据有效（%s / %s）" % (reason, when)


# --------------------------------------------------------------------------- #
# 【2026-07-20 B6】**真机 E2E 组**的跳过凭据
# --------------------------------------------------------------------------- #
# 夜间/手动真机轮次撞上人工占用的 WPS 时，整组 E2E 被跳过 ⇒ 若**没有**凭据，
# 「本轮没有真机证据」这件事在门禁结论里就**看不出来**（job 仍绿）⇒
# 那正是「未覆盖被读成通过」的形态。
#
# ⇒ 整组用**一条**凭据（键固定为 ``"E2E"``），判定**复用**上面的
#   ``skip_declared_verdict``（四要素 / 环境类原因 / 到期失效，同一份口径，
#   不另写一份 —— 那是本仓的明令禁止）。
#
# ⚠ 缺省为空 ⇒ 第一次夜间撞上占用就会**判红**（不是"悄悄跳过"）。
#   这是有意的：按手册 T14c，缺凭据的跳过按"未覆盖"计，**不得判绿**；
#   维护者要么关掉 WPS 重跑，要么登记一条**会到期**的凭据。
E2E_SKIP_DECLARED: dict[str, dict] = {}


# --------------------------------------------------------------------------- #
# 【§181 轮 · 2026-11-03 · A-11】**套件自报的内联凭据**（§104 那半边的本地落地）
# --------------------------------------------------------------------------- #
# §104 立的内联凭据只接进了 **CI 单进程通道**（`tools/_verify_ci_executed_count.py`
# 读 junit 的 skip 文案）。**本地子进程通道**（`run_all_tests.run_one`）至今只认
# `SKIP_DECLARED` **那张表** ⇒ 两种真机形态在本地没有合法出口：
#
#   ① 脚本套件按铁律②「环境缺失显式 SKIP」返回 **rc=2** ⇒ 本地通道 `counts is None`
#      ⇒ 直接判 `FAIL（rc=2）`。于是"天气厂商 503"在门禁里长得和"我把产品改坏了"一模一样
#      （`.2034` 那一晚就是被这条红拖住：真机批次整批红 ⇒ 证据只能写成 EXECUTED-FAILED
#       ⇒ 发版停摆，而停摆的原因根本不在本仓）。
#   ② pytest 套件**整文件全跳过** ⇒ 只有两条路：登记进表（真跑的那一班被判「过期凭据」红）
#      或不登记（「未登记的整文件跳过」红）—— 表本身表达不了「本机常执行、本轮因环境全跳过」。
#
# ⇒ 正解与 §104 同构：**凭据跟着 skip 走**，由套件自己在输出里打一行机器可读的
#   `SKIP_CREDENTIAL: 原因=…；责任人=…；补跑=…；复核=…`，本地通道据此把该套件判成
#   **SKIPPED**（三态，不是 PASS），并把四要素原样留在批次日志里。
#
# ⚠ 三条硬口径，缺一条就变成"谁都能自封跳过"：
#   · 字段名与 **CI 通道同源**（`SKIP_REASON_MARKERS`），不另起一套词；
#   · 除"四个标记都在"外**还要求每个标记后面有非空值** —— 否则一行
#     `SKIP_CREDENTIAL: 原因= 责任人= 补跑= 复核=` 就能白拿 SKIPPED（违铁律②）；
#   · 只在「一条都没跑成」时看它（rc=2 且无计数行 / executed==0 且 skipped>0）⇒
#     判红、判绿都走不到这条路，本函数**没有**能力把红洗成灰。
SKIP_CREDENTIAL_MARK = "SKIP_CREDENTIAL:"

#: 标记词 → 凭据字段名。由 `SKIP_REASON_MARKERS` 与 `SKIP_FIELDS` **按位配对**推导
#: （§104 的教训就是"同一语义两处各写一份 ⇒ 必漂"）；配对错位由
#: `tests/test_inline_skip_credential.py` 负职责住。
_INLINE_CREDENTIAL_FIELDS = tuple(zip((m[:-1] for m in SKIP_REASON_MARKERS), SKIP_FIELDS))


def parse_inline_skip_credential(text: str) -> dict:
    """从套件**自己的输出**取出自报凭据行 ⇒ `{reason, who, compensation, when}`。

    取不到该行 / 缺字段 / 字段值为空 ⇒ 返回 `{}`（调用方按"无凭据"处理：不猜、不放宽）。

    ⚠ 解析按 `；` `;` **先切段**、再要求每段以对应标记开头 —— 不能直接
    `原因=([^；;]*)`：那样 `原因= 责任人=x；…` 里"空的原因"会把下一段的文字吞进来，
    一行空话就骗到 SKIPPED（违铁律②）。同一字段出现两次同样算**不合格**（len != 1）。
    """
    if not text:
        return {}
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith(SKIP_CREDENTIAL_MARK):
            continue
        parts = [p.strip() for p in re.split(r"[；;]", s[len(SKIP_CREDENTIAL_MARK):])
                 if p.strip()]
        # ⚠ **严格**：段数必须恰好等于字段数。多出来的段说明某个**值里混进了分隔符**，
        #   宽松版会把那一段静默丢掉、把 `原因` 读成半句话 ⇒ 四要素"看着齐"、其实已被改写。
        #   凭据的完整性比"放行一条跳过"重要 ⇒ 宁可读成无凭据而判红（下一轮补上就好）。
        if len(parts) != len(_INLINE_CREDENTIAL_FIELDS):
            return {}
        got: dict[str, str] = {}
        for cn, key in _INLINE_CREDENTIAL_FIELDS:
            hit = [p[len(cn) + 1:].strip() for p in parts if p.startswith(cn + "=")]
            if len(hit) != 1 or not hit[0]:
                return {}
            got[key] = hit[0]
        return got
    return {}


def inline_skip_credential(text: str) -> tuple[str, str]:
    """判定"套件自报的内联凭据"是否**四要素齐且非空**。返回 `(verdict, why)`。

    `verdict ∈ {"SKIPPED", "NONE"}` —— 故意**不返回 RED**：本函数只回答"有没有凭据"，
    "凭据合不合格（是否过期 / 是否环境类）"是 `skip_declared_verdict` 对**表**的职责，
    两条通道各判各的，别在一条路上叠两套口径。
    """
    got = parse_inline_skip_credential(text)
    if not got:
        return ("NONE", "输出里没有自报凭据行（%s），或四要素不全 / 有空值"
                % SKIP_CREDENTIAL_MARK)
    return ("SKIPPED", "凭据内联在本轮输出里（原因=%s ‖ 复核=%s）"
            % (got["reason"][:60], got["when"][:40]))



def format_skip_credential(reason: str, who: str, compensation: str, when: str) -> str:
    """拼一行**能被 :func:`parse_inline_skip_credential` 原样读回**的跳过凭据。

    写侧与读侧都在本文件（同一份格式），配套用例做的是**往返**（format → parse → 逐字段相等）
    ⇒ 任何一侧改分隔符/改标记词，另一侧当场红。
    ⚠ 四个入参里出现 `；`/`;` 会破坏字段边界（把后面的字段吞进前一个）⇒ 调用方自己保证；
      真出现了也别在这里静默改写 —— 静默改写出来的凭据读回去就不是人写的那句。
    """
    return "%s 原因=%s；责任人=%s；补跑=%s；复核=%s" % (
        SKIP_CREDENTIAL_MARK, reason, who, compensation, when)



# --------------------------------------------------------------------------- #
# 【2026-12-27 · A-37 WP-05】**部分跳过**的凭据：已知跳过点登记表
# --------------------------------------------------------------------------- #
# 缺口（全面审查 R2-20）：上面的凭据只管「整文件全跳过」。一个文件只要**有一条用例执行**，
# 其余用例被 `skipif` 跳掉就是绿的 —— 新加一个 `skipif` 就能把一条用例永远静默跳过，
# 而 CI 照绿。本表把「哪些用例允许跳、为什么、谁负责、何时复核」显式登记：
#
#   · **CI 通道**（`tools/_verify_ci_executed_count.py`）：junit 里每个被跳过的用例，
#     文案内联四要素 **或** `文件::用例名` 在 `SKIP_SITES` 里且所在组未过期 ⇒ 放行；否则判红。
#   · **本地通道**（`tests/run_all_tests.py::run_one`）只认**内联四要素**与 `SKIP_REASON_PREFIXES`
#     —— pytest 的 `-rs` 摘要只给 `文件:行号`，拿不到用例名。这不对称是有意的：本机能看见、
#     能当场修；登记表是给「CI 环境结构性缺失（data/ 不入库 / 无 Tk / 无 node…）」留的出口。
#
# 表从哪来：2026-12-27 对 `tests/` 与 `web/backend/tests/` 做 **AST 级盘点**得出
# （97 个跳过点 / 46 个文件：测试函数内 69、夹具 11、助手函数 6、模块级 11）。
# 模块级跳过（整文件）不进表 —— 那是上面 `SKIP_DECLARED` / 内联凭据的管辖面。
# ⚠ 登记是**到期作废**的（`when`）：到复核日没人续期 ⇒ 跳过它的 CI 判红 ⇒ 逼人回头看一眼。
# ⚠ 新增跳过点不在表里 ⇒ 判红；要放行就把它登记进来（写清归哪一组），或把四要素内联进文案。
# 一个用例有多个跳过点、分属不同组时，值是多组元组（任一组有效即放行）。

#: 跳过点分组：四要素（与 `SKIP_FIELDS` 同构）。`when` 是复核日期（过期即失效）。
SKIP_SITE_GROUPS: dict[str, dict] = {
    "IMPORT_MISSING": {
        "reason": "运行环境缺可导入模块（tkinter / app_window / openpyxl / pywin32 / 桌面模块）",
        "who": "维护者",
        "compensation": "在带这些模块的解释器下跑该套件（系统 py -3 或带 Tk 的 venv）",
        "when": "2027-06-30",
    },
    "TOOL_MISSING": {
        "reason": "外部工具或 venv 不在当前环境（node / esbuild / openssl / signtool / bandit / 视觉回归脚本）",
        "who": "维护者",
        "compensation": "由对应门禁覆盖：dev.py fe（node）、CI gate-static（bandit）、发版列车签名套件",
        "when": "2027-06-30",
    },
    "DATA_OR_FIXTURE": {
        "reason": "夹具 / 模板 / 样本在 data/（用户业务数据，不入库）或未随环境提供",
        "who": "维护者",
        "compensation": "在有 data/ 的开发机上由主套件执行；CI 由 runner 注入夹具镜像（dev.py sync-fixtures）",
        "when": "2027-06-30",
    },
    "NO_DIST": {
        "reason": "本机未构建 dist 产物",
        "who": "维护者",
        "compensation": "发版列车的 PACK 套件与 release.py 产物对账",
        "when": "2027-06-30",
    },
    "ENV_STATE": {
        "reason": "环境状态不满足用例前提（模板被外部进程占用 / 根证书已部署 / 回环端口 / 夹具形态 / 更新模式）",
        "who": "改动该用例的引入者",
        "compensation": "前提满足后复跑该套件；到复核日仍未补齐则改为内联四要素或删掉跳过",
        "when": "2027-06-30",
    },
    "PLATFORM": {
        "reason": "只在非 Windows 平台跳过（CI runner 恒为 Windows，正常不触发）",
        "who": "维护者",
        "compensation": "无需补跑；触发即说明 runner 平台变了",
        "when": "2027-06-30",
    },
}

#: 已知跳过点：`"仓内相对路径::用例名"` → 所在组（参数化用例按 `用例名[` 之前的部分匹配）。
SKIP_SITES: dict[str, tuple[str, ...]] = {
    # tests/test_backup_behavior.py
    "tests/test_backup_behavior.py::test_b4a_verb_undo_text": ("IMPORT_MISSING",),
    "tests/test_backup_behavior.py::test_b4b_two_verbs_differ": ("IMPORT_MISSING",),
    "tests/test_backup_behavior.py::test_b5_signature_has_verb": ("IMPORT_MISSING",),
    "tests/test_backup_behavior.py::test_b6_message_is_honest_when_prebackup_failed": ("IMPORT_MISSING",),
    "tests/test_backup_behavior.py::test_b7_message_claims_undoable_when_prebackup_ok": ("IMPORT_MISSING",),
    # tests/test_ci_only_guards_locally.py
    "tests/test_ci_only_guards_locally.py::test_bandit_medium_plus_clean_locally": ("TOOL_MISSING",),
    "tests/test_ci_only_guards_locally.py::test_frozen_layer_coverage_guard_runs_locally": ("TOOL_MISSING",),
    "tests/test_ci_only_guards_locally.py::test_visual_regression_api_coverage_selftest": ("TOOL_MISSING",),
    # tests/test_daily_link_repoint.py
    "tests/test_daily_link_repoint.py::test_workbook_sheet_names_reads_real_workbook": ("DATA_OR_FIXTURE",),
    # tests/test_dev_exit_vocabulary.py
    "tests/test_dev_exit_vocabulary.py::test_前提_tsc有类型错误时的退出码确实是二": ("TOOL_MISSING",),
    # tests/test_e2e_fixture.py
    "tests/test_e2e_fixture.py::test_real_prepare_returns_a_frozen_canonical_name": ("DATA_OR_FIXTURE",),
    "tests/test_e2e_fixture.py::test_real_prepare_reverse_case_keeps_the_link_broken": ("DATA_OR_FIXTURE",),
    # tests/test_gate_coverage.py
    "tests/test_gate_coverage.py::test_g3_ci_command_matches_assumption": ("ENV_STATE",),
    "tests/test_gate_coverage.py::test_g4_no_markdown_stars_rendered": ("ENV_STATE",),
    # tests/test_gui_logic.py
    "tests/test_gui_logic.py::test_close_path_cancels_timers_persists_settings_and_destroys": ("ENV_STATE",),
    "tests/test_gui_logic.py::test_verify_patched": ("DATA_OR_FIXTURE",),
    # tests/test_gui_random.py
    "tests/test_gui_random.py::test_apply_random_values_writes_back": ("IMPORT_MISSING",),
    "tests/test_gui_random.py::test_apply_reports_change_counts": ("IMPORT_MISSING",),
    "tests/test_gui_random.py::test_macro_container_preserved": ("IMPORT_MISSING",),
    "tests/test_gui_random.py::test_macro_patch_markers_present": ("IMPORT_MISSING",),
    "tests/test_gui_random.py::test_multi_peak_h_formula_intact": ("IMPORT_MISSING",),
    "tests/test_gui_random.py::test_read_random_values_block_params": ("IMPORT_MISSING",),
    # tests/test_macro_com_batching.py
    "tests/test_macro_com_batching.py::test_fixrate_js_is_syntactically_valid": ("TOOL_MISSING",),
    # tests/test_macro_rel_guard.py
    "tests/test_macro_rel_guard.py::test_ensure_relationship_injects_when_none": ("DATA_OR_FIXTURE",),
    "tests/test_macro_rel_guard.py::test_ensure_relationship_is_idempotent_with_jdeext": ("DATA_OR_FIXTURE",),
    "tests/test_macro_rel_guard.py::test_ensure_relationship_raises_when_file_busy": ('DATA_OR_FIXTURE', 'PLATFORM'),
    "tests/test_macro_rel_guard.py::test_repair_does_not_lose_parts": ("DATA_OR_FIXTURE",),
    "tests/test_macro_rel_guard.py::test_repair_fixes_rel_when_jdeext_missing_but_patched": ("DATA_OR_FIXTURE",),
    "tests/test_macro_rel_guard.py::test_repair_fixes_rel_when_macro_already_patched": ("DATA_OR_FIXTURE",),
    "tests/test_macro_rel_guard.py::test_verify_accepts_jde_extension_only": ("DATA_OR_FIXTURE",),
    "tests/test_macro_rel_guard.py::test_verify_rejects_when_no_relationship_at_all": ("DATA_OR_FIXTURE",),
    # tests/test_param_integrity.py
    "tests/test_param_integrity.py::test_block_peak_is_gaussian_decay_not_growth": ("DATA_OR_FIXTURE",),
    "tests/test_param_integrity.py::test_dimensions_block_table_has_both": ("DATA_OR_FIXTURE",),
    "tests/test_param_integrity.py::test_dimensions_inline_tables_are_now_only": ("DATA_OR_FIXTURE",),
    "tests/test_param_integrity.py::test_dimensions_let_excess_compares_both_limits": ("DATA_OR_FIXTURE",),
    "tests/test_param_integrity.py::test_dimensions_let_tables_declare_and_consume_both": ("DATA_OR_FIXTURE",),
    "tests/test_param_integrity.py::test_tm01a_detects_dead_params_in_equiv_fixture": ("DATA_OR_FIXTURE",),
    "tests/test_param_integrity.py::test_tm01a_production_template_all_params_reachable": ("DATA_OR_FIXTURE",),
    "tests/test_param_integrity.py::test_tm01b_legacy_fixture_hits_all_four_shapes": ("DATA_OR_FIXTURE",),
    "tests/test_param_integrity.py::test_tm01b_production_template_has_no_half_parameterized_formula": ("DATA_OR_FIXTURE",),
    "tests/test_param_integrity.py::test_tm19_zero_change_rerun_keeps_noise_zone": ("DATA_OR_FIXTURE",),
    # tests/test_perf_budget.py
    "tests/test_perf_budget.py::test_frontend_bundle_within_budget": ("ENV_STATE",),
    # tests/test_random_inject_write_backend.py
    "tests/test_random_inject_write_backend.py::test_params_with_locked_file_still_raises": ("IMPORT_MISSING",),
    "tests/test_random_inject_write_backend.py::test_partial_switch_only_open_sheets_are_planned": ("DATA_OR_FIXTURE",),
    "tests/test_random_inject_write_backend.py::test_switch_all_off_yields_empty_plan": ("DATA_OR_FIXTURE",),
    "tests/test_random_inject_write_backend.py::test_switch_all_on_matches_no_switch": ("DATA_OR_FIXTURE",),
    "tests/test_random_inject_write_backend.py::test_switch_closed_sheet_is_not_written": ("DATA_OR_FIXTURE",),
    "tests/test_random_inject_write_backend.py::test_switch_unlisted_sheet_counts_as_on": ("DATA_OR_FIXTURE",),
    "tests/test_random_inject_write_backend.py::test_zero_params_with_locked_file_returns_zero": ("IMPORT_MISSING",),
    # tests/test_readback_summary.py
    "tests/test_readback_summary.py::test_validation_messages": ("IMPORT_MISSING",),
    # tests/test_recognition.py
    "tests/test_recognition.py::test_detected_set_matches_expected_exactly": ("IMPORT_MISSING",),
    "tests/test_recognition.py::test_sheet_kind_matches": ("IMPORT_MISSING",),
    # tests/test_release_tool.py
    "tests/test_release_tool.py::test_real_exe_version_agrees_with_source_numerically": ("NO_DIST",),
    # tests/test_repair_donor_selection.py
    "tests/test_repair_donor_selection.py::test_repair_macro_corrupt_package_raises_chinese_runtime_error": ("DATA_OR_FIXTURE",),
    # tests/test_resolve_macro_entry.py
    "tests/test_resolve_macro_entry.py::test_internal_api_is_not_returned_verbatim": ("DATA_OR_FIXTURE",),
    "tests/test_resolve_macro_entry.py::test_is_runnable_rejects_internal_api": ("DATA_OR_FIXTURE",),
    "tests/test_resolve_macro_entry.py::test_real_entry_is_returned": ("DATA_OR_FIXTURE",),
    "tests/test_resolve_macro_entry.py::test_unknown_name_falls_back_to_zero_arg_entry": ("DATA_OR_FIXTURE",),
    # tests/test_run_core_fake.py
    "tests/test_run_core_fake.py::test_f2_stale_macro_is_autopatched_before_run": ("DATA_OR_FIXTURE",),
    "tests/test_run_core_fake.py::test_s0b_unpatched_macro_rejected_before_start_app": ("DATA_OR_FIXTURE",),
    # tests/test_run_snapshot.py
    "tests/test_run_snapshot.py::test_rounds1_grid_writes_unchanged": ("ENV_STATE",),
    "tests/test_run_snapshot.py::test_rounds3_behaviour_unchanged": ("ENV_STATE",),
    "tests/test_run_snapshot.py::test_save_fail_behaviour_unchanged": ("ENV_STATE",),
    "tests/test_run_snapshot.py::test_single_behaviour_unchanged": ("ENV_STATE",),
    # tests/test_sampling.py
    "tests/test_sampling.py::test_real_templates_shapes_are_all_known": ("DATA_OR_FIXTURE",),
    # tests/test_sampling_plan.py
    "tests/test_sampling_plan.py::test_real_template_plan_is_complete_and_matches_hand": ("DATA_OR_FIXTURE",),
    # tests/test_save_config_preserves_macro.py
    "tests/test_save_config_preserves_macro.py::test_m0_baseline_macro_intact": ("DATA_OR_FIXTURE",),
    "tests/test_save_config_preserves_macro.py::test_m1_macro_container_preserved": ("DATA_OR_FIXTURE",),
    "tests/test_save_config_preserves_macro.py::test_m2_config_written_and_readable": ("DATA_OR_FIXTURE",),
    "tests/test_save_config_preserves_macro.py::test_m3_switches_written": ("DATA_OR_FIXTURE",),
    "tests/test_save_config_preserves_macro.py::test_s1_bypass_is_detected": ("DATA_OR_FIXTURE",),
    "tests/test_save_config_preserves_macro.py::test_save_full_config_callable": ("DATA_OR_FIXTURE",),
    # tests/test_save_unify.py
    "tests/test_save_unify.py::test_config_value_written_back": ("IMPORT_MISSING",),
    "tests/test_save_unify.py::test_macro_preserved": ("IMPORT_MISSING",),
    "tests/test_save_unify.py::test_plan_switch_writes_algorithm": ("IMPORT_MISSING",),
    "tests/test_save_unify.py::test_random_params_written_back": ("IMPORT_MISSING",),
    # tests/test_signing.py
    "tests/test_signing.py::test_real_read_signature_matches_signer_and_trust_state": ("TOOL_MISSING",),
    "tests/test_signing.py::test_real_unsigned_copy_is_rejected": ("TOOL_MISSING",),
    "tests/test_signing.py::test_real_wrong_expected_thumbprint_fails": ("TOOL_MISSING",),
    "tests/test_signing.py::test_sign_real_pe_and_read_back_structure": ("TOOL_MISSING",),
    "tests/test_signing.py::test_strict_verify_matches_real_trust_state": ('ENV_STATE', 'TOOL_MISSING'),
    "tests/test_signing.py::test_tamper_after_signing_is_detected": ("TOOL_MISSING",),
    # tests/test_template_macro.py
    "tests/test_template_macro.py::test_batch_structure_patch_keeps_macro_syntactically_valid": ("TOOL_MISSING",),
    "tests/test_template_macro.py::test_batch_structure_wired_in_real_template": ("TOOL_MISSING",),
    "tests/test_template_macro.py::test_prepatch_backup_selection_ignores_mtime_and_picks_anchor_complete": ("DATA_OR_FIXTURE",),
    "tests/test_template_macro.py::test_weather_history_patch_keeps_macro_syntactically_valid": ("TOOL_MISSING",),
    "tests/test_template_macro.py::test_zero_arg_weather_entry_keeps_macro_syntactically_valid": ("TOOL_MISSING",),
    # tests/test_template_precheck.py
    "tests/test_template_precheck.py::test_real_template_has_no_half_parameterized": ("DATA_OR_FIXTURE",),
    "tests/test_template_precheck.py::test_real_template_nine_sheets_and_epsilon_kept": ("DATA_OR_FIXTURE",),
    # tests/test_ui_layout_overflow.py
    "tests/test_ui_layout_overflow.py::test_hint_collapse_is_reachable": ('ENV_STATE', 'IMPORT_MISSING'),
    "tests/test_ui_layout_overflow.py::test_no_block_overflows": ('ENV_STATE', 'IMPORT_MISSING'),
    "tests/test_ui_layout_overflow.py::test_no_overflow_after_probe_removed": ('ENV_STATE', 'IMPORT_MISSING'),
    "tests/test_ui_layout_overflow.py::test_oversized_probe_is_detected": ('ENV_STATE', 'IMPORT_MISSING'),
    "tests/test_ui_layout_overflow.py::test_tiers_really_resize": ('ENV_STATE', 'IMPORT_MISSING'),
    # tests/test_weather_city_nanjing.py
    "tests/test_weather_city_nanjing.py::test_build_script_does_not_rebuild_existing_fixture": ("DATA_OR_FIXTURE",),
    "tests/test_weather_city_nanjing.py::test_built_variant_weather_city_is_nanjing": ('DATA_OR_FIXTURE', 'ENV_STATE'),
    "tests/test_weather_city_nanjing.py::test_data_fixtures_weather_city_is_nanjing": ("DATA_OR_FIXTURE",),
    "tests/test_weather_city_nanjing.py::test_rename_variant_fixture_has_usable_date_columns": ("DATA_OR_FIXTURE",),
    # tests/test_weather_sync.py
    "tests/test_weather_sync.py::test_format_row_matches_macro_written_fixtures": ('DATA_OR_FIXTURE', 'ENV_STATE'),
    # tests/test_write_parts_preserved.py
    "tests/test_write_parts_preserved.py::test_data_triad_replaced_together": ("DATA_OR_FIXTURE",),
    "tests/test_write_parts_preserved.py::test_plain_still_writable": ("DATA_OR_FIXTURE",),
    "tests/test_write_parts_preserved.py::test_registry_parts_not_overwritten": ("DATA_OR_FIXTURE",),
    "tests/test_write_parts_preserved.py::test_rich_sample_no_part_loss": ("DATA_OR_FIXTURE",),
    "tests/test_write_parts_preserved.py::test_save_preserve_macro_corrupt_package_raises_chinese_runtime_error": ("DATA_OR_FIXTURE",),
    "tests/test_write_parts_preserved.py::test_sensitive_parts_preserved": ("DATA_OR_FIXTURE",),
    "tests/test_write_parts_preserved.py::test_sheet_ref_ids_intact": ("DATA_OR_FIXTURE",),
    # tests/test_write_path_guards.py
    "tests/test_write_path_guards.py::test_save_full_config_locked_aborts": ("DATA_OR_FIXTURE",),
    "tests/test_write_path_guards.py::test_save_full_config_locked_no_partial_write": ("DATA_OR_FIXTURE",),
    # web/backend/tests/test_api_contract.py
    "web/backend/tests/test_api_contract.py::test_frontend_run_params_contract_matches_backend": ("TOOL_MISSING",),
    "web/backend/tests/test_api_contract.py::test_repair_macro_exclusively_locked_returns_409_not_500": ("PLATFORM",),
    # web/backend/tests/test_engine_produced.py
    "web/backend/tests/test_engine_produced.py::test_detect_engine_does_not_claim_missing_pywin32": ("TOOL_MISSING",),
    "web/backend/tests/test_engine_produced.py::test_prog_id_registered_true_for_installed_wps": ("PLATFORM",),
    # web/backend/tests/test_instancelock_race.py
    "web/backend/tests/test_instancelock_race.py::test_concurrent_acquire_grants_exactly_one_holder": ("PLATFORM",),
    # web/backend/tests/test_random_param_domain.py
    "web/backend/tests/test_random_param_domain.py::test_matches_real_desktop_implementation": ("IMPORT_MISSING",),
    # web/backend/tests/test_tplconfig_random_params.py
    "web/backend/tests/test_tplconfig_random_params.py::test_single_dimension_template_marks_now_unavailable": ("DATA_OR_FIXTURE",),
    # web/backend/tests/test_weather_equivalence.py
    "web/backend/tests/test_weather_equivalence.py::test_archive_arm_keeps_macro_pop_uv": ("DATA_OR_FIXTURE",),
    "web/backend/tests/test_weather_equivalence.py::test_two_arm_equivalence_against_macro_written_fixture": ("DATA_OR_FIXTURE",),
}

#: 按文案前缀兜底的跳过点：跨文件夹具（如契约套件的 conftest）的 skip 拿不到归属用例，
#: 只能按文案认。前缀 → 所在组。
SKIP_REASON_PREFIXES: dict[str, str] = {
    "无法在 127.0.0.1 起回环服务器": "ENV_STATE",
}


def _when_problem(when: str, now=None) -> str:
    """复核日期 / 发版号形态是否仍然有效；有效返回空串，否则返回原因。"""
    when = str(when or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", when):
        y, m, d = (int(x) for x in when.split("-"))
        if date(y, m, d) < (now or today()):
            return "凭据已过期（when=%s）" % when
        return ""
    if re.match(r"^v?\d{4}\.\d+", when):
        return ""
    return "when 不是日期或发版号形态：%r" % when


def skip_site_verdict(rel_path: str, test_name: str | None, reason: str,
                      now=None, groups=None, sites=None) -> tuple[str, str]:
    """判定一条**被跳过的用例**有没有凭据 ⇒ ``(verdict, why)``，verdict ∈ {"SKIPPED", "RED"}。

    三条路，任一条成立即放行（顺序 = 凭据最具体优先）：
      ① 文案内联四要素（:func:`skip_reason_verdict`）；
      ② ``rel_path::test_name`` 在 ``sites`` 里，且所在**任一**组四要素齐、未过期；
      ③ 文案以 ``SKIP_REASON_PREFIXES`` 的某个前缀开头，且其所在组有效。
    ``test_name`` 传 None（本地通道拿不到用例名）⇒ 只走 ① ③。
    ``groups`` / ``sites`` / ``now`` 可注入，供判别力自检与到期边界用例使用。
    """
    verdict, why = skip_reason_verdict(reason)
    if verdict == "SKIPPED":
        return verdict, why
    table = SKIP_SITES if sites is None else sites
    grp = groups if groups is not None else SKIP_SITE_GROUPS
    candidates: list[str] = []
    if test_name and rel_path:
        key = "%s::%s" % (rel_path, test_name.split("[")[0])
        candidates.extend(table.get(key, ()))
    for prefix, gid in SKIP_REASON_PREFIXES.items():
        if isinstance(reason, str) and reason.startswith(prefix):
            candidates.append(gid)
    checked: list[str] = []
    for gid in candidates:
        entry = grp.get(gid)
        if not entry:
            checked.append("组 %s 未定义" % gid)
            continue
        missing = [k for k in SKIP_FIELDS if not str(entry.get(k, "")).strip()]
        if missing:
            checked.append("组 %s 缺字段：%s" % (gid, "、".join(missing)))
            continue
        problem = _when_problem(entry["when"], now)
        if problem:
            checked.append("组 %s %s" % (gid, problem))
            continue
        return "SKIPPED", "登记在册的已知跳过点（%s：%s / 复核 %s）" % (
            gid, str(entry["reason"])[:40], entry["when"])
    if checked:
        return "RED", "；".join(checked)
    return "RED", "未登记的跳过点，文案里也没有四要素"
