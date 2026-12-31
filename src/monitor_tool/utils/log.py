"""磁盘日志与日志标签辅助。"""

from __future__ import annotations

import contextlib
import datetime
import faulthandler
import os
import re
import threading
import time

from monitor_tool.utils.applog import app_logger

# 2026-09-02（I4/ADR-2）：日志模块是**最底层叶子工具**，不再反向依赖 core.constants。
# 基目录由同层 utils/paths 解析（原先经 core.constants.HERE 间接取得，绕一层且让
# utils 依赖 core）；_disk_log_lock 原在 core.constants 属"远距离作用"可变状态，迁回本地。
from monitor_tool.utils.paths import _resolve_base_dir

# 日志轮转阈值（2026-09-02 全检 P1：日志无上限增长）。
MAX_LOG_BYTES = 8 * 1024 * 1024     # 单文件上限 8 MB
MAX_LOG_BACKUPS = 3                 # 最多保留 3 个历史分片（.1 ~ .3）
_ROTATE_CHECK_EVERY = 64            # 每写 64 次才 stat 一次，避免高频刷日志时逐行 stat

# 运行日志基目录（= 项目根或 exe 所在目录；由同层 utils/paths._resolve_base_dir 解析，
# 原先经 core.constants.HERE 间接取得——该常量已按 I4/ADR-2 迁出删除）。
# 模块级一次性解析：frozen 标志在解释器启动即定，不存在导入时序差异。
_LOG_BASE = _resolve_base_dir()

# 磁盘写锁：跨线程串行化落盘与轮转（原在 core.constants，I4/ADR-2 迁回属地）。
_disk_log_lock = threading.Lock()

# 落盘失败只告警一次，避免逐行刷屏。
# 【2026-09-01 移回本模块】原先定义在 monitor_tool/core/constants.py，但它是
# **运行时可变状态**（下面用 `global` 改成 True），不是常量。放在 constants 里会造成
# 远距离作用：读代码的人在本文件看到 global，却要去 constants 找初值；且 constants 里
# 其它名字都是真常量，混在一起会让人误以为这个标志也不可变。
# 迁移前还有个隐蔽后果：初值只有靠 `from ...constants import *` 才拿得到，
# 一旦把星号导入改成显式导入（星号导入治理），漏掉它就会在运行期 NameError。
_DISK_LOG_WARNED = False
_ROTATE_COUNTER = 0

# 用户主目录：日志要脱敏的就是这一段。<user>\... → ~\...
# 预编译成正反斜杠两种写法都命中的模式；此处取不到主目录时（极罕见）退化为纯正则兜底。
def _build_home_pattern():
    pats = []
    home = None
    try:
        home = os.path.expanduser("~")
    except Exception:
        home = None
    if home and len(home) > 3:
        pats.append(re.escape(home))
    # 兜底：任意盘符下的 \Users\<用户名>\ 段（Windows 主目录惯例）
    pats.append(r"(?i:[A-Za-z]:[\\/]Users[\\/][^\\/\r\n]+)")
    return re.compile("(?:{})".format("|".join(pats)))


_HOME_RE = _build_home_pattern()

# ---------------------------------------------------------------------------
# 凭证脱敏（2026-10-30 · 评审 P3 收口）
# ---------------------------------------------------------------------------
# 为什么需要：日志会记录**启动横幅、兜底链接、API 报错、异常上下文** —— 这些
# 都可能带着凭证（`?bt=` 入口链接、`X-Api-Token` 头、`MONITOR_API_TOKEN=…`）。
# 日志随程序分发/回传排障 ⇒ 凭证一旦落盘就等于泄漏，而且**无法回收**
# （改 token = 让已发出去的链接全部失效，代价转嫁给用户）。
#
# 为什么放在这里而不是各调用点：落盘口是**唯一**的（`_disk_log` /
# `logging_bridge` / 崩溃日志 / 复制到剪贴板全走本函数）—— 在入口做才不会
# 出现"新增一处 print 忘了脱敏"的缺口（仓内已多次被这类漏点教训）。
# 判别力：删掉任意一条规则，`test_sanitize_redacts_credential_forms` 立刻红。
_SECRET_FORM_RES: tuple[tuple[re.Pattern[str], str], ...] = (
    # 查询串：?token=… / &token=… / ?bt=…
    # （一次性 bt 同样不该落盘：它就是"打开即得凭证"的那把钥匙）
    (re.compile(r"(?i)([?&](?:token|bt)=)[^&\s\"'<>\)\],;]+"), r"\1***"),
    # 请求头：X-Api-Token: … / X-Api-Token=…
    (re.compile(r"(?i)(\bX-Api-Token\s*[:=]\s*)[^\s,;\"'<>]+"), r"\1***"),
    # 环境变量原样打印（诊断快照 / 启动横幅）
    (re.compile(r"(?i)(\bMONITOR_(?:API|BOOTSTRAP)_TOKEN\s*=\s*)[^\s;&\"',]+"), r"\1***"),
    # Cookie：monitor_token=…
    (re.compile(r"(?i)(\bmonitor_token=)[^;\s\"',]+"), r"\1***"),
)
# 样式化规则之上的**最后一道网**：把当前进程实际生效的凭证**值**本身抹掉。
# 只对 ≥8 字符的值生效 —— 用户手工设的短 token（如 "abc"）若全局替换，
# 会把正常文本改得面目全非（日志失去排障价值）。
_MIN_EXACT_SECRET_LEN = 8
_EXACT_SECRET_CACHE: dict[tuple[str, ...], re.Pattern[str]] = {}


def _exact_secret_pattern() -> re.Pattern[str] | None:
    """当前进程内**实际生效**的凭证值（≥8 字符）组成的兜底正则。

    ⚠ 每次调用都读环境变量：桌面外壳是在 import 本模块**之后**才生成令牌的，
    把"模块导入时的值"缓存下来会**永远为空**（那就成了一条不生效的守卫）。
    """
    values = tuple(sorted({
        v.strip()
        for v in (os.environ.get("MONITOR_API_TOKEN", ""),
                  os.environ.get("MONITOR_BOOTSTRAP_TOKEN", ""))
        if v and len(v.strip()) >= _MIN_EXACT_SECRET_LEN
    }))
    if not values:
        return None
    pat = _EXACT_SECRET_CACHE.get(values)
    if pat is None:
        # 长值优先：短值若是长值的前缀，先替换会把它切成两段（后半截漏网）
        pat = re.compile("|".join(re.escape(v)
                                  for v in sorted(values, key=len, reverse=True)))
        if len(_EXACT_SECRET_CACHE) >= 8:      # 令牌轮换可能有界，但别无限涨
            _EXACT_SECRET_CACHE.clear()
        _EXACT_SECRET_CACHE[values] = pat
    return pat


def sanitize_path(s: str) -> str:
    """日志脱敏：用户主目录段 → `~`，**并且**凭证形态 → `***`。

    路径部分：只替换 `C:\\Users\\<用户名>` 这一段，保留其后的目录结构
    （如 `~\\Desktop\\…`）—— 排障仍需知道"在哪个目录下出的事"，只是不该
    连带暴露机主账号名。

    【2026-09-02 全检 P1】运行日志里逐条记录着 `C:\\Users\\ZCX\\Desktop\\…` 这类完整路径，
    该日志会随程序分发/回传，**用户名属于个人身份信息**。GUI 文本框里仍显示完整路径
    （本机排查需要），脱敏只作用于落盘副本。

    【2026-10-30 · 评审 P3】凭证部分见上方 `_SECRET_FORM_RES` 的说明。函数名沿用
    旧名（调用点很多：`_disk_log` / `logging_bridge` / 崩溃日志 / 剪贴板），
    语义已从"路径脱敏"扩为"日志文本脱敏"。
    """
    if not isinstance(s, str) or not s:
        return s
    out = s
    try:
        out = _HOME_RE.sub("~", s)
        for pat, repl in _SECRET_FORM_RES:
            out = pat.sub(repl, out)
        exact = _exact_secret_pattern()
        if exact is not None:
            out = exact.sub("***", out)
        return out
    except Exception:
        # 失败也要交出**已完成的**脱敏结果（而不是原文）：半脱敏好过全泄漏
        return out


def _rotate_if_needed(p: str) -> None:
    """按大小轮转：`x.txt` → `x.txt.1` → `x.txt.2` → `x.txt.3`（最老的丢弃）。

    必须在持锁状态下调用。轮转失败不抛出——日志是旁路，绝不能因为整理日志
    而打断主流程（旧实现的既定原则，此处延续）。
    """
    try:
        if os.path.getsize(p) < MAX_LOG_BYTES:
            return
    except OSError:
        return  # 文件不存在/不可访问：正常写入路径会自己报错，这里不必多事
    try:
        for i in range(MAX_LOG_BACKUPS, 0, -1):
            src = "%s.%d" % (p, i)
            if not os.path.exists(src):
                continue
            if i >= MAX_LOG_BACKUPS:
                os.remove(src)          # 超出保留份数，丢弃最老的
            else:
                os.replace(src, "%s.%d" % (p, i + 1))
        os.replace(p, p + ".1")
    except Exception as e:
        app_logger.info(f"! 运行日志轮转失败（不影响主流程）：{e}")


def _default_run_log_path() -> str:
    """默认运行日志路径（程序所在目录下的 logs/，与 exe 同级的 logs/ 同一口径）。"""
    return os.path.join(_LOG_BASE, "logs", "监测数据自动添加_运行日志.txt")


def run_log_path() -> str:
    """运行日志的**绝对路径（单源）**。

    【2026-09-17 抽出】原先这条路径在 `_disk_log` 里出现两遍（正常分支 +
    "外部路径写失败降级"分支），Web 端要提供「打开日志目录」还得再拼第三遍 ——
    三处硬编码同一个文件名，改一处必漏。现收敛成本函数 + `_default_run_log_path`。

    ⚠ 语义**严格复刻**原实现，不得"顺手改进"：
      · ``WB_RUN_LOG`` 是**文件路径**，不是目录；
      · 它指向一个**已存在的目录**被视为无效配置（见该处 【2026-09-06 P2-1】 说明），
        此时回退默认路径 —— 改成"目录 + 固定文件名"会静默改变既有配置的行为。
    """
    p = (os.environ.get("WB_RUN_LOG") or "").strip()
    if p and not os.path.isdir(p):
        return p
    return _default_run_log_path()


def _write_default_fallback(s: str, orig_err: Exception) -> bool:
    r"""把一条日志改写到**默认路径**；写成功返回 True，写不进返回 False。

    【2026-09-06 P2-1】仅供 `_disk_log` 的「外部路径不可写」降级分支调用。
    返回值即「降级是否成功」的**显式契约**：

    · True  —— 日志没丢，并已把 ``WB_RUN_LOG`` 摘掉（后续写入直接走默认路径），
               同时按「只告警一次」惯例提示降级原因；
    · False —— 默认路径同样不可写（磁盘满 / 只读 / 权限），返回后由调用方落
               统一「运行日志落盘失败」告警。本分支**不再自行处理**：本函数就是
               落盘口自身，此处调 `_disk_log` 会自我递归。
    """
    global _DISK_LOG_WARNED
    p2 = _default_run_log_path()
    try:
        d2 = os.path.dirname(p2)
        if d2 and not os.path.isdir(d2):
            os.makedirs(d2, exist_ok=True)
        with open(p2, "a", encoding="utf-8") as fh:
            fh.write(sanitize_path(s))
    except Exception:
        return False            # 默认路径也写不进：WB_RUN_LOG 原样保留，下次仍会重试降级
    os.environ.pop("WB_RUN_LOG", None)  # 后续写入直接走默认路径
    if not _DISK_LOG_WARNED:
        _DISK_LOG_WARNED = True
        app_logger.info(f"! 外部日志路径 WB_RUN_LOG 不可写，已降级到默认路径 {p2}（原错误：{orig_err}）")
    return True


def _disk_log(s: str) -> None:
    """把日志同时落盘到运行日志文件（追加写）。

    GUI 加强：除 GUI 文本框外，运行日志持久化到磁盘，便于事后排查与后台批运行追溯。
    路径：环境变量 WB_RUN_LOG 指定，否则默认写在程序所在目录的 logs/ 子目录
    （logs/监测数据自动添加_运行日志.txt）。写盘失败仅告警一次，不影响主流程。

    【审查第3轮】旧实现静默吞掉所有异常，磁盘满/只读/路径含非法字符时用户完全无感，
    事后无法追溯。改为：首次失败时打印明确告警并抑制后续重复刷屏。"""
    global _DISK_LOG_WARNED, _ROTATE_COUNTER
    p = run_log_path()
    use_default = (p == _default_run_log_path())
    try:
        with _disk_log_lock:
            # logs/ 在全新环境（或用户手动删过）下可能不存在，补建后再写。
            d = os.path.dirname(p)
            if d and not os.path.isdir(d):
                os.makedirs(d, exist_ok=True)
            _ROTATE_COUNTER += 1
            if _ROTATE_COUNTER >= _ROTATE_CHECK_EVERY or _ROTATE_COUNTER == 1:
                _ROTATE_COUNTER = 0
                _rotate_if_needed(p)
            # 脱敏只作用于落盘副本：GUI 文本框保留完整路径便于本机排查。
            with open(p, "a", encoding="utf-8") as fh:
                fh.write(sanitize_path(s))
    except Exception as e:
        # 【2026-09-06 P2-1】外部指定路径写失败（只读/网络盘/权限）：永久降级到
        # 默认路径重试一次——宁可降级，不可让整条日志流全程无盘可落。
        # 降级结果由 `_write_default_fallback` 的返回值显式表达（True=已降级成功、
        # 落盘未丢；False=连默认路径都写不进），取代原先「降级重试失败就 pass」
        # 的静默形态：调用方据此决定是否落到统一告警，而不是靠控制流隐式传播。
        if not use_default and _write_default_fallback(s, e):
            return
        if not _DISK_LOG_WARNED:
            _DISK_LOG_WARNED = True
            app_logger.info(f"! 运行日志落盘失败（不影响主流程）：{type(e).__name__} -> {e}")

def _log_tag(s: str) -> str | None:
    """根据日志内容推断配色 tag：失败/异常→红，警告→橙，完成/成功→绿。"""
    if not isinstance(s, str):
        return None
    if any(k in s for k in ("失败", "异常", "错误", "Error", "error", "Traceback", "Trace")):
        return "err"
    if any(k in s for k in ("警告", "⚠", "Warning", "warn", "注意")):
        return "warn"
    if any(k in s for k in ("完成", "成功", "===== 运行结束", "OK", "ok", "已写入")):
        return "ok"
    return None


# ── 结构化日志字段（2026-10-17 P0-1）──────────────────────────────────────────
# 为什么要它：现场报「追加失败」时，手里只有一段中文日志 —— 要人工 grep 出任务、
# 再翻 events 分片、再对时间，MTTR 完全取决于排障者的熟练度。给每行加 `k=v` 字段前缀
# 之后，机器可以按 task / stage 直接过滤，而**人可读性不变**（前缀在前、原文在后）。
#
# 两个刻意的边界：
#   · 只加前缀，原文一字不改 ⇒ 既有的日志断言、界面文案、人工阅读习惯全不受影响；
#   · 字段值走 sanitize_path ⇒ 路径类字段不会把用户名带进可分发的日志。
_LOG_FIELDS = threading.local()


def current_log_fields() -> dict[str, object]:
    """当前线程的日志字段快照（供诊断包与测试读取；无上下文时为空 dict）。"""
    return dict(getattr(_LOG_FIELDS, "fields", {}))


def log_prefix() -> str:
    """当前日志字段的文本前缀；无字段时返回空串（保持旧行为逐字不变）。

    值里含空格/竖线时套双引号 —— 否则 `macro=MF Append Data` 会让人误以为
    后半个词是另一个字段（结构化字段的第一要求是**无歧义可切分**）。
    """
    fields = getattr(_LOG_FIELDS, "fields", None)
    if not fields:
        return ""
    parts = []
    for k, v in fields.items():
        text = sanitize_path(str(v))
        if any(ch in text for ch in (' ', '"', "|")):
            text = '"%s"' % text.replace('"', '\\"')
        parts.append("%s=%s" % (k, text))
    return " ".join(parts) + " | "


@contextlib.contextmanager
def log_context(**fields: object):
    """在 with 块内给**所有**日志行加 `k=v` 前缀（可嵌套；内层覆盖同名，退出即还原）。

    嵌套还原用「保存-覆盖-恢复」而不是「删掉同名键」：外层字段在内层退出后必须原样回来，
    否则 `task=` 会在第一个内层 stage 结束时丢失，后面的日志就脱了上下文。
    """
    prev = dict(getattr(_LOG_FIELDS, "fields", {}))
    merged = dict(prev)
    merged.update({k: v for k, v in fields.items() if v is not None})
    _LOG_FIELDS.fields = merged
    try:
        yield merged
    finally:
        _LOG_FIELDS.fields = prev


# ── 崩溃转储（2026-10-17 P0-1）────────────────────────────────────────────────
# 为什么必需：窗口化 exe（console=False）没有控制台，``sys.stderr`` 可能是 None ——
# 解释器级的致命错误（段错误 / 栈溢出 / 内存耗尽）此时**一行留痕都没有**，
# 现场只能看到"程序没了"。faulthandler 捕获的正是 Python 无法 try/except 的那类信号。
_CRASH_FH = None

#: 崩溃转储保留份数上限（OPS-11：logs/crash-<pid>.log 每次崩溃一份，防无限增长）
CRASH_DUMP_KEEP = 20


def _prune_crash_dumps(keep: int = CRASH_DUMP_KEEP) -> None:
    """只保留最近 `keep` 份 crash-*.log（按 mtime 倒序；失败交给外层 try 兜底）。"""
    d = os.path.join(_LOG_BASE, "logs")
    files = [os.path.join(d, n) for n in os.listdir(d)
             if n.startswith("crash-") and n.endswith(".log")]
    files.sort(key=os.path.getmtime, reverse=True)
    for old in files[keep:]:
        os.remove(old)


def enable_crash_dump(note: str = "") -> str | None:
    """开启 faulthandler，致命信号栈落到 ``logs/crash-<pid>.log``；返回路径（失败返回 None）。

    **必须保留文件句柄引用**：``faulthandler.enable(file=fh)`` 只持有底层 fileno，
    ``fh`` 一旦被 GC 关闭，崩溃时就写不进去了 —— 表现是"配了转储却永远没有文件"。
    故本模块用 ``_CRASH_FH`` 持有它到进程结束。

    失败不抛：诊断是旁路，任何异常都不该挡住程序启动。
    """
    global _CRASH_FH
    try:
        d = os.path.join(_LOG_BASE, "logs")
        os.makedirs(d, exist_ok=True)
        _prune_crash_dumps()
        p = os.path.join(d, "crash-%d.log" % os.getpid())
        fh = open(p, "a", encoding="utf-8", buffering=1)
        if note:
            fh.write("# %s（%s）\n" % (sanitize_path(note),
                                     datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        faulthandler.enable(file=fh, all_threads=True)
        _CRASH_FH = fh
        return p
    except Exception:
        return None


@contextlib.contextmanager
def log_stage(stage: str, **extra: object):
    """阶段计时：块内日志带 ``stage=``，退出时追加一条「⟨stage⟩ 耗时 N ms ok=0|1」。

    **异常退出也写耗时**：失败的阶段更需要知道跑了多久 —— 「卡了 8 分钟才失败」与
    「秒失败」是完全不同的故障，前者指向 WPS/磁盘，后者指向参数校验。
    """
    t0 = time.monotonic()
    ok = True
    with log_context(stage=stage, **extra):
        try:
            yield
        except BaseException:
            ok = False
            raise
        finally:
            elapsed = int((time.monotonic() - t0) * 1000)
            stamp = datetime.datetime.now().strftime("%H:%M:%S")
            _disk_log("[%s] %s⟨%s⟩ 耗时 %d ms ok=%d\n"
                      % (stamp, log_prefix(), stage, elapsed, 1 if ok else 0))

