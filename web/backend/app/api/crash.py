"""崩溃回路域（W2-5 · 路线图 §4 R-2）：启动扫描 + 诊断包的崩溃转储收集。

【2026-10-30 · §146 W2-5④】**按职责从 ``api/maintenance.py`` 搬出**（判定、文案、
顺序逐字未改）。为什么单独成模块：maintenance.py 是「破坏性操作清单」（清空 / 恢复 /
清理，多数不可逆且须 ``confirm``），而崩溃回路是**只读**的问题发现链路 —— 两者风险
等级与调用频率都不同，混在一个文件里 review 时无法一眼区分。W2-5 给 maintenance.py
加了启动扫描后它从 370 涨到 525 行、撞穿超大模块行数预算；按预算闸「先做结构拆分」的
要求，把崩溃回路整块下沉到本文件（单一事实源），maintenance.py 回落到预算内。

本域钉死一条**单一判据**：「什么算一份崩溃转储」与「它是不是真崩过」。
启动扫描（``scan_crash_reports``）与诊断包收集（``collect_crash_dumps``）必须认同一批
文件、用同一个内容谓词 —— 两处各写一套判断，改一处必漏（本仓在「同一语义两处实现」上
栽过多次）。

⚠ 纯搬移：路由路径 ``/maintenance/crash-reports``、响应字段、错误文案全部不动 ⇒
前端与契约测试零改动（契约测试的 import 别名随符号归属改指本模块）。
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Any

from .blueprint import bp
from .common import _ok

# 「什么算一份崩溃转储」的**单一判据**：`enable_crash_dump` 用 faulthandler 落到
# `<日志目录>/crash-<pid>.log`。诊断包导出与启动扫描必须认同一批文件 ——
# 两处各写一套前后缀判断，改一处必漏（本仓在「同一语义两处实现」上栽过多次）。
_CRASH_DUMP_RE = re.compile(r"^crash-[^\\/]+\.log$")

#: 启动提示最多列多少份（再多也只是同一台机器反复崩；界面只显示最新几份）。
CRASH_REPORT_LIMIT = 10

# 【2026-10-30 W2-5 修正 · 误报根因】文件名匹配**不足以**判定「崩过」：
# `enable_crash_dump` 每次**正常启动**都 `open(p, "a")` 建文件并写一行
# `# <note>（<时间>）` 备注 —— 文件**非空**却**没有崩溃**。faulthandler 只在致命
# 信号时才写栈。实测本仓 logs/ 下 345 份 crash-*.log **全部非空**（49~147 字节），
# 却 **0 份**含真实栈 ⇒ 按尺寸过滤（sizeBytes>0）完全无效，启动横幅会**每次必报**
# 「上次异常退出」（假红，且会污染视觉基线）。唯一可靠判据是**内容**：
#   · 占位文件：每一行都是 `#` 备注或空行；
#   · 真崩溃：faulthandler 的栈（`Current thread` / `Fatal Python error` /
#     `Windows fatal exception` / `  File ...`）**不以 `#` 开头**。
# 故「存在非空、非 `#` 注释的行」⇔ 真的崩过。scan 与 diagnose 共用下面这一谓词。
_CRASH_COMMENT_PREFIX = "#"
#: 单份转储分类时最多读多少字节（防一份巨型 all_threads 栈把启动拖住）。备注行在
#: 文件头部、栈紧随其后，64KiB 足以越过任何正常数量的备注读到栈起始；占位文件本身
#: 只有几十字节，读它毫无压力。 diagnose 需要完整字节打包，故另走 `_bytes_have_crash`。
_CRASH_PROBE_BYTES = 64 * 1024


def _bytes_have_crash(raw: bytes) -> bool:
    """转储字节里是否含**真实崩溃栈**（而非仅 ``# 启动备注`` 占位）。

    判据见上方常量注释：存在**非空、非 ``#`` 注释**的行即为真崩溃。解码用
    ``errors="replace"`` —— 崩溃栈可能含被截断的多字节字符，不能因解码失败就漏判。
    """
    text = raw.decode("utf-8", errors="replace")
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith(_CRASH_COMMENT_PREFIX):
            return True
    return False


def _dump_has_crash(path: str) -> bool:
    """读**有界前缀**判断一份转储是否真崩过；读失败（OSError）按「无法判定」返回 False。

    读失败返回 False 而非抛出：一份被占用/被删的坏文件不该挡住整个扫描；调用方据此
    跳过该份（与 stat 失败同口径）。真正的目录级失败仍由 ``scan_crash_reports`` 透出
    ``scanError``，「没有」与「看不见」的可区分性不受影响。
    """
    try:
        with open(path, "rb") as fh:
            raw = fh.read(_CRASH_PROBE_BYTES)
    except OSError:
        return False
    return _bytes_have_crash(raw)


def scan_crash_reports(log_dir: str,
                       limit: int = CRASH_REPORT_LIMIT) -> tuple[list[dict[str, Any]], str | None]:
    """扫描崩溃转储目录，返回 ``(items, scan_error)`` —— **只列真实崩溃**。

    先 ``stat`` 收集候选并按 mtime 倒序，再**从最新往旧**逐份读有界前缀判内容
    （``_dump_has_crash``）：只收含真实栈的转储，收满 ``limit`` 份即停。这样既不会
    把「正常启动留下的 ``#`` 备注占位文件」误报成崩溃（W2-5 修正的核心），也不必读
    全部历史 —— 常见情形下最新几份就是真崩溃，读内容次数被 ``limit`` 界住。
    列表只回 name/sizeBytes/modifiedAt，**不回内容**（内容随诊断包由用户显式导出）。

    * 目录不存在 ⇒ ``([], None)`` —— 这是**正常态**（从未崩过），不是错误；
    * 扫描本身失败（权限 / IO）⇒ ``([], "Type -> msg")``，**不吞成空列表**：
      「没有崩溃」与「看不见崩溃」必须可区分（否则成了静默假绿）。
    * 排序按 mtime 倒序（同级按名字），最多 ``limit`` 份。
    """
    if not log_dir or not os.path.isdir(log_dir):
        return [], None
    try:
        cap = max(0, int(limit))
    except (TypeError, ValueError):
        cap = CRASH_REPORT_LIMIT
    # (mtime, name, size) —— 先 stat 全部候选（便宜），排序后再决定读哪些的内容。
    candidates: list[tuple[float, str, int]] = []
    try:
        with os.scandir(log_dir) as it:
            for entry in it:
                if not _CRASH_DUMP_RE.match(entry.name):
                    continue
                try:
                    if not entry.is_file():
                        continue
                    st = entry.stat()
                except OSError:
                    # 单份文件在扫描窗口里被删/被占：跳过这一份，不影响其余
                    continue
                candidates.append((st.st_mtime, entry.name, int(st.st_size)))
    except OSError as exc:
        return [], "%s -> %s" % (type(exc).__name__, exc)
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    items: list[dict[str, Any]] = []
    for mtime, name, size in candidates:
        if len(items) >= cap:
            break
        if not _dump_has_crash(os.path.join(log_dir, name)):
            continue        # 占位文件（仅 # 备注）/ 读失败 ⇒ 不算崩溃
        items.append({
            "name": name,
            "sizeBytes": size,
            "modifiedAt": datetime.fromtimestamp(mtime).isoformat(timespec="seconds"),
        })
    return items, None


def collect_crash_dumps(log_dir: str,
                        limit: int = 3) -> tuple[list[tuple[str, bytes]], str | None]:
    """按 mtime 取**最新的真崩溃**转储（完整字节）≤ ``limit`` 份，供诊断包打包。

    与 ``scan_crash_reports`` 共用同一谓词（``_dump_has_crash``）：跳过正常启动留下的
    「# 备注」占位文件。原实现按**文件名**排序取前 3 —— 目录里堆了几百份占位时，前 3
    几乎必然是占位，**真崩溃反被挤出包外**（排障拿到的全是「# WebView 外壳启动」），
    故改为按 mtime 取最新的真崩溃（W2-5 修正的核心）。

    返回 ``(files, error)``：中途失败时 ``files`` 保留已收集到的部分、``error`` 给出
    原因（调用方记进 manifest 的 ``crashScanError``），**不吞成「没有崩溃」**。目录不
    存在 ⇒ ``([], None)``（正常态）。``limit`` 默认 3：避免诊断包过大。
    """
    crash_files: list[tuple[str, bytes]] = []
    try:
        if not log_dir or not os.path.isdir(log_dir):
            return [], None
        cand: list[tuple[float, str]] = []
        for name in os.listdir(log_dir):
            if not _CRASH_DUMP_RE.match(name):
                continue
            p = os.path.join(log_dir, name)
            try:
                if os.path.isfile(p):
                    cand.append((os.path.getmtime(p), name))
            except OSError:
                continue
        cand.sort(reverse=True)
        for _mtime, name in cand:
            if len(crash_files) >= limit:      # 最多 limit 份，避免包过大
                break
            p = os.path.join(log_dir, name)
            if not _dump_has_crash(p):
                continue                       # 占位（仅 # 备注）/ 读失败 ⇒ 不打包
            with open(p, "rb") as fh:
                crash_files.append((name, fh.read()))
    except Exception as exc:                   # noqa: BLE001 —— 收集失败也要如实回报
        return crash_files, "%s -> %s" % (type(exc).__name__, exc)
    return crash_files, None


@bp.get("/maintenance/crash-reports")
def maintenance_crash_reports():
    """**启动扫描**：有没有上次异常退出留下的崩溃转储（W2-5）。

    为什么由前端在 boot 时调一次、而不是在 ``create_app`` 里缓存快照：缓存会让
    「注入一份 crash 文件后刷新界面」看不见 —— 必须重启服务才会重新扫描，而崩溃
    也可能发生在**服务重启之后、界面重载之前**。按需现扫（目录里只有几个文件、
    stat 后只对最新几份读有界前缀）既符合「启动时提示」的用户视角，也不会因为长驻
    进程持有陈旧快照而漏报。

    响应：``{items: [{name, sizeBytes, modifiedAt}], scanError?}``。
    ``scanError`` 在场表示**没能扫成功**（界面据此不提示，但排障时能看到原因）。
    """
    # ADR-3-lazy: lazy-后端可无WPS启动 —— 取日志路径只在真正扫描时才需要 monitor_tool
    from monitor_tool.utils.log import run_log_path

    try:
        log_dir = os.path.dirname(run_log_path())
    except Exception as exc:              # noqa: BLE001 —— 取路径失败也要如实回报
        return _ok({"items": [], "scanError": "%s -> %s" % (type(exc).__name__, exc)})
    items, scan_error = scan_crash_reports(log_dir)
    payload: dict[str, Any] = {"items": items}
    if scan_error:
        payload["scanError"] = scan_error
    return _ok(payload)