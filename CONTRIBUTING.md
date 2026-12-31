# 贡献说明

本仓库为**专有 / 内部使用**项目（见 [LICENSE](LICENSE)）——贡献者须为获得授权的内部成员。

---

## 零、先把环境搭起来（从零 clone 到能跑测试）

> **完整四段命令在 [`README.md` §5.0](README.md)**（venv 创建 → pip 安装 → 起后端 → 起前端）。
> 本节**只做指引、不重复抄写**：多一份抄件就多一处会漂移的说明，而这正是本仓库
> 反复治理的毛病（见 `tools/_verify_doc_meta.py` 存在的理由）。

| 前置 | 要求 | 说明 |
|---|---|---|
| Python | 3.13+（本机实测 3.14.6），一律 `py -3` | 后端 venv 需 `--system-site-packages`，以继承系统 Python 的 `win32com` / `openpyxl` |
| Node.js | `^20.19.0 \|\| >=22.12.0` | 前端产物**不入库**，出包前必须本机构建；便携 Node 位置见 ``records/archive-2026-12-03-doc-restructure/维护者指南.md``（内部记录，未随公开仓发布） §六 |
| WPS | **仅**真机 E2E / UAT 需要 | 下方默认门禁是纯 CPU，不需要 WPS |
| `data/` | 基准夹具目录，**不入库** | 全新 clone 缺失时会有套件判红 —— 环境缺失，不是代码缺陷 |

---

## 一、提交前的门禁（按顺序跑完再提交）

> pre-commit 钩子已在 commit 时拦截 ruff（F,I）；但**手动清单仍是权威** —— 钩子只是提前
> 拦截，跑全量门禁的责任不变。

```bash
py -3 -m ruff check --select F,I         # 硬门禁：F(pyflakes) + I(导入排序) 必须 0

# 2026-12-28（A-37 · WP-06）起 tests/ tools/ 已纳入 pyproject 的 ruff include，
# 上一条命令即覆盖两块；2026-10-15 立的 tests/tools「F401 专项」步随之退役。
# 存量 208 条（I001 165 / F841 21 / F811 16 / F507 3 / F404 2 / F541 1）已清零；
# fixture 再导入与副作用导入仍以行内 noqa 显式声明（如 `# noqa: F811`）。
# `tools/bin/` 是外部工具落点（不入库），由 pyproject `extend-exclude` 显式排除。

web/backend/.venv/Scripts/python.exe -m mypy   # 静态类型（core/wps/utils/ui + web/backend 全量 0 issues；Tk 按 ADR-7 排除）

py -3 tests/run_all_tests.py             # 默认 **147**（纯 CPU、无须 WPS、约 1.5 分钟）

cd web/frontend && npx tsc --noEmit && npm run lint && npm run build
#                                        ^ 改了前端必须跑；lint = ESLint9 + react-hooks 规则

py -3 tools/_verify_doc_meta.py --selftest  # 文档里的套件数/门禁数/后端契约数须与实际一致

# 后端契约测试（2026-10-03 起入 CI 阻断；改 web/backend 必跑，现行 1052 项）
web/backend/.venv/Scripts/python.exe -m pytest web/backend/tests -q
```

**改动涉及下列情况时，还须补跑真机门禁**（本机装了 WPS 就能跑，别以"沙箱跑不了"为由跳过）：

```bash
py -3 tests/run_all_tests.py --with-e2e --with-pack    # 179 套件（含真机 COM、外壳真机、PYZ 校验、模板体检）
py -3 tests/run_all_tests.py --with-e2e --with-pack --with-web   # 179 套件（再加 Web 后端契约 pytest）
```

## 二、必跑的三条红线

1. **改 `src/**` 或 `web/**` 任一源码后，交付前必须重建 exe（+安装器）**：
   前端改动是 `npm run build` **和**重新构建 exe 两步；`src/monitor_tool/**` 与
   `web/backend/**` 同样会被打进 exe，改了不重建 = 用户手里的程序是旧的。
   「前端有、exe 没有」的落差 2026-09-30 实测踩过；「core 修了、exe 没有」的落差
   2026-10-03 审查抓获（macro_ok 修复晚于 exe 构建 2.5 小时，dist 交付物不含修复）。
2. **构建 exe 必须用 venv 解释器**：
   ```
   PYTHONPATH= web/backend/.venv/Scripts/python.exe -m PyInstaller --clean --noconfirm "packaging/监测报表平台_WebView.spec"
   ```
   用系统 `py -3` 会**静默产出废 exe**（无 WebView2 窗口，而校验脚本仍报全绿）——本坑已发生两次。
3. **不要并发驱动 WPS**：真机 E2E 期间不要再跑其他 COM 联调；**不要用 `taskkill /F` 杀 exe**
   （会留挂起 WPS 与孤儿工作簿）。
   ⚠ **2026-10-20 补充的三条真机纪律**（都是实战踩出来的，详见
   `维护者指南`（内部记录，未随公开仓发布） §4.2/§4.3/§4.4）：
   - 🔴 **同名文件不能同时打开（会致 WPS 报错）** ⇒ **单个真机用例后必须先完全关闭
     WPS 进程**，再进行下一步测试（用户明确要求，跨会话必须记住）；
   - 🔴 **COM 调用会永久阻塞**（WPS 忙 / 有模态弹窗时）⇒ 真机代码里的每段 COM 都要走
     **子线程超时护栏**（`tests/_wps_quiesce.py::_guarded`），超时即放弃**并如实留痕**；
   - 🔴 **夹具对必须"链接兼容"**（日报表外链指向本次汇总表副本）⇒ 否则内容级判据
     （PDF 封面随轮次前进）**假红**（是夹具的错，不是产品的错）。
4. **新增纯静态守卫必须同时进 CI**（2026-10-15 立）：**不在 CI 的守卫等于没有守卫**。
   前提形态 —— 2026-10-14 验收发现两处漂移（端点数 38→41、`_verify_feature_coverage`
   的 FR-10 锚点指向已拆包的 api.py），两处的守卫**都写了、但只在本机手跑**，于是漂移
   静默存活多日。判据：守卫若无需 exe / WPS / dist / 后端服务 / 浏览器即可运行，
   **必须** ① 加进 `.gitea/workflows/ci.yml` 的阻断步 **且** ② 加进
   `tools/_verify_ci_static_guard_coverage.py` 的 `CI_STATIC_GUARDS` 清单 ——
   两处缺一，该守卫自身会判红（双向一致）。依赖环境的守卫（`_uat_*` / `_smoke_*` /
   `_verify_random_com` 等）维持手跑口径，但须登记 `_TOOLS_DECLARED`。
5. **只处理本仓（作用域纪律，2026-07-20 事故立）**：进程/文件枚举**必须限定在本仓路径内**。
   ⛔ 禁止系统级进程枚举后读 `CommandLine`（如 `Get-CimInstance Win32_Process` 全量 +
   选 `CommandLine`）—— 那会把**同机其它项目的进程命令行与路径**一并读进上下文，
   既越界、又造成不可控的上下文污染。
   ✅ 要看本仓的进程：`py -3 tools/dev.py procs`（过滤写在查询里，输出只含本仓）；
   ✅ 要看 WPS 是否被占用：`py -3 tools/_verify_wps_idle.py`（只比**映像名**，连命令行都不读）；
   ✅ 查本仓文件：仓库相对路径或 `git ls-files`；确需读仓库外的**已知**依赖
   （CI 夹具镜像、便携 node），**只读那一处**，不做目录级漫游。
   报告结论时**不要**转述其它项目的存在、路径或参数。
   工具侧的回归防线：`tools/_verify_no_shell_exec.py` 的**作用域维度**
   （无作用域的进程枚举 ⇒ 判红）。

## 三、分支与提交信息

- **分支**：单主干 `master`，直接提交；不开长期分支。需要长期并行时另议。
- **提交信息**：采用 `<类型>(<范围>): <主题>` + 正文分条列点，例如
  ```
  fix(gate): 修 D7c 假红 —— 逐轮前置不满足时应跳过而非判红
  feat(packaging): 安装器随 zip 交付（四件套白名单）
  docs(manual): 补两种安装方式与数据落盘位置差异
  refactor(test): 结构守卫迁移为行为守卫（ADR-6 批次1）
  ```
  类型常用：`feat` / `fix` / `docs` / `refactor` / `test` / `ci` / `chore`。
- **一次一事**：每个提交只做一件事，便于回滚与定位。

## 四、审查清单（提交前自查）

- [ ] 门禁全绿（按第一节）
- [ ] **改动的依据与结论有证据**（实测输出、文件:行、git hash），不靠回忆
- [ ] 新增断言/守卫**带判别力自检**（注入缺陷必须判红）——否则可能是恒真断言
- [ ] **"没找到 / 计数为 0 / 不存在"类结论先自证匹配器**（V-1，2026-10-18 立）：
  任何判据的产出是"无"时，必须先跑正例对照——① 手写必然命中的样本必须命中
  ② 形近不该命中的必须不命中 ③ 再对真数据下结论。
  实例：`(?<![A-Z\$])` 本意防 `AB12` 误配 `B12`，却**同时排除了 `$` 前缀** ⇒
  `$P2`/`$P$2` 这类绝对引用（本仓模板最常见写法）一律漏检，结论"不引用上次列"是工具的盲区。
  这与"注释掉 CI 步骤后 `if name not in ci_text` 仍绿"是同一族：**判据在跑，但那个"无"不成立**。
- [ ] **判据失效与结果不符分开报**（V-2）：解析不出 / 模块不存在 / 找不到赋值 ⇒ 报"判据失效"
  （非零但应区别于"不等价"），**不得**当作通过，也不得混报成"结果不一致"。
- [ ] **交付物"新鲜度"不能只看符号存在**（2026-10-18 立）：`verify_exe_pyz §2d` 是单方向
  增量检查（源里有、包里没有）⇒ **常量翻转 / 只改函数体 / 删除符号一律判绿**。
  此类改动必须用 §2e 值级校验（从 PYZ 取 code object 比对常量）或行为判据证明。
- [ ] 涉及文档：同步所有相关处（版本号、套件数、命令、路径），**历史轮次记录保持原样**
- [ ] 未新增"读源码文本做字面断言"的守卫（ADR-6：新增守卫一律行为守卫）
- [ ] 提交信息符合第三节格式

## 五、缺陷与需求

用 `.gitea/ISSUE_TEMPLATE/` 下的模板提交（缺陷报告 / 功能需求 / 任务）。
提交 PR 时请填 `.gitea/PULL_REQUEST_TEMPLATE.md`，并附上**门禁实测输出**作为证据。

## 六、代码注释与文档字符串规范

> 立规依据：2026-10-18 工程规范化整理实测 —— 全仓 270 个 `.py` 的**模块 docstring 覆盖率
> 100%**，函数/类 docstring 覆盖 62.3%（src 88.3%）。已覆盖的部分几乎全部为中文。
> 本节把这些既有惯例写成**可判定的标准**，供新增代码对齐，不再靠"看邻近代码"。

### 6.1 语言与风格

- **一律中文**。API 名、模块名、文件路径、标准术语保留原文（如 `Value2` / `xl/JDEData.bin`）。
- 写**为什么**，不复述**做什么**。反例：`"""把 x 加 1"""`；正例：`"""宏侧列号是 1-based，此处转 0-based 供 openpyxl 使用。"""`。
- 一句话能说清就不写第二句；需要背景时用 `====` / `----` 分隔段落（见 `utils/version.py` 范式）。

### 6.2 模块 docstring（强制，现状 100%）

每个 `.py` 顶部必须有，至少包含**职责**一句。涉及以下任一情形时须补足背景段：

- 该模块绕开了某个已知坑（写清坑的编号与代价，例：`random_inject.py` 的 RAND 只读扫描）；
- 模块处于依赖方向的关键位置（例：`utils/` 为最底层、零依赖）；
- 存在对外契约（例：`wps_automation.py` 的 re-export 保持历史导入名不变）。

### 6.3 函数 / 类 docstring（分级，非一刀切）

| 级别 | 适用对象 | 要求 |
|---|---|---|
| **强制** | 公开 API；≥ 10 行的函数；含隐藏约束、顺序依赖或副作用；被跨模块调用 | 必须写，且须点明**副作用 / 前置条件 / 为何不能换顺序** |
| **建议** | 5–10 行、含分支或异常处理 | 一句话说明用途与边界 |
| **免写** | dunder（`__str__` / `__repr__` / `__dir__`）、单行 getter/setter、纯转发包装、`wx` 式回调（`_cb`）、测试用例函数 | 不强制 —— 强制只会催生 `"""回调。"""` 这类无信息噪音 |

判据：**删掉这条 docstring，读者会不会少知道一件事？** 不会则不写。

### 6.4 行内注释（关键逻辑）

必须写的情形：

1. 常量/阈值的来源（模板约定、规范条文、实测标定）；
2. 绕过具体缺陷的原因（附陷阱名或日期，便于后人判断能否删）；
3. 顺序不可交换（COM 初始化早于 dispatch、MANUAL 模式下须先预平移等）；
4. 刻意的性能取舍（2D 数组写 vs 逐格写、缓存失效点）。

**禁止**：与代码逐字对应的翻译（`i += 1  # i 自增`）。

**新注释写自解释理由**（A-37 · WP-13）：不写裸 `§123` 轮次引用当理由——用一两句话说明**为什么这样做/不这样做**（约束、代价、判据），读者不看历史日志也应懂；轮次号/日期只作可选附注。

### 6.5 两条硬约束

1. **ADR-7 冻结层不得因注释增行**：`src/monitor_tool/app_window.py` +
   `app_helpers.py` 受 `tools/_verify_frozen_layer_budget.py` 守卫（行数只减不增）。
   给这两个文件补 docstring 会**新增行数 ⇒ 判红**；只能改写既有行或使用同一行内的
   行尾注释。
2. **注释与代码同批修改**：改了行为却留下旧注释，等价于埋了一个错误断言。
   审查清单"涉及文档：同步所有相关处"同样适用于代码注释。

### 6.6 自查命令（可复跑，非门禁）

```bash
# 统计模块 / 函数级 docstring 覆盖（按目录分组，含冻结层标记）
py -3 - <<'PY'
import ast, pathlib
for root in ("src", "tools", "web/backend", "tests"):
    f = fd = c = cd = 0
    for p in pathlib.Path(root).rglob("*.py"):
        if any(x in p.parts for x in (".venv", "build", "dist", "__pycache__")):
            continue
        try: t = ast.parse(p.read_text(encoding="utf-8"))
        except SyntaxError: continue
        f += 1; fd += bool(ast.get_docstring(t))
        for n in ast.walk(t):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                c += 1; cd += bool(ast.get_docstring(n))
    print(f"{root:14} 模块 {fd}/{f}  函数/类 {cd}/{c}")
PY
```

> 该统计**刻意不进门禁**：docstring 覆盖面不是正确性判据，把它做成硬门禁只会逼人写
> 无信息 docstring（"为了过门禁"），与本节的判据（6.3 末）直接冲突。需要时手跑。

---

## 七、「门禁全绿」实际不覆盖什么（对外表述务必带上）

`py -3 tests/run_all_tests.py` 报 ALL PASS 时，**下面几处并未被验证**——少写这一段，"全绿"就在传递
超出实际的置信度（2026-10-05 全面评审结论；本节 §196 由仓库首页搬入，首页只留摘要 + 指路）。

⚠ **两类要分清**（2026-10-06 审计修正）：本表原有 6 项，其中第 5、6 项的**前提已被推翻** ——
原文写「两端各一份实现」「Web 侧无规则」，而这两处早已收敛为单一源并各有守卫在守；
**低报覆盖同样是失真**（会让维护者以为无自动化而不去跑测试、甚至「重新修复」已收敛的代码）。
故划线标注「已收敛」并写明**残留**的不覆盖点。**仍未验证**的是第 1~4 项。

| # | 不覆盖 | 怎么单独验 |
|---|---|---|
| 1 | **Web 后端契约**（不在统一入口、也不在孤儿扫描根内；项数现取 `py -3 tools/dev.py contract`） | `py -3 tools/dev.py contract` ‖ `web/backend/.venv/Scripts/python -m pytest web/backend/tests -q` |
| 2 | **前端组件行为未全覆盖**（用例数与覆盖率**以 `npm test` 输出为准，此处不抄** ⇒ 抄了每轮都漂；覆盖率未设棘轮，仍非逐组件覆盖。浏览器级有三把且**都不在 CI**（要本机 Edge + 构建产物）：`_visual_regression.py` 只比像素 ‖ `_uat_keyboard.py` 真实按键走查 K1~K12（要人先起后端）‖ `_fe_flow_e2e.py` **跨页交互 E2E**（W3-1 · §204 起，自起后端跑三条旅程：生成全旅程 / 刷新后仍在 / 设置与后端逐字段对账；判据数**以运行输出为准，此处不抄**）） | `cd web/frontend && npx tsc --noEmit && npm run lint && npm test`（CI 阻断）‖ 本机：`web/backend/.venv/Scripts/python.exe tools/_fe_flow_e2e.py` |
| 3 | **打包产物 exe**（**push 门禁不构建产物** ⇒ 只有 `release-gate` 那一班会跑 `--with-pack`：夜间定时或手动触发，且 WPS 被人工占用时**只摘 `--with-e2e`、PACK 照跑**（ci.yml 的 `wps_probe` 两处 `args` 输出就是这条口径的落点）） | `tests/verify_exe_pyz.py` ‖ `py -3 tools/dev.py test --full`（含 PACK，需 `dist/*.exe`） |
| 4 | **函数级延迟 import 未清零**（ADR-3 原只判模块级；2026-10-06 起建函数级白名单门禁）。⚠ 处数**随代码增删变动 ⇒ 以守卫实时统计为准**（2026-10-19 那轮实测 113 = 已写理由 15 + 白名单 98 + 未登记 0；新增一处函数级 `import openpyxl` 当天就被它判红，补 `# ADR-3-lazy:` 理由后转绿 ⇒ 这正是它存在的意义）；白名单按 `habit / 后端可无WPS启动 / 重依赖 / 平台可选 / 真破环` 分类 | `py -3 -m pytest tests/test_dep_direction.py -k g3b -s`（**须带 `-s` 才可见统计**） |
| 5 | ~~桌面↔Web 配置校验口径一致性~~ **已收敛（2026-10-06 E 项）**：规则下沉 `core/config_validate` 单一源，两端均为消费者；残留不覆盖仅「Tk 兜底层不参与自动发现」 | `pytest web/backend/tests/test_config_validate_cross.py`（CI 阻断） |
| 6 | ~~每表随机参数 token 值域~~ **已收敛（2026-10-06 C 域）**：值域表 `RANDOM_PARAM_DOMAIN` 收进 `core/constants.py` 单一源，读路径 / 桌面面板 / Web `_clean_random_params` / 写路径四处共用；残留不覆盖仅「未登记 ptype 保守放行」 | `pytest web/backend/tests/test_random_param_domain.py`（CI 阻断） |

已纳入 CI 阻断的只有：主套件 · ruff F,I · 文档元数据守卫 · mypy · 后端契约 · 冻结层预算 · 前端 tsc+build+lint ‖
本地 `dev.py guards` 另跑一批静态守卫（注册表 `tools/_guards.toml`，逐项**现取**：`py -3 tools/dev.py guards`）。CI 专属的增量覆盖率/执行计数可先跑 `dev.py precheck --base <上一发版提交> --keep` 生成产物，再跑 `dev.py guards --base <上一发版提交>`；缺产物时仍显式 SKIP(2)，不会当通过。
退出码：`0` 通过 / `1` 有失败 / `2` 守卫拒绝（变异残留或孤儿套件未登记）。
文档里的套件数 / 契约数一致性由 `tools/_verify_doc_meta.py` 守卫（含判别力自检）。

---

## 八、改哪里 → 跑什么（对照表；§196 由仓库首页搬入）

| 改动位置 | 必跑 |
|---|---|
| `src/monitor_tool/**` | `py -3 tools/dev.py gate`；涉及写公式 / 随机注入再加 `--with-e2e`；**交付前重建 exe+安装器**（T6） |
| `web/frontend/**` | `py -3 tools/dev.py fe`，**并重建 exe**（前端产物打进 exe） |
| `web/backend/**` | `py -3 tools/dev.py gate`（含契约）；交付前重建 exe+安装器 |
| `packaging/**` | 重建 exe + `py -3 tools/dev.py test --full`（含 `verify_exe_pyz`） |
| 新增 / 删除套件 | `SUITES` 改完跑 `py -3 tools/dev.py guards`（孤儿闸门 + `_verify_doc_meta` 会顶出**要同步改的文档落点**） |
| 提交里出现像凭据的字面（变量名含 KEY / TOKEN / PASSWORD 且被赋了值） | `py -3 tools/_verify_secret_baseline.py`（红 ⇒ **先确认是不是真凭据**：是就立刻作废并轮换、再从源头删；确认误报才两条明路二选一 —— **改写 prose**（不必抄赋值形态）‖ `--write-baseline` 并把理由写进提交说明。⚠ 官方那个逐行豁免标记被本仓判据**显式禁掉**：它让引擎根本不返回命中，基线看不见 ⇒ 静默。§511 起两个高熵插件**已开启** ⇒ 无具名格式的不透明随机串**在**覆盖面内；清单类漂移由生成物桶（按整文件 sha256）吸收，桶内只放过高熵、具名关键词照样判红 |
| 前端配色（`web/frontend/src/index.css` 的 `--c-*` ‖ `tailwind.config.js` 的颜色别名 ‖ 组件里的 `text-*` / `bg-*` 类名） | `py -3 tools/_verify_contrast.py`（不达标 / 出处不成立 / 有令牌没归类 ⇒ 红；`--report` 只看逐条比值）；已进 `dev.py guards` 与 CI 静态段，**不必**为它单独手跑，改配色后按本行跑完再走 `dev.py fe` |
| 文档（`docs/**`、首页、索引） | 改完跑 `_verify_doc_index.py` + `_verify_doc_links.py` + `_verify_doc_meta.py`；**历史轮次记录保持原样**（要归档就 `git mv` + 篇首迁入声明，别回改正文 —— ADR-5） |
---

## 九、文档过期怎么办（归档条款 · §196 补，依据 ADR-5）

CONTRIBUTING 此前**没有任何归档条款**（全库 grep「归档 / archive / 时效」零命中）——而本仓的文档量
让"过期"成为常态，所以把口径写在这里，接手的人不必再猜。

1. **判"该不该归档"**：这份文档是**某一轮次的现场记录**（评审快照、带日期的报告、方案资料），
   还是**长期权威**（ADR、手册、索引、陷阱清单、本文件）？前者归 `docs/archive/`（或按类型归
   `reports/` `analysis/` `release/`），后者留在 `docs/` 根。依据：
   ``records/archive-2026-12-03-doc-restructure/ADR-5_目录分层与版本号单一源.md``（内部记录，未随公开仓发布） §「`docs/` 根只保留常青文档」。
2. **怎么归档**：`git mv`（保历史）‖ **正文原貌不回改**，只在篇首加一段**迁入声明**（日期 / 去处 /
   为什么 / 现行数字看哪）‖ 同步登记 ``records/archive-2026-12-03-doc-restructure/归档去向对照表.md``（内部记录，未随公开仓发布） 与文档索引。
3. **随迁的两件必做事**（§196 实测踩过）：
   * 文件从 `docs/` 根进 `docs/archive/` 会**多深一层** ⇒ 文内相对链接要补 `../`，否则变死链
     （判据：`_verify_doc_links`）。指向它的外部链接也要跟上；**历史文档（发布说明、开发日志分卷）
     里的行内提及按"历史保真"保留原样**，由对照表解释这张地图 —— 改它们等于回改交付件正文。
   * 索引的**份数段与分量数字**必须同批改（`docs/` 根、`archive/` 各自几份），否则
     `_verify_doc_index` 逐份对账判红。
4. **文档里的数字**：能现取的就写现取命令；必须写的数要落在
   `tools/_verify_doc_meta.py::FILES` 的覆盖面上。⚠ 只把文件加进 `FILES` 是**假覆盖**——
   该守卫的锚按**实际文案**写，两种情形会让覆盖面静默归零：① 表行第 2 列带 ISO 日期 ⇒
   整行被当历史条目**剥离不查**；② 数字包在粗体里（`**25** 个…`）而某条锚不容粗体。
   ⇒ 每加一个落点，对**每一条声称的形态**各注入一次错误数字，确认都判红。
