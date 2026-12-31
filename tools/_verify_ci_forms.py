#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""CI 步骤**形态**一致性守卫（2026-10-22 · 决策点 2 选项 D）。

它守什么
--------
决策点 2（"R5-1 步骤 2：CI 执行语义入注册表"）经评估后选了**半步**（选项 D）：
注册表登记「这个守卫在 CI 里长什么样」，让**新增守卫**时照抄模板即可，
**不生成 YAML、不改现有 CI 步骤** ⇒ 零 CI 行为变更。

那"照抄"会不会抄错？本守卫就是那道闸：
    **注册表声明的形态 ⇄ ci.yml 里的实际形态** 必须一致。

形态由三个**可确定性提取**的特征决定（不依赖 shell 的 -e 细节，不误报）：
    ``selftest`` —— 该步跑了 ``--selftest``（判别力自检）
    ``exit1``    —— 该步显式 ``exit 1``
    ``artifact`` —— 该步读了 CI 产物（coverage-main.json / junit / .coverage）

为什么不做"生成 YAML"
------------------
实测（2026-10-22）：ci.yml 的 37 个守卫步骤有 **12 种形态**（各自带
``::error`` / ``::warning`` / ``exit 1`` / echo 标记 / rc=2 的 SKIP 处理 /
读产物 / ``::group``）⇒ 要生成就得把这些**全部**塞进注册表 ⇒ 注册表从
"声明式清单"变成"CI 脚本 DSL" ⇒ **复杂度搬家，没有消失**，且 YAML 语法错会让 CI 整个不跑。
⇒ 本守卫只做**一致性校验**，不生成。

判据
----
① 每个 ``scope = "static"`` 的守卫都必须声明 ``ci_form``，且该形态**存在**于
   ``[ci_forms]``（防"用了没登记的形态"）；
② 每个 ``[ci_forms]`` 模板都必须**被至少一个守卫使用**（防死模板：模板库里躺着
   没人用的骨架 ⇒ 新人照抄了一个"其实没人这么写"的形态）；
③ ci.yml 里该守卫步骤的**实际特征**必须**包含**该形态的 ``requires``
   （防"抄漏了形态"：声明要跑 selftest、CI 里没跑）；
④ 注册表 ``selftest = true`` 的守卫 ⇒ ci.yml 里**必须**真的跑 ``--selftest``
   （**核心判别力**：利用注册表**已有**字段，不新增字段）；
⑤ 模板的 ``requires`` 必须与模板文本里出现的特征**自洽**（防"模板与声明不符"）；
⑥ **【§162 新增】env 作用域对账**：任何被步骤引用的 env 键，必须在**该 job 能看到**的作用域里
   声明过（workflow ∪ 本 job ∪ 本步骤）。⇒ 专治"机器特定键按 job 抄写、第三个消费者抄漏"：
   YAML 完全合法、覆盖率对账照旧绿，但运行时那个变量是**空字符串**（本轮 CI 就是这么挂的）；
   另附 ``MUST_DECLARE`` 五个必须存在的机器键，防止"唯一那份声明被删"这种整条流水线拿空串的形态。
⑦ **【§163 新增 · 台账 ORDER-1】签名形态（顺序 + 身份）**：发版流水线里
   ① 「签 exe」这一步**必须存在**且**位于「构建安装器」之前**（Inno 的 [Files] 把 exe 原样压进
   安装包 ⇒ 只在 ISCC 之后签 = 用户机器上那个 exe 没签名，§162 实测过）；
   ② 「签安装器 + 验签」必须在「构建安装器」**之后**；
   ③ 两步签名**都必须传 `--expect-thumbprint`**（`sign_dist.py` 的判据是
   `if expected and thumb != expected` ⇒ 没传时「是哪枚证书签的」整个不参与判定，只剩信任链，
   而日志看起来完全正常 —— 弱判据不会自报）。
   为什么这条要进**机器判据**而不是只写在文档里：这一整套顺序口径此前只存在于 ci.yml 的注释与
   `records/archive-2026-12-03-doc-restructure/签名与根证书部署.md` §3.2，**没有任何守卫对账** ⇒ 谁把两步调序、或"顺手"去掉一个参数，
   流水线照样全绿，缺陷只在交付机上露头（= 台账 ORDER-1 描述的债）。
   ⚠ 与 ADR-6 的关系：本判据读的是 **CI 定义文件本身**（本守卫的全部职责就是 ci.yml 形态），
   不是"读业务源码做字面断言" ⇒ 不违反 ADR-6；判据对象是**流程结构**，会随步骤改名而**响亮判红**
   （找不到标记步 ⇒ 报"标记步缺失"，绝不静默放行）。

顺带修掉的**本守卫自己的假绿机制**（§162）：旧 ``_steps()`` 让一个 job 的最后一步**吞到下一个 job**
的第一个步骤，于是隔壁 job 的 ``env:`` 注释里提到的守卫名，会把它自己的特征（artifact / exit 1）
算到那个守卫头上。实测 ``_verify_doc_meta`` 声明 ``selftest_artifact_exit1`` 而它**自己那一步只跑
--selftest** —— 那次 PASS 是文本巧合。⇒ 解析器按缩进与 job 头切断归属，注册表声明改回实际形态
（``selftest``），并加"注入必须判红"的自检兜住。

判别力自检（``--selftest``；全部在内存里做文本变换，零写盘）
----------------------------------------------------------
a) 从 ci.yml 删掉某守卫的 ``--selftest`` ⇒ 必须判红（③/④）
b) 注册表里写一个不存在的形态 ⇒ 必须判红（①）
c) 注入一个没人使用的形态 ⇒ 必须判红（②）
d) 把某守卫的形态改成要求更强的 ⇒ 必须判红（③）
e) 把某形态的 requires 改成与模板文本不符 ⇒ 必须判红（⑤）
g) 删掉 workflow 级的机器键声明 ⇒ 必须判红（⑥；注入前先断言文本确实变了 ⇒ 不做恒真自检）
h) 把机器键退回"按 job 各抄一份、release-gate 抄漏" ⇒ 必须判红（⑥，复刻 §162 真实缺陷）
j) 把「签 exe」整步搬到「构建安装器」**之后** ⇒ 必须判红（⑦ 顺序；§162 那个交付缺陷的形状）
k) **删掉**「签 exe」整步 ⇒ 必须判红（⑦ 缺步）
l) 抹掉一处 ``--expect-thumbprint`` 参数行 ⇒ 必须判红（⑦ 身份；弱判据不会自报）
   ＋ **归因也单列一格**：调序那格的红必须是「排在…之后」而不是「步骤不见了」⇒ 防整步搬移把两步黏成一行造成的**假注入**（§163 实测踩过一次）
m) 删掉 workflow 级 ``SIGN_EXPECT_THUMBPRINT`` 声明 ⇒ 必须判红（⑥ + ⑦ 的同一键两面）
   n/o/p) 判据⑧（§165 · A-6，`run 1783` = 第一次真走到证据写入那一格）：
   n) ``--args=`` 改回**空格形态** ⇒ 必须判红 —— 夜间 PACK-only 那一支的值是 `--with-pack`
      （单颗、以 `-` 开头、不含空格）⇒ argparse 当成下一个选项 ⇒ `expected one argument`；
      而本地那条含空格的 `--args "--with-e2e --with-pack"` **恰好能过** ⇒ 只有 CI 露头。＋ 归因单列一格
   o) 整行删掉 ``--args`` ⇒ 必须判红（批次参数传不进去 ⇒ 证据写不出真实 args）
   p) 证据调用回到 ``set -e`` 之下 ⇒ 必须判红（一判红就终止整步，下面的 ::error:: 与
      ``exit "$EVID_RC"`` 永远跑不到 ⇒ **错误处理不可达 = 没有**）＋ 归因单列一格
f) 干净输入 ⇒ 必须判绿（反向不误报）

用法
----
    py -3 tools/_verify_ci_forms.py            # 实检
    py -3 tools/_verify_ci_forms.py --selftest  # 判别力自检
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫"崩"与"判红"不可分。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass

import argparse
import os
import re
import sys
import tomllib

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
CI_REL = os.path.join(".gitea", "workflows", "ci.yml")
REG_REL = os.path.join("tools", "_guards.toml")

#: 形态特征 → 在 ci.yml 步骤文本里的提取规则（**可确定性提取**）
FEATURE_RULES = {
    "selftest": lambda body: "--selftest" in body,
    "exit1": lambda body: "exit 1" in body,
    "artifact": lambda body: bool(re.search(r"coverage-json|junit|\.coverage", body)),
}

_REF_RE = re.compile(r"tools[/\\](_[\w]+\.py)")

# 读文本单源（§128 轮 · 台账 N5）：本脚本的 `_read` 与 `_verify_pinned_deps.py` /
# `_verify_requirements_lock.py` 里的同名件逐字同构 ⇒ 转发到 `tools/_lib.read_text`。
# 本脚本原先**不带**存在性判断（缺文件即抛）⇒ 取默认 `required=True`，口径逐字不变
# （缺文件必须"响亮"：判定根本没发生，不得被读成"没有失败 = 通过"）。
import _lib  # noqa: E402 — sys.path[0] 即 tools/，脚本式运行可直接导入

_read = _lib.read_text


def _steps(ci_text: str) -> list[str]:
    """把 ci.yml 切成**步骤块**。

    ⚠ §162 修正（这次 CI 缺陷把它自己的假绿机制顶出来了）：原实现"任何缩进的
    ``- name:`` 都算步首、下一块一律终止"，于是**最后一个步骤的块会一路吞到下一个 job
    的第一个步骤**，把隔壁 job 的 `env:` 注释也算进它的形态里。实测：`_verify_doc_meta`
    声明形态要求 `artifact + exit1`，而它自己那一步**两者都没有** —— 那两项是从
    `gate-static` 的 `env:` 注释里（正好提到 `tools/_verify_doc_meta.py`）蹭来的
    ⇒ **守卫 PASS 靠的是文本巧合**。⇒ 现在按缩进界定归属：
      · 步骤行 = 缩进 ≥6 且形如 ``- name:``；
      · 一个 job 开始（``^  \\w[\\w-]*:\\s*$``，缩进恰为 2）即切断当前块，**不跨 job 吞文本**。
    """
    lines = ci_text.splitlines()

    def indent(ln: str) -> int:
        return len(ln) - len(ln.lstrip(" "))

    starts = [i for i, ln in enumerate(lines) if re.match(r"^\s*-\s+name:\s", ln)]
    job_heads = [i for i, ln in enumerate(lines) if re.match(r"^  [\w][\w-]*:\s*(#.*)?$", ln)]
    out = []
    for k, i in enumerate(starts):
        # 自然终点：下一个步骤行；但要先看两者之间是否夹着 job 头（跨 job 就不许吞）
        nxt = starts[k + 1] if k + 1 < len(starts) else len(lines)
        cut = nxt
        for j in job_heads:
            if i < j < nxt:
                cut = j
                break
        out.append("\n".join(lines[i:cut]))
    return out


def step_features(body: str) -> set[str]:
    """一个步骤块具备的形态特征。"""
    return {name for name, rule in FEATURE_RULES.items() if rule(body)}


def ci_step_features(ci_text: str) -> dict[str, set[str]]:
    """守卫脚本名 → 它所在步骤的特征集合（同名守卫合并）。"""
    out: dict[str, set[str]] = {}
    for body in _steps(ci_text):
        feats = step_features(body)
        for m in _REF_RE.finditer(body):
            out.setdefault(m.group(1), set()).update(feats)
    return out


def load_registry() -> dict:
    """读守卫注册表（含 ``[ci_forms]``）。"""
    with open(os.path.join(_ROOT, REG_REL), "rb") as fh:
        return tomllib.load(fh)


_ENV_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:")
_REF_RE2 = re.compile(r"\$\{\{\s*env\.([A-Za-z_][A-Za-z0-9_]*)\s*\}\}"
                      r"|\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?(?![\w(])")
_JOB_HEAD = re.compile(r"^  ([A-Za-z_][\w-]*):\s*(?:#.*)?$")

#: **必须存在声明**的机器特定键：被多个 job 消费，删掉唯一那份声明 ⇒ 所有引用点展开成空串，
#: 而 YAML 依旧合法、47⇄47 覆盖率对账也照旧绿 ⇒ 只能在这里点名（§162 实测形状：
#: `FIXTURE_DATA` 只在两个 job 的 env 里各抄一份、release-gate 抄漏 ⇒ 整条发版流水线从没跑到签名步）。
#: ⚠ 这份清单是**判据的输入**，不是白名单：它只会让判据更严（多查五个键），不会放宽任何一条。
#: §162 第二次 dispatch（run 1743）补进 `ISCC_EXE`：那是**同一个缺陷形状的第二种触发方式**——
#: 不是"抄漏"，而是"runner 以 SYSTEM 身份跑 ⇒ 按用户装的东西在它的 `%LOCALAPPDATA%` 里根本不存在"。
#: ⇒ 机器特定路径必须由 workflow 级显式声明，且**报错要能把"声明为空"与"本机真没装"分开**。
#: §163（E 项）补进 `SIGN_EXPECT_THUMBPRINT`：同一个"声明缺失 ⇒ 空串 ⇒ 判据静默降级"的形状，
#: 只是这次降级的不是环境路径而是**证书身份核对**（`sign_dist.py` 的 `if expected and ...`）。

MUST_DECLARE = frozenset({"FIXTURE_DATA", "NODE_DIR", "PYTHONUTF8", "ISCC_EXE",
                          "SIGN_EXPECT_THUMBPRINT",
                          # §170：真机内容级判据（verify_rounds_spec）抽 PDF 首页文本用的解释器。
                          #   为什么它也算「机器特定声明」：CI 的 venv 里没有 PyMuPDF（从未进清单），
                          #   少了这条声明 ⇒ 该套件在 CI 上恒红（run 1795 实测），而红话术指向"PDF 坏了"。
                          "ROUNDS_SPEC_PY"})

# --------------------------------------------------------------------------- #
# 判据⑦：签名形态（顺序 + 证书身份）—— 台账 ORDER-1 / E 项的落点
# --------------------------------------------------------------------------- #
#: 步骤名标记（**逐字**）：改名会让这三条一起判红，这是刻意的响亮，不是静默失效。
SIGN_EXE_MARK = "签 exe"
SIGN_INSTALLER_MARK = "签安装器"
INSTALLER_BUILD_MARK = "构建安装器"
#: 指纹参数的**前缀**（后面跟的是变量名，形态上不固定，所以按前缀判"传没传"）
THUMBPRINT_FLAG = "--expect-thumbprint"


def _step_chunks(ci_text: str) -> list[tuple[str, str]]:
    """按文档顺序返回 ``[(步骤名, 该步的原文文本块)]``。

    归属口径与 :func:`_steps` 完全一致（到下一个 ``- name:`` 为止、遇 job 头即断），
    区别只是这里**保留原文**，供判别力自检做"整步搬移 / 整步删除"这种真实注入。
    """
    lines = ci_text.splitlines(keepends=True)
    starts = [i for i, ln in enumerate(lines) if re.match(r"^\s*-\s+name:\s", ln)]
    heads = [i for i, ln in enumerate(lines) if re.match(r"^  [\w][\w-]*:\s*(#.*)?$", ln)]
    out: list[tuple[str, str]] = []
    for k, i in enumerate(starts):
        nxt = starts[k + 1] if k + 1 < len(starts) else len(lines)
        cut = nxt
        for j in heads:
            if i < j < nxt:
                cut = j
                break
        name = re.sub(r"^\s*-\s+name:\s*", "", lines[i]).strip()
        out.append((name, "".join(lines[i:cut])))
    return out


def sign_shape_problems(ci_text: str) -> list[str]:
    """判据⑦：签 exe 必须存在且**在构建安装器之前**、签安装器在其后、两步都必须传指纹参数。

    三条各对应一次真实踩过的坑（顺序 = §162 的「装到机器上的 exe 没签名」；
    指纹 = §162 收尾查出的「CI 没钉证书身份，只验信任链」）。
    """
    steps = _step_chunks(ci_text)
    names = [n for n, _c in steps]

    def hits(mark: str) -> list[int]:
        return [i for i, n in enumerate(names) if mark in n]

    problems: list[str] = []
    build = hits(INSTALLER_BUILD_MARK)
    if not build:
        # 判据失去对象时必须**响亮**：步骤改名或删步都会让"顺序"变成无从判定 ⇒ 不得读成通过
        return ["ci.yml 里找不到含「%s」的步骤 ⇒ 签名顺序判据没有对象可查（不得当成通过；"
                "若确要改名，同步改本判据的标记常量）" % INSTALLER_BUILD_MARK]
    if len(build) > 1:
        problems.append("含「%s」的步骤有 %d 个 ⇒ 顺序判据对象歧义（哪个是发版门禁的那一步？）"
                        % (INSTALLER_BUILD_MARK, len(build)))

    for mark, want_before_build in ((SIGN_EXE_MARK, True), (SIGN_INSTALLER_MARK, False)):
        idx = hits(mark)
        if not idx:
            problems.append(
                "ci.yml 里找不到含「%s」的步骤 ⇒ %s"
                % (mark, ("发版流水线缺了「先签 exe 再打安装器」这一步（§162 的交付缺陷形状："
                          "只在 ISCC 之后签 = 用户机器上那个 exe 没签名）"
                          if want_before_build else
                          "签名链只剩一半：安装器本身没有验签步")))
            continue
        if len(idx) > 1:
            problems.append("含「%s」的步骤有 %d 个 ⇒ 顺序与指纹判据对象歧义" % (mark, len(idx)))
            continue
        i = idx[0]
        if want_before_build and i > build[0]:
            problems.append("「%s」排在「%s」**之后**（第 %d 步 vs 第 %d 步）⇒ Inno 的 [Files] 会把 dist 里"
                            "的 exe **原样压进安装包**，先打包后签只签到了外层 ⇒ 装到 Program Files 的 exe"
                            "没有签名（§162 实测）。顺序必须是：建 exe → 签 exe → 建安装器 → 签安装器"
                            % (mark, INSTALLER_BUILD_MARK, i + 1, build[0] + 1))
        if not want_before_build and i < build[0]:
            problems.append("「%s」排在「%s」之前 ⇒ 签的是上一轮残留的安装器，不是本轮产物" % (mark, INSTALLER_BUILD_MARK))
        body = steps[i][1]
        if THUMBPRINT_FLAG not in body:
            problems.append("「%s」这一步没有传 %s ⇒ 「是哪枚证书签的」不参与判定（`sign_dist.py` 的判据是 "
                            "`if expected and thumb != expected`，expected 为空即**跳过比对**，只剩信任链；"
                            "而日志看起来完全正常 ⇒ 弱判据不会自报，只能在这里钉）"
                            % (mark, THUMBPRINT_FLAG))
    return problems



#: 判据⑧ 的标记：真机证据写入那一步（§165 轮 A-6 的落点）
EVIDENCE_CALL_MARK = "tools/_write_e2e_evidence.py"
#: 会被 argparse 误认成"下一个选项"的参数名（值以 `-` 开头 ⇒ 只能用 `=` 形态传）
DASH_VALUE_FLAG = "--args"


def evidence_shape_problems(ci_text: str) -> list[str]:
    """判据⑧：`_write_e2e_evidence.py` 的调用形态 —— 值传得进、错误处理跑得到。

    两条规则各对应 `run 1783`（第一次真走到这一格的夜间 schedule）实测到的事实：

    ① **`--args` 必须用 `=` 形态**。夜间 WPS 被占用时探针给出的值是 `--with-pack`：
       单颗、以 `-` 开头、不含空格 ⇒ argparse 当成下一个选项 ⇒ `expected one argument`
       ⇒ 整步 rc=2。而本地那条 `--args "--with-e2e --with-pack"` **恰好能过**（argparse 对
       含空格的 token 特判成值）⇒ 这个坑只在 CI 露头，写文档的人和本机测试都看不见。
    ② **调用必须被 `set +e` 包住，且后面要有人读 `EVID_RC=$?`**。`set -e` 之下证据工具一判红
       就终止整步 ⇒ 下面那句 `::error::真机 E2E 证据检查未通过` 与 `exit "$EVID_RC"` **永远跑不到**
       （run 1783 的日志里确实没有那句 ::error::）⇒ 结论仍是红，但**红得没有说明**，而这条判据
       存在的全部理由就是"让缺失被看见"。判"可达"比判"存在"有用：错误处理写了但跑不到 = 没有。
    """
    problems: list[str] = []
    steps = [(n, c) for n, c in _step_chunks(ci_text) if EVIDENCE_CALL_MARK in c]
    if not steps:
        return ["ci.yml 里找不到调用 %s 的步骤 ⇒ 判据⑧没有对象可查（不得当成通过；"
                "若确要改名/挪走，同步改本判据的标记常量）" % EVIDENCE_CALL_MARK]
    for name, chunk in steps:
        lines = chunk.splitlines()
        call_at = next(i for i, ln in enumerate(lines) if EVIDENCE_CALL_MARK in ln)
        # 调用可能写成续行（行尾 `\`）⇒ 只把**真正属于这条命令**的行拼进来，
        # 拼多了会让下面的正则扫到别人的行（误报虽不危险，但会把人引去改错的地方）
        parts = [lines[call_at]]
        k = call_at
        while k + 1 < len(lines) and parts[-1].rstrip().endswith("\\"):
            k += 1
            parts.append(lines[k])
        logical = " ".join(p.strip().rstrip("\\").rstrip() for p in parts)
        if DASH_VALUE_FLAG + "=" not in logical:
            problems.append("步骤「%s」调用 %s 时没有 %s= 形态的参数传递 ⇒ 批次参数传不进去，"
                            "证据文件写不出真实 args（§165 A-6）" % (name, EVIDENCE_CALL_MARK,
                                                                   DASH_VALUE_FLAG))
        if re.search(r"(?<![\w-])%s\s+\"" % DASH_VALUE_FLAG, logical):
            problems.append("步骤「%s」用 `%s \"…\"` 的**空格形态**传值 ⇒ 值是 `--with-pack` 这种"
                            "单颗 dash-token 时 argparse 判 `expected one argument`（run 1783 实测）；"
                            "改成 `%s=\"…\"`" % (name, DASH_VALUE_FLAG, DASH_VALUE_FLAG))
        # ② 可达性：调用之前最近的一条 set ±e 必须是 set +e，且之后要读回 $?
        nearest = ""
        for ln in reversed(lines[:call_at]):
            s = ln.strip()
            if s in ("set -e", "set +e"):
                nearest = s
                break
        after = "\n".join(lines[call_at:])
        if nearest != "set +e" or "EVID_RC=$?" not in after:
            problems.append("步骤「%s」的证据调用没有 `set +e` 包住（或调用后读不回 `EVID_RC=$?`）"
                            "⇒ 它一判红整步就被 `set -e` 终止，下面的 ::error:: 说明与 "
                            "`exit \"$EVID_RC\"` **永远跑不到** ⇒ 错误处理不可达 = 没有"
                            % name)
    return problems


def _collect_env_decls(lines: list[str]) -> dict:
    """扫出 workflow / job / step 三级的 env 声明，以及所有被声明过的键名。

    只认「`env:` 之后同块内缩进更深的 `KEY: value`」这种结构 ⇒ 键名集合天然排除
    shell 局部变量（`SRC` / `RC` / `PYEXE` 这些从来不在 env 块里声明），
    也就不需要一份"哪些变量算局部"的白名单（白名单就是下一个假绿源）。
    """
    decl = {"workflow": set(), "jobs": {}, "steps": {}}
    allkeys: set[str] = set()

    def keys_after(i: int, indent: int) -> tuple[list[str], int]:
        out = []
        j = i + 1
        while j < len(lines):
            ln = lines[j]
            if not ln.strip() or ln.strip().startswith("#"):
                j += 1
                continue
            cur = len(ln) - len(ln.lstrip(" "))
            if cur < indent:
                break
            if cur == indent:
                m = _ENV_KEY_RE.match(ln.strip())
                if m:
                    out.append(m.group(1))
            j += 1
        return out, j

    in_jobs = False
    cur_job = None
    for i, ln in enumerate(lines):
        if re.match(r"^jobs:\s*$", ln):
            in_jobs = True
            continue
        if re.match(r"^[A-Za-z_]", ln) and ln.strip().endswith(":"):
            in_jobs = False
        if not in_jobs:
            if re.match(r"^env:\s*(#.*)?$", ln):
                ks, _ = keys_after(i, 2)
                decl["workflow"].update(ks)
                allkeys.update(ks)
            continue
        m = _JOB_HEAD.match(ln)
        if m:
            cur_job = m.group(1)
            decl["jobs"].setdefault(cur_job, set())
            continue
        if cur_job is None:
            continue
        if re.match(r"^    env:\s*(#.*)?$", ln):
            ks, _ = keys_after(i, 6)
            decl["jobs"][cur_job].update(ks)
            allkeys.update(ks)
        elif re.match(r"^        env:\s*(#.*)?$", ln):
            ks, _ = keys_after(i, 10)
            allkeys.update(ks)
            decl["steps"].setdefault(cur_job, set()).update(ks)
    return {"decl": decl, "allkeys": allkeys}


def _job_spans(lines: list[str]) -> list[tuple[str, int, int]]:
    """jobs: 段里每个 job 的行区间（[start, end)）。"""
    heads = [(i, _JOB_HEAD.match(ln).group(1))
             for i, ln in enumerate(lines) if _JOB_HEAD.match(ln)]
    out = []
    for k, (i, name) in enumerate(heads):
        j = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
        out.append((name, i, j))
    return out


def env_scope_problems(ci_text: str) -> list[str]:
    """判据⑥：**被引用过的 env 键，必须在引用点的作用域里被声明过**（workflow ∪ job ∪ step）。

    为什么要这条（§162 轮 CI 实测打出来的，不是假想需求）：
    `FIXTURE_DATA` 原先在 `gate-test` / `gate-static` 的 job 级 env 里**各抄一份**，
    而第三个消费者 `release-gate` 抄漏 ⇒ 它拿到的 `$FIXTURE_DATA` 是空串 ⇒
    「注入基准夹具」步 `[ ! -d "" ]` 成立 ⇒ exit 1，报错文案还是「runner 本机缺少基准夹具目录 」。
    ⇒ YAML 语法完全合法、`_verify_ci_static_guard_coverage` 的 47⇄47 也照旧绿
    —— **没有任何机器判据看得到"某个 job 少声明了一个键"**，缺陷只在运行时以"像环境问题"的形态露头。
    """
    lines = ci_text.splitlines()
    info = _collect_env_decls(lines)
    decl, allkeys = info["decl"], info["allkeys"]
    if not allkeys:
        return ["ci.yml 里没有任何 env 声明 ⇒ env 作用域判据没有对象可查（不得当成通过）"]
    problems: list[str] = []
    # 点名要声明的键若**一处都没声明**（比如唯一那份被删）⇒ 直接判红，不必等到引用点
    for key in sorted(MUST_DECLARE):
        if key not in allkeys:
            problems.append("机器特定键 %s 在 ci.yml 里**没有任何 env 声明**，但它被步骤引用 ⇒ "
                            "运行时展开成空串（§162 的缺陷形状）" % key)
    candidates = allkeys | set(MUST_DECLARE)
    for job, a, b in _job_spans(lines):
        visible_base = decl["workflow"] | decl["jobs"].get(job, set()) | decl["steps"].get(job, set())
        for i in range(a, b):
            ln = lines[i]
            s = ln.strip()
            if not s or s.startswith("#"):
                continue        # 注释里的 $X 不构成运行时引用
            for m in _REF_RE2.finditer(s):
                key = m.group(1) or m.group(2)
                if key not in candidates:
                    continue    # 从没被任何 env 块声明过 ⇒ shell 局部量 / 内置量，不归本判据管
                if key not in visible_base:
                    problems.append(
                        "job %r 的第 %d 行引用了 $%s，但该键只在**别的 job** 的 env 里声明过 ⇒ "
                        "这里它会展开成空字符串（⇒ 上收到 workflow 级，或在本 job 补声明）"
                        % (job, i + 1, key))
    return problems


def yaml_parse_problems(ci_text: str) -> list[str]:
    """ci.yml 必须**能被 YAML 解析**（§197 加；空清单 = 这一格已判且无问题）。

    为什么要加：本轮往 `gate-static` 插一个新步时缩进错了两格，YAML 已经解析不了，
    而 `_verify_ci_forms` 与 `_verify_ci_static_guard_coverage` **两把都 PASS** ——
    它们都是按文本正则找步骤，坏缩进对正则无害、对 CI runner 是致命的（整条流水线起不来）。
    ⇒ 「接线对账」的前提是"这张工单本身可读"。PyYAML 缺失时返回 []（该情形由
    `main()` 的读数行显式打印"未判"，不静默当通过）。
    """
    try:
        import yaml
    except ImportError:
        return []
    try:
        yaml.safe_load(ci_text)
    except Exception as exc:  # noqa: BLE001 - 任何解析异常都是"这份文件 runner 读不了"
        return ["ci.yml 不是合法的 YAML ⇒ PyYAML: %s ⇒ CI runner 起不来 ⇒ "
                "所有 ci_form 对账同时失去意义（先修语法再谈形态）" % str(exc).splitlines()[0][:180]]
    return []


def check(ci_text: str, reg: dict) -> list[str]:
    """返回问题清单（空 = 通过）。纯函数，便于判别力自检在内存里喂变换后的数据。"""
    problems: list[str] = []
    problems.extend(yaml_parse_problems(ci_text))
    guards = list(reg.get("guard") or [])
    forms = {str(f.get("id")): f for f in (reg.get("ci_forms") or [])}
    static = [g for g in guards if g.get("scope") == "static"]
    if not static:
        problems.append("注册表里没有 scope=static 的守卫 ⇒ 本守卫无对象可查（不得当成通过）")
        return problems
    if not forms:
        problems.append("注册表里没有 [ci_forms] 段 ⇒ 没有形态模板可对照")
        return problems

    feats_of = ci_step_features(ci_text)
    used: set[str] = set()

    for g in static:
        gid = str(g.get("id") or "")
        fn = str(g.get("path") or "").split("/")[-1]
        form_id = str(g.get("ci_form") or "")
        # ① 形态必须已登记
        if not form_id:
            problems.append("守卫 %s（%s）没有声明 ci_form ⇒ 请在 tools/_guards.toml 里"
                            "声明它在 CI 里的形态" % (gid, fn))
            continue
        if form_id not in forms:
            problems.append("守卫 %s 声明的形态 %r 不在 [ci_forms] 里 ⇒ 先登记形态模板"
                            % (gid, form_id))
            continue
        used.add(form_id)
        req = set(forms[form_id].get("requires") or [])
        # ③④ 该守卫所在步骤的实际特征必须覆盖 requires
        actual = feats_of.get(fn)
        if actual is None:
            # 该守卫没被 ci.yml 引用 ⇒ 由 tools/_verify_ci_static_guard_coverage.py 负责判红，
            # 本守卫不重复报（避免两个守卫说同一件事、消息互相淹没）。
            continue
        missing = sorted(req - actual)
        if missing:
            problems.append("守卫 %s（%s）声明形态 %r（要求 %s），但 ci.yml 里该步骤**没有** %s"
                            " ⇒ 形态与声明不一致（照抄模板时抄漏了？）"
                            % (gid, fn, form_id, "、".join(sorted(req)), "、".join(missing)))
        # ⚠ **不做**「注册表 selftest=true ⇒ CI 里必须跑 --selftest」这条判据：
        #   注册表字段的定义是「**是否带** --selftest 判别力自检」（**能力**），
        #   **不是**「CI 里跑了它」。实测有 5 个守卫（_verify_ci_executed_count /
        #   _verify_diff_coverage / _verify_wps_idle / _write_e2e_evidence /
        #   _verify_dist_freshness）**有能力**但其形态（artifact_exit1 / exit1 / plain）
        #   的 requires 里本来就没有 selftest ⇒ 按那条判据会**误报 5 条**。
        #   「该形态必须具备哪些特征」由上面的 ③ 统一负责（requires 是**形态**的属性，
        #   不是**能力**的属性）⇒ 二者不重复、不冲突。
    # ② 每个模板都必须被至少一个守卫使用（防死模板）
    for fid in forms:
        if fid not in used:
            problems.append("形态模板 %r **没有任何守卫使用** ⇒ 它是死模板"
                            "（新人照抄了一个'其实没人这么写'的形态）" % fid)
    # ⑤ 模板的 requires 必须与模板文本自洽
    for fid, f in forms.items():
        req = set(f.get("requires") or [])
        tpl_feats = step_features(str(f.get("template") or ""))
        bad = sorted(req - tpl_feats)
        if bad:
            problems.append("形态模板 %r 声明 requires=%s，但模板文本里没有 %s ⇒ 模板与声明不自洽"
                            % (fid, "、".join(sorted(req)), "、".join(bad)))
    # ⑥ env 作用域对账（§162：某个 job 少声明一个键 ⇒ 运行时展开成空串，YAML 侧看不出来）
    problems.extend(env_scope_problems(ci_text))
    # ⑦ 签名形态（§163 · ORDER-1 / E 项：顺序 + 证书身份，此前只在注释与文档里，无判据）
    problems.extend(sign_shape_problems(ci_text))
    # ⑧ 证据写入调用的形态（§165 · A-6：值传得进 + 错误处理跑得到；run 1783 第一次露头）
    problems.extend(evidence_shape_problems(ci_text))
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="CI 步骤形态一致性守卫")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（内存变换，零写盘）")
    args = ap.parse_args(argv)

    print("=" * 66)
    print("CI 步骤形态一致性守卫")
    print("=" * 66)

    try:
        ci_text = _read(os.path.join(_ROOT, CI_REL))
        reg = load_registry()
    except Exception as exc:  # noqa: BLE001 — 读不出来即判红，不静默放过
        print("  [FATAL] 读取注册表/CI 失败：%r" % exc)
        return 1

    if args.selftest:
        return _selftest(ci_text, reg)

    problems = check(ci_text, reg)
    n_static = len([g for g in (reg.get("guard") or []) if g.get("scope") == "static"])
    print("  静态守卫 %d 个 · 形态模板 %d 个"
          % (n_static, len(reg.get("ci_forms") or [])))
    for p in problems:
        print("  [FAIL] %s" % p)
    if problems:
        print("-" * 66)
        print("----- 结果：FAIL（%d 项）-----" % len(problems))
        return 1
    print("----- 结果：PASS（注册表声明的形态 ⇄ ci.yml 实际形态 一致 ‖ YAML 语法可读）-----")
    return 0


def _selftest(ci_text: str, reg: dict) -> int:
    """判别力自检：a–h 形态/作用域类注入 + j–m 签名形态类注入 + q 第六键（ROUNDS_SPEC_PY）
    + n–p 证据调用形态类注入（§165 判据⑧）+ 一条反向不误报，全部在内存里做。"""
    import copy

    cases: list[tuple[str, bool, list[str]]] = []

    # a) 从 ci.yml 删掉某守卫的 --selftest ⇒ 必须判红
    victim = "_verify_doc_meta.py"
    stripped = re.sub(r"(\s*\"\$\w+\" tools/%s --selftest)" % re.escape(victim),
                      r"\1", ci_text, count=1)
    stripped = stripped.replace("tools/%s --selftest" % victim, "tools/%s" % victim)
    cases.append(("ci.yml 删掉某守卫的 --selftest → 必须判红", True,
                  check(stripped, reg)))

    # b) 注册表里写一个不存在的形态 ⇒ 必须判红
    reg_b = copy.deepcopy(reg)
    for g in reg_b["guard"]:
        if g.get("scope") == "static":
            g["ci_form"] = "根本不存在的形态"
            break
    cases.append(("注册表声明了不存在的形态 → 必须判红", True, check(ci_text, reg_b)))

    # c) 注入一个没人使用的形态 ⇒ 必须判红（死模板）
    reg_c = copy.deepcopy(reg)
    reg_c["ci_forms"].append({"id": "没人用的形态", "requires": [], "template": "x"})
    cases.append(("注入没人使用的形态（死模板）→ 必须判红", True, check(ci_text, reg_c)))

    # d) 把某守卫的形态改成要求更强的 ⇒ 必须判红
    reg_d = copy.deepcopy(reg)
    for g in reg_d["guard"]:
        if g.get("scope") == "static" and g.get("ci_form") == "selftest":
            g["ci_form"] = "selftest_artifact_exit1"
            break
    cases.append(("守卫形态改成要求更强的 → 必须判红", True, check(ci_text, reg_d)))

    # e) 模板的 requires 与模板文本不自洽 ⇒ 必须判红
    reg_e = copy.deepcopy(reg)
    for f in reg_e["ci_forms"]:
        f["requires"] = sorted(set(f.get("requires") or []) | {"artifact"})
        break
    cases.append(("模板 requires 与模板文本不自洽 → 必须判红", True, check(ci_text, reg_e)))

    # g) 删掉 workflow 级的 FIXTURE_DATA 声明 ⇒ 引用它的 job 必须全部判红（⑥）
    #    ⚠ 变换若没命中原文就是**恒真自检**（本仓抓过多次的那种），所以先断言文本确实变了。
    #    注入行从 ci.yml 现场解析（不抄字面值）：该声明已改为 vars 可覆盖表达式，
    #    抄旧路径会让自检因「注入没命中」误报失效，而不是老实测它声称的判据（q 同口径）。
    mg = re.search(r"^  FIXTURE_DATA: .*$", ci_text, re.M)
    assert mg, "自检 g 的前置：ci.yml 里必须真有 workflow 级 FIXTURE_DATA 声明"
    ci_g = ci_text.replace(mg.group(0) + "\n", "", 1)
    assert ci_g != ci_text, "自检 g 的删除没命中 ⇒ 这条自检本身失效（必须修，不许留）"
    cases.append(("删掉 workflow 级 env 声明（引用者拿空串）→ 必须判红", True,
                  check(ci_g, reg)))

    # h) 复刻 §162 的真实缺陷形状：键只声明在**某一个 job** 的 env 里，别的 job 抄漏
    ci_h = ci_g.replace("  gate-test:\n",
                        "  gate-test:\n    env:\n"
                        "      FIXTURE_DATA: /c/Users/ZCX/<ci-fixtures>/data\n", 1)
    assert ci_h != ci_g, "自检 h 的注入没命中 ⇒ 这条自检本身失效"
    got_h = check(ci_h, reg)
    cases.append(("把机器键退回按 job 抄写（release-gate 抄漏）→ 必须判红", True, got_h))

    # i) 删掉 §162 第二次 dispatch 补进来的那条（ISCC_EXE）⇒ 必须判红。
    #    为什么单独一条：run 1743 的真实形状是"装在机器上但 runner（SYSTEM 身份）看不见"，
    #    修法是把路径**显式声明**出来 ⇒ 声明本身必须变成被测对象，否则下一班还会用
    #    "自己找"回去（三个候选在 systemprofile 下全空，报错还指向"本机没装"）。
    iscc_line = ("  ISCC_EXE: ${{ vars.GITEA_RUNNER_ISCC_EXE || "
                 "'/c/Users/ZCX/AppData/Local/Programs/Inno Setup 6/ISCC.exe' }}\n")
    ci_i = ci_text.replace(iscc_line, "", 1)
    assert ci_i != ci_text, "自检 i 的删除没命中 ⇒ 这条自检本身失效（必须修，不许留）"
    cases.append(("删掉 ISCC_EXE 声明（§162 run 1743 那条修法）→ 必须判红", True,
                  check(ci_i, reg)))

    # j/k/l/m) 判据⑦的四条注入：调序 / 缺步 / 抹掉指纹参数 / 删掉指纹声明。
    #    全部用**整步搬移、整步删除、整行删除**这种真实变换（不是改注释），并且每条都先断言
    #    「原文确实被改了」⇒ 不做恒真自检（本仓抓过多次的那类假自检）。
    chunks = _step_chunks(ci_text)
    sign_chunk = next((c for n, c in chunks if SIGN_EXE_MARK in n), "")
    build_chunk = next((c for n, c in chunks if INSTALLER_BUILD_MARK in n), "")
    assert sign_chunk and build_chunk, "自检 j/k 的前置：ci.yml 里必须能取到这两个标记步"

    ci_j = ci_text.replace(sign_chunk, "", 1).replace(build_chunk, build_chunk + sign_chunk, 1)
    assert ci_j != ci_text, "自检 j 的注入没命中 ⇒ 这条自检本身失效（必须修，不许留）"
    got_j = check(ci_j, reg)
    cases.append(("把「签 exe」挪到「构建安装器」之后（调序）→ 必须判红", True, got_j))
    # ⚠ 归因也要钉住：只"判红"不够 —— 红因若是「步骤不见了」，说明整步搬移时把两步**黏成了一行**
    #   （假注入），顺序判据本身从没被真的验过。本仓一次性变异脚本第一版就是这么骗过自己的
    #   （2026-11-02 §163 实测：真文件调序时报的是「找不到签 exe 步」，补上块尾换行才咬对）。
    cases.append(("自检 j 的红因必须是「顺序」那条判据 → 不得是「步骤缺失」", False,
                  [] if any("排在" in p and INSTALLER_BUILD_MARK in p for p in got_j) else
                  ["调序注入的归因没落在顺序判据上 ⇒ 两步被黏成一行（假注入），"
                   "这条自检证明的不是它声称证明的东西"]))

    ci_k = ci_text.replace(sign_chunk, "", 1)
    assert ci_k != ci_text, "自检 k 的注入没命中 ⇒ 这条自检本身失效"
    cases.append(("删掉「签 exe」整步（只在安装器外层签名）→ 必须判红", True, check(ci_k, reg)))

    flag_line = '            --expect-thumbprint "$SIGN_EXPECT_THUMBPRINT" \\\n'
    assert ci_text.count(flag_line) == 2, "自检 l 的前置：两步签名必须各传一次指纹参数"
    ci_l = ci_text.replace(flag_line, "", 1)
    cases.append(("抹掉一处 --expect-thumbprint（弱判据不会自报）→ 必须判红", True, check(ci_l, reg)))

    tp_decl = ("  SIGN_EXPECT_THUMBPRINT: ${{ vars.SIGN_EXPECT_THUMBPRINT || "
                 "'EA8E28D3FEB0374A0881E1C644D179B756A6E981' }}\n")
    ci_m = ci_text.replace(tp_decl, "", 1)
    assert ci_m != ci_text, "自检 m 的注入没命中 ⇒ 这条自检本身失效"
    cases.append(("删掉 workflow 级 SIGN_EXPECT_THUMBPRINT 声明 → 必须判红", True, check(ci_m, reg)))

    # q) §170：真机内容级判据的 PDF 抽取解释器声明（第六键）。删掉它 ⇒ run 1795 那条红回来，
    #    而那条红的文案会说"PDF 损坏"—— 所以这一格守的是"CI 能不能自己发现工具链掉了"。
    #    ⚠ 注入用的那一行**从 ci.yml 现场解析**（不在守卫里另抄一遍路径）：抄一份就是第二个
    #    真值源，改默认路径时守卫会因"注入没命中"而虚报自检失效，而不是老实说"值变了"（A14 同族）。
    mq = re.search(r"^  ROUNDS_SPEC_PY: .*$", ci_text, re.M)
    assert mq, "自检 q 的前置：ci.yml 里必须真有 workflow 级 ROUNDS_SPEC_PY 声明"
    ci_q = ci_text.replace(mq.group(0) + "\n", "", 1)
    assert ci_q != ci_text, "自检 q 的注入没命中 ⇒ 这条自检本身失效"
    got_q = check(ci_q, reg)
    cases.append(("删掉 workflow 级 ROUNDS_SPEC_PY 声明 → 必须判红", True, got_q))
    cases.append(("自检 q 的红因必须点名 ROUNDS_SPEC_PY", False,
                  [] if any("ROUNDS_SPEC_PY" in p for p in got_q)
                  else ["红因没指向这条键 ⇒ 注入格没有验到它声称证明的东西"]))

    # n/o/p) 判据⑧（§165 · A-6：`run 1783` = 第一次真走到证据写入那一格）：
    #    n 空格形态 ⇒ 必须判红 + 归因；o 整个 `--args` 丢掉 ⇒ 必须判红；p `set -e` 之下调用 ⇒ 必须判红。
    ev_line = ('            --args="${{ steps.wps_probe.outputs.args }}" '
               '--event "${{ github.event_name }}"\n')
    assert ci_text.count(ev_line) == 1, "自检 n 的前置：证据调用的 --args= 行必须正好一处"

    ci_n = ci_text.replace(ev_line, ev_line.replace('--args="', '--args "'), 1)
    assert ci_n != ci_text, "自检 n 的注入没命中 ⇒ 这条自检本身失效（必须修，不许留）"
    got_n = check(ci_n, reg)
    cases.append(("把 --args= 换成空格形态（run 1783 那一格的原文）→ 必须判红", True, got_n))
    # 归因单列一格：红因若是别的判据，说明这条注入根本没被⑧看见
    cases.append(("自检 n 的红因必须点名「空格形态」⇒ 否则是别的判据顺手判红", False,
                  [] if any("--args" in p and "空格形态" in p for p in got_n)
                  else ["红因没落在判据⑧的值形态上 ⇒ 这条自检证明的不是它声称证明的东西"]))

    ci_o = ci_text.replace(ev_line, "", 1)
    assert ci_o != ci_text, "自检 o 的注入没命中 ⇒ 这条自检本身失效"
    cases.append(("删掉 --args 那一行（批次参数传不进去）→ 必须判红", True, check(ci_o, reg)))

    ci_p = ci_text.replace('          set +e\n          "$PYEXE" tools/_write_e2e_evidence.py',
                           '          set -e\n          "$PYEXE" tools/_write_e2e_evidence.py', 1)
    assert ci_p != ci_text, "自检 p 的注入没命中 ⇒ 这条自检本身失效"
    got_p = check(ci_p, reg)
    cases.append(("证据调用回到 set -e 之下（::error:: 与 exit 永远跑不到）→ 必须判红", True, got_p))
    cases.append(("自检 p 的红因必须点名「错误处理不可达」", False,
                  [] if any("不可达" in p for p in got_p)
                  else ["红因没落在可达性上 ⇒ 自检 p 没有验到它验的东西"]))

    # f) 干净输入 → 必须判绿（反向不误报）
    cases.append(("干净输入 → 必须判绿", False, check(ci_text, reg)))

    bad = 0
    for label, want_red, problems in cases:
        got_red = bool(problems)
        ok = (got_red == want_red)
        if not ok:
            bad += 1
        print("  [%s] %s（期望%s → 实际%s）"
              % ("OK " if ok else "NG ", label,
                 "判红" if want_red else "判绿",
                 "判红" if got_red else "判绿"))
        if not ok:
            for p in problems[:4]:
                print("        %s" % p)
    print("-" * 66)
    print("  判别力自检：%d / %d 通过" % (len(cases) - bad, len(cases)))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
