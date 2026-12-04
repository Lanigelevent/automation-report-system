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

