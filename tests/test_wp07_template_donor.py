# -*- coding: utf-8 -*-
"""WP-07 配套判据：template_patch 显式 donor 不得被默认模板覆盖。

变异体 ``upgrade_macro_from_donor`` 的 ``if not src:`` 去掉 ``not`` ⇒ 显式传入的
donor 会被默认模板路径覆盖（用户指定的来源被静默换成别的世代）。既有用例在
变异试点的工作目录下跑时默认模板不存在 ⇒ 只杀死一半；这里用路径谓词劫持
``os.path.exists`` 让「默认候选存在」在任意目录都成立，从而不依赖真实 data/。
"""
from __future__ import annotations

import os
import sys
import zipfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
for _p in (_PARENT, os.path.join(_PARENT, "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from monitor_tool.core import template_patch as tp  # noqa: E402


def _tiny_xlsm(path, *, bin_bytes: bytes | None = None) -> str:
    """造最小 xlsm：控制 bin / CT / rels 三件套的存在与内容。"""
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with zipfile.ZipFile(str(path), "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/[Content_Types].xml",
                   '<Types><Default Extension="xml" ContentType="application/xml"/></Types>')
        z.writestr("xl/workbook.xml", "<workbook/>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<Relationships><Relationship Id="rId1" Target="sheet1.xml"/></Relationships>')
        if bin_bytes is not None:
            z.writestr(tp.BIN, bin_bytes)
    return str(path)


def test_explicit_donor_survives_existing_default_template(tmp_path, monkeypatch):
    """默认模板路径存在时显式 donor 仍必须被采用（杀 ``if not src`` 删 not 的变异体）。"""
    monkeypatch.setattr(tp, "_backup_template_before_write", lambda p: str(tmp_path / "bak.xlsm"))
    real_exists = tp.os.path.exists

    def fake_exists(path):
        if str(path).replace("\\", "/").endswith("data/templates/模板.xlsm"):
            return True
        return real_exists(path)

    monkeypatch.setattr(tp.os.path, "exists", fake_exists)
    new_bin = b"<jsa>explicit-donor</jsa>"
    target = _tiny_xlsm(tmp_path / "target.xlsm", bin_bytes=b"old macro")
    donor = _tiny_xlsm(tmp_path / "donor.xlsm", bin_bytes=new_bin)

    rep = tp.upgrade_macro_from_donor(target, donor)

    assert rep.get("donor") == donor, "显式 donor 被默认模板覆盖：%r" % (rep,)
    assert rep.get("replaced_js_bytes") == len(new_bin), "未真正读取显式 donor：%r" % (rep,)
    with zipfile.ZipFile(target) as z:
        assert z.read(tp.BIN) == new_bin, "bin 必须换成显式 donor 的宏"


if __name__ == "__main__":
    import pytest as _pytest
    sys.exit(_pytest.main([os.path.abspath(__file__), "-q"]))
