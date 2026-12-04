# -*- coding: utf-8 -*-
"""PDF 保真四层判据**骨架**（路线图 S8 / 手册 T05 / §370）。

为什么需要
----------
项目的红线是「PDF 版式与人工一致」，此前的证据是**一次性实测**（同一渲染引擎下
8/8 页方向一致、像素差 0.0000%）。一次性实测不能挡回归：环境换了字体、WPS 版本升级、
PageSetup 被改，都可能悄悄漂移。这里把那句实测升级成**可重复跑的判据**。

四层（按"能不能判"分级，不把没验的算成通过）
-------------------------------------------
1. **语义层（零容忍）**：页数、每页 MediaBox 宽/高、旋转角、归一化文本哈希。
   任意一项不同即 FAIL(1) —— 这是"少一页/改一页方向"这类实质差异，必须挡住。
2. **像素层（漂移信号）**：固定 DPI（默认 150）渲染 ↔ 基线 PNG 做 Pillow RMS。
   阈值写进环境指纹（**连续 3 次同输入取 RMS 上界**校准），**不写死 0**
   （WPS 渲染有天然抖动；写死 0 会把正常抖动判成回归，重蹈 §334 的覆辙）。
3. **环境层**：渲染器 / PDF 库 / Pillow 版本、locale、DPI、RMS 阈值写进
   ``environment.json``；不一致 ⇒ SKIP(2)「基线不可比」，**不是通过**。
4. **基线审批**：只在显式 ``--update --confirm-update`` 时才写基线，并打印 diff 摘要；
   **绝不**"有 diff 就自动更新基线"（那会复制 §334 的假红教训）。

退出码：0 = PASS；1 = FAIL（语义差异 / 像素 RMS 超阈）；2 = SKIP（基线或依赖缺失、
环境不可比）—— **2 绝不可读成通过**。

依赖
----
语义层需要 ``pypdf``；像素层另需 ``PyMuPDF`` + ``Pillow``。两者都不在主交付 venv 里，
用隔离工具环境跑::

    deliverables/_tools_venv/Scripts/python.exe tools/_verify_pdf_fidelity.py \\
        --pdf <待验.pdf> --baseline tests/pdf_baseline/<模板>/<渲染器>/<WPS版本>

判别力自检（``--selftest``）用 pypdf 现场造合成 PDF，不碰任何真实业务数据。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = 1
DEFAULT_DPI = 150
DEFAULT_RMS_MAX = 2.0  # 仅用于自检；真实基线必须由 3 次同输入实测校准后写入


def _problems() -> list[str]:
    return []


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _versions() -> dict[str, str]:
    """现取依赖版本，不做缓存（环境换了要当场看见）。"""
    import importlib.metadata as md

    out: dict[str, str] = {}
    for name in ("pypdf", "pdfplumber", "pymupdf", "pillow"):
        try:
            out[name] = md.version(name)
        except md.PackageNotFoundError:
            out[name] = "MISSING"
    return out


def normalized_text_hash(text: str) -> str:
    """归一化文本哈希：NFKC + 折叠所有空白 ⇒ 排版空白变化不误报，文字变化必报。"""
    norm = unicodedata.normalize("NFKC", text or "")
    norm = re.sub(r"\s+", " ", norm).strip()
    return _sha(norm.encode("utf-8"))


def semantic_of(path: str | Path) -> dict[str, Any]:
    """语义指纹：页数 + 每页尺寸/旋转/文本哈希（pypdf 单一来源）。

    读不出来就抛（fail-closed）——"读不到"绝不能被当成"版式一致"。
    """
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages: list[dict[str, Any]] = []
    for idx, page in enumerate(reader.pages):
        box = page.mediabox
        pages.append({
            "index": idx,
            "width": round(float(box.width), 3),
            "height": round(float(box.height), 3),
            "rotation": int(page.get("/Rotate", 0) or 0),
            "text_sha256": normalized_text_hash(page.extract_text() or ""),
        })
    return {"page_count": len(pages), "pages": pages}


def semantic_diff(base: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """逐页对账；返回人话差异列表（空 = 语义层通过）。"""
    bad: list[str] = []
    if base.get("page_count") != now.get("page_count"):
        bad.append("页数 %s → %s" % (base.get("page_count"), now.get("page_count")))
    b_pages = base.get("pages") or []
    n_pages = now.get("pages") or []
    for idx in range(min(len(b_pages), len(n_pages))):
        b, n = b_pages[idx], n_pages[idx]
        for key, label in (("width", "宽"), ("height", "高"), ("rotation", "旋转角"),
                           ("text_sha256", "文本哈希")):
            if b.get(key) != n.get(key):
                bad.append("第 %d 页 %s %r → %r" % (idx + 1, label, b.get(key), n.get(key)))
    return bad


def render_pages(path: str | Path, dpi: int = DEFAULT_DPI) -> tuple[list[Any] | None, str]:
    """固定 DPI 渲染成 Pillow Image；依赖缺失返回 ``(None, 原因)``（调用方按 SKIP 处理）。"""
    try:
        # pymupdf ≥2 把 `fitz` 标成 deprecated；优先新名字，旧版回退
        try:
            import pymupdf as fitz  # noqa: PLC0415 - 只在真有 PDF 时导入
        except ImportError:
            import fitz  # noqa: PLC0415
        from PIL import Image  # noqa: PLC0415
    except ImportError as exc:
        return None, "像素层依赖缺失（%s）⇒ 未核查，不是通过" % exc
    doc = fitz.open(str(path))
    images: list[Any] = []
    for page in doc:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        images.append(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
    return images, ""


def image_rms(a: Any, b: Any) -> float:
    """两图 RMS（逐通道取最大）；尺寸不同直接判红（不缩放，缩放会掩盖版式变化）。"""
    from PIL import ImageChops, ImageStat  # noqa: PLC0415

    if a.size != b.size:
        return float("inf")
    stat = ImageStat.Stat(ImageChops.difference(a, b))
    return max(float(x) for x in stat.rms)


def pixel_diff(pdf: str | Path, baseline_dir: Path, env: dict[str, Any],
               render: Callable[[str | Path, int], tuple[list[Any] | None, str]] = render_pages
               ) -> tuple[list[str], list[str], float]:
    """像素层：返回 ``(判红项, 跳过项, 最大 RMS)``。

    基线 PNG 缺失或渲染器缺失都只产生 SKIP（显式说明没验），绝不产生 PASS 的假象。
    """
    bad: list[str] = []
    skipped: list[str] = []
    images, why = render(pdf, int(env.get("dpi") or DEFAULT_DPI))
    if images is None:
        return bad, ["像素层：" + why], 0.0
    pngs = sorted((baseline_dir).glob("page-*.png"))
    if not pngs:
        return bad, ["像素层：基线没有 page-*.png ⇒ 未核查"], 0.0
    if len(pngs) != len(images):
        return ["像素层数 %d ⇄ 基线 %d 不符" % (len(images), len(pngs))], [], float("inf")
    from PIL import Image  # noqa: PLC0415

    threshold = float(env.get("rms_max") or DEFAULT_RMS_MAX)
    worst = 0.0
    for idx, (now, png) in enumerate(zip(images, pngs)):
        rms = image_rms(now, Image.open(png).convert("RGB"))
        worst = max(worst, rms)
        if rms > threshold:
            bad.append("第 %d 页 RMS %.3f > 阈值 %.3f" % (idx + 1, rms, threshold))
    return bad, skipped, worst


def environment_of() -> dict[str, Any]:
    """环境指纹：版本 + locale + DPI + RMS 阈值（阈值必须由校准写入，不用默认冒充校准）。"""
    return {"versions": _versions(), "locale": str(os.environ.get("LC_ALL")
            or os.environ.get("LANG") or "system-default"),
            "dpi": DEFAULT_DPI, "rms_max": None,
            "calibration": "待 3 次同输入实测写入；未校准前像素层只做漂移信号，不判红"}


def _write_baseline(pdf: str | Path, baseline_dir: Path, semantic: dict[str, Any],
                    env: dict[str, Any]) -> list[str]:
    """写基线（只由 ``--update --confirm-update`` 调用）；返回 diff 摘要行。"""
    baseline_dir.mkdir(parents=True, exist_ok=True)
    old_path = baseline_dir / "semantic.json"
    old = json.loads(old_path.read_text(encoding="utf-8")) if old_path.is_file() else {}
    lines = ["基线更新：" + str(baseline_dir)]
    for d in semantic_diff(old.get("semantic") or semantic, semantic):
        lines.append("  · 语义变化：" + d)
    images, why = render_pages(pdf, int(env.get("dpi") or DEFAULT_DPI))
    if images is not None:
        for i, img in enumerate(images):
            img.save(baseline_dir / ("page-%03d.png" % i))
        lines.append("  · 像素基线 %d 页已重写" % len(images))
    else:
        lines.append("  · 像素基线未写：" + why)
    (baseline_dir / "semantic.json").write_text(
        json.dumps({"schema": SCHEMA, "semantic": semantic}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    (baseline_dir / "environment.json").write_text(
        json.dumps(env, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return lines


def verify(pdf: str | Path, baseline_dir: Path,
           render: Callable[[str | Path, int], tuple[list[Any] | None, str]] | None = None
           ) -> tuple[int, list[str], list[str]]:
    """真判定：``(rc, 判红项, 跳过项)``。与 --selftest 共用同一条链路。"""
    if not Path(pdf).is_file():
        return 2, [], ["PDF 不存在：%s（未核查，不是通过）" % pdf]
    if not (baseline_dir / "semantic.json").is_file():
        return 2, [], ["基线不存在：%s（未核查，不是通过；用 --update --confirm-update 建立）" % baseline_dir]
    data = json.loads((baseline_dir / "semantic.json").read_text(encoding="utf-8"))
    env_path = baseline_dir / "environment.json"
    env = json.loads(env_path.read_text(encoding="utf-8")) if env_path.is_file() else {}
    if data.get("schema") != SCHEMA:
        return 2, [], ["基线 schema=%r，本工具只认 %d（未核查）" % (data.get("schema"), SCHEMA)]
    try:
        now = semantic_of(pdf)
    except ImportError as exc:
        return 2, [], ["pypdf 未安装（%s）⇒ 语义层未核查，不是通过" % exc]
    bad = ["语义层：" + d for d in semantic_diff(data.get("semantic") or {}, now)]
    skipped: list[str] = []
    live = environment_of()["versions"]
    if env and live != (env.get("versions") or {}):
        skipped.append("环境版本与基线不同（%r ⇒ %r）⇒ 像素层不可比，未核查"
                       % (env.get("versions"), live))
    else:
        p_bad, p_skip, _worst = pixel_diff(pdf, baseline_dir, env, render or render_pages)
        bad.extend("像素层：" + d for d in p_bad)
        skipped.extend(p_skip)
    return (1 if bad else (2 if skipped else 0)), bad, skipped


def _synth_pdf(path: Path, *, pages: int = 2, rotate: bool = False, wide: bool = False) -> None:
    """造合成 PDF（只用 pypdf，不依赖报告生成器）；供自检跑真链路。"""
    from pypdf import PdfWriter

    writer = PdfWriter()
    for i in range(pages):
        page = writer.add_blank_page(width=400 if not (wide and i == 0) else 500, height=600)
        if rotate and i == 0:
            page.rotate(90)
    with path.open("wb") as fh:
        writer.write(fh)


def selftest() -> list[str]:
    """判别力自检：真造 PDF → 真写/读基线 → 真注入差异；全程临时目录。"""
    import tempfile

    bad = _problems()
    try:
        import pypdf  # noqa: F401
    except ImportError:
        return ["pypdf 未安装 ⇒ 自检无法跑（显式报告，不假装通过；请用 _tools_venv）"]
    with tempfile.TemporaryDirectory(prefix="pdf_fidelity_") as td:
        root = Path(td)
        a = root / "a.pdf"
        b = root / "b.pdf"
        missing = root / "none.pdf"
        _synth_pdf(a)
        baseline = root / "baseline"
        env = environment_of()
        _write_baseline(a, baseline, semantic_of(a), env)

        rc, reds, skips = verify(a, baseline)
        if rc == 1 or reds:
            bad.append("同一份 PDF 对同一基线竟判红（恒红）：%r" % reds)
        imgs, render_why = render_pages(a, DEFAULT_DPI)
        if imgs is None:
            # 真渲染不可用 ⇒ 必须显式 SKIP，不能算通过
            if rc != 2 or not skips:
                bad.append("真渲染不可用（%s）时 rc 应为 2（显式 SKIP），实际 %d skips=%r"
                           % (render_why, rc, skips))
        else:
            if len(imgs) != 2:
                bad.append("真渲染页数 %d ≠ 合成 PDF 页数 2" % len(imgs))
            if rc != 0 or skips:
                bad.append("有真渲染 + 有基线却未全绿：rc=%d skips=%r" % (rc, skips))
            # 像素漂移注入：语义不变、画面变（画一块黑方块）⇒ 只许像素层判红
            from PIL import ImageDraw  # noqa: PLC0415

            def _shift(_pdf: str | Path, dpi: int) -> tuple[list[Any] | None, str]:
                base, why2 = render_pages(_pdf, dpi)
                if base is None:
                    return base, why2
                out: list[Any] = []
                for img in base:
                    changed = img.copy()
                    ImageDraw.Draw(changed).rectangle((0, 0, 24, 24), fill=(0, 0, 0))
                    out.append(changed)
                return out, ""

            rc_shift, reds_shift, _ = verify(a, baseline, render=_shift)
            if rc_shift != 1 or not any("像素层" in r for r in reds_shift):
                bad.append("注入像素漂移未判红（像素层失牙）：rc=%d reds=%r"
                           % (rc_shift, reds_shift))

        rc2, reds2, _ = verify(missing, baseline)
        if rc2 != 2 or reds2:
            bad.append("PDF 缺失应 SKIP(2)，实际 rc=%d reds=%r" % (rc2, reds2))

        rc3, _, _ = verify(a, root / "no_baseline")
        if rc3 != 2:
            bad.append("基线缺失应 SKIP(2)，实际 rc=%d（把没验当通过）" % rc3)

        for label, kwargs in (("改方向", {"rotate": True}), ("加一页", {"pages": 3}),
                              ("改尺寸", {"wide": True})):
            _synth_pdf(b, **kwargs)
            rc4, reds4, _ = verify(b, baseline)
            if rc4 != 1 or not reds4:
                bad.append("注入「%s」未判红（语义层失牙）：rc=%d reds=%r" % (label, rc4, reds4))

        # RMS 比较单独测（不依赖 PyMuPDF）：同图 0，灰图 > 阈值
        from PIL import Image  # noqa: PLC0415

        white = Image.new("RGB", (8, 8), (255, 255, 255))
        gray = Image.new("RGB", (8, 8), (240, 240, 240))
        if image_rms(white, white) != 0.0:
            bad.append("同图 RMS 应为 0（判据恒红）")
        if image_rms(white, gray) <= DEFAULT_RMS_MAX:
            bad.append("灰图 RMS 未超阈值（判据恒绿）")
    return bad


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="PDF 保真四层判据骨架（未验显式 SKIP）")
    ap.add_argument("--pdf", help="待验 PDF")
    ap.add_argument("--baseline", help="基线目录")
    ap.add_argument("--update", action="store_true", help="写基线（须同时 --confirm-update）")
    ap.add_argument("--confirm-update", action="store_true", help="二次确认，防止自动改基线")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        # 铁律 2：环境缺失 = 显式 SKIP(2)，不是 FAIL、更不是 PASS
        try:
            import pypdf  # noqa: F401
        except ImportError:
            print("  SKIP pypdf 未安装 ⇒ 自检未执行（请用 deliverables/_tools_venv 跑）")
            return 2
        problems = selftest()
        for p in problems:
            print("  FAIL " + p)
        print("----- 结果：%s -----" % ("FAIL" if problems else "PASS（合成 PDF 判别力全过）"))
        return 1 if problems else 0
    if not args.pdf or not args.baseline:
        print("需要 --pdf 与 --baseline（或用 --selftest）")
        return 2
    baseline = Path(args.baseline)
    if args.update:
        if not args.confirm_update:
            print("拒绝写基线：必须显式 --update --confirm-update（禁止有 diff 就自动更新）")
            return 2
        try:
            sem = semantic_of(args.pdf)
        except ImportError as exc:
            print("pypdf 未安装（%s）⇒ 基线未写" % exc)
            return 2
        for line in _write_baseline(args.pdf, baseline, sem, environment_of()):
            print(line)
        return 0
    rc, reds, skips = verify(args.pdf, baseline)
    for line in reds:
        print("  FAIL " + line)
    for line in skips:
        print("  SKIP " + line)
    print("----- 结果：%s（rc=%d）-----" % ({0: "PASS", 1: "FAIL", 2: "SKIP 未核查"}[rc], rc))
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
