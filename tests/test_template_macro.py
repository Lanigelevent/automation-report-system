# -*- coding: utf-8 -*-
"""
模板宏完整性 / 修复回归测试（不依赖 tkinter，可在任意 Python 运行）。

直接守卫本项目最反复出现的故障：WPS 重存静默剥离 ``xl/JDEData.bin``（宏丢失）以及
宏未打补丁。覆盖：
  T1 patch 幂等性（连续打补丁结果一致，且 is_patched=True）
  T2 verify_macro 在完好模板上返回 ok=True
  T3 verify_macro 能检出"缺 bin"的损坏副本
  T4 repair_macro 能从损坏副本（缺 bin）修复回完好态（28 部件、patched=True）
  T5 safe_rewrite_zip 能"新增"源归档中不存在的部件（注入 bin 的底层保障）
  T10 verify_macro 的 has_content_types_override 字段（2026-10-07 补覆盖，见下）
  T10b "缺 bin" 与 "缺 CT 覆盖" 两场景可区分（证明 T10 不是恒真）

运行：
    py -3 -m pytest tests/test_template_macro.py -q
    py -3 tests/test_template_macro.py          # 垫片路径（run_all_tests 走这条）

2026-10-07 迁 pytest（R1 第十六批 · 非计数型，最后一个）
--------------------------------------------------
**这是本项目遇到的第四种「零判别力」形态**，且比前三种更隐蔽：

1. 文件里有 15 个 `test_*` 函数 → pytest **收集得到**；
2. 但它们调用的 `_check(name, cond, extra)` 只把名字塞进模块级 `_failures` 列表并
   `print`，**从不 assert**；
3. 唯一真正产生退出码的是文件末尾 `main()` —— 而 `main()` 只在
   `if __name__ == "__main__":` 下才跑。

于是：`pytest tests/test_template_macro.py` → 15 passed（**全绿但一条都没验**），
真出问题时也照样绿。本项目已修的前三类（零函数 / 非 test_ 名 / 参数化恒真）都被
保真工具拦下，这一种被漏了 —— 因为「有 test_ 函数」看起来是健康的。
**已给保真工具补 `_check` 首参识别**（此前它的描述被当成「本套件无描述」而空转）。

本次修正：

* `_check(name, cond, extra)` 全部改为 **`assert cond, "%s  %s" % (name, extra)`** ——
  79 条检查各自成为可定位的断言，`extra` 仍作为失败细节出现，但不再追加到名字上。
* ⚠ **原文件单独运行会直接崩**（实测）：
  `ModuleNotFoundError: No module named 'monitor_tool'`。
  原因是它只把 `_PARENT` 加进 `sys.path`，而 `tools/template_macro.py` 会
  `from monitor_tool.core import template_patch`。它一直靠 `run_all_tests` 设的
  `PYTHONPATH` 才活着 —— 本项目**第四次**栽在同一类问题（run_core_pure / run_core_fake /
  gui_logic 之后）。已补 `src`。
* ⚠ 临时副本原本落在**模板同目录**（`模板.xlsm.__t_corrupt__.xlsm`），
  且靠 `try/finally: os.remove` 回收；中途抛异常就在 `data/templates/` 留垃圾。
  已改用 pytest `tmp_path`。`tm.repair_macro` 的备份也随之落到临时目录，一并回收。
* ⚠ **静默跳过的检查**：`test_recog_functions_injected_inside_codetext` 里
  「找不到 pre-RECOG 备份」时是 `if j2 is not None:` 整块跳过 5 条检查 ——
  找不到备份就变成「静默少验 5 条」。已把 `j2 is not None` 提成独立 assert。
* `test_patch_purifies_before_return` 的「缺模板 → 记 FAIL 后 return」改为直接 assert。

【2026-10-07 补覆盖 · has_content_types_override 零判别力】
核查发现 `verify_macro`（`src/monitor_tool/core/template_patch.py:2038`）会计算并返回
`has_content_types_override = "JDEData" in ct`，docstring（:2019）把它列为对外契约字段，
问题清单里还有一条**仅在 has_bin 为真时**才上报的「Content_Types 缺少 JDEData 覆盖」——
但本套件对它**零断言**。

根因：既有 `_corrupt_copy` 把 bin + CT 覆盖 + rels 注册**三件套一起拆掉**，于是该字段
在旧 fixture 上恒为 False，与「缺 bin」这个已测信号**同因不可区分**。在这种 fixture 上，
把该字段写死成常量（甚至删掉这行赋值）测试依然全绿。

修法：新增 `_no_ct_override_copy` —— **保留 bin**，只用正则删掉 `[Content_Types].xml` 里
JDEData 的整条 `<Override .../>` 元素（不连带改 rels、不丢任何部件），使
`has_bin=True` 与 `has_content_types_override=False` 同时成立。
配套 T10 采用**双极配对**（完好模板 True 极 + 缺覆盖副本 False 极），
使「恒 True」「恒 False」两种变异都会判红；T10b 另行钉死两场景的可区分性。

观察项（未改生产代码）：`rep["parts"]` 在 `template_patch.py:2033` 是 `len(names)` 实算，
**并非硬编码 28**；本套件 `parts == 28` 的断言对「保留全部部件」的 fixture 是有效的。
"""
import glob
import inspect
import os
import re
import shutil
import sys
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
# ⚠ 原实现只加了 _PARENT → `from monitor_tool.core import template_patch` 直接
#   ModuleNotFoundError，单独运行必崩；一直靠 run_all_tests 的 PYTHONPATH 才活着。
for _p in (_PARENT, os.path.join(_PARENT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 宏备份夹具的**单一选取口径**（§162：四处各自按 mtime 挑最新 ⇒ CI 注入的夹具时间戳全等
# ⇒ 退化成目录枚举顺序 ⇒ 会挑中锚点缺损的那份并当场判红，且**重跑可能变绿**）。
import _macro_prepatch_fixture as _mpf  # noqa: E402
import pytest  # noqa: E402

from tools import template_macro as tm  # noqa: E402

TPL = os.path.join(_PARENT, "data", "templates", "模板.xlsm")


def _corrupt_copy(dst):
    """复制模板并剥离 bin + CT/rels 中的 JDEData 注册，模拟"宏丢失"损坏态。"""
    shutil.copy(TPL, dst)
    tmp = dst + ".tmp"
    with zipfile.ZipFile(dst) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            if it.filename == tm.BIN:
                continue
            data = zin.read(it.filename)
            if it.filename == tm.CONTENT_TYPES:
                data = data.decode("utf-8", "ignore").replace("JDEData", "").encode("utf-8")
            if it.filename == tm.RELS:
                data = data.decode("utf-8", "ignore").replace("rIdJDEData", "").encode("utf-8")
            zout.writestr(it, data)
    os.replace(tmp, dst)


# 只删 [Content_Types].xml 里 JDEData 的**整条 Override 元素**（而不是把 "JDEData"
# 字样 replace 成空串）——后者会留下 `<Override PartName="/xl/.bin" .../>` 这种
# 语法上仍合法、语义上却指向不存在部件的垃圾声明，测的就不是"缺覆盖"而是"XML 畸形"。
_JDE_CT_OVERRIDE_RE = re.compile(r"<Override\b[^>]*JDEData[^>]*/>")


def _no_ct_override_copy(dst):
    """造一个**只缺 Content_Types 覆盖**的副本：bin / rels / 其它部件一律保持原样。

    ⚠ **为什么必须独立于 `_corrupt_copy`（这是本 fixture 存在的全部理由）**：
    `_corrupt_copy` 把 bin、CT 覆盖、rels 注册**三件套一起拆掉**，于是
    `verify_macro` 在它身上永远同时得到 `has_bin=False` 和
    `has_content_types_override=False`。两个字段共享同一个失败原因 ⇒ 任何针对
    `has_content_types_override` 的断言，在 `_corrupt_copy` 上都**恒为真**：
    就算生产代码把这个字段写死成 `False`、或干脆删掉这条赋值，测试照样全绿。
    `template_patch.py` 的 `verify_macro` docstring 明确声明了
    `has_content_types_override` 是对外契约字段，而问题清单里还有一条
    "Content_Types 缺少 JDEData 覆盖"（仅在 has_bin 为真时才上报）——这条分支
    在旧 fixture 下**从未被走到过**。

    本 fixture 只动 CT 一处，使 `has_bin=True` 与
    `has_content_types_override=False` **同时成立**，从而把该字段单独钉住。
    其它部件字节必须逐一保持不变（本套件测的正是"部件保全"，若这里顺手改了别的
    部件，测试就退化成"某个随便坏掉的文件"→ 失去意义），故由调用方逐部件比对断言。
    """
    tmp = dst + ".tmp"
    with zipfile.ZipFile(TPL) as zin, \
            zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == tm.CONTENT_TYPES:
                text = data.decode("utf-8")
                # 锚点必须唯一命中：模板若变了（JDEData 声明改名/拆成多条），
                # 宁可直接失败，也不要造出一个"碰巧不含 JDEData"的假副本。
                new_text, n = _JDE_CT_OVERRIDE_RE.subn("", text)
                assert n == 1, (
                    "T10 模板 [Content_Types].xml 中 JDEData Override 应恰好 1 条，实为 %d 条"
                    "（模板结构已变，需同步本 fixture）" % n)
                assert "JDEData" not in new_text, \
                    "T10 改写后 CT 中不应残留 JDEData 字样"
                data = new_text.encode("utf-8")
            # ⚠ bin / rels / 其余部件：原样透传，一个字节都不动。
            zout.writestr(it, data)
    os.replace(tmp, dst)
    return dst


def _template_js():
    with zipfile.ZipFile(TPL) as z:
        return tm.decode_bin(z.read(tm.BIN))


def _current_js():
    """**当前世代**的 JS（§330）：磁盘 TPL 打的是旧世代补丁。

    新增 [PREFILL-ROWS-V1] 后，清单把旧世代判为「未打补丁」是产品正确行为
    （老模板运行前会自动重打）⇒ 验「完好模板」的测试不能依赖本机 data/ 的世代。
    改为内存重打，测试自给自足。
    """
    patched, _rep = tm.patch_macro_incr(_template_js())
    return patched


@pytest.fixture(scope="module")
def current_tpl(tmp_path_factory):
    """把当前世代 JS 写回临时 xlsm，供需要**路径形态**的判据使用。"""
    dst = str(tmp_path_factory.mktemp("current_tpl") / "模板.xlsm")
    shutil.copyfile(TPL, dst)
    tm.safe_rewrite_zip(dst, {tm.BIN: tm.encode_bin(_current_js())})
    return dst


def test_patch_idempotent():
    js = _template_js()
    j2, rep1 = tm.patch_macro_incr(js)
    j3, rep2 = tm.patch_macro_incr(j2)
    assert j2 == j3, "T1 patch 幂等（连续打补丁字节一致）"
    assert tm.is_patched(j2), "T1 patch 后 is_patched=True"
    assert (rep2.get("m1") in ("already", "skipped")
            and rep2.get("prefill") in ("already", "skipped")), \
        "T1 二次 patch 各步 skipped/already"


def test_second_patch_reports_every_step_already():
    """二次 patch：**每个步骤**都要报 already，且两次报告覆盖同一批步骤。

    ⚠ 为什么这条比 ``j2 == j3`` 强：各步的"已打过"判据都是 ``marker in js``。
      把它改成 ``not in`` 后，第二次仍会进改写分支 —— 而锚点早被替换掉 ⇒
      ``replace`` 空转 ⇒ **JS 逐字不变**（``j2 == j3`` 照样过），只有 **report**
      露馅（报成 ``patched(0/4)`` 之类）。⇒ 幂等必须**同时**钉住"逐字不变"与
      "报告全 already"，只钉前者会漏掉整类判定反转。

    ⚠ 键集合相等是防"少报一步"：某步被 `if` 整体跳过（或提前 return）时，
      JS 也可能不变，只有键消失能看出来。
    """
    js = _template_js()
    j2, rep1 = tm.patch_macro_incr(js)
    j3, rep2 = tm.patch_macro_incr(j2)
    assert j3 == j2, "二次 patch 必须逐字一致"

    steps1 = set(rep1) - {"already_patched"}
    steps2 = set(rep2) - {"already_patched"}
    assert steps1, "报告不得为空（空报告会让下面两条恒真）"
    assert steps1 == steps2, "两次报告必须覆盖同一批步骤：仅一次出现 %r / 仅二次出现 %r" % (
        sorted(steps1 - steps2), sorted(steps2 - steps1))

    not_already = {k: v for k, v in rep2.items()
                   if k != "already_patched" and v != "already"}
    assert not not_already, "二次 patch 每个步骤都必须报 already，实际：%r" % not_already


# --------------------------------------------------------------------------- #
# [BATCH-STRUCTURE-V1] 行为守卫（2026-10-11 P1-4 整改补齐）
#
# 为什么补：本轮最关键的修复（BATCH-STRUCTURE-V1，给「结构与内力」族接线）
# 在 tests/ 与 tools/ 里**零引用**——没有单测、没有判别力自检、没有语法校验。
# 正因如此下面这个缺陷一直无人发现：
#   marker 原为行注释 `// [BATCH-STRUCTURE-V1]`，而插入点是「任意位置」
#   （锚在 WEATHER 行尾 还是 `this.BATCH = {` 之后由原文形态决定），
#   实测两个变体都会产出**语法损坏**的宏（node --check SyntaxError）：
#     分支一：WEATHER 之后还有属性 ⇒ 分隔逗号被吸进行注释
#     分支二：fallback 处 `{` 后同行有内容 ⇒ 整行被吞
#   而两者**仍写 marker、仍把 report 置为 "patched"** ⇒ is_patched()=True，
#   工具认定修补成功而整个 xlsm 宏 100% 不可用。
# 本组用例用「真模板 + 三种构造形态」把该类缺陷钉死。
# --------------------------------------------------------------------------- #
def _codetext_only(js):
    """取出 <codetext> 内的 JS（宏主体），用于语法校验。"""
    a = js.find("<codetext>")
    b = js.rfind("</codetext>")
    assert a >= 0 and b > a, "夹具里找不到 <codetext> 包裹"
    return js[a + len("<codetext>"):b]


def _node_check(js_text):
    """用 node --check 做语法校验。node 缺失时 skip（不得静默通过）。"""
    node = shutil.which("node")
    if not node:
        pytest.skip("node 不在 PATH：宏语法校验无法执行（不得静默当作通过）")
    import subprocess
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                     encoding="utf-8", errors="surrogatepass") as fh:
        fh.write(js_text)
        path = fh.name
    try:
        proc = subprocess.run([node, "--check", path], capture_output=True, text=True,
                              encoding="utf-8", errors="replace")
        return proc.returncode, proc.stderr
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


_ANCHOR_WEATHER = ('WEATHER: getVal("BATCH_WEATHER", "true").toString()'
                   '.toLowerCase() === "true"')
_GATE_JS = ('var runStep = function (name, enabled, fn, sheetName) {\n'
            '    if (!enabled) return; // 配置关闭：静默跳过，无弹窗\n'
            '  };\n')


@pytest.mark.parametrize("variant", ["weather_is_last", "weather_not_last",
                                     "fallback_same_line"])
def test_batch_structure_patch_keeps_macro_syntactically_valid(variant):
    """三种插入形态都必须产出**语法合法**的宏。

    判别力：把 BATCH_STRUCTURE_VER 改回行注释 `// [...]` 后，
    weather_not_last 与 fallback_same_line 两例会立即变红（node SyntaxError）。
    """
    if variant == "weather_is_last":
        js = ('var CFG = function(){\n  this.BATCH = {\n    '
              + _ANCHOR_WEATHER + '\n  };\n};\n' + _GATE_JS)
    elif variant == "weather_not_last":
        # WEATHER 之后**还有属性** —— 行注释 marker 会把分隔逗号吃掉
        js = ('var CFG = function(){\n  this.BATCH = {\n    '
              + _ANCHOR_WEATHER + ',\n    ZZZ: 1\n  };\n};\n' + _GATE_JS)
    else:
        # this.BATCH = { 之后同行还有内容 —— 行注释 marker 会把整行吞掉
        js = 'var CFG = function(){\n  this.BATCH = {A:1,B:2};\n};\n' + _GATE_JS

    report = {}
    out, _ = tm._step_20_batch_structure(js, report)
    assert report.get("batch_structure") == "patched", \
        f"[{variant}] 两处 anchor 都应命中：{report}"
    assert tm.BATCH_STRUCTURE_VER in out, f"[{variant}] marker 必须写入"
    rc, err = _node_check(out)
    assert rc == 0, (
        f"[{variant}] 补丁产出**语法损坏**的宏（这正是 P1-4 缺陷形态）：\n{err}\n"
        f"产出片段：\n" + "\n".join(
            ln for ln in out.splitlines() if "BATCH-STRUCTURE-V1" in ln))


def test_batch_structure_marker_is_not_a_line_comment():
    """marker 必须是与换行无关的**块注释**。

    这是 P1-4 的根因断言：行注释 marker 依赖插入点的换行边界，而本函数的插入点
    由原文形态决定、无法保证。块注释则天然安全。
    """
    assert not tm.BATCH_STRUCTURE_VER.lstrip().startswith("//"), \
        "marker 不得是行注释（插入点无法保证换行边界 ⇒ 会产出语法损坏的宏）"
    assert tm.BATCH_STRUCTURE_VER.strip().startswith("/*") \
        and tm.BATCH_STRUCTURE_VER.strip().endswith("*/"), \
        "marker 应为块注释 /* ... */"


def test_batch_structure_report_is_honest_when_anchor_missing():
    """原文形态不认识时**不得**报 "patched"（report 与 marker 必须一致）。

    判别力：删掉 `report["batch_structure"] = "error: ..."` 分支即变红。
    """
    # 无 this.BATCH 锚点
    rep = {}
    tm._step_20_batch_structure("var X = 1;\n" + _GATE_JS, rep)
    assert rep.get("batch_structure", "").startswith("error:"), \
        f"缺 this.BATCH 锚点必须报 error，实际：{rep}"
    assert "patched" != rep.get("batch_structure"), "未打上补丁不得声称 patched"

    # 有 this.BATCH 锚点但**无 runStep 门控** ⇒ 半修状态必须回滚并报 error
    rep2 = {}
    js2 = ('var CFG = function(){\n  this.BATCH = {\n    '
           + _ANCHOR_WEATHER + '\n  };\n};\n')
    out2, _ = tm._step_20_batch_structure(js2, rep2)
    assert rep2.get("batch_structure", "").startswith("error:"), \
        f"缺 runStep 门控必须报 error，实际：{rep2}"
    assert tm.BATCH_STRUCTURE_VER not in out2, \
        "半修状态必须回滚键的插入（只补键不补门控 = 键接上了仍被 undefined 跳过）"


def test_batch_structure_idempotent_on_construction():
    """同一输入连续两次打补丁必须字节一致（marker 幂等）。"""
    js = ('var CFG = function(){\n  this.BATCH = {\n    '
          + _ANCHOR_WEATHER + '\n  };\n};\n' + _GATE_JS)
    rep1: dict = {}
    rep2: dict = {}
    once, _ = tm._step_20_batch_structure(js, rep1)
    twice, _ = tm._step_20_batch_structure(once, rep2)
    assert once == twice, "BATCH-STRUCTURE-V1 补丁必须幂等"
    assert rep1.get("batch_structure") == "patched"
    assert rep2.get("batch_structure") == "already", \
        f"二次打补丁须如实记账为 already，实际：{rep2}"


def test_batch_structure_wired_in_real_template():
    """真模板实跑：STRUCTURE 键与 runStep 门控都必须真的接线进去。

    这是本轮修复的**原始目标**（原缺陷：整族从未接线 ⇒ 静默漏填），
    必须由真模板而非构造串证明接线生效。
    """
    js = _template_js()
    out, rep = tm.patch_macro_incr(js)
    body = _codetext_only(out)
    assert 'BATCH_STRUCTURE' in body, \
        "真模板：this.BATCH 必须读到 BATCH_STRUCTURE，否则 STRUCTURE 恒 undefined"
    assert 'if (enabled === false) return;' in body, \
        "真模板：runStep 门控必须改为仅显式 false 才跳过，否则未接线即静默漏填"
    rc, err = _node_check(body)
    assert rc == 0, f"真模板打补丁后的宏**语法损坏**（P1-4 复发）：\n{err}"


# --------------------------------------------------------------------------- #
# 【P0-2 修复】宏补丁判据「单一权威源」双向守卫
#
# 缺陷形态：``is_patched()`` 原先在本函数内显式检查 23 个 token，再遍历
# ``core.common.MACRO_PATCH_MARKERS`` 兜底；而 exe 自检
# （``macro_patch._verify_template_macro``）与 Web 自检只消费 **清单**。
# ``[DATE-LIST-V1]`` 恰好在"显式检查"里而不在清单里 ⇒ 同一模板两侧判定相反：
#   实测：构造缺该标记的 JS → is_patched()=False、清单口径=True
# 用户侧看到"宏完整且已打补丁"（exe 自检 / /api/templates/<id> 的 macroStatus），
# 而日期清单功能实际不可用。注释原自称"同源兜底确保不会在另一侧漏检"——被漂移打破。
#
# 本组用例把判据收敛为「清单即全部判据」，并从**两个方向**钉死：
#   · 正向：清单里每一项抽出后，is_patched 必须翻为 False（不许有"登记了却不查"的项）
#   · 反向：不存在"查了却不登记"的判据（原 23 段显式判据已删除，结构上保证）
# --------------------------------------------------------------------------- #
def test_macro_markers_list_is_single_source_of_truth():
    """``MACRO_PATCH_MARKERS`` 必须**同时**被 is_patched 与 exe/Web 自检消费。

    判别力：往清单加一项 is_patched 不查的 token → 正向守卫变红；
    从 is_patched 里硬编码一项清单外判据 → 反向守卫变红。
    """
    from monitor_tool.core.macro_patch import _verify_template_macro

    src = inspect.getsource(tm.is_patched)
    # is_patched 不得再出现"清单外"的显式判据（原 23 段 if X not in js）
    stray = re.findall(r'^\s+if\s+(?!_tok)[^\n]*\bnot in js\b', src, re.M)
    assert not stray, (
        "is_patched 仍含清单外的显式判据（= 又一份会漂移的清单）：\n"
        + "\n".join(l.strip() for l in stray))
    # exe/Web 自检必须仍消费同一份清单
    web_src = inspect.getsource(_verify_template_macro)
    assert "MACRO_PATCH_MARKERS" in web_src, (
        "exe/Web 自检不再消费 MACRO_PATCH_MARKERS——两侧口径已分叉")


def test_is_patched_checks_every_marker_in_list():
    """**正向**：清单里每一项都必须是有效判据（抽出任一 ⇒ is_patched 翻 False）。

    这是本次 P0-2 的直接判别力守卫：把它漏登记的 `[DATE-LIST-V1]` 从清单删掉，
    本用例立即变红。
    """
    from monitor_tool.core.common import MACRO_PATCH_MARKERS

    full_js = " ".join(tok for tok, _ in MACRO_PATCH_MARKERS)
    assert tm.is_patched(full_js), "含全部清单 token 的 JS 必须判为已打补丁"

    for tok, desc in MACRO_PATCH_MARKERS:
        partial = " ".join(t for t, _ in MACRO_PATCH_MARKERS if t != tok)
        assert tm.is_patched(partial) is False, (
            f"清单项 {tok!r}（{desc}）虽被登记，但 is_patched 并不检查它"
            "——单项缺失判不出来，等于该项白登记")


def test_is_patched_is_fail_closed_on_iteration_error():
    """清单遍历抛错时必须判「未打补丁」而非放行（原为 ``except Exception: pass``）。"""
    from monitor_tool.core import template_patch as _tp

    class _Exploding(tuple):
        def __iter__(self):
            raise RuntimeError("boom")

    real = _tp._MPM
    _tp._MPM = _Exploding()          # type: ignore[assignment]
    try:
        assert tm.is_patched("irrelevant") is False, \
            "判据遍历失败却判为已打补丁 = 自检恒绿（fail-open），必须 fail-closed"
    finally:
        _tp._MPM = real              # type: ignore[assignment]


# 模块内凡是"marker 形态"的常量，都必须登记进权威清单。
# 这一条专门堵「从清单里删掉某项」这个方向 —— 正向守卫
# （test_is_patched_checks_every_marker_in_list）只能证明"清单里的都被查"，
# 证明不了"该在清单里的都在清单里"。P0-2 正是这一个方向的漏网：
# `DATE_LIST_MARKER` 常量一直在，却从未登记。
def test_every_marker_constant_is_registered():
    """template_patch 里定义的每个 marker 常量都必须出现在 MACRO_PATCH_MARKERS。

    判别力：把 ``("[DATE-LIST-V1]", ...)`` 从清单删掉 ⇒ 本用例立即变红
    （``DATE_LIST_MARKER`` 常量仍在源码里，却没被登记）。
    """
    from monitor_tool.core import template_vba as _vbamod
    from monitor_tool.core.common import MACRO_PATCH_MARKERS

    registered = {tok for tok, _ in MACRO_PATCH_MARKERS}
    # 【§98 行数债轮 · 2026-10-24】marker 常量现在在**两个文件**（JSA 宏文本在
    # template_vba.py，补丁与版本标记在 template_patch_jsa.py）⇒ 两个都要扫
    # （只扫一个会漏掉其中一部分的 marker ⇒ 这道闸会**变松**）。
    # 【§144 · W2-3 · 2026-10-30】改为**按模块发现**，不再维护硬编码文件清单：
    # 步骤机已从 template_steps.py 拆成 6 个模块（template_js_text / template_steps_*）
    # ⇒ 硬编码清单漏一个，那个文件里的 marker 就再也没人校验。今天常量真源仍在
    # template_vba / template_patch_jsa 两个文件，但**发现方式不绑定**这一点。
    # 判别力：往任一 template_*.py 里加一个 `X = "// [NOT-REGISTERED-V1]"` ⇒ 本用例判红。
    core_dir = os.path.dirname(_vbamod.__file__)
    mod_files = sorted(glob.glob(os.path.join(core_dir, "template_*.py")))
    assert len(mod_files) >= 8, (
        "只发现 %d 个 core/template_*.py —— 模块发现失效（拆分后应有 ≥8 个）" % len(mod_files))
    found: list[tuple[str, str, str]] = []
    for _f in mod_files:
        with open(_f, encoding="utf-8") as _fh:
            for _m in re.finditer(
                    r'^(\w+)\s*=\s*"((?://|/\*)\s*\[[A-Z0-9][A-Z0-9\-]*\]\s*(?:\*/)?)"',
                    _fh.read(), re.M):
                found.append((os.path.basename(_f), _m.group(1), _m.group(2)))
    assert found, "未从 core/template_*.py 解析出任何 marker 常量（解析器失效？）"

    unregistered = []
    for fname, name, value in sorted(found):
        # 清单里存的是"裸标记串"，常量值可能带 // 或 /* */ 包裹：按包含关系匹配
        if not any(value == tok or tok in value or value in tok
                   for tok in registered):
            unregistered.append((fname, name, value))
    assert not unregistered, (
        "下列 marker 常量定义在 core/template_*.py 中，却未登记进 "
        "MACRO_PATCH_MARKERS —— exe/Web 自检查不到它；若 is_patched 仍显式检查它，"
        "就会造成两侧判据分歧（P0-2 原缺陷）：\n"
        + "\n".join(f"   {f}: {n} = {v!r}" for f, n, v in unregistered))
    assert len(found) >= 15, (
        f"只解析到 {len(found)} 个 marker 常量，疑似正则漏匹配（应 ≥15）")

def test_verify_good(current_tpl):
    v = tm.verify_macro(current_tpl)
    assert v.get("ok") is True, "T2 完好模板 verify ok=True"
    assert v.get("has_bin") is True, "T2 完好模板 has_bin=True"
    assert v.get("patched") is True, "T2 完好模板 patched=True"
    assert v.get("parts") == 28, "T2 部件数=28"


def test_verify_detects_missing_bin(tmp_path):
    dst = str(tmp_path / "corrupt.xlsm")
    _corrupt_copy(dst)
    v = tm.verify_macro(dst)
    assert v.get("ok") is False, "T3 损坏副本 verify ok=False"
    assert v.get("has_bin") is False, "T3 损坏副本 has_bin=False"
    assert "JDEData.bin" in v.get("detail", ""), \
        "T3 检出缺 bin 问题描述"


def test_verify_detects_missing_content_types_override(tmp_path):
    """T10 verify_macro 的 has_content_types_override 字段（docstring 声明的对外契约）独立守卫。

    缺陷背景（2026-10-07 覆盖普查）：`template_patch.verify_macro` 会计算并返回
    `has_content_types_override = "JDEData" in ct`，docstring 也把它列为正式字段，
    且问题清单里有一条**只在 has_bin 为真时**才上报的"Content_Types 缺少 JDEData 覆盖"。
    但本套件原有的 `_corrupt_copy` 同时拆掉 bin + CT + rels，使该字段在旧 fixture
    上恒为 False，与"缺 bin"完全同因 ⇒ 零判别力（把该字段写死成常量也测不出来）。
    本测试用 `_no_ct_override_copy`（**bin 在、仅 CT 缺覆盖**）把它单独钉住。

    ★ 断言采用**双极配对**（同一测试内既验 True 极又验 False 极），而不是只验 False 极：
    只验 False 极的话，把生产代码改成恒 ``False`` 仍然全绿（那正是旧 fixture 的病根）。
    加上完好模板的 True 极后，恒 True 与恒 False 两种变异**都会**判红。
    """
    # ---- 0) fixture 自检：除 CT 外，所有部件必须与原模板**字节一致** ----
    # 不做这一步，"其它部件被顺手改坏"也会让本测试变绿 → 变成假覆盖。
    dst = _no_ct_override_copy(str(tmp_path / "no_ct_override.xlsm"))
    with zipfile.ZipFile(TPL) as za, zipfile.ZipFile(dst) as zb:
        names_a, names_b = za.namelist(), zb.namelist()
        assert names_a == names_b, \
            "T10 部件清单与原模板一致（未丢部件）"
        assert tm.BIN in names_b, "T10 副本内 bin 部件仍在"
        for n in names_a:
            if n == tm.CONTENT_TYPES:
                continue
            assert za.read(n) == zb.read(n), \
                "T10 非 CT 部件字节未被改动: %s" % n

    # ---- 1) True 极：完好模板必须有覆盖（配对基准）----
    good = tm.verify_macro(TPL)
    assert good.get("has_content_types_override") is True, \
        "T10 完好模板 has_content_types_override=True（配对基准）"

    # ---- 2) False 极 + 可区分性：bin 在、覆盖缺 ----
    v = tm.verify_macro(dst)
    assert v.get("has_content_types_override") is False, \
        "T10 缺 CT 覆盖的副本 has_content_types_override=False"
    # ★ 关键：has_bin 仍为 True —— 这正是本 fixture 区别于"缺 bin"场景的证据。
    #   若此处也变 False，说明 fixture 退化成 _corrupt_copy，本测试即恒真、无效。
    assert v.get("has_bin") is True, \
        "T10 缺 CT 覆盖的副本 has_bin 仍为 True（与缺 bin 场景可区分）"
    assert v.get("has_rels_rid") is True, \
        "T10 缺 CT 覆盖的副本 rels 注册仍在（只动 CT 一处）"
    # ---- 3) 该字段必须真的参与 ok/detail 判定，否则它是死字段 ----
    assert v.get("ok") is False, "T10 缺 CT 覆盖时 verify ok=False"
    assert "Content_Types" in v.get("detail", ""), \
        "T10 detail 报出 Content_Types 缺少 JDEData 覆盖（%r）" % v.get("detail", "")
    # 部件数不受影响（本 fixture 不增删部件）——为下条 parts 观察项提供对照。
    assert v.get("parts") == 28, "T10 缺 CT 覆盖不改变部件数（仍 28）"


def test_content_types_override_not_confounded_with_missing_bin(tmp_path):
    """T10b 反向证明：两个损坏场景在本套件中**可区分**，故 has_content_types_override
    是一个真正被独立观测的字段，而不是"缺 bin"的影子。

    同一字段在两个 fixture 上取值相同（False），但**原因不同**：
      · `_corrupt_copy`（bin 缺 + CT 缺）→ has_bin=False
      · `_no_ct_override_copy`（bin 在 + CT 缺）→ has_bin=True
    生产代码若把该字段写成常量，本对照仍会绿（两极同值）——这正是 T10 必须用
    「完好模板 True 极 + 缺覆盖 False 极」配对、而不能只靠本对照的原因。
    本测试的作用是把"两场景可区分"这个前提**钉成断言**，防止后人把 fixture 合并
    回 `_corrupt_copy` 而 unnoticed 地让 T10 退化为恒真。
    """
    no_bin = str(tmp_path / "corrupt.xlsm")
    _corrupt_copy(no_bin)
    no_ct = _no_ct_override_copy(str(tmp_path / "no_ct_override.xlsm"))

    v_bin = tm.verify_macro(no_bin)
    v_ct = tm.verify_macro(no_ct)

    # 同字段、同取值 —— 若哪天不同了，说明 `_corrupt_copy` 的语义变了，需重新评估。
    assert v_bin.get("has_content_types_override") is False and \
        v_ct.get("has_content_types_override") is False, \
        "T10b 两场景下 has_content_types_override 同为 False"

    # ★ 分辨点：仅 has_bin 不同 —— 这使两个场景可区分，新 fixture 才有意义。
    assert v_bin.get("has_bin") is False, "T10b 缺 bin 场景 has_bin=False"
    assert v_ct.get("has_bin") is True, "T10b 缺 CT 覆盖场景 has_bin=True（与上条构成区分）"

    # 缺 bin 时不报 CT 问题（有 bin 才报），缺 CT 时报 —— 两条问题分支各自被走到。
    assert "JDEData.bin" in v_bin.get("detail", ""), \
        "T10b 缺 bin 场景 detail 报缺 bin"
    assert "Content_Types" in v_ct.get("detail", ""), \
        "T10b 缺 CT 场景 detail 报缺覆盖（未误报缺 bin）"


def test_repair_from_corrupt(tmp_path):
    dst = str(tmp_path / "corrupt.xlsm")
    _corrupt_copy(dst)
    rep = tm.repair_macro(dst, donor=TPL)
    bak = rep.get("backup")
    after = rep.get("after") or {}
    assert rep.get("inject", {}).get("bin") == "injected", \
        "T4 repair 注入 bin"
    assert after.get("ok") is True, "T4 repair 后 verify ok=True"
    assert after.get("patched") is True, "T4 repair 后 patched=True"
    assert after.get("parts") == 28, "T4 repair 后部件数=28"
    # 【2026-09-02 全检 P1-3】修复备份必须写入同目录 backups/ 子目录
    # （复用 .自动备份_ 命名与轮转），不再散落在工作目录。
    assert bak is not None and os.path.basename(os.path.dirname(bak)) == "backups", \
        "T4 repair 备份写入 backups/ 子目录"
    assert bak is not None and ".自动备份_" in os.path.basename(bak), \
        "T4 repair 备份纳入自动备份命名（可被轮转）"

# --------------------------------------------------------------------------- #
# 【A08 修复 · P0】repair_macro「有 bin 仅打补丁」分支必须补建 rIdJDEData rels
#
# 缺陷形态（全功能回归实测复现，Web repair-macro 详单第三次独立复现）：
# 对**未修补的标准模板**（bin 在、CT 覆盖在、workbook rels 缺 rIdJDEData、
# 宏未打补丁）执行 repair_macro 后，verify_macro()['ok'] **恒为 False**
# （has_rels_rid=False，detail「workbook rels 缺少 rIdJDEData」）——
# 「有 bin 仅打补丁」分支只重写了 bin，从不调用 ensure_macro_relationship；
# 而「缺 bin → donor 注入」分支自带 rels 补齐（inject_macro_from_donor），
# 反而 ok=True。手动补调 ensure_macro_relationship(path) 后 ok=True。
#
# 夹具为什么用 pre-patch 宏备份而不是 data/templates/模板.xlsm：
# A08 的复现前提是「bin 在 + **未打补丁**」，而仓库模板已打补丁（ok=True）。
# 从已打补丁 JS 剥标记不可行——_dcF/_bdF/MF_AppendDateColumns 等标记本身就是
# 注入代码的锚点，剥落后 patch_macro_incr 的 detect_filter 步报
# "anchor not found"，重打不回去（实测）。pre-patch 宏备份保存的正是
# **锚点完好的原始 JS**（既有 T7 用例同源依赖 data/backups/）。
# 备份自带 rIdJDEData，故按正则精确剥离该 Relationship 元素，复刻标准模板
# 「bin+CT 在、rels 缺 rid」的真实损坏态。
# --------------------------------------------------------------------------- #
_RID_RELS_RE = re.compile(r"<Relationship\b[^>]*Id=\"rIdJDEData\"[^>]*/?>")


def _unpatched_no_rels_copy(dst):
    """造「bin+CT 覆盖在、rels 缺 rIdJDEData、宏未打补丁」的副本（A08 现场）。

    返回 dst。夹具自检（缺一即 assert 失败，绝不静默降级）：
      1) 源备份的 JS 必须未打补丁且锚点完好（patch_macro_incr 可重打回
         is_patched=True）——否则 repair 的补丁分支走不到头，本守卫会退化为
         「无论如何都红/都绿」的假象；
      2) 剥离后状态必须正是 has_bin=True / has_content_types_override=True /
         has_rels_rid=False / patched=False（与实测标准模板逐字段一致）。
    """
    backups_dir = os.path.join(_PARENT, "data", "backups")
    # 选取口径见 `tests/_macro_prepatch_fixture.py`：按**文件名里的 epoch** 排序 +
    # 按**内容**筛（未打补丁 **且** 锚点完好可重打）。原写法「按 mtime 挑最新，再断言它
    # 锚点完好」在 CI 上必抖 —— 夹具镜像整体复制后所有 mtime 相同，挑中谁取决于目录枚举顺序。
    pick = _mpf.pick_prepatch_backup(backups_dir, tm, require_repatchable=True)
    src = pick["path"]
    assert src is not None, (
        "A08 夹具：data/backups/ 下没有**未打补丁且锚点完好**的宏备份"
        "（锚点完好的原始 JS 唯一来源；无可用备份则本守卫无法构造 A08 现场）"
        "‖ 明细：%s" % _mpf.describe_rejections(pick, backups_dir))
    # 自检 1（现由选取本身保证）：源备份的 JS 必须能被 patch_macro_incr 完整重打，
    # 否则 repair_macro 的补丁分支会半途而废，after.patched 恒 False ⇒ 绿色极失去判别力。

    shutil.copy(src, dst)
    tmp = dst + ".tmp"
    with zipfile.ZipFile(dst) as zin, \
            zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for it in zin.infolist():
            data = zin.read(it.filename)
            if it.filename == tm.RELS:
                text = data.decode("utf-8")
                new_text, n = _RID_RELS_RE.subn("", text)
                assert n == 1, (
                    "A08 夹具：rels 中 rIdJDEData Relationship 应恰好 1 条，实为 %d 条"
                    "（备份结构已变，需同步本夹具）" % n)
                assert "rIdJDEData" not in new_text, \
                    "A08 夹具：剥离后 rels 不应残留 rIdJDEData 字样"
                data = new_text.encode("utf-8")
            # ⚠ bin / CT / 其余部件原样透传，一个字节都不动（只动 rels 一处）。
            zout.writestr(it, data)
    os.replace(tmp, dst)

    # 自检 2：复刻出的状态必须正是 A08 现场（与实测标准模板逐字段一致）。
    v = tm.verify_macro(dst)
    assert v.get("has_bin") is True, "A08 夹具：bin 必须在"
    assert v.get("has_content_types_override") is True, "A08 夹具：CT 覆盖必须在"
    assert v.get("has_rels_rid") is False, "A08 夹具：rels 必须缺 rIdJDEData"
    assert v.get("patched") is False, "A08 夹具：宏必须未打补丁"
    assert v.get("ok") is False, "A08 夹具：初始态 verify 必须 ok=False"
    return dst


def test_repair_patch_branch_establishes_rels(tmp_path):
    """A08 主守卫：未修补模板 repair_macro 后 verify ok=True 且 rels 已补建。

    判别力自检：把 repair_macro 里补调的 ensure_macro_relationship 临时注释掉，
    本用例立即判红（after.ok=False / has_rels_rid=False）——修复前实测正是如此；
    复原后复绿。另覆盖二次调用幂等（rels 不重复注入、不产生新备份）。
    """
    dst = _unpatched_no_rels_copy(str(tmp_path / "unpatched_no_rels.xlsm"))
    before = tm.verify_macro(dst)
    assert before.get("has_bin") is True and before.get("patched") is False, \
        "A08 前置：夹具必须是「有 bin 未打补丁」态（走仅打补丁分支）"

    rep = tm.repair_macro(dst)      # 刻意不传 donor=：bin 在，不会走注入分支
    after = rep.get("after") or {}
    assert after.get("ok") is True, (
        "A08 repair 后 verify ok=True（实际 detail=%r）" % after.get("detail"))
    assert after.get("has_rels_rid") is True, \
        "A08 repair 后 workbook rels 必须补建 rIdJDEData"
    assert after.get("patched") is True, "A08 repair 后宏必须已打补丁"
    assert after.get("has_bin") is True, "A08 repair 后 bin 仍在"
    assert rep.get("inject") == "none", \
        "A08 走的是「有 bin 仅打补丁」分支（inject=none），不是 donor 注入分支"
    assert after.get("parts") == before.get("parts"), \
        "A08 修复不增删部件（仅重写 bin 与 rels）"

    # ---- 幂等：rels 恰好一条、二次调用不改动、不产生新备份 ----
    with zipfile.ZipFile(dst) as z:
        rels = z.read(tm.RELS).decode("utf-8", "ignore")
    assert rels.count("rIdJDEData") == 1, \
        "A08 rels 中 rIdJDEData 必须恰好 1 条（重复注入会污染关系表）"

    bak_dir = os.path.join(os.path.dirname(dst), "backups")
    n_bak = len(os.listdir(bak_dir)) if os.path.isdir(bak_dir) else 0

    rep2 = tm.repair_macro(dst)
    after2 = rep2.get("after") or {}
    assert after2.get("ok") is True, "A08 二次 repair 仍 ok=True（幂等）"
    assert rep2.get("patch") == "already" and rep2.get("inject") == "none", \
        "A08 二次 repair 记账为 already/none（无谓改动被跳过）"
    n_bak2 = len(os.listdir(bak_dir)) if os.path.isdir(bak_dir) else 0
    assert n_bak2 == n_bak, \
        "A08 二次 repair 不得产生新备份（已完好即无改动）"
    with zipfile.ZipFile(dst) as z:
        rels2 = z.read(tm.RELS).decode("utf-8", "ignore")
    assert rels2.count("rIdJDEData") == 1, \
        "A08 二次 repair 不得重复注入 rels（恒一条）"


def test_patch_append_next():
    """第十二.N轮：patch 必须把 MF_AppendNextDateColumn 自动续列入口注入，且 is_patched 以
    APPEND_NEXT_VER 判定（老模板无此入口会被识别为未打补丁并重打）。"""
    js = _template_js()
    assert tm.APPEND_NEXT_VER in js, "T6 真实模板已含自动续列入口"
    j2, rep = tm.patch_macro_incr(js)
    assert rep.get("append_next") in ("patched", "already"), \
        "T6 patch 注入 append_next=patched/already"
    assert "function MF_AppendNextDateColumn(" in j2, \
        "T6 patch 后含 function MF_AppendNextDateColumn("
    assert tm.is_patched(j2), "T6 patch 后 is_patched=True"
    # 模拟老模板（无该入口）→ 应被判为未打补丁（从而 repair 会重打补全）
    old = js.replace(tm.APPEND_NEXT_VER, "")
    assert not tm.is_patched(old), "T6 缺自动续列入口的旧宏被判定为未打补丁"


def test_recog_functions_injected_inside_codetext():
    """T7 改名鲁棒回归：[RECOG-V1] 的两个识别函数必须作为"定义"注入到 <codetext> 内部。

    【致命坑 · 2026-08-30】旧实现把 MF_RECOG_FUNC 追加到 new_js 末尾（</document> 之后、
    codetext 之外）。encode_bin 的 _normalize_shell 重建外壳时只取首个 <codetext> 内部内容，
    会整体丢弃 codetext 之外的一切 -> 函数定义丢失、仅残留调用点 -> 改名模板运行时
    调用未定义函数 MF_IsAuxSheet / MF_FindConfigSheet 而崩溃。is_patched 旧版只看标记，
    误判"已打补丁"未能拦住。现同时守卫：定义真实存在 + 位于 codetext 内 + is_patched 含定义检查。
    """
    # （原先这里还 `import glob` 自己扫夹具 —— 选取口径已收进
    #   `tests/_macro_prepatch_fixture.py`，见下面 pick 的调用）

    # 1) 当前世代模板：is_patched（含定义检查）必须为 True，且定义位于 codetext 内
    js = _current_js()
    assert tm.is_patched(js), "T7 当前世代模板 is_patched=True（含定义检查）"
    assert "function MF_IsAuxSheet(" in js, "T7 真实模板含 function MF_IsAuxSheet( 定义"
    assert "function MF_FindConfigSheet(" in js, "T7 真实模板含 function MF_FindConfigSheet( 定义"
    ct_a = js.find("<codetext>")
    ct_b = js.rfind("</codetext>")
    assert ct_a < js.find("function MF_IsAuxSheet(") < ct_b, (
        "T7 定义位于 codetext 内（非末尾外部）：ct_a=%d 定义=%d ct_b=%d"
        % (ct_a, js.find("function MF_IsAuxSheet("), ct_b))

    # 2) 真实 pre-RECOG 备份（含全部锚点、无 RECOG 标记）：patch 必须把定义注入 codetext 内部
    #    用极小 frag 不可行——patch_macro_incr 在缺锚点时会提前 return，到不了 RECOG 分支。
    backups_dir = os.path.join(_PARENT, "data", "backups")
    # 同上：按内容挑「pre-RECOG 且锚点完好、能把 recog 真打到 patched」的备份。
    # ⚠ 这里必须**同时**要求锚点完好：`patch_macro_incr` 在缺锚点时会提前 return，
    #   到不了 RECOG 分支 ⇒ 旧写法挑中锚点缺损那份时，下面 5 条断言里有 4 条会莫名其妙地红
    #   （CI 实测形态：同一提交两次运行结果相反，因为 mtime 全等时选到谁看目录枚举顺序）。
    pick = _mpf.pick_prepatch_backup(backups_dir, tm, require_repatchable=True,
                                     must_not_contain=tm.RECOG_VER,
                                     require_recog_patchable=True)
    # ⚠ 原实现是 `if j2 is not None:` —— 找不到备份就**静默少验 5 条**。已提成硬断言。
    assert pick["path"] is not None, (
        "T7 需要一个 pre-RECOG 且锚点完好的宏备份来做注入测试 ‖ 明细：%s"
        % _mpf.describe_rejections(pick, backups_dir))
    j2, rep = tm.patch_macro_incr(pick["js"])
    assert rep.get("recog") == "patched", "T7 备份 patch 注入 recog=patched"
    assert "function MF_IsAuxSheet(" in j2, "T7 备份 patch 后含 function MF_IsAuxSheet( 定义"
    assert "function MF_FindConfigSheet(" in j2, "T7 备份 patch 后含 function MF_FindConfigSheet( 定义"
    ca = j2.find("<codetext>")
    cb = j2.rfind("</codetext>")
    assert ca < j2.find("function MF_IsAuxSheet(") < cb, (
        "T7 注入的定义位于 codetext 内（非末尾外部，否则编码被丢弃）：ca=%d 定义=%d cb=%d"
        % (ca, j2.find("function MF_IsAuxSheet("), cb))
    assert tm.is_patched(j2), "T7 备份 patch 后 is_patched=True"
    rt = tm.decode_bin(tm.encode_bin(j2))
    assert ("function MF_IsAuxSheet(" in rt and "function MF_FindConfigSheet(" in rt), \
        "T7 往返编码后定义仍在"


def test_safe_rewrite_adds_new_part(tmp_path):
    """safe_rewrite_zip 必须能新增源归档中不存在的部件（注入缺失 bin 的底层保障）。"""
    dst = str(tmp_path / "newpart.xlsm")
    shutil.copy(TPL, dst)
    sentinel = b"__SENTINEL_PART__"
    tm.safe_rewrite_zip(dst, {"xl/__sentinel__.bin": sentinel})
    with zipfile.ZipFile(dst) as z:
        assert "xl/__sentinel__.bin" in z.namelist(), "T5 新增部件已写入"
        assert z.read("xl/__sentinel__.bin") == sentinel, "T5 新增部件内容正确"
        assert len(z.namelist()) == 29, \
            "T5 原部件未被破坏(仍 28)"


def test_encode_bin_escape_roundtrip():
    """守卫 P0 数据损坏修复：decode/encode 必须对称，否则每次"读→改→写"都会吃掉一层实体。

    实证事故：宏内天气 API 的 `&current=temperature_2m` 中 `&curren` 是合法 HTML 实体
    （¤ U+00A4），旧 encode_bin 不转义，回写后再解析就变成 `¤t=temperature_2m`，
    URL 静默损坏、天气查询失效。模板.xlsm 已中招 1 处，另有 29 处裸 & 待被吃。
    """
    def _code(text):
        """取 codetext 内容——外壳由 encode_bin 负责重建，比对语义只需看代码部分。"""
        m = tm._CODETEXT_RE.search(text)
        return m.group(2) if m else text

    # ---- 1) 存储层样例：真实文件里 & 必须已转义为 &amp;（这是"存储层"的正确形态）----
    stored = ('<codemodule name="Module1" id="1">\n<codetext>'
              'var u="https://api.x.com/v1?latitude=39.9&amp;longitude=116.4'
              '&amp;current=temperature_2m&amp;timezone=Asia/Shanghai";\n'
              '</codetext>\n</codemodule>')
    js1 = tm.decode_bin(stored.encode("utf-8"))
    assert "&current=" in js1 and "¤" not in js1, \
        "decode 后 &current 保持原样（未被误吃）"
    js2 = tm.decode_bin(tm.encode_bin(js1))
    assert _code(js1) == _code(js2), (
        "decode/encode 往返幂等（&current 不被吃掉）\n       js1=%r\n       js2=%r"
        % (_code(js1)[:120], _code(js2)[:120]))

    # ---- 2) 核心保护语义：内存里的裸 & 写回存储层必须被转义，下次读取才安全 ----
    # 这是修复的本质：encode_bin 的职责就是把"内存形态"转回"存储形态"。
    js_mem = ('<codemodule name="Module1" id="1">\n<codetext>'
              'var u="?a=1&current=2&key=3";\n'
              '</codetext>\n</codemodule>')
    enc = tm.encode_bin(js_mem).decode("utf-8")
    assert "&amp;current=" in enc and "&amp;key=" in enc, \
        "encode 把裸 & 转义为 &amp;（存储层受保护）"
    back = tm.decode_bin(enc.encode("utf-8"))
    assert _code(back) == _code(js_mem) and "¤" not in back, \
        "受保护后读回内容零损伤（&current 未被吃成 ¤）"
    # 2) 只转义 codetext 内部，XML 结构标签必须原样保留
    enc = tm.encode_bin(js1).decode("utf-8")
    assert "<codemodule" in enc and "<codetext>" in enc and "&lt;codemodule" not in enc, \
        "XML 结构标签未被误转义"
    # 3) 真实模板往返：幂等 + 不产生 ¤
    try:
        a = _template_js()
        b = tm.decode_bin(tm.encode_bin(a).decode("utf-8").encode("utf-8"))
        assert _code(a) == _code(b), \
            "真实模板 模板.xlsm 往返幂等"
        assert b.count("¤") <= a.count("¤"), \
            "真实模板回写后不新增 ¤"
    except Exception as e:
        pytest.fail("真实模板往返  %s: %s" % (type(e).__name__, e))


def test_encode_bin_wps_native_shell():
    """守卫：encode_bin 必须产出 WPS 原生 JSA 格式，否则 WPS 不进入 JS 宏模式。

    实证（2026-08-28）：模板.xlsm 的 JDEData.bin 缺 ``<?xml?>`` / ``<document>`` 根 /
    ``<functionsdata />``，且 codetext 有 174 个裸 ``<``、394 个裸 ``&``、4901 个真实换行。
    WPS 解析整份失败 -> 不加载宏 -> ``app.Run`` 一律 ``0x800a03ec``（与"宏不存在"同码），
    现象即「文件处于默认 VB 环境」。能正常运行的「缓冲区汇总表」四项全齐。
    """
    frag = ('<codemodule name="Module1" id="1">\n'
            '<window cursorpos="762" actived="true" visible="true" />\n'
            '<codetext>var u="?a=1&current=2";\n'
            'if (a < b && c > d) { f(); }\n'
            '</codetext>\n</codemodule>')
    out = tm.encode_bin(tm.decode_bin(frag.encode("utf-8"))).decode("utf-8")

    assert out.lstrip().startswith("<?xml"), "产出 XML 声明"
    assert "<document version=" in out, "产出 <document> 根节点"
    assert "<functionsdata />" in out, \
        "产出 <functionsdata />（WPS 原生必需）"
    assert out.rstrip().endswith("</document>"), "产出 </document> 尾闭合"

    body = re.search(r"(<codetext>)(.*?)(</codetext>)", out, re.S).group(2)
    assert len(re.findall(r"&(?!#?\w+;)", body)) == 0, \
        "codetext 无裸 &"
    assert body.count("<") == 0, "codetext 无裸 <"
    assert body.count("\n") == 0, \
        "codetext 无真实换行（全部实体化）"
    assert "&#x0A;" in body, "换行以 &#x0A; 存储"
    assert "<codemodule" in out and "&lt;codemodule" not in out, \
        "外壳标签未被误转义"
    # 幂等：再往返一次结果不变
    out2 = tm.encode_bin(tm.decode_bin(out.encode("utf-8"))).decode("utf-8")
    assert out == out2, "外壳重建幂等"


def test_dedup_top_functions():
    """守卫：顶层同名函数只保留最后一份——两份并存会让 WPS 打开工作簿即挂死。

    实证（2026-08-28）：补丁注入用版本标记 ``// [APPEND-NEXT-V2]`` 判重，V1->V2 升版时
    标记不匹配，于是追加第二份 ``MF_AppendNextDateColumn`` 而非替换第一份。
    实测对照：两份并存 -> Open 阶段卡死；删掉任一份 -> 宏正常执行。
    """
    src = ("// header\n"
           "function foo() { return 1; }\n"
           "function bar() { return 2; }\n"
           "function foo() { return 3; }\n"
           "function baz() { return 4; }\n")
    out, removed = tm.dedup_top_functions(src)
    assert len(removed) == 1, "检出 1 处重复"
    assert removed and removed[0][0] == "foo", "删除的是 foo"
    assert out.count("function foo(") == 1, "foo 只剩 1 份"
    assert "return 3;" in out and "return 1;" not in out, \
        "保留最后一份（return 3）"
    assert (out.count("function bar(") == 1
            and out.count("function baz(") == 1), "其它函数未受影响"
    assert out.startswith("// header"), "注释头保留"
    # 幂等
    out2, removed2 = tm.dedup_top_functions(out)
    assert out2 == out and not removed2, "去重幂等"

    # 嵌套花括号（字符串 / 注释内含 { }）不得误判边界
    hard = ('function a() {\n'
            '    var s = "}{";\n'
            '    // }{ comment\n'
            '    return s;\n'
            '}\n'
            'function a() {\n    return "v2";\n}\n')
    out3, rem3 = tm.dedup_top_functions(hard)
    assert (out3.count("function a(") == 1 and 'return "v2";' in out3), \
        "花括号配对不受字符串干扰"

def test_strip_top_level_module_export():
    """守卫：剔除模块顶层可执行语句 if (typeof module ...) {...}。

    WPS JSA 模块顶层只允许函数声明；该 Node 兼容导出块会让 WPS 加载模块时挂死
    （实测：删掉这 481 字符后宏立即可用）。
    """
    src = ("function f() { return 1; }\n"
           "// 兼容 Node（测试）的模块导出；WPS 中 module 未定义，此段自然跳过。\n"
           'if (typeof module !== "undefined" && module.exports) {\n'
           "    module.exports = {\n"
           "        MF_DetectSheet: MF_DetectSheet,\n"
           "        MF_ResolveCell: MF_ResolveCell\n"
           "    };\n"
           "}\n"
           "function g() { return 2; }\n")
    out, n = tm.strip_top_level_module_export(src)
    assert n == 1, "剔除 1 处"
    assert "typeof module" not in out, "if(module) 已消失"
    assert "module.exports" not in out, "module.exports 已消失"
    assert "function f()" in out and "function g()" in out, \
        "函数声明保留"
    out2, n2 = tm.strip_top_level_module_export(out)
    assert out2 == out and n2 == 0, "剔除幂等"

def _no_dup_names(js):
    seen, dup = set(), []
    for m in re.finditer(r"^function\s+([A-Za-z_$一-龥][\w$一-龥]*)\s*\(",
                         js, re.M):
        n = m.group(1)
        if n in seen:
            dup.append(n)
        seen.add(n)
    return not dup


def test_patch_purifies_before_return():
    """守卫：patch_macro_incr 返回前必须完成"去重 + 剔顶层语句"，防止再写坏文件。"""
    assert os.path.exists(TPL), "patch 净化（缺模板）"
    js = _template_js()
    new_js, report = tm.patch_macro_incr(js)
    assert _no_dup_names(new_js), \
        "patch 后无重复顶层函数名"
    assert "typeof module" not in new_js, "patch 后无顶层 if(module)"
    out = tm.encode_bin(new_js).decode("utf-8")
    assert out.lstrip().startswith("<?xml") and "<functionsdata />" in out, \
        "patch 产物是 WPS 原生格式"

def test_detect_root_fix():
    """守卫 ROOT FIX（连续日期段过滤 _dcF/_bdF）：is_patched 必须以功能信号判定，
    缺之会被识别为未打补丁（重演逐轮跳日期）；patch_macro_incr 能前向注入恢复。

    实证（2026-08-29）：分析区派生日期公式（=NM2 /=NL2+1）被 MF_DetectSheet 误收为日期列，
    抬高全局最大日期 -> 逐轮追加跳过中间日期。修复后仅保留"从首个日期列起的连续日期段"。

    模拟"未打补丁的旧模板"必须用整体移除 MAIN_FILTER/BLOCK_FILTER 注入块的方式，
    （而非改名 _dcF→_xxF）——改名会残留 BLOCK_FILTER 代码破坏注入锚点 _a2，属测试假象。
    """
    js = _current_js()
    assert tm.is_patched(js), "T7 当前世代模板 is_patched=True（含 _dcF 功能信号）"
    # 模拟缺 DETECT 根因修复：用匹配"已验证模板真实注入文本"的正则整体移除注入块
    # （__fix_detect 写入的注释不含 [DETECT-CONTINUOUS-V1] 标记，与 template_macro 常量不同，
    #  故不能用常量 replace，须用正则按真实文本剥离，恢复原始 _a1/_a2 锚点 + 去掉 _dcF/_bdF）
    MAIN_LIVE = re.compile(r"    // 【ROOT FIX 2026-08-29】只保留.*?    dateCols = _dcF;\n", re.S)
    BLOCK_LIVE = re.compile(r"            // 同样只保留连续日期段.*?            bDates = _bdF;\n", re.S)
    stripped = MAIN_LIVE.sub("", js)
    stripped = BLOCK_LIVE.sub("", stripped)
    assert "_dcF" not in stripped and "_bdF" not in stripped, "T7 移除注入块后 _dcF 消失"
    assert not tm.is_patched(stripped), \
        "T7 缺 _dcF 被判定为未打补丁"
    # 前向应用：patch_macro_incr 应重新注入 _dcF/_bdF
    new_js, rep = tm.patch_macro_incr(stripped)
    assert rep.get("detect_filter") == "patched", "T7 patch 重注 detect_filter=patched"
    assert "_dcF" in new_js, "T7 注入后含 _dcF"
    assert tm.is_patched(new_js), "T7 注入后 is_patched=True"
    # 编码稳定 + 语法
    enc = tm.encode_bin(new_js)
    assert enc.lstrip().startswith(b"<?xml") and b"<functionsdata />" in enc, \
        "T7 注入产物可编码（WPS 原生格式）"

def test_is_patched_accepts_path(current_tpl, tmp_path):
    """守卫 is_patched 的"路径形态"分支（防 footgun）。

    实证（2026-08-29）：曾把模板路径字符串误当 JS 传入 is_patched，路径不含宏标记 ->
    恒返回 False，误判模板"未打补丁"。加固后：传 .xlsm 路径应自动读 bin 解码再判定；
    传解码 JS 不退化；缺 bin 副本 / 非 xlsm 字符串按预期返回 False。"""
    # 1) 传路径：应识别为已打补丁（修复前此处曾被误判为 False）
    assert tm.is_patched(current_tpl), \
        "T8 传 .xlsm 路径 is_patched=True"
    # 2) 传解码后 JS：历史用法不退化
    assert tm.is_patched(_current_js()), "T8 传解码 JS is_patched=True"
    # 3) 损坏副本（缺 bin）：传路径应 False
    bad = str(tmp_path / "bad.xlsm")
    _corrupt_copy(bad)
    assert not tm.is_patched(bad), "T8 缺 bin 副本 is_patched=False"
    # 4) 任意非 xlsm 字符串：按 JS 字面判定（不误触发路径分支），无标记 -> False
    assert not tm.is_patched("这是一段不含任何补丁标记的文本"), \
        "T8 非 xlsm 字符串按 JS 判定=False"


def test_recognition_ambiguity():
    """T9 歧义候选回归：多张结构相同的配置表时，exe 侧确定性选优 + 告警 + 数据表排除副本。

    实证（2026-08-30 加固）：仅按内容指纹识别后，若用户复制配置表得到同名结构副本，
    必须确定性选已知名（_WeatherConfig）而非静默选错；recognition_warnings 必须明示；
    detect_data_sheets 必须把副本当辅助表排除（与宏侧 MF_IsAuxSheet 对齐）。"""
    import openpyxl

    from monitor_tool.core.template_recog import (
        detect_config_sheet_candidates,
        detect_data_sheets,
        recognition_warnings,
    )

    wb = openpyxl.Workbook()
    cfg = wb.active
    cfg.title = "_WeatherConfig"
    keys = ["工作表自动新增数据开关", "SILENT_MODE", "GEN_PERIODS", "GEN_DATE_LIST",
            "ENABLE_MONITOR_FILL", "BATCH_DISPLACEMENT_V", "BATCH_DISPLACEMENT_H",
            "BATCH_WATER_LEVEL", "BATCH_WEATHER", "COL_CITY"]
    for i, k in enumerate(keys, start=1):
        cfg.cell(row=i, column=1, value=k)
        cfg.cell(row=i, column=2, value="true" if k == "SILENT_MODE" else "")
    # 副本：同名结构，但表名非已知名（模拟用户复制配置表）
    dup = wb.create_sheet("配置表副本")
    for i, k in enumerate(keys, start=1):
        dup.cell(row=i, column=1, value=k)
        dup.cell(row=i, column=2, value="true" if k == "SILENT_MODE" else "")
    # 正常监测表（col A 为测点编号，不命中配置签名）
    mon = wb.create_sheet("DB1-地表垂直位移")
    mon.cell(row=1, column=1, value="DB1")
    mon.cell(row=2, column=1, value="DB2")

    chosen, cands = detect_config_sheet_candidates(wb)
    assert len(cands) == 2, "T9 候选数=2（_WeatherConfig + 配置表副本）"
    assert chosen == "_WeatherConfig", "T9 确定性选已知名 _WeatherConfig"
    warns = recognition_warnings(wb)
    assert len(warns) == 1, "T9 返回 1 条配置表歧义告警"
    assert "配置表副本" in warns[0], "T9 告警含「配置表副本」"
    ds = detect_data_sheets(wb)
    assert "配置表副本" not in ds, "T9 数据表不含副本（内容兜底排除）"
    assert "DB1-地表垂直位移" in ds, "T9 数据表含监测表"


# ---------------------------------------------------------------------------
# T11 · E10 根因回归（2026-10-14）：老世代模板缺 _mfDateToSerial / colL 定义。
#
# 真机背景（E10 · P1）：补丁注入的 [TZFIX-BATCH-V1] 表头序列号化代码调用
# _mfDateToSerial，但**老世代**模板宏（2026-08 代 汇总表模板.xlsm）从不定义它，
# 补丁也从未注入定义 ⇒ 补丁后逐轮宏 MF_AppendNextDateColumn 经
# MF_AppendDateColumns 写表头时「引用错误: _mfDateToSerial is not defined」：
# WPS 宏编辑器模态弹窗 + COM DISP_E_EXCEPTION（真机实证 Module1 第4815行 第8列，
# at MF_AppendNextDateColumn (Project:4018:13)），逐轮模式 K≥2 完全不可用。
# 同类隐患 colL（MF_FixRateFormula 列字母）被其自身 try/catch 吞掉、静默失效。
# 修复：_step_21_compat_helpers 按"函数不存在才注入"补定义（新世代模板已自带 → already）。
#
# 判别力：把 _step_21_compat_helpers 从 _PATCH_STEPS 删掉、或把
# _MF_DATE_TO_SERIAL_FUNC / _MF_COLL_FUNC 改空 ⇒ 本用例立即红。
# ---------------------------------------------------------------------------
def test_compat_helpers_injected_for_old_gen_template():
    """T11 老世代形态（缺两个函数定义）打补丁必须补定义，且注入位于 codetext 内、幂等。"""
    from monitor_tool.core import template_patch as _tp

    js = _template_js()  # 新世代夹具：自带两个定义（修复的"对照极"）
    assert "function _mfDateToSerial(" in js and "function colL(" in js, \
        "T11 前置：夹具应自带两个定义（否则本用例失去对照极）"

    # 剥掉两个定义，模拟老世代形态（调用点全部保留）
    for fn in ("function _mfDateToSerial(d) {", "function colL(n) {"):
        blk = _tp.brace_extract(js, fn)
        assert blk, "T11 夹具中未找到 %s（brace_extract 失效？）" % fn
        js = js.replace(blk, "", 1)
    assert "function _mfDateToSerial(" not in js and "function colL(" not in js
    assert tm.is_patched(js) is False, (
        "T11 缺函数定义的坏副本必须判为未打补丁（fail-closed，common.MACRO_PATCH_MARKERS"
        "已登记函数存在性判据——E10 的直接教训：仅版本标记不足以证明已注入）")

    new_js, rep = tm.patch_macro_incr(js)
    assert rep.get("compat_helpers", "").startswith("patched"), \
        "T11 compat_helpers 应报 patched，实际 %r" % rep.get("compat_helpers")
    assert "function _mfDateToSerial(" in new_js, "T11 _mfDateToSerial 定义未注入（E10 复发）"
    assert "function colL(" in new_js, "T11 colL 定义未注入"
    assert tm.is_patched(new_js) is True, "T11 补定义后 is_patched=True"
    # 注入必须在 codetext 内（codetext 之外会被 _normalize_shell 整体丢弃——2026-08-30 致命坑）
    ct_a = new_js.find("<codetext>")
    ct_b = new_js.rfind("</codetext>")
    for fn in ("function _mfDateToSerial(", "function colL("):
        assert ct_a < new_js.find(fn) < ct_b, "T11 %s 必须位于 codetext 内" % fn
    # 序列号换算公式必须与 canonical 宏一致（1899-12-30 基准，本地日期 parts 防时区偏移）
    assert "Date.UTC(1899, 11, 30)" in new_js, "T11 序列号基准错误"

    # 幂等：二次打补丁不重复注入、输出字节一致
    new_js2, rep2 = tm.patch_macro_incr(new_js)
    assert rep2.get("compat_helpers") == "already", "T11 二次 patch 必须 already"
    assert new_js2 == new_js, "T11 二次 patch 输出字节一致"


# ---------------------------------------------------------------------------
# T12 · E08 根因回归（2026-10-14）：老世代模板**单列路径**表头仍写 raw jsDate。
#
# 真机背景（E08 · P0 数据正确性）：[TZFIX-BATCH-V1]（第十六轮）只修了**注入的**
# 批量函数 MF_AppendDateColumns（`hdr.Value2 = _mfDateToSerial(dt)`）；原装单列
# 函数 MF_AppendDateColumn 是老世代宏自带代码，其表头写法是
#   `hdrCell.Value2 = (date instanceof Date) ? date : _mfDateFromStr(dateStr);`
# （逐字取自 2026-08 代 汇总表模板.xlsm，真机取证），写 raw jsDate 会被 WPS 按
# UTC 存成「前一天 16:00」的序列号 ⇒ 单趟路径新表头日期系统性偏移 0.67 天 →
# 「时间间隔」含 0.666… 天小数 → 支撑轴力等表 #DIV/0!（真机实测汇总表 +23、
# 日报表 +56）。修复：_step_12_block_hdr 在块头锚点匹配**之前**把单列路径
# 归一到 _mfDateToSerial(date)（report 键 tzfix_single），锚点 A 随之 2/2 命中。
#
# 判别力：把 _step_12_block_hdr 里的 tzfix_single 替换段删掉 ⇒ 本用例立即红
# （tzfix_single=already、block_hdr=patched(1/2)、raw 写法残留）。已实测。
# ---------------------------------------------------------------------------
def test_single_column_tzfix_for_old_gen_template():
    """T12 老世代单列路径 raw 表头必须被归一到 _mfDateToSerial(date)，且幂等。"""
    js = _template_js()  # 新世代夹具：单列路径已是序列号写法（修复的"对照极"）
    new_line = "    hdrCell.Value2 = _mfDateToSerial(date);"
    # raw 三元写法逐字取自 2026-08 代真实模板的 MF_AppendDateColumn（真机取证）
    old_line = ("    hdrCell.Value2 = (date instanceof Date) ? date : "
                "_mfDateFromStr(dateStr);")
    assert js.count(new_line) == 1, \
        "T12 前置：夹具单列路径应恰 1 处序列号写法（对照极）"
    js_old = js.replace(new_line, old_line, 1)
    assert "_mfDateToSerial(date)" not in js_old or \
        js_old.count(new_line) == 0, "T12 逆向改造后不得残留序列号写法"

    new_js, rep = tm.patch_macro_incr(js_old)
    assert rep.get("tzfix_single") == "patched", \
        "T12 tzfix_single 应报 patched，实际 %r（E08 复发）" % rep.get("tzfix_single")
    # 本夹具是新世代（自带 [BLOCK-HDR-V1]）⇒ block_hdr=already 是正确预期；
    # 「老世代真身（无 BLOCK-HDR）→ 单列归一后锚点 A 补齐 → block_hdr=patched(2/2)」
    # 由真机复验兜底（2026-10-14 E 域重采：真实模板 report 由 1/2 → 2/2）。
    assert rep.get("block_hdr") == "already", \
        "T12 夹具自带 BLOCK-HDR-V1，block_hdr 应为 already，实际 %r" % rep.get("block_hdr")

    # 单列函数体内必须是序列号写法，raw 三元写法必须消失
    blk = tm.brace_extract(new_js, "function MF_AppendDateColumn(ws, date, opts) {")
    assert blk, "T12 未找到 MF_AppendDateColumn 函数体"
    assert new_line in blk, "T12 单列路径未归一到 _mfDateToSerial(date)（E08 复发）"
    assert old_line.strip() not in blk, "T12 raw 三元写法残留"

    # 幂等：二次打补丁 tzfix_single=already、输出字节一致
    new_js2, rep2 = tm.patch_macro_incr(new_js)
    assert rep2.get("tzfix_single") == "already", "T12 二次 patch 必须 already"
    assert new_js2 == new_js, "T12 二次 patch 输出字节一致"


# ---------------------------------------------------------------------------
# T13 · E08b 根因回归（2026-10-14）：_mfShiftCurrentToPrevious 逐行实时读「本次」列，
# 「本次」公式依赖「上次」列时滚动被公式链污染（行2 +1、行6/10 +2 → 上次=本次 →
# 变化速率分母归零 → #DIV/0!；单趟真机实测 汇总表+23、日报表外链+56）。
# 修复：_step_22_shift_snapshot 两段式——先整列快照「本次」，再统一写「上次」。
# 新旧世代宏同病（新世代 canonical 实测同一逐行实时读形态），修复对两代生效。
#
# 判别力：把 _step_22_shift_snapshot 从 _PATCH_STEPS 删掉 ⇒ 本用例立即红
# （shift_snap 缺失、快照结构不存在、旧实时读循环残留）。已实测。
# ---------------------------------------------------------------------------
def test_shift_snapshot_two_phase_for_buggy_roll():
    """T13 滚动函数必须两段化（快照后写回），且幂等。"""
    # 夹具必须是**未打补丁**的 JS（存储模板已被重打为含 SHIFT-SNAP 的新态，
    # 不能再作病根对照极）——与 A08 夹具同源：data/backups/ 的 pre-patch 宏备份。
    # ⚠ 同样改用单一选取口径（锚点完好 = 下面的 shift_snap 才可能真落到 patched）。
    backups_dir = os.path.join(_PARENT, "data", "backups")
    pick = _mpf.pick_prepatch_backup(backups_dir, tm, require_repatchable=True)
    js = pick["js"]
    assert js is not None, (
        "T13 夹具：data/backups/ 下找不到未打补丁且锚点完好的宏备份 ‖ 明细：%s"
        % _mpf.describe_rejections(pick, backups_dir))
    anchor = ("        var cc = cur[key], pc = prev[key];\n"
              "        for (var r = 2; r <= maxRow; r++) {\n"
              "            var v = ws.Cells(r, cc).Value2;\n"
              "            if (v !== null && v !== undefined) ws.Cells(r, pc).Value2 = v;\n"
              "        }")
    assert anchor in js, "T13 前置：夹具应含同款逐行实时读缺陷（病根对照极）"

    new_js, rep = tm.patch_macro_incr(js)
    assert rep.get("shift_snap") == "patched", \
        "T13 shift_snap 应报 patched，实际 %r（E08b 复发）" % rep.get("shift_snap")
    assert "[SHIFT-SNAP-V1]" in new_js, "T13 SHIFT-SNAP-V1 标记未注入"
    assert "_ssSnap" in new_js, "T13 快照结构未注入"
    assert anchor not in new_js, "T13 旧逐行实时读循环残留（缺陷未除）"
    # 快照必须在写回之前（两段式语义）：快照 push 出现在同 key 循环的 Value2 写入之前
    snap_at = new_js.find("_ssSnap.push")
    write_at = new_js.find("ws.Cells(r, pc).Value2 = v;")
    assert 0 < snap_at < write_at, "T13 快照必须先于写回"

    # 幂等：二次打补丁 shift_snap=already，且本步产物不重复、不回退。
    # （不做整串字节断言：A 组回归已登记 F-1——patch_macro_incr 二次施加存在
    #   与本步无关的跨步非幂等（MF_FindConfigSheet 回退硬编码表名），单独跟踪。）
    new_js2, rep2 = tm.patch_macro_incr(new_js)
    assert rep2.get("shift_snap") == "already", "T13 二次 patch 必须 already"
    assert new_js2.count("[SHIFT-SNAP-V1]") == 1, "T13 二次 patch 标记不得重复"
    assert new_js2.count("_ssSnap") >= 1, "T13 二次 patch 快照结构不得丢失"
    assert anchor not in new_js2, "T13 二次 patch 旧实时读循环不得复活"


# ---------------------------------------------------------------------------
# T14 · 补丁符号引用交叉核对（2026-10-14，gp-5 §4-E 建议落地）：
# 静态差分分析——打补丁后的 JS 里，所有 MF_* / _mf* 前缀的**函数调用**与 colL
# 必须在同一个 JS 里有 function 定义。防的是 E10/E08 这一类「标记全在、is_patched
# 判 True，但注入代码调用的符号没有定义 → 运行期引用错误/静默失真」的整族复发：
# 未来任何 _step_* 注入调用了新助手而忘了注入定义，本用例在补丁 authored 时即红。
#
# 判别力：向打补丁后的 JS 注入一个对 _mfNonexistentProbe() 的调用 → 本用例判红；
# 还原 → 绿。已实测。
# ---------------------------------------------------------------------------
_T14_EXTRA_REQUIRED = ("colL",)          # 非前缀约定但属补丁依赖的符号
_T14_KEYWORDS = frozenset(
    "if for while switch catch return typeof new else do function var let const "
    "break continue in of not and or mod".split())


def test_all_called_symbols_have_definitions():
    """T14 打补丁后 JS 的自有命名空间调用必须全部有定义（E10/E08 类缺陷的族级守卫）。"""
    import re as _re

    js = _template_js()  # 存储态 canonical（已含全部 32 项 marker 的权威补丁形态）
    defined = set(_re.findall(r"function\s+([A-Za-z_$][\w$]*)\s*\(", js))

    # 调用点：标识符 + ( ，且前面不是 . / 标识符字符（排除方法调用与属性）
    call_re = _re.compile(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(")
    required = set(_T14_EXTRA_REQUIRED)
    for name in call_re.findall(js):
        if name in _T14_KEYWORDS or name in defined:
            continue
        if name.startswith(("MF_", "_mf")):
            required.add(name)
    missing = sorted(s for s in required if s not in defined)
    assert not missing, (
        "T14 补丁后 JS 存在**无定义的自有命名空间调用**（E10/E08 类缺陷形态）：%s；"
        "补丁注入的每个助手调用都必须有对应 function 定义（_step_* 注入与定义成对）"
        % "、".join(missing))

    # 判别力（注入缺陷判红）：向 JS 塞一个对不存在助手的调用 → 上面必须点名它
    poisoned = js.replace("</codetext>",
                          "\nfunction _poisoned() { return _mfNonexistentProbe(); }\n"
                          "</codetext>", 1)
    p_defined = set(_re.findall(r"function\s+([A-Za-z_$][\w$]*)\s*\(", poisoned))
    p_missing = sorted(
        s for s in
        {m for m in call_re.findall(poisoned)
         if m.startswith(("MF_", "_mf")) and m not in p_defined
         and m not in _T14_KEYWORDS} | set(_T14_EXTRA_REQUIRED)
        if s not in p_defined)
    assert "_mfNonexistentProbe" in p_missing, "T14 判别力失效：注入的未定义调用未被点名"


# --------------------------------------------------------------------------- #
# [WEATHER-REFRESH-V1] 零参天气刷新入口（2026-10-23）
#
# 为什么补：逐轮宏（``MF_AppendNextDateColumn``）**不含天气步**；宏里的天气运行器
# ``WeatherByHeader_Engineering_CrossValidator(sheetName)`` **带参**，而 COM 的
# ``app.Run`` **只认零参函数** ⇒ exe 侧调不动 ⇒ 逐轮产出的报告天气永远是旧值/空。
# ⇒ 模板侧注入一个零参包装（定位天气表 → 激活 → 调天气运行器）。
#
# 判据（行为级，不看源码字面 · ADR-6）：
#   ① 注入**幂等**：二次 patch 字节一致、报告为 "already"；
#   ② 注入后宏**语法合法**（node --check；node 不在场 ⇒ 显式 skip，不静默通过）。
# --------------------------------------------------------------------------- #
def test_zero_arg_weather_entry_is_injected_and_idempotent():
    """零参天气入口必须被注入，且**幂等**（二次 patch 字节一致）。"""
    js = _template_js()
    j2, rep1 = tm.patch_macro_incr(js)
    # "patched" = 本次注入；"already" = 模板本来就带（donor 已打过补丁时）
    assert rep1.get("weather_refresh") in ("patched", "already"), \
        "零参天气入口没被注入（逐轮路径将刷不到天气）：%r" % rep1
    j3, rep2 = tm.patch_macro_incr(j2)
    assert j2 == j3, "零参天气入口注入必须幂等（连续打补丁字节一致）"
    assert rep2.get("weather_refresh") == "already", rep2
    assert tm.is_patched(j2), "注入后 is_patched 应为 True"


def test_zero_arg_weather_entry_keeps_macro_syntactically_valid():
    """注入后的宏必须仍是**合法 JS**（node --check；node 不在场 ⇒ 显式 skip）。"""
    js = _template_js()
    j2, _rep = tm.patch_macro_incr(js)
    rc, err = _node_check(_codetext_only(j2))
    assert rc == 0, "注入零参天气入口后宏语法被破坏：%s" % err


def test_zero_arg_weather_entry_is_required_by_the_marker_list():
    """**零参入口缺失 ⇒ 模板必须被判定为「未打补丁」**（否则老模板永远补不上）。

    这条由 ``MACRO_PATCH_MARKERS`` 单一口径承担：exe 自检与 Web 自检都消费它 ⇒
    缺入口的模板在两侧都会报「缺少零参天气刷新入口」。
    """
    from monitor_tool.core.common import MACRO_PATCH_MARKERS
    toks = [t for t, _ in MACRO_PATCH_MARKERS]
    assert any("WEATHER-REFRESH" in t for t in toks), \
        "零参天气入口的版本标记必须登记进 MACRO_PATCH_MARKERS（清单是唯一权威源）"
    assert any("MF_RefreshWeather" in t for t in toks), \
        "零参天气入口的**函数存在性**也要登记（版本标记不足以证明真的注入了 —— E10 的教训）"


def test_zero_arg_prefill_entry_is_required_by_the_marker_list():
    """**零参预填入口缺失 ⇒ 模板必须被判定为「未打补丁」**。

    同款理由（2026-10-25 · T2 阶段 2 切片②）：宏的预填
    ``_mfPrefillFromPreviousDate(ws, insCol)`` **带参** ⇒ COM 的 ``app.Run``
    （只认零参函数）调不动 ⇒ Python 侧自己插完列后没法让宏填值 ⇒ 必须有零参包装。
    ⇒ 同样由 ``MACRO_PATCH_MARKERS`` 单一口径承担（版本标记 + 函数存在性）。
    """
    from monitor_tool.core.common import MACRO_PATCH_MARKERS
    toks = [t for t, _ in MACRO_PATCH_MARKERS]
    assert any("PREFILL-NEW" in t for t in toks), \
        "零参预填入口的版本标记必须登记进 MACRO_PATCH_MARKERS（清单是唯一权威源）"
    assert any("MF_PrefillNewColumn" in t for t in toks), \
        "零参预填入口的**函数存在性**也要登记（版本标记不足以证明真的注入了 —— E10 的教训）"


def test_prefill_entry_injection_step_is_idempotent_and_before_sanitize():
    """补丁步：幂等（标记 + 函数存在性**双判**）+ 必须排在 sanitize **之前**。

    ⚠ 排在 sanitize 之后 ⇒ 注入的代码会被 ``_normalize_shell`` **整体丢弃**
    （2026-08-30 致命坑，见 ``_step_18_recog`` 注释）⇒ 入口看起来"注入了"、
    实际不存在 ⇒ 运行时才炸。
    """
    from monitor_tool.core import template_steps as ts
    steps = list(ts._PATCH_STEPS)
    names = [getattr(s, "__name__", "?") for s in steps]
    assert "_step_29_prefill_new_column" in names, "零参预填入口的补丁步必须在步表里"
    assert names.index("_step_29_prefill_new_column") < names.index("_step_19_sanitize"), \
        "预填注入步必须排在 sanitize 之前（否则注入内容会被整体丢弃）"

    js = "function dummy() {}\n</codetext>"
    rep: dict = {}
    out, _ = ts._step_29_prefill_new_column(js, rep)
    assert rep.get("prefill_new") == "patched", rep
    assert ts.PREFILL_NEW_VER in out and "function MF_PrefillNewColumn(" in out
    # 幂等：再打一次必须是 "already" 且**不再重复注入**
    rep2: dict = {}
    out2, _ = ts._step_29_prefill_new_column(out, rep2)
    assert rep2.get("prefill_new") == "already", rep2
    assert out2.count("function MF_PrefillNewColumn(") == 1, "重复注入会留下两份同名函数"


# --------------------------------------------------------------------------- #
# [WEATHER-HISTORY-V1] 天气历史窗口放宽（2026-10-23）
#
# 为什么补：宏判「日期无效或超范围」的闸门是 ``dateObj < minD``，
# 而 ``minD = today - SYS.MAX_DAYS_PAST 天``。原值 **365 天** ⇒
# **回填历史期**（本工具主场景：把 2020~2021 年的监测数据补进模板）
# 的日期必然超窗 ⇒ 天气栏恒 N/A、``_RunLog`` 记「API请求总数：0 次」。
#
# 真机对照证据（``logs/_probe_weather_root.py``，用户真实模板）：
#   · 日期格 = 模板自带的 ``2020-08-08`` ⇒ 天气全 N/A、API 0 次；
#   · 日期格 = 本轮推进出来的 ``2026-10-23`` ⇒ **真实天气**
#     （小雨 13°C~22°C / 11.7 km/h）、API 1 次。
# ⇒ 机制本身是好的，**唯一**拦路虎就是这个窗口。
#
# 判据（行为级，不看源码字面 · ADR-6）：
#   ① 窗口被**真的放宽**（读回常量值，不看字面文本）；
#   ② 放宽量**覆盖回填场景**（用户模板距今 4.9 年 ⇒ 至少 5 年）；
#   ③ 补丁**幂等**（二次 patch 字节一致、报告为 "already"）；
#   ④ 改完后宏**语法合法**（node --check）；
#   ⑤ 标记登记进唯一权威源 ⇒ 老模板会被判「未打补丁」从而重打升级。
#   ⑥ **打坏必红**：把窗口改回 365 ⇒ 判据必须判红（证明不是恒真）。
# --------------------------------------------------------------------------- #
def _macro_sys_value(js: str, key: str):
    """从宏 JS 里读出 ``SYS`` 里某个常量的**数值**（不读源码文本做字面断言）。

    口径：取 ``KEY: <数字>,`` 的那一行 → 解析数字。
    这是**行为级**读法：判据关心的是「这个常量的值是多少」，
    而不是「源码里有没有出现某个字符串」。
    """
    import re as _re
    m = _re.search(r"^\s*%s:\s*(\d+)\s*," % _re.escape(key), js, _re.M)
    assert m, "宏里读不到常量 %s（锚点变了？）" % key
    return int(m.group(1))


def test_weather_history_window_is_widened():
    """天气历史窗口必须被放宽到**覆盖回填历史期**（≥5 年）。

    判别力：把 ``MAX_DAYS_PAST`` 改回 365 ⇒ 本条判红。
    """
    js = _template_js()
    j2, rep = tm.patch_macro_incr(js)
    assert rep.get("weather_history") in ("patched", "already"), \
        "天气历史窗口补丁没有执行：%r" % rep
    days = _macro_sys_value(j2, "MAX_DAYS_PAST")
    # 用户真实模板的回填期距今 4.9 年 ⇒ 窗口至少要 5 年（1827 天）
    assert days >= 1827, \
        "天气历史窗口仍是 %d 天 ⇒ 回填历史期（距今 >1 年）的天气恒为 N/A" % days


def test_weather_history_window_patch_is_idempotent():
    """窗口补丁必须幂等（连续打补丁字节一致 + 报告 "already"）。"""
    js = _template_js()
    j2, _rep1 = tm.patch_macro_incr(js)
    j3, rep2 = tm.patch_macro_incr(j2)
    assert j2 == j3, "天气历史窗口补丁必须幂等（连续打补丁字节一致）"
    assert rep2.get("weather_history") == "already", rep2


def test_weather_history_patch_keeps_macro_syntactically_valid():
    """放宽窗口后宏必须仍是**合法 JS**（node --check；node 不在场 ⇒ 显式 skip）。"""
    js = _template_js()
    j2, _rep = tm.patch_macro_incr(js)
    rc, err = _node_check(_codetext_only(j2))
    assert rc == 0, "放宽天气历史窗口后宏语法被破坏：%s" % err


def test_weather_history_marker_is_required_by_the_marker_list():
    """窗口标记必须登记进 ``MACRO_PATCH_MARKERS``（清单是唯一权威源）。

    否则老模板永远补不上窗口 ⇒ 它们的回填期天气会一直是 N/A。
    """
    from monitor_tool.core.common import MACRO_PATCH_MARKERS
    toks = [t for t, _ in MACRO_PATCH_MARKERS]
    assert any("WEATHER-HISTORY" in t for t in toks), \
        "天气历史窗口的版本标记必须登记进 MACRO_PATCH_MARKERS（清单是唯一权威源）"


def test_weather_history_window_judgement_detects_regression():
    """**打坏必红**：把窗口改回 365 ⇒ 判据必须判红（证明上面几条不是恒真）。"""
    js = _template_js()
    j2, _rep = tm.patch_macro_incr(js)
    # 模拟「打坏」：把放宽后的常量改回 365
    broken = j2.replace("MAX_DAYS_PAST: 3650,", "MAX_DAYS_PAST: 365,", 1)
    assert broken != j2, "自检失败：没能把窗口改回 365 ⇒ 判据本身失灵"
    assert _macro_sys_value(broken, "MAX_DAYS_PAST") == 365
    # 判据在「窗口 < 1827 天」时必须判红
    assert _macro_sys_value(broken, "MAX_DAYS_PAST") < 1827, \
        "自检失败：365 天竟然满足回填门槛 ⇒ 判据恒真"


# ---------------------------------------------------------------------------
# 夹具选取口径自身的判别力（§162 轮 · CI 抖动根因）
# ---------------------------------------------------------------------------
def _write_fake_backup(dirpath, epoch, js, mtime=None):
    """在 `dirpath` 里造一枚**只为夹具选取服务**的宏备份（只含 BIN 部件，够读取即可）。"""
    path = os.path.join(dirpath, "模板.xlsm.宏备份_%d.xlsm" % epoch)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(tm.BIN, tm.encode_bin(js))
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def test_prepatch_backup_selection_ignores_mtime_and_picks_anchor_complete(tmp_path):
    """夹具选取必须**只看内容 + 文件名里的 epoch**，不受 mtime 支配。

    为什么会新增这一条（不是凑数，是 CI 实测打出来的）：四份用例原来各自写
    ``sorted(glob(...), key=os.path.getmtime, reverse=True)`` 挑「最新的 pre-patch 备份」。
    本机 mtime 就是真实先后 ⇒ 一直绿。而 CI 的 `data/` 是**夹具镜像整体复制注入**的，
    所有文件 mtime **完全相同** ⇒ 排序退化为「目录枚举顺序」⇒ 挑到谁不确定；一旦挑中
    锚点缺损那份（`模板.xlsm.宏备份_1785995752.xlsm`），A08/T7 当场判红，而同一提交重跑
    又可能绿。⇒ 与工程陷阱清单 **A13**（工作树 sha 跨机两种指纹）同型：**把环境提供的
    稳定性当成判据输入**。

    本用例用**合成**夹具把两种坏形态一次钉死：
      ① mtime 全等（模拟镜像）+ **最新名那枚锚点已缺损** ⇒ 仍必须挑中锚点完好那枚；
      ② 合格候选根本不存在 ⇒ 必须显式返回 None（调用方据此判红），不许"随便给一枚"。
    """
    good_pick = _mpf.pick_prepatch_backup(os.path.join(_PARENT, "data", "backups"), tm,
                                          require_repatchable=True)
    if good_pick["path"] is None:
        pytest.skip("本机/CI 均未提供锚点完好的 pre-patch 宏备份 ⇒ 无法构造合成夹具"
                    "（四要素：原因=%s；责任人=改动 data/backups 夹具源的引入者；"
                    "补跑=在装了模板的机器上重跑本用例；复核=发版 Go/No-Go 核对 skipped 数）"
                    % _mpf.describe_rejections(good_pick, os.path.join(_PARENT, "data", "backups")))
    good_js = good_pick["js"]
    broken_js = good_js[: max(200, len(good_js) // 5)]      # 截断 ⇒ 锚点必然缺损
    assert not tm.is_patched(broken_js), "自检：截断串必须仍是未打补丁态"
    assert not tm.is_patched(tm.patch_macro_incr(broken_js)[0]), \
        "自检失败：截断串竟仍可被重打 ⇒ 本用例的『锚点缺损』极是假的（判据恒真）"

    same_mtime = 1_700_000_000
    d = str(tmp_path / "backups")
    os.makedirs(d)
    # 三枚的摆法是有讲究的：**锚点已缺损**那枚占住"最新名字"（_3000），已打补丁那枚居中（_2000），
    # 唯一合格的那枚最旧（_1000）。
    # ⇒ 旧写法 `sorted(..., key=getmtime, reverse=True)` 在 mtime 全等时会退化成
    #   「目录枚举顺序的逆序」（字母序倒排）⇒ 第一个就是 _3000 那枚锚点缺损的 ⇒ 判红，
    #   正是 CI 实测到的形态；新写法按内容筛 ⇒ 必然稳定回到 _1000，且 rejected 里
    #   两枚的原因都要能说出来（明细可读，也是"看了但拒绝"与"根本没看"的区分点）。
    _write_fake_backup(d, 3000, broken_js, mtime=same_mtime)
    _write_fake_backup(d, 2000, tm.patch_macro_incr(good_js)[0], mtime=same_mtime)
    good_path = _write_fake_backup(d, 1000, good_js, mtime=same_mtime)

    got = _mpf.pick_prepatch_backup(d, tm, require_repatchable=True)
    assert got["path"] == good_path, (
        "夹具选取被 mtime/枚举顺序带偏：应挑锚点完好的 _1000，实为 %r" % got["path"])
    assert got["examined"] == 3, "应看满三枚（跳过≠不看）"
    reasons = dict(got["rejected"])
    assert "锚点" in reasons["模板.xlsm.宏备份_3000.xlsm"], "最新名那枚应因『锚点已缺损』被拒"
    assert "已打补丁" in reasons["模板.xlsm.宏备份_2000.xlsm"], "居中那枚应因『已打补丁』被拒"

    # 反向 leg：合格那枚占**最新名字**（_9000 换成 good）⇒ 也必须只挑内容合格的那枚，
    # 两向都钉，才不会把判据写成"永远挑最新名"或"永远挑最先枚举到的"。
    d2 = str(tmp_path / "backups2")
    os.makedirs(d2)
    _write_fake_backup(d2, 1000, broken_js, mtime=same_mtime)
    _write_fake_backup(d2, 9000, good_js, mtime=same_mtime)
    assert _mpf.pick_prepatch_backup(d2, tm, require_repatchable=True)["path"] \
        .endswith("宏备份_9000.xlsm"), "选取随枚举顺序改变 ⇒ 挑的是顺序不是内容"

    # 无合格候选 ⇒ 显式 None（fail-closed，不许"随便给一枚"把判红变成假绿或错红）
    d3 = str(tmp_path / "backups3")
    os.makedirs(d3)
    _write_fake_backup(d3, 4000, broken_js, mtime=same_mtime)
    none_pick = _mpf.pick_prepatch_backup(d3, tm, require_repatchable=True)
    assert none_pick["path"] is None and none_pick["js"] is None, "没有合格候选却返回了备份"
    assert "锚点" in _mpf.describe_rejections(none_pick, d3), "失败明细必须能指到原因"

    # must_not_contain 轴（T7 要的 pre-RECOG 语义）也要真的生效：
    # 造一枚「未打补丁、但已含 RECOG 标记」的备份 ⇒ 它必须因「已含」被拒，
    # 而不是因「已打补丁」被拒（那样这条轴等于没测）。
    # ⚠ 标记要插进 <codetext> **内部**：整串 JS 是带外壳的，前缀写在壳外会被
    #   encode/decode 往返丢掉（第一版就栽在这里——测了个不存在的输入）。
    _ct_open = "<codetext>"
    _at = good_js.find(_ct_open)
    assert _at >= 0, "自检失败：夹具 JS 里没有 <codetext> 外壳，本轴无法构造"
    with_recog = (good_js[:_at + len(_ct_open)] + "\n" + tm.RECOG_VER
                  + good_js[_at + len(_ct_open):])
    assert not tm.is_patched(with_recog), "自检失败：拼上的串本应仍未打补丁"
    d4 = str(tmp_path / "backups4")
    os.makedirs(d4)
    _p4 = _write_fake_backup(d4, 7000, with_recog, mtime=same_mtime)
    assert tm.RECOG_VER in _mpf.read_backup_js(tm, _p4), \
        "自检失败：往返编码后 RECOG 标记丢了 ⇒ 这条轴测的是不存在的输入"
    skip_pick = _mpf.pick_prepatch_backup(d4, tm, require_repatchable=False,
                                          must_not_contain=tm.RECOG_VER)
    assert skip_pick["path"] is None and tm.RECOG_VER in _mpf.describe_rejections(skip_pick, d4), \
        "must_not_contain 没把已含 RECOG 的备份挡掉"


# ---------------------------------------------------------------------------
# run_all_tests 的退出码契约垫片。
# ⚠ 删掉这段 = 门禁静默失效：`run_all_tests.run_one()` 以子进程跑本脚本并取退出码。
#   ⚠ 本文件历史上有 15 个 `test_*` 函数，但 `_check()` 只往 `_failures` 列表里塞名字、
#     从不 assert —— pytest 收集得到、却**一条都没验**（本项目第四种零判别力形态）。
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "--no-header",
                                  "-p", "no:cacheprovider"]))



def test_prefill_rows_marker_has_discrimination():
    """[PREFILL-ROWS-V1] 判别力：标记缺失必判红；补丁产物不破坏量化版。

    四层证据：
      · 重打后的 JS 含新标记、且 is_patched=True；
      · 预填函数体内循环上界已换成 ``_pfLastRow``（不再整列写幻影行）；
      · 计算块保留 ``prof.maxRow`` 作为**扫描上界与 fail-open 回退**（判不出时
        照旧写，绝不漏写真数据）；
      · 量化版标记 [PREFILL-BATCH-V1] 仍在 ⇒ 新步骤没有覆盖量化改写；
      · 从产物里**剥掉新标记** ⇒ is_patched 判 False（防恒真标记）。
    """
    js = _current_js()
    assert "[PREFILL-ROWS-V1]" in js, "当前世代 JS 必须含有效行保护标记"
    assert "[PREFILL-BATCH-V1]" in js, "重打不得抹掉量化版"
    from monitor_tool.core.template_js_text import brace_extract
    fn = brace_extract(js, "function _mfPrefillFromPreviousDate(ws, insCol) {")
    assert fn, "预填函数存在"
    assert "for (var r = 2; r <= _pfLastRow; r++)" in fn, "循环上界须为有效末行"
    assert "var _pfLastRow = prof.maxRow;" in fn, "计算块须保留原上界作为回退"
    assert "for (var r = 2; r <= prof.maxRow; r++)" not in fn, "不得再按 maxRow 整列写"
    assert tm.is_patched(js)
    stripped = js.replace("[PREFILL-ROWS-V1]", "")
    assert not tm.is_patched(stripped), "剥掉标记必须判未打补丁（否则恒真绿）"


# ---------------------------------------------------------------------------
# §408：宏补丁落盘/校验层的边界（算子级变异首跑 66/85，19 个存活体）
#   覆盖 donor 筛选的备份关键词、注入时的 CT/rels 部件读取与不重复注入、
#   宏关系双形态、整代升级的"只替换 bin"、修复门面与注入失败原因透传。
# ---------------------------------------------------------------------------
_VALID_JSA = (b'<?xml version="1.0" encoding="UTF-8"?><document><codemodule name="Module1">'
              b'<codetext>function MF_DetectSheet(){return 1;}</codetext>'
              b'</codemodule></document>')


def _tiny_xlsm(path, *, bin_bytes=None, ct=None, rels=None):
    """造最小 xlsm：可精确控制 bin / CT / rels 三件套的存在与内容。"""
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(tm.CONTENT_TYPES, ct if ct is not None else
                   '<Types><Default Extension="xml" ContentType="application/xml"/></Types>')
        z.writestr("xl/workbook.xml", "<workbook/>")
        z.writestr(tm.RELS, rels if rels is not None else
                   '<Relationships><Relationship Id="rId1" Target="sheet1.xml"/></Relationships>')
        if bin_bytes is not None:
            z.writestr(tm.BIN, bin_bytes)
    return str(path)


def _read_part(path, name):
    with zipfile.ZipFile(str(path)) as z:
        return z.read(name).decode("utf-8", "ignore")


def test_donor_backup_keyword_is_exact_and_excludes_plain_xlsm(tmp_path):
    """备份候选必须同时满足「.xlsm + 带备份关键词」——两半都不能放宽。

    缺陷背景（§408 存活体 cmp-006 / bool-003）：
      · ``\"宏备份\" in f`` 写成 ``not in`` ⇒ **只含「宏备份」不含「自动备份」**的那类
        历史备份（真实存在）被排除 ⇒ 找不到 donor ⇒ 用户手上的无宏模板修不好；
      · ``endswith(\".xlsm\") and (...)`` 的 ``and`` 写成 ``or`` ⇒ backups 目录里
        任何普通 .xlsm（哪怕不是备份、只是用户顺手放的工作副本）都被当 donor，
        而且按 mtime 取最新时它总赢 ⇒ 注入的是错误来源的宏。
    """
    from monitor_tool.core.template_patch import _find_donor

    target = _tiny_xlsm(tmp_path / "汇总表.xlsm")
    bak = tmp_path / "backups"
    # 只含「宏备份」——两种变异各自的可观测格
    legacy = _tiny_xlsm(bak / "汇总表.宏备份_20260101-000000-000001.xlsm",
                        bin_bytes=_VALID_JSA)
    plain = _tiny_xlsm(bak / "工作副本.xlsm", bin_bytes=_VALID_JSA)
    os.utime(legacy, (1000000, 1000000))
    os.utime(plain, (2000000, 2000000))

    got = _find_donor(target)
    assert got is not None and os.path.basename(got) == os.path.basename(legacy), (
        "必须选中带「宏备份」关键词的历史备份（放宽关键词会漏、放宽 and 会选错成普通副本）；实际=%r" % (got,))


def test_donor_never_picks_the_target_itself(tmp_path):
    """目标自己**即使含宏**也不许被当成 donor（原来那句 `continue` 的短路不能丢）。

    缺陷背景（§408 存活体 bool-005）：``fp == path or not endswith(...) or not isfile(fp)``
    的 ``or`` 写成 ``and`` ⇒ 目标自身三个条件里只有第一个为真 ⇒ 不再 continue
    ⇒ 它被当成候选 donor 返回；修复流程于是"用自己修自己"，报告说注入成功而文件没变。
    """
    from monitor_tool.core.template_patch import _find_donor

    target = _tiny_xlsm(tmp_path / "汇总表.xlsm", bin_bytes=_VALID_JSA)
    assert _find_donor(target) is None, (
        "同目录只有目标自己含宏时必须返回 None（`or`→`and` 会把自己当 donor）；实际=%r"
        % (_find_donor(target),))


def test_inject_reads_donor_and_target_parts_and_keeps_existing_registrations(tmp_path):
    """已有 CT 覆盖 / rels 注册时：**一个字都不许改**，也不许报 `present-but-no-*`。

    缺陷背景（§408 存活体 cmp-011 / cmp-018 / cmp-019 / cmp-021 / bool-007 / bool-009）：
      · donor 侧 ``CONTENT_TYPES in d_names`` 写反 ⇒ 读到空 ⇒ 兜底合成默认 Override
        （丢掉 donor 的真实 ContentType）；
      · 目标 CT/rels 已有的两支 ``not in`` 写成 ``in`` ⇒ 报「present-but-no-jdedata /
        present-but-no-rid」这种自相矛盾的文案（明明在、却说缺）；
      · 两处 ``and`` 写成 ``or`` ⇒ 已有时仍再插一遍 ⇒ 同一声明出现两份。
    """
    from monitor_tool.core.template_patch import inject_macro_from_donor

    donor_ct = ('<Types><Override PartName="/xl/JDEData.bin" '
                'ContentType="application/x-donor-macro"/></Types>')
    donor = _tiny_xlsm(tmp_path / "donor.xlsm", bin_bytes=_VALID_JSA, ct=donor_ct,
                       rels='<Relationships><Relationship Id="rId9" Target="x.xml"/></Relationships>')
    target_ct = ('<Types><Default Extension="xml" ContentType="application/xml"/>'
                 '<Override PartName="/xl/JDEData.bin" ContentType="application/x-target-macro"/></Types>')
    target_rels = ('<Relationships><Relationship Id="rIdJDEData" Target="JDEData.bin"/>'
                   '<Relationship Id="rId1" Target="sheet1.xml"/></Relationships>')
    target = _tiny_xlsm(tmp_path / "汇总表.xlsm", ct=target_ct, rels=target_rels)

    rep = inject_macro_from_donor(target, donor)
    assert rep.get(tm.CONTENT_TYPES) == "skipped", (
        "已有覆盖时不许报 present-but-no-jdedata；实际=%r" % (rep.get(tm.CONTENT_TYPES),))
    assert rep.get(tm.RELS) == "skipped", (
        "已有 rid 时不许报 present-but-no-rid；实际=%r" % (rep.get(tm.RELS),))
    assert _read_part(target, tm.CONTENT_TYPES) == target_ct, "CT 不许被重打/改写"
    assert _read_part(target, tm.RELS) == target_rels, "rels 不许被重打/改写"


def test_inject_missing_registrations_preserves_original_xml_and_donor_override(tmp_path):
    """缺 CT/rels 声明时：补进去、但**原有内容一条不许丢**，且用 donor 的真实声明。

    缺陷背景（§408 存活体 cmp-013 / cmp-014 / cmp-020 / not-008）：
      · 目标侧 ``CONTENT_TYPES in t_names`` / ``RELS in t_names`` 写反 ⇒ 读到空串
        ⇒ 注入后整份 CT / rels 只剩新加的那一条（其它 Default / Relationship 全丢）；
      · ``RELS not in replacements`` 写成 `in` ⇒ 永远不注入 rels（报告也不记账）；
      · ``_insert_before_close`` 的 ``if not xml_text.strip():`` 删掉 `not`
        ⇒ 非空文本走"空文本"分支、直接返回 fragment —— 原 XML 被整个替换。
    """
    from monitor_tool.core.template_patch import inject_macro_from_donor

    donor_ct = ('<Types><Override PartName="/xl/JDEData.bin" '
                'ContentType="application/x-donor-macro"/></Types>')
    donor = _tiny_xlsm(tmp_path / "donor.xlsm", bin_bytes=_VALID_JSA, ct=donor_ct)
    target_ct = '<Types><Default Extension="xml" ContentType="application/xml"/></Types>'
    target_rels = '<Relationships><Relationship Id="rId1" Target="sheet1.xml"/></Relationships>'
    target = _tiny_xlsm(tmp_path / "汇总表.xlsm", ct=target_ct, rels=target_rels)

    rep = inject_macro_from_donor(target, donor)
    assert rep.get(tm.CONTENT_TYPES) == "injected"
    assert rep.get(tm.RELS) == "injected", "缺 rid 时必须补建并记账（`and` 写反会静默不补）"

    ct2 = _read_part(target, tm.CONTENT_TYPES)
    assert "application/x-donor-macro" in ct2, "必须用 donor 的真实声明（读侧写反会合成默认值）"
    assert 'Default Extension="xml"' in ct2, "原有 Default 不许丢"
    rels2 = _read_part(target, tm.RELS)
    assert 'Id="rId1"' in rels2, "原有 Relationship 不许丢"
    assert rels2.count("rIdJDEData") == 1, "新注册恰好一条"


def test_ensure_macro_relationship_accepts_either_single_form(tmp_path):
    """两条宏关系**各自单独存在**就判 already——`or` 写成 `and` 会重复注入。

    缺陷背景（§408 存活体 bool-011）：``_extract_jdedata_relationship(rels)
    or _extract_jde_extension_relationship(rels)`` 的 ``or`` 写成 ``and``
    ⇒ WPS 自己写的那条 ``jdeExtension``（真机常态）不再被认，工具又插一条
    ``rIdJDEData`` ⇒ 关系表出现两条指向同一宏的关系；WPS 保存后再度剥离，
    点修补又插一条，如此往复（用户看到"修了但下次又缺"）。
    """
    from monitor_tool.core.template_patch import ensure_macro_relationship

    for name, rels in (
        ("wps", '<Relationships><Relationship Id="rId17" '
                'Type="http://schemas.wps.cn/jdeExtension" Target="JDEData.bin"/></Relationships>'),
        ("compat", '<Relationships><Relationship Id="rIdJDEData" '
                   'Type="http://schemas.microsoft.com/office/2006/relationships/worksMacro" '
                   'Target="JDEData.bin"/></Relationships>'),
    ):
        path = _tiny_xlsm(tmp_path / ("%s.xlsm" % name), bin_bytes=_VALID_JSA, rels=rels)
        rep = ensure_macro_relationship(path)
        assert rep.get("rels") == "already", (
            "%s 形态单独存在就应判 already；实际=%r" % (name, rep))
        assert _read_part(path, tm.RELS) == rels, "不许重复注入关系"


def test_upgrade_replaces_only_bin_and_honors_explicit_donor(tmp_path, monkeypatch):
    """整代升级：**只替换 bin**，其余部件逐字节保留；显式 donor 不许被默认模板覆盖。

    缺陷背景（§408 存活体 cmp-031 / not-016 / not-018）：
      · ``item.filename == BIN_MACRO`` 写成 ``!=`` ⇒ **除 bin 外所有部件**都被宏字节替换
        ⇒ CT/rels/工作表全毁（文件还能被 zip 打开，但 Excel/WPS 打开即报损坏）；
      · ``if not src:`` 删掉 `not` ⇒ 显式传入的 donor 被默认模板路径覆盖
        ⇒ 用户指定的来源被静默换成别的世代；
      · ``if not src or not os.path.exists(src):`` 的首个 `not` 删掉
        ⇒ 传入**存在**的 donor 反而被判"未找到可用 donor"直接返回失败。
    """
    from monitor_tool.core import template_patch as tp

    monkeypatch.setattr(tp, "_backup_template_before_write", lambda p: str(tmp_path / "bak.xlsm"))
    ct = '<Types><Default Extension="xml" ContentType="application/xml"/></Types>'
    rels = '<Relationships><Relationship Id="rId1" Target="sheet1.xml"/></Relationships>'
    target = _tiny_xlsm(tmp_path / "target.xlsm", bin_bytes=b"old macro", ct=ct, rels=rels)
    donor = _tiny_xlsm(tmp_path / "my_donor.xlsm", bin_bytes=_VALID_JSA)

    rep = tp.upgrade_macro_from_donor(target, donor)
    # ⚠ 不判 rep["ok"]：最小夹具的 CT/rels 本就不含宏声明，verify 必然 ok=False。
    #   判"升级真的用了这份 donor 的宏"这三个产物即可（同时杀 not-016/018）。
    assert rep.get("replaced_js_bytes") == len(_VALID_JSA), (
        "显式有效 donor 必须被真正读取；实际=%r" % (rep,))
    assert rep.get("donor") == donor, "不许把显式 donor 换成默认模板"
    with zipfile.ZipFile(target) as z:
        assert z.read(tm.BIN) == _VALID_JSA, "bin 必须换成 donor 的宏"
        assert z.read(tm.CONTENT_TYPES).decode() == ct, "CT 必须逐字节保留"
        assert z.read(tm.RELS).decode() == rels, "rels 必须逐字节保留"
        assert z.read("xl/workbook.xml") == b"<workbook/>", "其余部件也要保留"


def test_repair_does_not_discard_successful_after_report(tmp_path):
    """补丁修好后 `after` 是 dict —— 不许把它清空、再误判成"补丁修不好"走整代升级。

    缺陷背景（§408 存活体 not-019）：``if not isinstance(after, dict):`` 删掉 `not`
    ⇒ 正常的 verify 报告（dict）被换成空字典 ⇒ ``after.get(\"ok\")`` 为假
    ⇒ repair_macro 无条件调用整代升级 ⇒ 用户只改个 rels 却丢掉自己录制的宏。
    """
    from monitor_tool.core.template_patch import repair_macro

    dst = _unpatched_no_rels_copy(str(tmp_path / "unpatched.xlsm"))
    rep = repair_macro(dst)
    after = rep.get("after") or {}
    assert after.get("ok") is True, "补丁分支修好后 must ok=True；实际=%r" % (after,)
    assert "upgrade" not in rep, (
        "补丁成功时不得触发整代升级（`not` 被删会在这条判红）；实际=%r" % (rep.get("upgrade"),))


def test_inject_failure_names_the_real_reason(tmp_path, monkeypatch):
    """注入失败时报告必须点名真实原因（donor 无 bin），不许退化成"原因未知"。

    缺陷背景（§408 存活体 bool-021）：``str((inj or {}).get(\"bin\", \"\"))`` 的 ``or``
    写成 ``and`` ⇒ 注入报告非空时反而取到空串 ⇒ 报错里只剩「原因未知」
    ⇒ 用户不知道 donor 选错了，反复点修补无效。
    """
    from monitor_tool.core.template_patch import repair_macro

    target = _tiny_xlsm(tmp_path / "target.xlsm")
    donor = _tiny_xlsm(tmp_path / "empty_donor.xlsm")   # 刻意不含 bin
    rep = repair_macro(target, donor=donor)
    err = str(rep.get("error", ""))
    assert "宏注入失败" in err, "必须报注入失败；实际=%r" % (err,)
    assert "donor has no bin" in err, (
        "必须点名真实原因（donor 无 bin），不许是「原因未知」；实际=%r" % (err,))


# ============================================================================
# §441 纯 JS 文本助手的行为判据（此前只在结构拆分测试里被 import，变异 0/34）
# ============================================================================

def _jt():
    from monitor_tool.core import template_js_text as jt
    return jt


def test_js_dedup_keeps_last_top_function_and_reports_removed():
    """同名顶层函数只留最后一份，并如实报删了几行（WPS 会因双份声明挂死）。"""
    jt = _jt()
    js = (
        "function A() {\n  return 1;\n}\n"
        "function B() {\n}\n"
        "function A() {\n  return 2;\n}\n"
    )
    got, removed = jt.dedup_top_functions(js)
    assert removed == [("A", 3)], removed
    assert got.count("function A(") == 1
    assert "return 2" in got and "return 1" not in got


def test_js_dedup_noop_when_single_definitions():
    """只有一个定义 ⇒ 不删、removed 为空（防止把唯一实现删掉）。"""
    jt = _jt()
    js = "function A() {\n}\nfunction B() {\n}\n"
    got, removed = jt.dedup_top_functions(js)
    assert got == js and removed == []


def test_js_strip_module_export_removes_whole_block_including_nested_braces():
    """Node 兼容导出块（内含嵌套花括号）必须整块剔除，且后面的函数要保留。"""
    jt = _jt()
    js = (
        "function A() {\n}\n"
        "if (typeof module !== 'undefined') {\n"
        "  if (module.exports) {\n    module.exports = {A: A};\n  }\n"
        "}\n"
        "function B() {\n}\n"
    )
    got, n = jt.strip_top_level_module_export(js)
    assert n == 1
    assert got == "function A() {\n}\n\nfunction B() {\n}\n", repr(got)
    assert "module.exports" not in got and "if (module.exports)" not in got


def test_js_strip_module_export_noop_when_block_unterminated():
    """只有 `if (typeof module` 但没有 `{` ⇒ 原样返回（不猜、不误删）。"""
    jt = _jt()
    js = "function A() {\n}\nif (typeof module !== 'undefined')\n"
    got, n = jt.strip_top_level_module_export(js)
    assert got == js and n == 0


def test_js_brace_extract_handles_nested_and_missing():
    """按花括号配对截取；嵌套花括号不能提前闭合；找不到起点/左括号 ⇒ None。"""
    jt = _jt()
    js = "function A() {\n  if (x) { y(); }\n}\nfunction B() {\n}\n"
    assert jt.brace_extract(js, "function A") == "function A() {\n  if (x) { y(); }\n}"
    assert jt.brace_extract(js, "function Z") is None
    assert jt.brace_extract("function A()", "function A") is None


def test_js_replace_for_loop_handles_nested_and_unclosed():
    """替换从锚点到配对 `}` 的整段；未闭合 ⇒ None（不改半截）。"""
    jt = _jt()
    js = "before\nfor (var i = 0; i < n; i++) {\n  if (x) { a(); }\n}\nafter"
    assert jt._replace_for_loop(js, "for (var i", "REPLACED") == "before\nREPLACED\nafter"
    assert jt._replace_for_loop("no marker", "for (var i", "X") is None
    assert jt._replace_for_loop("for (var i) {", "for (var i", "X") is None


def test_js_find_block_by_indent_and_unclosed_raises():
    """按缩进找闭合 `}`；缩进不同的 `}` 不算；未闭合必须抛错。"""
    jt = _jt()
    lines = ["function A() {", "    if (x) {", "        y();", "    }", "}"]
    assert jt._find_block(lines, 0) == (0, 4)
    with pytest.raises(ValueError):
        jt._find_block(["function A() {", "    y();"], 0)


def test_js_hoist_nested_tools_to_top_and_is_idempotent():
    """嵌套工具函数上提到顶层；带版本标记时幂等返回原文。"""
    jt = _jt()
    js = (
        "function getExcelConsts() {\n}\n"
        "function initGlobals() {\n"
        "    function isSystemSheet(name) {\n"
        "        return name;\n"
        "    }\n"
        "    var x = 1;\n"
        "}\n"
    )
    got, moved = jt.hoist_nested_functions(js)
    assert moved == ["isSystemSheet"], moved
    assert "\nfunction isSystemSheet(" in got
    assert "    function isSystemSheet(" not in got

    marked = "// [SCOPE-HOIST-V1]\n" + js
    again, moved2 = jt.hoist_nested_functions(marked)
    assert again == marked and moved2 == []


def test_js_strip_module_export_unclosed_last_brace_does_not_crash():
    """导出块只有左括号（文件截断）⇒ 允许整段剔除，但**不许索引越界**。"""
    jt = _jt()
    js = "function A() {\n}\nif (typeof module !== 'undefined') {"
    got, n = jt.strip_top_level_module_export(js)
    assert n == 1
    assert got == "function A() {\n}\n", repr(got)
    assert "typeof module" not in got


def test_js_brace_extract_without_opening_brace_is_none():
    """找到函数名但没有 `{` ⇒ 必须 None（不能从 -1 开始扫）。"""
    jt = _jt()
    assert jt.brace_extract("function A()\nvar x = 1;", "function A") is None


def test_js_replace_for_loop_without_opening_brace_is_none():
    """找到锚点但没有 `{` ⇒ 必须 None（不能从 -1 开始扫）。"""
    jt = _jt()
    assert jt._replace_for_loop("for (var i = 0; i < n; i++)\n", "for (var i", "X") is None


def test_js_hoist_preserves_following_code_and_blank_line():
    """上提后不能吞掉后面的语句；紧跟的空行要删掉但代码要保留。"""
    jt = _jt()
    js = (
        "function getExcelConsts() {\n}\n"
        "function initGlobals() {\n"
        "    function isSystemSheet(name) {\n"
        "        return name;\n"
        "    }\n"
        "\n"
        "    var keep_me = 1;\n"
        "}\n"
    )
    got, moved = jt.hoist_nested_functions(js)
    assert moved == ["isSystemSheet"]
    assert "var keep_me = 1;" in got
    assert "\n\n    var keep_me" not in got


def test_js_hoist_does_not_swallow_following_statement_without_blank():
    """嵌套函数后**没有空行**紧跟代码时，只能上提函数本身，不能把下一行也删掉。"""
    jt = _jt()
    js = (
        "function getExcelConsts() {\n}\n"
        "function initGlobals() {\n"
        "    function isSystemSheet(name) {\n"
        "        return name;\n"
        "    }\n"
        "    var keep_me = 1;\n"
        "}\n"
    )
    got, moved = jt.hoist_nested_functions(js)
    assert moved == ["isSystemSheet"]
    assert "var keep_me = 1;" in got


def test_bin_encoding_rejects_raw_lt():
    """`<codetext>` 内的**裸 `<`** 必须判非法（WPS 只认转义形态）。

    ⚠ 判反的后果（2026-10-18 实测）：把未转义 JSA 写进 `xl/JDEData.bin` 后，
      该文件里**每一个**宏调用都返回"发生意外"，而 `is_patched()` 只看标记串仍报 True
      ⇒ 两个夹具就是这样被静默搞坏的。`body.count("<") > 0` 写成 `< 0` 会恒为 False
      ⇒ 裸 `<` 直接被放行。
    """
    ok = b"<codetext>var a = 1;</codetext>"
    raw_lt = b"<codetext>if (a < b) {}</codetext>"
    escaped = b"<codetext>a &amp;&amp; b</codetext>"
    raw_amp = b"<codetext>a && b</codetext>"
    assert tm._bin_encoding_ok(ok) is True
    assert tm._bin_encoding_ok(raw_lt) is False, "裸 < 必须判非法"
    assert tm._bin_encoding_ok(escaped) is True, "转义形态必须判合法"
    assert tm._bin_encoding_ok(raw_amp) is False, "裸 & 必须判非法"

def test_p1_fixrate_gate_step_injects_helper_guard_and_is_idempotent():
    """P1 抑制门步骤：注入 helper+guard、幂等、单缺一侧也能补齐、缺锚点显式报错。"""
    from monitor_tool.core.template_js_text import brace_extract
    from monitor_tool.core.template_steps_extras import (
        P1_FIXRATE_GATE_HELPER,
        P1_FIXRATE_GATE_VER,
        _step_31_p1_fixrate_gate,
    )
    base = ("function MF_FixRateFormula() {\n    var fixed = 0;\n    return fixed;\n}\n"
            "function other() { return 1; }\n")
    rep = {}
    js, stop = _step_31_p1_fixrate_gate(base, rep)
    assert stop is False and rep["p1_fixrate_gate"] == "patched"
    assert P1_FIXRATE_GATE_VER in js and "function MF_IsP1Takeover(" in js
    fn = brace_extract(js, "function MF_FixRateFormula() {")
    assert fn is not None and P1_FIXRATE_GATE_VER in fn
    rep2 = {}
    js2, stop2 = _step_31_p1_fixrate_gate(js, rep2)
    assert stop2 is False and rep2["p1_fixrate_gate"] == "already" and js2 == js
    # 只有 helper、缺 guard ⇒ 补 guard 并保留 helper
    only_helper = P1_FIXRATE_GATE_HELPER + "\n" + base
    rep3 = {}
    js3, stop3 = _step_31_p1_fixrate_gate(only_helper, rep3)
    assert stop3 is False and rep3["p1_fixrate_gate"] == "patched"
    assert P1_FIXRATE_GATE_VER in (brace_extract(js3, "function MF_FixRateFormula() {") or "")
    # 只有 guard、缺 helper ⇒ 注入 helper 且不重复加 guard
    guard = ('function MF_FixRateFormula() {\n    // [P1-FIXRATE-GATE-V1] guard\n'
             '    if (typeof MF_IsP1Takeover === "function" && MF_IsP1Takeover()) return "x";\n}')
    rep4 = {}
    js4, stop4 = _step_31_p1_fixrate_gate(guard + "\n", rep4)
    assert stop4 is False and rep4["p1_fixrate_gate"] == "patched"
    assert "function MF_IsP1Takeover(" in js4
    assert js4.count(P1_FIXRATE_GATE_VER) == 1
    # 缺 MF_FixRateFormula 锚点 ⇒ 显式报错并停止
    rep5 = {}
    _no_anchor, stop5 = _step_31_p1_fixrate_gate("var x = 1;", rep5)
    assert stop5 is True and rep5["p1_fixrate_gate"].startswith("error:")
