"""T2 阶段 1 A 层 · 切片①：Python 轨自算抽样的**可判定内核**（形态识别 + 求值 + 修正判定）。

为什么要有这个模块（2026-10-20）
--------------------------------
E1-b「**这一轮模板是否施加了修正**」在**回读侧已被证明不可判定**
（`core/limit_judge.py` 顶部第三段：模板的修正是**多对一映射** ⇒ 抽样与修正的
拆分信息在落盘时已丢失）⇒ 唯一本仓路径是 **"工具自己拥有抽样"**：
Python 侧自己求值模板的抽样公式 ⇒ 知道本次抽样 ⇒ 可**逐行精确**判定。

本模块提供那个"内核"，**但尚未接线**（阶段 1 的 B/C 层）：
  · `shape_signature` / `shape_id` / `classify` —— 形态识别；
    **不认识 ⇒ 拒绝**（返回 None），绝不"按相似猜一个"；
  · `evaluate` —— 按 **Excel 语义**求值抽样公式（``RAND()`` 由调用方注入）；
  · `deterministic_uniform` —— 确定性抽样（同一 seed/格 ⇒ 同一值 ⇒ 可复算）；
  · `correction_verdict` —— 从 LET 绑定的**实算值**判定"本行是否被修正"
    （E1-b 的可判定内核）。

形态来源（**真机实测**，不是推测）
----------------------------------
2026-10-20 只读实测（``tools/_scan_let_formulas.py --full``）：
  · 生产汇总表：12 条含 ``RAND()`` 的公式 ⇒ **3 种形态**
    （垂直位移 / 水平位移 / 坑外水位）；
  · 标准模板：1386 条 ⇒ **6 种形态**（墙身测斜 / 支撑轴力 / 墙顶水平位移 /
    墙顶垂直位移 / 地表垂直位移 / 坑外水位）。
⇒ 共 **9 种形态**，每种都是**单表达式** ⇒ 求值器是"按这 9 种形态的语义"的一套
   小解释器，**不是**通用公式引擎：函数子集固定（见 `_SUPPORTED_FUNCS`），
   超出子集 ⇒ 明确报错，不猜。

⚠ **默认关**：本模块**不接入**任何生产写值路径 ⇒ 现有行为零变化。
   启用前必须先过**真机对拍**（``tests/verify_sampling_eval.py``：
   同一公式、同一输入，WPS 算出的值必须与本模块算出的值一致）。

📌 **Excel 语义的单一真源就在本模块**（``excel_round`` / ``excel_ceiling`` /
   ``excel_sign``）⇒ ``core/limit_judge.py`` 已改为**导入**这里（2026-10-20）。
   此前两处各有一份实现且口径不同（那边无 15 位有效数字规整、``CEILING`` 还带
   ``-1e-9`` 保护）⇒ 同一语义两处实现 ⇒ 已收敛；影响面已量化：真实落盘件
   逐行对比**结论零差异**（标准模板 286 行全自洽）。本模块按
   **Excel 原始语义**实现（无 epsilon），两者的差异**只在这一处**，
   其余函数语义完全一致。
"""

from __future__ import annotations

from monitor_tool.core.sampling_eval import (
    CorrectionInfo as CorrectionInfo,
)
from monitor_tool.core.sampling_eval import (
    EvalContext as EvalContext,
)
from monitor_tool.core.sampling_eval import (
    EvalResult as EvalResult,
)
from monitor_tool.core.sampling_eval import (
    excel_ceiling as excel_ceiling,
)
from monitor_tool.core.sampling_eval import (
    excel_round as excel_round,
)
from monitor_tool.core.sampling_eval import (
    excel_sign as excel_sign,
)
from monitor_tool.core.sampling_parser import (
    ExcelError as ExcelError,
)
from monitor_tool.core.sampling_parser import (
    UnsupportedShape as UnsupportedShape,
)
from monitor_tool.core.sampling_parser import (
    cell_addr as cell_addr,
)
from monitor_tool.core.sampling_parser import (
    parse_ref as parse_ref,
)
from monitor_tool.core.sampling_shape import (
    KNOWN_SHAPES as KNOWN_SHAPES,
)
from monitor_tool.core.sampling_shape import (
    classify as classify,
)
from monitor_tool.core.sampling_shape import (
    correction_verdict as correction_verdict,
)
from monitor_tool.core.sampling_shape import (
    deterministic_uniform as deterministic_uniform,
)
from monitor_tool.core.sampling_shape import (
    evaluate as evaluate,
)
from monitor_tool.core.sampling_shape import (
    extract_refs as extract_refs,
)
from monitor_tool.core.sampling_shape import (
    shape_id as shape_id,
)
from monitor_tool.core.sampling_shape import (
    shape_signature as shape_signature,
)
from monitor_tool.core.sampling_shape import (
    uncorrected_value as uncorrected_value,
)
