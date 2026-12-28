# -*- coding: utf-8 -*-
"""patch_macro_incr 拆分黄金基线（行为中立证明，仿 godmodule-safe-split 闸门③）。

用法：
  py -3 tools/_golden_patch_macro.py dump   # 拆分前：采样 → 跑两遍 → 存基线
  py -3 tools/_golden_patch_macro.py check  # 拆分后：同样本重跑 → 与基线逐字节比对

样本设计：
  A. 真实汇总表（已打补丁）→ 幂等路径（各步 already）；
  B. 真实未打补丁样本（data/ + archive/ 扫描 is_patched()==False）→ 完整打补丁路径；
  C. 对 B 的一遍输出再跑一遍 → 二次幂等路径。
每个样本跑两遍（pass1 / pass1 输出再 pass2），比对 output JS 的 sha256 与 report 的 JSON 全等。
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

import hashlib
import io
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "src"))
os.chdir(_ROOT)

from monitor_tool.core.template_patch import (  # noqa: E402
    _read_bin_js,
    is_patched,
    patch_macro_incr,
)

BASELINE = os.path.join(_ROOT, "logs", "golden_patch_macro_baseline.json")


def _collect_samples():
    """样本 = [(label, js)]：真实已打补丁模板 + 找得到的未打补丁真实样本（最多 2 个）。"""
    samples = []
    tpl = os.path.join(_ROOT, "data", "templates", "模板.xlsm")
    if os.path.exists(tpl):
        try:
            js, _raw = _read_bin_js(tpl)
            samples.append(("A_已打补丁_真实模板", js))
        except Exception as e:
            print("! 读取真实模板失败：%s" % e)
    # 扫描未打补丁真实样本
    cands = []
    for base in ("data", "archive"):
        b = os.path.join(_ROOT, base)
        for dirpath, _dirs, files in os.walk(b):
            for fn in files:
                if fn.lower().endswith(".xlsm") and "备份" not in fn:
                    cands.append(os.path.join(dirpath, fn))
    n_unpatched = 0
    for p in sorted(cands):
        if n_unpatched >= 2:
            break
        try:
            js, _raw = _read_bin_js(p)
        except Exception:
            continue
        if not is_patched(js):
            samples.append(("B_未打补丁_" + os.path.basename(p), js))
            n_unpatched += 1
    if n_unpatched == 0:
        print("! 未找到未打补丁真实样本（仅覆盖幂等路径）")
    return samples


def _run_all(samples):
    """每个样本 pass1 + pass2，产出可比对的结果结构。"""
    out = {}
    for label, js in samples:
        rec = {}
        cur = js
        for pno in (1, 2):
            new_js, rep = patch_macro_incr(cur)
            rec["pass%d_js_sha256" % pno] = hashlib.sha256(new_js.encode("utf-8")).hexdigest()
            rec["pass%d_js_len" % pno] = len(new_js)
            rec["pass%d_report" % pno] = rep
            cur = new_js
        out[label] = rec
    return out


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "dump"
    samples = _collect_samples()
    print("样本数：%d（%s）" % (len(samples), "、".join(l for l, _ in samples)))
    result = _run_all(samples)
    if mode == "dump":
        with io.open(BASELINE, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=1, sort_keys=True)
        print("基线已写入：%s" % BASELINE)
        return 0
    with io.open(BASELINE, "r", encoding="utf-8") as fh:
        base = json.load(fh)
    bad = []
    for label in base:
        if label not in result:
            bad.append("%s: 样本缺失" % label)
            continue
        for key in base[label]:
            if json.dumps(base[label][key], sort_keys=True, ensure_ascii=False) != \
               json.dumps(result[label].get(key), sort_keys=True, ensure_ascii=False):
                bad.append("%s.%s 不一致" % (label, key))
    for label in result:
        if label not in base:
            bad.append("%s: 多出样本" % label)
    if bad:
        print("GOLDEN MISMATCH（%d 处）：" % len(bad))
        for b in bad:
            print("  -", b)
        return 1
    print("GOLDEN CONSISTENT（%d 样本 × pass1/pass2 全等：JS sha256 + report 逐键）" % len(base))
    return 0


if __name__ == "__main__":
    sys.exit(main())
