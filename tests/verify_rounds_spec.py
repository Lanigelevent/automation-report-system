# -*- coding: utf-8 -*-
r"""「指定期数 + 指定日期间隔」连续多期生成的**判据套件**（真机 WPS COM）。

为什么需要这个套件
------------------
`verify_rounds_e2e.py` 已证明「K 轮 ⇒ 日期列 +K、K 份 PDF、名称互异」，
但它**没有**验证设计里的两件事：

  ① **日期间隔**：只说"严格递增且接续"，3 天间隔配成 1 天、或第 2 轮起退化成
     1 天，它照样全绿 —— 因为它只看首尾相对顺序；
  ② **期数的两条实现路径是否同口径**：`rounds=K`（逐轮，exe 驱动宏 K 次）与
     `GEN_PERIODS=N`（单趟，模板宏一次批量追加）是**两个不同语义**的旋钮，
     此前无任何用例同时覆盖二者并比较其日期落点。

本套件把「指定期数 / 指定间隔」逐条变成可判红的断言，并**自带判别力自检**：
`--selftest` 把每组判据喂一个已知坏输入，必须每条都报红（禁止恒真断言）。

真机案例
--------
  A 逐轮主案（默认 N=3、间隔=3、seed=12345）：期数 / **逐对间隔** / 接续 /
    每表增量 / PDF 份数与命名 / 页数 / 保存与结果字段。
  B 同参数再跑一遍（另一目录）：与 A **逐格相同**（种子确定性 ⇒ 多期结果可比）。
  C 单趟案（rounds=1 + GEN_PERIODS=3 + 间隔=3）：验证单趟路径的期数/间隔口径，
    并记录它与 A 的**日期落点差异**（单趟以"今天"为末期向前递推，不是 max+间隔）。
  D 幂等案（GEN_DATE_LIST 只含已存在的 3 个日期）：必须零追加、`stop_reason`
    为 `date_exhausted`，不重复追加同日、不再产出 PDF。
  E 失败可见案（开关全关变体）：`stop_reason=all_switches_off`、`zero_append=True`、
    `outcome=zero`、0 份 PDF —— 不得报纯成功。
  F 钳制（纯 CPU）：`coerce_rounds` + `_clamp_gen_ints`（D1 修法的运行入口）逐条判红。
  G 间隔驱动性对照（rounds=2、间隔=1）：证明间隔来自配置而非硬编码 +3。
  H 降级可见性（rounds=3 但未勾 PDF）：降级到单趟必须有可见提示。
  I **期数乘积案**（rounds=2 × GEN_PERIODS=2，D2 修法）：日志必须打印"二者乘积"，
    且**实际追加 4 期**（证明提示说的是真话），2 份 PDF 的日期须严格递增且末份 == 末个追加日。
  J **超界间隔案**（rounds=2、间隔=99999，D1 修法）：必须被钳到 3660 且**响亮提示**，
    两轮日期**不得塌成同一天**、PDF 仍是 2 份。
  N **反向对照案**（核心）：故意让日报表外链指不到汇总表副本 ⇒ 判据必须**红了**，
    并明确报"夹具未对齐 / 内容级判据不成立"，绝不允许再 PASS。

【第二轮 · 2026-10-18】内容级判据 + 夹具修正（本文件最重要的部分）
------------------------------------------------------------------
第一版有一个**致命的判据盲区**：只验「3 份 PDF 文件名互异 / 页数一致」，**从不读 PDF 内容**；
夹具又把汇总表复制到临时目录、日报表外链却仍指向原路径 ⇒ 链接解析不到 ⇒ 三份 PDF 内容
全部停在运行前（都是「第355期 / 2026-08-08」），而脚本判了 PASS。

第二轮修法（两条都必须有，缺一条就会重现假绿）：

  ① **夹具**：`prepare()` 把模板对复制到同一临时目录，副本用**唯一文件名**
     （【2026-10-23 · F4 预防层】真机红线"同名文件不能同时打开"⇒ 本套件十来个
     案例各复制一份"汇总表.xlsm"⇒ 案例之间必然同名 ⇒ 撞名 ⇒ COM 永久阻塞）；
     再用 `align_daily_links()` **显式**校验并打印 `链接已对齐 N 条`。判据
     `judge_links_aligned` 把"没对齐"判成**判据不成立**（红），不再是静默 PASS。
     · **外链必须主动重定向**（2026-10-20 实测修正）：外链 `Target` 的形态**因
       来源而异** —— 用户的日报表是**相对**路径（同名同目录即可对齐），而仓库兜底
       日报表是**盘根绝对**路径（`\Users\ZCX\Desktop\...`，该目录在本机**已不存在**）
       ⇒ "同名同目录"对它**完全无效** ⇒ 内容级判据会**假红**（三份 PDF 都停在
       运行前的缓存值）。所以 `align_daily_links()` 先用 `repoint_daily_links()`
       改写 rels（纯 zip、零 COM），把外链指向**规范名**（同目录相对名）⇒ 解析到副本。
     · 反向用例 N：故意用异名副本跑 ⇒ 必须**同时**出现「内容判据红」+「运行日志有
       后果告警」+「对齐判据报夹具未对齐」。这条用例是本轮的核心证据。
       ⚠ 外链目标是**规范名**（创建时冻结）⇒ 改名后链接**仍断** ⇒ 反向用例不被中和。
  ② **判据**：`judge_pdf_content` 逐份抽首页文本，断言
     · 第 k 份的「监测日期」== 第 k 轮实际追加日期（逐份，不是只看首尾）；
     · 期号**随轮次严格递增**（**不**断言 == 轮次或 == 追加数：期号是模板公式，见口径纠正）；
     · 三份首页文本**互不相同**（抓"停在同一份"这类内容不随轮次前进的缺陷）；
     · 期号/监测日期必须可解析（解析不出即红，禁止"解析失败当通过"）。
     文本抽取用 `web/backend/.venv/Scripts/python.exe` 里的 PyMuPDF（**本仓红线：不得往
     主解释器装包**，会污染 PyInstaller 产物）。

跑法（**串行**，勿并发；WPS 单实例）
    py -3 tests/verify_rounds_spec.py --selftest      # 0.5s，纯 CPU，判据判别力自检
    py -3 tests/verify_rounds_spec.py                # 全量真机（约 4~6 分钟）
    py -3 tests/verify_rounds_spec.py --skip-b --skip-c --skip-e   # 只跑 A+D
    py -3 tests/verify_rounds_spec.py --skip-neg --skip-i --skip-j # 跳过反向/叠加/钳制真机案
    py -3 tests/verify_rounds_spec.py --rounds 2 --interval 7 --seed 12345
    py -3 tests/verify_rounds_spec.py --tpl X.xlsm --daily Y.xlsm  # 指定模板对

退出码：0=ALL PASS，1=FAIL，2=环境不具备/前置不满足


口径说明（写死在这里，改前先读）
--------------------------------
  · 日期列计数**不能**用 `max_column`（双块表：日期区右侧还有分析区，见
    verify_rounds_e2e 的说明）。本套件取"从首个日期列起的**连续**日期段"。
  · 读日期表头一律 `data_only=False`：分析区里 `=NM2` 这类公式在 data_only=True
    下求值也是日期，会被算成日期列，导致增量虚高。
  · 期数与间隔的**权威输入**是两个不同旋钮，不要混：
      - 逐轮期数 = `RunConfig.rounds`（面板「逐轮轮数」），上限 `ROUNDS_MAX=365`；
      - 单趟期数 = 配置表 `GEN_PERIODS`（面板「连续生成期数」），上限 3650；
      - 间隔     = 配置表 `GEN_INTERVAL_DAYS`（两条路径都读它，默认 1 天）。

NOT_IN_SUITES（工程总监 2026-10-18 追加，理由原样保留；Tessa 2026-10-18 只把它从
**模块级字符串赋值**改成**写在 docstring 里** —— 前者放在 `from __future__` 之前会让
本文件 SyntaxError（`from __future__ imports must occur at the beginning of the file`），
整套判据一行都跑不了；`tests/run_all_tests.py` 的孤儿检查只扫前 4096 字符里有没有
`NOT_IN_SUITES` 字样，写在 docstring 里同样有效）：

    暂未登记进门禁：第二轮扩了内容级判据（PDF 首页监测日期 == 该轮追加日期、
    期号单调递增、夹具 ChangeLink 对齐），但 8 项未逐项定性 —— 其中
    「99999 钳到 3660 后两轮落到 2044 年」这类属期望值待商榷，不是产品缺陷。
    定性完成（产品缺陷 / 判据缺陷）后再恢复登记，避免长期假红。

    ↑ Tessa 2026-10-18 复核：这 8 项已逐项定性，见
      docs/archive/engineering-assurance/test-rounds-spec-2026-10-18.md §6
      （J 案的 2036/2046 是**钳制生效后的正确落点**：pre_max+3660、再 +3660，
       已用 Python 算术逐日核对；判据现在断言"间隔 == 钳后值"，不再有歧义）。
      是否恢复登记由主理人决定，本文件不改登记状态。
"""
from __future__ import annotations

# 控制台编码兜底（2026-10-20）：中文 Windows 控制台默认 cp936，
# 打印 "⇒/✓/✗" 这类字符会 UnicodeEncodeError ⇒ 脚本**崩在打印上**
# （而"崩"与"判红"不可分，真机套件会死在一个毫无信息量的位置）。
# 只把"无法编码"降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys
    for _st in (_sys.stdout, _sys.stderr):
        getattr(_st, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SRC = os.path.join(_ROOT, "src")
for _p in (_ROOT, _SRC, _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from _daily_links import (daily_link_targets, link_compatible,  # noqa: E402
                          repoint_daily_links)
from _wps_quiesce import _TIMEOUT, _guarded, quiesce_wps  # noqa: E402

import _e2e_fixture as fx  # noqa: E402

# 日期序列号区间：§129 · N12 收敛到 `core/sampling_wiring.py`（宏 `_mfIsDate` 的单源，
# 本文件只转发）。`sw` 指向**同一个模块对象**，不是第二份口径。
from monitor_tool.core import sampling_wiring as sw  # noqa: E402


# COM 调用的**单步超时**（秒）：WPS 忙 / 有模态弹窗时 COM 调用会**永久阻塞**
# ⇒ 真机套件绝不能把自己挂死（2026-10-20 实测：本套件因此在案例 A 挂了 20 分钟）。
LINK_COM_TIMEOUT = 20

USER_TPL = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                        "一区二段缓冲区附属三号出入口汇总表.xlsm")
USER_DAILY = os.path.join(os.path.expanduser("~"), "Desktop", "缓冲区附属三号出入口",
                          "一区二段缓冲区附属三号出入口监测日报表.xlsm")
FALLBACK_TPL = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
FALLBACK_DAILY = os.path.join(_ROOT, "data", "日报表.xlsm")
SWITCHOFF_TPL = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "开关全关_RECOG.xlsm")
SWITCHOFF_DAILY = os.path.join(_ROOT, "data", "fixtures", "_测试基准", "日报表.xlsm")

# 【2026-10-20】夹具候选（按优先级）：**必须"链接兼容"**才可用（见 main 里的说明）。
#  · 用户的生产对（桌面）—— 最真，但用户可能已移走；
#  · 仓内 UAT 生产对（data/_uat_user/）—— 生产文件的一份仓内副本，链接兼容 ✓；
#  · 仓库兜底对（data/templates/模板.xlsm + data/日报表.xlsm）—— **不链接兼容**
#    （兜底模板没有「垂直位移/水平位移/天气查询」这几张表）⇒ 只能跑不依赖
#    日报表内容级的用例；跑内容级用例时必须**显式 SKIP**，不许假红也不许假绿。
_TEMPLATE_PAIRS = [
    ("用户生产对", USER_TPL, USER_DAILY),
    ("仓内UAT生产对",
     os.path.join(_ROOT, "data", "_uat_user", "汇总表.xlsm"),
     os.path.join(_ROOT, "data", "_uat_user", "日报表.xlsm")),
    ("仓库兜底对", FALLBACK_TPL, FALLBACK_DAILY),
]

MACRO = "一键合并执行"
SCAN_CAP = 600          # 第 1 行扫描列数上限（够覆盖 355 个日期列 + 分析区）


# --------------------------------------------------------------------------- #
# 纯工具（不碰 COM）
# --------------------------------------------------------------------------- #
def log(msg: str) -> None:
    print(msg, flush=True)


def contiguous_date_cols(ws) -> list[tuple[int, datetime.date]]:
    """行 1 里「从首个日期格起的连续日期段」→ [(col, date), ...]（按列序）。

    必须连续：分析区里 `=NM2` 这类派生日期列与日期矩阵之间有空列/文本列隔断，
    只取第一段连续区间即可把它排除（与 verify_irregular 同一口径）。
    """
    raw: list[tuple[int, object]] = []
    for c in range(1, min(ws.max_column, SCAN_CAP) + 1):
        v = ws.cell(row=1, column=c).value
        if isinstance(v, datetime.datetime):
            raw.append((c, v.date()))
        elif isinstance(v, (int, float)) and not isinstance(v, bool) \
                and sw.DATE_SERIAL_MIN < float(v) < sw.DATE_SERIAL_MAX:
            # 序列号形态的日期表头 ✅ §129 · N12：区间用**单源**（宏 `_mfIsDate`
            # 的 20000 < v < 80000），此前抄的是 `chart_rows` 的 60000 ⇒ 两套口径。
            raw.append((c, (datetime.date(1899, 12, 30)
                            + datetime.timedelta(days=int(float(v))))))
    out: list[tuple[int, datetime.date]] = []
    if not raw:
        return out
    out.append(raw[0])                                # type: ignore[arg-type]
    for k in range(1, len(raw)):
        if raw[k][0] == out[-1][0] + 1:
            out.append(raw[k])                        # type: ignore[arg-type]
        else:
            break
    return out


def read_date_headers(path: str) -> dict[str, list[datetime.date]]:
    """{表名: 日期表头列表}（data_only=False，理由见模块 docstring）。"""
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        return {sn: [d for _c, d in contiguous_date_cols(wb[sn])] for sn in wb.sheetnames}
    finally:
        wb.close()


def snapshot(path: str) -> dict[tuple[str, str], object]:
    """全簿非空单元格快照（跳过 `_RunLog`：它记录墙钟时间，必然每次不同）。"""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out: dict[tuple[str, str], object] = {}
    try:
        for sn in wb.sheetnames:
            if sn == "_RunLog":
                continue
            for row in wb[sn].iter_rows():
                for cell in row:
                    if cell.value is not None:
                        out[(sn, cell.coordinate)] = cell.value
    finally:
        wb.close()
    return out


#: 天气缓存表（宏写的天气查询结果缓存）—— 单元格里是 JSON 文本。
_WEATHER_CACHE_SHEET = "_WeatherCache"


def _normalize_cache_cell(sheet: str, value: object) -> object:
    """天气缓存单元格的**语义化**归一（去掉 TTL 字段 ``expire``）。

    为什么（2026-10-23 真机实证）
    --------------------------
    逐轮路径现在会**刷新天气** ⇒ 宏把查询结果写进 ``_WeatherCache``
    ⇒ 其中的 ``expire`` 是**缓存过期时间戳（绝对时间）**
    ⇒ **同参数重跑必然不同** ⇒ 「同种子同参数 ⇒ 逐格相同」在这一格上恒不成立。
    ⇒ 只排除 ``expire``（**其余字段仍逐字比** ⇒ 天气数据真变了照样判红），
      且按 **JSON 语义**比（宏写出的键序不固定 ⇒ 纯文本比会假红）。

    ⚠ 与已有的 ``_RunLog`` 排除**同一性质**：那一格记录墙钟时间，同样必然每次不同。
    """
    if sheet != _WEATHER_CACHE_SHEET or not isinstance(value, str):
        return value
    txt = value.strip()
    if not txt.startswith("{"):
        return value
    try:
        obj = json.loads(txt)
    except Exception:  # noqa: BLE001 - 不是 JSON 就按原文比
        return value
    if not isinstance(obj, dict):
        return value
    obj.pop("expire", None)
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)


def diff_cells(a: dict, b: dict) -> list[tuple[tuple[str, str], object, object]]:
    """逐格比较（数值按 1e-9 容差），返回差异明细。"""
    out = []
    for k in set(a) | set(b):
        va, vb = a.get(k), b.get(k)
        sheet = k[0] if isinstance(k, tuple) else ""
        va = _normalize_cache_cell(sheet, va)
        vb = _normalize_cache_cell(sheet, vb)
        if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
            try:
                if abs(float(va) - float(vb)) <= 1e-9:
                    continue
            except (TypeError, ValueError):
                pass
        elif va == vb:
            continue
        out.append((k, va, vb))
    return out


def pdf_page_count(path: str) -> int | None:
    """零依赖数页：`/Type /Page`（非 `/Pages`）。失败返回 None。"""
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    n = len(re.findall(rb"/Type\s*/Page[^s]", data))
    return n or None


def daily_sheet_count(path: str) -> int | None:
    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, read_only=True)
    except Exception:
        return None
    try:
        return len(wb.sheetnames)
    finally:
        wb.close()


# --------------------------------------------------------------------------- #
# PDF **内容**读取（第二轮新增判据的地基）
#
# 为什么走子进程而不是 import：主解释器（`py -3`）里没有 PyMuPDF，而本仓红线是
# **不得往主环境装包**（会污染 PyInstaller 产物）。PyMuPDF 只存在于
# `web/backend/.venv`，故在这里用子进程调它，只取文本、不落任何文件。
# 环境变量 `ROUNDS_SPEC_PY` 可覆盖解释器路径（别的机器上换 venv 时用）。
# --------------------------------------------------------------------------- #
_PDF_TEXT_CACHE: dict[str, list[str] | None] = {}
_PDF_TEXT_PY: str | None = None
_PDF_TEXT_PY_TRIED = False
#: 探测过且**没有一个**候选解释器装了 PyMuPDF —— 判据要用它把"工具链缺失"与
#   "这份 PDF 真的坏了"分开说（混着说会把人引去查 PDF，而该查的是清单。§170 实测：
#   CI 上三份 PDF 全报"抽取失败"，红因其实是 requirements 里没声明过 pymupdf）。
_PDF_TEXT_TOOLCHAIN_MISSING = False

_PDF_TEXT_SCRIPT = (
    "import json,sys\n"
    "import pymupdf\n"
    "d=pymupdf.open(sys.argv[1])\n"
    "n=min(int(sys.argv[2]), d.page_count)\n"
    "sys.stdout.write(json.dumps([d[i].get_text('text') for i in range(n)], ensure_ascii=False))\n"
)


def _pdf_text_python() -> str | None:
    """找一个**装了 pymupdf** 的解释器（只在首次调用时探测，结果缓存）。"""
    global _PDF_TEXT_PY, _PDF_TEXT_PY_TRIED, _PDF_TEXT_TOOLCHAIN_MISSING
    if _PDF_TEXT_PY_TRIED:
        return _PDF_TEXT_PY
    _PDF_TEXT_PY_TRIED = True
    cands = [os.environ.get("ROUNDS_SPEC_PY") or "",
             os.path.join(_ROOT, "web", "backend", ".venv", "Scripts", "python.exe"),
             sys.executable]
    for exe in cands:
        if not exe or not os.path.exists(exe):
            continue
        try:
            # **必须真跑一次**：`python.exe` 存在 ≠ 里面有 pymupdf（BOM/解释器版本都可能不符）
            cp = subprocess.run([exe, "-c", "import pymupdf"], capture_output=True,
                                text=True, timeout=60, check=False)
        except (OSError, subprocess.SubprocessError):
            continue
        if cp.returncode == 0:
            _PDF_TEXT_PY = exe
            log("  [pdf] 文本抽取解释器：%s" % exe)
            return exe
    _PDF_TEXT_TOOLCHAIN_MISSING = True   # ⇒ 下面的判据会说"工具链缺失"，不再暗示"PDF 损坏"
    log("! [pdf] 找不到装了 PyMuPDF 的解释器 ⇒ 内容级判据**无法成立**"
        "（请检查 web/backend/.venv 或设 ROUNDS_SPEC_PY；禁止往主环境 pip install）")
    return None


def pdf_pages_text(path: str, pages: int = 1) -> list[str] | None:
    """抽 PDF 前 ``pages`` 页文本；失败返回 None（**不允许**把 None 当"通过"）。"""
    if path in _PDF_TEXT_CACHE:
        return _PDF_TEXT_CACHE[path]
    out: list[str] | None = None
    exe = _pdf_text_python()
    if exe:
        try:
            cp = subprocess.run([exe, "-c", _PDF_TEXT_SCRIPT, path, str(max(1, pages))],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=120, check=False,
                                env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            if cp.returncode == 0 and cp.stdout.strip():
                import json
                out = list(json.loads(cp.stdout))
            else:
                log("! [pdf] 抽取失败 %s：%s" % (os.path.basename(path),
                                                 (cp.stderr or "")[-300:]))
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            log("! [pdf] 抽取异常 %s：%r" % (os.path.basename(path), exc))
    _PDF_TEXT_CACHE[path] = out
    return out


_RE_PERIOD = re.compile(r"第\s*(\d{1,7})\s*期")
_RE_DATE_CN = re.compile(r"监测日期\s*[：:]?\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_RE_DATE_ISO = re.compile(r"监测日期\s*[：:]?\s*(\d{4})-(\d{1,2})-(\d{1,2})")
_RE_DATE_LOOSE = re.compile(r"(\d{4})\s*[年-]\s*(\d{1,2})\s*[月-]\s*(\d{1,2})")
_RE_REPORT_NO = re.compile(r"RB\s*(\d{1,7})")


def parse_cover(text: str | None) -> SimpleNamespace:
    """从封面首页文本解析「期号 / 监测日期 / 报告编号」。

    返回 ``SimpleNamespace(period, date, report_no, note)``：
      · ``period``/``date`` 解析不出就是 None（**由判据判红**，不在这里兜底）；
      · ``note`` 记录"没有『监测日期』标签、回退到唯一日期"这类情况，供打印。
    宁可解析失败也不猜：猜出来的日期会让"内容停在旧值"变成假绿。
    """
    txt = text or ""
    period = None
    m = _RE_PERIOD.search(txt)
    if m:
        period = int(m.group(1))
    day = None
    note = ""
    m = _RE_DATE_CN.search(txt) or _RE_DATE_ISO.search(txt)
    if m:
        try:
            day = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            day = None
    else:
        # 回退：只有**唯一**一个日期 token 时才接受（多个日期没标签 ⇒ 交给判据判红）
        toks = _RE_DATE_LOOSE.findall(txt)
        if len(toks) == 1:
            try:
                day = datetime.date(int(toks[0][0]), int(toks[0][1]), int(toks[0][2]))
                note = "首页无「监测日期」标签，回退取唯一日期"
            except ValueError:
                day = None
        elif len(toks) > 1:
            note = "首页有 %d 个日期且无「监测日期」标签，无法判定" % len(toks)
    rep = _RE_REPORT_NO.search(txt)
    return SimpleNamespace(period=period, date=day,
                           report_no=(rep.group(1) if rep else None), note=note)


# --------------------------------------------------------------------------- #
# 【第二轮 · D4】JSA 宏 bin 的**存储态合法性**（真机发现：不合法 = 所有宏都跑不了）
#
# 症状：`app.Run` 对**任意**宏都返回 `发生意外 (-2147352567)`，run_core 报
# 「无法执行宏 MF_AppendNextDateColumn」—— 方向极易被误读成"宏名写错/宏未启用"。
# 根因：`xl/JDEData.bin` 的 `<codetext>` 必须是 **WPS 存储态**（`<`→`&lt;`、`&`→`&amp;`、
# 换行→`&#x0A;`）。若把内存态 JS 直接写进去（裸换行/裸 `<`），整份 bin 就是非法 XML，
# WPS 加载 JSA 工程失败 ⇒ 所有宏一律失败。
# 而 `template_patch.verify_macro()` **只扫文本标记**，对非法 bin 仍报
# `has_bin=True / patched=True`（"宏已就绪"）⇒ 这是"假绿"最隐蔽的一层。
# 本判据只**检测**（不改仓库文件）；`prepare()` 会在**临时副本**上重转义后继续跑。
# --------------------------------------------------------------------------- #
FIXTURE_DEFECTS: list[str] = []


def jsa_bin_problems(path: str) -> list[str]:
    """检查模板的 `xl/JDEData.bin` 是否是 WPS 能加载的存储态。返回问题清单。"""
    import zipfile
    try:
        with zipfile.ZipFile(path) as zf:
            raw = zf.read("xl/JDEData.bin")
    except KeyError:
        return []                       # 没有 JSA 宏的模板不在本判据范围
    except (OSError, zipfile.BadZipFile) as exc:
        return ["读不到 xl/JDEData.bin：%r" % (exc,)]
    probs: list[str] = []
    if not raw.lstrip().startswith(b"<?xml"):
        probs.append("缺 <?xml 声明（WPS 需要 XML 外壳）")
    m = re.search(rb"<codetext>(.*?)</codetext>", raw, re.S)
    if not m:
        probs.append("缺 <codetext> 段")
        return probs
    body = m.group(1)
    bare_lf = body.count(b"\n")
    bare_lt = body.count(b"<")
    unescaped_amp = (body.count(b"&") - body.count(b"&amp;") - body.count(b"&lt;")
                     - body.count(b"&gt;") - body.count(b"&#x0A;"))
    if bare_lf:
        probs.append("codetext 里有 %d 个裸换行（应为 &#x0A;）" % bare_lf)
    if bare_lt:
        probs.append("codetext 里有 %d 个裸 '<'（应为 &lt;）" % bare_lt)
    if unescaped_amp:
        probs.append("codetext 里有 %d 个未转义 '&'（应为 &amp;）" % unescaped_amp)
    if b"</document>" not in raw:
        probs.append("缺 </document> 收尾")
    return probs


def repair_bin_encoding(path: str) -> bool:
    """把非法 bin **重转义**为 WPS 存储态（只用于临时副本）。返回是否改动。"""
    from monitor_tool.core import template_patch as tp
    try:
        js, _raw = tp._read_bin_js(path)
        tp.safe_rewrite_zip(path, {tp.BIN: tp.encode_bin(js)})
    except Exception as exc:              # noqa: BLE001 - 修不了就让后续失败可见
        log("! [bin] 重转义失败（%s）：%r" % (os.path.basename(path), exc))
        return False
    return True


# --------------------------------------------------------------------------- #
# 日报表外链（夹具对齐的地基）：读 rels + **重定向**（都在 tests/_daily_links.py）
#   —— 纯 zip 层，零 COM、毫秒级；本套件只做调用。
# --------------------------------------------------------------------------- #


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _changelink_daily(daily: str, tpl: str, olds: list[str]) -> int:
    """用 COM `ChangeLink` 把 olds 重定向到 tpl，返回**生效条数**（0 = WPS 不认）。

    实测（probe_cover_cells.py，WPS 12.1.0.28488）：`ChangeLink` 对本场景**不生效** ——
    调用后 `LinkSources` 里**多出**一条新来源，旧来源与封面公式的 `[2]` 索引都不变，
    封面仍是旧期号/旧日期。所以夹具的正解不是 ChangeLink，而是**同名同目录副本**
    （相对外链天然解析到副本）。这里仍保留并如实返回生效条数：万一换到"支持重定向"的
    版本或绝对路径场景，它能起作用；不生效时也必须**响亮留痕**，不能假装修好了。
    """
    import win32com.client
    from monitor_tool.core.com_support import ensure_late_binding
    from monitor_tool.core.constants import PROG_IDS
    ensure_late_binding()

    # 🔴【2026-10-20】**整段 COM 必须带超时护栏**（含 DispatchEx 本身）：
    #   ① ChangeLink 在本场景**不生效**（见本函数 docstring）；
    #   ② WPS 一旦弹模态框，**任何** COM 调用都会**永久阻塞** —— 实测本套件
    #      在案例 A 的这一步挂了 **20 分钟毫无进展**（日志最后一个宏阶段 12:19:42）；
    #      而**阻塞点在 DispatchEx / 属性赋值**（不在 Open 里面）⇒ 只给 Open 加
    #      护栏不够 ⇒ 必须整段包起来。
    #   ⇒ 超时即放弃（并如实留痕）：这一步本就是**尽力而为**，
    #      夹具的真解是"同名同目录副本"（相对外链天然解析到副本）。
    def _do_com() -> int:
        app = None
        for prog in PROG_IDS:
            try:
                app = win32com.client.DispatchEx(prog)
                break
            except Exception:                 # noqa: BLE001 - 换下一个 ProgID
                continue
        if app is None:
            log("! [link] 无法启动 WPS，ChangeLink 未执行")
            return 0
        try:
            app.Visible = False
            app.DisplayAlerts = False
            app.AskToUpdateLinks = False
        except Exception:                     # noqa: BLE001 - 个别版本无此属性
            pass
        ok = 0
        try:
            wb = app.Workbooks.Open(daily, UpdateLinks=0, ReadOnly=False)
            try:
                for old in olds:
                    try:
                        wb.ChangeLink(str(old), str(tpl), 1)   # 1 = xlExcelLinks
                        ok += 1
                    except Exception as exc:                  # noqa: BLE001
                        log("! [link] ChangeLink(%r) 失败：%r" % (old, exc))
                try:
                    wb.Save()
                except Exception as exc:                      # noqa: BLE001
                    log("! [link] 保存日报表副本失败：%r" % (exc,))
            finally:
                try:
                    wb.Close(SaveChanges=False)
                except Exception:                              # noqa: BLE001
                    pass
        finally:
            try:
                if int(app.Workbooks.Count) == 0:
                    app.Quit()
            except Exception:                    # noqa: BLE001
                pass
        return ok

    try:
        res = _guarded(_do_com, LINK_COM_TIMEOUT)
    except Exception as exc:                                # noqa: BLE001
        log("! [link] ChangeLink 段异常：%r" % (exc,))
        return 0
    if res is _TIMEOUT:
        log("! [link] ChangeLink 段超时（%ds）—— 放弃（不阻塞后续用例；"
            "夹具真解是同名同目录副本）" % LINK_COM_TIMEOUT)
        return 0
    return int(res or 0)


def align_daily_links(*, daily: str, tpl: str, tag: str,
                      target_name: str | None = None,
                      allow_repoint: bool = True,
                      allow_changelink: bool = True) -> tuple[int, list[str]]:
    """**显式步骤**：确保日报表外链指向本次汇总表副本。

    三级处置（按**确定性**排序，COM 垫底）
    ------------------------------------
    ① **重定向 rels**（`repoint_daily_links`，纯 zip、零 COM）：把日报表副本的
       工作簿外链改写成**规范名**（相对，落在工作簿同目录）⇒ 解析到副本。
       为什么必须先做这一步：实测外链形态因来源而异 —— 用户的日报表是**相对**
       路径（同名同目录即可对齐），而仓库兜底日报表是**盘根绝对**路径
       （``\\Users\\ZCX\\Desktop\\...``）且该目录在本机**已不存在**
       ⇒ "同名同目录"对它**完全无效** ⇒ 内容级判据永远红（假红）。
       ⚠ 重定向目标是**规范名**（``prepare()`` 创建时冻结的那个）而不是副本
       当前名：反向用例 N 故意给副本改名，若目标跟着改名走，外链会被
       **顺手修好** ⇒ "改名 ⇒ 断链"这一事实不复现 ⇒ 反向用例被**中和**
       ⇒ 判据假绿（比假红更难查）。
    ② **ChangeLink**（COM）：实测 WPS 的 ChangeLink 只会**新增**链接、不改封面
       公式引用的索引 ⇒ 基本不生效；且 WPS 忙/弹窗时**永久阻塞**（已加超时护栏）。
       保留它只为"万一某个版本认"，不作为主路径。
    ③ 都不行 ⇒ 如实报"未对齐"（判据随之判红，**不静默假绿**）。

    :param target_name: 外链应指向的**规范名**（默认取副本当前名）
    :returns: ``(已对齐条数, 仍未对齐的解析路径列表)``
    """
    target_name = target_name or os.path.basename(tpl)
    targets = daily_link_targets(daily)
    for raw, p, _missing in targets:
        log("  [link:%s] 外链目标：%s（原始 Target=%s，存在=%s）"
            % (tag, p, raw, os.path.exists(p)))
    aligned = [p for _raw, p, _m in targets if _same_path(p, tpl)]
    bad = [p for _raw, p, _m in targets if not _same_path(p, tpl)]
    if bad and allow_repoint:
        rep = repoint_daily_links(daily, target_name)
        log("  [link:%s] 重定向外链：改写 %d 条（已同名 %d 条，跳过真实存在的其它文件 %d 条）"
            "⇒ 目标名 %s" % (tag, rep["repointed"], rep["already"], len(rep["skipped"]),
                             rep["target"]))
        targets = daily_link_targets(daily)
        aligned = [p for _raw, p, _m in targets if _same_path(p, tpl)]
        bad = [p for _raw, p, _m in targets if not _same_path(p, tpl)]
    if bad and allow_changelink:
        log("  [link:%s] 有 %d 条外链不指向本次副本 ⇒ 尝试 ChangeLink 重定向" % (tag, len(bad)))
        _changelink_daily(daily, tpl, bad)
        targets = daily_link_targets(daily)
        aligned = [p for _raw, p, _m in targets if _same_path(p, tpl)]
        bad = [p for _raw, p, _m in targets if not _same_path(p, tpl)]
    log("  [link:%s] 链接已对齐 %d 条%s"
        % (tag, len(aligned), "" if not bad else "（仍有 %d 条未对齐）" % len(bad)))
    if bad:
        log("  [link:%s] ! 未对齐的外链目标：%s" % (tag, bad))
        log("  [link:%s] ! 外链没指着副本 ⇒ 刷新不会发生（PDF 会停在旧值）"
            "⇒ 内容级判据判红是**正确**行为。" % tag)
    return len(aligned), bad


def et_processes() -> list[str]:
    """当前 et.exe（WPS 表格）PID 列表；取不到返回空。"""
    try:
        cp = subprocess.run(["tasklist", "/FI", "IMAGENAME eq et.exe", "/NH"],
                            capture_output=True, text=True, check=False,
                            encoding="mbcs", errors="replace")
    except (OSError, ValueError):
        return []
    return re.findall(r"et\.exe\s+(\d+)", cp.stdout or "", re.I)


def _as_date(s: object) -> datetime.date | None:
    """'YYYY-MM-DD' / datetime → date；不可解析返回 None。"""
    if isinstance(s, datetime.datetime):
        return s.date()
    if isinstance(s, datetime.date):
        return s
    try:
        return datetime.datetime.strptime(str(s).strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def probe_weather_upstream(pre_max: datetime.date | None, interval: int,
                           n: int) -> bool | None:
    """跑宏**之前**探一次天气上游 ⇒ `True` 通 / `False` 不通 / `None` 没探成（**不判**）。

    §181 · A-11「断言归位」的下半场：天气**内容**的断言已搬进
    `tests/verify_weather_live.py`，本套件只需要知道「本轮的 `warn` 是不是第三方造成的」
    ——所以这里**不放宽任何判据**，只是给 `outcome` 那一格补一条**运行前**的读数。

    口径单源在 `tools/_verify_weather_upstream.py`（它自己走 `netguard` 出口 + 内容级
    `classify`），本函数**不**再写一份"什么算通"；问的日期就是**本次要追加的那一段**
    （宏问哪一天，探针就问哪一天 ⇒ 拿别的日期的健康度替今天辩护是假绿）。
    """
    try:
        import importlib.util
        p = os.path.join(_ROOT, "tools", "_verify_weather_upstream.py")
        spec = importlib.util.spec_from_file_location("_up_for_rounds_spec", p)
        if spec is None or spec.loader is None:
            log("UPSTREAM=None 读不到探针模块：%s（⇒ outcome 的豁免**不生效**，照旧判红）" % p)
            return None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        start = (pre_max or (datetime.date.today() - datetime.timedelta(days=86)))
        end = start + datetime.timedelta(days=max(1, n) * max(1, interval))
        code, lines = mod.probe(start.isoformat(), end.isoformat())
        for ln in lines:
            log("  " + ln.strip())
        log("UPSTREAM=%s（%s → %s｜主判据端点=%s）⇒ 只用于 outcome 的归因，判据本身没放宽"
            % ({0: "OK", 3: "DEGRADED", 2: "UNREACHABLE"}[code], start, end,
               mod.primary_for(start.isoformat())))
        return code == 0
    except Exception as exc:  # noqa: BLE001 - 探不到就当"没探"，让判据照旧判红（fail-closed）
        log("UPSTREAM=None 探针异常 %r（⇒ 不豁免，照旧判红）" % (exc,))
        return None


# --------------------------------------------------------------------------- #
# 判据（纯函数，可被 --selftest 直接喂假数据）
#
# 每条返回一句人话；空列表 = 全过。**判据本身不做任何 IO**，故判别力自检
# （喂已知坏输入必须报红）与真机执行用的是同一份代码。
# --------------------------------------------------------------------------- #
def judge_rounds(*, n: int, interval: int, seq: list[datetime.date | None],
                 pre_max: datetime.date | None,
                 pre_dates: dict[str, list[datetime.date]],
                 post_dates: dict[str, list[datetime.date]],
                 enabled: list[str], pdfs: list[str], daily_sheets: int | None,
                 res, upstream_available: bool | None = None) -> list[str]:
    """逐轮模式（rounds=N）的全套判据。返回违规清单。

    ``upstream_available``（§181 · A-11 断言归位）：本轮**运行前**探到的天气上游读数
    （``True`` 通 / ``False`` 不通 / ``None`` 没探成）。它**只**影响下面 `outcome` 那一格
    的归因，见那里的三条同时成立；其余判据一个字都不看它。
    """
    bad: list[str] = []

    # ---- 期数：结果字段与请求一致 ----
    if getattr(res, "mode", None) != "rounds":
        bad.append("执行模式应为 rounds，实际 %r（说明退回了单趟，N 期没有逐轮执行）"
                   % getattr(res, "mode", None))
    if getattr(res, "rounds_requested", None) != n:
        bad.append("rounds_requested 应为 %d，实际 %r"
                   % (n, getattr(res, "rounds_requested", None)))
    if getattr(res, "rounds_done", None) != n:
        bad.append("rounds_done 应为 %d，实际 %r（期数未跑满）"
                   % (n, getattr(res, "rounds_done", None)))
    if len(seq) != n:
        bad.append("appended_dates 应有 %d 项，实际 %d 项（%s）" % (n, len(seq), seq))

    # ---- 间隔：**逐对**校验（只看首尾会漏掉"第 2 轮起退化"）----
    known = [d for d in seq if d is not None]
    if len(known) != len(seq):
        bad.append("appended_dates 含无法解析的日期：%s" % (seq,))
    if len(known) >= 2:
        gaps = [(known[i + 1] - known[i]).days for i in range(len(known) - 1)]
        wrong = [(i + 1, g) for i, g in enumerate(gaps) if g != interval]
        if wrong:
            bad.append("相邻期间隔应为 %d 天，实际逐对为 %s（第 %s 对不符）"
                       % (interval, gaps, [w[0] for w in wrong]))
    if len(known) < 2 and n >= 2:
        bad.append("N>=2 但只拿到 %d 个日期，无法校验间隔" % len(known))

    # ---- 接续：首期必须紧接「运行前最大日期 + interval」----
    if pre_max is not None and known:
        want = pre_max + datetime.timedelta(days=interval)
        if known[0] != want:
            bad.append("首期日期应为运行前最大日期 %s + %d 天 = %s，实际 %s"
                       % (pre_max, interval, want, known[0]))

    # ---- 每张启用表的日期列增量与表头内容 ----
    for nm in enabled:
        d0, d1 = pre_dates.get(nm, []), post_dates.get(nm, [])
        if len(d1) - len(d0) != n:
            bad.append("表「%s」日期列增量应为 +%d，实际 %+d（%d -> %d）"
                       % (nm, n, len(d1) - len(d0), len(d0), len(d1)))
            continue
        tail = d1[-n:] if n else []
        if tail != known:
            bad.append("表「%s」末 %d 个日期表头应等于 appended_dates %s，实际 %s"
                       % (nm, n, known, tail))
        if d0 and d1 and d1[len(d0) - 1] != d0[-1]:
            bad.append("表「%s」历史日期区被改动（第 %d 个日期由 %s 变为 %s）"
                       % (nm, len(d0), d0[-1], d1[len(d0) - 1]))

    # ---- 导出：份数 / 命名含日期 / 合法性 / 页数 ----
    if len(pdfs) != n:
        bad.append("PDF 份数应为 %d，实际 %d（%s）"
                   % (n, len(pdfs), [os.path.basename(p) for p in pdfs]))
    names = [os.path.basename(p) for p in pdfs]
    for d in known:
        if not any(str(d) in nm for nm in names):
            bad.append("没有任何 PDF 文件名含本轮日期 %s（实际 %s）" % (d, names))
    for p in pdfs:
        try:
            with open(p, "rb") as fh:
                head = fh.read(8)
            size = os.path.getsize(p)
        except OSError as exc:
            bad.append("PDF 不可读：%s（%r）" % (p, exc))
            continue
        if not head.startswith(b"%PDF-") or size <= 5:
            bad.append("PDF 不是合法文件：%s（head=%r size=%d）"
                       % (os.path.basename(p), head[:5], size))
        if daily_sheets:
            pg = pdf_page_count(p)
            if pg != daily_sheets:
                bad.append("PDF 页数应为日报表工作表数 %d，实际 %r（%s）"
                           % (daily_sheets, pg, os.path.basename(p)))

    # ---- 结果字段的自洽性（失败可见）----
    if getattr(res, "stop_reason", None) is not None:
        bad.append("按请求跑满时 stop_reason 应为 None，实际 %r"
                   % getattr(res, "stop_reason", None))
    if getattr(res, "zero_append", False):
        bad.append("已追加 %d 期但 zero_append=True（状态与事实不符）" % len(known))
    if not getattr(res, "saved_ok", False):
        bad.append("saved_ok=False：数据未落盘")
    _oc = getattr(res, "outcome", None)
    if _oc != "ok":
        # 【§181 · A-11 断言归位】本套件判的是「期数与间隔」，而 `outcome=warn` 里
        # **只有**「天气没取到」那一条是第三方给的（宏对早于 7 天的日期必走 archive，
        # `.2034` 那晚就是被 archive 的 `503 overloaded` 拖成一格红 + 1800s 超时）。
        # ⇒ **三条同时**成立才把这一格交还给 `tests/verify_weather_live.py` 去判：
        #   ① 运行前上游预检报告「不通」（`upstream_available is False`，不是"没探"）；
        #   ② 结论恰好是 `warn`（`error`/`zero`/别的都不是天气能造成的）；
        #   ③ **宏自己**在 `weather_note` 里把降级归因到天气（拿不到该字段或没提天气 ⇒ 不豁免）。
        # 少任何一条照旧判红 ⇒ 这不是放宽判据，是**把不属于本套件的失败换到有合法出口的套件**。
        _wnote = str(getattr(res, "weather_note", "") or "")
        if not (_oc == "warn" and upstream_available is False and "天气" in _wnote):
            bad.append("outcome 应为 ok，实际 %r（%s）"
                       % (_oc, "；".join(res.summary_lines())))
    if getattr(res, "pdf_exported", None) != n:
        bad.append("pdf_exported 应为 %d，实际 %r" % (n, getattr(res, "pdf_exported", None)))
    if len(getattr(res, "pdf_files", []) or []) != n:
        bad.append("pdf_files 应登记 %d 份，实际 %d"
                   % (n, len(getattr(res, "pdf_files", []) or [])))
    return bad


def judge_single(*, periods: int, interval: int,
                 pre_dates: dict[str, list[datetime.date]],
                 post_dates: dict[str, list[datetime.date]],
                 enabled: list[str], pdfs: list[str], daily_sheets: int | None,
                 res) -> list[str]:
    """单趟模式（rounds=1 + GEN_PERIODS=N）的期数/间隔判据。"""
    bad: list[str] = []
    if getattr(res, "mode", None) != "single":
        bad.append("单趟案期望 mode=single，实际 %r" % getattr(res, "mode", None))
    if not getattr(res, "saved_ok", False):
        bad.append("saved_ok=False：数据未落盘")
    if getattr(res, "stop_reason", None) not in (None, "date_exhausted"):
        bad.append("单趟案不应有失败 stop_reason，实际 %r"
                   % getattr(res, "stop_reason", None))

    for nm in enabled:
        d0, d1 = pre_dates.get(nm, []), post_dates.get(nm, [])
        delta = len(d1) - len(d0)
        if delta != periods:
            bad.append("单趟表「%s」日期列增量应为 +%d，实际 %+d（%d -> %d）"
                       % (nm, periods, delta, len(d0), len(d1)))
            continue
        new = d1[-periods:]
        if periods >= 2:
            gaps = [(new[i + 1] - new[i]).days for i in range(len(new) - 1)]
            if any(g != interval for g in gaps):
                bad.append("单趟表「%s」新增日期 %s 的逐对间隔应为 %d，实际 %s"
                           % (nm, new, interval, gaps))
    if len(pdfs) != 1:
        bad.append("单趟模式应产出 1 份 PDF，实际 %d 份" % len(pdfs))
    for p in pdfs:
        if daily_sheets and pdf_page_count(p) != daily_sheets:
            bad.append("单趟 PDF 页数应为 %d，实际 %r"
                       % (daily_sheets, pdf_page_count(p)))
    return bad


def judge_idempotent(*, pre_dates: dict[str, list[datetime.date]],
                     post_dates: dict[str, list[datetime.date]],
                     enabled: list[str], pdfs: list[str], res) -> list[str]:
    """日期清单已全部存在的重跑：必须零追加 + 明确原因，不得重复追加同日。"""
    bad: list[str] = []
    if not getattr(res, "zero_append", False):
        bad.append("重跑已知日期应 zero_append=True，实际 False")
    if getattr(res, "stop_reason", None) != "date_exhausted":
        bad.append("重跑已知日期 stop_reason 应为 date_exhausted，实际 %r"
                   % getattr(res, "stop_reason", None))
    if getattr(res, "rounds_done", 0) != 0:
        bad.append("重跑已知日期 rounds_done 应为 0，实际 %r"
                   % getattr(res, "rounds_done", None))
    if getattr(res, "outcome", None) == "ok":
        bad.append("零追加却报 outcome=ok（失败/无产出不得报纯成功）")
    if getattr(res, "pdf_exported", 0) != 0 or pdfs:
        bad.append("零追加却导出了 PDF：pdf_exported=%r，磁盘 %d 份"
                   % (getattr(res, "pdf_exported", None), len(pdfs)))
    for nm in enabled:
        d0, d1 = pre_dates.get(nm, []), post_dates.get(nm, [])
        if len(d1) != len(d0):
            bad.append("表「%s」重跑后日期列数变化 %d -> %d（重复追加了同日）"
                       % (nm, len(d0), len(d1)))
        elif d1 and len(set(d1)) != len(d1):
            bad.append("表「%s」出现重复日期表头" % nm)
    return bad


def judge_all_off(*, pre_dates: dict[str, list[datetime.date]],
                  post_dates: dict[str, list[datetime.date]],
                  pdfs: list[str], res) -> list[str]:
    """开关全关变体：宏跳过所有表 ⇒ 零追加，且状态必须如实反映。"""
    bad: list[str] = []
    if getattr(res, "stop_reason", None) != "all_switches_off":
        bad.append("开关全关时 stop_reason 应为 all_switches_off，实际 %r"
                   % getattr(res, "stop_reason", None))
    if not getattr(res, "zero_append", False):
        bad.append("开关全关时 zero_append 应为 True，实际 False")
    if getattr(res, "outcome", None) != "zero":
        bad.append("开关全关时 outcome 应为 zero，实际 %r" % getattr(res, "outcome", None))
    if getattr(res, "pdf_exported", 0) or pdfs:
        bad.append("开关全关却导出 PDF：%d 份" % len(pdfs))
    # 零追加时 rounds_done 必须为 0（第 1 轮就停）
    if getattr(res, "rounds_done", 0) != 0:
        bad.append("零追加但 rounds_done=%r（应为 0）" % getattr(res, "rounds_done", None))
    for nm, d0 in pre_dates.items():
        if len(post_dates.get(nm, [])) != len(d0):
            bad.append("表「%s」在开关全关下仍被追加（%d -> %d）"
                       % (nm, len(d0), len(post_dates.get(nm, []))))
    return bad


# --------------------------------------------------------------------------- #
# 【第二轮】内容级判据：PDF 首页文本 vs 实际追加日期
#
# 第一版的盲区就是"只看文件名不看内容"：夹具外链没对齐时，三份 PDF 的文件名各自
# 带着 08-11/08-14/08-17，内容却全是「第355期 / 2026-08-08」，脚本照样全绿。
# 下面这组判据把"内容必须随轮次前进"变成可判红的事实。
# --------------------------------------------------------------------------- #
def judge_pdf_content(*, texts: list[str | None], expected_dates: list[datetime.date | None],
                      tag: str = "") -> list[str]:
    """逐份断言：封面「监测日期」== 该轮实际追加日期；期号单调递增；文本互不相同。

    ``texts[k]`` 是第 k 份 PDF 的首页文本（None = 抽不出来 ⇒ 判据不成立，必须红）。
    ``expected_dates[k]`` 是第 k 份 PDF **应当**对应的日期（逐轮路径 = appended_dates[k]）。
    """
    bad: list[str] = []
    pre = ("%s " % tag) if tag else ""
    if len(texts) != len(expected_dates):
        bad.append("%sPDF 份数 %d 与期望日期数 %d 不一致，无法逐份比对内容"
                   % (pre, len(texts), len(expected_dates)))
    if not texts:
        return bad

    uncovered = [k for k, t in enumerate(texts) if t is None]
    if uncovered:
        # 抽不出文本时**绝不能**当作通过：这正是"永远绿"的来源
        if _PDF_TEXT_TOOLCHAIN_MISSING:
            bad.append("%s第 %s 份 PDF **没能做**首页文本抽取 ⇒ 测试工具链缺 PyMuPDF"
                       "（venv 与 ROUNDS_SPEC_PY 都没有装了它的解释器；该查的是依赖清单，"
                       "不是 PDF）" % (pre, [k + 1 for k in uncovered]))
        else:
            bad.append("%s第 %s 份 PDF 首页文本抽取失败 ⇒ 内容级判据不成立"
                       "（工具链在场 ⇒ 怀疑 PyMuPDF 版本或 PDF 损坏）"
                       % (pre, [k + 1 for k in uncovered]))

    parsed = [parse_cover(t) for t in texts]
    for k, cv in enumerate(parsed):
        if texts[k] is None:
            continue
        if cv.note:
            bad.append("%s第 %d 份首页文本异常：%s" % (pre, k + 1, cv.note))
        if cv.date is None:
            bad.append("%s第 %d 份首页解析不出「监测日期」" % (pre, k + 1))
        if cv.period is None:
            bad.append("%s第 %d 份首页解析不出「期号」（第 N 期）" % (pre, k + 1))
        if k < len(expected_dates):
            want = expected_dates[k]
            if cv.date is not None and want is not None and cv.date != want:
                bad.append("%s第 %d 份 PDF 封面监测日期 %s ≠ 第 %d 轮实际追加日期 %s"
                           "（内容没随该轮前进：外链未对齐 / 刷新未生效）"
                           % (pre, k + 1, cv.date, k + 1, want))

    # ---- 期号单调递增（**不**断言 == 轮次：期号是模板公式）----
    known = [(k, cv.period) for k, cv in enumerate(parsed) if cv.period is not None]
    for i in range(1, len(known)):
        if known[i][1] <= known[i - 1][1]:
            bad.append("%s期号未随轮次递增：第 %d 份=%d，第 %d 份=%d（期望严格递增）"
                       % (pre, known[i - 1][0] + 1, known[i - 1][1], known[i][0] + 1, known[i][1]))
    if len(known) >= 2:
        spread = known[-1][1] - known[0][1]
        if spread != len(known) - 1:
            # 逐轮路径每轮只追加 1 期 ⇒ 期号应逐份 +1；差得更多说明中间缺份/漏轮
            bad.append("%s期号跨度 %d ≠ 份数差 %d（逐轮每轮追加 1 期，期号应逐份 +1；"
                       "若模板期号非逐期 +1 请调整该判据）" % (pre, spread, len(known) - 1))

    # ---- 内容互不相同（抓"三份停在同一份"）----
    norm = [re.sub(r"\s+", "", t) for t in texts if t is not None]
    dup: list[tuple[int, int]] = []
    for i in range(len(norm)):
        for j in range(i + 1, len(norm)):
            if norm[i] == norm[j]:
                dup.append((i + 1, j + 1))
    if dup:
        bad.append("%s有 PDF 首页文本完全相同（第 %s 份）：内容没有随轮次前进"
                   % (pre, dup))
    return bad


def judge_links_aligned(*, links: list[tuple[str, str, bool]], tpl: str) -> list[str]:
    """夹具对齐判据：日报表的**每一条**工作簿外链都必须指向本次汇总表副本。

    没对齐 ⇒ 内容级判据**不成立**（不是"通过"）。这条存在的意义：上一轮正是
    "夹具错 + 判据不读内容" 双缺，才把产品误判成 P0。
    """
    if not links:
        return ["日报表没有任何指向工作簿的外链（夹具/模板不成立）：内容级判据无法执行"]
    bad = [p for _raw, p, _m in links if not _same_path(p, tpl)]
    if bad:
        return ["夹具未对齐：日报表外链指向 %s，不是本次汇总表副本 %s ⇒ 内容级判据不成立"
                "（复制汇总表时必须保留原文件名并放在日报表同目录）" % (bad, tpl)]
    return []


def judge_multi_period(*, rounds: int, periods: int, seq: list[datetime.date | None],
                       pdfs: list[str], texts: list[str | None], res,
                       captured: str) -> list[str]:
    """案例 I：`rounds>1 且 GEN_PERIODS>1` 时，**日志声明必须等于实测期数**（D2 修法）。

    为什么判据不是"必须等于乘积"：两个旋钮的真实语义由产品决定（要么宏每轮连生
    GEN_PERIODS 期 = 乘积，要么逐轮忽略 GEN_PERIODS = rounds）。测试能守的是一条
    不可协商的红线：**说了几期就得是几期**。声明与实测不符比静默更糟 —— 用户会按
    "4 期"去核对只追加了 2 期的台账，多出来的 2 期永远查不出来。
    """
    bad: list[str] = []
    known = [d for d in seq if d is not None]
    actual = len(known)
    claim: int | None = None
    notice = ""
    for ln in (captured or "").splitlines():
        # 认「叠加/不生效/乘积」三类措辞：产品怎么改文案都行，但**必须**有一句
        # 明确说明"这一轮到底几期"。判据只认数字，不认措辞 —— 免得文案一改就失效。
        if not re.search(r"(叠加|不生效|乘积)", ln):
            continue
        if "期" not in ln:
            continue
        notice = ln.strip()
        m = (re.search(r"产出\s*(\d+)\s*期", notice)
             or re.search(r"本次共\s*(\d+)\s*期", notice)
             or re.search(r"共\s*(\d+)\s*期", notice))
        if m:
            claim = int(m.group(1))
        break
    if not notice:
        bad.append("rounds=%d 且 GEN_PERIODS=%d 时没有任何「期数叠加/不生效」提示"
                   "（静默相乘/静默忽略都会让用户误判期数）" % (rounds, periods))
    elif claim is None:
        bad.append("无法从提示里解析出「一共几期」的数字：%s" % notice)
    elif claim != actual:
        bad.append("日志声称本次共 %d 期，实测只追加了 %d 期（%s）"
                   "—— 声明与事实不符，用户会按 %d 期核对台账"
                   % (claim, actual, known, claim))
    if len(pdfs) != rounds:
        bad.append("逐轮 %d 轮应导出 %d 份 PDF（每轮 1 份），实际 %d 份"
                   % (rounds, rounds, len(pdfs)))
    # 每份 PDF 的日期必须落在追加日期集合内且严格递增，末份 == 末个追加日期
    dates = [parse_cover(t).date for t in texts if t is not None]
    if len(dates) != len(texts) or any(d is None for d in dates):
        bad.append("有多份 PDF 首页解析不出监测日期（%s）" % dates)
    else:
        if any(d not in known for d in dates):
            bad.append("PDF 封面日期 %s 不在本次追加日期 %s 内" % (dates, known))
        if any(dates[i] <= dates[i - 1] for i in range(1, len(dates))):
            bad.append("多期逐轮的 PDF 日期未严格递增：%s（各轮内容可能停在同一天）" % dates)
        if known and dates and dates[-1] != known[-1]:
            bad.append("末份 PDF 日期 %s ≠ 末个追加日期 %s" % (dates[-1], known[-1]))
        if len(set(dates)) != len(dates):
            bad.append("有 PDF 封面日期相同：%s（每轮内容没有各自前进）" % dates)
    return bad


def judge_clamp_real(*, interval_raw: int, interval_clamped: int, seq: list[datetime.date | None],
                     pdfs: list[str], captured: str, res) -> list[str]:
    """案例 J：超界间隔必须被**钳制 + 响亮提示**，且两轮日期不得塌成同一天（D1）。"""
    bad: list[str] = []
    cap = captured or ""
    if "%d 超出合法范围" % interval_raw not in cap:
        bad.append("interval=%d 越界时没有打印钳制提示（应含「%d 超出合法范围」）"
                   % (interval_raw, interval_raw))
    if str(interval_clamped) not in cap:
        bad.append("钳制提示里没有出现钳后值 %d" % interval_clamped)
    known = [d for d in seq if d is not None]
    if len(known) < 2:
        bad.append("两轮只拿到 %d 个日期：%s" % (len(known), seq))
    else:
        if len(set(known)) != len(known):
            bad.append("越界间隔导致两轮日期重复：%s（D1 的原始症状）" % known)
        else:
            gaps = [(known[i + 1] - known[i]).days for i in range(len(known) - 1)]
            if any(g <= 0 for g in gaps):
                bad.append("相邻日期非递增：%s" % known)
            # 间隔必须**正好**是钳后值：否则说明钳制没进到宏里（面板拦了、表里没改）
            if any(g != interval_clamped for g in gaps):
                bad.append("相邻日期间隔应为钳后值 %d 天，实际 %s（日期 %s）"
                           % (interval_clamped, gaps, known))
        if len(pdfs) != 2:
            bad.append("两轮应导出 2 份 PDF，实际 %d 份（%s）"
                       % (len(pdfs), [os.path.basename(p) for p in pdfs]))
    # 【2026-10-24 · §97 · U1 · 显式更新（理由写在这里）】
    # ------------------------------------------------------
    # 案例 J 的日期落在 **2036 / 2046**（`GEN_INTERVAL_DAYS=99999` 被钳到 3660 天
    # ⇒ 起点+3660 天）⇒ 该日期**必然超出宏的历史窗口** ⇒ 天气**必然取不到**。
    # 天气判据改读天气表的**「日志」列**后（§97），这会被**如实**判成失败 ⇒
    # `outcome='warn'`；而旧判据下三格**留着上一期的旧天气** ⇒ 被当成真值 ⇒
    # 误判 `'ok'` ⇒ **静默错数据**（报告上写着上一期的天气）。
    # ⇒ 本案例要断言的从来不是「outcome 必须是 ok」，而是「**钳制本身没让运行失败**」：
    #   · outcome ∈ {ok, warn}；
    #   · 若是 warn，**必须**是天气没取到造成的，且**说清原因**（不许无声降级）。
    _outcome = getattr(res, "outcome", None)
    if _outcome not in ("ok", "warn"):
        bad.append("钳制后运行应完成（outcome ∈ ok/warn），实际 outcome=%r" % (_outcome,))
    elif _outcome == "warn":
        _wnote = str(getattr(res, "weather_note", "") or "")
        if "天气" not in _wnote:
            bad.append("outcome=warn 但天气结论没说明原因（weather_note=%r）"
                       "——降级必须说清为什么" % (_wnote,))
    return bad


# --------------------------------------------------------------------------- #
# 判别力自检：好数据必须全过；每组判据的"定向坏输入"必须被抓到
# --------------------------------------------------------------------------- #
def _fake_res(**kw):
    base = dict(mode="rounds", rounds_requested=3, rounds_done=3, stop_reason=None,
                zero_append=False, saved_ok=True, pdf_exported=3,
                pdf_files=["a", "b", "c"], outcome="ok", pdf_skipped=None)
    base.update(kw)
    o = SimpleNamespace(**base)
    o.summary_lines = lambda: ["（自检假摘要）"]
    return o


def selftest() -> int:
    d = datetime.date(2026, 8, 11)
    days = [d, d + datetime.timedelta(days=3), d + datetime.timedelta(days=6)]
    pre = {"T1": [datetime.date(2026, 8, 8)]}
    post = {"T1": pre["T1"] + days}
    tpl_dir = tempfile.mkdtemp(prefix="_spec_selftest_")
    try:
        # 造 3 份带日期的合法 PDF（页数 8）
        pdfs = []
        for x in days:
            p = os.path.join(tpl_dir, "r_%s.pdf" % x)
            _write_fake_pdf(p, pages=8)
            pdfs.append(p)
        good = dict(n=3, interval=3, seq=days, pre_max=datetime.date(2026, 8, 8),
                    pre_dates=pre, post_dates=post, enabled=["T1"],
                    pdfs=pdfs, daily_sheets=8, res=_fake_res())
        cases: list[tuple[str, dict[str, object]]] = []

        # 0) 正样本必须零违规（防"判据太凶，永远红"）
        cases.append(("正样本(应通过)", dict(good)))
        # 1) 期数少一轮
        cases.append(("期数少一轮", dict(good, seq=days[:2], n=2, post_dates={"T1": pre["T1"] + days[:2]},
                                          res=_fake_res(rounds_requested=2, rounds_done=2, pdf_files=["a", "b"]),
                                          pdfs=pdfs[:2])))
        # 2) 中间那一对的间隔退化（首尾仍正确 ⇒ 只有逐对校验才抓得到）
        cases.append(("中间间隔退化", dict(good, seq=[days[0], days[1] - datetime.timedelta(days=1), days[2]],
                                           post_dates={"T1": pre["T1"] + [days[0],
                                                                         days[1] - datetime.timedelta(days=1),
                                                                         days[2]]})))
        # 3) 首期不接续（跳了一天）
        cases.append(("首期不接续", dict(good, seq=[days[0] - datetime.timedelta(days=1)] + days[1:],
                                         post_dates={"T1": pre["T1"] + [days[0] - datetime.timedelta(days=1)]
                                                     + days[1:]})))
        # 4) 某表少追加一列
        cases.append(("某表少一列", dict(good, enabled=["T1", "T2"],
                                         pre_dates=dict(pre, T2=[]), post_dates=dict(post, T2=days[:2]))))
        # 5) PDF 少一份
        cases.append(("PDF 少一份", dict(good, pdfs=pdfs[:2])))
        # 6) PDF 名不带日期
        bad_pdf = os.path.join(tpl_dir, "无日期名.pdf")
        _write_fake_pdf(bad_pdf, pages=8)
        cases.append(("PDF 名不含日期", dict(good, pdfs=pdfs[:2] + [bad_pdf])))
        # 7) 页数不符（**独立目录**：不能就地改写正样本的 PDF，否则会污染后续用例）
        dir_pg = os.path.join(tpl_dir, "pages")
        os.makedirs(dir_pg, exist_ok=True)
        pdfs_pg = []
        for i, x in enumerate(days):
            p = os.path.join(dir_pg, "r_%s.pdf" % x)
            _write_fake_pdf(p, pages=8 if i < 2 else 3)
            pdfs_pg.append(p)
        cases.append(("PDF 页数不符", dict(good, pdfs=pdfs_pg)))
        # 8) 报成功但 stop_reason 非空
        cases.append(("失败被报成成功", dict(good, res=_fake_res(stop_reason="macro_failed"))))
        # 9) 零追加却报 ok
        cases.append(("零追加报 ok", dict(good, res=_fake_res(zero_append=True, rounds_done=0,
                                                            pdf_exported=0, pdf_files=[],
                                                            seq=days), seq=[])))
        # 10~12)【§181 · A-11】`outcome=warn` 的**归因**三条都要有形状：
        #   少任何一条，豁免就会从"把不属于本套件的失败交还出去"变成"谁都能自称天气"。
        _warn_res = dict(res=_fake_res(outcome="warn",
                                       weather_note="天气查询未取到：日期超出历史窗口"))
        cases.append(("正样本(上游不通的 warn 且宏自己归因到天气)",
                      dict(good, upstream_available=False, **_warn_res)))
        cases.append(("warn 但上游本轮是通的",
                      dict(good, upstream_available=True, **_warn_res)))
        cases.append(("warn 且上游不通、但宏没把原因写成天气",
                      dict(good, upstream_available=False,
                           res=_fake_res(outcome="warn", weather_note="PDF 导出被跳过"))))
        ok = True
        for name, kw in cases:
            got = judge_rounds(**kw)                   # type: ignore[arg-type]
            if name.startswith("正样本"):
                if got:
                    ok = False
                    log("FAIL 自检[%s]：正样本被判红 → %s" % (name, got))
                else:
                    log("PASS 自检[%s]：零违规（判据不误伤）" % name)
            else:
                if not got:
                    ok = False
                    log("FAIL 自检[%s]：坏输入未被抓到（判据无判别力）" % name)
                else:
                    log("PASS 自检[%s]：抓到 %d 条 → %s" % (name, len(got), got[0]))

        # ---- 幂等判据 / 全关判据 各一条 ----
        idem_good = judge_idempotent(pre_dates=post, post_dates=post, enabled=["T1"], pdfs=[],
                                     res=_fake_res(mode="rounds", stop_reason="date_exhausted",
                                                   zero_append=True, rounds_done=0, outcome="zero",
                                                   pdf_exported=0, pdf_files=[]))
        if idem_good:
            ok = False
            log("FAIL 自检[幂等正样本]：%s" % idem_good)
        else:
            log("PASS 自检[幂等正样本]：零违规")
        idem_bad = judge_idempotent(
            pre_dates=post, post_dates={"T1": post["T1"] + [days[-1]]}, enabled=["T1"], pdfs=[],
            res=_fake_res(stop_reason=None, zero_append=False, rounds_done=1, outcome="ok"))
        if not idem_bad:
            ok = False
            log("FAIL 自检[幂等坏样本]：重复追加同日未被抓到")
        else:
            log("PASS 自检[幂等坏样本]：抓到 %d 条 → %s" % (len(idem_bad), idem_bad[0]))

        off_good = judge_all_off(pre_dates=pre, post_dates=pre, pdfs=[],
                                 res=_fake_res(stop_reason="all_switches_off", zero_append=True,
                                               rounds_done=0, outcome="zero", pdf_exported=0,
                                               pdf_files=[]))
        if off_good:
            ok = False
            log("FAIL 自检[全关正样本]：%s" % off_good)
        else:
            log("PASS 自检[全关正样本]：零违规")
        off_bad = judge_all_off(pre_dates=pre, post_dates=post, pdfs=pdfs,
                                res=_fake_res(stop_reason=None, zero_append=False, rounds_done=3))
        if not off_bad:
            ok = False
            log("FAIL 自检[全关坏样本]：全关仍追加/仍导出未被抓到")
        else:
            log("PASS 自检[全关坏样本]：抓到 %d 条 → %s" % (len(off_bad), off_bad[0]))

        single_good = judge_single(periods=3, interval=3, pre_dates=pre, post_dates=post,
                                   enabled=["T1"], pdfs=pdfs[:1], daily_sheets=8,
                                   res=_fake_res(mode="single"))
        if single_good:
            ok = False
            log("FAIL 自检[单趟正样本]：%s" % single_good)
        else:
            log("PASS 自检[单趟正样本]：零违规")
        single_bad = judge_single(periods=3, interval=3, pre_dates=pre,
                                  post_dates={"T1": pre["T1"] + days[:2]}, enabled=["T1"],
                                  pdfs=pdfs[:1], daily_sheets=8, res=_fake_res(mode="single"))
        if not single_bad:
            ok = False
            log("FAIL 自检[单趟坏样本]：期数不足未被抓到")
        else:
            log("PASS 自检[单趟坏样本]：抓到 %d 条 → %s" % (len(single_bad), single_bad[0]))

        # ============ 【第二轮】内容级判据的判别力 ============
        # 夹具：三段**逼真**的封面文本（期号 +1、监测日期 +3 天，与真机实测同形）
        def _cover(period: int, day: datetime.date) -> str:
            return ("江北新区地下空间一期一区二段\n附属3号出入口基坑监测日报表\n"
                    "第%d期\n报告编号：\nAJ2025-RB%d\n工程名称：江北新区地下空间一区二段基坑监测\n"
                    " 监测日期：\n%d年%d月%d日\n基坑状态：\n正常\n"
                    % (period, period, day.year, day.month, day.day))

        texts_good = [_cover(356 + i, x) for i, x in enumerate(days)]
        # 期号必须是 356/357/358（逐份 +1），与「追加日期数」无关
        cases2: list[tuple[str, list[str | None], list[datetime.date | None]]] = [
            ("内容正样本(应通过)", texts_good, list(days)),
            # ① 某一份日期没前进（**本轮要抓的原始缺陷**：内容停在运行前）
            ("第2份内容停在运行前", [texts_good[0], _cover(356, days[1]), texts_good[2]],
             list(days)),
            # ② 三份完全一样（"停在同一份"）
            ("三份内容完全相同", [texts_good[0]] * 3, list(days)),
            # ③ 期号不递增（模板公式没刷新 ⇒ 期号停在 355）
            ("期号停在旧值", [_cover(355, x) for x in days], list(days)),
            # ④ 两份互换（日期各自对不上，逐份比对才抓得到）
            ("两份互换", [texts_good[1], texts_good[0], texts_good[2]], list(days)),
            # ⑤ 抽不出文本（必须判"判据不成立"，绝不能当通过）
            ("文本抽取失败", [texts_good[0], None, texts_good[2]], list(days)),
            # ⑥ 首页解析不出监测日期
            ("缺监测日期", [texts_good[0], "第357期 无日期标签", texts_good[2]], list(days)),
            # ⑦ 期号跨度跳期（356,357,359 ⇒ 末份内容来自更晚的轮次）
            ("期号跳跃", [_cover(356, days[0]), _cover(357, days[1]), _cover(359, days[2])],
             list(days)),
        ]
        for name, txts, exp in cases2:
            got = judge_pdf_content(texts=txts, expected_dates=exp, tag="C")
            if name.startswith("内容正样本"):
                if got:
                    ok = False
                    log("FAIL 自检[%s]：正样本被判红 → %s" % (name, got))
                else:
                    log("PASS 自检[%s]：零违规（判据不误伤）" % name)
            elif not got:
                ok = False
                log("FAIL 自检[%s]：坏输入未被抓到（判据无判别力）" % name)
            else:
                log("PASS 自检[%s]：抓到 %d 条 → %s" % (name, len(got), got[0]))

        # ---- 夹具对齐判据：正/反 各一条 ----
        tpl_path = os.path.join(tpl_dir, "汇总表副本.xlsm")
        link_good = judge_links_aligned(
            links=[("汇总表副本.xlsm", os.path.abspath(tpl_path), False)], tpl=tpl_path)
        if link_good:
            ok = False
            log("FAIL 自检[对齐正样本]：%s" % link_good)
        else:
            log("PASS 自检[对齐正样本]：外链指向本次副本 ⇒ 内容级判据成立")
        link_bad = judge_links_aligned(
            links=[("旧路径/汇总表.xlsm",
                    os.path.join(tpl_dir, "旧路径", "汇总表.xlsm"), False)], tpl=tpl_path)
        if not link_bad:
            ok = False
            log("FAIL 自检[对齐坏样本]：外链指不到副本却判通过（上一轮假绿的根因）")
        else:
            log("PASS 自检[对齐坏样本]：抓到 → %s" % link_bad[0])
        link_mix = judge_links_aligned(
            links=[("ok", os.path.abspath(tpl_path), False),
                   ("bad", os.path.join(tpl_dir, "别的汇总表.xlsm"), False)], tpl=tpl_path)
        if not link_mix:
            ok = False
            log("FAIL 自检[对齐混指]：两条外链里有一条指错却判通过")
        else:
            log("PASS 自检[对齐混指]：抓到 → %s" % link_mix[0])
        link_none = judge_links_aligned(links=[], tpl=tpl_path)
        if not link_none:
            ok = False
            log("FAIL 自检[无外链]：没有外链却被判成立")
        else:
            log("PASS 自检[无外链]：抓到 → %s" % link_none[0])

        # ---- 期数叠加判据（D2）：声明必须等于实测，正/反各一条 ----
        _cap2 = "! 逐轮模式下「连续生成期数」(2) 不生效：逐轮宏每轮只追加 1 期，本次共 2 期。"
        mp_good = judge_multi_period(
            rounds=2, periods=2, seq=days[:2], pdfs=["p1.pdf", "p2.pdf"],
            texts=[_cover(356, days[0]), _cover(357, days[1])],
            res=_fake_res(), captured=_cap2)
        if mp_good:
            ok = False
            log("FAIL 自检[期数声明正样本]：声明 2 期 / 实测 2 期却判红 → %s" % mp_good)
        else:
            log("PASS 自检[期数声明正样本]：声明与实测一致（2 期）⇒ 零违规")
        mp_bad = judge_multi_period(
            rounds=2, periods=2, seq=days[:2], pdfs=["p1.pdf", "p2.pdf"],
            texts=[_cover(356, days[0]), _cover(357, days[1])],
            res=_fake_res(), captured=_cap2.replace("本次共 2 期", "本次共 4 期"))
        if not any("声称" in b for b in mp_bad):
            ok = False
            log("FAIL 自检[期数声明撒谎]：日志说 4 期、实测 2 期却未被抓到")
        else:
            log("PASS 自检[期数声明撒谎]：抓到 → %s" % mp_bad[0])
        mp_none = judge_multi_period(
            rounds=2, periods=2, seq=days[:2], pdfs=["p1.pdf", "p2.pdf"],
            texts=[_cover(356, days[0]), _cover(357, days[1])],
            res=_fake_res(), captured="（无任何期数提示）")
        if not any("没有任何「期数叠加/不生效」提示" in b for b in mp_none):
            ok = False
            log("FAIL 自检[期数无提示]：两旋钮都 >1 却无提示未被抓到")
        else:
            log("PASS 自检[期数无提示]：抓到 → %s" % mp_none[0])
        # 旧措辞（"乘积"）也必须能被解析：文案演进不应让判据失效
        mp_old = judge_multi_period(
            rounds=2, periods=2, seq=days[:2], pdfs=["p1.pdf", "p2.pdf"],
            texts=[_cover(356, days[0]), _cover(357, days[1])], res=_fake_res(),
            captured="! 期数设置叠加：本次实际会产出 2 期。")
        if mp_old:
            ok = False
            log("FAIL 自检[期数旧措辞]：旧文案解析失败 → %s" % mp_old)
        else:
            log("PASS 自检[期数旧措辞]：旧文案「产出 2 期」也能解析")

        # ---- 钳制（D1）：纯函数 `_clamp_gen_ints` 的判别力 ----
        import contextlib as _cl
        import io as _io
        from monitor_tool.core.run_core import _clamp_gen_ints
        from monitor_tool.core.config_validate import INT_BOUNDS
        clamp_specs = [
            ({"GEN_INTERVAL_DAYS": "99999"}, "GEN_INTERVAL_DAYS", INT_BOUNDS["GEN_INTERVAL_DAYS"][1]),
            ({"GEN_PERIODS": "99999"}, "GEN_PERIODS", INT_BOUNDS["GEN_PERIODS"][1]),
            ({"GEN_INTERVAL_DAYS": "0"}, "GEN_INTERVAL_DAYS", INT_BOUNDS["GEN_INTERVAL_DAYS"][0]),
        ]
        for vals, key, want in clamp_specs:
            buf = _io.StringIO()
            with _cl.redirect_stdout(buf):
                got = _clamp_gen_ints(dict(vals))
            cap = buf.getvalue()
            problems = []
            if got.get(key) != str(want):
                problems.append("钳后应为 %r，实际 %r" % (str(want), got.get(key)))
            if "超出合法范围" not in cap:
                problems.append("没有打印钳制提示（静默改值 = 不可见降级）")
            if key not in cap:
                problems.append("提示里没有字段名 %s" % key)
            if problems:
                ok = False
                log("FAIL 自检[钳制 %s=%s]：%s" % (key, vals[key], "；".join(problems)))
            else:
                log("PASS 自检[钳制 %s=%s]：→ %s 且提示可见「%s」"
                    % (key, vals[key], got[key], cap.strip().splitlines()[0]))
        # 合法值必须**原样通过**（防"钳太狠把好值也改了"）
        for vals in ({"GEN_PERIODS": "3", "GEN_INTERVAL_DAYS": "3"}, {}):
            got2 = _clamp_gen_ints(dict(vals))
            if got2 != vals:
                ok = False
                log("FAIL 自检[钳制不误伤]：%r 被改成 %r" % (vals, got2))
            else:
                log("PASS 自检[钳制不误伤]：%r 原样通过" % (vals,))
        # 非数字也必须**可见**地兜底（不能"设了却按 1 静默跑"）
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf):
            got2 = _clamp_gen_ints({"GEN_PERIODS": "abc"})
        if got2 != {"GEN_PERIODS": "1"} or "不是整数" not in buf.getvalue():
            ok = False
            log("FAIL 自检[钳制非数字]：结果 %r，提示 %r" % (got2, buf.getvalue().strip()))
        else:
            log("PASS 自检[钳制非数字]：'abc' → '1' 且有提示「%s」"
                % buf.getvalue().strip())

        # ---- D4：JSA bin 存储态合法性判据（真机发现：不合法 ⇒ 所有宏一律跑不了）----
        import zipfile as _zf
        good_x = os.path.join(tpl_dir, "bin_good.xlsm")
        bad_x = os.path.join(tpl_dir, "bin_bad.xlsm")
        shell = b'<?xml version="1.0" encoding="UTF-8" ?>\n<document version="2.0">\n'
        with _zf.ZipFile(good_x, "w") as z:
            z.writestr("xl/JDEData.bin",
                       shell + b'<codemodule name="M" id="1"><codetext>'
                       b'var a = 1;&#x0A;var b = 2;</codetext></codemodule>'
                       b'<functionsdata /></document>\n')
        with _zf.ZipFile(bad_x, "w") as z:
            z.writestr("xl/JDEData.bin",
                       shell + b'<codemodule name="M" id="1"><codetext>'
                       b'var a = 1;\nvar b = 2 < 3;\n</codetext></codemodule>'
                       b'<functionsdata /></document>\n')
        if jsa_bin_problems(good_x):
            ok = False
            log("FAIL 自检[bin合法]：合法 bin 被判红 → %s" % jsa_bin_problems(good_x))
        else:
            log("PASS 自检[bin合法]：存储态 bin 零问题")
        pbad = jsa_bin_problems(bad_x)
        if not any("裸换行" in x for x in pbad) or not any("裸 '<'" in x for x in pbad):
            ok = False
            log("FAIL 自检[bin非法]：裸换行/裸 '<' 未被抓到 → %s" % pbad)
        else:
            log("PASS 自检[bin非法]：抓到 %d 条 → %s" % (len(pbad), pbad[0]))
        # 重转义后必须转为合法（这就是 prepare() 对临时副本做的事）
        repair_bin_encoding(bad_x)
        if jsa_bin_problems(bad_x):
            ok = False
            log("FAIL 自检[bin重转义]：重转义后仍非法 → %s" % jsa_bin_problems(bad_x))
        else:
            log("PASS 自检[bin重转义]：重转义后合法（夹具修复路径有效）")

        print("==== 自检总判定: %s ====" % ("ALL PASS" if ok else "FAIL"))
        return 0 if ok else 1
    finally:
        shutil.rmtree(tpl_dir, ignore_errors=True)


def _write_fake_pdf(path: str, pages: int = 8) -> None:
    """写一个最小合法 PDF（%PDF- 头 + N 个 /Type /Page），仅供判据自检。"""
    body = ["%PDF-1.4\n"]
    for _ in range(pages):
        body.append("1 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj\n")
    body.append("%%EOF\n")
    with Path(path).open("w", encoding="latin-1") as fh:
        fh.write("".join(body))


# --------------------------------------------------------------------------- #
# 真机执行
# --------------------------------------------------------------------------- #
def prepare(src_tpl: str, src_daily: str, tag: str,
            *, tpl_basename: str | None = None) -> tuple[str, str, str, str]:
    r"""复制模板对到独立目录并 repair_macro（幂等）；返回 (workdir, tpl, daily, 规范名)。

    **【2026-10-23 · F4 预防层】副本用**唯一文件名**
    ------------------------------------------------
    真机红线：**同名文件不能同时打开 —— 会导致 WPS 报错**。
    本套件会**跑十来个案例**（A/B/C/D/E/G/H/I/J/N），每个案例都复制一份"汇总表.xlsm"
    ⇒ 案例之间**同名** ⇒ 上一案例的 WPS 实例还开着同名簿时，本案例一开就撞名
    ⇒ COM 永久阻塞 ⇒ 整批一路挂到超时上限。
    ⇒ 现在每个副本都带**唯一**文件名（``tests/_e2e_fixture.py`` 是唯一事实源）。

    **【外链还要**主动重定向**（2026-10-20 夹具修正之二）】
    ------------------------------------------------------
    改名之后外链就指不到副本了 ⇒ 封面期号/监测日期永远停在运行前的缓存值
    （三份 PDF 内容全一样）⇒ 内容级判据**假红**。实测外链形态**因来源而异**：
      · 用户的日报表：`Target="一区二段缓冲区附属三号出入口汇总表.xlsm"`（相对）；
      · 仓库兜底日报表 `data/日报表.xlsm`：`Target="\Users\ZCX\Desktop\缓冲区附属
        三号出入口\一区二段缓冲区附属三号出入口汇总表.xlsm"`（**盘根绝对**），
        且该目录在本机**已不存在** ⇒ 无论同名还是改名都救不了它。
    ⇒ 所以 `align_daily_links()` 会用 `repoint_daily_links()`（纯 zip、零 COM）
    把外链改写成**规范名**（同目录相对名）⇒ 解析到副本。

    ⚠ **规范名**（``canonical``）在创建时**冻结**并**随返回值交出**：
    ``tpl_basename``（反向用例用）会把副本**改名**，而外链仍指着规范名
    ⇒ "改名 ⇒ 断链"这一事实**如实复现**（若外链跟着改名走，反向用例会被
    **顺手修好** ⇒ 判据假绿）。
    """
    from monitor_tool.core import template_patch as tp
    pair = fx.make_pair(src_tpl, src_daily, "rounds_%s" % tag)
    work = pair.work
    canonical = pair.tpl_name          # 规范名（外链目标）—— 冻结
    tpl = pair.tpl
    daily = pair.daily
    if tpl_basename:                   # 反向用例：故意给汇总表副本换名
        renamed = os.path.join(work, tpl_basename)
        os.replace(tpl, renamed)
        tpl = renamed
    rep = tp.repair_macro(tpl)
    # repair_macro 的结论在 after 里（旧世代宏会被自动整代升级，此时
    # before.patched=False 但 after.patched=True —— 判据必须看 after）
    after = rep.get("after") or {}
    if not after.get("patched"):
        raise RuntimeError("宏补丁未就绪（repair_macro 未打上当前权威补丁）：%s" % rep)
    # 【第二轮 · D4】bin 存储态合法性：不合法 ⇒ WPS 一个宏都跑不了（见 jsa_bin_problems）。
    # 只改**临时副本**并在日志里吵（仓库文件的缺陷由报告 D4 交回负责人修）。
    probs = jsa_bin_problems(tpl)
    if probs:
        msg = ("夹具 %s 的 JSA bin 非 WPS 存储态（%s）⇒ 该文件里**所有**宏都无法执行；"
               "已在副本上重转义后继续（仓库原文件未改，需重建夹具）"
               % (os.path.basename(src_tpl), "；".join(probs)))
        FIXTURE_DEFECTS.append(msg)
        log("  [prepare:%s] ! %s" % (tag, msg))
        if repair_bin_encoding(tpl):
            left = jsa_bin_problems(tpl)
            log("  [prepare:%s] ! 重转义后复检：%s" % (tag, "仍有问题：" + "；".join(left) if left else "通过"))
    if rep.get("note"):
        log("  [prepare:%s] %s" % (tag, rep["note"]))
    log("  [prepare:%s] %s（宏补丁已就绪；副本唯一名 %s，外链随后由 repoint 指向它）"
        % (tag, work, canonical))
    return work, tpl, daily, canonical


def run_case(*, tpl: str, daily: str, rounds: int, interval: int | None, periods: int | None,
             seed: int, export_pdf: bool, date_list: str | None = None,
             capture: bool = False) -> object:
    """调一次 run_core（串行），返回 RunResult。

    ``capture=True`` 时把 run_core 的**全部 stdout** 收进 ``res.captured``：
    用来断言"降级/钳制是否有可见提示"——静默降级是本仓反复踩过的坑
    （见 run_core S8 的「rounds>=2 但走单趟」注释）。
    """
    import contextlib
    import io

    from monitor_tool.core.run_core import RunConfig, run_core
    cv: dict[str, str] = {}
    if interval is not None:
        cv["GEN_INTERVAL_DAYS"] = str(interval)
    if periods is not None:
        cv["GEN_PERIODS"] = str(periods)
    if date_list is not None:
        cv["GEN_DATE_LIST"] = date_list
    t0 = time.time()
    buf = io.StringIO() if capture else None
    cfg = RunConfig(
        template_path=tpl, macro=MACRO, config_values=cv, sheet_values={},
        config_label_map={}, daily_path=daily, export_pdf=export_pdf,
        pdf_path=None, pdf_append_date=True, rounds=rounds,
        pdf_mode="com", recalc_mode="full", sleep_scale=0.5, random_seed=seed)
    if buf is not None:
        with contextlib.redirect_stdout(buf):
            res = _run_or_error(run_core, cfg)
    else:
        res = _run_or_error(run_core, cfg)
    # 【2026-10-20】**必须先完全关闭 WPS，再进行下一个 case**：
    # 生产侧故意不关汇总表（用户要在 WPS 里看结果）⇒ 上一 case 的 WPS 实例
    # 连同汇总表跨 case 存活 ⇒ 下一 case 在**不同目录**复制出的**同名**
    # （汇总表.xlsm）文件触发 WPS 同名冲突（"已打开，是否重新打开？"）⇒
    # COM 被拒 / 挂起 ⇒ 整个套件一路挂到自己的超时上限（2026-10-20 实测：
    # 本套件 1800s 超时，空机器两轮同样复现 ⇒ 非负载问题）。
    _q = quiesce_wps(paths=[tpl, daily])
    if not _q.get("ok"):
        log("  [WARN] 关闭后仍有 WPS 进程残留：%s" % (_q.get("remaining"),))
    if buf is not None:
        res.captured = buf.getvalue()
    log("  [run] rounds=%d interval=%s periods=%s seed=%d export=%s 耗时 %.1fs"
        % (rounds, interval, periods, seed, export_pdf, time.time() - t0))
    for line in res.summary_lines():
        log("    | " + line)
    return res


def _run_or_error(run_core, cfg) -> object:
    """跑 run_core；**抛异常也要变成可判红的"失败结果"**。

    为什么必须兜住：真机跑一个案例要 20s，若第 5 个案例抛异常就让整套 traceback 退出，
    前 4 个案例的证据全丢、后面的案例全不跑 —— 常驻门禁必须是"每个案例各自结算"。
    （本轮实际踩到：某夹具 bin 非 WPS 存储态 ⇒ run_core 直接 raise。）
    """
    t0 = time.time()
    try:
        return run_core(cfg)
    except Exception as exc:                 # noqa: BLE001 - 转成可判红的结果
        err = exc                            # ⚠ 不能在被 except 清理的变量上做闭包
        log("! [run] run_core 抛出异常（%.1fs）：%r" % (time.time() - t0, err))
        o = SimpleNamespace(
            mode=None, rounds_requested=getattr(cfg, "rounds", None), rounds_done=0,
            stop_reason="exception", zero_append=True, saved_ok=False,
            pdf_exported=0, pdf_files=[], outcome="error", pdf_skipped=None,
            appended_dates=[], exc=err)
        _msg = "! run_core 抛出异常：%r" % (err,)
        o.summary_lines = lambda: [_msg]      # 用局部变量绑定，避免闭包引用被回收
        return o


def list_pdfs(work: str) -> list[str]:
    return sorted(os.path.join(work, f) for f in os.listdir(work)
                  if f.lower().endswith(".pdf"))


def enabled_sheets(tpl: str) -> list[str]:
    """按配置表开关区块推导启用表（fail-open：无区块/无键 ⇒ 启用）。"""
    from monitor_tool.core.config_io import read_full_config
    from monitor_tool.core.template_recog import detect_data_sheets
    import openpyxl
    wb = openpyxl.load_workbook(tpl, read_only=True, data_only=True)
    try:
        sheets = detect_data_sheets(wb)
        _kv, switches, _err = read_full_config(wb=wb)
        switches = switches or {}
        return [nm for nm in sheets if switches.get(nm, True)]
    finally:
        wb.close()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in argv:
        return selftest()

    def _opt(name: str, default):
        if name in argv:
            return type(default)(argv[argv.index(name) + 1])
        return default

    n = _opt("--rounds", 3)
    interval = _opt("--interval", 3)
    seed = _opt("--seed", 12345)
    tpl_src = argv[argv.index("--tpl") + 1] if "--tpl" in argv else None
    daily_src = argv[argv.index("--daily") + 1] if "--daily" in argv else None
    if not tpl_src or not daily_src:
        # 【2026-10-20】**按"链接兼容"挑模板对**（不是"存在就挑"）：
        # 日报表的封面公式引用被链接工作簿里的「垂直位移/水平位移/天气查询」等表
        # ⇒ 被链接的汇总表**缺**这些表时，一刷新封面就成 ``#REF!``
        # ⇒ **内容级判据前提不成立**（夹具的错，不是产品的错）。
        # 候选优先级：① 用户的生产对（桌面）② 仓内 UAT 生产对 ③ 仓库兜底对。
        picked = None
        for label, t_c, d_c in _TEMPLATE_PAIRS:
            if not (os.path.exists(t_c) and os.path.exists(d_c)):
                log("候选[%s] 不在场：%s" % (label, os.path.basename(t_c)))
                continue
            compat = link_compatible(d_c, t_c)
            if compat["ok"]:
                log("候选[%s] 链接兼容：%s + %s"
                    % (label, os.path.basename(t_c), os.path.basename(d_c)))
                picked = (t_c, d_c)
                break
            log("候选[%s] **链接不兼容**：%s 缺 %s ⇒ 内容级判据前提不成立（跳过）"
                % (label, os.path.basename(t_c), "、".join(compat["missing"])))
        if picked is None:
            log("SKIP 没有任何**链接兼容**的（汇总表, 日报表）夹具对 ⇒ "
                "内容级判据前提不成立（日报表公式引用的表在被链接的汇总表里不存在 ⇒ "
                "刷新后封面必 #REF!）")
            return 2
        tpl_src, daily_src = picked
    for p in (tpl_src, daily_src):
        if not os.path.exists(p):
            log("SKIP 缺少模板文件：%s" % p)
            return 2
    try:
        import win32com.client  # noqa: F401
        import openpyxl  # noqa: F401
        from monitor_tool.core.com_support import ensure_late_binding
        ensure_late_binding()
    except Exception as exc:            # noqa: BLE001 - 环境不具备即跳过
        log("SKIP 环境不具备（%s）" % exc)
        return 2

    log("模板对：%s + %s" % (os.path.basename(tpl_src), os.path.basename(daily_src)))
    busy = et_processes()
    log("WPS 表格进程 et.exe：%s（本套件必须串行运行）"
        % ("PID " + ",".join(busy) if busy else "未运行"))
    if busy:
        # 实测教训（本轮）：上一个案例保存被 RPC 拒绝（-2147418111）后，run_core 会
        # "保留应用不退出" ⇒ 残留 et.exe 带着 2 个未关闭工作簿，**下一个案例的保存**
        # 直接被 `被呼叫方拒绝接收呼叫` 打死。所以开局必须吵：请先手工关掉。
        log("! 检测到已有 et.exe：请先关闭这些 WPS 表格实例再跑门禁（残留实例会让后续"
            "案例的 Save 被 RPC 拒绝，表现为「数据落盘：保存失败」）")

    fails: list[str] = []
    t_start = time.time()

    # ================= 案例 A：逐轮 N 期 + 指定间隔 =================
    log("\n" + "=" * 60)
    log("案例 A 逐轮：rounds=%d，间隔=%d 天，seed=%d" % (n, interval, seed))
    work_a, tpl_a, daily_a, canon_a = prepare(tpl_src, daily_src, "A")
    # 【第二轮 · 显式夹具步骤】运行前把日报表外链对齐到本副本（并打印条数）
    n_link, bad_link = align_daily_links(daily=daily_a, tpl=tpl_a, tag="A",
                                         target_name=canon_a)
    bad_a = judge_links_aligned(links=daily_link_targets(daily_a), tpl=tpl_a)
    pre_dates = read_date_headers(tpl_a)
    enabled = enabled_sheets(tpl_a)
    pre_max = max((d for nm in enabled for d in pre_dates.get(nm, [])), default=None)
    log("  启用表 %d 张：%s" % (len(enabled), enabled))
    log("  运行前最大日期：%s" % pre_max)
    # 【§181 · A-11】跑宏**之前**先拿一次天气上游读数（全程复用，不再重复请求）：
    # 它只用来给 `outcome=warn` 归因 ⇒ 判据本身一格没放宽；顺带把 `.2034` 那晚的定性成本
    # 写进日志（当时没有任何上游读数，70 分钟才确认是厂商 archive 503）。
    up_ok = probe_weather_upstream(pre_max, interval, n)
    sheets_daily = daily_sheet_count(daily_a)
    res_a = run_case(tpl=tpl_a, daily=daily_a, rounds=n, interval=interval, periods=None,
                     seed=seed, export_pdf=True, capture=True)
    cap_a = getattr(res_a, "captured", "") or ""
    post_dates = read_date_headers(tpl_a)
    seq_a = [_as_date(s) for s in (res_a.appended_dates or [])]
    pdfs_a = list_pdfs(work_a)
    log("  appended_dates=%s" % (res_a.appended_dates,))
    log("  PDF=%s" % [os.path.basename(p) for p in pdfs_a])
    bad_a += judge_rounds(n=n, interval=interval, seq=seq_a, pre_max=pre_max,
                          pre_dates=pre_dates, post_dates=post_dates, enabled=enabled,
                          pdfs=pdfs_a, daily_sheets=sheets_daily, res=res_a,
                          upstream_available=up_ok)
    if up_ok is False and getattr(res_a, "outcome", None) == "warn":
        # 豁免**必须吵**：静默放行的 warn 与"上一期天气被当成本期"只差一次归因（§97 的病）。
        log("NOTE A  本轮上游不通 ⇒ outcome=warn 归天气；天气内容判据在 "
            "tests/verify_weather_live.py（§181 A-11 归位），本套件照旧只判期数/间隔")
    # 【第二轮 · 内容级判据】逐份读首页文本，断言 监测日期 == 该轮追加日期
    texts_a = [pdf_pages_text(p, 1)[0] if pdf_pages_text(p, 1) else None for p in pdfs_a]
    for k, t in enumerate(texts_a):
        cv = parse_cover(t)
        log("  PDF#%d 封面：期号=%s 监测日期=%s 报告编号=%s"
            % (k + 1, cv.period, cv.date, cv.report_no))
        if cv.period is not None and cv.report_no is not None \
                and str(cv.period) != str(cv.report_no):
            log("  观察：PDF#%d 的报告编号 %s 与期号 %s 不一致（可能是部分刷新，供排查）"
                % (k + 1, cv.report_no, cv.period))
    bad_a += judge_pdf_content(texts=texts_a, expected_dates=seq_a, tag="A")
    # 【判别力自检 · 用**真**样本】判据不但要"对真样本绿"，还要"对真样本的坏输入红"。
    # 两条定向污染：① 期望日期整体 +1 天；② 把 PDF 顺序倒过来（等价于"内容与轮次错位"）。
    if texts_a and all(t is not None for t in texts_a) and len(seq_a) >= 2:
        off = [(d + datetime.timedelta(days=1)) if d else None for d in seq_a]
        probes = [("期望日期整体+1天", judge_pdf_content(texts=texts_a, expected_dates=off,
                                                    tag="A坏")),
                  ("PDF 顺序倒序", judge_pdf_content(texts=list(reversed(texts_a)),
                                                 expected_dates=seq_a, tag="A坏"))]
        for nm, got in probes:
            if not got:
                fails.append("A: 判别力自检失败 —— %s 应判红却全绿（判据无判别力）" % nm)
                log("FAIL A  判别力自检[%s]：坏输入未被抓到" % nm)
            else:
                log("PASS A  判别力自检[%s]：真样本喂坏输入即判红 → %s" % (nm, got[0]))
    for b in bad_a:
        log("FAIL A  " + b)
    if not bad_a:
        log("PASS A  期数=%d / 逐对间隔=%d / 接续 %s / 每表 +%d / %d 份 PDF 均合规"
            % (n, interval, pre_max, n, n))
        log("PASS A  内容级：%d 份封面监测日期 == 各轮追加日期 %s；期号 %s 严格递增；文本互不相同"
            % (len(texts_a), [str(x) for x in seq_a],
               [parse_cover(t).period for t in texts_a]))
    fails += ["A: " + b for b in bad_a]
    snap_a = snapshot(tpl_a)
    pdf_dates_a = [parse_cover(t).date for t in texts_a]
    pdf_periods_a = [parse_cover(t).period for t in texts_a]

    # ================= 案例 B：同参数再跑 ⇒ 逐格相同 =================
    same_diff = None
    if "--skip-b" not in argv:
        log("\n" + "=" * 60)
        log("案例 B 同参数重跑（不同目录）⇒ 逐格必须相同")
        work_b, tpl_b, daily_b, canon_b = prepare(tpl_src, daily_src, "B")
        res_b = run_case(tpl=tpl_b, daily=daily_b, rounds=n, interval=interval, periods=None,
                         seed=seed, export_pdf=True)
        seq_b = [_as_date(s) for s in (res_b.appended_dates or [])]
        if seq_b != seq_a:
            fails.append("B: 同参数两次运行的 appended_dates 不同：%s vs %s" % (seq_a, seq_b))
            log("FAIL B  appended_dates 不同：%s vs %s" % (seq_a, seq_b))
        snap_b = snapshot(tpl_b)
        diffs = diff_cells(snap_a, snap_b)
        same_diff = len(diffs)
        if diffs:
            log("FAIL B  同种子同参数仍逐格不同：%d 处，前 6 条：" % len(diffs))
            for k, va, vb in diffs[:6]:
                log("     %s!%s  A=%r  B=%r" % (k[0], k[1], va, vb))
            fails.append("B: 同种子同参数两次运行有 %d 处网格不同" % len(diffs))
        else:
            log("PASS B  同种子同参数逐格相同（%d 个非空单元格全等）" % len(snap_a))
        shutil.rmtree(work_b, ignore_errors=True)

    # ================= 案例 C：单趟 GEN_PERIODS=N =================
    if "--skip-c" not in argv:
        log("\n" + "=" * 60)
        log("案例 C 单趟：rounds=1，GEN_PERIODS=%d，间隔=%d 天" % (n, interval))
        work_c, tpl_c, daily_c, canon_c = prepare(tpl_src, daily_src, "C")
        pre_c = read_date_headers(tpl_c)
        en_c = enabled_sheets(tpl_c)
        res_c = run_case(tpl=tpl_c, daily=daily_c, rounds=1, interval=interval, periods=n,
                         seed=seed, export_pdf=True)
        post_c = read_date_headers(tpl_c)
        pdfs_c = list_pdfs(work_c)
        for nm in en_c:
            log("  单趟新增日期（%s）：%s" % (nm, post_c.get(nm, [])[-n:]))
        bad_c = judge_single(periods=n, interval=interval, pre_dates=pre_c, post_dates=post_c,
                             enabled=en_c, pdfs=pdfs_c,
                             daily_sheets=daily_sheet_count(daily_c), res=res_c)
        for b in bad_c:
            log("FAIL C  " + b)
        if not bad_c:
            log("PASS C  单趟 GEN_PERIODS=%d 生效：每表 +%d 列、逐对间隔=%d 天、1 份 PDF"
                % (n, n, interval))
        fails += ["C: " + b for b in bad_c]
        # 与 A 的落点差异（**记录**，不作为失败判据：两条路径语义本就不同）
        if seq_a and en_c and post_c.get(en_c[0]):
            log("  观察：逐轮落点 %s / 单趟落点 %s（单趟以「今天」为末期向前递推，"
                "可能不接续历史最大日期）" % (seq_a, post_c[en_c[0]][-n:]))
        shutil.rmtree(work_c, ignore_errors=True)

    # ================= 案例 D：幂等（日期清单全是已存在日期）=================
    if "--skip-d" not in argv:
        log("\n" + "=" * 60)
        log("案例 D 幂等：GEN_DATE_LIST 只含已追加过的日期 ⇒ 必须零追加")
        if not seq_a:
            log("SKIP D  案例 A 没有拿到追加日期，无法构造幂等场景")
        else:
            work_d, tpl_d, daily_d, canon_d = prepare(tpl_src, daily_src, "D")
            # 用 A 的产物做基底：把 A 的汇总表整份拷进来（保证那 3 个日期已存在）
            shutil.copy2(tpl_a, tpl_d)
            pre_d = read_date_headers(tpl_d)
            en_d = enabled_sheets(tpl_d)
            dl = ";".join(str(x) for x in seq_a if x is not None)
            res_d = run_case(tpl=tpl_d, daily=daily_d, rounds=n, interval=interval,
                             periods=None, seed=seed, export_pdf=True, date_list=dl)
            post_d = read_date_headers(tpl_d)
            pdfs_d = list_pdfs(work_d)
            bad_d = judge_idempotent(pre_dates=pre_d, post_dates=post_d, enabled=en_d,
                                     pdfs=pdfs_d, res=res_d)
            for b in bad_d:
                log("FAIL D  " + b)
            if not bad_d:
                log("PASS D  重跑已知日期零追加（stop_reason=date_exhausted，未重复追加、未导 PDF）")
            fails += ["D: " + b for b in bad_d]
            shutil.rmtree(work_d, ignore_errors=True)

    # ================= 案例 E：失败可见（开关全关）=================
    if "--skip-e" not in argv:
        log("\n" + "=" * 60)
        log("案例 E 失败可见：开关全部关闭的变体 ⇒ 零追加且原因明确")
        if not (os.path.exists(SWITCHOFF_TPL) and os.path.exists(SWITCHOFF_DAILY)):
            log("SKIP E  缺少开关全关夹具（请先运行 tools/build_switchoff_variant.py）")
        else:
            work_e, tpl_e, daily_e, canon_e = prepare(SWITCHOFF_TPL, SWITCHOFF_DAILY, "E")
            pre_e = read_date_headers(tpl_e)
            res_e = run_case(tpl=tpl_e, daily=daily_e, rounds=n, interval=interval,
                             periods=None, seed=seed, export_pdf=True)
            post_e = read_date_headers(tpl_e)
            bad_e = judge_all_off(pre_dates=pre_e, post_dates=post_e,
                                  pdfs=list_pdfs(work_e), res=res_e)
            for b in bad_e:
                log("FAIL E  " + b)
            if not bad_e:
                log("PASS E  零追加 + stop_reason=all_switches_off + outcome=zero + 0 份 PDF")
            fails += ["E: " + b for b in bad_e]
            shutil.rmtree(work_e, ignore_errors=True)

    # ================= 案例 F：钳制（纯 CPU，不跑 WPS）=================
    log("\n" + "=" * 60)
    log("案例 F 期数上限钳制（纯 CPU 判据）")
    from monitor_tool.core.constants import ROUNDS_MAX
    from monitor_tool.core.run_params import coerce_rounds
    clamp_cases = [(400, ROUNDS_MAX, True), (ROUNDS_MAX, ROUNDS_MAX, False),
                   (0, 1, True), ("abc", 1, True)]
    for raw, want, flagged in clamp_cases:
        got_n, got_flag = coerce_rounds(raw)
        if (got_n, got_flag) != (want, flagged):
            fails.append("F: coerce_rounds(%r) 期望 (%r,%r)，实际 (%r,%r)"
                         % (raw, want, flagged, got_n, got_flag))
            log("FAIL F  coerce_rounds(%r) -> (%r,%r)，期望 (%r,%r)"
                % (raw, got_n, got_flag, want, flagged))
        else:
            _tail = "超上限钳制且置位告警标记" if flagged and raw == 400 else "判定符合契约"
            log("PASS F  coerce_rounds(%r) -> (%r,%r)（%s）" % (raw, got_n, got_flag, _tail))

    # ================= 案例 G：间隔条参数**确实驱动**日期间隔 =================
    # 只在一种间隔上验证有假绿风险（硬编码 +3 也能过）。故换一个间隔再跑：
    # N=2、间隔=1 ⇒ 必须得到「相邻 1 天」的两个连续日期。这是对"间隔由配置决定"
    # 的**判别力证据**，而不是对同一事实的重复确认。
    if "--skip-g" not in argv:
        log("\n" + "=" * 60)
        log("案例 G 间隔参数驱动性：rounds=2、间隔=1 天")
        work_g, tpl_g, daily_g, canon_g = prepare(tpl_src, daily_src, "G")
        pre_g = read_date_headers(tpl_g)
        en_g = enabled_sheets(tpl_g)
        pre_max_g = max((d for nm in en_g for d in pre_g.get(nm, [])), default=None)
        res_g = run_case(tpl=tpl_g, daily=daily_g, rounds=2, interval=1, periods=None,
                         seed=seed, export_pdf=True)
        post_g = read_date_headers(tpl_g)
        seq_g = [_as_date(s) for s in (res_g.appended_dates or [])]
        log("  appended_dates=%s（期望 %s 起、间隔 1 天）"
            % (seq_g, (pre_max_g + datetime.timedelta(days=1)) if pre_max_g else "?"))
        bad_g = judge_rounds(n=2, interval=1, seq=seq_g, pre_max=pre_max_g,
                             pre_dates=pre_g, post_dates=post_g, enabled=en_g,
                             pdfs=list_pdfs(work_g),
                             daily_sheets=daily_sheet_count(daily_g), res=res_g,
                             upstream_available=up_ok)
        if up_ok is False and getattr(res_g, "outcome", None) == "warn":
            log("NOTE G  本轮上游不通 ⇒ outcome=warn 归天气；天气内容判据在 "
                "tests/verify_weather_live.py（§181 A-11 归位），本套件照旧只判期数/间隔")
        for b in bad_g:
            log("FAIL G  " + b)
        if not bad_g:
            log("PASS G  间隔=1 生效：%s（与案例 A 的间隔=3 形成对照，证明间隔来自配置而非硬编码）"
                % [str(x) for x in seq_g])
        fails += ["G: " + b for b in bad_g]
        shutil.rmtree(work_g, ignore_errors=True)

    # ================= 案例 H：期数>1 但未勾 PDF ⇒ 降级单趟的可见性 =================
    # 这是**已知的设计耦合**（逐轮需要 K>=2 + PDF + 日报表三者齐备）。要验的不是
    # "该不该耦合"，而是两件事：
    #   ① 降级必须**有可见提示**，不能静默只跑 1 期；
    #   ② 实际只追加 1 期时，用户能否从结果里看出"请求 3 期、实际 1 期"。
    if "--skip-h" not in argv:
        log("\n" + "=" * 60)
        log("案例 H 降级可见性：rounds=3 但未勾选 PDF ⇒ 走单趟")
        work_h, tpl_h, daily_h, canon_h = prepare(tpl_src, daily_src, "H")
        pre_h = read_date_headers(tpl_h)
        en_h = enabled_sheets(tpl_h)
        res_h = run_case(tpl=tpl_h, daily=daily_h, rounds=3, interval=interval, periods=None,
                         seed=seed, export_pdf=False, capture=True)
        post_h = read_date_headers(tpl_h)
        cap = getattr(res_h, "captured", "") or ""
        delta_h = {nm: len(post_h.get(nm, [])) - len(pre_h.get(nm, [])) for nm in en_h}
        log("  实际增量=%s（rounds 请求 3 期；单趟由 GEN_PERIODS 决定，缺省 1）" % delta_h)
        if res_h.mode != "single":
            fails.append("H: rounds=3 且未勾 PDF 时 mode 应为 single，实际 %r" % res_h.mode)
            log("FAIL H  mode 应为 single，实际 %r" % res_h.mode)
        elif "单趟" not in cap or "rounds=3" not in cap:
            fails.append("H: 降级到单趟没有可见提示（stdout 未出现「rounds=3 但走的是单趟模式」）")
            log("FAIL H  降级静默：stdout 里找不到降级说明")
        else:
            log("PASS H  降级有可见提示：%s"
                % next((ln.strip() for ln in cap.splitlines()
                        if "rounds=3" in ln and "单趟" in ln), "?"))
        # 缺口记录（不计失败）：结果对象里没有"实际追加了几期"的字段
        # ⚠ 判据用「本次追加日期」这一整行是否存在，不能用「期」字：单趟摘要里的
        #   「最末**日期**表头」也含「期」字，写宽了会恒真（本套件自身的判据缺陷）。
        _sum = "\n".join(res_h.summary_lines())
        if "本次追加日期" not in _sum:
            log("缺口记录  单趟路径的摘要里没有任何「实际追加 N 期」的回执"
                "（appended_dates 只在逐轮路径填充）⇒ 用户无法从结果看出 3 期只跑了 %d 期"
                % delta_h.get(en_h[0], 0))
        shutil.rmtree(work_h, ignore_errors=True)

    # ================= 案例 N：反向对照（**核心**）= 故意不对齐 =================
    # 这条用例的存在理由：上一轮"假绿"是夹具错（副本改名 ⇒ 相对外链断掉）。
    # 现在必须证明"夹具错了会被抓住"，而不是又被判 PASS。
    # 构造：汇总表副本**改名**（外链断）⇒ 内容必然停在运行前 ⇒
    #   ① 内容级判据必须红；② run_core 必须打印"外链不指向本次汇总表"的后果告警；
    #   ③ 对齐判据必须明确报"夹具未对齐 ⇒ 判据不成立"。
    neg_detail: dict[str, object] = {}
    if "--skip-neg" not in argv:
        log("\n" + "=" * 60)
        log("案例 N 反向对照：**故意**让日报表外链指不到汇总表副本 ⇒ 判据必须判红")
        work_n, tpl_n, daily_n, canon_n = prepare(tpl_src, daily_src, "N", tpl_basename="换名汇总表.xlsm")
        n_link_n, _bad_n = align_daily_links(daily=daily_n, tpl=tpl_n, tag="N",
                                             target_name=canon_n,
                                             allow_changelink=False)
        link_bad_n = judge_links_aligned(links=daily_link_targets(daily_n), tpl=tpl_n)
        pre_n = read_date_headers(tpl_n)
        en_n = enabled_sheets(tpl_n)
        pre_max_n = max((d for nm in en_n for d in pre_n.get(nm, [])), default=None)
        res_n = run_case(tpl=tpl_n, daily=daily_n, rounds=2, interval=interval, periods=None,
                         seed=seed, export_pdf=True, capture=True)
        cap_n = getattr(res_n, "captured", "") or ""
        seq_n = [_as_date(s) for s in (res_n.appended_dates or [])]
        pdfs_n = list_pdfs(work_n)
        texts_n = [pdf_pages_text(p, 1)[0] if pdf_pages_text(p, 1) else None for p in pdfs_n]
        content_bad_n = judge_pdf_content(texts=texts_n, expected_dates=seq_n, tag="N")
        warn_n = [ln.strip() for ln in cap_n.splitlines()
                  if "不指向本次汇总表" in ln or "停在旧值" in ln]
        neg_detail = dict(link_bad=link_bad_n, content_bad=content_bad_n,
                          warn=warn_n, pdfs=len(pdfs_n), seq=[str(x) for x in seq_n],
                          pdf_dates=[str(parse_cover(t).date) for t in texts_n],
                          pdf_periods=[parse_cover(t).period for t in texts_n])
        log("  数据侧：appended_dates=%s（数据确实追加了）" % [str(x) for x in seq_n])
        log("  产物侧：%d 份 PDF，封面日期=%s，期号=%s"
            % (len(pdfs_n), neg_detail["pdf_dates"], neg_detail["pdf_periods"]))
        ok_neg = True
        if not link_bad_n:
            ok_neg = False
            fails.append("N: 夹具**故意未对齐**，对齐判据却没报 ⇒ 判据不成立（会重现假绿）")
            log("FAIL N  未对齐却未报：对齐判据失效")
        else:
            log("PASS N  对齐判据报红：%s" % link_bad_n[0])
        # 反向对照的**前提**是一次成功的追加+导出：若运行本身没跑成（无 PDF / 抛异常），
        # 那判定的是"环境/产品失败"，不能拿来当作"内容判据有判别力"的证据，也不能反过来
        # 诬告判据失效 —— 必须如实报"反向对照不成立"。
        run_broken = (not pdfs_n) or getattr(res_n, "outcome", None) != "ok"
        if run_broken:
            ok_neg = False
            fails.append("N: 反向对照**不成立** —— 本次运行未成功（outcome=%r，PDF %d 份），"
                         "无法用产物的陈旧内容验证判别力；请排查环境/产品后重跑"
                         % (getattr(res_n, "outcome", None), len(pdfs_n)))
            log("FAIL N  反向对照不成立：运行未成功（outcome=%r，%d 份 PDF）"
                % (getattr(res_n, "outcome", None), len(pdfs_n)))
        elif not content_bad_n:
            ok_neg = False
            fails.append("N: 外链未对齐（内容必然停在运行前），内容级判据却没红 ⇒ 判别力不足")
            log("FAIL N  内容停在旧值却未判红（这就是上一轮的假绿）")
        else:
            log("PASS N  内容级判据抓 %d 条，首条：%s" % (len(content_bad_n), content_bad_n[0]))
        if not warn_n:
            ok_neg = False
            fails.append("N: 外链不指向本次汇总表时没有打印后果告警（静默陈旧）")
            log("FAIL N  运行日志里没有「不指向本次汇总表/停在旧值」告警")
        else:
            log("PASS N  run_core 有后果告警：%s" % warn_n[0])
        if ok_neg:
            log("PASS N  反向对照成立：未对齐 ⇒ 内容停在 %s（期号 %s），判据全红、不再假绿"
                % (neg_detail["pdf_dates"], neg_detail["pdf_periods"]))
        shutil.rmtree(work_n, ignore_errors=True)

    # ================= 案例 I：期数乘积（rounds>1 × GEN_PERIODS>1，D2 修法）=================
    if "--skip-i" not in argv:
        log("\n" + "=" * 60)
        log("案例 I 期数叠加：rounds=2 × GEN_PERIODS=2 ⇒ 日志声明必须等于实测期数")
        work_i, tpl_i, daily_i, canon_i = prepare(tpl_src, daily_src, "I")
        align_daily_links(daily=daily_i, tpl=tpl_i, tag="I",
                          target_name=canon_i)
        pre_i = read_date_headers(tpl_i)
        en_i = enabled_sheets(tpl_i)
        res_i = run_case(tpl=tpl_i, daily=daily_i, rounds=2, interval=interval, periods=2,
                         seed=seed, export_pdf=True, capture=True)
        cap_i = getattr(res_i, "captured", "") or ""
        seq_i = [_as_date(s) for s in (res_i.appended_dates or [])]
        pdfs_i = list_pdfs(work_i)
        texts_i = [pdf_pages_text(p, 1)[0] if pdf_pages_text(p, 1) else None for p in pdfs_i]
        log("  appended_dates=%s（%d 期）" % ([str(x) for x in seq_i], len(seq_i)))
        log("  PDF 封面日期=%s" % [str(parse_cover(t).date) for t in texts_i])
        for ln in cap_i.splitlines():
            if "期数" in ln or "叠加" in ln or "GEN_PERIODS" in ln:
                log("  [stdout] " + ln.strip())
        bad_i = judge_multi_period(rounds=2, periods=2, seq=seq_i,
                                   pdfs=pdfs_i, texts=texts_i, res=res_i, captured=cap_i)
        for b in bad_i:
            log("FAIL I  " + b)
        if not bad_i:
            log("PASS I  rounds=2 × GEN_PERIODS=2 实测 %d 期，与日志声明一致；"
                "%d 份 PDF 日期递增且末份 == 末个追加日"
                % (len(seq_i), len(pdfs_i)))
        fails += ["I: " + b for b in bad_i]
        shutil.rmtree(work_i, ignore_errors=True)

    # ================= 案例 J：超界间隔钳制（D1 修法，真机回归）=================
    if "--skip-j" not in argv:
        log("\n" + "=" * 60)
        log("案例 J 超界间隔：rounds=2、GEN_INTERVAL_DAYS=99999 ⇒ 必须钳制且不塌同日")
        from monitor_tool.core.config_validate import INT_BOUNDS
        cap_hi = INT_BOUNDS["GEN_INTERVAL_DAYS"][1]
        work_j, tpl_j, daily_j, canon_j = prepare(tpl_src, daily_src, "J")
        align_daily_links(daily=daily_j, tpl=tpl_j, tag="J",
                          target_name=canon_j)
        res_j = run_case(tpl=tpl_j, daily=daily_j, rounds=2, interval=99999, periods=None,
                         seed=seed, export_pdf=True, capture=True)
        cap_j = getattr(res_j, "captured", "") or ""
        seq_j = [_as_date(s) for s in (res_j.appended_dates or [])]
        pdfs_j = list_pdfs(work_j)
        clamp_line = next((ln.strip() for ln in cap_j.splitlines() if "超出合法范围" in ln), "")
        log("  钳制提示：%s" % (clamp_line or "（无）"))
        log("  appended_dates=%s" % [str(x) for x in seq_j])
        log("  PDF=%s" % [os.path.basename(p) for p in pdfs_j])
        bad_j = judge_clamp_real(interval_raw=99999, interval_clamped=cap_hi, seq=seq_j,
                                 pdfs=pdfs_j, captured=cap_j, res=res_j)
        for b in bad_j:
            log("FAIL J  " + b)
        if not bad_j:
            log("PASS J  99999 被钳到 %d 并打印提示；两轮日期 %s 未塌同日；%d 份 PDF"
                % (cap_hi, [str(x) for x in seq_j], len(pdfs_j)))
        fails += ["J: " + b for b in bad_j]
        shutil.rmtree(work_j, ignore_errors=True)

    # ================= 汇总 =================
    dur = time.time() - t_start
    log("\n" + "=" * 60)
    if same_diff is not None:
        log("关键数字：逐轮 N=%d、间隔=%d、seed=%d；同种子两次差异格数=%d；"
            "A 产出 PDF=%d 份" % (n, interval, seed, same_diff, len(pdfs_a)))
    if pdf_periods_a:
        log("内容级关键数字：PDF 期号序列=%s；PDF 封面监测日期序列=%s；追加日期序列=%s"
            % (pdf_periods_a, [str(x) for x in pdf_dates_a], [str(x) for x in seq_a]))
    if neg_detail:
        log("反向对照关键数字：未对齐时 %s 份 PDF 封面日期=%s 期号=%s（数据侧追加=%s）"
            % (neg_detail.get("pdfs"), neg_detail.get("pdf_dates"),
               neg_detail.get("pdf_periods"), neg_detail.get("seq")))
    if FIXTURE_DEFECTS:
        log("\n! 夹具缺陷（不是产品问题，但会让真机结论不成立）：")
        for m in FIXTURE_DEFECTS:
            log("  ! " + m)
    log("总耗时 %.1fs" % dur)
    print("==== 总判定: %s ====" % ("ALL PASS" if not fails else "FAIL"))
    if fails:
        for f in fails:
            log("  - " + f)
        log("现场保留：%s" % work_a)
        return 1
    shutil.rmtree(work_a, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
