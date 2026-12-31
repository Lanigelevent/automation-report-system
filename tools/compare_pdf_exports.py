# -*- coding: utf-8 -*-
"""比对两份 PDF 是否等价 —— 用于验证「COM 直出」与「WPS 原生对话框」产物是否一致。

设计要点
--------
1. **零依赖结构比对（默认，必跑）**：直接从 PDF 原始字节解析每页 MediaBox，
   比对页数、每页尺寸与方向序列。这能抓出最致命的差异——页数不符、方向错乱、
   纸张尺寸变化。不需要任何第三方库。
2. **像素级比对（--pixel，可选）**：需要 PyMuPDF（`import fitz`）。把两份 PDF
   按相同 DPI 渲染成位图后逐像素求差异率。这能抓出边距、缩放、字体等细微差别。
   库缺失时自动跳过并明确提示，不影响结构比对结论。

用法
----
    py -3 tools/compare_pdf_exports.py <A.pdf> <B.pdf>
    py -3 tools/compare_pdf_exports.py <A.pdf> <B.pdf> --semantic   # G-3 的 PDF 层：文字 + 表格线
    py -3 tools/compare_pdf_exports.py <A.pdf> <B.pdf> --pixel --dpi 200
    py -3 tools/compare_pdf_exports.py --selftest                    # 双向判别力五格（合成 PDF）

退出码
------
    0  一致（结构相同；若启用像素比对则差异率也在阈值内）
    1  存在差异
    2  无法比较（文件缺失 / 解析失败）
"""
from __future__ import annotations

# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass


import os
import re
import sys
import zlib

# 像素差异率阈值：低于此值视为「等同」。
# 依据：PDF 渲染存在抗锯齿与浮点舍入噪声，完全相同的内容在两次渲染间也会有
# 极小比例的差异；0.1% 足以放行噪声、同时抓住任何真实的版式偏移。
PIXEL_DIFF_TOLERANCE = 0.001

# 页尺寸容差（PDF 点，1pt = 1/72 英寸 ≈ 0.35mm）。
# 依据：实测 COM 直出与对话框导出的同一份日报表，第 2 页为
# 595.4x841.7 vs 595.2x841.9 —— 差 0.2pt，纯属浮点舍入，
# 内容版式完全一致。若不容差会把噪声误报为版式差异。
PAGE_SIZE_TOLERANCE_PT = 1.0

_MEDIABOX_RE = re.compile(
    rb"/MediaBox\s*\[\s*([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\s*\]")


def _extract_mediaboxes(path):
    """从 PDF 提取每页 (宽, 高)。兼容对象流压缩（解压后再找）。

    返回 list[(w, h)]；解析失败返回 None。
    """
    try:
        data = open(path, "rb").read()
    except Exception:
        return None
    boxes = _MEDIABOX_RE.findall(data)
    if not boxes:
        # 对象流压缩：解压所有 FlateDecode 流后再检索
        blob = b""
        for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
            try:
                blob += zlib.decompress(m.group(1))
            except Exception:
                continue
        boxes = _MEDIABOX_RE.findall(blob)
    if not boxes:
        return None
    out = []
    for a, b, c, d in boxes:
        try:
            out.append((abs(float(c) - float(a)), abs(float(d) - float(b))))
        except Exception:
            return None
    return out


def _orient(w, h):
    return "横" if w > h else ("纵" if h > w else "方")


def structural_compare(pa, pb):
    """零依赖结构比对。返回 (ok, 报告行列表)。"""
    lines = []
    a, b = _extract_mediaboxes(pa), _extract_mediaboxes(pb)
    if a is None or b is None:
        which = pa if a is None else pb
        if a is None and b is None:
            which = "%s 与 %s" % (pa, pb)
        return None, ["无法解析 MediaBox：%s" % which]

    lines.append("页数        : A=%d  B=%d  %s"
                 % (len(a), len(b), "一致" if len(a) == len(b) else "!! 不一致"))
    sa = [_orient(w, h) for w, h in a]
    sb = [_orient(w, h) for w, h in b]
    lines.append("页序方向    : A=%s" % "".join(sa))
    lines.append("              B=%s  %s" % ("".join(sb),
                                             "一致" if sa == sb else "!! 不一致"))

    ok = (len(a) == len(b)) and (sa == sb)

    # 逐页尺寸（页数一致时才逐页比；带容差，放行浮点舍入噪声）
    if len(a) == len(b):
        def _big(x, y):
            return abs(x[0] - y[0]) > PAGE_SIZE_TOLERANCE_PT \
                or abs(x[1] - y[1]) > PAGE_SIZE_TOLERANCE_PT
        mism = [(i + 1, a[i], b[i]) for i in range(len(a)) if _big(a[i], b[i])]
        tiny = [(i + 1, a[i], b[i]) for i in range(len(a))
                if a[i] != b[i] and not _big(a[i], b[i])]
        if mism:
            ok = False
            lines.append("页尺寸差异  : %d 页超出容差(%.1fpt)" % (len(mism), PAGE_SIZE_TOLERANCE_PT))
            for i, x, y in mism[:8]:
                lines.append("    第%2d页  A=%.1fx%.1f  B=%.1fx%.1f" % (i, x[0], x[1], y[0], y[1]))
        else:
            lines.append("页尺寸      : 全部一致（容差 %.1fpt）" % PAGE_SIZE_TOLERANCE_PT)
        if tiny:
            lines.append("页尺寸噪声  : %d 页有 <%.1fpt 舍入差（可忽略）"
                         % (len(tiny), PAGE_SIZE_TOLERANCE_PT))
            for i, x, y in tiny[:4]:
                lines.append("    第%2d页  A=%.1fx%.1f  B=%.1fx%.1f" % (i, x[0], x[1], y[0], y[1]))

    try:
        lines.append("文件大小    : A=%.0f KB  B=%.0f KB  差 %.1f%%"
                     % (os.path.getsize(pa) / 1024, os.path.getsize(pb) / 1024,
                        abs(os.path.getsize(pa) - os.path.getsize(pb))
                        / max(1.0, os.path.getsize(pa)) * 100))
    except Exception:
        pass
    return ok, lines


#: 表格线坐标容差（PDF 点）。G-3 的判据来自交付红线「PDF 版式与人工一致」——
#: 半个点是 A4 上肉眼可辨的表格线错位阈值；再放宽等于放弃这条红线。
VECTOR_TOLERANCE_PT = 0.5


def _norm_text(page):
    """文字层归一：只在换行形态与行尾空白上归一，**内容逐字保留**。

    ⚠ 不归一字、不改大小写：G-3 的语义层要求"正常"与"报警"必须判不同。
    """
    text = page.get_text("text").replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n"))


def _vectors(page):
    """抽页面里的矢量线段/矩形边，按坐标排序。

    忽略两条边都 <2pt 的退化线段（字体边缘与抗锯齿噪声，不是表格线）。
    """
    out = []
    for drawing in page.get_drawings():
        for item in drawing.get("items", ()):
            op = item[0]
            if op == "l":
                p1, p2 = item[1], item[2]
                seg = (p1.x, p1.y, p2.x, p2.y)
            elif op == "re":
                rect = item[1]
                seg = (rect.x0, rect.y0, rect.x1, rect.y1)
            else:
                continue
            if abs(seg[2] - seg[0]) < 2 and abs(seg[3] - seg[1]) < 2:
                continue
            out.append(seg)
    return sorted(out)


def semantic_compare(pa, pb):
    """**G-3 的 PDF 层**：文字层逐字 + 表格线坐标（±0.5pt）比对。

    与 `structural_compare`（MediaBox）和 `pixel_compare`（位图）互补：
    这层能抓"文字改了一个字 / 表格线挪了 1pt"，而前两层都看不见。

    ⚠ 元数据（创建/修改时间、生成器串、字体子集名、XMP、/ID）**不参与**比对 ——
    那正是"只改时间戳仍绿"这条反向格要守的东西；用字节哈希比会得到一条永远红的判据。

    返回 `(ok|None, lines)`；`None` = PyMuPDF 不可用（显式跳过，不冒充通过）。
    """
    try:
        import fitz  # PyMuPDF
    except ImportError as exc:
        return None, ["跳过语义比对：PyMuPDF 不可用（%s）—— 未验，不是通过" % exc]
    try:
        da, db = fitz.open(pa), fitz.open(pb)
    except Exception as exc:
        return False, ["语义比对失败：无法打开 PDF（%s）" % exc]
    lines = []
    try:
        if da.page_count != db.page_count:
            return False, ["语义比对：页数不同（A=%d B=%d）"
                           % (da.page_count, db.page_count)]
        text_bad, vec_bad = [], []
        for i in range(da.page_count):
            if _norm_text(da[i]) != _norm_text(db[i]):
                text_bad.append(i + 1)
            va, vb = _vectors(da[i]), _vectors(db[i])
            if len(va) != len(vb):
                vec_bad.append((i + 1, "线数 %d≠%d" % (len(va), len(vb))))
                continue
            used = [False] * len(vb)
            shifted = 0
            for seg in va:
                best, dist = None, float("inf")
                for j, other in enumerate(vb):
                    if used[j]:
                        continue
                    d = max(abs(seg[k] - other[k]) for k in range(4))
                    if d < dist:
                        best, dist = j, d
                if best is None or dist > VECTOR_TOLERANCE_PT:
                    shifted += 1
                else:
                    used[best] = True
            if shifted:
                vec_bad.append((i + 1, "%d 条偏移 >%.1fpt" % (shifted, VECTOR_TOLERANCE_PT)))
        if text_bad:
            lines.append("文字层差异  : 第 %s 页（归一后逐字比）"
                         % "、".join(map(str, text_bad[:8])))
        else:
            lines.append("文字层      : 全部逐字一致（仅归一换行 / 行尾空白）")
        if vec_bad:
            lines.append("表格线差异  : " + "；".join(
                "第%d页 %s" % (p, why) for p, why in vec_bad[:8]))
        else:
            lines.append("表格线      : 全部一致（容差 %.1fpt）" % VECTOR_TOLERANCE_PT)
        return (not text_bad and not vec_bad), lines
    finally:
        try:
            da.close(); db.close()
        except Exception:
            pass


def _selftest():
    """G-3 双向判别力：注入必红 + 无关差异必绿。**不碰任何真实业务数据**。

    五格：
      ① 同一份 PDF 自比 ⇒ 绿（防"恒红"）
      ② 只改创建时间 ⇒ **仍绿**（证明元数据剥离有效）
      ③ 改一个字（正常→报警） ⇒ 红
      ④ 表格线移 2pt ⇒ 红
      ⑤ 表格线移 0.2pt（容差内） ⇒ 绿（防止把噪声判成回归）
    """
    import tempfile

    try:
        import fitz
    except ImportError as exc:
        print("!! PyMuPDF 不可用，selftest 无法跑（%s）" % exc)
        return 2

    def make(path, text, line_y=100.0, creation=None):
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        # 必须显式用 CJK 内置字体：fitz 默认 helv 会把中文画成 "··· ··"
        # ⇒ 两个不同文本提取出来一样，"改一个字"那格会假绿（实测踩到）。
        page.insert_text((72, 72), text, fontname="china-s")
        page.draw_line((72, line_y), (523, line_y), color=(0, 0, 0), width=0.5)
        if creation:
            doc.set_metadata({"creationDate": creation})
        doc.save(path)
        doc.close()

    tmp = tempfile.mkdtemp(prefix="pdf_semantic_selftest_")
    base = os.path.join(tmp, "base.pdf")
    cases = {}
    try:
        make(base, "监测点 正常")
        cases["时间戳不同"] = os.path.join(tmp, "meta.pdf")
        make(cases["时间戳不同"], "监测点 正常", creation="D:20261201000000+08'00'")
        cases["文字不同"] = os.path.join(tmp, "text.pdf")
        make(cases["文字不同"], "监测点 报警")
        cases["线移2pt"] = os.path.join(tmp, "line2.pdf")
        make(cases["线移2pt"], "监测点 正常", line_y=102.0)
        cases["线移0.2pt"] = os.path.join(tmp, "line02.pdf")
        make(cases["线移0.2pt"], "监测点 正常", line_y=100.2)

        # (名称, 判据实测值, 期望值) —— 期望值必须是**独立写死的常量**，
        # 不能从判据自己推出来，否则就是恒真断言（本仓反复在治的形态）。
        expect = [
            ("同一份自比", semantic_compare(base, base)[0], True),
            ("只改时间戳", semantic_compare(base, cases["时间戳不同"])[0], True),
            ("改一个字", semantic_compare(base, cases["文字不同"])[0], False),
            ("表格线移 2pt", semantic_compare(base, cases["线移2pt"])[0], False),
            ("表格线移 0.2pt", semantic_compare(base, cases["线移0.2pt"])[0], True),
        ]
        passed = 0
        for name, actual, wanted in expect:
            good = actual is wanted
            print("  [%s] %s" % ("OK" if good else "FAIL", name))
            passed += good
        print("----- selftest %d/%d -----" % (passed, len(expect)))
        return 0 if passed == len(expect) else 1
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def pixel_compare(pa, pb, dpi):
    """像素级比对。返回 (ok|None, 报告行列表)。None = 库缺失，跳过。"""
    try:
        import fitz  # PyMuPDF
    except Exception as e:
        return None, ["跳过像素比对：PyMuPDF 不可用（%s）。可 `pip install PyMuPDF` 后重试。" % e]

    try:
        da, db = fitz.open(pa), fitz.open(pb)
    except Exception as e:
        return False, ["像素比对失败：无法打开 PDF（%s）" % e]

    lines = []
    try:
        if da.page_count != db.page_count:
            return False, ["像素比对：页数不同（A=%d B=%d），无法逐页比对"
                           % (da.page_count, db.page_count)]
        mat = fitz.Matrix(dpi / 72.0, dpi / 72.0)
        worst, worst_page = 0.0, 0
        for i in range(da.page_count):
            try:
                pix_a = da[i].get_pixmap(matrix=mat)
                pix_b = db[i].get_pixmap(matrix=mat)
            except Exception as e:
                return False, ["像素比对失败：第 %d 页渲染出错（%s）" % (i + 1, e)]
            if (pix_a.width, pix_a.height) != (pix_b.width, pix_b.height):
                return False, ["像素比对：第 %d 页渲染尺寸不同 "
                               "(A=%dx%d B=%dx%d) —— 版式已不同"
                               % (i + 1, pix_a.width, pix_a.height,
                                  pix_b.width, pix_b.height)]
            ba, bb = pix_a.samples, pix_b.samples
            total = len(ba)
            if total == 0:
                continue
            # 逐字节求不同比例（灰度/RGB 均适用；不含 alpha 时 samples 为 RGB 三元组）
            diff = sum(1 for x, y in zip(ba, bb) if x != y)
            ratio = diff / float(total)
            if ratio > worst:
                worst, worst_page = ratio, i + 1
        lines.append("像素差异率  : 最大 %.4f%%（第 %d 页），阈值 %.2f%%"
                     % (worst * 100, worst_page, PIXEL_DIFF_TOLERANCE * 100))
        return (worst <= PIXEL_DIFF_TOLERANCE), lines
    finally:
        try:
            da.close(); db.close()
        except Exception:
            pass


def main(argv):
    if "--selftest" in argv:
        return _selftest()
    args = []
    pixel = False
    semantic = False
    dpi = 200
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--pixel":
            pixel = True
        elif a == "--semantic":
            semantic = True
        elif a == "--dpi" or a.startswith("--dpi="):
            raw = a.split("=", 1)[1] if a.startswith("--dpi=") else (
                argv[i + 1] if i + 1 < len(argv) else None)
            if a == "--dpi" and raw is not None:
                i += 1
            try:
                dpi = int(raw)
            except (TypeError, ValueError):
                print("!! --dpi 参数无效，使用默认 200")
                dpi = 200
        elif a.startswith("--"):
            pass
        else:
            args.append(a)
        i += 1

    if len(args) != 2:
        print(__doc__)
        return 2
    pa, pb = args
    if not (os.path.exists(pa) and os.path.exists(pb)):
        print("!! 文件不存在：%s / %s" % (pa, pb))
        return 2

    print("=" * 60)
    print("A: %s" % pa)
    print("B: %s" % pb)
    print("=" * 60)

    ok, lines = structural_compare(pa, pb)
    print("\n【结构比对】")
    for ln in lines:
        print("  " + ln)
    if ok is None:
        print("\n结论：无法解析，比较中止。")
        return 2

    verdict = ok
    if pixel:
        pok, plines = pixel_compare(pa, pb, dpi)
        print("\n【像素比对】")
        for ln in plines:
            print("  " + ln)
        if pok is False:
            verdict = False
        # pok is None（库缺失）时不改变结论，仅提示

    semantic_skipped = False
    if semantic:
        sok, slines = semantic_compare(pa, pb)
        print("\n【语义比对（G-3 PDF 层）】")
        for ln in slines:
            print("  " + ln)
        if sok is False:
            verdict = False
        elif sok is None:
            semantic_skipped = True

    print("\n" + "=" * 60)
    if semantic_skipped:
        print("结论：已跑的层一致，但**语义层未验**（PyMuPDF 不可用）—— 未验，不是通过。")
        return 2
    if verdict:
        print("结论：一致 —— 两种导出方式的产物在结构与版式上等价。")
        return 0
    print("结论：存在差异 —— 请人工核对上述差异项后再决定是否切换导出方式。")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
