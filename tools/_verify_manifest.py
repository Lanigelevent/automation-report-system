# -*- coding: utf-8 -*-
"""读取 exe 的 RT_MANIFEST 资源，确认 DPI 感知清单已嵌入。

用法：py -3 tools/_verify_manifest.py [exe路径]
缺省路径：仓库 dist\监测数据自动添加工具.exe

【2026-09-02 全检 G3 修复】旧版 ctypes 封送有 bug 导致假阴性：
  FindResourceW(h, 1, RT_MANIFEST) —— 未声明 argtypes/restype 时，整型实参按
  c_int 传给声明为指针的形参（64 位下高 4 字节垃圾），且未做 MAKEINTRESOURCE
  语义（资源 id <65536 时应伪装成指针值本身），故恒报 "RT_MANIFEST #1 not
  found: 1812"，与"字节命中 dpiAware"互相矛盾。本版补全封送并显式构造
  MAKEINTRESOURCEW，若资源确实缺失才报错。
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

import ctypes
import os
import sys
from ctypes import wintypes

LOAD_LIBRARY_AS_DATAFILE = 0x00000002
RT_MANIFEST = 24            # 资源类型：清单
MANIFEST_RES_ID = 1         # CREATEPROCESS_MANIFEST_RESOURCE_ID（exe 用）

k = ctypes.windll.kernel32
k.LoadLibraryExW.restype = wintypes.HMODULE
k.LoadLibraryExW.argtypes = [wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD]
k.FindResourceW.restype = wintypes.HRSRC
k.FindResourceW.argtypes = [wintypes.HMODULE, wintypes.LPCWSTR, wintypes.LPCWSTR]
k.SizeofResource.restype = wintypes.DWORD
k.SizeofResource.argtypes = [wintypes.HMODULE, wintypes.HRSRC]
k.LoadResource.restype = wintypes.HGLOBAL
k.LoadResource.argtypes = [wintypes.HMODULE, wintypes.HRSRC]
k.LockResource.restype = wintypes.LPVOID
k.LockResource.argtypes = [wintypes.HGLOBAL]
k.FreeLibrary.restype = wintypes.BOOL
k.FreeLibrary.argtypes = [wintypes.HMODULE]


def _makeintresw(res_id: int) -> wintypes.LPCWSTR:
    """MAKEINTRESOURCEW 语义：把 <65536 的整型资源 id 伪装成 LPCWSTR 指针。

    指针的「地址值」即资源 id（高位字为 0），Windows 资源 API 据此区分
    「整数 id」与「名字字符串」。不能用字符串 "1"——那会被当成名字查找。
    """
    if not 0 <= res_id < 0x10000:
        raise ValueError("resource id 超出 MAKEINTRESOURCE 范围: %d" % res_id)
    return ctypes.cast(res_id, wintypes.LPCWSTR)


def read_manifest(exe_path: str):
    if not os.path.exists(exe_path):
        raise SystemExit("exe 不存在：%s" % exe_path)
    h = k.LoadLibraryExW(exe_path, None, LOAD_LIBRARY_AS_DATAFILE)
    if not h:
        raise SystemExit("LoadLibraryExW failed: %d" % k.GetLastError())
    try:
        hrsrc = k.FindResourceW(h, _makeintresw(MANIFEST_RES_ID),
                                _makeintresw(RT_MANIFEST))
        if not hrsrc:
            raise SystemExit(
                "RT_MANIFEST #%d 未找到（error %d）——清单确实未嵌入，"
                "或资源名不是 #1；请用资源查看器复核。" % (MANIFEST_RES_ID,
                                                    k.GetLastError()))
        size = k.SizeofResource(h, hrsrc)
        hgl = k.LoadResource(h, hrsrc)
        if not hgl:
            raise SystemExit("LoadResource failed: %d" % k.GetLastError())
        ptr = k.LockResource(hgl)
        buf = ctypes.string_at(ptr, size)
    finally:
        k.FreeLibrary(h)
    xml = buf.decode("utf-8", "replace")
    print("exe : %s" % exe_path)
    print("大小: %d 字节" % size)
    ok = True
    for kw in ("dpiAware", "dpiAwareness", "PerMonitorV2", "gdiScaling"):
        hit = kw in xml
        ok = ok and hit
        print("[%s] %s" % ("FOUND" if hit else "MISS ", kw))
    print("---- manifest（前 600 字）----")
    print(xml[:600])
    return ok


if __name__ == "__main__":
    default = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "dist", "监测数据自动添加工具.exe")
    path = sys.argv[1] if len(sys.argv) > 1 else default
    ok = read_manifest(path)
    sys.exit(0 if ok else 1)
