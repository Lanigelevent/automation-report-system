# -*- coding: utf-8 -*-
"""真机入口：把 ``tools/_verify_template_health.py`` 接进批次（幻影 UsedRange 回归守卫）。

为什么要一层壳：套件执行器只认 ``tests/`` 下的脚本（``run_one`` 用
``os.path.join(_HERE, script)``），而体检工具按职责放 ``tools/``（属工具不是用例）。

守的是**只在换模板/换机器时才暴露**的性能陷阱：WPS 视角的 UsedRange 列数远超
文件真实内容列数 ⇒ 宏每张表全幅扫描 ⇒ 单表行 1 扫描从 1.3s 变 61.4s。
2026-11-10 实测：水压力 15511 列、立柱垂直位移 16384 列 ⇒ 单期多花 **7.4s**；
清掉后 55.3s → 47.9s。这类退化**不会报错**，只会变慢 ⇒ 必须由守卫盯住。

⚠ 需要 COM + 权威模板（``data/templates/模板.xlsm``）⇒ 只能在 ``--with-e2e`` 批次里跑。
判据与阈值全在 ``monitor_tool.core.template_health``（本壳**不复制**一份，ADR-6）。
"""
import sys

import _verify_template_health as _health   # PYTHONPATH 里已有 tools/（run_one 注入）


if __name__ == "__main__":
    sys.exit(_health.main())
