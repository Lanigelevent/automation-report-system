"""TM-01b 形态判据：抓「半参数化」——同一语义一边接了参数、一边仍写死字面量。

来源与边界
----------
2026-10-17 工程保障团队审计把三条判据分开：TM-01a 查"参数可达"（死参数）、
TM-19 查"零变更重跑不改分布"、**TM-01b 查"公式里还有同语义硬编码"**。
前者抓不到"参数可达但另一个同语义数仍写死"，后者也替代不了它 —— 互不覆盖。

四种形态（按可判据化的写法定名，不再照抄审计报告里只有编号没有定义的 A1/A2/A3/LIM）：

* **A1** 噪声下限：`RAND()*a-b` 的 `b` 是裸字面量；
* **A2** 噪声上限：同式的 `a` 是裸字面量；
* **A3** 限差：`ABS(x)>limit` 的 `limit` 是裸字面量，而 `x` 已经引用了参数；
* **LIM** 步长：`CEILING(x, step)` 的 `step` 是裸字面量。

实测形态（2026-12-01，两份都不入库）：

* `data/templates/模板.xlsm` 的 6 张 LET 表**全参数化**：
  `RAND()*(_xlpm.NoiseMax_mm-_xlpm.NoiseMin_mm)+_xlpm.NoiseMin_mm`、
  `CEILING(_xlpm.excess_mm,_xlpm.CorrectionStep_mm)` ⇒ 一条都不报；
* `data/fixtures/_测试基准/legacy_双偏移.xlsm`（专门保留的污染快照）四种全中：
  `RAND()*0.8-0.5`、`ABS(_xlpm.new)>9.6`、`CEILING((ABS(_xlpm.new)-9.6)/0.5,1)`。

两条实现纪律（来自 Cody 当年给的四个坑，写在这里防重踩）
------------------------------------------------------
1. **整段实参为单元**：必须先按括号深度把 LET 的每个实参整体切出来，再在实参内部匹配形态；
   不能拿整条公式做全局正则 —— 那会把"另一个绑定名里的数字"误当成本绑定的硬编码。
2. **`strip()`**：绑定名与实参两侧有空格（`_xlpm.step , 0.5`）是合法写法，不 strip 会漏。
3. 公式里**没有任何 `_xlpm.` 绑定**时返回空列表：那是"全硬编码"而不是"半参数化"，
   两者修法不同，不能混为一个结论（不许静默把"不适用"当成"通过"——调用方自己记 skipped）。
"""
from __future__ import annotations

import re

#: 绑定名：允许 `_mm` / `_hz` 等后缀，这是模板里真实存在的两种写法
_BIND_RE = re.compile(r"_xlpm\.([A-Za-z][A-Za-z0-9_]*)")

#: A1/A2：`RAND()*a-b`，两个数都是字面量（有 `_xlpm.` 就不算硬编码）
_RAND_RE = re.compile(r"RAND\s*\(\s*\)\s*\*\s*([0-9.]+)\s*-\s*([0-9.]+)")

#: A3：`ABS(x)>limit`（两侧允许空白，比较符也可能是 >=）
_LIMIT_RE = re.compile(r"ABS\s*\(([^()]*)\)\s*>=?\s*([0-9.]+)")

#: LIM：整段 `CEILING(...)`（不能只取到第一个 `)` —— 实参里嵌着 `ABS(...)`）
_CEIL_RE = re.compile(r"CEILING\s*\((.*)\)\s*$", re.S)


def _ceil_args(body: str) -> list[str]:
    """按括号深度切 `CEILING` 的实参（与 `let_arguments` 同口径：深度 0 的逗号才是边界）。"""
    out: list[str] = []
    depth = 0
    buf: list[str] = []
    for ch in body:
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            out.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf).strip())
    return out


def _lim_step(value: str) -> str | None:
    """找 CEILING 里**真正当步长用**的裸字面量，没有则返回 None。

    旧代写法 `CEILING((ABS(x)-9.6)/0.5,1)`：步长是 `/0.5`（第一实参里），
    第二实参的 `1` 是"向上取整倍数"，**不是步长** —— 报它就把用户指向了错误的数字。
    现代写法 `CEILING(_xlpm.excess_mm,_xlpm.CorrectionStep_mm)`：步长位引用参数 ⇒ 正常。

    【§496 修正】判"步长位已参数化"只能看**步长位本身**（第二实参），不能看整段 body。
    旧实现写成"body 里出现 `_xlpm.CorrectionStep` 就放过"，于是两族**半改形态被静默放过**：
    `CEILING((ABS(x)-9.6)/0.5,_xlpm.CorrectionStep_mm)`（第二实参接了参数、除数仍写死）与
    `CEILING(_xlpm.CorrectionStep_mm*2,0.5)`（参数在上限位、步长位仍是裸数）。
    而"同语义只改一处"正是 TM-01b 要抓的东西 ⇒ 先看除数写死，再判步长位。
    """
    m = _CEIL_RE.search(value)
    if not m:
        return None
    body = m.group(1)
    args = _ceil_args(body)
    step_slot = args[1] if len(args) >= 2 else body
    # ① 步长以除数形式写死（旧代把 /0.5 写在第一实参里）⇒ 无论第二实参是否接参数都算半改
    slash = re.search(r"/\s*([0-9.]+)", body)
    if slash:
        return slash.group(1)
    # ② 步长位本身引用了参数格 / `_xlpm.CorrectionStep` ⇒ 参数化正常，不报
    if _BIND_RE.search(step_slot) or "$I$" in step_slot:
        return None
    # ③ 步长位是裸字面量（整个位就是一个数；带符号也照原样报）
    bare = re.fullmatch(r"-?[0-9.]+", step_slot)
    return bare.group(0) if bare else None


def let_arguments(formula: str) -> list[tuple[str, str]]:
    """按括号深度切出 LET 的「绑定名 → 整段实参」，实参首尾 `strip()`。

    ⚠ 不用正则一把梭：LET 的实参里可能嵌 `IF(AND(...),...)`，逗号不是可靠边界；
    这里逐字符数括号深度，只在深度 0 的逗号/末尾处切段。
    """
    if not isinstance(formula, str) or "_xlpm." not in formula:
        return []
    start = formula.find("LET(")
    if start < 0:
        return []
    i = start + len("LET(")
    segments: list[str] = []
    depth = 0
    buf: list[str] = []
    while i < len(formula):
        ch = formula[i]
        if ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            if depth == 0:
                segments.append("".join(buf).strip())
                break
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            segments.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
        i += 1

    out: list[tuple[str, str]] = []
    for idx in range(0, len(segments) - 1, 2):
        name = segments[idx].strip()
        value = segments[idx + 1].strip()
        m = _BIND_RE.fullmatch(name)
        if m:
            out.append((m.group(1), value))
    return out


def half_parameterized(formula: str) -> list[str]:
    """返回命中的形态代码（`A1` / `A2` / `A3` / `LIM`），去重且按固定顺序。

    ⚠ 只看**绑定实参内部**，不做全公式正则（坑 #1）。
    """
    args = let_arguments(formula)
    if not args:
        return []
    hits: set[str] = set()
    for _name, value in args:
        m = _RAND_RE.search(value)
        if m:
            hits.add("A2")  # `*a` 的 a
            hits.add("A1")  # `-b` 的 b
        m = _LIMIT_RE.search(value)
        if m and _BIND_RE.search(m.group(1)):
            hits.add("A3")
        if _lim_step(value) is not None:
            hits.add("LIM")
    return [k for k in ("A1", "A2", "A3", "LIM") if k in hits]


def shape_message(formula: str, where: str = "") -> str:
    """给人话结论：点名形态与实际字面量，便于用户去改模板。"""
    shapes = half_parameterized(formula)
    if not shapes:
        return ""
    detail: list[str] = []
    for _name, value in let_arguments(formula):
        m = _RAND_RE.search(value)
        if m:
            detail.append("噪声 RAND()*%s-%s" % (m.group(1), m.group(2)))
        m = _LIMIT_RE.search(value)
        if m and _BIND_RE.search(m.group(1)):
            detail.append("限差 ABS(%s)>%s" % (m.group(1), m.group(2)))
        step = _lim_step(value)
        if step is not None:
            detail.append("步长 CEILING(...,/%s)" % step)
    prefix = ("%s：" % where) if where else ""
    return "%s半参数化（%s）—— %s" % (
        prefix, " / ".join(shapes), "；".join(dict.fromkeys(detail)))
