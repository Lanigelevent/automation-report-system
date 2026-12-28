"""真机 WPS **占用 + 可驱动性探针**（【R1-3】2026-10-19 ‖ 【§163 D 项】加 COM 可用性）。

**为什么需要它**：本仓红线「勿并发驱动 WPS」（E2E 套件独占 WPS，见
``tests/run_all_tests.py`` 的 E2E 编排注释）。夜间自动轮次若撞上用户正开着
WPS，E2E 要么失败、要么与用户的工作簿抢同一个 COM 会话 ⇒ **两败俱伤**。
故夜间轮次必须先探针：**WPS 被占用 ⇒ 本轮真机 E2E 显式 SKIP**（而不是硬撞）。

**§163 加的第二问**（维护者拍板）：原来只问「现在有没有人占着 WPS」，
不问「**这个身份跑的这个会话**能不能把 WPS 表格起起来」。CI 因此一直要等
E2E 批次跑到启动阶段才暴露真因，读数是
``mode=com available=False：未检测到 Ket.Application/ET.Application/et.application``
（陷阱 **A19 第三张脸**：WPS 的 ProgID 只注册在交互式用户的 ``HKCU\\Software\\Classes``，
以 SYSTEM / 服务身份跑的 runner 在 HKCR 里**根本看不到**——"这台机装了 WPS" ≠
"runner 能驱动它"）。⇒ 现在**前置那一步就点名判红**，不再让整批真机套件去撞。

**退出码口径**（与本仓既有约定一致，见 ci.yml 里 dist 卫生步 / 夹具同步步）：

  * ``0`` —— WPS **空闲且当前身份可驱动**（CI：继续跑 E2E）；
  * ``2`` —— WPS **被占用**（环境条件，不是代码缺陷）⇒ CI 打 ``::warning::``
    并**显式 SKIP**（本仓铁律：环境缺失必须显式跳过，绝不静默假绿；也绝不
    把"永久红"的门禁留在那里 —— 那等于没有门禁）；
  * ``1`` —— 探针**自身**出错（环境探测失败）**或**「空闲但 ProgID 一条都解析不到」
    ⇒ 判红。⚠ 为什么"起不来"判红而不是 SKIP：占用是"这次不方便"（换个时间能跑），
    而"这个身份下解析不到 ProgID"是**结构性跑不了**——把它读成 SKIP，
    release-gate 就会在**没有真机证据**的情况下整条绿（= 静默假绿的另一种形态）。
    机器上确实没装 WPS 的场合（干净检出 / 别的 runner）同样判红，这是**有意**的：
    真机门禁的机器就得有真机，否则那条门禁格子不该存在。

**可驱动性怎么量**：只读注册表（``winreg`` 查 HKCR 里那几个 ProgID 在不在），
**不实例化 COM** —— ① 实例化会把 WPS 真的拉起来（副作用 + 慢 + 要收尾，探针不该
留下一个"探完就多一个进程"的现场）；② 本探针的导入足迹契约是「仅仅导入它不许
背 COM/窗口模块」（N14），在子进程里量还得再写一套。⇒ 量的是**必要条件**：
ProgID 在当前身份不可解析 ⇒ 一定起不来。可解析并不保证起得来（WPS 崩溃残留等），
那一段仍由真机套件自己判。诚实边界写在这里，不夸口成"验过了"。

**为什么不用 psutil**：后端 venv 里没有 psutil（实测 ``ModuleNotFoundError``），
而本仓的依赖面原则是"钉版 requirements 一处"——为一次进程枚举新增一个依赖
不划算。改用 **Windows 自带 API**（``CreateToolhelp32Snapshot`` 走
``Process32FirstW/NextW``）：零新增依赖、无编码问题（宽字符 API）。

**判别力自检**（本仓纪律：守卫必须自证会红）：``--selftest`` 用**注入的进程
映像名清单**驱动判定函数，验证「有 WPS 进程 ⇒ 判占用」「无 ⇒ 判空闲」
「非 WPS 进程不算占用」三条都成立。

**用法**::

    py -3 tools/_verify_wps_idle.py            # 0=空闲 / 2=被占用 / 1=探针出错
    py -3 tools/_verify_wps_idle.py --selftest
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
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
_SRC = os.path.join(_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

# WPS 映像名取**单一真值源**（ADR-4 外置的窗口特征清单），不另抄一份：
# 清单里加/减一个映像名时，本探针自动跟随。
#
# 🔴 【§129 轮 N14 · 2026-10-29】这里原来是一条**三级 import 兜底链**
#   （``wps_registry`` → ``wps_automation`` → ``wps_window``），并配注释称
#   「优先 import wps_registry（仅标准库、零依赖）⇒ 不背 COM 依赖」。
#   **那句话从未成立**：``WPS_IMAGE_NAMES`` 只是 ``wps_registry`` 里
#   profile 字典的一个**键**（``wps_registry.py:104``），模块级**没有**这个名字
#   ⇒ 第一级**每次**都 ImportError ⇒ 真正生效的一直是第二级 ``wps_automation``
#   ⇒ 仅仅**导入**本探针就把 ``monitor_tool.wps.wps_window`` / ``win32api`` /
#   ``win32process`` 一起拉了进来（取证：``py -3 -X utf8 logs/_s129_n14_probe.py``
#   —— 改前 loaded 五项，改后只剩 ``wps_registry`` 一项）。
#   ⚠ **兜底链本身就是这条静默失效的成因**：它把「第一级恒失败」洗成「一切正常」，
#   而且失败得越彻底越像没事。⇒ 改为**字典取值**（公开 accessor
#   ``get_features()``，未知 profile 自己抛 KeyError），并**删掉三级兜底**：
#   取不到清单 ⇒ 置空 + 记下 ``_LOAD_ERROR`` ⇒ ``check_now()``/``main()`` **判红**
#   （fail-closed，与「探针自身出错 ⇒ 退出码 1」的既有口径一致），绝不静默放行。
WPS_IMAGE_NAMES: tuple[str, ...] = ()
_LOAD_ERROR = ""
try:
    from monitor_tool.wps import wps_registry as _wps_registry

    WPS_IMAGE_NAMES = tuple(_wps_registry.get_features()["WPS_IMAGE_NAMES"])
except Exception as _exc:  # noqa: BLE001 — 取不到真值源必须响亮失败，不许静默判"空闲"
    _LOAD_ERROR = "%r" % (_exc,)
    WPS_IMAGE_NAMES = ()

# 「导入探针**不该**带上 COM/窗口子系统」这条契约的可观测形态（N14 判据）。
# ⚠ 判据不能在**本进程**里查（真机侧的调用方早已把这些模块载过 ⇒ 误判），
#   必须用**干净子进程**只导入探针再看 sys.modules —— 见 ``import_footprint()``。
HEAVY_MODULE_WATCH = (
    "win32com", "win32com.client", "pythoncom", "win32api", "win32process",
    "uiautomation",
    "monitor_tool.wps.wps_automation", "monitor_tool.wps.wps_window",
)


# --------------------------------------------------------------------------- #
# 进程枚举（Windows API；宽字符，无编码问题）
# --------------------------------------------------------------------------- #
def _running_image_names() -> list[str]:
    """返回当前所有进程的可执行映像名（小写、去重）。

    ⚠⚠ **2026-10-20 修正：原实现用 ``CreateToolhelp32Snapshot`` 自建结构体，
    在本机取回的映像名是**错位**的**（实测 ``"svchost.exe"`` 取成
    ``"chost.exe"``、``"System Idle Process"`` 取成 ``"ystem Process]"``
    ⇒ 名字被截掉了开头）⇒ **WPS 的映像名永远匹配不上** ⇒ 探针**恒判"空闲"**
    ⇒ 这是一道**假绿守卫**：夜间轮次"撞上用户开着的 WPS 就显式 SKIP"的机制
    **从来没生效过**（本轮真机批次被残留 WPS 堵死 8 分钟才暴露出来）。

    ⇒ 改用 ``tasklist /NH /FO CSV``：
      · ``/NH`` ⇒ 不输出表头 ⇒ **没有本地化表头**（中文 Windows 的
        "映像名称"表头问题不存在）；CSV 的**第一列就是映像名**，而映像名
        本身**从不被本地化** ⇒ 逐行按位置取第 1 字段即可；
      · 实测（2026-10-20）：tasklist 取回的映像名与真实进程**完全一致**
        （``System Idle Process`` / ``smss.exe`` / ``wps.exe`` / ``et.exe`` …），
        而 Toolhelp 那条路径取回的是错位名 ⇒ 两者对照才敢下结论。
    """
    import subprocess

    try:
        proc = subprocess.run(
            ["tasklist", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30)
    except Exception as exc:  # noqa: BLE001 - 枚举失败由调用方判红
        raise OSError("tasklist 枚举进程失败：%r" % (exc,)) from None
    names: list[str] = []
    seen: set[str] = set()
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line or not line.startswith('"'):
            continue
        first = line.split('","', 1)[0].strip('"').strip()
        if not first:
            continue
        low = first.lower()
        if low not in seen:
            seen.add(low)
            names.append(low)
    return names


# --------------------------------------------------------------------------- #
# 判定（纯函数，便于判别力自检注入）
# --------------------------------------------------------------------------- #
def decide(images, wps_names=WPS_IMAGE_NAMES) -> tuple[int, str]:
    """返回 ``(rc, why)``。

    * rc=0：空闲（没有 WPS 进程）；
    * rc=2：被占用（命中 WPS 映像名）。

    ``images`` 传**小写**映像名清单（调用方负责归一）；``wps_names`` 同样按小写比较
    （Windows 进程名大小写不敏感）。
    """
    wanted = {str(n).lower() for n in (wps_names or ())}
    hit = sorted({str(i).lower() for i in images} & wanted)
    if hit:
        return 2, "WPS 被占用：%s" % "、".join(hit)
    return 0, "WPS 空闲"


# --------------------------------------------------------------------------- #
# 可驱动性（§163 D 项）：ProgID 在**当前身份**的 HKCR 里解析得到吗
# --------------------------------------------------------------------------- #
def production_progids() -> tuple[str, ...]:
    """取生产侧那份 ProgID 候选表（``core.constants.PROG_IDS``，**惰性 import**）。

    为什么惰性：本探针有一条契约（N14）——「**仅仅导入它**不许把 COM/窗口子系统
    背进来」，而 ``check_now`` 之外的模块级 import 会被导入足迹自检看到。
    ``constants`` 目前是纯常量模块，但它一旦转手 import 了窗口侧的东西，
    模块级引用就会把那条契约搞红 ⇒ 放在函数里，用到才取。
    取不到 ⇒ 返回空元组并由调用方**判红**（fail-closed，与映像名清单同口径）。
    """
    try:
        from monitor_tool.core import constants as _c  # noqa: PLC0415 - 惰性是有意的
        return tuple(_c.PROG_IDS)
    except Exception:  # noqa: BLE001 - 取不到真值源不许静默当成"能驱动"
        return ()


def progid_resolvable(prog: str) -> bool:
    """该 ProgID 是否出现在**当前进程身份**能看到的 HKCR 里（32/64 两个视图都查）。

    HKCR 是 ``HKLM\\Software\\Classes`` 与 ``HKCU\\Software\\Classes`` 的合并视图
    ⇒ 按用户注册的 WPS 组件只在**那个用户**的会话里看得见。这正是 A19 第三张脸的
    机器可读形态：SYSTEM 身份跑时这里就是空的。
    """
    try:
        import winreg  # noqa: PLC0415 - Windows 专有，非 Windows 上按"量不到"处理
    except ImportError:
        return False
    for flag in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, prog, 0,
                                winreg.KEY_READ | flag):
                return True
        except OSError:
            continue
    return False


def com_registrable(progids=None, resolver=None) -> tuple[bool, str]:
    """``(可驱动?, 说明)``。候选表里**至少一条**能解析就算可驱动（生产按候选顺序试）。

    纯参数化 ⇒ 判别力自检可注入，不需要真机、也不需要 WPS。
    """
    ids = tuple(progids if progids is not None else production_progids())
    if not ids:
        return False, ("读不到生产 PROG_IDS（constants 导入失败或列表为空）"
                       "⇒ 可驱动性无从判定，不得当成「能跑」（fail-closed）")
    resolve = resolver or progid_resolvable
    missing: list[str] = []
    for prog in ids:
        try:
            ok = bool(resolve(prog))
        except Exception as exc:  # noqa: BLE001 - 查询本身出错不是"没注册"
            return False, "ProgID 查询抛异常（%s ⇒ %r）⇒ 探针不可判定，不得放行" % (prog, exc)
        if ok:
            return True, "ProgID 可解析：%s（候选 %d 条）" % (prog, len(ids))
        missing.append(prog)
    return False, ("当前身份解析不到任何 WPS 表格 ProgID（候选全部缺失：%s）"
                   "⇒ 真机 E2E 在这个会话里**结构性**起不来 WPS（A19 第三张脸："
                   "ProgID 通常只注册在交互式用户的 HKCU\\Software\\Classes 下，"
                   "SYSTEM / 服务身份在 HKCR 里看不到它）。修法不是改代码，"
                   "是让 runner 以能看见这些注册的身份跑（见 records/archive-2026-12-03-doc-restructure/签名与根证书部署.md §3.3b）"
                   % "、".join(missing))


# --------------------------------------------------------------------------- #
# 真机侧单一入口（fail-closed）
# --------------------------------------------------------------------------- #
#: ``check_now`` 在「空闲但驱动不了」时给 ``why`` 加的前缀 —— ``main()`` 靠它把
#: **结构性跑不了**与**探针自己坏了**打成两种标记（CI 的报错文案要指名不同的修法）。
NOT_DRIVEABLE_PREFIX = "WPS 空闲，但"


def check_now(com_checker=None) -> tuple[int, str]:
    """探针的**唯一**"现在能不能驱动 WPS"入口：``(rc, why)``，口径同 ``main()``。

    为什么要有它（N14 的**消费者侧**）：真机 UAT ``tools/_uat_value_readback.py``
    绕过 ``main()`` 直接 ``decide(_running_image_names())`` —— 而 ``decide()`` 在
    **清单为空**时按定义返回 0（"没有命中"），于是"取不到真值源"会被读成
    "WPS 空闲" ⇒ 拿用户的 WPS 去抢 COM。删掉三级兜底之后这条风险**变真**
    （原先第二级几乎总有值），故把 fail-closed 收进**一个**函数里，消费者只调它。

    §163 起这个入口回答的是**两问**：① 有没有人占着（占用 ⇒ 2，环境条件）；
    ② 空闲时这个身份**驱动得起吗**（驱动不起 ⇒ 1，结构性问题，不许读成 SKIP）。

    * rc=0 空闲且可驱动 / rc=2 被占用 / rc=1 **探针自身不可用**（清单为空、枚举失败）
      **或** ProgID 全解析不到。
    * ``com_checker``：注入用（自检 / 单测），签名 ``fn() -> (bool, str)``；
      默认走 :func:`com_registrable` 的真注册表查询。
    """
    if not WPS_IMAGE_NAMES:
        return 1, ("探针失效：取不到 WPS 映像名清单（%s）"
                   % (_LOAD_ERROR or "注册表 profile 里该键为空"))
    try:
        images = _running_image_names()
    except Exception as exc:  # noqa: BLE001 - 探针自身失败必须显式判红
        return 1, "WPS 占用探测失败：%r" % (exc,)
    rc, why = decide(images)
    if rc != 0:
        return rc, why
    ok, cwhy = (com_checker or com_registrable)()
    if not ok:
        return 1, NOT_DRIVEABLE_PREFIX + cwhy
    return 0, "%s；%s" % (why, cwhy)



# --------------------------------------------------------------------------- #
# 导入侧契约（N14）：只读一张清单 ⇒ 不许把 COM/窗口子系统一起背进来
# --------------------------------------------------------------------------- #
_FOOTPRINT_SNIPPET = (
    "import importlib.util, json, sys\n"
    "spec = importlib.util.spec_from_file_location('_vwi', sys.argv[1])\n"
    "mod = importlib.util.module_from_spec(spec)\n"
    "spec.loader.exec_module(mod)\n"
    "watch = tuple(sys.argv[2:])\n"
    "print('@@' + json.dumps({"
    "'loaded': [w for w in watch if w in sys.modules],"
    "'names': sorted(getattr(mod, 'WPS_IMAGE_NAMES', ())),"
    "'error': getattr(mod, '_LOAD_ERROR', '')}, ensure_ascii=False))\n"
)


def import_footprint(python=None) -> tuple[tuple[str, ...], tuple[str, ...], str]:
    """在**干净子进程**里只导入本探针，返回 ``(被加载的重模块, 探针清单, 载入错误)``。

    为什么走子进程：`sys.modules` 是**进程级**状态 —— 在本进程里查，任何已经
    载过 WPS 子系统的调用方（真机套件、``tests/test_wps_registry.py`` 本身）都会
    让判据**误红**；而探针的契约恰恰是「**仅仅导入它**不会产生这些模块」⇒
    只能在干净进程里量。子进程只 ``exec_module`` 探针文件，不跑任何其他代码。
    """
    import json
    import subprocess

    exe = python or sys.executable
    try:
        proc = subprocess.run(
            [exe, "-X", "utf8", "-c", _FOOTPRINT_SNIPPET,
             os.path.abspath(__file__), *HEAVY_MODULE_WATCH],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, cwd=_ROOT)
    except Exception as exc:  # noqa: BLE001 - 量不出来就如实报"量不了"
        raise OSError("导入足迹子进程失败：%r" % (exc,)) from None
    for line in (proc.stdout or "").splitlines():
        if line.startswith("@@"):
            d = json.loads(line[2:])
            return (tuple(d.get("loaded") or ()), tuple(d.get("names") or ()),
                    str(d.get("error") or ""))
    raise OSError("导入足迹子进程无输出（rc=%s）：%s"
                  % (proc.returncode, (proc.stderr or "").strip()[-300:]))


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="真机 WPS 占用探针")
    ap.add_argument("--selftest", action="store_true", help="判别力自检")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()

    rc, why = check_now()
    if rc == 1:
        if why.startswith(NOT_DRIVEABLE_PREFIX):
            # 单独一种标记：CI 的前置步骤据此打「这台机/这个身份结构性跑不了真机」的报错，
            # 而不是含糊的"探针自身失败"（后者会把人引去查探针，前者引去查 runner 身份）。
            print("WPS_IDLE=NOT_DRIVEABLE（%s）" % why)
        else:
            print("WPS_IDLE=PROBE_ERROR（%s）" % why)
        print("FAIL %s —— 不得静默放行" % why)
        return 1
    if rc == 0:
        print("WPS_IDLE=EXECUTED（%s）" % why)
        return 0
    print("WPS_IDLE=BUSY（%s）" % why)
    return 2


def _selftest() -> int:
    """判别力自检：三条判定 + 两条「不许把非 WPS 进程算成占用」。"""
    problems: list[str] = []
    names = ("wps.exe", "et.exe")

    rc, why = decide(["wps.exe"], names)
    if rc != 2:
        problems.append("有 WPS 进程却未判占用（rc=%s）" % rc)
    if "wps.exe" not in why:
        problems.append("占用原因里没有点出具体进程：%r" % why)

    rc, _ = decide(["excel.exe", "notepad.exe"], names)
    if rc != 0:
        problems.append("非 WPS 进程竟被判成占用（rc=%s）" % rc)

    rc, _ = decide([], names)
    if rc != 0:
        problems.append("空进程清单竟被判成占用（rc=%s）" % rc)

    # 大小写不敏感（Windows 进程名大小写不敏感）
    rc, _ = decide(["WPS.EXE"], names)
    if rc != 2:
        problems.append("大写映像名竟没被判占用（rc=%s）" % rc)

    # 清单为空 ⇒ 不得判占用（否则"取不到清单"会变成"永远占用"，恒红）
    rc, _ = decide(["wps.exe"], ())
    if rc != 0:
        problems.append("WPS 清单为空时竟判占用（rc=%s）—— 会让夜间轮次恒红" % rc)

    # 【2026-10-20 新增 · 独立来源交叉核对】**探针必须看到独立来源看到的 WPS**。
    #   背景：原实现用自建 Toolhelp 结构体，取回的映像名是**错位**的
    #   （"svchost.exe" → "chost.exe"、"System Idle Process" → "ystem Process]"）
    #   ⇒ WPS 名永远匹配不上 ⇒ 探针恒判"空闲" ⇒ **假绿守卫**。
    #   注入式判别力（上面五条）**抓不到**它（注入的名字本来就是对的）⇒
    #   必须加一条"枚举 ⇒ 与**独立来源**对照"的检查：这里用 PowerShell 的
    #   ``Get-Process``（与 tasklist / Toolhelp 都不同的实现）。
    #
    #   ⚠ 判据选"**WPS 漏看**"而不是"名字集合相等"：进程会起落 ⇒ 两个快照
    #   逐名比对必然有噪声（实测已抓到 nvidia-smi 这类时序抖动）⇒ 只钉
    #   **与本探针职责直接相关**的那一条：**独立来源说 WPS 在跑，探针就必须
    #   也看到它**（旧缺陷的形态正是"et.exe / wps.exe 在跑、探针一个都没看到"）。
    try:
        import subprocess as _sp
        ps = _sp.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-Process | ForEach-Object { $_.ProcessName }"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60)
        ref = {n.strip().lower() for n in (ps.stdout or "").splitlines() if n.strip()}
    except Exception as exc:  # noqa: BLE001 - 取不到独立来源就跳过（不掩盖真失败）
        ref = set()
        print("  （独立来源核对跳过：%r）" % exc)
    if ref:
        wps_base = {x.lower() for x in WPS_IMAGE_NAMES}
        probe_names = _running_image_names()
        ref_wps = {n for n in ref
                   if n in wps_base or (n + ".exe") in wps_base}
        probe_wps = {n for n in probe_names if n in wps_base}
        if ref_wps and not probe_wps:
            problems.append("独立来源（PowerShell Get-Process）看到 WPS 映像在跑（%s），"
                            "探针却一个都没看到 ⇒ 枚举取回的名字是错位的"
                            "（探针会恒判空闲 ⇒ 假绿）"
                            % "、".join(sorted(ref_wps)))
        else:
            print("  独立来源核对：独立来源 WPS 映像 %s / 探针看到 %s ⇒ 一致 ✓"
                  % ("、".join(sorted(ref_wps)) if ref_wps else "（无）",
                     "、".join(sorted(probe_wps)) if probe_wps else "（无）"))

    # 【§129 轮 N14 ① · 真值源对账】探针清单必须**逐字等于**注册表默认 profile 的值。
    #   为什么这不是"自己复读自己"：两侧是**不同的取法** —— 探针经公开 accessor
    #   ``get_features()``，这里绕过 accessor 直接按 ``KNOWN_PROFILES[DEFAULT_PROFILE]``
    #   取键。⇒ ①「把清单另抄一份进探针」②「把 accessor 改回
    #   ``from wps_registry import WPS_IMAGE_NAMES``」（模块级**没有**这个名字 ⇒ 取回
    #   空清单 ⇒ 恒判空闲），两种形态都在这条上判红，而不是静默放行。
    profile_names: tuple[str, ...] = ()
    try:
        from monitor_tool.wps import wps_registry as _reg
        profile_names = tuple(
            _reg.KNOWN_PROFILES[_reg.DEFAULT_PROFILE]["WPS_IMAGE_NAMES"])
    except Exception as exc:  # noqa: BLE001 - 对账基准取不到 ⇒ 不得自称一致
        problems.append("读不到注册表默认 profile 的 WPS_IMAGE_NAMES（%r）"
                        "⇒ 真值源对账无从做，探针不得按「一致」放行" % (exc,))
    if profile_names:
        if not WPS_IMAGE_NAMES:
            problems.append("探针清单为空（_LOAD_ERROR=%r）而注册表有 %d 个映像名"
                            "⇒ 真值源断链，且空清单会让「取不到」被读成「WPS 空闲」"
                            % (_LOAD_ERROR, len(profile_names)))
        elif tuple(WPS_IMAGE_NAMES) != profile_names:
            problems.append("探针清单与注册表默认 profile 值不一致（探针 %d 个 / 注册表 %d 个）"
                            "⇒ 单一真值源断掉了" % (len(WPS_IMAGE_NAMES),
                                                     len(profile_names)))
        else:
            print("  真值源对账：探针清单 == 注册表 %d 个映像名 ✓" % len(profile_names))

        # 【§129 轮 N14 ② · 导入足迹】在**干净子进程**里只导入探针，
        #   断言它**没有**把 COM / 窗口子系统一起拉进来。
        #   ⚠ 为什么必须走子进程：`sys.modules` 是进程级状态 —— 真机套件、
        #   ``tests/test_wps_registry.py`` 这些调用方**本来就**载过 wps_window，
        #   在本进程里查会**误红**；而契约恰恰是「仅仅导入探针不会产生它们」。
        #   这一条正是"改前必红"的那条：原三级兜底恒落到第二级 ``wps_automation``，
        #   实测改前 loaded = ``wps_window``/``win32api``/``win32process``/…（5 项）。
        try:
            loaded, sub_names, sub_err = import_footprint()
        except Exception as exc:  # noqa: BLE001 - 量不出来 ≠ 没问题
            loaded, sub_names, sub_err = (), (), ""
            problems.append("导入足迹量不出来（%r）⇒ 这条判据没有通过，只是没跑成" % (exc,))
        else:
            if sub_err:
                problems.append("干净子进程里探针 _LOAD_ERROR 非空：%s ⇒ accessor 取不到真值源"
                                % sub_err)
            if loaded:
                problems.append("仅导入探针就加载了重依赖/转手模块：%s"
                                "⇒ 与「只读一张清单、不背 COM」的契约不符（N14 的形态）"
                                % "、".join(loaded))
            elif tuple(sub_names) != tuple(sorted(profile_names)):
                problems.append("子进程里探针清单与注册表值不逐字相同（子进程 %d 个 / "
                                "注册表 %d 个）⇒ 真值源在干净进程里也没走通"
                                % (len(sub_names), len(profile_names)))
            else:
                print("  导入足迹：干净子进程只载 wps_registry，未背 COM/窗口模块 ✓")

    # 【§163 D 项 · 可驱动性通道】七格注入（四格判"不可驱动" + 三格 check_now 合成语义），
    #   全部走注入，不依赖真机 WPS，也不依赖注册表里到底装了什么。
    #   为什么这组必须存在：改之前探针**只回答占用**，于是"以 SYSTEM 身份跑 ⇒ ProgID
    #   看不见 ⇒ WPS 根本起不来"这一整类结构性缺陷，要等真机批次跑到启动阶段才暴露
    #   （CI 实测读数 `mode=com available=False`）。前置探针要么当场点名，要么就别存在。
    ids = ("Ket.Application", "ET.Application", "et.application")
    ok, why = com_registrable(ids, resolver=lambda p: False)
    if ok:
        problems.append("ProgID 全部解析不到却判「可驱动」（假绿）")
    if not all(p in why for p in ids):
        problems.append("判不可驱动时没有**点名每条候选**：%r" % why)
    ok, _ = com_registrable(ids, resolver=lambda p: p == "ET.Application")
    if not ok:
        problems.append("候选里有一条能解析却判不可驱动（生产是按候选顺序试的）")
    ok, why = com_registrable((), resolver=lambda p: True)
    if ok or "PROG_IDS" not in why:
        problems.append("PROG_IDS 为空必须判不可判定并说明原因（现在=%r）" % ((ok, why),))
    ok, why = com_registrable(ids, resolver=lambda p: (_ for _ in ()).throw(OSError("注入")))
    if ok or "不可判定" not in why:
        problems.append("查询抛异常必须判红且说「不可判定」（现在=%r）" % ((ok, why),))

    def _fake_images(lst):
        return lambda: list(lst)

    # check_now 合成语义：空闲 + 不可驱动 ⇒ **1**（不是 0，也不是 2）
    monkeyish = {"_running_image_names": _fake_images(["notepad.exe"])}
    probe_saved = _running_image_names
    try:
        globals()["_running_image_names"] = monkeyish["_running_image_names"]
        rc, why2 = check_now(com_checker=lambda: (False, "注入：ProgID 全缺"))
        if rc != 1 or not why2.startswith(NOT_DRIVEABLE_PREFIX):
            problems.append("空闲但不可驱动应判 1 且带 NOT_DRIVEABLE 前缀（现在=%r）" % ((rc, why2),))
        rc, _ = check_now(com_checker=lambda: (True, "注入：可解析"))
        if rc != 0:
            problems.append("空闲且可驱动却判 %s（反向误红）" % rc)
        globals()["_running_image_names"] = _fake_images(["et.exe"])
        rc, _ = check_now(com_checker=lambda: (False, "注入：ProgID 全缺"))
        if rc != 2:
            problems.append("占用时必须是 2（环境条件），不能被可驱动性抢判成 1（现在=%s）" % rc)
    finally:
        globals()["_running_image_names"] = probe_saved

    # 现场读数（**只报告、不判红**）：本机/本身份此刻的可驱动性，便于取证时抄一行
    live_ok, live_why = com_registrable()
    print("  可驱动性现场读数：%s" % live_why)

    print("===== _verify_wps_idle --selftest =====")
    if problems:
        print("----- 结果：FAIL -----")
        for p in problems:
            print("  FAIL %s" % p)
        return 1
    print("  占用/空闲/非WPS/大小写/空清单 五种形态判定均正确 ✓")
    print("  可驱动性通道：四类注入（全缺/命中一条/空候选表/查询抛错）+ check_now 三格合成语义均正确 ✓")
    print("  真值源对账 + 导入足迹（N14）两条契约成立 ✓")
    print("----- 结果：PASS -----")
    return 0


if __name__ == "__main__":
    sys.exit(main())
