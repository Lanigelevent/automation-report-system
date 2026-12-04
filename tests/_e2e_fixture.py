# -*- coding: utf-8 -*-
r"""真机夹具副本的**唯一命名** + 日报表外链重定向（单一事实源）。

为什么需要这一层（2026-10-23 · 测试者审查 F4 的**预防层**）
----------------------------------------------------------
AGENTS.md 明文红线：**同名文件不能同时打开 —— 会导致 WPS 报错**；
单个真机用例完毕后必须先完全关闭 WPS，再进行下一步。

真机套件的副本历来都叫**同一个 basename**（``汇总表.xlsm`` / ``日报表.xlsm``），
只是躺在各自 ``mkdtemp`` 出来的**不同目录**里 ⇒ 两个后果：

  ① 上一套留下的 WPS 实例还开着 ``汇总表.xlsm`` 时，本套再开同名文件
     ⇒ WPS 弹「已打开，是否重新打开？」⇒ COM 永久阻塞 ⇒ 整批一路挂到超时上限；
  ② 生产侧新增的**同名闸**（``core/run_core.py::_find_same_basename_workbook``）
     把它变成一条**报错**（"另一个同名"）⇒ 判红，且**与真实原因无关**。

⇒ §84 轮治的是**残留清理层**（每套件前后各清一次 + 按"位于系统临时目录"判归属）
⇒ 治的是"上一套没关干净"；但**本套件自己跑多次**（种子 a/b、期数叠加…）
也会造出多个同名副本 ⇒ 清理层救不了**同套件内**的撞名。
⇒ 治本的办法是**根本不同名**：每个副本都带**唯一**文件名
⇒ WPS 认不出同名文档 ⇒ 冲突**不可能**发生。

外链必须**跟着改名**（否则改出新的假红）
--------------------------------------
日报表靠**外链**读汇总表（封面公式 ``="第"&[2]垂直位移!$NL$1&"期"``）
⇒ 副本改名后，外链若还指着旧名 ⇒ 日报表读不到副本
⇒ PDF 封面停在运行前的缓存值 ⇒ **内容级判据假红**（是夹具的错，不是产品的错）。
⇒ 本模块在复制后**主动重定向**外链（纯 zip、零 COM，见 ``_daily_links.py``）。

⚠ **反向用例的语义必须保住**（这是本层最容易写坏的地方）
--------------------------------------------------------
``verify_rounds_spec.py`` 的**案例 N**故意给汇总表副本改名，制造
"日报表外链指不到副本 ⇒ 内容级判据必须判红"这一**反向对照**。
⇒ 若重定向目标取"副本的**当前**名"，案例 N 会在改名**之后**被顺手修好
⇒ 反向用例被**中和** ⇒ 判据假绿（比假红更难查）。
⇒ 本模块的规矩：**规范名**（canonical name）在**创建时**定下并**冻结**在
   :attr:`FixturePair.tpl_name`；此后无论文件被改成什么名字，
   外链仍指向规范名 ⇒ "改名 ⇒ 断链"照旧复现。

单一事实源
----------
"唯一名怎么生成""副本怎么复制""外链怎么重定向"三件事**只此一份**
⇒ 各真机套件**委托**本模块，而不是各写一遍 ⇒ 改一处、漏一处不会有任何告警
（这与 §86 轮 COM 展平两份逐字等价实现是**同一种病**，不该重演）。

零 COM、零 WPS 依赖 ⇒ 可在主套件里当纯 CPU 用例跑（见 ``tests/test_e2e_fixture.py``）。
"""
from __future__ import annotations

import itertools
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from _daily_links import daily_link_targets, repoint_daily_links

#: 唯一名与原名之间的分隔符（人眼一眼看出"这是副本"）。
UNIQUE_SEP = "__"

#: 真机夹具**工作目录**的前缀（``tempfile.mkdtemp`` 用它）。
#:
#: ⚠ 它同时是"这个目录属于本仓真机夹具、可以安全清理"的**唯一依据**
#: ⇒ 造目录与清目录**必须用同一个常量**（否则清目录会漏掉刚造出来的）。
WORKDIR_PREFIX = "_e2e_"

#: 进程内自增序号（同进程内多次造夹具 ⇒ 名字各不相同）。
_SEQ = itertools.count(1)
_SEQ_LOCK = threading.Lock()

#: Windows 文件名非法字符 + 控制字符。
_ILLEGAL_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

#: Windows 保留设备名（不能直接当文件名用）。
_RESERVED = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + ["COM%d" % i for i in range(1, 10)]
    + ["LPT%d" % i for i in range(1, 10)]
)

#: 文件名（不含目录）长度上限：给目录前缀留足余量，避免撞 260 全路径上限。
MAX_NAME_LEN = 120


def sanitize_tag(tag: str) -> str:
    """把标签规整成**可放进文件名**的片段（中文保留，非法字符换下划线）。

    ⚠ **不得**把分隔符 ``UNIQUE_SEP`` 里的字符去掉 —— 标签里出现 ``__``
    只会让人读不懂，不影响唯一性；但**空标签**必须兜底成 ``"x"``，
    否则会造出 ``汇总表__.xlsm`` 这种怪名。
    """
    s = _ILLEGAL_RE.sub("_", str(tag or ""))
    s = re.sub(r"\s+", "_", s.strip())
    s = s.strip(" .")
    return s or "x"


def unique_filename(base: str, tag: str) -> str:
    """给 ``base``（如 ``汇总表.xlsm``）生成**全局唯一**的副本文件名。

    唯一名 = ``原名 + 分隔符 + 标签_时间戳_进程号_自增号_随机4位 + 原扩展名``：

    * **标签** ⇒ 人能一眼看出这是哪个套件的副本（排障时不用猜）；
    * **时间戳** ⇒ 跨轮次不同 ⇒ 上一轮残留的文件名**不会**与本轮撞名；
    * **进程号** ⇒ 跨套件不同（每个套件是独立进程）；
    * **自增号 + 随机段** ⇒ 同进程内多次造夹具也各不相同
      （种子 a/b、期数叠加等**同套件内**的多次运行正是撞名重灾区）。

    ⚠ 扩展名**必须保留**：``.xlsm`` 与 ``.xlsx`` 在 WPS/Excel 眼里是**不同**的
    文档类型，改扩展名会让宏与格式行为改变。
    """
    stem, ext = os.path.splitext(base or "book.xlsm")
    stem = _ILLEGAL_RE.sub("_", stem).strip(" .") or "book"
    if stem.split(".")[0].upper() in _RESERVED:
        stem = "_" + stem          # CON/NUL/... 是保留设备名，不能当文件名
    with _SEQ_LOCK:
        seq = next(_SEQ)
    token = "%s_%s_%d_%d_%s" % (
        sanitize_tag(tag),
        time.strftime("%m%d-%H%M%S"),
        os.getpid(),
        seq,
        uuid.uuid4().hex[:4],
    )
    name = "%s%s%s%s" % (stem, UNIQUE_SEP, token, ext)
    if len(name) > MAX_NAME_LEN:
        keep = MAX_NAME_LEN - len(ext) - len(UNIQUE_SEP) - len(token) - 1
        name = "%s%s%s%s" % (stem[:max(keep, 1)], UNIQUE_SEP, token, ext)
    return name


def unique_path(dest_dir: str, base_name: str, tag: str) -> str:
    """在 ``dest_dir`` 里给 ``base_name`` 分配一个**唯一路径**（**不复制**）。

    什么时候用它而不是 :func:`copy_unique`：
    套件**稍后**才复制、或副本不是"原样拷贝"（要改内容、注入探针、改宏）
    ⇒ 这时只需要一个**唯一的落地名**，复制动作仍由套件自己做。
    """
    os.makedirs(dest_dir, exist_ok=True)
    return os.path.join(dest_dir, unique_filename(base_name, tag))


def copy_unique(src: str, dest_dir: str, tag: str) -> str:
    """把 ``src`` 复制到 ``dest_dir`` 并**改成唯一名**；返回新文件全路径。

    ⚠ **源文件绝不改动**（只读复制）⇒ 夹具跑坏了也不会污染基准
    （基准污染守卫 ``_e2e_fixture_snapshot`` 才不会误伤）。
    """
    if not src or not os.path.exists(src):
        raise FileNotFoundError("夹具源文件不在场：%r" % (src,))
    os.makedirs(dest_dir, exist_ok=True)
    dst = os.path.join(dest_dir, unique_filename(os.path.basename(src), tag))
    shutil.copy2(src, dst)
    return dst


def _norm(path: str) -> str:
    """路径归一（大小写不敏感），用于比较。"""
    try:
        return os.path.normcase(os.path.abspath(path))
    except Exception:  # noqa: BLE001
        return str(path)


def link_targets(daily: str) -> list[str]:
    """日报表**工作簿外链**解析后的绝对路径列表（断链/非工作簿不算）。"""
    if not daily or not os.path.exists(daily):
        return []
    return [p for _raw, p, _missing in daily_link_targets(daily)]


def link_points_to(daily: str, tpl: str) -> bool:
    """日报表的外链**是否解析到** ``tpl`` 这份副本（比**路径字符串**）。

    这是"内容级判据的前提"（见 ``_daily_links.link_compatible``）：
    外链没指着副本 ⇒ 刷新不发生 ⇒ PDF 封面停在旧值 ⇒ 判据**假红**。

    ⚠ 只比**路径**，**不查存在性** —— 因为"路径相同但文件已被改名搬走"
    正是**反向用例**要复现的"改名 ⇒ 断链"（见 :func:`broken_links`）。
    """
    want = _norm(tpl)
    return any(_norm(p) == want for p in link_targets(daily))


def broken_links(daily: str) -> list[str]:
    """解析到的目标**在磁盘上不存在**的外链（= 断链）。

    为什么要有这条（2026-10-23）："改名 ⇒ 断链"这一事实，**不是**"链接目标变了"
    （外链 Target 始终指着**规范名**，从没变过），而是
    **规范名对应的文件被搬走了** ⇒ 链接指向一个不存在的路径。
    ⇒ 只比路径字符串会把它误判成"链接还好好的"⇒ 反向用例失去意义。
    """
    return [p for p in link_targets(daily) if not os.path.exists(p)]


def unaligned_links(daily: str, tpl: str) -> list[str]:
    """**没有**指着本次副本的外链目标列表（空 = 全对齐或压根没有外链）。

    判"没指着"的两种形态**都要算**：

    ① 解析到的路径**不等于**本次副本（指到别的文件去了）；
    ② 解析到的路径**在磁盘上不存在**（断链 ⇒ 刷新不发生 ⇒ 内容级判据假红）。
    """
    want = _norm(tpl)
    out: list[str] = []
    for p in link_targets(daily):
        if _norm(p) != want or not os.path.exists(p):
            out.append(p)
    return out


@dataclass(frozen=True)
class FixturePair:
    """一份**唯一命名**的模板对副本（含外链重定向事实）。

    :param work: 工作目录（系统临时目录下的独立子目录）。
    :param tpl: 汇总表副本全路径。
    :param daily: 日报表副本全路径（无日报表时为空串）。
    :param tpl_name: **规范名**（外链目标）—— 创建时**冻结**。
        ⇒ 反向用例把它改名后，外链仍指着这个规范名 ⇒ "改名 ⇒ 断链"照旧复现。
    :param daily_name: 日报表副本文件名。
    :param repoint: 外链重定向事实（``repoint_daily_links`` 的原样返回）。
    :param link_count: 日报表工作簿外链条数（0 = 压根没有外链）。
    """

    work: str
    tpl: str
    daily: str
    tpl_name: str
    daily_name: str = ""
    repoint: dict[str, Any] = field(default_factory=dict)
    link_count: int = 0

    @property
    def bad_links(self) -> list[str]:
        """没解析到副本的外链目标（空 = 对齐）。**实时**计算。"""
        return unaligned_links(self.daily, self.tpl) if self.daily else []

    @property
    def aligned(self) -> bool:
        """外链是否**全部**指着本次副本（无外链时为 True）。**实时**计算。

        ⚠ 为什么不用创建时的快照：副本被改名后，"当时是对齐的"这条**事实**
        立刻过期 ⇒ 快照会把"已经断链"读成"已对齐" ⇒ **静默假绿**。
        """
        return not self.bad_links


def make_pair(src_tpl: str, src_daily: str | None, tag: str, *,
              work: str | None = None,
              repoint: bool = False) -> FixturePair:
    """造一份**唯一命名**的模板对副本，并把日报表外链重定向到本次副本。

    :param src_tpl: 汇总表**源**文件（只读，不改）。
    :param src_daily: 日报表**源**文件（``None`` = 只要汇总表）。
    :param tag: 标签（进文件名，便于排障时认出是哪个套件的副本）。
    :param work: 工作目录（默认在系统临时目录下新建）。
    :param repoint: 是否主动重定向日报表外链。

    ⚠ **``repoint`` 默认 ``False``**（= 保持现状行为），理由：

    * 绝大多数真机套件**不判**日报表的内容，它们要的只是"一个能开着不撞名的副本"
      ⇒ 改名后外链照旧指着旧名（死链）⇒ 与今天**完全一致**；
    * 而"顺手重定向"有个**反效果**：仓内兜底对（``data/templates/模板.xlsm`` +
      ``data/日报表.xlsm``）**链接不兼容**（兜底模板没有「垂直位移/水平位移/
      天气查询」这几张表）⇒ 一旦接上活链，WPS 刷新后封面必然 ``#REF!``
      ⇒ 日报表被写坏（虽然没人判它，但那是**脏数据**）。
    ⇒ 需要内容级对齐的套件（如 ``verify_rounds_spec.py``）**显式传** ``repoint=True``。

    ⚠ **重定向失败要如实上报**（``aligned=False`` + ``bad_links`` 非空），
    绝不静默当作"已对齐" ⇒ 否则内容级判据会**假红**且**看不出原因**。
    """
    work = work or tempfile.mkdtemp(prefix="%s%s_" % (WORKDIR_PREFIX, sanitize_tag(tag)))
    os.makedirs(work, exist_ok=True)
    tpl = copy_unique(src_tpl, work, tag)
    tpl_name = os.path.basename(tpl)
    daily = ""
    daily_name = ""
    rep: dict[str, Any] = {}
    if src_daily:
        daily = copy_unique(src_daily, work, tag)
        daily_name = os.path.basename(daily)
        if repoint:
            rep = repoint_daily_links(daily, tpl_name)
    targets = link_targets(daily) if daily else []
    return FixturePair(work=work, tpl=tpl, daily=daily, tpl_name=tpl_name,
                        daily_name=daily_name, repoint=rep,
                        link_count=len(targets))


def cleanup_temp_workdirs(prefix: str = WORKDIR_PREFIX,
                          temp_root: str | None = None,
                          keep_since: float | None = None) -> dict[str, Any]:
    """清理系统临时目录下的**真机夹具残留工作目录**；返回处置事实。

    为什么需要它（2026-10-24 实测）
    -------------------------------
    真机套件的工作目录一律由 ``tempfile.mkdtemp(prefix="_e2e_…")`` 造，
    而**历来从不清理** ⇒ 实测一轮批次之后 %TEMP% 里已堆积 **1163 个目录 / 687 MB**
    （跨多轮累积，每个目录里还躺着模板/日报表副本与备份）⇒ 临时目录被同名前缀的
    副本塞满 ⇒ WPS 侧「同名文档」判定与磁盘 IO 负担持续上升。

    ⇒ 批次**收尾**时清一次（只清本仓约定的前缀）⇒ 堆积不再跨轮累积。

    ``keep_since``（2026-11-02 §172 · 失败套件**保留现场**）
    -------------------------------------------------------
    真机套件判红时，事后取证要靠它留在磁盘上的那份夹具副本（模板/日报表/PDF/备份）。
    §170 实测踩过：批次收尾那句 ``[CLEAN] 真机夹具临时目录：已删 222 个`` 把失败套件的
    现场**一并扫掉** ⇒ 只能靠「本机重跑一次」定性。
    ⇒ 传 ``keep_since``（= 本轮批次开始时刻）后，**mtime 不早于它**的目录视为「本轮造的」⇒
    **不删**，只计数并列进 ``kept_paths``；更早的（上一轮遗留）照删，堆积不会因此滚雪球。
    下一次**全绿**批次不传这条 ⇒ 那些目录在那一轮被清掉（保留窗口 = 一轮）。

    ⚠ **安全边界（四条，缺一不可）**：

    1. **只在系统临时目录下**删（``temp_root`` 可注入以便测试）⇒
       用户放在别处的文档绝不在射程内；
    2. **只删目录**（不删文件、不删临时目录**本身**）；
    3. **只删以 ``prefix`` 开头**的目录 ⇒ 本仓夹具前缀之外的任何东西都不碰；
    4. ``keep_since`` 只**收窄**射程、永不放大 ⇒ 传与不传，删的都是「本轮之外」的那一部分。

    ⚠ 删不掉的（**被 WPS 占着**）**如实计数**返回（``failed``），
    绝不谎报"已清干净" —— 否则堆积会被误当成"已解决"。

    :return: ``{"removed": int, "failed": int, "skipped": int, "kept": int,
              "kept_paths": list[str], "root": str}``
             —— ``removed`` = 成功删除数；``failed`` = 删不掉（被占用）的数；
             ``skipped`` = 不符合前缀/不是目录而**未动**的条目数；
             ``kept`` / ``kept_paths`` = 因 ``keep_since`` 而**保留现场**的目录（取证用）。
    """
    root = os.path.abspath(temp_root or tempfile.gettempdir())
    removed = failed = skipped = kept = 0
    kept_paths: list[str] = []
    try:
        entries = os.listdir(root)
    except OSError:
        return {"removed": 0, "failed": 0, "skipped": 0, "kept": 0,
                "kept_paths": [], "root": root}
    for name in entries:
        if not name.startswith(prefix):
            continue
        path = os.path.join(root, name)
        if not os.path.isdir(path):
            skipped += 1
            continue
        if keep_since is not None:
            try:
                mtime = os.stat(path).st_mtime
            except OSError:
                mtime = 0.0        # 读不到时间 ⇒ 按「不是本轮造的」处理：宁可删，不扩大保留面
            if mtime >= keep_since:
                kept += 1
                kept_paths.append(path)
                continue
        try:
            shutil.rmtree(path)
        except OSError:
            failed += 1
        else:
            removed += 1
    return {"removed": removed, "failed": failed, "skipped": skipped,
            "kept": kept, "kept_paths": kept_paths, "root": root}

