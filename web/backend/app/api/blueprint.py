"""API Blueprint 唯一实例（各域路由模块从这里取 ``bp`` 挂路由）。

拆分说明（2026-10-03 工程化轮）：原 api.py 1521 行 / 41 路由单文件按域拆为
system / templates / datasets / tasks / reports 五个模块；bp 单独成模块是为了
打破「域模块 ←→ 包 __init__」的循环导入（域模块 import bp，__init__ 再 import
域模块完成注册）。URL 规则与注册前后完全一致（同一 bp，Flask 按规则匹配）。
"""
from __future__ import annotations

from flask import Blueprint

bp = Blueprint("api", __name__, url_prefix="/api")
