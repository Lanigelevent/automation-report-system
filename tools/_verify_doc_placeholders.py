# -*- coding: utf-8 -*-
"""文档「未替换的模板占位符」守卫（台账 §〇之二 E 组 **OPT-5** 的落地）。

判什么
------
全仓**入库的 `.md`** 正文里不许出现成对的模板变量占位符（`{{UPPER_SNAKE}}` 那一形态）。
这类字节只有一种来历：**由模板生成文档、替换那一步没跑（或漏了一格）就把结果提交了**。
它比断链更阴——渲染出来是一段看起来像正文的 `{{N_MAIN}}`，读者会以为文档在讲某个变量。

实证出处：§195 发现 `docs/开发日志.md` 的 §187 那一轮把**三个未替换的占位符**
（变量名 N_MAIN / P_MAIN / N_GUARDS 的花括号形态）**原样提交进了仓**，而 `git show HEAD` 里就在 ——
当时没有任何守卫看得见，因为「占位符」这个词在五把文档守卫里只被 `_verify_doc_links` 用过，
而它只管**链接位**（`](<全版本>)` 那种渲染成死链的写法），不管正文。

口径（三条，都是为了让它**不判红正常操作**）
--------------------------------------------
1. **代码区剥离**：行内代码（反引号包住）与围栏代码块里的命中**不算**——
   真在讲这门语法的文档（如本 docstring 所属工具的说明）应当用反引号包裹，
   与 `_verify_doc_links` 的「剥离代码区」同口径 ⇒ 不需要维护一份豁免清单。
2. **历史面不查**：`docs/archive/` `docs/reports/` `docs/release/` 三条前缀之内按**历史保真**不判红
   （那些是当时现场的原文，改它们等于回改交付件正文）。⚠ 排除面**必须与扫描面一起打印**——
   §195 刚为「用关键词猜历史段 ⇒ 扫描面从 29 张悄悄缩到 18 张、变异存活」道过歉，
   所以这里用**目录前缀**这种结构性标志，并把两份数字都报出来。
3. **防恒真三道闸**：扫描面下限（跌破即判红，"面塌掉之后的零发现不是通过"）‖
   真跑一次 `analyze()` 而不是只信计数 ‖ `--selftest` 里注入合成占位符**必须判红**、
   行内代码与归档路径**必须不误报**（双向）。

退出码
------
`0` 零发现 ‖ `1` 有发现或扫描面跌破下限 ‖ `2` 取不到 git 清单（**显式不判，不当通过**）。

用法：`py -3 -X utf8 tools/_verify_doc_placeholders.py` ‖ 判别力自检 `--selftest`。
"""
from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import sys
import tempfile

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 控制台编码兜底（中文 Windows 默认 cp936 ⇒ 打印 ⇒/🔴 会 UnicodeEncodeError，
# 而守卫「崩」与「判红」必须可分）：只把无法编码降级为替换符，不改编码本身。
try:
    for _s in (sys.stdout, sys.stderr):
        getattr(_s, "reconfigure", lambda **k: None)(errors="replace")
except Exception:  # noqa: BLE001 - 启动期兜底，失败不影响脚本本身
    pass

RE_PLACEHOLDER = re.compile(r"\{\{[A-Za-z_][A-Za-z0-9_.\- ]{0,40}\}\}")
RE_FENCE = re.compile(r"^\s*(```|~~~)")
RE_INLINE_CODE = re.compile(r"`[^`]*`")

#: 历史面（结构性前缀，不是关键词猜测）：按「历史保真」不查，但要计入覆盖读数。
HISTORY_PREFIXES = ("docs/archive/", "docs/reports/", "docs/release/")
#: 防恒真下限：**实扫**（扣掉历史面之后）少于此数 ⇒ 判红。§197 现取基线：入库 md 290 份 − 历史面 193 份
#   = 实扫 **97** 份 ⇒ 下限取 80（留 17 份余量）。这个数字是**刻意按实扫面**定的：第一版误按"入库总数"
#   定成 200 ⇒ 上线当天就把自己的仓库判红（真命中 0 条却 rc=1）——那正是"判据把正常操作判红"的形态，
#   区别只在于这次被红的是新守卫自己，所以当场暴露、当场改对。
FILE_FLOOR = 80


def tracked_md() -> list[str]:
    """`git ls-files -z '*.md'` ⇒ 入库的 markdown 清单（以 git 为准，不做目录漫游）。"""
    r = subprocess.run(["git", "-c", "core.quotepath=false", "ls-files", "-z", "*.md"],
                       cwd=PROJECT_ROOT, capture_output=True)
    if r.returncode != 0:
        return []
    return sorted(p.decode("utf-8", "replace") for p in r.stdout.split(b"\x00") if p)


def strip_code(text: str) -> str:
    """剥掉围栏代码块与行内代码 ⇒ 讲语法的写法不该被判红（同 `_verify_doc_links` 口径）。"""
    out: list[str] = []
    fence = None
    for line in text.split("\n"):
        m = RE_FENCE.match(line)
        if m:
            if fence is None:
                fence = m.group(1)
            elif line.lstrip().startswith(fence):
                fence = None
            out.append("")
            continue
        out.append("" if fence else RE_INLINE_CODE.sub(" ", line))
    return "\n".join(out)


def analyze(paths: list[str], root: str = PROJECT_ROOT) -> dict:
    """逐份读字节、剥代码、找占位符；返回发现 + 覆盖读数（分子分母一起给）。"""
    findings: list[str] = []
    n_read = n_hist = 0
    for rel in paths:
        if rel.startswith(HISTORY_PREFIXES):
            n_hist += 1
            continue
        p = os.path.join(root, rel.replace("/", os.sep))
        if not os.path.isfile(p):
            findings.append("%s: 索引里有、磁盘上找不到（占位符之外的问题，照报）" % rel)
            continue
        raw = io.open(p, "rb").read().decode("utf-8", errors="replace").replace("\r\n", "\n")
        n_read += 1
        body = strip_code(raw)
        for i, line in enumerate(body.split("\n"), 1):
            for m in RE_PLACEHOLDER.finditer(line):
                findings.append("%s:%d  %s  ⇒ 未替换的模板占位符 ⇒ 要么填现值、要么写成行内代码"
                                % (rel, i, line.strip()[:88]))
    return {"findings": findings, "scanned": n_read, "history_skipped": n_hist,
            "tracked": len(paths)}


def selftest() -> int:
    """判别力自检：注入必红 ‖ 行内代码与围栏不误报 ‖ 归档前缀不查（但计数）‖ 下限会响。"""
    tmp = tempfile.mkdtemp(prefix="doc_placeholders_")
    files = {
        "docs/a.md": "正文里留着 {{N_MAIN}} 没填。\n",
        "docs/b.md": "讲语法时写 `{{UPPER_SNAKE}}` 是合法的。\n",
        "docs/c.md": "围栏里的也算合法：\n```\n{{X}}\n```\n",
        "docs/archive/h.md": "归档面按历史保真不查：{{OLD}}\n",
    }
    for rel, body in files.items():
        p = os.path.join(tmp, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        io.open(p, "wb").write(body.encode("utf-8"))
    paths = sorted(files)
    a = analyze(paths, root=tmp)
    checks = [
        ("扫到未替换占位符那份（真命中）", len(a["findings"]) == 1 and "docs/a.md:1" in a["findings"][0]),
        ("行内代码里的占位符**不误报**", not any("docs/b.md" in f for f in a["findings"])),
        ("围栏代码块里的**不误报**", not any("docs/c.md" in f for f in a["findings"])),
        ("归档前缀按历史保真不判红", not any("docs/archive/h.md" in f for f in a["findings"])),
        ("排除面计入覆盖读数（不是悄悄缩小）", a["history_skipped"] == 1 and a["scanned"] == 3),
        ("下限真会响：清单不足 ⇒ 判红", a["scanned"] < FILE_FLOOR),
    ]
    ok = True
    for name, res in checks:
        print("  %-6s %s" % ("PASS" if res else "FAIL", name))
        ok = ok and res
    print("----- _verify_doc_placeholders --selftest：%s（%d 格）-----"
          % ("PASS" if ok else "FAIL", len(checks)))
    return 0 if ok else 1


def main(argv=None) -> int:
    """命令行入口：默认扫全仓入库 md；`--selftest` 跑判别力自检。"""
    ap = argparse.ArgumentParser(prog="_verify_doc_placeholders.py",
                                 description="文档未替换模板占位符守卫（OPT-5）")
    ap.add_argument("--selftest", action="store_true", help="判别力自检（临时目录，不碰仓库）")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    paths = tracked_md()
    if not paths:
        print("===== _verify_doc_placeholders =====")
        print("  取不到 git 清单 ⇒ **不判**（rc=2，别当成通过）")
        return 2
    a = analyze(paths)
    print("===== _verify_doc_placeholders =====")
    print("  覆盖对账：入库 md %d 份 ‖ 实扫 %d 份 ‖ 历史面按前缀不查 %d 份 ‖ 占位符发现 %d 条"
          % (a["tracked"], a["scanned"], a["history_skipped"], len(a["findings"])))
    if a["scanned"] < FILE_FLOOR:
        print("  🔴 实扫份数 %d < 下限 %d ⇒ 扫描面塌了，此时的零发现不是通过"
              % (a["scanned"], FILE_FLOOR))
        return 1
    for f in a["findings"][:20]:
        print("  ✗ %s" % f)
    if len(a["findings"]) > 20:
        print("      …（另有 %d 条）" % (len(a["findings"]) - 20))
    print("----- 结果：%s（全仓正文 0 未替换占位符）-----"
          % ("PASS" if not a["findings"] else "FAIL"))
    return 0 if not a["findings"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
