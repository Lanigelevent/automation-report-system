"""模板指纹**读取层**：COM 块规范化 + 单元格取值 + 两类指纹判定（§320 从 template_recog 下沉）。

为什么单独成模块
----------------
这一层是识别链最热的**只读**路径：一次运行里会被反复调用（定位配置表、歧义告警重扫、
数据表清单）。它有两个与业务判定无关的硬要求：

1. **COM 返回形状随区域尺寸变化**（单格是标量、1×N 是扁平、N×1 是列）⇒ 必须有一处
   权威规范化（:func:`_norm_com_block`），否则边界形态会静默读错行列；
2. **只读工作簿只能走 ``iter_rows``**（openpyxl 禁止随机的 ``.cell(r,c)``）⇒ 取值差异
   也必须收紧在一处（:func:`_make_cell_getter`）。

把这两件事与「谁是配置表 / 谁是天气表」的判定放在同一文件，会让识别层不断变胖
（§316/§318 两轮已把 ``template_recog`` 顶到预算上限）。本模块只依赖 ``ws``，**不依赖
``_iter_sheets``**，因此与工作簿枚举层没有环。

⚠ 分层纪律（别踩回去）
--------------------
``_is_config_sheet`` / ``_is_weather_sheet`` **留在 template_recog**，且必须在那里按
**模块名**调用本模块的 ``_config_hits`` / ``_weather_hits``。原因：既有判据通过
``monkeypatch.setattr(template_recog, "_config_hits", ...)`` 控制命中数；若把薄壳也搬走，
patch 打不中 ⇒ 判据会「照常绿但测的不是被测物」。
"""
from __future__ import annotations

from typing import Any

# 配置表强签名键（仅配置表含，监测表/天气表都不含；命中 ≥2 即判定为配置表）
# 两类并集：
#   · 通用强键（其它模板/未来版本可能带）：SILENT_MODE / GEN_PERIODS / GEN_DATE_LIST /
#     COL_CITY / COL_DATE / ENABLE_CAIYUN / 校验边界配置 / API启用开关
#   · 本工程模板 _WeatherConfig 实际存在的键（保证改名后仍有 ≥2 命中，不退化到脆弱回退）：
#     ENABLE_MONITOR_FILL 与 BATCH_* 系列（仅配置表 col A 含，监测表 col A 为测点编号，不会误命中）
_CONFIG_SIG = (
    "工作表自动新增数据开关", "SILENT_MODE", "GEN_PERIODS", "GEN_DATE_LIST",
    "COL_CITY", "COL_DATE", "ENABLE_CAIYUN", "校验边界配置", "API启用开关",
    "ENABLE_MONITOR_FILL", "BATCH_DISPLACEMENT_V", "BATCH_DISPLACEMENT_H",
    "BATCH_WATER_LEVEL", "BATCH_WEATHER",
)
# 天气表表头指纹关键词（行1 任意列命中 ≥2 即判定为天气表）
_WEATHER_HDR = ("天气", "气温", "城市", "降水量", "风速", "日照")


def _norm_com_block(block: Any, max_row: int, max_col: int) -> list[list] | None:
    """把 WPS COM ``Range.Value2`` 的返回**规范化成 rows×cols 矩阵**（纯函数，无 COM）。

    【2026-10-18 · 性能治理】为什么需要这一步：COM 对同一块区域的返回形状**随区域
    尺寸变化**，直接把 ``block`` 当二维数组用会在边界形态上静默读错行/列：

    | 区域形态 | COM 实际返回 | 本函数规范化 |
    |---|---|---|
    | 单格 1×1 | 标量（非 tuple） | ``[[值]]`` |
    | 1×N（单行） | 可能 ``((v1..vN),)``，也可能扁平 ``(v1..vN)`` | ``[[v1..vN]]`` |
    | N×1（单列） | 可能 ``((v1,),(v2,),…)``，也可能扁平 ``(v1..vN)`` | ``[[v1],…,[vN]]`` |
    | M×N | ``((…),…)`` | 原样转 list[list] |
    | 全空单格 | ``None`` | ``[[None]]`` |

    **无法判定时返回 None**，由调用方回退到逐格读——宁可慢，不可读错。
    这正是本仓反复吃过的亏（"验证对象选错 = 结论错"）在数据侧的对应形态：
    形状误判不会抛异常，只会让指纹悄悄少几条，最终表现为"配置表没识别到"。

    判别力自检：`tests/test_template_recog_bulk.py` 对每种形状逐条断言，
    并把"扁平单行当单列处理"等注入缺陷判红。
    """
    if block is None:
        # 单格空值与"整块读失败"在 COM 里都表现为 None：只认单格，其余交回逐格。
        return [[None]] if (max_row == 1 and max_col == 1) else None
    if not isinstance(block, (tuple, list)):
        return [[block]] if (max_row == 1 and max_col == 1) else None
    rows = list(block)
    if not rows:
        return None
    first = rows[0]
    if isinstance(first, (tuple, list)):
        # 标准二维（M×N 或 1×N 包一层）—— **必须校验尺寸**：
        # 实测 Tessa 2026-10-18 指出原实现直接 `list(r)`，于是 `(((1,2,3),), 3, 1)`
        # 会返回 `[[1,2,3]]`（声明 3×1 却得到 1×3）。而 `_col_a_sig` 只取第 1 列，
        # 结果是把一行横排误当一列竖排 ⇒ 指纹集合跑偏且**不抛异常**。
        # 尺寸不符一律返回 None，交回逐格读（宁可慢，不可读错）。
        if len(rows) != max_row:
            return None
        out = []
        for r in rows:
            if not isinstance(r, (tuple, list)):
                return None
            if len(r) != max_col:
                return None
            out.append(list(r))
        return out
    # 一维扁平：单行 N 列 或 单列 N 行 —— 只能靠**声明尺寸**区分，尺寸不符即放弃
    if max_row == 1 and len(rows) == max_col:
        return [rows]
    if max_col == 1 and len(rows) == max_row:
        return [[v] for v in rows]
    return None


def _read_com_block(ws: Any, max_row: int, max_col: int) -> list[list] | None:
    """一次 ``Range.Value2`` 把整块读回来（并发/异常一律返回 None 交回逐格读）。"""
    if max_row < 1 or max_col < 1:
        return None
    try:
        block = ws.Range(ws.Cells(1, 1), ws.Cells(max_row, max_col)).Value2
    except Exception:  # 批量读失败必须能无缝退回逐格读
        return None
    return _norm_com_block(block, max_row, max_col)


def _make_cell_getter(ws: Any, max_row: int, max_col: int):
    """返回 get(r, c) 单元格读取闭包，兼容 COM (.Cells) 与 openpyxl（含只读模式）。

    【2026-09-17 · #61】openpyxl 只读工作簿禁用随机 ``.cell(r,c)`` 访问，
    须改用 ``iter_rows`` 一次性拉成矩阵后按索引读。本闭包把后端差异收紧到一处，
    使识别层在只读模式下同样可用，且与普通模式字节等价。

    【2026-10-18 · 性能治理 P8-1】COM 分支改为**一次批量读**：本机实测
    「col A × 200 行 × 11 表」逐格读 **7.61s** → 批量读 **0.11s（69×）**，
    「行1 × 60 列 × 11 表」1.76s → 0.20s；两组签名集合与逐点值**完全相等**。
    该函数是识别层最热的只读路径（一次运行被调用 3 轮以上：定位配置表 +
    歧义告警重扫 + 数据表清单），故收益直接体现在总墙钟上。
    形状对不上时**回退逐格**（行为与改前逐字一致），优化失败只损失速度。
    """
    if hasattr(ws, "Cells"):  # WPS COM
        matrix = _read_com_block(ws, max_row, max_col)
        if matrix is not None:
            # 闭包捕获的变量不会被 mypy 做流式窄化（它不追踪 `is not None` 之后
            # 闭包体内的类型），故显式绑定一个已窄化的局部名，避免类型检查误报。
            # 行为零变更：mat 与 matrix 指向同一对象。
            mat = matrix

            def get_bulk(r, c):
                """从已批量取回的矩阵读第 r 行第 c 列（越界返回 None）。"""
                if 1 <= r <= len(mat):
                    row = mat[r - 1]
                    if 1 <= c <= len(row):
                        return row[c - 1]
                return None
            return get_bulk

        def get_xl(r, c):
            """批量读失败时的逐格兜底：`Cells(r, c).Value2`，异常一律 None。"""
            try:
                return ws.Cells(r, c).Value2
            except Exception:
                return None
        return get_xl
    # openpyxl（普通 / 只读）：iter_rows 拉矩阵（只读模式唯一可靠读法）
    matrix = [list(row) for row in ws.iter_rows(
        min_row=1, max_row=max_row, max_col=max_col, values_only=True)]
    def get(r, c):
        """从 `iter_rows` 拉好的矩阵读第 r 行第 c 列（越界返回 None）。"""
        row = matrix[r - 1] if 1 <= r <= len(matrix) else None
        if row is None:
            return None
        return row[c - 1] if 1 <= c <= len(row) else None
    return get


# ----------------------------- 单表指纹判定 -----------------------------

def _col_a_sig(ws: Any, cap: int = 200) -> set[str]:
    """返回 sheet col A 前 cap 行（去空白）的字符串集合。"""
    sig = set()
    get = _make_cell_getter(ws, cap, 1)
    for r in range(1, cap + 1):
        v = get(r, 1)
        if v is None:
            continue
        s = str(v).strip()
        if s:
            sig.add(s)
    return sig


def _config_hits(ws: Any) -> int:
    """返回该 sheet col A 命中配置表强签名键的数量（0 表示非配置表）。"""
    sig = _col_a_sig(ws)
    return sum(1 for k in _CONFIG_SIG if k in sig)


def _weather_hits(ws: Any) -> int:
    """返回该 sheet 行1表头命中天气关键词的数量（0 表示非天气表）。"""
    hits = 0
    get = _make_cell_getter(ws, 1, 60)
    for c in range(1, 61):
        v = get(1, c)
        if v is None:
            continue
        s = str(v)
        if any(k in s for k in _WEATHER_HDR):
            hits += 1
    return hits
