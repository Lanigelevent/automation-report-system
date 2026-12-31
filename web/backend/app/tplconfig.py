"""汇总表配置读写（FR-01 数据源 · FR-03「把面板全部配置写回配置表」）。

读、写**都不需要 WPS**：

  · 读 —— openpyxl `read_only` + `config_io.read_full_config`（与运行时同一条读取路径）
  · 写 —— `config_io.save_full_config`（openpyxl + zip 原地保全宏）

这与桌面版 GUI 的「读取配置 / 保存配置」**是同一条代码路径**，Web 版只是把它接到 HTTP 上；
字段校验规则逐条对齐 `app_window._collect_values`（含中文错误文案），
否则"桌面拦得住、Web 拦不住"会让同一个坏值在两条路径上表现不同。

⚠ 与项目红线的关系：红线「写模板统一走 COM 会话」针对的是**追加监测数据**（宏执行期）。
配置写回在架构上一直是 openpyxl 路径（GUI 的「保存配置」就是它），
且 `save_full_config` 内部有 `file_is_locked` 占用检查 —— 文件正被 WPS/Excel 打开时
**明确中止**，不会出现"两套写后端并发操作同一文件"那种静默回滚。

⚠ 单一真源：字段定义（键名/标签/类型/默认值/枚举/说明）**全部取自
`monitor_tool.core.constants`**，本模块只做形状转换。任何"在 Web 侧另写一份字段表"的做法
都会与宏实际读取的键名漂移，从而产生"界面改了、宏没读到"的静默失效。

⚠ core 的导入**必须惰性**：`app/config.py` 负责把仓库 `src` 注入 `sys.path`，
本模块若在导入期就去 import core，就会依赖"谁先被导入"这种脆弱顺序。
"""
from __future__ import annotations

import contextlib
import datetime
import re
from typing import Any

from . import tpl_moved

# 2026-12-31 A4e：纯校验/掩码/字段形状 helper 抽到 tpl_helpers.py（纯搬移，显式再导出）
from .tpl_helpers import _SECRET_SUFFIX as _SECRET_SUFFIX
from .tpl_helpers import FileBusy as FileBusy
from .tpl_helpers import MissingStamp as MissingStamp
from .tpl_helpers import StaleRead as StaleRead
from .tpl_helpers import _field_dict as _field_dict
from .tpl_helpers import _file_stamp as _file_stamp
from .tpl_helpers import _is_mask_of as _is_mask_of
from .tpl_helpers import _mask_secret as _mask_secret
from .tpl_helpers import _param_available_in_formula as _param_available_in_formula
from .tpl_helpers import _read_current_values as _read_current_values
from .tpl_helpers import _sheet_switch_rows as _sheet_switch_rows
from .tpl_helpers import _stamp_of as _stamp_of
from .tpl_helpers import _truthy as _truthy
from .tpl_helpers import clean_switches as clean_switches
from .tpl_helpers import template_path_of as template_path_of

# 单一真源：schema 字段 + 生成设置字段 + 日期识别的正则（都不在本模块重写）
_CORE: dict[str, Any] = {}
_DATE_FALLBACK = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?")

GEN_TAB = "生成设置"
# 生成设置里这四项决定"追加几期、哪些日期"（FR-03 的主角），界面上要突出显示
GEN_PRIMARY_KEYS = ("GEN_PERIODS", "GEN_INTERVAL_DAYS", "GEN_START_DATE", "GEN_DATE_LIST")
# 【2026-10-06 E 项】INT_BOUNDS 已移进 `monitor_tool.core.config_validate`（单一源）。
# 此处**刻意不再保留别名**：留一个 `INT_BOUNDS = core.INT_BOUNDS` 的转发常量，
# 等于把"两份真值"的风险原样保留 —— 将来有人只改 core 侧、或只改本文件，
# 都会以为对方是另一份。需要的模块请直接 import core 那个。
# --------------------------------------------------------------------------- #
# 惰性加载 core 单一真源
# --------------------------------------------------------------------------- #
def _load() -> dict[str, Any]:
    """惰性构建 {fields, by_key, date_re, err}，只做一次。"""
    if _CORE:
        return _CORE
    fields: list[dict[str, Any]] = []
    err = ""
    date_re = _DATE_FALLBACK
    try:
        from monitor_tool.core.constants import (
            _DATE_RE,
            CONFIG_SCHEMA,
            GEN_SETTINGS_FIELDS,
        )

        date_re = _DATE_RE
        for raw in GEN_SETTINGS_FIELDS:
            d = _field_dict(raw)
            d["section"] = d["tab"] = GEN_TAB
            fields.append(d)
        for grp in CONFIG_SCHEMA:
            for sec in grp.get("sections", []):
                for raw in sec.get("fields", []):
                    d = _field_dict(raw)
                    # section 用 schema 的区块标题（对用户最可读），tab 保留所属大类；
                    # 两者一起作分组键 —— 只用标题会在"不同大类下同名区块"时被错误合并
                    d["section"] = sec.get("header") or grp.get("tab") or ""
                    d["tab"] = grp.get("tab") or d["section"]
                    fields.append(d)
    except Exception as exc:
        err = str(exc)
    _CORE.update(fields=fields, by_key={f["key"]: f for f in fields},
                 date_re=date_re, err=err)
    return _CORE


def _require_core() -> dict[str, Any]:
    c = _load()
    if c["err"]:
        raise RuntimeError("无法加载 monitor_tool.core.constants（src 未在 sys.path 上？）：{}".format(c["err"]))
    return c


def catalog() -> list[dict[str, Any]]:
    """按"生成设置在前、其余按 schema 顺序在后"给出字段分组。"""
    c = _load()
    groups: list[dict[str, Any]] = []
    gen = [f for f in tpl_moved.visible(c["fields"]) if f["tab"] == GEN_TAB]
    if gen:
        groups.append({"tab": GEN_TAB, "section": GEN_TAB, "primary": True, "fields": gen})
    order: list[tuple[str, str]] = []
    bucket: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for f in tpl_moved.visible(c["fields"]):
        if f["tab"] == GEN_TAB:
            continue
        key = (f["tab"], f["section"])
        if key not in bucket:
            bucket[key] = []
            order.append(key)
        bucket[key].append(f)
    for tab, section in order:
        groups.append({"tab": tab, "section": section, "primary": False,
                       "fields": bucket[(tab, section)]})
    return groups


# --------------------------------------------------------------------------- #
# 读
# --------------------------------------------------------------------------- #
def _read_recognition(template_path: str) -> tuple[str | None, list[str], list[str]]:
    """识别配置表 / 监测表 / 识别告警。返回 ``(配置表名, 监测表清单, 告警)``。

    两条 ``except`` 都**必须留痕**（A 类缺陷）：相邻代码对「识别失败」的处理是 append
    警告，此处若静默吞掉，用户看到的警告会比真实少 —— 已采集到的信息静默丢失。
    """
    import openpyxl

    from monitor_tool.core import template_recog

    warnings: list[str] = []
    sheets: list[str] = []
    cfg_name: str | None = None
    # ⚠ 不传 keep_vba（2026-10-17 M3）：与下方参数段同一结论（见 D03 论证）——
    # 本段纯读取、从不落盘，keep_vba 只在 wb.save() 保全部件时才有意义；传了会让
    # openpyxl 建一个从不关闭的 `vba_archive`，其 ZipFile.__del__ 在 GC 时报
    # 「I/O operation on closed file」，以 PytestUnraisableExceptionWarning 的形式
    # 变成测试噪音（实测本套件 8 条）。识别只读表名与单元格内容，不需要 vba。
    wb = openpyxl.load_workbook(template_path, read_only=True)
    try:
        # 一次遍历打两类指纹，供下面三个探测复用：此前 detect_config_sheet
        # + detect_data_sheets（内部再各跑一次配置/天气探测）+ recognition_warnings
        # 把同一工作簿的全表打分跑 5 遍，而 read_only 工作簿**每次迭代都要重新解析
        # 该表 XML**（单次 _config_hits 实测 ≈44ms）⇒ 这是 read_config 的主要成本。
        # failed 一并收集：把它交给 detect_data_sheets 后，那 303ms 的
        # 全表实算也被省掉；打分抛错的表仍在那里抛错 ⇒ 走下面 except 留痕。
        _sc_failed: list[str] = []
        _sc = template_recog.score_sheets(wb, failed_out=_sc_failed)
        cfg_name = template_recog.detect_config_sheet(wb, scores=_sc)
        _wx = template_recog.detect_weather_sheet(wb, scores=_sc)
        try:
            # 传已算好的两个表名 + 分数快照，省掉其内部重新探测与全表实算；
            # 「整表读不出来就抛错、由下面 except 留痕」的语义由 failed 保证。
            sheets = list(template_recog.detect_data_sheets(
                wb, cfg_name, _wx, scores=_sc, failed=set(_sc_failed)))
        except Exception as exc:
            warnings.append(f"监测表识别失败：{exc}")
        # A 类：相邻代码对「识别失败」的处理是 append 警告（上一段 except as exc），
        # 这里若静默吞掉，用户看到的警告会比真实少——已采集到的信息静默丢失。
        try:
            warnings.extend(list(template_recog.recognition_warnings(wb, scores=_sc)))
        except Exception as exc:
            warnings.append(f"识别告警读取失败：{exc}")
    finally:
        with contextlib.suppress(Exception):   # finally 清理：close 失败不得覆盖主流程的真实返回值/异常
            wb.close()
    return cfg_name, sheets, warnings


def _read_random_params(template_path: str, sheets: list[str],
                        warnings: list[str]) -> dict[str, Any]:
    """每表「新增列取值」参数（对应桌面版「工作表开关与随机数阈值」）。

    与桌面版同源：用 core 的识别函数读出**该表当前实际的参数值**（参数块单元格 /
    _xlpm 命名公式 / RAND()*(max-min)+min 三种写法各自独立探测），字段定义取自
    constants._KIND_PARAMS（token/标签/默认值/类型），单位取自 _KIND_UNIT。
    ⚠ 与 `_iter_random_targets` 同口径跳过 `_spec_values_sane` 不通过的表 ——
      那是"别把疑似观测数据列当参数区"的守卫，此处只读不写，但口径必须一致，
      否则界面会显示出运行期不会被采用的参数。
    """
    import openpyxl

    from monitor_tool.core import random_inject as _ri

    random_params: dict[str, Any] = {}
    try:
        # 【D03 修复 2026-10-14】本段改回**非只读**加载，与桌面版 `_do_load` 同一模式。
        #
        # P1-7（2026-10-11）曾把这里从非只读改成 `read_only=True`，但只量了「加载」
        # 耗时（5000 行 × 9 列夹具 0.089s→0.008s），没量随后的**多遍随机访问** ——
        # 而 ReadOnlyWorksheet 的 `ws.cell(r,c)` / `ws["I2"]` 每次调用都从 zip
        # **重解析整张表**（openpyxl `_read_only.py:_get_cell` → `_cells_by_row`
        # 重开 zip entry 从头迭代，行内全宽解析后按 max_col 切片）。本段流水线恰恰是
        # 多遍随机访问：`_resolve_spec` → `_infer_family_desc` 每表 ~660 次
        # `ws.cell()`，外加 `_is_param_block_column` 16 次、`_spec_values_sane` /
        # `_read_random_values` 各 ≤16 次 —— 成本随「行数 × 列宽」线性放大、整体平方级塌方。
        #
        # 实测（data/templates/模板.xlsm，10 张数据表）：只读 **24.5s** vs 非只读
        # **0.45s**（55×）；全功能回归对真实模板（12 表）的 GET config 实测
        # 修补前 48.3s / 修补后 56.1s（ref=D03）。守卫：
        # `test_template_config_wide_sheets_stay_fast`（宽夹具缺陷态 ~150s → 判红）。
        #
        # 非只读还有一发正确性收益：ReadOnlyWorksheet 无 `merged_cells`，只读下
        # `_infer_family_desc` 的版面描述（界面展示字段）会退化；项目自有结论
        # `tests/test_recognition_readonly_equivalence.py`：「只读对 _do_load 是
        # 全面劣势，开关保持关闭」——Web 侧与桌面侧保持同一加载模式、同一识别结果。
        # （上方 `read_full_config` 仍走只读：它是**单遍**顺序访问，契合只读模型。）
        #
        # ⚠ 本段**不传 keep_vba**：它只在「保存」时才有意义（把 vba 部件附在
        # 工作簿上供 wb.save 保全），而本段纯读取、从不落盘。传了反而会让 openpyxl
        # 建一个从不关闭的 `vba_archive`（ZipFile(BytesIO(),'a')，reader/excel.py），
        # 非只读加载的大量临时对象改变 GC 时序后，其析构会以
        # 「I/O operation on closed file」进 pytest 的 unraisable 警告
        # （实测：带上 keep_vba 套件多 6 条 PytestUnraisableExceptionWarning）。
        wb2 = openpyxl.load_workbook(template_path)
        try:
            weather = _ri.detect_weather_sheet(wb2)
            # K3 同款去重：spec / 版面描述 / 公式每表只解析一次，scan_cache 供
            # `_read_random_values` 复用（桌面 `_do_load` 早已如此）。修复前 Web 侧
            # 先无条件跑一遍 `_read_random_values`（其内部 `_iter_random_targets`
            # 对每表再跑 `_resolve_spec` + `_spec_values_sane`），下面的循环又跑
            # 第二遍 —— 每表双倍随机访问，是平方塌方上再乘 2。
            scan_cache: dict[str, tuple[Any, str, str | None]] = {}
            for name in sheets:
                # 单表解析失败 → 该表降为「未识别」。该降级在下游 `spec is None`
                # 分支是**可见**的（界面会标未识别），不构成虚假成功，故不留痕；
                # 仅需保证不阻塞下一张表。
                #
                # 【2026-10-17 M3 修复 · 静默失效 3 天】原写作
                #     with contextlib.suppress(Exception):
                #         spec, desc, formula = _ri._resolve_spec(...)
                #         continue          ← 这个 continue 是 2026-09-18 的旧结构残留
                # 它落在 suppress 块内 ⇒ **成功路径也 continue** ⇒ 下面两段（sane 校验与
                # `scan_cache[name] = ...`）永不执行 ⇒ scan_cache 恒空 ⇒
                # `_read_random_values` 拿到空缓存 ⇒ **randomParams 恒为 `{}`**。
                # 实测（data/templates/模板.xlsm，10 张已识别表）：修复前 randomParams
                # 键数 **0**、warnings 也为空（连告警都没有）——界面上「每表新增列取值」
                # 永远是空的，用户既看不到也改不了，且没有任何报错。
                # 该缺陷自 2026-10-14 的 D03 重构起存活，期间全量门禁全绿（无测试断言
                # randomParams 有值、空态本身又是合法状态）。守护用例见
                # `web/backend/tests/test_tplconfig_random_params.py`（含判别力注入）。
                # 另：不要改回 suppress —— 异常分支会让 `spec` 停留在**上一轮**的值
                # （变量泄漏），用 try/except + continue 才是这里想要的语义。
                try:
                    spec, desc, formula = _ri._resolve_spec(name, wb2, weather)
                except Exception:
                    continue
                if spec is not None and name in wb2.sheetnames:
                    try:
                        if not _ri._spec_values_sane(spec, wb2[name]):
                            spec = None      # 疑似数据列：降级为未识别（与写入路径同闸门）
                    except Exception:
                        spec = None
                scan_cache[name] = (spec, desc, formula)
            cur = _ri._read_random_values(wb2, scan_cache)
            for name in sheets:
                spec, desc, _formula = scan_cache.get(name, (None, "", None))
                if spec is None:
                    continue
                got = cur.get(name, {})
                random_params[name] = {
                    "kind": spec["kind"],
                    "unit": spec.get("unit", ""),
                    "desc": desc or "",
                    "params": [{
                        "token": p[0], "label": p[1], "default": p[2], "type": p[3],
                        "value": got.get(p[0], p[2]),
                        # 【2026-10-17 双维度】该参数是否在这张模板的公式里真实存在。
                        # 升级前的老模板只有 `MaxDeviation`（累计）、没有
                        # `MaxDeviationNow`（本次）；界面若照样渲染成可编辑，用户改完
                        # 运行却毫无作用（公式根本没有这个参数）——本项目最忌讳的
                        # "界面承诺落空"。故显式下发，供前端置灰并说明原因。
                        "available": _param_available_in_formula(
                            spec["kind"], p[0], _formula),
                    } for p in spec["params"]],
                }
        finally:
            wb2.close()
    except Exception as exc:
        warnings.append(f"每表参数识别失败：{exc}")
    return random_params


def read_config(template_path: str) -> dict[str, Any]:
    """读取汇总表的配置值 / 开关 / 识别出的监测表。只读，不改文件。

    返回的 ``stamp`` 是文件 mtime(Nano)。⚠ **必须以字符串下发**：ns 级时间戳
    （~1.8e18）远超 JS ``Number.MAX_SAFE_INTEGER``（~9e15），若按 JSON number 下发，
    前端 ``JSON.parse`` 会丢精度（实测 ...700 → ...760），保存时与磁盘 mtime 比对
    必不相等 → 「保存到汇总表」对绝大多数文件必然 409（2026-09-25 全量测试抓到）。
    前端保存时原样回传该字符串，见 :func:`write_config`。

    【2026-10-17 M3 拆分】原为 cc34 / 162 行的单块。拆出
    ``_read_recognition`` / ``_sheet_switch_rows`` / ``_read_random_params``
    三个函数（第三个承载 D03 性能论证与 M3 的静默失效修复），本函数只做装配。
    """
    c = _require_core()
    from monitor_tool.core import config_io

    cfg_name, sheets, warnings = _read_recognition(template_path)

    kv_raw, sw_raw, err = config_io.read_full_config(template_path)
    if err:
        raise RuntimeError(err)
    kv: dict[str, str] = dict(kv_raw or {})
    switches: dict[str, bool] = dict(sw_raw or {})

    # 【P1-2 修复】密钥类字段在**响应中掩码**，不再原样下发。
    # 原实现只给前端一个 `secret: True` 标记让它渲染成密码框，但 `values` 里
    # 放的是完整明文 —— `GET /api/templates/<id>/config` 一次请求即取走客户的
    # 付费天气 API Key（GAODE / CAIYUN / QWEATHER / SENIVERSE）。
    # 原注释的理由是"本机桌面工具，与桌面版面板明文显示同口径"——但桌面版是
    # 用户**主动**在自己机器上填写的；Web 后端一旦监听非回环地址就可能被
    # 任意同网段主机读取，信任边界完全不同。
    # 掩码口径：留前 4 位便于用户辨认"填的是哪一把"，其余以固定长度掩码符遮盖；
    # 空值仍返回空串（表示"未配置"），前端据此显示空密码框、留空即不修改。
    # ⚠ 格式只在 `_mask_secret` 定义一次 —— `write_config` 靠 `_is_mask_of` 认它，
    # 两侧共用同一实现（见 S9 注释：两套判据必然漂移，且已漂移出实质缺陷）。
    def _mask(field: dict[str, Any], val: Any) -> Any:
        if not field.get("secret"):
            return val
        return _mask_secret(val)

    values = {f["key"]: _mask(f, kv.get(f["key"], f["default"])) for f in c["fields"]}
    rows, orphan = _sheet_switch_rows(sheets, switches)
    random_params = _read_random_params(template_path, sheets, warnings)

    return {
        "path": template_path,
        "configSheet": cfg_name,
        "randomParams": random_params,
        "stamp": _stamp_of(template_path),
        "groups": catalog(),
        "moved": tpl_moved.pointers(),
        "values": values,
        # 配置表里已有、但已识别不到的旧表名：**摊出来不隐藏**，
        # 否则用户会以为"配置表里没有它"而反复找不到原因
        "switches": {
            "sheets": rows,
            "configOnly": orphan,
            "enabled": sum(1 for r in rows if r["on"]),
            "total": len(rows),
        },
        "detectedSheets": sheets,
        "warnings": warnings[:8],
    }


# --------------------------------------------------------------------------- #
# 校验 + 归一（【2026-10-06 E 项】规则已下沉 core.config_validate，本函数为薄转发）
# --------------------------------------------------------------------------- #
def clean_values(raw: dict[str, Any] | None) -> tuple[dict[str, str], list[str]]:
    """按字段类型校验并归一前端传来的值。**薄转发**到 core.config_validate。

    与桌面版**同口径**：发现问题就**报错并阻止写入**（不是回落默认后照写）——
    「期数留空被静默写成 0」会导致运行"报完成却一列未追加"，这正是历史上踩过的坑。

    【E 项】规则与文案此前在桌面 `app_window._collect_values` 与此处**各写一份**
    （整数上界 3650/3660 更是桌面硬编码、此处另写 INT_BOUNDS），两份真值、零守卫。
    现改为两端共用 `core.config_validate.clean_config_values`：
      · INT_BOUNDS 随之移进 core（那是双份的根源）；
      · 文案前缀留空 = Web 口径（不含表名），桌面传表名。
    桌面文案逐字不变、Web 文案除"未知键"前缀外逐字不变，由
    `web/backend/tests/test_config_validate_cross.py` 双向锁定。

    返回 (clean, errors)：errors 非空时调用方必须拒绝保存、一个键都不写。
    """
    _require_core()          # 保持原前置：src 未在 sys.path 上时立刻报清楚
    # 本模块对 core 的导入**必须惰性**：app/config.py 负责把仓库 src 注入 sys.path，
    # 本模块若在导入期就 import core，就会依赖"谁先被导入"的脆弱顺序
    # （本文件模块 docstring 已把这条列为硬约束）。
    # ADR-3-lazy: 与 app_window 不同，本处**只能**函数内导入，不进模块顶层
    from monitor_tool.core.config_validate import clean_config_values
    return clean_config_values(raw, label_prefix="")


# --------------------------------------------------------------------------- #
# 写
# --------------------------------------------------------------------------- #
def write_config(template_path: str,
                 raw_values: dict[str, Any] | None,
                 raw_switches: dict[str, Any] | None,
                 allow_sheets: list[str],
                 expect_stamp: int | str | None = None) -> dict[str, Any]:
    """把配置写回汇总表。返回真实计数（更新/新增/开关），绝不臆造。

    写前三道闸：
      ① ``expect_stamp`` 与当前 mtime 不符 → StaleRead。拦的是"读了之后文件被别处
         改过、又拿旧值覆盖回去"——那会把用户在 WPS 里的改动**静默抹掉**。
      ② 字段/开关校验不过 → 返回 saved=False + errors，**一个键都不写**。
      ③ 文件被占用 → FileBusy（由 save_full_config 内部检查抛出）。
    """
    c = _require_core()
    from monitor_tool.core import config_io

    # ---- ① stamp 闸门：必校验，不存在"不校验"这条路径 ----
    # 【2026-10-06 · 审查#1 修复】此前是 `if expect_stamp is not None:`，于是
    # **调用方不传 stamp 时整段校验被跳过**、直接写入。那正是要禁止的状态：
    # "没传"从来不代表"无需校验"，只代表"调用方没读就写" —— 而这恰好是
    # 「用户在 WPS 里改了表、工具拿内存里的旧值覆盖回去」的数据丢失路径。
    # 现在 None 显式抛错（不 return、不静默跳过）：校验不可绕过。
    #
    # ⚠ 刻意**不接受"缺 stamp 就当新文件"的降级**：那等于把"绕过闸门"变成一条
    #   合法的调用方式，缺陷原样保留。
    if expect_stamp is None:
        raise MissingStamp(
            "保存请求缺少 stamp（配置快照标识）。为避免把您在 WPS/Excel 里的改动"
            "静默覆盖掉，本次保存已拒绝执行 —— 请先点「重新读取配置」再修改并保存。")
    now = _file_stamp(template_path)
    # expect_stamp 可能是 str（前端回传的字符串 stamp）或 int（旧调用方/测试直传数字），
    # 统一 int(str(...)) 兜住两种形态 —— 精度在字符串链路上是保真的。
    if now is None:
        # 取不到当前 mtime（文件已被移走/删除）时**不能**当成"一致"放行：
        # 放行等于在没有闸门的情况下写入，正是本闸要防的那件事。
        raise StaleRead(
            "汇总表已不在原路径（可能已被移动或删除），无法确认它是否被改动过。"
            "本次保存已中止 —— 请重新选择汇总表后重试。")
    # 非数字 stamp（空串/纯空白/乱码）必须转成 MissingStamp(400) 而不是让
    # `int()` 的 ValueError 冒成 500 —— 后者对调用方不可操作（他该做的是重读配置），
    # 且把"客户端没给出可比快照"伪装成服务端内部故障。
    try:
        _want = int(str(expect_stamp).strip())
    except (TypeError, ValueError):
        raise MissingStamp(
            "保存请求的 stamp 不是有效的配置快照标识，无法确认汇总表是否被改动过，"
            "已拒绝写入 —— 请先点「重新读取配置」再修改并保存。") from None
    if _want != int(now):
        raise StaleRead(
            "汇总表在读取之后已被改动（可能正在 WPS/Excel 中编辑或另存）。"
            "为避免把您的改动覆盖掉，本次保存已中止 —— 请点「重新读取配置」后再改。")

    values, v_err = clean_values(raw_values)
    # 【P1-2 配套 / S9 深化】读时已把密钥字段掩码（见 read_config 的 _mask），因此前端
    # "原样回传"带来的是 `abcd****` 而不是真值。直接写回会把客户的付费 API Key
    # **覆盖成掩码串**，且不可逆。故：密钥字段的回传值若**恰好等于旧值的掩码形态**
    # （`_is_mask_of`：结构化逐字符匹配，判据与读侧共用 `_mask_secret`），
    # 视为"用户未改动该字段"，从磁盘读回真值原样保留。
    #
    # ⚠ 修复前判据是 `"*" in v` —— 合法**本身含 `*`** 的新 API Key（`sk-ab*cd…`）
    # 会被误判为"未改动"而还原旧值：界面显示保存成功、实际**根本没换**（静默不生效）。
    #
    # 用户要清空某个 Key 仍然可行：提交空串（`_is_mask_of` 对空串恒 False，
    # 与"掩码对空值返回 ''"无歧义）。
    if values:
        _cur = _read_current_values(config_io, template_path)
        for f in _require_core()["fields"]:
            if not f.get("secret"):
                continue
            k = f["key"]
            if k not in values:
                continue
            if _is_mask_of(values.get(k), _cur.get(k, f["default"])):
                values[k] = _cur.get(k, f["default"])

    switches, s_err = clean_switches(raw_switches, allow_sheets)
    errors = v_err + s_err
    if errors:
        return {"saved": False, "errors": errors,
                "updated": 0, "appended": 0, "switchesWritten": 0}

    if not values and not switches:
        return {"saved": False, "errors": ["没有任何改动需要保存"],
                "updated": 0, "appended": 0, "switchesWritten": 0}

    label_map = {k: c["by_key"][k]["label"] for k in values if k in c["by_key"]}
    try:
        updated, appended, _rs, _rc = config_io.save_full_config(
            template_path, values, switches, label_map)
    except RuntimeError as exc:
        # save_full_config 的占用检查就是抛 RuntimeError
        raise FileBusy(str(exc)) from exc

    return {
        "saved": True,
        "errors": [],
        "updated": int(updated),
        "appended": int(appended),
        "switchesWritten": len(switches),
        "stamp": _stamp_of(template_path),
        "savedAt": datetime.datetime.now().isoformat(timespec="seconds"),
    }
