# -*- coding: utf-8 -*-
"""坑记录：**`sitecustomize.py` 放在本目录不会生效**（2026-07-20 多角色审查实测）。

想用"一处根治"的办法修掉「中文 Windows 控制台（cp936）下守卫打印 ✓ 崩
UnicodeEncodeError」时，最自然的想法就是放一个 ``sitecustomize.py`` ——
Python 启动时会 ``import sitecustomize``。

**实测不成立**（2026-07-20）：``py -3 tools/_verify_x.py`` 时的加载顺序是

1. 解释器初始化 → ``import site`` → 尝试 ``import sitecustomize``
   ⇒ **此刻 ``sys.path[0]`` 还没被设成脚本所在目录**（那是后面
   ``pymain_run_python()`` 才做的）⇒ 本目录下的 ``sitecustomize.py`` **找不到**；
2. 之后才把 ``tools/`` 放进 ``sys.path[0]``、开始执行脚本。

⇒ **本文件不产生任何效果**（留在仓里只为记录这个坑；删除它不会有任何行为变化）。
真正生效的做法：**在每个可执行工具里注入控制台编码兜底**
（只把"无法编码"降级为替换符，**不改编码本身** —— 改了编码中文反而变乱码）。

对应实现见各工具顶部的这段：

    try:
        import sys as _sys_c
        for _st_c in (_sys_c.stdout, _sys_c.stderr):
            getattr(_st_c, "reconfigure", lambda **_k: None)(errors="replace")
    except Exception:
        pass
"""
