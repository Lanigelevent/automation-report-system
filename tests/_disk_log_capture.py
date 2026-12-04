# -*- coding: utf-8 -*-
"""可断言的磁盘日志夹具（2026-10-16，批 3b「A 类留痕零覆盖」缺口的补齐件）。

为什么需要它
------------
提交 ``48dca35``（P1-2 批次 3b）把 ~98 处静默 ``except: pass`` 改成留痕，其中
**22 处判定为 A 类**（吞掉会让用户以为成功、其实已失败 ⇒ 必须让它可见），实现
统一走 ``monitor_tool.utils.log._disk_log`` 写运行日志文件。但既有守卫
``tests/test_silent_except_logging.py`` 用 pytest ``capsys`` 断言 ``print``，
而 ``capsys`` 只捕 stdout/stderr —— **磁盘通道无人检查**，于是这 22 处当时是
「代码看上去已处理、测试一条也没有」。

本模块提供那条缺失的断言能力：把 ``_disk_log`` 的落盘目标重定向到 ``tmp_path``，
并把写进去的内容读回来供 ``assert``。

重定向怎么做的（为什么这样就是「单一事实源」）
----------------------------------------------
不新增任何 hook、不 monkeypatch ``_disk_log`` 本身，只设**环境变量**
``WB_RUN_LOG``：

* ``log.run_log_path()`` 是运行日志绝对路径的**唯一事实源**，其解析口径是
  「``WB_RUN_LOG`` 非空且**不是目录** → 用它；否则回退 ``logs/`` 默认路径」。
  于是设 ``WB_RUN_LOG=<tmp_path>/某文件`` 即完整地把落盘目标搬走，
  **被守卫的生产代码一行都不用改、也不用知道本夹具存在**；
* 反过来也证明了一件事：夹具守的是「真实的落盘路径解析 + 脱敏 + 轮转 + 锁」，
  不是把写文件动作换成一个假的收集函数。若哪天 ``run_log_path()`` 改了口径
  （例如不再读 ``WB_RUN_LOG``），本夹具的自检用例会先红，而不是静默失效。

隔离与顺序无关
--------------
* 每个用例一条独立 ``tmp_path`` 文件：用例之间不共享、不串味，与执行顺序无关；
* 夹具用 ``try/finally`` 显式还原 ``WB_RUN_LOG``（``finally`` 在**用例失败、
  断言报错、异常冒泡**时同样执行），不留脏环境给同进程后续用例；
* 刻意**不**依赖 pytest 的 ``monkeypatch`` 还原环境变量 —— 夹具本体自己
  负责「设了就要还」，这样它单独被别的套件 import 复用时也是自洽的。

已知边界（如实记录，勿当 bug 修）
--------------------------------
* 读回的是**脱敏后**的文本（``_disk_log`` 落盘必经 ``sanitize_path``）：断言里
  若要引用绝对路径，只能引用**用户主目录之外**的路径，或主目录之后的片段；
* ``wps_window._WARN_THROTTLE`` 之类的**模块级限频表**不在本夹具职责内 ——
  限频状态是生产代码的运行时状态，用例须自行隔离（``monkeypatch.setattr`` 换成
  空 dict），否则「第二次不落盘」这类断言会被前一个用例残留的时间戳污染。
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path

import pytest

# 环境变量名取自 log.run_log_path() 的实现（utils/log.py），**不要**在此另立一份
# 字符串常量后各自演化 —— 单一事实源在生产侧，这里只是引用它。
ENV_VAR = "WB_RUN_LOG"


class DiskLogCapture:
    """一次用例内对「运行日志文件」的读取/清空句柄。

    只做三件事：读全文、查子串/计数、截断重置。刻意不提供写入接口 ——
    写入必须由被守卫的生产代码（``_disk_log``）经由 ``WB_RUN_LOG`` 完成，
    否则本夹具就成了「自己写自己断言」的恒真守卫。
    """

    __slots__ = ("_path",)

    def __init__(self, path: str) -> None:
        self._path = path

    @property
    def path(self) -> str:
        """被重定向到的日志文件绝对路径。"""
        return self._path

    def exists(self) -> bool:
        """文件是否已被创建（尚未落任何盘时为 False）。"""
        return os.path.isfile(self._path)

    def text(self) -> str:
        """读回全部已落盘内容；文件不存在时返回空串（不是报错）。"""
        if not os.path.exists(self._path):
            return ""
        with open(self._path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read()

    def lines(self) -> list[str]:
        """按行读回（去尾部空行）。用于需要逐条判定的场景。"""
        return [ln for ln in self.text().splitlines() if ln.strip()]

    def count(self, needle: str) -> int:
        """子串出现次数。限频类断言（「第二次不该再落一行」）靠它区分 0/1/2。"""
        return self.text().count(needle)

    def has(self, needle: str) -> bool:
        """子串是否出现（``assert cap.has("...")`` 与 ``in cap`` 等价）。"""
        return needle in self.text()

    def clear(self) -> None:
        """截断文件，使后续断言只看到 clear 之后新写入的内容。

        不删文件（删了会掩盖「本用例到底有没有落过盘」），只清空；
        没有文件时是空操作 —— 允许在触发留痕**之前**先 clear。
        """
        if os.path.exists(self._path):
            with Path(self._path).open("w", encoding="utf-8"):
                pass

    def __contains__(self, needle: str) -> bool:
        return self.has(needle)

    def __repr__(self) -> str:
        return "<DiskLogCapture %s>" % self._path


@contextmanager
def redirect_disk_log(path: str):
    """把 ``_disk_log`` 的落盘目标临时改到 ``path``，退出时**必定**还原环境。

    非 fixture 用法（手写上下文管理器时）走这里；``disk_log_capture`` 夹具
    是同一套逻辑的 pytest 包装。用法::

        with redirect_disk_log(str(tmp_path / "run.log")) as cap:
            ...
            assert "[设置]" in cap
    """
    old = os.environ.get(ENV_VAR)
    os.environ[ENV_VAR] = path
    try:
        yield DiskLogCapture(path)
    finally:
        if old is None:
            os.environ.pop(ENV_VAR, None)
        else:
            os.environ[ENV_VAR] = old


@pytest.fixture()
def disk_log_capture(tmp_path):
    """把运行日志重定向到本用例的 ``tmp_path``，产出 :class:`DiskLogCapture`。

    用法::

        def test_xxx(disk_log_capture):
            <驱动被守卫的失败分支>
            assert disk_log_capture.has("! [前缀] ...")   # 断言真的落盘了

    生命周期与隔离保证：

    * 目标文件位于本用例专属 ``tmp_path`` → 用例间零共享、与顺序无关；
    * 进入前先清掉可能由外部预设的 ``WB_RUN_LOG``，退出时按「原来有没有」
      精确还原（``finally``，用例失败也执行）；
    * 夹具启动即断言 ``run_log_path()`` 确实指向该文件 —— 若生产侧改了路径
      解析口径，本夹具当场报错，而不是让所有「留痕已落盘」断言集体假绿。
    """
    target = str(tmp_path / "disk_log_capture.log")
    with redirect_disk_log(target) as cap:
        from monitor_tool.utils.log import run_log_path

        assert run_log_path() == target, (
            "重定向未生效：run_log_path()=%r，期望 %r —— "
            "生产侧改了 WB_RUN_LOG 的解析口径，本夹具的所有断言都会假绿"
            % (run_log_path(), target))
        yield cap