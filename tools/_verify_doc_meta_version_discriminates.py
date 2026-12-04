"""P0-1 版本指针的端到端判别力：改坏**磁盘上真实行**，看守卫是否判红。

为什么必须做这一层：--selftest 的探针是合成模板，合成能被命中不等于真实文案
能被命中。而且本脚本**已经真的抓到一个漏洞**：合成探针全绿，但把
docs/用户手册.md 与 docs/故障排查Runbook.md 的真实指针改坏后守卫仍 PASS ——
因为这两个文件当时根本不在 FILES 扫描清单里。

【2026-10-17 L1 重写：按内容定位 + 字节级还原】
原实现有两个会**损坏文档**的缺陷（与 ``_verify_doc_meta_suite_discriminates.py``
同族，那个已于同日修掉）：

  ① **硬编码行号定位**（``lines[lineno - 1]``）。行号随每次编辑漂移；漂移后
     ``real = lines[lineno-1]`` 取到的是**别的行**，``make_bad`` 若恰好在该行
     匹配成功（例如那一行也含「当前版本」或版本号），就会改坏一处**与本题无关**
     的内容。这一次没出事纯属运气 —— 修复前的行号与真实行恰好还对得上。
  ② **还原走 ``"\\n".join(lines) + "\\n"``**，即用 LF 重写整个文件。原文若是 CRLF，
     一次运行就会把该文档的 EOL **永久改成 LF**（内容看着一样，diff 却整文件翻红）；
     末尾空行数量也会被规整。这属于「静默篡改」，比报错危险得多。

现改为：
  · 定位用**正则内容锚**，且要求**唯一命中**（命不中或命中多行 = 锚点失效，判红退出）；
  · 全量预检通过后才开始注入（任一锚点失效 ⇒ 零写入，一个字节都不动）；
  · 注入/还原都以**原始字节**为基准（从 raw 解码、按原 EOL 写回、BOM 状态保持），
    每条用完立即还原并复核字节相等。

``--plan`` 只做定位预检不写盘，便于在改动文档前先确认锚点仍然有效。

【2026-10-29 · §129 轮】本脚本自己也被它守的东西**漂了三次**（一次跑通就暴露三处）：
  ① ``make_bad`` 里把**当时的版本号**写死（``replace("v2026.10.13.1226", …)``）
     ⇒ 发版即漂 ⇒ 预检「构造不出坏值」⇒ 工具整体跑不了；现按「措辞 + 数字」构造。
  ② 锚只写「最近正式发版」⇒ release/README.md 里该措辞出现在**两行**（现行指针 +
     那行格式说明）⇒ 多命中判失效；现收紧成「加粗 + 真数字」。
  ③ 子进程没带 ``-X utf8`` ⇒ 中文输出按 cp936 写出、按 utf-8 读 ⇒ 全乱码 ⇒
     归因关键词永远匹配不上 ⇒ **六个变异全部**被误报成「守卫红了但非本维度」。
     （前两条只是跑不动，这一条是**看着像失效、实际在判红** —— 最容易误判成
     「守卫真的漏了」，而那结论恰好又被 ①② 挡在预检阶段出不来。）
⇒ 顺带用这套变异**真打**出一条覆盖缺失：手册抬头「手册版本 / 对应 exe」已拆成两行，
  旧 ``RE_MANUAL_EXE`` 要求同行 ⇒ 命中 0 ⇒ 改坏手册版本守卫仍 PASS；该锚已改为允许跨行。
"""
import codecs
import os
import pathlib
import re
import subprocess
import sys

# 从 __file__ 推导项目根（2026-10-17 L1）：原写死本机绝对路径，换机/换用户名即失效。
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _lib  # noqa: E402 - 版本号片段与数值比较口径的单一源（§161 A15 第二形态）

ROOT = pathlib.Path(__file__).resolve().parents[1]
GUARD = ROOT / "tools" / "_verify_doc_meta.py"
PY = str(ROOT / "web" / "backend" / ".venv" / "Scripts" / "python.exe")

# (相对路径, 定位正则（必须唯一命中一行）, 期望判红关键词)
#: 【§502 · 2026-12-03 文档重构】版本指针的**活靶**只剩一处：`release/README.md` 头行
#: （`**最近正式发版：v<全版本>**`，`release.py` 依赖它的机器可解析形态）。
#: 开发版 / 手册版 / 「当前对应构建号」三处措辞随重构被删 —— 新口径是「会变的数字一律
#: 现取」（`docs/INDEX.md` §4），故这三条变异**退役**（登记在下面，不静默消失）：
#:   · README「当前对应构建号 …」→ 首页不再写构建号 → 现取 `release/README.md` 头行
#:   · README「当前版本 v…」      → 同上
#:   · docs/用户手册「手册版本」/ docs/维护者指南「当前版本」/ docs/故障排查Runbook
#:     「最近正式发版」→ 三份文档已并入 USAGE / OPERATIONS / TROUBLESHOOTING（不再写版本号）
#: ⚠ 退役 ≠ 守卫不再认这些措辞：`_verify_doc_meta.check_versions` 的正则原样保留，
#:   将来谁在日常文档里抄写版本号，它照样点名。
RETIRED_MUTATIONS = {
    "README 当前对应构建号": "§502：新 README 不写构建号（现取 release/README.md 头行）",
    "README 当前版本": "§502：新 README 不写开发版本（现取 version.py）",
    "用户手册 手册版本": "§502：用户手册并入 docs/USAGE.md，不再写版本号",
    "维护者指南 当前版本": "§502：维护者指南拆分进 OPERATIONS/TESTING，不再写版本号",
    "故障排查Runbook 最近正式发版": "§502：Runbook 并入 docs/TROUBLESHOOTING.md",
}

MUTATIONS = [
    # 值轴：头行的全版本号改坏 ⇒ 守卫必须判红
    ("release/README.md", rf"\*\*最近正式发版：v{_lib.VER_SEG}\*\*", "最近正式发版"),
    # 引号轴：在同一行前面塞一个**不配对的开引号** ⇒ 该行及其后全被当引文 ⇒
    #   只有「quote_balance_problems 真接在 main() 里」的守卫才会响亮判红。
    #   （这一条是 N13 收尾时补的：摘掉主链路调用，A/B 两路都看不出来。）
    ("release/README.md", rf"\*\*最近正式发版：v{_lib.VER_SEG}\*\*",
     "直角引号不配对"),
]


def run_guard():
    # ⚠ 必须带 `-X utf8`（本仓 shell 纪律）：子进程默认按 cp936 编码 stdout，
    #   而这里用 encoding="utf-8" 解码 ⇒ 中文全成乱码 ⇒ 下面那句
    #   `"FAIL" in l and kw in l` 的**归因**永远匹配不上 ⇒ 六个变异全被报成
    #   「守卫红了但非本维度」（2026-10-29 §129 轮实测踩到：判红其实是对的，
    #   红的那一条也正是本维度，只是关键词在乱码里找不到）。
    p = subprocess.run([PY, "-X", "utf8", str(GUARD)], cwd=ROOT, capture_output=True,
                       text=True, encoding="utf-8", errors="replace",
                       env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    return p.returncode == 0, p.stdout


def make_bad(real, kw):
    """由**命中行的原文**构造坏值 —— 一律按「措辞 + 数字」定位后替换数字。

    ⚠【2026-10-29 · §129 轮修】旧版这里有两句 `real.replace("v2026.10.13.1226", …)`
      —— 把**当时的版本号**写死在代码里。发版一次它就漂一次：漂了之后 `bad == real`
      ⇒ 预检报「构造不出坏值」⇒ 整个端到端判别力**跑不了**（而它 scope=local，
      `dev.py guards` 不跑它 ⇒ 一路没人发现）。⇒ 现在只认措辞锚，不认具体数字。
    """
    if "直角引号" in kw:
        # 在现行指针那行**前面**塞一个不配对的开引号 ⇒ 该行（及其后所有声明）落进
        # 「…」里 ⇒ 只有「接线在 main 里」的守卫才会响亮报错（见 MUTATIONS 里那条注释）。
        return "「" + real
    if "不一致" in kw:
        return re.sub(r"(手册版本\*\*：v)[\d.]+", r"\g<1>2026.10.11", real)
    if "最近正式发版" in kw:
        return re.sub(rf"(最近正式发版[^\d\n]{{0,6}}?v){_lib.VER_SEG}",
                      r"\g<1>2000.01.01", real)
    if "构建号" in kw:
        return re.sub(rf"(当前对应构建号[^\d\n]{{0,12}}?`)({_lib.VER_SEG})(?:[\d.]+)",
                      r"\g<1>2000.01.01", real)
    return re.sub(r"(当前(?:开发)?版本[^\n]{0,30}?)[\d]{4}\.[\d.]+",
                  r"\g<1>2000.01.01", real)


def _encoding_of(raw: bytes) -> str:
    return "utf-8-sig" if raw.startswith(codecs.BOM_UTF8) else "utf-8"


def locate(path: pathlib.Path, pattern: str):
    """
# 控制台编码兜底（2026-07-20 多角色审查）：中文 Windows 控制台默认 cp936，
# 打印 ✓/✗/⇒ 这类字符会 UnicodeEncodeError ⇒ 守卫“崩”与“判红”不可分。
# 只把“无法编码”降级为替换符（**不改编码本身**，中文仍可读）。
try:
    import sys as _sys_c
    for _st_c in (_sys_c.stdout, _sys_c.stderr):
        getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
except Exception:  # noqa: BLE001 — 启动期兜底，失败不影响脚本本身
    pass
在文件里定位**唯一**匹配行，返回 (行号, 整行文本)；不唯一/未命中返回 (None, None)。"""
    raw = path.read_bytes()
    text = raw.decode(_encoding_of(raw))
    hits = [(i, ln) for i, ln in enumerate(text.splitlines(), 1) if re.search(pattern, ln)]
    return hits[0] if len(hits) == 1 else (None, None)


def _selftest() -> int:
    """判别力自检：证明「定位不可靠就判失效」「注入-还原不动字节」这两条真的成立。

    为什么必须自检：本脚本会**写磁盘上的真实文档**。上面那两条性质是它不损坏文档的
    全部依据，而「往返后字节一致」这种断言极易退化成恒真 —— 只要注入那一步压根没
    改动文件，往返当然一致。故 ⑥ 专门验证「注入确实改变了内容」。
    """
    import tempfile

    tmp = pathlib.Path(tempfile.mkdtemp(prefix="docmeta_ver_selftest_"))
    bad = 0
    try:
        f = tmp / "case.md"

        # ① 唯一命中：返回正确行号与整行
        f.write_bytes("头\r\n当前版本：v2026.1.1\r\n尾\r\n".encode("utf-8"))
        ln, real = locate(f, r"当前版本")
        if (ln, real) != (2, "当前版本：v2026.1.1"):
            print("  ★ ① 唯一命中失败：%r" % ((ln, real),))
            bad += 1

        # ② 多行命中 → 视为锚点失效（不能随便挑一行）
        f.write_bytes("当前版本 A\n当前版本 B\n".encode("utf-8"))
        if locate(f, r"当前版本") != (None, None):
            print("  ★ ② 多命中未判失效")
            bad += 1

        # ③ 未命中 → 失效
        if locate(f, r"绝不存在的一行") != (None, None):
            print("  ★ ③ 未命中未判失效")
            bad += 1

        # ④ BOM 识别（写回时必须保持 BOM 状态，否则整文件 diff 翻红）
        f.write_bytes(codecs.BOM_UTF8 + "x".encode("utf-8"))
        if _encoding_of(f.read_bytes()) != "utf-8-sig":
            print("  ★ ④ BOM 未识别")
            bad += 1

        # ⑤ + ⑥ 注入-还原往返：CRLF 文件字节不变，且注入**确实**改了内容
        raw0 = "甲\r\n当前版本：v2026.1.1\r\n乙\r\n".encode("utf-8")
        f.write_bytes(raw0)
        ln, real = locate(f, r"当前版本")
        enc = _encoding_of(raw0)
        mutated = raw0.decode(enc).replace(real, make_bad(real, "当前版本"), 1).encode(enc)
        f.write_bytes(mutated)
        if f.read_bytes() == raw0:
            print("  ★ ⑥ 注入未改变内容 —— 往返一致是恒真断言")
            bad += 1
        f.write_bytes(raw0)
        if f.read_bytes() != raw0:
            print("  ★ ⑤ 往返后字节不一致（EOL/BOM 被改）")
            bad += 1

        print("  判别力自检：%d/6 条符合预期" % (6 - bad))
        return 1 if bad else 0
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if "--selftest" in args:
        print("===== _verify_doc_meta_version_discriminates --selftest =====")
        return _selftest()
    plan_only = "--plan" in args

    # ---- 全量预检：任何锚点失效 ⇒ 零写入（绝不半途改文档） --------------------
    targets = []
    for rel, pattern, kw in MUTATIONS:
        lineno, real = locate(ROOT / rel, pattern)
        if lineno is None:
            print("FAIL 锚点失效：%s 的行 %r 未唯一命中（文档结构已变，请更新锚点后再跑）"
                  % (rel, pattern))
            return 1
        bad = make_bad(real, kw)
        if bad == real:
            print("FAIL 锚点命中但构造不出坏值：%s:%d %r" % (rel, lineno, real[:60]))
            return 1
        targets.append((rel, lineno, real, bad, kw))
    print("[预检] %d 个锚点全部唯一命中、均可构造坏值" % len(targets))
    if plan_only:
        for rel, lineno, real, _bad, kw in targets:
            print("   %-28s %4d 行  [%s]" % (rel, lineno, kw))
        return 0

    ok, out = run_guard()
    print("[基线] 守卫 %s" % ("PASS" if ok else "FAIL"))
    if not ok:
        print(out[-1200:])
        return 1

    missed = 0
    for rel, lineno, real, bad, kw in targets:
        path = ROOT / rel
        raw = path.read_bytes()                     # 字节级基准
        enc = _encoding_of(raw)
        text = raw.decode(enc)
        assert text.count(real) >= 1, "预检与注入之间文件被改动：%s" % rel
        path.write_bytes(text.replace(real, bad, 1).encode(enc))
        try:
            passed, gout = run_guard()
            hit = [l.strip() for l in gout.splitlines() if "FAIL" in l and kw in l]
        finally:
            path.write_bytes(raw)                   # 无论成败立即字节级还原
        if path.read_bytes() != raw:
            print("FAIL 还原不干净：%s（危险！请 git checkout 该文件）" % rel)
            return 1
        if passed:
            print("  ★ 漏掉  %s:%d 改坏后守卫仍 PASS" % (rel, lineno))
            missed += 1
        elif not hit:
            print("  ★ 漏掉  %s:%d 守卫红了但非本维度（期望关键词 %r）" % (rel, lineno, kw))
            missed += 1
        else:
            print("  抓到    %s:%d → %s" % (rel, lineno, hit[0].replace("FAIL ", "")[:70]))

    ok2, _ = run_guard()
    print("[还原] 守卫 %s（%d 个文件字节级复核一致）" % ("PASS" if ok2 else "FAIL", len(targets)))
    return 0 if missed == 0 and ok2 else 1


if __name__ == "__main__":
    sys.exit(main())
