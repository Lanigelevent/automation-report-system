# -*- coding: utf-8 -*-
"""模板 JSA 宏片段与版本标记（**从 template_patch.py 拆出** · §98 行数债轮）。

为什么拆
--------
``core/template_patch.py`` 曾是 3400+ 行的「大杂烩」：上半段全是**注入用的 JSA
宏文本常量**，下半段才是**打补丁的步骤机**。两者是**两种完全不同的职责**
（"写什么" vs "怎么写进去"），混在一个文件里 ⇒ 任何人改宏文本都要在一堆步骤机
代码里翻 ⇒ 冲突面大、review 难。

⇒ 本模块只放**常量**（宏文本 + 版本标记），``template_patch.py`` 显式导入它们
（**同名继续可见** ⇒ 外部引用零改动）。

⚠ **搬移不改任何字节**：宏文本与标记逐字保持原样（宏注入是**字符串级**的，
动一个字符就可能改变注入结果 ⇒ 门禁与真机 E2E 才是真正的判据）。
"""

import re

# ===================== 常量 =====================
BIN = "xl/JDEData.bin"
CONTENT_TYPES = "[Content_Types].xml"
RELS = "xl/_rels/workbook.xml.rels"

# 【2026-09-05 审查①🟠】宏供应链信任白名单（可选硬门禁）。
# 置空 = 仅做结构完整性校验（默认，对所有合法 JSA 宏开放，不过度收紧）；
# 填入已知的「本工具 canonical 宏」SHA-256 哈希集合后，注入前会要求 donor 宏哈希命中，
# 否则拒绝（防不同项目 / 被篡改宏被逐字节注入目标）。哈希 = hashlib.sha256(bin).hexdigest()。
# 团队一旦固化 canonical 宏，把其哈希填此即可启用硬信任边界（零代码改动）。
TRUSTED_DONOR_MACRO_HASHES: tuple[str, ...] = ()

# M1 锚点：期数上限 365 -> 3650（与 GUI 配置上限对齐，支持长周期连续生成）
OLD_M1 = "    if (periods > 365) periods = 365;"
NEW_M1 = "    if (periods > 3650) periods = 3650; // 与 GUI 配置上限对齐（支持长周期连续生成）"

# --------------------------------------------------------------------------- #
# 【R16 · 2026-10-23】天气历史窗口：365 天 -> 3650 天
# --------------------------------------------------------------------------- #
#: 天气历史窗口补丁的版本标记（进 ``common.MACRO_PATCH_MARKERS``）。
#:
#: ⚠ 标记**自带行注释前缀** ``//``（与清单里登记的形态一致）⇒ 拼接进
#: JS 时**不要再加**一个 ``//``，否则会变成 ``// // [...]`` 而与清单不匹配。
WEATHER_HISTORY_VER = "// [WEATHER-HISTORY-V1]"

#: 旧常量行（**唯一**锚点；实测全文仅 1 处 ``MAX_DAYS_PAST: 365,``）。
#:
#: ⚠ 锚点必须**吃掉整行注释**：只匹配到 ``//`` 前半截会让旧注释尾巴
#: （「…此处设为1年上限」）残留在新行后面，且版本标记会变成 ``// // [...]``。
OLD_MAX_DAYS_PAST = (
    "        MAX_DAYS_PAST: 365,      // 支持查询的历史最大天数"
    "（Open-Meteo archive 端点支持任意深度历史，此处设为1年上限）"
)

#: 新常量行：窗口放宽到 **10 年**。
#:
#: 为什么必须放宽（2026-10-23 真机实证 · 根因）
#: --------------------------------------------
#: 宏判「日期无效或超范围」的闸门是 ``dateObj < minD``，而
#: ``minD = today - SYS.MAX_DAYS_PAST 天``。原值 **365 天** ⇒
#: **回填历史期**（本工具的主场景：把 2020~2021 年的监测数据补进模板）
#: 的日期必然超窗 ⇒ 宏写「日期无效或超范围」⇒ 天气栏 **N/A**、
#: ``_RunLog`` 记「API请求总数：0 次」。
#:
#: 真机对照证据（``logs/_probe_weather_root.py``，用户真实模板）：
#: · 日期格 = 模板自带的 ``2020-08-08`` ⇒ 天气全 N/A、API 0 次；
#: · 日期格 = 本轮推进出来的 ``2026-10-23`` ⇒ **真实天气**
#:   （小雨 13°C~22°C / 11.7 km/h）、API 1 次。
#: ⇒ 机制本身是好的，**唯一**拦路虎就是这个窗口。
#:
#: 为什么 3650 天安全
#: ------------------
#: · 各 provider 另有自己的支持范围并已在宏里按 ``daysDiff`` 过滤
#:   （彩云 0~15 / 和风 ±7 / 心知 −3~15）⇒ 放宽后它们对超窗日期**自动出局**，
#:   只有 **Open-Meteo archive** 端点能服务（它支持任意深度历史）；
#: · archive 端点对 2021-12-19 的南京**实测 HTTP 200 + 全字段**
#:   （12.4 / −1.1 ℃、风 13.9 km/h）⇒ 放宽后拿得到真数据，不是空转；
#: · 历史数据的缓存 ``expire`` 本就是「今天 + 365 天」⇒ 不受影响。
#:
#: 为什么不是「无界」
#: ----------------
#: 无界会让**明显非法**的日期（如 1900 年）也去发请求；3650 天既覆盖
#: 绝大多数回填项目（实测用户模板距今 4.9 年），又留有明确边界。
NEW_MAX_DAYS_PAST = (
    "        MAX_DAYS_PAST: 3650,     " + WEATHER_HISTORY_VER
    + " 支持查询的历史最大天数（回填历史期是本工具主场景，原 365 天窗口"
      "会把回填日期判成超范围⇒天气恒 N/A；Open-Meteo archive 端点支持"
      "任意深度历史，各付费源按 daysDiff 自动出局）"
)

# 重写后的 _mfPrefillFromPreviousDate（按 RAND 列公式自动判别累计/增量模型）
_NEW_PREFILL = '''function _mfPrefillFromPreviousDate(ws, insCol) {
    var prof = MF_DetectSheet(ws);
    var prevDateCol = -1;
    for (var i = 0; i < prof.blocks.length; i++) {
        var dcs = prof.blocks[i].dateCols;
        for (var j = 0; j < dcs.length; j++) {
            if (dcs[j].col < insCol && dcs[j].col > prevDateCol) prevDateCol = dcs[j].col;
        }
    }
    // 定位“随机列”：本表唯一含 RAND 的公式列（位移=F/G、轴力=G、测斜=H）。
    // 日期列本身存的是数值（无 RAND 公式），故跳过；取首个命中列即可。
    var randCol = -1;
    for (var c = 1; c <= prof.maxCol; c++) {
        var isDate = false;
        for (var bi = 0; bi < prof.blocks.length; bi++) {
            var bcs = prof.blocks[bi].dateCols;
            for (var bj = 0; bj < bcs.length; bj++) { if (bcs[bj].col === c) { isDate = true; break; } }
            if (isDate) break;
        }
        if (isDate) continue;
        var f = "";
        try { f = String(ws.Cells(2, c).Formula || ""); } catch (e) { f = ""; }
        if (f.indexOf("RAND") >= 0) { randCol = c; break; }
    }
    if (prevDateCol < 0 && randCol < 0) return;

    // 判别随机列是否“已含累计”：
    //   · 位移/轴力/水压力/地墙应力：公式输出即当期累计值（lz+noise 或 OFFSET(上一日期)+RAND）→ 直接写入日期列；
    //   · 仅墙身测斜(block)多峰参数块：公式只引用 $I$ 与本行深度/点号，不含上一期累计 → 属“增量”，需叠加到上一日期列。
    var isCumulative = true;
    if (randCol >= 0) {
        var rf = "";
        try { rf = String(ws.Cells(2, randCol).Formula || ""); } catch (e) { rf = ""; }
        if (rf.indexOf("$I$") >= 0) isCumulative = false; // 测斜多峰参数块：纯增量模型
    }

    for (var r = 2; r <= prof.maxRow; r++) {
        var prevV = (prevDateCol >= 0) ? ws.Cells(r, prevDateCol).Value2 : null;
        var randV = (randCol >= 0) ? ws.Cells(r, randCol).Value2 : null;
        var outV = null;
        if (isCumulative) {
            // 位移/轴力/水压力：随机列输出即当期累计值，直接写入日期列；异常时退化复制上一日期列
            if (!_mfIsEmpty(randV)) outV = randV;
            else if (!_mfIsEmpty(prevV)) outV = prevV;
        } else {
            // 测斜：日期列 = 上一日期列累计 + 本期增量(随机列)；无上一日期时以增量作为初始值
            if (!_mfIsEmpty(randV)) {
                var base = (!_mfIsEmpty(prevV) && typeof prevV === "number") ? prevV : 0;
                outV = base + randV;
            } else if (!_mfIsEmpty(prevV)) {
                outV = prevV;
            }
        }
        if (!_mfIsEmpty(outV)) {
            // 【MERGE-FILL-V1】目标格若是合并单元格的非左上格，WPS 对其赋值会被
            // 静默忽略 → 合并行的新列值丢失（2026-09-06 审查 P2-19）。写入前解析
            // 到合并区左上格；MergeCells 属性不可用时按普通单元格处理。
            var oc = ws.Cells(r, insCol);
            try { if (oc.MergeCells) { oc = oc.MergeArea.Cells(1, 1); } } catch (eM) { }
            oc.Value2 = outV;
        }
    }
}'''


# 批量追加补丁标记：用于 is_patched 与 GUI 自检识别“已启用批量追加优化”
# 【2026-10-21 · V3→V4】V4 = canonical 批量函数**内含块头行同步块**（[BLOCK-HDR-V1]）。
#
# 为什么必须升版本（而不是就地改常量）：`_step_03_batch` 的规则是
# 「批量函数里已有**当前版本标记** ⇒ 原样保留，不整体替换」（否则会抹掉别的补丁步
# 注入进该函数的内容）。⇒ 若只改常量不升标记，**已打过 V3 的模板会被这条规则挡住**，
# 永远拿不到块头同步 ⇒ 升级形同虚设。升标记 ⇒ 老模板被判「未打补丁」⇒ 重打即升级。
BATCH_FUNC_VER = "// [BATCH-FUNC-V4]"   # 批量函数版本标记（V4：canonical 内含块头行同步）
# 注意：V1→V2 的关键变化是 MF_AppendDateColumns 的护栏由“lastIns>=boundary 才降级”改为
# “appendCol>=boundary 才降级”，使批量路径对任意 N 生效（分析区随整表插入同步右移，由
# test_append_batch.py 仿真证明）。老模板若仍为 V1，is_patched 返回 False → 重打补丁修复。
BATCH_MARKER = "// [BATCH-APPEND-PATCH]"
# 【2026-10-11 · 真漏写修复】「结构与内力」族开关从未接线：
# getConfigDefaults() 里有 STRUCTURE:true，但 CFG.init 用对象字面量整体覆盖 this.BATCH
# 时只读了 4 个 BATCH_* 键 → STRUCTURE 恒为 undefined → runStep 的 `if (!enabled) return;`
# 把它当关闭 → 整步静默跳过（不写日志、不弹窗、不进失败列表），
# 墙身测斜 / 支撑轴力 / 水压力 / 地墙应力 四张表从未被送进引擎。
#
# 【P1-4 修复 2026-10-11】marker 由 `// [BATCH-STRUCTURE-V1]`（行注释）改为
# **块注释** `/* [BATCH-STRUCTURE-V1] */`。行注释 marker 必须在插入点保证换行边界，
# 而本函数的插入点是"任意位置"（锚点命中与否决定插在 WEATHER 行尾还是
# `this.BATCH = {` 之后）——实测两个语法破坏变体（node --check 均 SyntaxError）：
#   分支一：WEATHER 之后还有属性 ⇒ `..., "true"  // [BATCH-STRUCTURE-V1],` 逗号被吸进注释
#   分支二：fallback 处 `{` 后同行有内容 ⇒ 整行被 `//` 吞掉
# 二者**仍写 marker、仍把 report 置为 "patched"** ⇒ is_patched() 返回 True，
# 工具认定修补成功而整个 xlsm 宏 100% 不可用。
# 块注释与换行无关，两种插入形态都安全。旧模板若已带行注释 marker，
# is_patched 会判为"未打补丁"从而重打一次（幂等：下面每处 anchor 都要求原文形态）。
BATCH_STRUCTURE_VER = "/* [BATCH-STRUCTURE-V1] */"

# 双块表（F3，如立柱水平位移：块1表头行1、块2表头行47）块头行同步（2026-08-30 审查）：
# MF_DetectSheet 对双块表按方向标签划分 block，每个 block 的 dateCols 取自【其块头行】
# (lab.row)；而 MF_AppendDateColumn / MF_AppendDateColumns 只写 ws.Cells(1, col) ->
# 块2 的 headerRow 行永远拿不到新日期 -> _mfFindDateCol(块2) 恒 -1 -> 块2 数据写不进去。
# 块头行同步标记（单列/批量入口的 [BLOCK-HDR-V1] 块）与**回写**标记（预填收尾）。
# 【2026-10-21 · 真机取证】为什么还需要"回写"：
#   预填 `_mfPrefillFromPreviousDate` 把**上一列的整列值**（rows 2..maxRow）复制到新列
#   ⇒ 双块表的**块2 表头行**（如立柱水平位移的行 47）也在其中 ⇒ 它上面的"日期"
#   被复制成**上一个日期** ⇒ 把 [BLOCK-HDR-V1] 同步块刚写进去的新日期**覆盖掉**。
#   ⇒ 实测（logs/_probe_block_hdr.py）：同步块写完的值在预填之后消失。
#   ⇒ 而预填是**两条追加路径共同的最后一写** ⇒ 回写必须放在**预填内部**。
BLOCK_HDR_VER = "// [BLOCK-HDR-V1]"
BLOCK_HDR_RESTORE_VER = "// [BLOCK-HDR-RESTORE-V1]"

# 预填收尾的**块头行日期回写**（JSA 片段，单一真值源）。
# 值取**新列行1 的日期**（不需要知道日期本身）⇒ 复制到各块的块头行。
_BLOCK_HDR_RESTORE_JS = '''
    // [BLOCK-HDR-RESTORE-V1] 预填把上一列的整列值复制过来时，**块头行**也在其中
    // （块2 的表头行在旧形态里只是"普通行"）⇒ 它上面的日期被复制成**上一个日期**
    // ⇒ 把 [BLOCK-HDR-V1] 刚写进去的新日期覆盖掉 ⇒ 块2 永远认不出新日期
    // （_mfFindDateCol(块2) 恒 -1）。修法：预填收尾把**新列行1 的日期**回写到各块头行。
    try {
        var _bhr1 = ws.Cells(1, insCol).Value2;
        if (!_mfIsEmpty(_bhr1)) {
            for (var _bhk = 0; _bhk < prof.blocks.length; _bhk++) {
                var _bhr = prof.blocks[_bhk].headerRow;
                if (_bhr && _bhr !== 1) {
                    try {
                        var _bhc = ws.Cells(_bhr, insCol);
                        _bhc.Value2 = _bhr1;
                        try { _bhc.NumberFormat = "yyyy-mm-dd"; } catch (eBHF) {}
                    } catch (eBHC) {}
                }
            }
        }
    } catch (eBHR) {}
'''

# 【2026-10-21 · 块头行同步（批量入口）】**单一真值源**：canonical 批量函数
# （MF_APPEND_BATCH_FUNC）与 _step_12_block_hdr 的兼容注入**共用同一段文本**。
#
# 为什么必须是同一段（而不是各写一份）：
#   · canonical 里没有它 ⇒ 批量入口只写行1 ⇒ **双块表块2 的表头行拿不到新日期**
#     ⇒ `_mfFindDateCol(块2, 新日期)` 恒 -1 ⇒ 自动填充路径(MF_AutoFill)会**再插一列**
#     ⇒ 同一日期出现两列（真机实测，取证脚本 logs/_probe_block_hdr.py）。
#   · 两处各写一份 ⇒ `_step_03` 整体替换常量时会把 `_step_12` 注入的那份抹掉，
#     而 `_step_12` 的全文标记闸又判「已存在」不再补回 ⇒ 二次 patch 静默丢块头同步。
#
# 文本取自 `_step_12_block_hdr` 原本注入的 B 段（逐字不变 ⇒ 老模板与新模板产物同形）。
_BLOCK_HDR_BATCH_SNIPPET = (
    "\n        // [BLOCK-HDR-V1] 同上：批量追加也需同步各块块头行\n"
    "        try {\n"
    "            for (var _bhj = 0; _bhj < prof.blocks.length; _bhj++) {\n"
    "                var _bhRow2 = prof.blocks[_bhj].headerRow;\n"
    "                if (_bhRow2 && _bhRow2 !== 1) {\n"
    "                    var _bhCell2 = ws.Cells(_bhRow2, col);\n"
    "                    _bhCell2.Value2 = _mfDateToSerial(dt);\n"
    '                    try { _bhCell2.NumberFormat = "yyyy-mm-dd"; } catch (eBHnf2) {}\n'
    "                }\n"
    "            }\n"
    "        } catch (eBH2) {}"
)

# 【2026-10-21】单列入口的块头行同步块（同样提为**单一真值源**，与 B 段同构）：
# 供 _step_12_block_hdr 注入 + 守卫构造夹具共用 ⇒ 避免"两处各写一份"的老坑。
_BLOCK_HDR_SINGLE_SNIPPET = (
    '\n    ' + BLOCK_HDR_VER + ' 双块表块2 的日期取自其块头行，仅写行1 会让块2 永远'
    '拿不到新日期 -> _mfFindDateCol(块2) 恒 -1 -> 块2 数据写不进去。\n'
    '    try {\n'
    '        for (var _bhi = 0; _bhi < prof.blocks.length; _bhi++) {\n'
    '            var _bhRow = prof.blocks[_bhi].headerRow;\n'
    '            if (_bhRow && _bhRow !== 1) {\n'
    '                var _bhCell = ws.Cells(_bhRow, insCol);\n'
    '                _bhCell.Value2 = _mfDateToSerial(date);\n'
    '                try { _bhCell.NumberFormat = "yyyy-mm-dd"; } catch (eBHnf) {}\n'
    '            }\n'
    '        }\n'
    '    } catch (eBH) {}'
)

# 新增函数：一次会话插入 N 个连续日期列（性能优于逐列插入）。
# 关键不变量（已由 test_append_batch.py 仿真证明）：插入点 appendCol 恒 < analysisBoundary，
# Excel/WPS 在 appendCol 处插入 N 列时整张分析区（含其全部公式与绝对引用 $I$）同步右移 N 列，
# 新列永远落在分析区左侧，绝不会 #REF 或覆盖派生列。
MF_APPEND_BATCH_FUNC = f'''function MF_AppendDateColumns(ws, datesArr) {{
    {BATCH_FUNC_VER}  // 批量追加：一次会话插入 N 个连续日期列（性能优于逐列插入）
    // [ORDER-GUARD-V1] 仅追加晚于该表已有最大日期的日期：不晚于已有最大日期的清单日期
    // 一律跳过（与逐轮宏 MF_AppendNextDateColumn 的 ">globalMax" 语义一致），
    // 杜绝"清单含不晚于现有数据的日期时被批量插到历史区之后"造成的列序/时序错乱。
    if (!datesArr || datesArr.length === 0) return;
    var prof0 = MF_DetectSheet(ws);
    var _maxD = null;
    for (var _b = 0; _b < prof0.blocks.length; _b++) {{
        var _dcs = prof0.blocks[_b].dateCols;
        for (var _d = 0; _d < _dcs.length; _d++) {{
            var _ds = _dcs[_d].date;
            if (_maxD === null || _ds > _maxD) _maxD = _ds;
        }}
    }}
    var _kept = [];
    for (var _k = 0; _k < datesArr.length; _k++) {{
        var _nd = _mfNormDate(datesArr[_k]);
        if (_maxD !== null && _nd !== null && _nd <= _maxD) {{
            _mfRunLog("跳过不晚于已有最大日期(" + _maxD + ")的清单日期 " + _nd + "（" + ws.Name + "）");
            continue;
        }}
        _kept.push(datesArr[_k]);
    }}
    datesArr = _kept;
    if (!datesArr || datesArr.length === 0) return;
    var prof = MF_DetectSheet(ws);
    var n = datesArr.length;
    var lastIns = prof.appendCol + n - 1;
    // 安全护栏：插入起点必须仍在分析区左侧（分析区会随整表插入同步右移，新列恒在其左侧，
    // 故对任意 N 均安全）；起点被占用/合并才降级。否则退化为已验证的逐列路径（行为不变）。
    if (prof.appendCol >= prof.analysisBoundary
        || !_mfCellEmpty(ws, 1, prof.appendCol) || _mfIsMerged(ws, 1, prof.appendCol)) {{
        for (var k = 0; k < n; k++) {{
            var c = MF_AppendDateColumn(ws, datesArr[k], {{ placeholder: "" }});
            _mfPrefillFromPreviousDate(ws, c);
        }}
        return;
    }}
    // 单次插入 N 列：Excel/WPS 会将右侧（含分析区及其全部公式、绝对引用）同步右移 N 列
    var a1 = _mfColLetter(prof.appendCol) + ":" + _mfColLetter(lastIns);
    ws.Range(a1).EntireColumn.Insert();
    // 写 N 个表头日期
    for (var i = 0; i < n; i++) {{
        var dt = datesArr[i];
        var col = prof.appendCol + i;
        var hdr = ws.Cells(1, col);{_BLOCK_HDR_BATCH_SNIPPET}
        // [TZFIX-BATCH-V1] 表头必须写序列号（_mfDateToSerial）：写 raw jsDate 会被 WPS
        // 当 UTC 存成"前一天 16:00"的序列号，回读日期全部偏移一天（第十六轮根因回归）。
        hdr.Value2 = _mfDateToSerial(dt);
        try {{ hdr.NumberFormat = "yyyy-mm-dd"; }} catch (e) {{}}
    }}
    // 仅重检测一次（后续预填复用缓存画像，省去逐列重检）
    ws._mfProfile = null;
    var np = MF_DetectSheet(ws);
    // 逐列预填：引用随整表右移已自动 +N；测斜增量模型需按序（前驱列先于后继列填充）
    for (var j = 0; j < n; j++) {{
        _mfPrefillFromPreviousDate(ws, np.appendCol - n + j);
    }}
}}'''


# ===================== 老世代模板兼容注入（E10 根因修复） =====================
# 【E10 · P1 · 2026-10-14 根因】本补丁注入的 JSA 代码调用两个工具函数：
#   · ``_mfDateToSerial`` —— [TZFIX-BATCH-V1] 表头写序列号（MF_AppendDateColumns V3）、
#     [PREV-VALUE-V1] 上次时间归一（MF_FixRateFormula）、[BLOCK-HDR-V1] 块头行同步；
#   · ``colL`` —— MF_FixRateFormula 求列字母（Llast/Lprev）。
# **新世代** canonical 宏（data/templates/模板.xlsm，2026-09 后世代）自带这两个定义，
# 但**老世代**模板（测试模板目录下的 汇总表模板.xlsm，2026-08 代）从不定义它们，
# 而补丁也从未注入定义 ⇒ 补丁后的老世代副本：
#   · 逐轮宏 MF_AppendNextDateColumn → MF_AppendDateColumns 写表头时
#     「引用错误: _mfDateToSerial is not defined」→ WPS 宏编辑器模态弹窗 +
#     COM DISP_E_EXCEPTION（真机实证：Module1 第4815行 第8列，
#     at MF_AppendNextDateColumn (Project:4018:13)），逐轮模式（K≥2）完全不可用；
#   · MF_FixRateFormula 的 colL 引用错误被其自身 try/catch 吞掉 ⇒ 变化速率/
#     上次高程静默不修复（单趟宏不报错但速率公式失真）。
# 单趟宏之所以"正常"：K=1 走 MF_AppendDateColumn（老世代原文，不调用这两个函数），
# 且 MF_FixRateFormula 的两处 _mfDateToSerial 调用都在 `typeof h === "string"`
# 分支内（表头为数值序列号时不进入）——同一缺陷被路径概率掩盖了三轮回归。
#
# 修复策略（任务书口径：让补丁**兼容老世代**，而非要求用户换模板）：
# 按"函数不存在才注入"补定义，实现取自新世代 canonical 宏（语义逐字节等价），
# 新世代模板已带定义 → already，绝不重复注入；对存量"已打补丁但缺定义"的坏副本，
# 重打补丁即可自愈（is_patched 已同步登记函数存在性判据，见 common.MACRO_PATCH_MARKERS）。
_MF_DATE_TO_SERIAL_FUNC = '''function _mfDateToSerial(d) {
    // JS Date -> Excel/WPS 日期序列号（1900 日期系统）。写 raw jsDate 会被 WPS 当成 UTC
    // 存成"前一天 16:00"的序列号，回读日期全部偏移一天；改写序列号后回读精确为当天 00:00。
    var y, mo, da;
    if (d instanceof Date) { y = d.getFullYear(); mo = d.getMonth(); da = d.getDate(); }
    else {
        var s = _mfDateFromStr(_mfNormDate(d));
        if (s instanceof Date) { y = s.getFullYear(); mo = s.getMonth(); da = s.getDate(); }
        else return d;
    }
    return Math.round((Date.UTC(y, mo, da) - Date.UTC(1899, 11, 30)) / 86400000);
}'''

_MF_COLL_FUNC = '''function colL(n) {
    // 1 基列号 -> 列字母（与老世代 _mfColLetter 语义一致；新世代 canonical 宏同名实现）
    var s = "";
    while (n > 0) { var r = (n - 1) % 26; s = String.fromCharCode(65 + r) + s; n = Math.floor((n - 1) / 26); }
    return s;
}'''


# 显式日期清单（GEN_DATE_LIST）支持：允许按任意/非连续日期精确追加（CSV 导入回填历史数据）。
# 补丁后仍向后兼容——清单为空时 _mfReadGenParams 返回 _dates=null，MF_AddColumnsToSheets 照旧
# 走 _mfGenDates 连续生成路径（见 MF_AddColumnsToSheets 中 `useGen._dates ? ... : _mfGenDates`）。
DATE_LIST_MARKER = "// [DATE-LIST-V1]"

# 新增纯函数：把“分号/逗号/空白/换行分隔的日期清单字符串”解析为升序去重的 Date 数组。
# 支持 YYYY-MM-DD / YYYY/MM/DD / YYYY.MM.DD / YYYY年M月D日；非法片段被跳过；空清单返回 []。
# 不带 2 位月份/日期限制（与 _mfDateFromStr 的严格 \d{2} 不同），并自做零宽判定，避免误吞合法单数字段。
_MF_PARSE_DATE_LIST = f'''function _mfParseDateList(s) {{
    {DATE_LIST_MARKER}  // 解析显式日期清单（分号/逗号/空白/换行分隔；支持 YYYY-MM-DD / YYYY/MM/DD / YYYY.MM.DD / YYYY年M月D日）
    if (!s || !String(s).trim()) return [];
    var seps = String(s).split(/[;\\n\\r,，；\\t]+/);
    var out = [], seen = {{}};
    for (var i = 0; i < seps.length; i++) {{
        var t = String(seps[i]).trim();
        if (!t) continue;
        t = t.replace(/年/g, "-").replace(/月/g, "-").replace(/日/g, "").replace(/[/.]/g, "-");
        var m = /^(\\d{{4}})-(\\d{{1,2}})-(\\d{{1,2}})/.exec(t);
        if (!m) continue;
        var y = parseInt(m[1], 10), mo = parseInt(m[2], 10), d = parseInt(m[3], 10);
        if (mo < 1 || mo > 12 || d < 1 || d > 31) continue;
        var dt = new Date(y, mo - 1, d);
        if (isNaN(dt.getTime())) continue;
        var key = _mfNormDate(dt);
        if (seen[key]) continue;
        seen[key] = true;
        out.push(dt);
    }}
    out.sort(function(a, b) {{ return a.getTime() - b.getTime(); }});
    return out;
}}'''

# 重写 _mfReadGenParams：在原有 GEN_PERIODS / GEN_INTERVAL_DAYS / GEN_START_DATE 基础上，
# 额外读取 GEN_DATE_LIST，解析为 _dates（空清单→null，回退连续生成）。
_NEW_READ_GEN_PARAMS = '''function _mfReadGenParams() {
    var periods = 1, interval = 1, startDateStr = "", dateListStr = "";
    try {
        if (typeof STATE !== "undefined" && STATE && STATE.CFG) {
            periods = parseInt(STATE.CFG.GEN_PERIODS, 10);
            interval = parseInt(STATE.CFG.GEN_INTERVAL_DAYS, 10);
            startDateStr = (STATE.CFG.GEN_START_DATE || "").toString().trim();
            dateListStr = (STATE.CFG.GEN_DATE_LIST || "").toString();
        }
    } catch (e) {}
    if (!(periods >= 1)) periods = 1;
    if (periods > 3650) periods = 3650;
    if (!(interval >= 1)) interval = 1;
    if (interval > 3660) interval = 3660;
    // 显式日期清单：非空时优先按清单精确追加（任意/非连续日期、CSV 导入回填历史）
    var _dates = _mfParseDateList(dateListStr);
    return { periods: periods, interval: interval, startDateStr: startDateStr, _dates: _dates.length ? _dates : null };
}'''

# 【2026-10-21】日期清单形态的**函数内**特征（_step_04 的判据落点）：
#   `_mfReadGenParams` 一旦是日期清单形态，函数体内必然出现这次调用；
#   老世代形态（不读 GEN_DATE_LIST）必然不出现。
#   判据落在这里而不是「全文有没有 [DATE-LIST-V1]」——后者会误判
#   「标记在注入的解析函数里」的老世代模板（详见 _step_04_date_list 的注释）。
_READ_GEN_DATE_LIST_TOKEN = "_mfParseDateList(dateListStr)"


# ===================== 自动续列（MF_AppendNextDateColumn） =====================
# 设计意图（见第十二.N轮评审）：
#   之前“逐轮追加 + 生成 PDF”的方案需要 exe 临时改写配置表里的日期生成参数、循环结束后再还原，
#   既脆弱又依赖 exe 计算日期。用户明确：**日期不归 exe 管**——首期日期由人工配置模板决定，
#   后续每期日期由模板内已写好的公式/逻辑承接。因此新增一个幂等的“自动续列”宏入口：
#   基于各监测表【已有最大日期 + 配置间隔】追加下一期日期列，exe 只需反复调用它 K 次即可。
#   该入口绝不读取/改写任何日期生成参数（GEN_PERIODS/GEN_START_DATE/GEN_DATE_LIST 一律不用），
#   彻底消除“配置改写 + 还原”的 hack。向后兼容：仅为新增函数，不影响既有函数。
# 版本随函数语义变更递增：V1 仅追加列；V2 增加「返回本轮实际追加日期」（供 exe 命名 PDF）。
# is_patched 以当前版本标记判定，故老模板（V1）会被识别为未打补丁并自动重打。
APPEND_NEXT_VER = "// [APPEND-NEXT-V2]"

MF_APPEND_NEXT_FUNC = '''function MF_AppendNextDateColumn() {
    // [APPEND-NEXT-V2]  // 从 GEN_DATE_LIST 按序取"大于全局最大日期的最小者"追加；清单为空则回退 max+interval
    var wb = Application.ActiveWorkbook;
    var STATE = null;
    try { STATE = initGlobals(); if (STATE && STATE.CFG) STATE.CFG.init(wb); } catch (e) {}
    var interval = 1;
    var dateList = null;
    try {
        if (STATE && STATE.CFG) {
            var iv = parseInt(STATE.CFG.GEN_INTERVAL_DAYS, 10);
            // 【2026-10-18 D1】补上限夹：此处原来只判 iv>=1，实测 99999 会让相邻两期
            // 被算到同一天（两轮塌成同日、只出 1 份 PDF 却报 ok）。
            if (iv >= 1) interval = (iv > 3660) ? 3660 : iv;
            dateList = _mfParseDateList(STATE.CFG.GEN_DATE_LIST || "");
        }
    } catch (e) {}
    var MS = getExcelConsts().MS_PER_DAY;
    var lastAppended = null;
    var sheets = wb.Worksheets;

    // 第一遍：求全局最大已有日期（各监测表日期应一致）
    var globalMax = null;
    for (var i = 1; i <= sheets.Count; i++) {
        var ws0; try { ws0 = sheets(i); } catch (e) { continue; }
        var nm0 = ws0.Name;
        if (!nm0) continue;
        if (/^_/.test(nm0)) continue;
        // 按内容指纹跳过非监测表（天气/配置/下划线辅助表），兼容改名
if (typeof MF_IsAuxSheet === "function" && MF_IsAuxSheet(ws0)) continue;
        if (typeof MF_IsSheetEnabled === "function" && !MF_IsSheetEnabled(nm0)) continue;
        var prof0; try { prof0 = MF_DetectSheet(ws0); } catch (e) { continue; }
        if (!prof0 || !prof0.dateCols) continue;
        for (var b = 0; b < prof0.blocks.length; b++) {
            var dcs = prof0.blocks[b].dateCols;
            for (var d = 0; d < dcs.length; d++) { var ds = dcs[d].date; if (globalMax === null || ds > globalMax) globalMax = ds; }
        }
    }
    if (globalMax === null) return null;

    // 确定本轮目标日期
    var nextDate;
    if (dateList && dateList.length) {
        var cand = null;
        for (var k = 0; k < dateList.length; k++) {
            var ds2 = _mfNormDate(dateList[k]);
            if (ds2 > globalMax && (cand === null || ds2 < cand)) cand = ds2;
        }
        if (cand === null) return null; // 清单已耗尽（无可追加日期）
        nextDate = _mfDateFromStr(cand);
    } else {
        var base = _mfDateFromStr(globalMax);
        if (!(base instanceof Date) || isNaN(base.getTime())) return null;
        nextDate = new Date(base.getTime() + interval * MS);
    }
    var nextStr = _mfNormDate(nextDate);

    // 第二遍：向各真实监测表追加该日期（幂等）
    for (var j = 1; j <= sheets.Count; j++) {
        var ws; try { ws = sheets(j); } catch (e) { continue; }
        var nm = ws.Name;
        if (!nm) continue;
        if (/^_/.test(nm)) continue;
        // 按内容指纹跳过非监测表（天气/配置/下划线辅助表），兼容改名
        if (MF_IsAuxSheet(ws)) continue;
        if (typeof MF_IsSheetEnabled === "function" && !MF_IsSheetEnabled(nm)) continue;
        var prof; try { prof = MF_DetectSheet(ws); } catch (e) { continue; }
        if (!prof || !prof.dateCols || prof.dateCols.length === 0) continue;
        if (_mfDateExists(ws, nextStr)) continue;
        if (typeof MF_AppendDateColumns === "function") { MF_AppendDateColumns(ws, [nextDate]); }
        else { var c = MF_AppendDateColumn(ws, nextDate, { placeholder: "" }); _mfPrefillFromPreviousDate(ws, c); }
        lastAppended = nextStr;
    }

    // 有实际追加时，自动把"变化速率/本次变量"修正为按实际间隔天数计算（根因修复）
    if (lastAppended) {
        try { if (typeof MF_FixRateFormula === "function") MF_FixRateFormula(); } catch (e) {}
    }
    return lastAppended;
}'''

# 间隔感知速率补丁：让"变化速率/本次变量"按实际间隔天数计算（根因修复，与 MF_AppendNextDateColumn 配套）。
# 已验证：对任意间隔天数，MW=MX/(NJ-NI) 给出正确 per-day 速率；NJ/NI 动态引用末两日期列表头。
FIX_RATE_VER = "// [FIX-RATE-V2]"
PREV_VALUE_VER = "// [PREV-VALUE-V1]"
# 完成报告静默门控：finalizeExecution 的「完成」提示是裸 MsgBox（未走 _mfNotify），
# 不受 MF_IsSilent 门控；自动化运行时仍弹「完成」阻塞流程（与已静默化的 _mfNotify
# 模式不一致）。改法与 _mfNotify 一致：静默时改写 _RunLog 而非弹窗。
SILENT_COMPLETE_VER = "// [SILENT-COMPLETE-V1]"
# 静默门控补全（2026-08-30 审查）：[SILENT-COMPLETE-V1] 只覆盖了 finalizeExecution 的
# 「完成」分支，同一函数内的「列缺失」「日志列缺失」「中断」分支，以及配置验证失败/通过、
# 运行错误等处仍是裸 MsgBox。SILENT_MODE=true（自动化 / 无头 WPS）时这些弹窗无人点击
# -> 宏永久挂起（与 [SILENT-COMPLETE-V1] 同源缺陷：裸 MsgBox 不受静默门控）。
SILENT_GATE_VER = "// [SILENT-GATE-V1]"
# 批量追加路径补修（2026-08-30 审查）：一键批量入口
# RunAllMacros -> Add*Column -> MF_AddColumnsToSheets 从不调用 MF_FixRateFormula，
# 且不按内容过滤辅助表（缺 MF_IsAuxSheet）——前者导致多期后变化速率系统性错误，
# 后者与 [RECOG-V1]「改名鲁棒」目标冲突（配置表/天气表改名后会被当监测表插入日期列）。
FIXRATE_BATCH_VER = "// [FIXRATE-BATCH-V1]"
# ⚠ ``BLOCK_HDR_VER`` 的定义已**上移**到批量函数常量附近（它要被 canonical 的
#   块头同步片段引用）⇒ 本节不再重复定义，避免"两处各写一份标记"的漂移。
# 双块表（F3，如立柱水平位移：块1表头行1、块2表头行47）块头行同步（2026-08-30 审查）：
# MF_DetectSheet 对双块表按方向标签划分 block，每个 block 的 dateCols 取自【其块头行】
# (lab.row)；而 MF_AppendDateColumn / MF_AppendDateColumns 只写 ws.Cells(1, col) ->
# 块2 的 headerRow 行永远拿不到新日期 -> _mfFindDateCol(块2) 恒 -1 -> 块2 数据写不进去。
# 【E08b · 2026-10-14】滚动函数两段化标记：_mfShiftCurrentToPrevious 旧实现逐行
# 实时读「本次」列写「上次」列，而「本次」列公式可能依赖「上次」列（支撑轴力的
# 本次日期 =Y$2/=X2+1）⇒ 写行 2 后公式链即变，后面的行把「已滚动的本次」再滚
# 一次 → 上次=本次 → 变化速率分母 归零 → #DIV/0!（单趟真机实测 汇总表+23、
# 日报表外链+56；逐轮路径不经此函数故归零——两路径行为分裂即漏修证据）。
# 新旧世代宏同病（新世代 canonical 实测同一形态），修复对两代生效。
SHIFT_SNAP_VER = "// [SHIFT-SNAP-V1]"
# 滚动步骤量化版本（2026-10-18）：把「逐格写上次列」改成**连续段数组写**。
SHIFT_BATCH_VER = "// [SHIFT-BATCH-V1]"
# 预填量化为数组写（2026-10-18 A2）：把逐行写新日期列改成连续段数组写。
PREFILL_BATCH_VER = "// [PREFILL-BATCH-V1]"
# 【2026-10-18】A1 滚动量化的**总开关，默认关闭**。
# 实测收益确凿（真实参数 274.25s → 144.0s，−47%），但**正确性判据尚不成立**：
# 等价闸依赖「确定性配置」，而 block 表（支撑轴力/水压力/地墙应力）的 RAND 区间是
# 公式字面量、不吃 I2/I3 ⇒ 同配置连跑两遍本就有 ~7k 处差异（判据失效，非不等价）。
# 【已启用 2026-10-18】判据：tests/verify_shift_invariant.py --a1
# 平移不变量（运行后「上次」列 == 运行前「本次」列的缓存值，源空不写）
# 实测 916 个比对单元 0 差异；真实参数 274.25s → 144.0s。
A1_SHIFT_BATCH_ENABLED = True
# 速率修正整块化（2026-10-21 P7-3 方向②）：把 MF_FixRateFormula 里的**逐格写**
# 改成**整块写**（NJ 公式 / NI 纯值 / NA 相对公式三处）。
# 真机实测（标准模板 · `tools/_probe_macro_perf.py --std` 内层计时）：
#   fixrate_nj_ni 1487ms（×9）+ fixrate_na 583ms（×7）= **2070ms**，
#   占宏内可计时总量（4819ms）的 **43%** ⇒ 这两处是宏里**最后**的大头
#   （平移/预填早已在 2026-10-18 的 A1/A2 整块化）。
# 🔴 **安全门**：区间含合并格时整块写会**清空合并区非锚点格**（真机实测：
#   Range("L1:L3").Formula="=A1" ⇒ 合并区非锚点 L2 变成空）⇒ 必须先判
#   `Range.MergeCells`（真机实测语义与 Excel 一致：无合并=false / 全合并=true /
#   混合=null）⇒ 只有明确 false 才整块写，否则退回逐格。
FIXRATE_VEC_VER = "// [FIXRATE-VEC-V1]"
#: 整块写的**运行时开关**（真机等价闸用它造"同一个宏、只差开关"的对照轨）。
#:
#: ⚠ 为什么要有它：两轨必须是**同一个宏**（只差开关）⇒ 否则两轨之间的差异里
#:   会混进"补丁版本差异"，结论就不纯了。
#: ⚠ 保守语义：**返回 false 时一律走逐格**（绝不因为开关而写错数据）。
_MF_VEC_ENABLED_FN = '''function _mfVecEnabled() {
    // [FIXRATE-VEC-GATE] 整块写开关（默认开）。
    // 关闭它 ⇒ 宏退回**改前逐字相同的逐格写**（真机等价闸的"对照轨"用它）。
    try { return true; } catch (e) { return false; }
}
'''
#: 安全门（"能不能整块写"）：**保守**——含合并格 / 读不到 / 非 MANUAL 计算模式 ⇒ 一律逐格。
_MF_RANGE_HAS_MERGE = '''function _mfRangeHasMerge(ws, r1, c1, r2, c2) {
    // [FIXRATE-VEC-GATE] 判定"能不能整块写"。返回 true = **不许**整块写（走逐格）。
    //
    // 依据一（开关）：整块写开关关 ⇒ 一律逐格。
    //
    // 依据二（合并格）：区间含合并格时整块写会把**合并区非锚点格清空**
    //   （真机实测 tools/_probe_bulk_write.py：Range("L1:L3").Formula="=A1" ⇒ L2 变空）。
    //   MergeCells 语义实测与 Excel 一致：无合并=false / 全合并=true / 混合=null。
    //
    // 依据三（计算模式 · 🔴 2026-10-21 批次 12 的真机证据）：
    //   全量批次里 3 个套件失败，根因是 **WPS 崩溃**
    //   （com_error(-2147023170,'远程过程调用失败。') ⇒ 随后 RPC 服务器不可用），
    //   崩溃发生在一次**耗时 27.5s 的宏运行之后** —— 而 27.5s 正是
    //   「整块写 + **AUTO** 计算」的**正常**耗时（受控 A/B：整块写 AUTO 26.5s /
    //   MANUAL 8.2s；逐格写 AUTO 106s / MANUAL 15.3s）。单独复现**未能复现**（间歇性）
    //   ⇒ 无法归因到具体一行 ⇒ **保守处理**：**AUTO 计算模式下不走整块写**
    //   （走改前逐字相同的逐格路径）⇒ AUTO 路径零回归风险；
    //   提速保留在 **MANUAL** 模式（T1 宏期 MANUAL，单趟默认路径）—— 也是提速的实测口径。
    try {
        if (!_mfVecEnabled()) return true;
        if (Application.Calculation !== -4135) { _mfVecStat().auto++; return true; }
        var m = ws.Range(ws.Cells(r1, c1), ws.Cells(r2, c2)).MergeCells;
        if (m === false) return false;   // 明确无合并 ⇒ 放行整块写
        return true;                     // true / null(mixed) / 读不到 ⇒ 保守走逐格
    } catch (e) { return true; }
}
'''

# 整块写**计数留痕**（可观测性）：证明"整块路径真被走到"，而不是静默退回逐格。
# ⇒ 计数写进 _RunLog（工作簿内的运行日志表），真机套件据此断言
#    "整块写 ≥1 次 且 回退 = 0" ⇒ 否则"等价"只是因为压根没走新路径。
_MF_VEC_STAT = '''function _mfVecStat() {
    // [FIXRATE-VEC-GATE] 整块写计数（nj/na = 整块写成功次数；fb = 异常回退次数；
    // auto = 因**计算模式不是 MANUAL** 而保守走逐格的次数）
    if (!_mfVecStat.cache) _mfVecStat.cache = { nj: 0, na: 0, fb: 0, auto: 0 };
    return _mfVecStat.cache;
}
'''
# ① NJ（本次时间公式，每行同值）+ NI（上次时间纯值，每行同值）
_FIXRATE_NJ_NI_RE = re.compile(
    r"( *)for \(var r = r1; r <= r2; r\+\+\) \{\n"
    r" *ws\.Cells\(r, njCol\)\.Formula = fNJ;\n"
    r" *ws\.Cells\(r, niCol\)\.Value2 = pv;\n"
    r" *\}")
# ② NA（上次高程，公式**每行不同**：=" + Lprev + r3）
_FIXRATE_NA_RE = re.compile(
    r"( *)for \(var r3 = r1; r3 <= r2; r3\+\+\) \{\n"
    r" *ws\.Cells\(r3, naCol\)\.Formula = \"=\" \+ Lprev \+ r3;\n"
    r" *\}")
# 格式检测批量化（2026-08-31 重新实施）：MF_DetectSheet 逐格 Cells(r,c).Value2
# 扫描行1（maxCol 次）与 A 列（maxRow 次），且 MF_AppendDateColumns 插入后
# ws._mfProfile=null 再全检一次 -> 每表每轮 2 次全检 x 10 表，静态估算约 49 万次
# 属性访问/轮。改为一次性 Range.Value2 取数组（各 1 次调用），保留逐格回退。
# **索引基准已由真机实测确认：JSA 内为 0-based**（判定它的那次性探针已随轮次清理，
# 结论连同下方的逐格回退分支一并保留）
# （行1 第 c 列 = v[0][c-1]；A 列第 r 行 = c[r-1][0]）。第三轮因误用 1-based 而失败。
DETECT_BATCH_VER = "// [DETECT-BATCH-V1]"
# 开关表缓存（2026-08-30 性能）：MF_IsSheetEnabled 内的 `typeof CFG !== "undefined"` 恒为
# false（CFG 是 initGlobals() 的局部变量），缓存分支从不生效 -> 每次调用都要
# MF_FindConfigSheet(逐表扫 A 列) + readSheetSwitches(整表重建)。每轮被调用约 30 次
# （3 处调用点 × 10 张表），静态估算约 6.8 万次属性访问/轮。改为模块级 memo，
# 并在两个宏入口清空（保证跨 Run 不读到陈旧开关，零正确性风险）。
SWITCH_CACHE_VER = "// [SWITCH-CACHE-V1]"
# 改名鲁棒：配置表/天气表/辅助表按内容指纹识别（兼容工作表改名）。
# exe 侧已按内容定位配置表/天气表；宏侧原先按写死名 _WeatherConfig / 天气查询 / 日报表
# 取表，一旦用户改名即 KeyError / 整段跳过 → 不追加数据。此处统一改为内容探测。
RECOG_VER = "// [RECOG-V1]"
MF_RECOG_FUNC = '''// [RECOG-V1] 配置表/天气表/辅助表 内容指纹识别（兼容工作表改名）
function MF_IsAuxSheet(ws) {
    // [RECOG-V1] 该 sheet 是否为"非监测数据表"（配置表 / 天气表 / 下划线前缀辅助表）
    try {
        if (!ws) return false;
        var nm = ws.Name;
        if (nm && /^_/.test(nm)) return true;
        // 配置表指纹：col A 命中签名键 **>=2**（与 Python 侧 _config_hits >= 2 同口径）
        // 【P3 整改 2026-10-11】原为「命中 1 个即 return true」，与 Python 侧
        // template_recog._config_hits(ws) >= 2 不一致 —— 同一张表在 GUI 显示为数据表、
        // 在宏里却被跳过，是一处新的口径分裂。实测真实模板：配置表命中 5 个键、
        // 10 张监测表的命中数均为 0，故统一为 >=2 对真模板零影响（且更安全）。
        // 签名键补齐 Python 侧 _CONFIG_SIG 缺的那几个（COL_DATE / ENABLE_CAIYUN /
        // 校验边界配置 / API启用开关），两侧从此共用同一份清单。
        var uc = ws.UsedRange.Rows.Count; if (uc > 200) uc = 200;
        var hits = 0;
        for (var r = 1; r <= uc; r++) {
            var v = ws.Cells(r, 1).Value2;
            if (v === null || v === undefined) continue;
            var s = v.toString();
            if (s === "SILENT_MODE" || s === "GEN_PERIODS" || s === "GEN_DATE_LIST" ||
                s.indexOf("工作表自动新增数据开关") >= 0 || s.indexOf("COL_CITY") >= 0 ||
                s.indexOf("COL_DATE") >= 0 || s.indexOf("ENABLE_CAIYUN") >= 0 ||
                s.indexOf("校验边界配置") >= 0 || s.indexOf("API启用开关") >= 0 ||
                s === "ENABLE_MONITOR_FILL" || s === "BATCH_DISPLACEMENT_V" ||
                s === "BATCH_DISPLACEMENT_H" || s === "BATCH_WATER_LEVEL" ||
                s === "BATCH_WEATHER") hits++;
        }
        if (hits >= 2) return true;
        // 天气表指纹：行1表头含天气类关键词 >=2
        var cc = ws.UsedRange.Columns.Count; if (cc > 60) cc = 60;
        var wh = 0;
        for (var c = 1; c <= cc; c++) {
            var h = ws.Cells(1, c).Value2;
            if (h === null || h === undefined) continue;
            var hs = h.toString();
            if (hs.indexOf("天气") >= 0 || hs.indexOf("气温") >= 0 || hs.indexOf("城市") >= 0 ||
                hs.indexOf("降水量") >= 0 || hs.indexOf("风速") >= 0 || hs.indexOf("日照") >= 0) wh++;
        }
        if (wh >= 2) return true;
    } catch (e) {}
    return false;
}

function MF_FindConfigSheet(wb) {
    // [RECOG-V1] 内容指纹定位配置表（兼容改名）；收集多候选并确定性选优，歧义时告警
    var best = null, bestScore = -1;
    var cands = [];
    try {
        if (!wb) return null;
        var shts = wb.Worksheets;
        for (var i = 1; i <= shts.Count; i++) {
            try {
                var ws = shts(i);
                var uc = ws.UsedRange.Rows.Count; if (uc > 200) uc = 200;
                var score = 0;
                for (var r = 1; r <= uc; r++) {
                    var v = ws.Cells(r, 1).Value2;
                    if (v === null || v === undefined) continue;
                    var s = v.toString();
                    if (s === "SILENT_MODE" || s === "GEN_PERIODS" || s === "GEN_DATE_LIST" ||
                        s.indexOf("工作表自动新增数据开关") >= 0 || s === "ENABLE_MONITOR_FILL" ||
                        s === "BATCH_DISPLACEMENT_V" || s === "BATCH_DISPLACEMENT_H" ||
                        s === "BATCH_WATER_LEVEL" || s === "BATCH_WEATHER") score++;
                }
                // 只有命中 >=2 的表才算候选，且 best 必须在候选内产生。
                // 【致命坑 · 2026-08-30】原写法把 `if (sc > bestScore)` 放在候选判定之外，
                // 由于 bestScore 初值 -1，任意 score=0 的表都会以 sc=0 当选 -> 函数永不返回
                // null：无配置表时返回第 1 张工作表（fail-open，写错表），且歧义告警永不触发。
                if (score >= 2) {
                    cands.push(ws);
                    // 确定性优先级：已知名 _WeatherConfig 权重最高，其次分数高，其次表序
                    var prefer = (ws.Name === "_WeatherConfig") ? 1 : 0;
                    var sc = score * 10 + prefer;
                    if (sc > bestScore) { bestScore = sc; best = ws; }
                }
            } catch (e) {}
        }
    } catch (e) {}
    if (cands.length > 1) {
        var nms = [];
        for (var k = 0; k < cands.length; k++) nms.push(cands[k].Name);
        // 静默运行（自动化）由 exe 侧告警；交互运行才弹窗，且避免递归调用 MF_IsSilent
        if (!MF_RecogIsSilent(best)) {
            try { MsgBox("配置表指纹歧义：检测到多张结构相同的表 [" + nms.join(", ") +
                "]，已自动选用「" + (best ? best.Name : "?") + "」。\\n请检查是否误复制了配置表，避免数据写入错误位置。"); } catch (e) {}
        }
    }
    if (best) return best;
    try { return wb.Sheets("_WeatherConfig"); } catch (e) {}
    return null;
}
function MF_RecogIsSilent(ws) {
    // 不调用 MF_IsSilent（避免经 CFG.init 间接递归）；直接读 SILENT_MODE 单元格判定静默
    if (!ws) return false;
    try {
        var uc = ws.UsedRange.Rows.Count; if (uc > 200) uc = 200;
        for (var r = 1; r <= uc; r++) {
            var v = ws.Cells(r, 1).Value2;
            if (v !== null && v !== undefined && v.toString() === "SILENT_MODE") {
                var b = ws.Cells(r, 2).Value2;
                if (b === true) return true;
                if (b !== null && b !== undefined && b.toString().toLowerCase() === "true") return true;
                return false;
            }
        }
    } catch (e) {}
    return false;
}'''
MF_FIX_RATE_FUNC = '''function MF_FixRateFormula() {
    // [FIX-RATE-V2]  // 让"变化速率/本次变量"按实际间隔天数计算（根因修复）：
    //   已知 NB(本次高程)=OFFSET(MT,0,-1) 已动态指向最后日期列；本函数补全其余三项：
    //     · NA(上次高程/上次水位/上次累计) = 上一日期列同行数值（原常为字面值，多轮后失真）
    //     · NJ(本次时间) = 最后日期列的"行1日期表头"（公式，自动跟随最新列）
    //     · NI(上次时间) = 上一日期列"行1日期表头"的静态序列号——纯值非公式
    //       [PREV-VALUE-V1] 等价于"把追加前的本次时间复制并粘贴为值"
    //   于是 MW=MX/(NJ-NI) 与 MX=(NB-NA)*1000 对任意间隔天数都正确，无需手工维护。
    //   同时把"文本型日期表头"归一为数值序列号，保证 NJ-NI 为真实天数差。
    var wb = Application.ActiveWorkbook;
    if (!wb) return "无活动工作簿";
    var sheets = wb.Worksheets;
    var fixed = 0, naFixed = 0, norm = 0; var errs = new Array();
    var XL_UP = -4162;
    for (var i = 1; i <= sheets.Count; i++) {
        var ws; try { ws = sheets(i); } catch (e) { continue; }
        var nm = ws.Name;
        if (!nm) continue;
        if (/^_/.test(nm)) continue;
        // 按内容指纹跳过非监测表（天气/配置/下划线辅助表），兼容改名
        if (MF_IsAuxSheet(ws)) continue;
        if (typeof MF_IsSheetEnabled === "function" && !MF_IsSheetEnabled(nm)) continue;
        var prof; try { prof = MF_DetectSheet(ws); } catch (e) { continue; }
        if (!prof || !prof.dateCols || prof.dateCols.length < 2) {
            if (prof && prof.dateCols && prof.dateCols.length < 2) errs.push(nm + "(日期列不足2列,跳过)");
            continue;
        }
        try {
            var n = prof.dateCols.length;
            var lastDateCol = prof.dateCols[n - 1].col;   // 本次日期列
            var prevDateCol = prof.dateCols[n - 2].col;   // 上次日期列
            var Llast = colL(lastDateCol), Lprev = colL(prevDateCol);
            // 候选"表头行"：行1 + 各数据块头行（双块结构分析表头不在行1）
            var headerRows = [1];
            for (var bi = 0; bi < prof.blocks.length; bi++) {
                if (prof.blocks[bi].headerRow && prof.blocks[bi].headerRow !== 1) headerRows.push(prof.blocks[bi].headerRow);
            }
            var sheetFixed = false, sheetNa = false;
            for (var hri = 0; hri < headerRows.length; hri++) {
                var hr = headerRows[hri];
                var nbCol = -1, naCol = -1, niCol = -1, njCol = -1;
                var uc = ws.UsedRange.Columns.Count;
                // 【S4 批量化 2026-10-12】表头行整行**一次**读回，而不是逐格
                // ws.Cells(hr, hc).Value2。COM 跨进程调用按格计费，原来这里是
                // 每张表 uc 次往返（uc 常在 50~200），只为找 4 个固定表头。
                // 语义完全等价：Range.Value2 一次返回二维数组，逐格取到的值
                // 与数组元素一一对应（含空格的 null）。注意单格区域时 Excel
                // 返回标量而非数组，故做一次归一。
                var _hdrVals = ws.Range(ws.Cells(hr, 1), ws.Cells(hr, uc)).Value2;
                if (!(_hdrVals instanceof Array)) _hdrVals = [[_hdrVals]];
                for (var hc = 1; hc <= uc; hc++) {
                    var hv = _hdrVals[0][hc - 1];
                    if (hv === "本次高程" || hv === "本次水位" || hv === "本次累计") nbCol = hc;
                    else if (hv === "上次高程" || hv === "上次水位" || hv === "上次累计") naCol = hc;
                    else if (hv === "上次时间") niCol = hc;
                    else if (hv === "本次时间") njCol = hc;
                }
                if (njCol < 0 && niCol < 0 && naCol < 0) continue; // 该表头行无相关表头
                // 确定数据行范围
                var r1, r2;
                if (hr === 1) {
                    var pidCol = (prof.pointIdCol > 0) ? prof.pointIdCol : 1;
                    r2 = ws.Cells(ws.Rows.Count, pidCol).End(XL_UP).Row;
                    r1 = 2;
                } else {
                    var blk = null;
                    for (var bk = 0; bk < prof.blocks.length; bk++) { if (prof.blocks[bk].headerRow === hr) { blk = prof.blocks[bk]; break; } }
                    if (!blk) continue;
                    r1 = blk.firstRow; r2 = blk.lastRow;
                }
                if (!(r2 >= r1)) continue;
                // NJ/NI：引用末两日期列的"行1日期表头"（数值）→ NJ-NI=实际天数
                if (njCol > 0 && niCol > 0) {
                    var fNJ = "=" + Llast + "$1";
                    // [PREV-VALUE-V1] 上次时间=纯值非公式：追加后一律写上一日期列行1表头的
                    // 静态序列号（单趟K=1时即追加前的"本次时间"，等价于复制本次并粘贴为值）。
                    // 表头若为文本日期先归一为序列号，保证 NJ-NI 天数差可算。
                    var pv = ws.Cells(1, prevDateCol).Value2;
                    if (typeof pv === "string") {
                        var pd = _mfDateFromStr(pv);
                        if (pd instanceof Date && !isNaN(pd.getTime())) pv = _mfDateToSerial(pd);
                    }
                    // 【S4 批量化 2026-10-12】整列**一次**写入，替代每行两次
                    // ws.Cells(...)。等价性依据（两者都必须成立才可批量化）：
                    //   · fNJ = "=" + 列字母 + "$1" —— 行是**绝对**引用；
                    //   · 目标是**单列纵向**区域 —— 相对部分只有列，而单列区域内
                    //     列不变，Excel 的相对引用调整在此退化为恒等。
                    // 于是区域内每一格最终得到的公式字符串与逐格写完全相同。
                    // （若把 fNJ 改成含相对**行**引用，或目标跨列，就不能这样批量化。）
                    ws.Range(ws.Cells(r1, njCol), ws.Cells(r2, njCol)).Formula = fNJ;
                    ws.Range(ws.Cells(r1, niCol), ws.Cells(r2, niCol)).Value2 = pv;
                    sheetFixed = true;
                }
                // NA(上次高程)：动态指向上一日期列同行数值（修正字面值失真）
                // 【S4 批量化 2026-10-13】NA 公式**逐行不同**（行号随 r3 变），
                // 不能像 NJ/NI 那样整列赋同一个字符串；改为一次赋 N×1 二维数组，
                // 把 N 次 COM 往返降为 1 次。
                // 真机已验证（WPS 12.1.0.28488，探针 probe_na_batch）：逐字相同、
                // 逐行求值相同、且各行结果互不相同 ⇒ 与逐格写等价。
                //
                // ⚠⚠ 形状**必须是二维**（[[..],[..],…]），不能用一维数组：
                //     实测一维数组**不报错**，而是把第一个元素重复填满整列 ——
                //     形状写错会静默产出**全部行同值**的错误数据，且无任何提示。
                //     （这是 NA 批量化唯一的坑，故用 sheetNa 之外的注释与守卫双锁。）
                if (naCol > 0) {
                    var _naFormulas = [];
                    for (var r4 = r1; r4 <= r2; r4++) {
                        _naFormulas.push(["=" + Lprev + r4]);
                    }
                    ws.Range(ws.Cells(r1, naCol), ws.Cells(r2, naCol)).Formula = _naFormulas;
                    sheetNa = true;
                }
            }
            if (sheetFixed) fixed++;
            if (sheetNa) naFixed++;
            // 归一化：把"文本型日期表头"转为数值序列号（保证 NJ-NI 为真实天数差）
            for (var b = 0; b < prof.blocks.length; b++) {
                var dcs = prof.blocks[b].dateCols;
                for (var d = 0; d < dcs.length; d++) {
                    var col = dcs[d].col;
                    var h = ws.Cells(1, col).Value2;
                    if (typeof h === "string") {
                        var dt = _mfDateFromStr(h);
                        if (dt instanceof Date && !isNaN(dt.getTime())) { ws.Cells(1, col).Value2 = _mfDateToSerial(dt); norm++; }
                    }
                }
            }
        } catch (e) { errs.push(nm + "(公式:" + (e && e.message ? e.message : e) + ")"); }
    }
    var msg = "已修复变化速率（按实际间隔天数）：" + fixed + " 张表；上次高程动态化：" + naFixed + " 张表；归一化文本日期表头：" + norm + " 列。";
    if (errs.length) msg += " 提示：" + errs.join("；");
    try { _mfNotify("变化速率修复", msg); } catch (e) {}
    return msg;
}'''




# ===================== ROOT FIX：MF_DetectSheet 连续日期段过滤 =====================
# 根因：分析区行1 含派生日期公式（如 本次变量/本次时间 的 =NM2 / =NL2+1），求值后为日期序列号，
# 被 _mfIsDate 误判为日期列，抬高全局最大日期 -> 逐轮追加跳过清单中间日期（8-10/8-13）。
# 修复：MF_DetectSheet 的 dateCols/bDates 仅保留"从首个日期列起的连续日期段"，派生日期公式位于列间隙之后自然被排除。
MAIN_FILTER = '''    // 【ROOT FIX 2026-08-29】[DETECT-CONTINUOUS-V1] 只保留"从首个日期列起的连续日期段"，排除分析区孤立的
    // 派生日期单元格（如 本次变量/本次时间 行1 的 =NM2 / =NL2+1 公式，求值后为日期序列号，
    // 会被 _mfIsDate 误判为日期列，抬高全局最大日期 -> 逐轮追加跳过中间日期）。
    var _dcF = [];
    if (dateCols.length) {
        _dcF.push(dateCols[0]);
        for (var _k = 1; _k < dateCols.length; _k++) {
            if (dateCols[_k].col === dateCols[_k - 1].col + 1) _dcF.push(dateCols[_k]);
            else break;
        }
    }
    dateCols = _dcF;'''
BLOCK_FILTER = '''            // 同样只保留连续日期段（排除块头行分析区的派生日期）
            var _bdF = [];
            if (bDates.length) {
                _bdF.push(bDates[0]);
                for (var _bk = 1; _bk < bDates.length; _bk++) {
                    if (bDates[_bk].col === bDates[_bk - 1].col + 1) _bdF.push(bDates[_bk]);
                    else break;
                }
            }
            bDates = _bdF;'''

# ===================== 基础解码 / 编码 =====================
# JDEData.bin 结构（WPS 原生）：
#   <?xml?><document version="2.0"><name/><property/><activemodule/>
#     <codemodule name="Module1" id="1"><window .../><codetext>JS 代码</codetext></codemodule>
#     <functionsdata />
#   </document>
# 只有 <codetext> 内部是 JS，需要转义；其余是 XML 结构，必须按原生形态重建。
_CODETEXT_RE = re.compile(r"(<codetext>)(.*?)(</codetext>)", re.DOTALL)

# WPS 原生外壳头（与「缓冲区汇总表」实测一致；缺任何一项 WPS 都会整份解析失败，
# 表现为「文件不处于 JS 宏模式」→ app.Run 一律 0x800a03ec）。
_BIN_HEAD = ('<?xml version="1.0" encoding="UTF-8" ?>\n'
             '<document version="2.0">\n'
             '    <name>Project</name>\n'
             '    <property desc="" lock="false" password="" />\n'
             '    <activemodule>1</activemodule>\n')
_TOPFN_RE = re.compile(r"^function\s+([A-Za-z_$\u4e00-\u9fa5][\w$\u4e00-\u9fa5]*)\s*\(")
