# -*- coding: utf-8 -*-
"""多视角全量审查取证（安全 / 可维护性 / 一致性 / 性能）。

配合 `docs/reports/全量审查标准_冻结版v1_20260918.md` 使用：**标准是那把尺子，本工具只负责取证**。
每条发现都带 `file:line` 与实测数字；不做"我觉得"的判断。

视角与检查项：
  S 安全     —— 注入面（dangerouslySetInnerHTML / innerHTML / eval / new Function）
                · 明文凭据（密钥/口令/令牌）· localStorage 敏感项 · 路径穿越守卫 · 依赖版本范围
  M 可维护性 —— 调试残留 console · TODO/FIXME · any 逃逸 · 魔法尺寸 [Npx] · 重复样式串
                · 超大文件 · 文档引用的脚本/文件是否真实存在（"引用台账必真实"）
  C 一致性   —— 术语混用（同一概念多种叫法）· 中文文案里的半角标点 · 按钮文案动词模式
  P 性能     —— 实测首屏（navigation timing / FCP）· DOM 节点数 · 请求数 · 产物字节数

用法
----
  PYTHONPATH= web/backend/.venv/Scripts/python.exe tools/_audit_multi_perspective.py \
      --base http://127.0.0.1:8790 --json C:/tmp/audit.json
  # 只做静态（不起后端）：--static-only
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


import argparse
import collections
import io
import json
import os
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FE = os.path.join(ROOT, "web", "frontend", "src")
BE = os.path.join(ROOT, "web", "backend", "app")
STATIC = os.path.join(ROOT, "web", "backend", "app", "static")

findings: list = []


def add(dim, level, title, evidence):
    findings.append({"dim": dim, "level": level, "title": title, "evidence": evidence})


def walk(root, exts):
    out = []
    for dp, _dn, fn in os.walk(root):
        if "node_modules" in dp or "__pycache__" in dp:
            continue
        for f in fn:
            if f.endswith(exts):
                out.append(os.path.join(dp, f))
    return out


def rel(p):
    return os.path.relpath(p, ROOT).replace(os.sep, "/")


def grep(files, pattern, flags=0):
    """返回 [(相对路径, 行号, 该行)]"""
    rx = re.compile(pattern, flags)
    hits = []
    for f in files:
        try:
            s = io.open(f, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        for i, line in enumerate(s.split("\n"), 1):
            if rx.search(line):
                hits.append((rel(f), i, line.strip()[:120]))
    return hits


# --------------------------------------------------------------------------- #
# S 安全
# --------------------------------------------------------------------------- #
def scan_security():
    fe = walk(FE, (".ts", ".tsx"))
    be = walk(BE, (".py",))

    hits = grep(fe, r"dangerouslySetInnerHTML|\.innerHTML\s*=|eval\(|new Function\(")
    add("S", "P2" if not hits else "P0",
        "前端注入面（dangerouslySetInnerHTML / innerHTML / eval / new Function）",
        "%d 处 %s" % (len(hits), hits[:4]))

    hits = grep(fe + be, r"(api[_-]?key|secret|password|passwd|token)\s*[:=]\s*['\"][^'\"]{10,}['\"]",
                re.IGNORECASE)
    hits = [h for h in hits if "placeholder" not in h[2].lower()]
    add("S", "P2" if not hits else "P0",
        "明文凭据（密钥/口令/令牌）硬编码",
        "%d 处 %s" % (len(hits), hits[:4]))

    hits = grep(fe, r"localStorage\.(set|get)Item\(\s*['\"]([^'\"]+)['\"]")
    keys = sorted({m[2] for m in re.finditer(
        r"localStorage\.(?:set|get)Item\(\s*['\"]([^'\"]+)['\"]",
        "\n".join(io.open(f, encoding="utf-8", errors="replace").read() for f in fe))})
    sensitive = [k for k in keys if re.search(r"token|secret|pass|auth|key", k, re.I)]
    add("S", "P2" if not sensitive else "P0",
        "localStorage 是否存放敏感项",
        "键=%s；敏感命中=%s" % (keys, sensitive or "无"))

    # 路径穿越：<path:name> 类接口是否做了 basename / .. 守卫
    api = os.path.join(BE, "api.py")
    guard = []
    if os.path.isfile(api):
        s = io.open(api, encoding="utf-8", errors="replace").read()
        has_pathconv = "<path:name>" in s
        has_basename = "basename" in s
        guard = [("有 <path:name> 路由", has_pathconv), ("有 basename 收敛", has_basename)]
    add("S", "P2" if not (guard and guard[0][1] and not guard[1][1]) else "P1",
        "文件下载接口的路径穿越守卫", str(guard))

    req = os.path.join(ROOT, "requirements.txt")
    loose = []
    if os.path.isfile(req):
        for ln in io.open(req, encoding="utf-8", errors="replace").read().split("\n"):
            if re.match(r"^[A-Za-z0-9_.-]+\s*$", ln.strip()) or ">=" in ln:
                loose.append(ln.strip())
    add("S", "P3", "依赖版本是否收紧（未固定版本 / 仅下界）",
        "%d 条未固定：%s" % (len(loose), loose[:6]))


# --------------------------------------------------------------------------- #
# M 可维护性
# --------------------------------------------------------------------------- #
def scan_maintainability():
    fe = walk(FE, (".ts", ".tsx"))
    py = walk(BE, (".py",)) + walk(os.path.join(ROOT, "src", "monitor_tool"), (".py",))

    hits = grep(fe, r"console\.(log|debug|warn|error)\(")
    add("M", "P2" if hits else "P2", "前端调试残留 console.*",
        "%d 处 %s" % (len(hits), hits[:5]))

    # 【误报修正 2026-09-18】第一版把注释里**引用**编号的写法也算残留
    # （如 `🔴 规矩（TODO #62 的根因）`）—— 那是在说明来历，不是在留待办。
    # 现只认"待办式"写法：TODO:/FIXME:/XXX:/HACK:（带冒号）。
    hits = grep(fe + py, r"\b(TODO|FIXME|XXX|HACK)\s*:")
    add("M", "P3", "TODO/FIXME 残留（仅认带冒号的待办式写法）",
        "%d 处 %s" % (len(hits), hits[:5]))

    hits = grep(fe, r":\s*any\b|as any\b")
    add("M", "P3", "类型逃逸（any）", "%d 处 %s" % (len(hits), hits[:5]))

    # 魔法尺寸（任意值 px）
    rx = re.compile(r"\[(\d+(?:\.\d+)?)px\]")
    cnt = collections.Counter()
    loc = []
    for f in fe:
        s = io.open(f, encoding="utf-8", errors="replace").read()
        for i, line in enumerate(s.split("\n"), 1):
            for m in rx.finditer(line):
                cnt[float(m.group(1))] += 1
                loc.append((rel(f), i, m.group(0)))
    add("M", "P2", "魔法尺寸（Tailwind 任意值 [Npx]）",
        "%d 处；top=%s；样例=%s" % (len(loc), cnt.most_common(6), loc[:3]))

    # 重复样式串
    cls = collections.Counter()
    for f in fe:
        s = io.open(f, encoding="utf-8", errors="replace").read()
        for m in re.finditer(r'className="([^"]{18,})"', s):
            cls[m.group(1)] += 1
    dup = [(k, v) for k, v in cls.most_common(6) if v >= 4]
    add("M", "P2" if dup else "P2", "重复出现的 className 串（≥4 次，可抽公共类/组件）",
        "%d 组：%s" % (len(dup), [(k[:44], v) for k, v in dup[:3]]))

    big = []
    for f in fe + py:
        try:
            n = sum(1 for _ in io.open(f, encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if n > 1500:
            big.append((rel(f), n))
    big.sort(key=lambda x: -x[1])
    add("M", "P2" if big else "P3", "超大文件（>1500 行）",
        "%d 个：%s" % (len(big), big[:5]))

    # 文档引用的脚本是否真实存在（"引用台账必真实"）
    missing = []
    for f in walk(os.path.join(ROOT, "docs"), (".md",)):
        s = io.open(f, encoding="utf-8", errors="replace").read()
        for m in re.finditer(r"`((?:tools|tests)/[A-Za-z0-9_\-]+\.(?:py|js))`", s):
            p = os.path.join(ROOT, m.group(1))
            if not os.path.isfile(p):
                missing.append((rel(f), m.group(1)))
    # 【2026-09-18】若开发日志已建「已清理的一次性脚本索引」明确声明这类引用是历史记录，
    # 则**降级为 P3**（风险已通过文档声明消解）；否则仍是 P1（会让人以为随时能复跑）。
    devlog = os.path.join(ROOT, "docs", "开发日志.md")
    declared = False
    if os.path.isfile(devlog):
        declared = "已清理的一次性脚本索引" in io.open(devlog, encoding="utf-8", errors="replace").read()
    add("M", "P3" if (declared or not missing) else "P1",
        "文档引用的脚本文件是否真实存在",
        "%d 处引用不存在；%s：%s"
        % (len(missing),
           "已在开发日志「附录 A」声明为已清理的一次性脚本（不可按名复跑）" if declared else "未声明",
           missing[:5]))


# --------------------------------------------------------------------------- #
# C 一致性（静态部分）
# --------------------------------------------------------------------------- #
def scan_consistency():
    fe = walk(FE, (".tsx",))
    text = []
    for f in fe:
        s = io.open(f, encoding="utf-8", errors="replace").read()
        text.append((rel(f), s))

    # 术语混用：同一概念多种叫法
    terms = {
        "数据批次/数据集": [r"数据批次", r"数据集"],
        "汇总表/模板": [r"汇总表", r"模板（汇总表）", r"报表模板"],
        "生成/创建/新建报表": [r"生成报表", r"创建任务", r"新建任务"],
    }
    mixed = {}
    for name, pats in terms.items():
        c = {p: sum(len(re.findall(p, s)) for _, s in text) for p in pats}
        if sum(1 for v in c.values() if v) > 1:
            mixed[name] = c
    add("C", "P2" if mixed else "P3", "同一概念的多种叫法（术语混用）", str(mixed))

    # 中文文案里的半角标点（应统一用全角）
    # 【误报修正 2026-09-18】第一版把**正则字面量**与**注释里的类型示例**也算进来了
    # （如 `/(\d{4})[-/.年]/`、`{表名: {token: 数值}}`）—— 那些地方本来就该用半角，
    # 报出来是噪声。现先剥掉：块注释 / 行注释 / 正则字面量 / JSX 标签与表达式，
    # 只查**真正展示给用户的文本**。
    def _visible_text(src: str) -> str:
        t = re.sub(r"/\*.*?\*/", " ", src, flags=re.S)
        t = re.sub(r"^\s*//.*$", " ", t, flags=re.M)
        t = re.sub(r"(?<![\w)])/(?![*/])(?:\\.|\[[^\]]*\]|[^/\n\\])+/[gimsuy]*", " ", t)
        t = re.sub(r"<[^>]+>", " ", t)
        t = re.sub(r"\{[^{}]*\}", " ", t)
        return t

    bad = []
    for r, s in text:
        vis = _visible_text(s)
        for i, line in enumerate(vis.split("\n"), 1):
            if re.search(r"[\u4e00-\u9fff][,;:!?]", line):
                bad.append((r, i, line.strip()[:90]))
    add("C", "P2" if bad else "P3", "中文文案里混用半角标点",
        "%d 处 %s" % (len(bad), bad[:4]))

    # 按钮文案动词模式
    verbs = collections.Counter()
    for _r, s in text:
        for m in re.finditer(r">\s*([\u4e00-\u9fff]{2,6})\s*<", s):
            verbs[m.group(1)] += 1
    add("C", "P3", "按钮/操作文案高频词（检查动词是否一致）",
        str(verbs.most_common(10)))


# --------------------------------------------------------------------------- #
# P 性能（产物 + 运行时）
# --------------------------------------------------------------------------- #
PERF_JS = r"""
(() => {
  const nav = performance.getEntriesByType('navigation')[0] || {};
  const res = performance.getEntriesByType('resource') || [];
  const fcp = (performance.getEntriesByName('first-contentful-paint')[0] || {}).startTime || null;
  return JSON.stringify({
    domNodes: document.querySelectorAll('*').length,
    requests: res.length,
    jsBytes: res.filter(r => (r.name||'').endsWith('.js')).reduce((a,b)=>a+(b.transferSize||0),0),
    dcl: Math.round(nav.domContentLoadedEventEnd || 0),
    load: Math.round(nav.loadEventEnd || 0),
    ttfb: Math.round(nav.responseStart || 0),
    fcp: fcp ? Math.round(fcp) : null,
  });
})()
"""


def scan_perf(base, static_only):
    sizes = []
    for dp, _dn, fn in os.walk(STATIC):
        for f in fn:
            if f.endswith((".js", ".css")):
                p = os.path.join(dp, f)
                sizes.append((rel(p), os.path.getsize(p)))
    sizes.sort(key=lambda x: -x[1])
    add("P", "P2", "前端产物字节数", "%s" % [(n, "%.0fKB" % (s / 1024.0)) for n, s in sizes[:4]])
    if static_only:
        add("P", "P2", "运行时性能（未测）", "本次 --static-only，未起后端")
        return
    try:
        import webview
    except Exception as exc:                                     # noqa: BLE001
        add("P", "P2", "运行时性能（未测）", "无 pywebview：%s" % exc)
        return

    routes = [("工作台", "#/home"), ("导入数据", "#/import"), ("报表任务", "#/task"), ("设置", "#/system")]
    out = {}
    w = webview.create_window("perf", base.rstrip("/") + "/#/home", width=1440, height=900)

    def job():
        import time as _t
        _t.sleep(5)
        for name, r in routes:
            w.evaluate_js("location.hash=%r" % r)
            _t.sleep(1.8)
            try:
                out[name] = json.loads(w.evaluate_js(PERF_JS))
            except Exception as exc:                             # noqa: BLE001
                out[name] = {"_err": str(exc)[:100]}
        w.destroy()

    webview.start(job)
    # 前提自检：必须真的加载了（DOM 节点数不能接近 0）
    bad = [k for k, v in out.items() if (v.get("domNodes") or 0) < 50]
    add("P", "P2" if not bad else "P1", "性能测量前提（页面是否真加载）",
        "节点数过小的路由=%s（为空说明测量无效）" % (bad or "无"))
    for name, v in out.items():
        add("P", "P2", "【%s】实测：DOM %s 节点 · 请求 %s · JS 传输 %s KB · TTFB %sms · DCL %sms · Load %sms · FCP %s"
            % (name, v.get("domNodes"), v.get("requests"),
               round((v.get("jsBytes") or 0) / 1024.0, 1), v.get("ttfb"), v.get("dcl"),
               v.get("load"), v.get("fcp")), "")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8790")
    ap.add_argument("--json", default="")
    ap.add_argument("--static-only", action="store_true")
    args = ap.parse_args(argv)

    print("=" * 78)
    print("多视角全量审查取证（标准：全量审查标准_冻结版v1）")
    print("=" * 78)
    scan_security()
    scan_maintainability()
    scan_consistency()
    scan_perf(args.base, args.static_only)

    order = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    findings.sort(key=lambda x: (order.get(x["level"], 9), x["dim"]))
    cur = None
    for f in findings:
        if f["dim"] != cur:
            cur = f["dim"]
            print("\n【%s 视角】" % cur)
        print("  [%s] %s" % (f["level"], f["title"]))
        if f["evidence"]:
            print("        %s" % f["evidence"])
    lv = collections.Counter(f["level"] for f in findings)
    print("\n" + "-" * 78)
    print("  合计 %d 项：P0=%d P1=%d P2=%d P3=%d"
          % (len(findings), lv.get("P0", 0), lv.get("P1", 0), lv.get("P2", 0), lv.get("P3", 0)))
    if args.json:
        with Path(args.json).open("w", encoding="utf-8") as fh:
            json.dump(findings, fh, ensure_ascii=False, indent=1)
        print("  已导出：%s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
