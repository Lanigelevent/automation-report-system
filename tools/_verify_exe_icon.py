# -*- coding: utf-8 -*-
"""门禁：验证 exe 里**真的嵌了我们自己的图标**，且**版本号与源码单一源一致**。

为什么需要它：spec 里写了 `icon=` 不等于 exe 里就有 —— 图标可能没被读到、或被默认图标顶掉，
而**构建日志照样成功**（"Build complete"）。这种"静默用默认图标出货"只能靠**读产物**发现。

判据（**字节级**，不是"看起来像"）：
  ① exe 的 PE 资源里存在 `RT_ICON`（type=3）条目；
  ② 我方的 `.ico` 里的**每一个图像载荷**都能在 exe 的 RT_ICON 载荷里找到**逐字节相同**的一份；
  ③ 条目数不少于我方的档位数（多档内嵌是硬要求：只给几档时系统会缩放最近档 → 发糊）。

版本判据（2026-10-06 · J2 补）
------------------------------
exe 的「文件属性 → 版本」是用户判断新旧的第一入口，此前**零门禁**：spec 在构建时
把 `utils/version.py` 的前三段 + 构建时分写进 `build/version_info.txt`，一旦
version.py 改了而**忘记重新构建**，发出去的 exe 版本号就是旧的 —— 而源码、README、
界面显示全是新的，两边对不上且无人发现。这里按字节比对：exe 版本资源的前三段
必须等于 `utils/version.py` 的 `__version__`（第四段 HHMM 是构建时分，不参与比对）。

纯 Python（无 pywin32 / 无 Pillow / 无 pefile）：手解 PE 头 + 段表 + 资源目录树
+ `.ico` 目录 + VS_VERSIONINFO 定长字段。

用法
----
  PYTHONPATH= py -3 tools/_verify_exe_icon.py
  PYTHONPATH= py -3 tools/_verify_exe_icon.py --exe dist/xxx.exe --ico packaging/app.ico
退出码：0 = 通过；1 = 失败；2 = **显式跳过**（exe 不存在 —— 无 dist 时不是失败，
        但也绝不当成"通过"：退出码 2 与 1 都算非 0，调用方必须显式处理）。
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
import os
import struct
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_EXE = os.path.join(ROOT, "dist", "监测数据自动添加工具.exe")
DEFAULT_ICO = os.path.join(ROOT, "packaging", "app.ico")

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

import _lib  # noqa: E402 — 版本段比对口径的单一源（见 _lib.release_date_parts）

RT_ICON = 3
RT_GROUP_ICON = 14
RT_VERSION = 16


def source_version():
    """读版本单一源 ``src/monitor_tool/utils/version.py`` 的 ``__version__``。

    刻意**不 import** 该模块：它在 ``src/`` 下、import 会连带触发
    ``monitor_tool/__init__.py`` 的一堆逻辑，而本脚本要能在任何环境下秒级跑。
    改为解析赋值语句（文本级、只认本文件里那一个字面量）。
    """
    path = os.path.join(ROOT, "src", "monitor_tool", "utils", "version.py")
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                s = line.strip()
                if s.startswith("__version__"):
                    v = s.split("=", 1)[1].strip().strip("\"'")
                    return v
    except OSError:
        pass
    return ""


def ico_payloads(path: str):
    """解析 .ico 目录，返回 [(宽, 高, 载荷bytes)]。"""
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:4] != b"\x00\x00\x01\x00":
        raise ValueError("不是合法的 .ico：%s" % path)
    n = struct.unpack("<H", data[4:6])[0]
    out = []
    for i in range(n):
        off = 6 + i * 16
        w, h, _c, _r, _p, _bpp, size, img_off = struct.unpack("<BBBBHHII", data[off:off + 16])
        out.append((w or 256, h or 256, data[img_off:img_off + size]))
    return out


def _rva_to_off(sections, rva):
    for va, vsize, raw_ptr, raw_size in sections:
        if va <= rva < va + max(vsize, raw_size):
            return raw_ptr + (rva - va)
    return None


def pe_resource_blobs(path: str, want_types):
    """解析 PE 资源目录，返回 ``{type_id: [载荷bytes, ...]}``。

    一次性抽出 RT_ICON / RT_GROUP_ICON / RT_VERSION 三类（同一棵资源树走一遍），
    避免为版本号再写一份 PE 解析 —— 两份解析迟早会漂移。
    """
    with open(path, "rb") as fh:
        data = fh.read()
    if data[:2] != b"MZ":
        raise ValueError("不是 PE 文件：%s" % path)
    pe_off = struct.unpack("<I", data[0x3C:0x40])[0]
    if data[pe_off:pe_off + 4] != b"PE\x00\x00":
        raise ValueError("PE 签名不对")
    coff = pe_off + 4
    n_sections = struct.unpack("<H", data[coff + 2:coff + 4])[0]
    opt_size = struct.unpack("<H", data[coff + 16:coff + 18])[0]
    opt = coff + 20
    magic = struct.unpack("<H", data[opt:opt + 2])[0]
    dd_off = opt + (112 if magic == 0x20B else 96)          # PE32+ : PE32
    res_rva, _res_size = struct.unpack("<II", data[dd_off + 8 * 2:dd_off + 8 * 2 + 8])
    out = {t: [] for t in want_types}
    if not res_rva:
        return out
    sec_off = opt + opt_size
    sections = []
    for i in range(n_sections):
        b = sec_off + i * 40
        vsize, va = struct.unpack("<II", data[b + 8:b + 16])
        raw_size, raw_ptr = struct.unpack("<II", data[b + 16:b + 24])
        sections.append((va, vsize, raw_ptr, raw_size))
    res_off = _rva_to_off(sections, res_rva)
    if res_off is None:
        return out

    def subdir_entries(off):
        nnamed, nid = struct.unpack("<HH", data[off + 12:off + 16])
        out = []
        for i in range(nnamed + nid):
            b = off + 16 + i * 8
            name_id = struct.unpack("<I", data[b:b + 4])[0]
            offset = struct.unpack("<I", data[b + 4:b + 8])[0]
            out.append((name_id, offset))
        return out

    for name_id, offset in subdir_entries(res_off):
        if name_id & 0x80000000:
            continue                                        # 具名条目，跳过
        type_id = name_id & 0xFFFF
        if type_id not in out:
            continue
        type_off = res_off + (offset & 0x7FFFFFFF)
        for _nid2, off2 in subdir_entries(type_off):        # 名字层（资源 ID）
            name_off = res_off + (off2 & 0x7FFFFFFF)
            for _lang, off3 in subdir_entries(name_off):    # 语言层
                data_off = res_off + (off3 & 0x7FFFFFFF)
                rva, size = struct.unpack("<II", data[data_off:data_off + 8])
                foff = _rva_to_off(sections, rva)
                if foff is not None:
                    out[type_id].append(data[foff:foff + size])
    return out


def pe_icon_payloads(path: str):
    """兼容旧调用：返回 (RT_ICON 载荷列表, RT_GROUP_ICON 条目数)。"""
    r = pe_resource_blobs(path, (RT_ICON, RT_GROUP_ICON))
    return r[RT_ICON], len(r[RT_GROUP_ICON])


def pe_file_version(path: str):
    """从 RT_VERSION 资源里取 FileVersion，返回点分字符串（如 "2026.10.3.10"）。

    VS_VERSIONINFO 布局（定长部分）：
      0   WORD  wLength / wValueLength / wType
      6   WCHAR szKey[] = "VS_VERSION_INFO"（含结尾 NUL）
      …   2 字节 Padding1
      …   VS_FIXEDFILEINFO：dwSignature(0xFEEF04BD) / dwStrucVersion /
          dwFileVersionMS / dwFileVersionLS / …

    实现上**不按公式硬算偏移**（VS_FIXEDFILEINFO 前面还有 Padding1 与对齐填充，
    各工具链给的字节数不一致，本项目实测就差 8 字节），而是在 szKey 之后的
    一个小窗口里**搜 dwSignature 特征值** —— 签名是 4 字节定值，撞车概率可忽略，
    比维护偏移公式稳。只需 MS/LS 即可还原四段版本，不必解析后面的 StringFileInfo。
    """
    key = b"V\x00S\x00_\x00V\x00E\x00R\x00S\x00I\x00O\x00N\x00"
    sig = b"\xbd\x04\xef\xfe"
    for blob in pe_resource_blobs(path, (RT_VERSION,))[RT_VERSION]:
        idx = blob.find(key)
        if idx < 0:
            continue
        window = blob[idx + len(key): idx + len(key) + 64]   # 定长头之后的小窗口
        pos = window.find(sig)
        if pos < 0:
            continue
        base = idx + len(key) + pos
        ms, ls = struct.unpack("<II", blob[base + 8:base + 16])
        return "%d.%d.%d.%d" % (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
    return ""


def selftest() -> int:
    """判别力自检（合成 ICO）：解析出正确载荷 / 改一字节不再相同 / 非法 ICO 被拒。"""
    import tempfile

    payload = b"\x89PNG\r\n\x1a\n" + b"FAKEICON" * 4
    header = b"\x00\x00\x01\x00" + struct.pack("<H", 1)
    entry = struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, 32, len(payload), 22)
    ico = header + entry + payload
    ok = 0
    with tempfile.TemporaryDirectory() as td:
        good = os.path.join(td, "ok.ico")
        with open(good, "wb") as fh:
            fh.write(ico)
        got = ico_payloads(good)
        c1 = (len(got) == 1 and got[0][0] == 16 and got[0][1] == 16 and got[0][2] == payload)
        print("  [%s] 合成 ICO 解析出正确宽高与载荷" % ("OK" if c1 else "FAIL"))
        ok += 1 if c1 else 0

        bad = os.path.join(td, "tampered.ico")
        with open(bad, "wb") as fh:
            fh.write(header + entry + payload[:-1] + bytes([payload[-1] ^ 0xFF]))
        got2 = ico_payloads(bad)
        c2 = (got2[0][2] != got[0][2])
        print("  [%s] 改一字节 ⇒ 与原始载荷不再相同（逐字节比对有判别力）"
              % ("OK" if c2 else "FAIL"))
        ok += 1 if c2 else 0

        junk = os.path.join(td, "junk.ico")
        with open(junk, "wb") as fh:
            fh.write(b"NOT_AN_ICO")
        try:
            ico_payloads(junk)
            c3 = False
        except ValueError:
            c3 = True
        print("  [%s] 非 ICO 文件 ⇒ ValueError（不静默当空）" % ("OK" if c3 else "FAIL"))
        ok += 1 if c3 else 0

        notpe = os.path.join(td, "notpe.exe")
        with open(notpe, "wb") as fh:
            fh.write(b"NOT_A_PE_FILE")
        try:
            pe_icon_payloads(notpe)
            c4 = False
        except ValueError:
            c4 = True
        print("  [%s] 非 PE 文件 ⇒ ValueError" % ("OK" if c4 else "FAIL"))
        ok += 1 if c4 else 0
    print("[SELFTEST] %d/4 格合预期" % ok)
    return 0 if ok == 4 else 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=DEFAULT_EXE)
    ap.add_argument("--ico", default=DEFAULT_ICO)
    ap.add_argument("--selftest", action="store_true", help="合成 ICO 判别力自检")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    P = F = 0

    def check(desc, cond, detail=""):
        nonlocal P, F
        if cond:
            P += 1
            print("  PASS  %s" % desc)
        else:
            F += 1
            print("  FAIL  %s  -> %s" % (desc, detail))

    print("===== exe 图标 + 版本门禁（字节级比对）=====")
    if not os.path.isfile(args.ico):
        # .ico 是**仓库内**文件，缺失属仓库缺陷 → 判红（不是"没构建"）
        print("  FAIL  前置：.ico 不存在（%s）—— 仓库缺陷，不是构建未跑" % args.ico)
        return 1
    if not os.path.isfile(args.exe):
        # ⚠ 显式跳过，**绝不静默通过**：CI 每次都是干净 clone、本就没有 dist。
        # 退出码 2（非 0）确保调用方不会把它当成"校验通过"。
        print("  SKIP  未找到 exe：%s" % args.exe)
        print("        本次**未做任何产物校验**（图标/版本都没验）。")
        print("        原因：CI 是干净 clone、dist/ 不入仓。产物校验须在构建后本地跑，")
        print("        或把打包产物校验移到发版流水线。绝不可把 SKIP 读成 PASS。")
        return 2

    src = ico_payloads(args.ico)
    got, groups = pe_icon_payloads(args.exe)
    print("  我方 .ico：%d 档 %s" % (len(src), [ "%dx%d" % (w, h) for w, h, _ in src ]))
    print("  exe 内 RT_ICON：%d 条 ｜ RT_GROUP_ICON 条目：%d" % (len(got), groups))

    check("exe 资源里存在 RT_ICON 条目", len(got) > 0, "一条都没有 → 图标没进资源")
    matched = sum(1 for _w, _h, blob in src if any(blob == g for g in got))
    check("我方 .ico 的每一档载荷都在 exe 里逐字节相同（%d/%d）" % (matched, len(src)),
          matched == len(src),
          "未命中 %d 档 —— 说明 exe 里不是我们的图标" % (len(src) - matched))
    check("嵌入档位数 ≥ 我方档位数（多档内嵌，防缩放发糊）",
          len(got) >= len(src), "exe %d < ico %d" % (len(got), len(src)))
    check("存在 RT_GROUP_ICON（图标组，资源管理器据此挑档）", groups > 0, "无图标组")

    # --- 版本号：exe 资源前三段必须等于 version.py 的单一源 ---
    want = source_version()
    got_v = pe_file_version(args.exe)
    print("  源码版本单一源：%s ｜ exe FileVersion：%s"
          % (want or "（读不到）", got_v or "（读不到）"))
    check("exe 存在 RT_VERSION 版本资源", bool(got_v),
          "读不到 FileVersion —— 版本资源缺失或格式异常")
    if want and got_v:
        # 第四段 HHMM 是构建时分（同一发布版本的多次构建会不同），不参与比对。
        # ⚠ 前三段按**数值**比（`_lib.same_release_date`）：exe 的 FileVersion 是 Windows
        #   数值四段、存不下前导零 ⇒ 源 `2026.11.01` 进 exe 必然变 `2026.11.1`，
        #   按字符串比会把**同一个版本**判成"漂移"（§161 轮首次撞日号 <10 时假红两处）。
        same = _lib.same_release_date(got_v, want)
        check("exe 版本前三段与 version.py 一致（%s vs %s）" % (want, got_v),
              same is True,
              "读不出可比的版本段（判红，不猜）" if same is None
              else "版本漂移：改了 version.py 但忘记重新构建？"
                   "（用户从 exe 文件属性看到的会是旧版本）")

    print("-" * 62)
    print("----- 结果：%d PASS / %d FAIL -----" % (P, F))
    return 0 if F == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
