"""领域常量（识别 / 领域 schema / COM / 宏路径）单源。

【2026-09-02 I4/ADR-2 收敛定位】本模块只承载**纯领域常量**：
  · UI token（FONT_*/COLOR_*/KIND_STYLE）唯一源是 monitor_tool/ui/theme.py——
    曾在本模块重复且已漂移（实测 FONT_SMALL 8 vs theme 9、COLOR_MUTED #6b7280
    vs theme #4b5563），故整体删除，杜绝再次双源漂移；
  · 路径-运行态已迁出：HERE 由消费方（app_window / utils.log）各自经
    utils/paths._resolve_base_dir() 解析本地基目录；SETTINGS_PATH 归
    core/settings.py 属地定义（仍是 utils.paths 单源解析）；
  · 可变状态（_disk_log_lock / _DISK_LOG_WARNED）归 utils/log.py 属地定义，
    不再混入常量模块（防"远距离作用"误读）；
  · 版本回退值 APP_VERSION_FALLBACK 归其消费方 ui/widgets.py。
依赖方向：core → utils（paths）单向合法；utils / ui 叶子层不再反向依赖本模块。
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

DEFAULT_TEMPLATE = None  # 不再硬编码绝对路径；找不到模板时由用户手动浏览（跨机器安全）

KNOWN_DATA_SHEETS = [
    "垂直位移", "水平位移", "地表垂直位移", "墙顶垂直位移", "墙顶水平位移",
    "立柱垂直位移", "立柱水平位移", "坑外水位",
    "墙身测斜", "支撑轴力", "水压力", "地墙应力",
    "天气查询",
]
# 2026-09-25 补「垂直位移 / 水平位移」两个通用名：随包业务模板用的就是这两名，
# 配置面板能识别它们，结构检查却报「未知表名」——两子系统口径矛盾（用户视角审查）。
# 本清单仅用于「已知表优先排序」与未知表提醒，不参与识别判定，加名安全。

_BLOCK_SHEET_PARAMS = [
    ("I2", "Δ上限(+)", 0.8, "float"), ("I3", "Δ下限(-)", -1.53, "float"),
    ("I4", "噪声占比", 0.15, "ratio01"), ("I5", "约束开关(1/0)", 1, "switch01"),
    ("I6", "峰值数量(1~3)", 1, "int"), ("I7", "峰值幅度", 0.8, "float"),
    ("I8", "峰1·深度(m)", 12, "float"), ("I9", "峰1·正负(±1)", 1, "sign"),
    ("I10", "峰1·半宽", 6, "float"),
    ("I11", "峰2·深度(m)", 20, "float"), ("I12", "峰2·正负(±1)", -1, "sign"),
    ("I13", "峰2·半宽", 4, "float"),
    ("I14", "峰3·深度(m)", 28, "float"), ("I15", "峰3·正负(±1)", 1, "sign"),
    ("I16", "峰3·半宽", 3, "float"),
    # 🔴【2026-10-17 双维度】I2/I3 是**本次变化量**的区间（H 列"本次新增量"
    # 直接取 `I3 + (I2-I3)*RAND()`）；累计维度需要独立限差：
    #   I17 = 累计变化量限差（本次累计 − 初始值），I18 = 累计修正步长。
    # 缺省时（老模板只有 I2:I16）识别仍成立，公式不含累计判断 -> 单维度行为不变。
    ("I17", "累计变化量限差", 50.0, "float"),
    ("I18", "累计修正步长", 1.0, "float")]

_LET_SHEET_PARAMS = [
    ("NoiseMin", "随机下限", -1.6, "float"), ("NoiseMax", "随机上限", 0.5, "float"),
    # 🔴【2026-10-17 双维度】限差必须分两个口径，二者不可互相替代：
    #   MaxDeviation    = **累计变化量**限差（本次 − 初始），约束结构累计变形/水位累计降深；
    #   MaxDeviationNow = **本次变化量**限差（本次 − 上次），约束单期突变（速率类异常）。
    # 模板公式里两者各自独立判断、取超限更严的一维施加修正（见 docs/ADR 与模板注释）。
    # 升级前的模板只有 MaxDeviation 一个参数，语义即"累计变化量"——历史值量级
    # （19.6/800/9.5）与之一致，故升级不会改变既有行为。
    ("MaxDeviation", "累计变化量限差", 19.6, "float"),
    ("MaxDeviationNow", "本次变化量限差", 5.0, "float"),
    ("CorrectionStep", "修正步长", 0.5, "float")]

_INLINE_SHEET_PARAMS = [
    # 【2026-10-17 口径明确】inline 类（支撑轴力 / 水压力 / 地墙应力）**只有本次
    # 变化量维度**：min/max 就是"本期在上一期基础上的扰动幅度"。业务上应力类
    # 只看单期增量，不设累计限差 —— 故标签直接写明"本次变化量"，避免用户
    # 误以为它也在约束累计。
    ("min", "本次变化量下限", -10, "float"), ("max", "本次变化量上限", 10, "float")]

# 显式标注（2026-10-18 修 myyp 门禁红）：三张参数表第三列是「缺省值」且
# float/int 混排（如 _BLOCK 的 0.8 与 1），泛型**不变性**使 mypy 把 dict 值类型
# join 成 ``dict[str, object]`` —— random_inject._KIND_PARAMS.get(...) 随即报
# 「object 不可迭代」（random_inject.py:724，2026-10-17 双维度轮引入、先于 T1 存在）。
# 用协变的 Sequence 收口：三张表（list）均可赋值，消费方全部只读（get/迭代/索引）。
_KIND_PARAMS: dict[str, Sequence[tuple[str, str, float, str]]] = {
    "let": _LET_SHEET_PARAMS,
    "block": _BLOCK_SHEET_PARAMS,
    "inline": _INLINE_SHEET_PARAMS,
}

# 【2026-10-06 C 域收敛 · 第 ①步】每表随机参数 token 的**值域单一源**。
#
# 为什么需要这张表（实测取证，非推断）：
#   `randomParams` 的值域规则此前散在**四处独立实现**，且 Web 侧只查有限性、无值域：
#     · core/random_inject._spec_values_sane（读/识别）→ 降级：ratio01/switch01/int
#     · core/random_inject._to_cell_value（写/落格）   → 归一：switch01 猜 0/1，其余原值
#     · app_window._collect_random_values（桌面入口）  → 拒绝：4 类齐全
#     · web/backend/app/api._clean_random_params        → 只查有限性，**无值域**
#   实测 `_to_cell_value("ratio01", 5.0)` 返回 5.0（桌面会拒绝）——即 Web 侧传
#   噪声占比 5.0 会被**原样写进模板**，宏按噪声占比 500% 计算，无任何报错。
#   桌面与 Web 对同一坏值表现不同，且失败是**静默脏数据**而非吵闹报错。
#
# 为什么只存"域"、不存判定动作：
#   四处调用点的**语义本就不同** —— 读路径是"疑似数据列 → 该表不注入"（降级），
#   写路径是"界面值 → 落格值"（归一），入口是"用户输入 → 拦或放"（拒绝）。
#   若把动作也塞进本表，读路径会被误做成"拒绝"，把正常模板误判为观测数据列。
#   故本表只声明**客观性质**（能取哪些值），动作留给 core/random_inject 的分层函数
#   由各调用点自行选择。
#
# 字段含义：
#   lo / hi    —— 闭区间上下界；None = 该侧无界
#   integer    —— 是否必须取整（True 时非整数输入非法）
#   discrete   —— 有限离散取值集；非 None 时只有集合内取值合法
# 显式标注为 dict[str, dict[str, Any]]：字面量里 lo/hi 为 None、integer 为 bool、
# discrete 为 tuple，mypy 会推成 dict[str, dict[str, object]]，导致消费方
# （random_inject._domain_of）拿到的值无法参与 float() 运算而报错。
RANDOM_PARAM_DOMAIN: dict[str, dict[str, Any]] = {
    "float":    {"lo": None, "hi": None, "integer": False, "discrete": None},
    "ratio01":  {"lo": 0.0,  "hi": 1.0,  "integer": False, "discrete": None},
    "switch01": {"lo": 0.0,  "hi": 1.0,  "integer": True,  "discrete": (0, 1)},
    "int":      {"lo": 1,    "hi": 3,    "integer": True,  "discrete": None},
    # sign 语义是"符号"而非"取值范围"：任意有限值都合法，由 param_normalize 归一到 ±1。
    # 故此处 lo/hi 皆 None —— 读路径对 sign 不设"降级"判据是正确的（配合归一语义）。
    "sign":     {"lo": None, "hi": None, "integer": False, "discrete": None},
}

_KIND_UNIT = {
    "let": "mm",                 # 竖向位移/水平位移/水位 噪声单位（具体 _mm 与否由公式探测）
    "block": "mm/m",             # 测斜
    "inline": "（叠加基准值）",    # 轴力/应力/压力
}

# （2026-09-06 残留清理：移除死常量 EXCLUDE_SHEETS——旧"按表名排除"时代的产物，
#  排除逻辑早已由 template_recog.detect_data_sheets 的内容指纹接管，全库零消费。）

# ---- 识别相关常量（单源；wps_automation 从此处 re-export，避免循环依赖）----
# 这些常量同时作为「内容/结构探测失败时的回退默认值」，保证向后兼容：
# 模板未改名时行为完全不变；改名后由 template_recog 按内容指纹重新定位。
CONFIG_SHEET = "_WeatherConfig"            # 配置表默认名（回退）
SWITCH_KEYWORD = "工作表自动新增数据开关"  # 开关区块标题文本（内容探测依据）
MACRO_DEFAULT = "一键合并执行"             # 默认执行宏名（回退）
XL_UP = -4162                             # Excel 常量 xlUp（COM 取末行用）

# 逐轮轮数上限（单源；桌面面板与 Web `_clean_run_params` 同口径钳制）。
# 依据：无上限且无取消入口时，误填大数（如 99999）会长时间无法收场——
# 桌面版 app_window 自 2026-09 起按此值钳制并提示，Web 端 2026-09-25 对齐。
ROUNDS_MAX = 365

BIN_MACRO = "xl/JDEData.bin"

# 可 dispatch 的 ProgID 候选表 —— **只允许表格（Spreadsheets）**。
#
# 🔴 这条是红线，别再往里加 Kwps/KWPP：三者 LocalServer32 都指向同一个 `wps.exe`，
# 靠开关区分组件（/et = 表格、/wps = 文字、/wpp = 演示）。一旦 dispatch 到文字版，
# 后续 `app.Workbooks` / `app.AskToUpdateLinks` 等**表格专有属性**会报
# `AttributeError: can not be set`，错误现场离根因很远、极难定位。
#
# 2026-09-17 修正：此前这里带着 `Kwps.Application` / `kwps.application` 两项，
# 与上面这条红线**直接矛盾** —— Web 侧有硬规则回归测试守着白名单，核心这份却漏了。
# 现已删除；守则同步进主套件（`tests/test_gui_logic.py` 的硬规则断言）。
# 「首轮 ProgID 全失败」的便携兜底不依赖 Kwps：见 start_app 按注册表 LocalServer32
# 取真实 exe 路径显式 `Popen([exe, '/prometheus', '/et', '/Automation'])` 再 attach。
PROG_IDS = ["Ket.Application", "ET.Application", "et.application"]

CONFIG_SCHEMA: list[dict[str, Any]] = [
    {
        # 执行开关页：仅承载「工作表自动新增数据开关」区块（由 _build_sheet_switch_area
        # 单独渲染）。总开关 ENABLE_MONITOR_FILL 与 4 个 BATCH 开关已移除。
        "tab": "执行开关",
        "sections": [],
    },
    {
        "tab": "API 与密钥",
        "sections": [
            {
                "header": "=== API启用开关 ===",
                "fields": [
                    ("ENABLE_CAIYUN", "启用彩云天气", "bool", "true", "关闭则跳过该 API"),
                    ("ENABLE_QWEATHER", "启用和风天气", "bool", "true", "关闭则跳过该 API"),
                    ("ENABLE_SENIVERSE", "启用心知天气", "bool", "true", "关闭则跳过该 API"),
                    ("ENABLE_OPENMETEO", "启用 Open-Meteo", "bool", "true",
                     "免费兜底，建议保持开启"),
                ],
            },
            {
                "header": "=== API密钥 ===",
                "fields": [
                    ("GAODE_KEY", "高德 Web 服务 Key", "str", "",
                     "用于批量地理编码（免费申请：lbs.amap.com）"),
                    ("CAIYUN_KEY", "彩云天气付费 Key", "str", "",
                     "支持未来15天及 AQI/预警"),
                    ("QWEATHER_KEY", "和风天气商业 Key", "str", "",
                     "支持历史/未来7天天气+预警"),
                    ("SENIVERSE_KEY", "心知天气付费 Key", "str", "",
                     "支持历史/未来天气及 AQI"),
                ],
            },
            {
                "header": "=== API配置 ===",
                "fields": [
                    ("QWEATHER_HOST", "和风天气商业授权域名", "str",
                     "pw3qqtnbqt.re.qweatherapi.com", "填写你的专用域名"),
                    ("API_PRIORITY", "API 调用优先级", "str",
                     "CAIYUN,QWEATHER,SENIVERSE,OPENMETEO",
                     "按顺序调用，半角逗号分隔"),
                ],
            },
        ],
    },
    {
        "tab": "列名映射",
        "sections": [
            {
                "header": "=== 基础列映射（必填） ===",
                "fields": [
                    ("COL_CITY", "城市", "str", "城市",
                     "天气数据按这个城市去查询；这里填你表格里「城市」那一列的标题"),
                    ("COL_DATE", "日期", "str", "日期",
                     "天气按日期对应到每一行监测记录；这里填「日期」列的标题"),
                    ("COL_TEMP", "气温", "str", "气温",
                     "记录每天的最低和最高气温；温度变化是分析监测变形的参考因素"),
                    ("COL_SUNSHINE", "日照时长", "str", "日照时长",
                     "记录当天日照时间的长短；日照和昼夜温差会影响结构变化"),
                ],
            },
            {
                "header": "=== 天气数据列（必填） ===",
                "fields": [
                    ("COL_WEATHER", "天气", "str", "天气",
                     "记录当天的天气状况（晴/雨/多云等），是判断施工环境的基础"),
                    ("COL_WIND", "风速", "str", "风速",
                     "记录当天风力大小；大风天气可能影响施工安全和现场监测"),
                    ("COL_GUST", "阵风", "str", "阵风",
                     "记录当天最大阵风；短时强风对高空作业影响很大"),
                    ("COL_PRECIP", "降水量", "str", "降水量",
                     "记录当天总降水量；雨水是影响基坑变形和边坡稳定的重要因素"),
                    ("COL_RAIN", "降雨量", "str", "降雨量",
                     "记录当天降雨量，用来判断雨水对工程的影响程度"),
                    ("COL_SNOW", "降雪量", "str", "降雪量",
                     "记录当天降雪量；积雪和融雪会改变结构承受的荷载"),
                    ("COL_SUNRISE", "日出", "str", "日出",
                     "记录当天日出时间，用于日照相关的分析"),
                    ("COL_SUNSET", "日落", "str", "日落",
                     "记录当天日落时间，与日出一起反映白昼长短"),
                    ("COL_UV", "紫外线指数", "str", "紫外线指数",
                     "记录当天紫外线强度，用于安排户外人员作业"),
                    ("COL_AQI", "空气质量 AQI", "str", "AQI",
                     "记录当天空气质量指数，反映周边环境污染情况"),
                    ("COL_PM25", "PM2.5", "str", "PM2.5",
                     "记录当天细颗粒物浓度，作为环境空气质量的指标"),
                    ("COL_HUMIDITY", "相对湿度", "str", "湿度",
                     "记录空气湿度；湿度与降雨、结构受潮都有关系"),
                    ("COL_PRESSURE", "气压", "str", "气压",
                     "记录大气压，作为整体气象分析的参考"),
                    ("COL_VISIBILITY", "能见度", "str", "能见度",
                     "记录当天能见度；能见度差会影响施工和交通安排"),
                    ("COL_WIND_DIR", "风向", "str", "风向",
                     "记录当天主导风向；结合风速可判断风雨从哪个方向来"),
                    ("COL_POP", "降水概率", "str", "降水概率",
                     "记录当天降水可能性，用于提前安排施工计划"),
                    ("COL_ALERT", "天气预警", "str", "预警",
                     "记录当天的灾害性天气预警（暴雨/大风等），便于做风险提示"),
                ],
            },
            {
                "header": "=== 元数据列（必填） ===",
                "fields": [
                    ("COL_SOURCE", "数据来源", "str", "数据来源",
                     "记录这一行天气数据是从哪个天气接口取的，方便日后追溯核对"),
                    ("COL_SOURCE_DETAIL", "来源详情", "str", "数据来源详情",
                     "记录每个数据具体来自哪个接口，便于逐项核对"),
                    ("COL_LOG", "运行日志", "str", "日志",
                     "记录天气查询过程中出现过的问题，便于排查原因"),
                ],
            },
        ],
    },
    {
        "tab": "校验边界",
        "sections": [
            {
                "header": "=== 校验边界配置（可选） ===",
                "fields": [
                    ("BOUND_T_MIN", "温度下限（℃）", "int", "-60",
                     "合理最低气温，超出视为无效"),
                    ("BOUND_T_MAX", "温度上限（℃）", "int", "55",
                     "合理最高气温，超出视为无效"),
                    ("BOUND_TEMP_DIFF_MAX", "日温差最大值（℃）", "int", "40",
                     "超过则标记为可疑数据"),
                    ("BOUND_WIND_MAX", "最大风速（km/h）", "int", "200",
                     "超过视为异常"),
                    ("BOUND_UV_MAX", "最大紫外线指数", "int", "20", "超过视为无效"),
                    ("BOUND_AQI_MAX", "AQI 上限", "int", "500", "国家标准上限"),
                ],
            },
        ],
    },
    {
        "tab": "性能配置",
        "sections": [
            {
                "header": "=== 性能配置 ===",
                "fields": [
                    ("DATE_FORMAT", "日期格式", "enum", "US",
                     "US(MM/DD/YYYY) 或 EU(DD/MM/YYYY)", ["US", "EU"]),
                    ("SLEEP_GEO", "地理编码间隔(ms)", "int", "350",
                     "每次地理编码请求等待，避免限流"),
                    ("SLEEP_ROW", "行处理间隔(ms)", "int", "60",
                     "每行处理后暂停，避免 WPS 卡死"),
                    ("HTTP_TIMEOUT", "HTTP 超时(ms)", "int", "10000",
                     "单次 API 请求超时，网络差可调大"),
                    ("MAX_RETRY", "最大重试次数", "int", "2", "建议≤3"),
                    ("CLEAR_MODE", "清空模式", "enum", "contents",
                     "contents: 仅清内容; full: 同时清格式",
                     ["contents", "full"]),
                ],
            },
        ],
    },
]

GEN_SETTINGS_FIELDS: list[tuple[str, str, str, str, str]] = [
    ("GEN_PERIODS", "连续生成期数", "int", "1",
     "一键添加时连续生成的观测期数；1=仅生成当期，>1 连续生成多期"),
    ("GEN_INTERVAL_DAYS", "每期间隔天数", "int", "1",
     "相邻两期之间的天数间隔；默认 1 天，可设 7(每周)/30(每月)"),
    ("GEN_START_DATE", "起始日期(可选)", "str", "",
     "留空=最后一期为今天、往前递推；填写 YYYY-MM-DD 则从该日起向后生成"),
    ("GEN_DATE_LIST", "日期清单(可选)", "str", "",
     ("留空=按上面期数/间隔连续生成；填写则按清单精确追加任意日期（分号/逗号/换行分隔，"
      "YYYY-MM-DD；可点右侧「导入清单」从 CSV/文本批量载入）。清单优先于上面的期数设置")),
    ("SILENT_MODE", "静默运行(无弹窗)", "bool", "false",
     "勾选后运行宏不弹完成提示并写入运行日志（适合批量/后台运行）；不勾选保留完成提示"),
    ("LIMIT_PLAN", "限差计划(表=限差,步长)", "str", "",
     "仅对无夹取链的 4 张表生效（墙身测斜 mm / 支撑轴力·水压力·地墙应力 Hz）："
     "每行「表名 = 累计限差, 修正步长」；留空 = 该表不夹取；配错拒绝运行"),
]

_DATE_RE = re.compile(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})日?")

APPEND_MARKER = "=== 由 exe 面板补全的配置项（面板新增，可删除）==="

# 【2026-09 搬走/删除】_DISK_LOG_WARNED、_disk_log_lock 是**运行时可变状态**不是常量
# （放 constants 会造成"远距离作用"）⇒ 已归 utils/log.py；APPEND_MARKER_SWITCH 是死常量
# （标题构造已由 common.switch_section_title 单源化）⇒ 已删。本模块自 09-02 起不再 import threading。

__all__ = [
    "APPEND_MARKER",
    "BIN_MACRO",
    "CONFIG_SCHEMA",
    "CONFIG_SHEET",
    "DEFAULT_TEMPLATE",
    "GEN_SETTINGS_FIELDS",
    "KNOWN_DATA_SHEETS",
    "MACRO_DEFAULT",
    "PROG_IDS",
    "RANDOM_PARAM_DOMAIN",
    "ROUNDS_MAX",
    "SWITCH_KEYWORD",
    "XL_UP",
    "_BLOCK_SHEET_PARAMS",
    "_DATE_RE",
    "_INLINE_SHEET_PARAMS",
    "_KIND_PARAMS",
    "_KIND_UNIT",
    "_LET_SHEET_PARAMS",
]
