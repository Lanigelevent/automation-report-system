"""Web 后端运行时配置：路径解析、模板发现、运行参数。

设计要点：
  · **不改动桌面端代码**：仅把仓库 ``src`` 注入 ``sys.path`` 后 import 既有模块，
    ``monitor_tool`` 仍是唯一业务实现源（杜绝 Web 侧复制一份业务逻辑）。
  · 数据目录默认落在 ``web/backend/.data``，可用 ``MONITOR_WEB_DATA`` 覆盖，
    测试时指向临时目录即可做到零污染。
"""
from __future__ import annotations

import hashlib
import math
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .env_guard import env_choice as _env_choice
from .env_guard import env_positive_float as _env_positive_float

HERE = Path(__file__).resolve().parent          # web/backend/app（冻结后 = _MEI/app）
BACKEND_DIR = HERE.parent                       # web/backend
WEB_DIR = BACKEND_DIR.parent                    # web
PROJECT_ROOT = WEB_DIR.parent                   # 仓库根

# —— 冻结（PyInstaller onefile）与源码直跑：两者根位置完全不同 ——
#   · 源码直跑：`SRC_DIR` / 数据目录都在仓库树里，照旧。
#   · 打包后：`_MEI*` 是**临时解压目录、退出即删**，绝不能把数据目录放进去
#     （否则任务记录/上传件/报表产物每次启动全丢）。故冻结态下：
#       - 用户数据 → %LOCALAPPDATA%\MonitorReportShell
#       - 模板目录 → exe 所在目录（含 data/ 与 archive/ 子目录）
#     这样"把汇总表放在 exe 旁边或 exe/data/ 下"就能被扫到，符合桌面工具直觉。
FROZEN = bool(getattr(sys, "frozen", False))

_USER_BASE: Path | None = None
if FROZEN:
    _EXE_DIR = Path(sys.executable).resolve().parent
    _USER_BASE = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "MonitorReportShell"
    PROJECT_ROOT = _EXE_DIR          # 冻结态下"项目根"就是 exe 所在目录

# —— 复用既有业务代码的唯一通道（源码直跑才需要）——
SRC_DIR = PROJECT_ROOT / "src"
if SRC_DIR.is_dir() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

# 【2026-10-24 · §八 P3】日报表的**内容级识别**判据在 core（外链解析的单一事实源
#   就在 `module_autofill.external_link_targets`）⇒ 这里**只调用**、不复制实现。
#   ⚠ 必须放在上面 sys.path 注入**之后**（否则源码直跑时 import 不到）。
from monitor_tool.core import module_autofill  # noqa: E402

if FROZEN:
    DATA_DIR = Path(os.environ.get("MONITOR_WEB_DATA", str(_USER_BASE)))
else:
    DATA_DIR = Path(os.environ.get("MONITOR_WEB_DATA", str(BACKEND_DIR / ".data")))
STORE_PATH = DATA_DIR / "store.json"
REPORTS_DIR = DATA_DIR / "reports"
UPLOAD_DIR = DATA_DIR / "uploads"
STATIC_DIR = HERE / "static"
for _d in (DATA_DIR, REPORTS_DIR, UPLOAD_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# 上传约束（与前端 Dropzone 的文案保持一致，改一处必须同步另一处）
MAX_UPLOAD_MB = _env_positive_float("MONITOR_MAX_UPLOAD_MB", 50.0)
# 【R4-3 修复 2026-10-19】**移除 `.xls`**。
# 理由：openpyxl **只支持 OOXML**（.xlsx/.xlsm），`.xls`（BIFF 旧格式）必然解析失败。
# 而旧口径把 `.xls` 放进 ALLOWED_EXT ⇒ 用户上传**必过入口**、随后在解析阶段炸成
# 库错误原文「openpyxl does not support the old .xls file format」——那是**库的话，
# 不是给用户的话**；更糟的是 `/api/system/info` 会把 `allowedExt` 连同 `.xls` **对外公布**
# ⇒ 服务器在**广告一个自己处理不了的输入**。
# 现改为：入口即拒，并给出**可执行**的指引（另存为 .xlsx）。
ALLOWED_EXT = {".xlsm", ".xlsx"}
# 明确拒收但要给「怎么办」的扩展名（不进 ALLOWED_EXT ⇒ 绝不会被当成受支持格式公布）
REJECTED_EXT_HINTS = {
    ".xls": "旧版 .xls 不支持（本工具只读 OOXML 格式），请用 WPS/Excel 另存为 .xlsx 后再上传",
}

# 【2026-07-20 架构评审】**日报表**（`dailyPath`）的扩展名白名单 —— 与上面的
# `ALLOWED_EXT` 是**两套不同口径**，此前散落在两处且语义相反、无差异依据注释，
# 维护者极容易只改其一：
#
#   · `ALLOWED_EXT`（上传/解析）：**openpyxl 能不能解析** —— 只支持 OOXML；
#   · `WPS_OPENABLE_EXTS`（日报表）：**WPS 能不能打开** —— WPS 表格组件能开
#     `.xls` / `.et` / `.ett`（WPS 自己的格式），但那些文件**本工具解析不了**
#     （日报表只被 WPS 打开、从不被本工具读取）。
#
# ⇒ 两者不是"谁对谁错"，而是**对象不同**。日报表走 WPS ⇒ 用 WPS 口径；
# 上传件走 openpyxl ⇒ 用 openpyxl 口径。两份清单都归到本模块（本仓的**单一真值源**）。
WPS_OPENABLE_EXTS = frozenset({".xlsx", ".xlsm", ".xls", ".et", ".ett"})

# 请求体总量上限（Flask MAX_CONTENT_LENGTH）：单文件 50MB × 4 余量，覆盖小批量
# 一次上传，同时把「未分批的批量上传 / 恶意超大请求」的落盘 spool 封顶
# （413 由 app 级 handler 转结构化 JSON，不让前端拿到 Flask 默认 HTML 错误页）。
MAX_REQUEST_MB = MAX_UPLOAD_MB * 4

# 测点台账导入的内存上限：ledger-import 用 f.read() 整体进内存解析。
# 台账本质是编号清单（设置侧 2 万点上限 × 每行几十字节 ≈ 1MB 量级），
# 10MB 已是数量级冗余；超限几乎必然是选错了文件。
MAX_LEDGER_MB = 10.0


def sane_threshold_mm(v: Any) -> float:
    """超限统计阈值的**脏值统一守卫**（2026-10-04 R1 下沉到 config 供全局共用）。

    非有限数（NaN/±inf）一律回落 DEFAULT_THRESHOLD_MM：Python ``json`` 可解析出
    NaN/Infinity 字面量，PATCH 侧校验拦不住旧库/hand-edit；NaN 的危害是静默的——
    ``位移 > NaN`` 恒 False → **超限统计漏检且无任何报错**（2026-10-03 双向验收
    在 _threshold_mm 抓获过同族 bug）。所有「读 thresholdMm 做统计/展示」的调用点
    （api._threshold_mm、validator）一律经本函数，不得自带第二份守卫。
    """
    try:
        f = float(v)
    except (TypeError, ValueError):
        return DEFAULT_THRESHOLD_MM
    return f if math.isfinite(f) else DEFAULT_THRESHOLD_MM

# 位移超限统计的默认阈值（mm）—— 全后端**唯一**的 30.0 字面量。
# store 默认规则 / parser 参数默认 / validator 兜底 / api 取值助手统一引本常量。
# （2026-10-03 口径修复：此前 parser/validator/store 三处各写一份 30.0，且 api 的
#   upload/remap/sample 三处 parse_uploaded 调用点根本没把设置值传进去 —— 用户在
#   设置页改阈值后，「超限统计仍按 30mm 算、校验文案却按新值说」，两处互相矛盾。）
DEFAULT_THRESHOLD_MM = 30.0

# 模板汇总表候选目录：
#   · 源码直跑 → 仓库的 data/ 与 archive/
#   · 打包后   → exe 同目录 + exe/data + exe/archive（用户把 .xlsm 放哪都能扫到）
if FROZEN:
    TEMPLATE_DIRS = [PROJECT_ROOT, PROJECT_ROOT / "data", PROJECT_ROOT / "archive"]
else:
    TEMPLATE_DIRS = [PROJECT_ROOT / "data", PROJECT_ROOT / "archive"]

# auto = 有 WPS 走真实 COM，没有则退化为 simulated；可显式锁死其一便于排查
WPS_MODE = _env_choice("MONITOR_WPS_MODE", "auto", ("auto", "com", "simulated"))
HOST = os.environ.get("MONITOR_WEB_HOST", "127.0.0.1")


def _env_int(name: str, default: int) -> int:
    """读环境变量整数，非法/越界回落默认值并**留痕告警**（E11，2026-10-11）。

    为什么必须有：PORT 此前是模块导入期裸 `int(os.environ.get(...))`——设错一个
    `MONITOR_WEB_PORT=八七八零` 整个服务在导入期崩，用户只看到一段 traceback。
    与 engine._env_float 同一哲学：**配置问题不该让服务起不来**；回落 + 打印一句
    可定位的告警（模块导入期 print 会被两侧入口的 _install_stdio_guard 兜住编码）。
    """
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return int(default)
    try:
        v = int(str(raw).strip())
    except (TypeError, ValueError):
        print("⚠ 环境变量 %s=%r 不是合法整数，已回落默认值 %d" % (name, raw, default))
        return int(default)
    if not (1 <= v <= 65535):
        print("⚠ 环境变量 %s=%d 越界（合法 1~65535），已回落默认值 %d" % (name, v, default))
        return int(default)
    return v


PORT = _env_int("MONITOR_WEB_PORT", 8770)


def _stable_id(prefix: str, seed: str) -> str:
    # usedforsecurity=False：SHA1 在此仅作「路径 → 稳定短 ID」的确定性摘要，
    # 非加密用途（T2，2026-10-11 bandit B324 消除；语义不变）
    return "{}-{}".format(prefix, hashlib.sha1(seed.encode("utf-8"), usedforsecurity=False).hexdigest()[:8])


def _is_broken_sample(name: str) -> bool:
    """文件名自带"已损坏"标记的归档样本（如 `模板.xlsm.BROKEN_截断RECOG剥离_20260830.xlsm`）。

    【为什么要在选择列表里剔掉】原版面板用**文件浏览器**选汇总表，用户是明确指定一个文件；
    Web 改成了**目录扫描 + 下拉列表**，于是 `archive/` 里这些历史坏样本会混进候选 ——
    尺寸看着正常、名字还带「模板」，等于**邀请用户去选一个已知会失败的文件**。
    剔除的是"文件名自己声明了损坏"的样本，不是按内容猜测，判据明确、可复核。

    ⚠ 只是**不进候选列表**，不是隐藏：`scan_excluded()` 会把它们连同原因一并报出来，
    界面照实显示，用户仍能从磁盘上直接找到并使用（例如拿去修补宏）。
    """
    up = name.upper()
    return ".BROKEN" in up or "_BROKEN" in up


def scan_excluded() -> list[dict[str, str]]:
    """列出被 `find_templates` 剔除的文件及原因（供界面如实展示，不静默隐藏）。"""
    out: list[dict[str, str]] = []
    for d in TEMPLATE_DIRS:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.xlsm")):
            if p.name.startswith("~$"):
                out.append({"name": p.name, "path": str(p), "reason": "WPS 临时锁文件"})
            elif _is_broken_sample(p.name):
                out.append({"name": p.name, "path": str(p), "reason": "文件名标记为已损坏样本"})
    return out


def _sibling_xlsm_names() -> set[str]:
    """候选目录里所有 .xlsm 的**文件名**集合（内容级识别的比对依据）。

    为什么按**文件名**比：外链 Target 绝大多数是**绝对路径**
    （`\\Users\\…\\汇总表.xlsm`，甚至指向**别的机器**）⇒ 按全路径比必然落空
    ⇒ 只比 basename（与 core 侧 `_summary_link_index` 的既有口径一致）。
    """
    names: set[str] = set()
    for d in TEMPLATE_DIRS:
        if not d.is_dir():
            continue
        for p in d.glob("*.xlsm"):
            if p.name.startswith("~$") or _is_broken_sample(p.name):
                continue
            names.add(p.name)
    return names


def _is_summary_candidate(stem: str) -> bool:
    """这个文件名按 FR-01 的 summary 口径算不算汇总表候选。"""
    return ("汇总表" in stem) or ("模板" in stem)


def find_templates(kind: str = "any") -> list[dict[str, Any]]:
    """扫描候选目录下的 .xlsm 模板。

    ``kind`` 按**需求规格 FR-01 的发现规则**过滤（原版面板同一套口径）：

    · ``"summary"`` 汇总表：优先匹配文件名含「汇总表」，回退匹配「模板」；
    · ``"daily"``   日报表：**名规则**（含「日报表」/「日报」）**∪ 内容规则**
      （**含指向同目录某个工作簿的外链** ⇒ 名字不限）；
      **绝不可**把汇总表本身列进来（误配会让 run_core 把汇总表当日报表联动，
      后果是数据错位）；
    · ``"any"``     不过滤（向后兼容既有调用）。

    【2026-10-24 · 评审报告 §八 P3「日报表发现规则苛刻」】为什么加**内容规则**
    --------------------------------------------------------------------
FR-01 原先只允许**按文件名**发现日报表 ⇒ 用户把日报表叫成「监测周报.xlsm」
就**永远扫不到**（真实用户审查 F7：永久扫不到 ⇒ 只能改名）。

⇒ 内容规则给第二条发现依据：**日报表是指向汇总表的工作簿**（它靠外链取数），
    而汇总表**不指向自己** ⇒ 这条判据在**构造上**就排除了「汇总表被当成日报表」
    那条红线。⚠ 但本函数**只列候选**、**不自动填任何路径** ⇒ 真要填哪一条
    仍由界面/调用方显式决定（红线由"不自动填"兜底）。

⚠ **本规则是纯增量**：名规则命中的行为**一字未变**；内容规则只让**此前看不见**
    的文件变得可见 ⇒ 既有调用方的行为不变（除"多出几个候选"）。
    """
    out: dict[str, dict[str, Any]] = {}
    siblings = _sibling_xlsm_names() if kind == "daily" else set()
    for d in TEMPLATE_DIRS:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.xlsm")):
            if p.name.startswith("~$"):
                continue
            if _is_broken_sample(p.name):
                continue
            stem = p.stem
            if kind == "summary" and not _is_summary_candidate(stem):
                continue
            if kind == "daily":
                # 红线：汇总表候选**绝不可**出现在日报表列表里（哪怕它有外链）。
                if _is_summary_candidate(stem):
                    continue
                if not (("日报表" in stem) or ("日报" in stem)):
                    # 内容规则：含**指向同目录某个工作簿**的外链（名字不限）。
                    # ⚠ 排除"指向自己"（自引用不算日报表）。
                    targets = set(module_autofill.link_target_names(str(p)))
                    linked = (targets & siblings) - {p.name}
                    if not linked:
                        continue
            try:
                st = p.stat()
            except OSError:
                continue
            out[p.name] = {
                "id": _stable_id("tpl", str(p)),
                "name": stem,
                "file": p.name,
                "path": str(p),
                "size": st.st_size,
                "updatedAt": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
                "exists": True,
                "kind": kind,
            }
    return sorted(out.values(), key=lambda x: x["updatedAt"], reverse=True)


def resolve_template(template_id: str) -> dict[str, Any] | None:
    for t in find_templates():
        if t["id"] == template_id:
            return t
    return None
