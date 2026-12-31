# -*- coding: utf-8 -*-
"""openpyxl 建树路径的 XML 实体加固：三种环境 × 五个载荷的行为判据（A-37 · WP-04 / WP-04b，2026-12-27–28）。

背景（2026-12-27 全面审查 R2-13 / R3-5）
--------------------------------------
客户 ``.xlsm`` / ``.xlsx`` 部件在生产侧有一条路是**交给 openpyxl 建树**（``load_workbook``）。
openpyxl 拒绝 DTD 实体声明的前提是环境里装着 ``defusedxml``；而它此前**只作为 dev 传递依赖**
（``cyclonedx-python-lib → py-serializable``）碰巧在场——``requirements.txt`` 没有声明它，
删掉一个生成工具就可能让加固**静默消失**，而所有门禁照旧全绿。

本套件钉四件事
--------------
① **默认环境里加固真的生效**：``openpyxl.xml.DEFUSEDXML`` 为真、环境里没有 ``lxml``、
   三种攻击载荷全部被拒；
② **回落路径的真实边界**（``defusedxml`` 缺席，或被 ``OPENPYXL_DEFUSEDXML`` 关掉）：
   外部实体与 10⁷ 倍实体放大**仍然被拒**，正常工作簿照旧能读；
③ **载荷是活的**：换一个会解析外部实体的解析器，诱饵内容就真的出来 ⇒ 「被拒」不是
   因为载荷本身是坏文件；
④ **外置 DTD 载荷也是活的**（WP-04b，2026-12-28）：实体声明放在外部 DTD 里，换成会读
   外部子集的参照解析器（lxml）诱饵照样出来；生产三种环境照旧全拒。

⚠ 回落路径**不等价**于加固路径（2026-12-27 实测）：``defusedxml`` 缺席时标准库会**照常展开**
10⁴ 倍的内部实体（200 万字符，调用不报错），只靠 expat 的放大上限在 10⁷ 倍时才拒。
所以本套件对回落环境**不**要求「小放大也拒」——把没发生的事写成判据就是假绿；
这正是必须在运行期清单里显式声明它的理由。

**外置 DTD（WP-04b）**：``<!DOCTYPE … SYSTEM "…">`` 指向一份外部 DTD，实体在那里声明。标准库 expat
默认不读外部子集 ⇒ 连③那个「天真解析器」都演示不出泄漏（2026-12-28 实测：``undefined entity``），
所以参照解析器换成 **lxml**（libxml2，``load_dtd=True`` 即读出诱饵；它自己的默认配置同样不读外部子集）。
⚠ lxml **不进主 venv**：openpyxl 一见到它就切到 ``LXML`` 模式 ⇒ 全套测试换解析器、本文件①的环境断言
也会红。它经 ``tools/external_tools.json`` 哈希钉死、自举到 ``tools/bin/lxml-ref``（不入库），
**只在④起的测试子进程的 ``sys.path`` 里出现**。未自举时④带内联四要素跳过——生产侧对这份载荷的
「被拒」判据（三环境全拒、不泄漏）在①②里照常跑，不受参照解析器在不在场影响。

生产入口取 ``app.api.ledger._ledger_points_from_xlsx``：台账导入吃的是**用户上传的原始字节**，
是全仓最靠外的那一个 ``load_workbook``。
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import openpyxl
import pytest

_ROOT = Path(__file__).resolve().parents[1]

# 诱饵文件的内容 = 「泄漏了就会出现的那串字」。
_CANARY = "CANARY-MARKER-7f3a9c1e5b2d"

_BENIGN = "00_benign.xlsx"
_XXE = "01_xxe_file.xlsx"            # 内部子集里声明外部通用实体，指向诱饵文件
_SMALL = "02_laughs_1e4.xlsx"        # 10⁴ 倍内部实体放大（200 万字符）：只有加固路径拒
_HUGE = "03_laughs_1e7.xlsx"         # 10⁷ 倍：两条路径都拒
_EXTDTD = "04_extdtd_file.xlsx"      # 实体声明在外部 DTD 里：只有会读外部子集的解析器才上钩
_REJECTED_EVERYWHERE = (_XXE, _HUGE, _EXTDTD)
_ALL_ATTACKS = (_XXE, _SMALL, _HUGE, _EXTDTD)

_DECL_YES = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'   # WPS / Excel 写出的常态
_DECL_NO = '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'       # 外置 DTD 载荷专用

# 子进程探针：按 MODE 摆好环境后，经生产入口逐个加载载荷，把结果打成一行 JSON。
# 为什么要子进程：openpyxl 的 ``DEFUSEDXML`` 是**导入期**常量，进程内改不了；
# 而「干净环境」只能是「让 defusedxml / lxml 装不上」的独立解释器。
_CHILD = r'''
import importlib, json, os, sys, time, traceback

MODE, PAYLOAD_DIR, ROOT = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, os.path.join(ROOT, "web", "backend"))

if MODE == "block":
    class _Blocker:
        """让 defusedxml / lxml「装不上」：模拟只装了运行期清单的干净环境。"""
        def find_spec(self, name, path=None, target=None):
            if name.split(".", 1)[0] in ("defusedxml", "lxml"):
                raise ImportError("blocked-by-probe: " + name)
            return None
    sys.meta_path.insert(0, _Blocker())
elif MODE == "env":
    os.environ["OPENPYXL_DEFUSEDXML"] = "False"

from openpyxl.xml import DEFUSEDXML, LXML  # noqa: E402

probe = {}
for mod in ("defusedxml", "lxml"):
    try:
        importlib.import_module(mod)
        probe[mod] = "importable"
    except ImportError:
        probe[mod] = "absent"

from app.api import ledger  # noqa: E402

out = {"mode": MODE, "defusedxml_flag": bool(DEFUSEDXML), "lxml_flag": bool(LXML),
       "probe": probe, "results": {}}
for name in sorted(os.listdir(PAYLOAD_DIR)):
    if not name.endswith(".xlsx"):
        continue
    with open(os.path.join(PAYLOAD_DIR, name), "rb") as fh:
        raw = fh.read()
    t0 = time.perf_counter()
    try:
        points, _note = ledger._ledger_points_from_xlsx(raw)
        out["results"][name] = {"ok": True, "points": list(points)[:10], "err": "",
                                "sec": round(time.perf_counter() - t0, 3)}
    except Exception as exc:  # 探针要如实记录任何拒绝形态，不是吞异常
        chain = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        out["results"][name] = {"ok": False, "points": [],
                                "err": type(exc).__name__ + ": " + str(exc)[:300],
                                "chain": chain[-4000:],
                                "sec": round(time.perf_counter() - t0, 3)}
sys.stdout.write("\n__RESULT__" + json.dumps(out) + "\n")
'''


def _sheet(doctype: str, cell: str, decl: str = _DECL_YES) -> bytes:
    """造一个最小 worksheet 部件：A1 放攻击单元，B1 放表头「编号」。

    ``decl`` 是 XML 声明：外置 DTD 载荷必须用 ``standalone="no"``（原因见夹具里的 ``evil.dtd``）。
    """
    head = decl + doctype
    body = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetData><row r="1">'
            '<c r="A1" t="inlineStr"><is><t>' + cell + '</t></is></c>'
            '<c r="B1" t="inlineStr"><is><t>编号</t></is></c>'
            '</row></sheetData></worksheet>')
    # 全程用拼接而不是 % / .format：载荷里本来就带 % 与花括号。
    return (head + body).encode("utf-8")


def _normal_workbook() -> bytes:
    """一份完全正常的 xlsx：表头「测点编号」+ 两行编号。既是对照，也是下面换部件的底包。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "测点编号"
    ws["A2"] = "LD-01"
    ws["A3"] = "LD-02"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _xlsx_with_sheet(sheet_xml: bytes) -> bytes:
    """把正常工作簿的 sheet1 部件原地换成给定字节（保 zip 结构）。

    先把原包各成员**读出来**再写新包：``writestr`` 会改写传入的 ``ZipInfo``
    （含 ``header_offset``），拿源包的 info 对象边读边写会读花。
    """
    with zipfile.ZipFile(io.BytesIO(_normal_workbook())) as src:
        members = [(info.filename, src.read(info.filename)) for info in src.infolist()]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for name, blob in members:
            dst.writestr(name, sheet_xml if name == "xl/worksheets/sheet1.xml" else blob)
    return out.getvalue()


def _laughs(levels: int) -> tuple[str, str]:
    """返回 (内部子集 DTD, 单元引用)：``levels`` 个实体逐层 ×10（200 字符原子）。

    展开倍数 = 10^(levels-1)：``_laughs(5)`` 即 10⁴ 倍 = 200 万字符。
    """
    ents = ['<!ENTITY l0 "' + "A" * 200 + '">']
    for i in range(1, levels):
        ents.append('<!ENTITY l' + str(i) + ' "' + ("&l" + str(i - 1) + ";") * 10 + '">')
    return "<!DOCTYPE worksheet [" + "".join(ents) + "]>", "&l" + str(levels - 1) + ";"


@pytest.fixture()
def payloads(tmp_path):
    """四个载荷 + 诱饵文件；返回载荷目录。"""
    bait = tmp_path / "bait.txt"
    bait.write_text(_CANARY, encoding="utf-8")
    bait_uri = bait.as_uri()
    # 外置 DTD：实体声明不在这张表里，而在旁边这份 evil.dtd 里。⚠ 声明必须是 standalone="no"：
    # 带 "yes" 等于承诺「本文档不依赖外部声明」，libxml2 见了直接拒（2026-12-28 实测）⇒ 载荷就是死的。
    dtd = tmp_path / "evil.dtd"
    dtd.write_text('<!ENTITY xxe SYSTEM "' + bait_uri + '">', encoding="utf-8")

    small_dtd, small_cell = _laughs(5)   # 10⁴ 倍
    huge_dtd, huge_cell = _laughs(8)    # 10⁷ 倍
    files = {
        _BENIGN: _normal_workbook(),
        _XXE: _xlsx_with_sheet(
            _sheet('<!DOCTYPE worksheet [<!ENTITY xxe SYSTEM "' + bait_uri + '">]>', "&xxe;")),
        _SMALL: _xlsx_with_sheet(_sheet(small_dtd, small_cell)),
        _HUGE: _xlsx_with_sheet(_sheet(huge_dtd, huge_cell)),
        _EXTDTD: _xlsx_with_sheet(
            _sheet('<!DOCTYPE worksheet SYSTEM "' + dtd.as_uri() + '">', "&xxe;", decl=_DECL_NO)),
    }
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    return tmp_path


def _run_child(mode: str, payload_dir: Path) -> dict:
    """在独立解释器里按 ``mode`` 摆好环境并加载全部载荷；返回探针 JSON。"""
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, "-c", _CHILD, mode, str(payload_dir), str(_ROOT)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=180, env=env, cwd=str(_ROOT), check=False,
    )
    marker = "\n__RESULT__"
    assert marker in proc.stdout, (
        f"子进程探针没有产出结果（mode={mode}）\nrc={proc.returncode}\n"
        f"stdout 尾部：{proc.stdout[-800:]}\nstderr 尾部：{proc.stderr[-1500:]}")
    return json.loads(proc.stdout.rsplit(marker, 1)[1])


def _assert_rejected(report: dict, name: str, mode: str) -> None:
    res = report["results"][name]
    assert not res["ok"], f"[{mode}] {name} 被当成正常工作簿读进来了：{res['points'][:3]}"


def _assert_no_leak(report: dict, name: str, mode: str) -> None:
    blob = json.dumps(report["results"][name], ensure_ascii=False)
    assert _CANARY not in blob, f"[{mode}] {name} 把诱饵内容带出来了（结果或异常文本里）"


def _assert_benign_ok(report: dict, mode: str) -> None:
    res = report["results"][_BENIGN]
    assert res["ok"] and res["points"] == ["LD-01", "LD-02"], (
        f"[{mode}] 正常工作簿读不动了 ⇒ 上面的「被拒」可能只是什么文件都读不了：{res}")


def test_default_env_hardening_is_effective(payloads):
    """① 默认环境：openpyxl 认到了 defusedxml ⇒ 四种攻击载荷全拒（外置 DTD：expat 不读外部子集 ⇒ 未定义实体）。"""
    report = _run_child("default", payloads)
    assert report["probe"]["defusedxml"] == "importable", (
        f"环境里缺 defusedxml ⇒ requirements.txt 的声明没有落到实际环境里：{report['probe']}")
    assert report["defusedxml_flag"] is True, "defusedxml 装着但 openpyxl 没走加固路径（环境变量关了？）"
    assert report["lxml_flag"] is False, (
        "环境里有 lxml：两个 spec 都显式排除它，且 lxml 默认解析外部实体 ⇒ 加固路径被换掉")
    _assert_benign_ok(report, "default")
    for name in _ALL_ATTACKS:
        _assert_rejected(report, name, "default")
        _assert_no_leak(report, name, "default")


@pytest.mark.parametrize("mode", ["block", "env"])
def test_fallback_env_still_rejects_external_and_huge_expansion(payloads, mode):
    """② 回落路径：外部实体 / 10⁷ 倍放大照样被拒，正常工作簿照旧能读。

    10⁴ 倍放大在回落路径**不要求被拒**（见模块头：标准库会展开它）——只钉「不泄漏、不卡死」。
    """
    report = _run_child(mode, payloads)
    assert report["defusedxml_flag"] is False, f"[{mode}] 本用例要的是回落路径，却仍走了加固路径"
    if mode == "block":
        assert report["probe"] == {"defusedxml": "absent", "lxml": "absent"}, report["probe"]
    _assert_benign_ok(report, mode)
    for name in _REJECTED_EVERYWHERE:
        _assert_rejected(report, name, mode)
    for name in _ALL_ATTACKS:
        _assert_no_leak(report, name, mode)
    small = report["results"][_SMALL]
    assert small["sec"] < 30, f"[{mode}] 10⁴ 倍放大把加载拖住了：{small}"


def _naive_parse(data: bytes) -> str:
    """故意「天真」的解析器：外部实体一律按 systemId 读文件喂回去，返回全部字符数据。

    只用于**载荷自证**——证明「被拒」不是因为载荷本身是坏文件。
    """
    import urllib.parse
    import xml.parsers.expat as expat

    parser = expat.ParserCreate()
    text: list[str] = []

    def _chars(chunk: str) -> None:
        text.append(chunk)

    def _external(context, base, system_id, public_id):  # noqa: ANN001 - expat 回调（四参形态）
        path = urllib.parse.unquote(urllib.parse.urlparse(system_id).path).lstrip("/")
        if not os.path.isfile(path):
            return 1
        sub = parser.ExternalEntityParserCreate(context)
        sub.CharacterDataHandler = _chars
        with open(path, "rb") as fh:
            sub.ParseFile(fh)
        return 1

    parser.CharacterDataHandler = _chars
    parser.ExternalEntityRefHandler = _external
    parser.Parse(data, True)
    return "".join(text)


def test_payloads_are_live_attacks(payloads):
    """③ 载荷自证：换成会解析外部实体的解析器，诱饵内容就真的出来；加固解析器则拒绝。"""
    import xml.etree.ElementTree as ET

    from defusedxml.common import EntitiesForbidden
    from defusedxml.ElementTree import fromstring as hardened_fromstring

    with zipfile.ZipFile(payloads / _XXE) as z:
        xxe = z.read("xl/worksheets/sheet1.xml")
    assert _CANARY in _naive_parse(xxe), "天真解析器没把诱饵读出来 ⇒ XXE 载荷是死的，①② 的「被拒」不作数"

    small_dtd, small_cell = _laughs(5)
    laughs = _sheet(small_dtd, small_cell)
    try:
        root = ET.fromstring(laughs)
    except ET.ParseError as exc:
        assert "amplification" in str(exc).lower(), f"十亿笑载荷不是死于放大上限，而是别的原因：{exc}"
    else:
        size = sum(len(t.text or "") for t in root.iter() if t.tag.endswith("}t"))
        assert size > 10**6, f"十亿笑载荷没展开（{size} 字符）⇒ 载荷是死的"
    for xml_bytes in (xxe, laughs):
        with pytest.raises(EntitiesForbidden):
            hardened_fromstring(xml_bytes)


# --------------------------------------------------------------------------- #
# ④ 外置 DTD 载荷自证（WP-04b，2026-12-28）：参照解析器 = lxml（libxml2），与主 venv 隔离
# --------------------------------------------------------------------------- #
_REF_DIR = _ROOT / "tools" / "bin" / "lxml-ref"

# 参照解析器探针：``-I -B`` 起独立解释器，只把隔离目录放进 sys.path。``load_dtd=True`` 即「天真」：
# 读外部子集、照常展开实体（lxml 自己的默认配置不读外部子集，所以默认配置同样演示不出泄漏）。
_REF_CHILD = r'''
import json, sys
ref_dir, sheet_path, marker = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, ref_dir)
import lxml
from lxml import etree

out = {"lxml_file": lxml.__file__, "lxml_version": lxml.__version__, "leak": 0, "err": ""}
try:
    with open(sheet_path, "rb") as fh:
        data = fh.read()
    parser = etree.XMLParser(resolve_entities=True, load_dtd=True, no_network=True)
    root = etree.fromstring(data, parser)
    out["leak"] = "".join(root.itertext()).count(marker)
except Exception as exc:  # 探针如实记录任何拒绝形态
    out["err"] = type(exc).__name__ + ": " + str(exc)[:300]
sys.stdout.write("\n__RESULT__" + json.dumps(out) + "\n")
'''

# 未自举时的跳过凭据：本地通道与 CI 通道都认内联四要素。只许 MISSING 跳过——目录在场但被换过
# （HASH_MISMATCH）必须红，不许拿「环境缺失」盖住。
_REF_SKIP = (
    "参照解析器 lxml-ref 未就绪（{state}：{reason}）⇒ 外置 DTD 载荷的「活性」这一条没法自证；"
    "生产侧三种环境对它的「被拒」判据在同文件①②里照常跑"
    " | 四要素：原因=环境缺失：tools/bin/lxml-ref 不在场（不入库的外部参照工具）；"
    "责任人=维护者；"
    "补跑=py -3 tools/_bootstrap_external_tools.py --apply --only lxml-ref 后重跑本文件；"
    "复核=2027-06-30"
)


def _lxml_ref_state() -> dict:
    """参照解析器的现取状态（走自举模块的 ``status``；本套件**不下载**任何东西）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_bootstrap_external_tools", _ROOT / "tools" / "_bootstrap_external_tools.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.status("lxml-ref", manifest=mod.load_manifest())


def test_external_dtd_payload_is_live_under_reference_parser(payloads):
    """④ 外置 DTD 载荷自证：参照解析器 lxml 读得出诱饵 ⇒ 矩阵里对它的「被拒」不是因为载荷是死的。

    lxml 不进主 venv（openpyxl 见到它就换解析器）：经 ``tools/external_tools.json`` 哈希钉死、
    自举到 ``tools/bin/lxml-ref``，只在本用例起的子进程里上 ``sys.path``。
    """
    import importlib.util
    import xml.etree.ElementTree as ET

    from defusedxml.common import DefusedXmlException
    from defusedxml.ElementTree import fromstring as hardened_fromstring

    assert importlib.util.find_spec("lxml") is None, (
        "主 venv 里出现了 lxml：openpyxl 会切到 LXML 模式、全套测试换解析器（套件①也会红）——"
        "把它卸掉；参照解析器只准待在 tools/bin/lxml-ref")
    ref = _lxml_ref_state()
    if ref["state"] == "MISSING":
        pytest.skip(_REF_SKIP.format(state=ref["state"], reason=ref["reason"]))
    assert ref["state"] == "READY", (
        f"参照解析器目录在场但不可用（{ref['state']}：{ref['reason']}）⇒ 这不是环境缺失，是它被换过或坏了")

    # 喂给参照解析器的必须是矩阵里**同一份** worksheet 字节（从载荷 zip 里读回，不另造）
    with zipfile.ZipFile(payloads / _EXTDTD) as z:
        data = z.read("xl/worksheets/sheet1.xml")
    sheet = payloads / "sheet_extdtd.xml"
    sheet.write_bytes(data)
    proc = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", "-c", _REF_CHILD, str(_REF_DIR), str(sheet), _CANARY],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False)
    marker = "\n__RESULT__"
    assert marker in proc.stdout, (
        f"参照解析器探针没产出结果：rc={proc.returncode}\nstderr 尾部：{proc.stderr[-1500:]}")
    res = json.loads(proc.stdout.rsplit(marker, 1)[1])
    assert Path(res["lxml_file"]).resolve().is_relative_to(_REF_DIR.resolve()), (
        f"lxml 不是从隔离目录加载的：{res['lxml_file']}")
    assert res["leak"] >= 1 and not res["err"], (
        f"参照解析器没把诱饵读出来 ⇒ 外置 DTD 载荷是死的，矩阵里对它的「被拒」不作数：{res}")

    # 同一份字节：加固解析器与标准库都拒（这里钉解析器层；生产入口的三环境在①②里钉）
    with pytest.raises((ET.ParseError, DefusedXmlException)):
        hardened_fromstring(data)
    with pytest.raises(ET.ParseError):
        ET.fromstring(data)


if __name__ == "__main__":
    # 主入口逐套件起子进程跑本文件；缺这个垫片会「只定义函数就退出、零输出」⇒ 入口预检 REFUSE。
    sys.exit(pytest.main([__file__, "-q"]))
