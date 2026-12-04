"""模板域：项目/模板列表、配置读写、宏修补/备份/恢复/撤销、数据快照预览。"""
from __future__ import annotations

import contextlib
import os
from typing import Any

from flask import request

from monitor_tool.core import module_autofill

from .. import config, pathguard, tplconfig, tplops
from .blueprint import bp
from .common import _ctx, _err, _json_body, _mask_paths, _ok, _threshold_mm, _tpl_or_404


# --------------------------------------------------------------------------- #
# 项目 / 模板
# --------------------------------------------------------------------------- #
@bp.get("/projects")
def projects():
    store = _ctx()["store"]
    items = store.projects()
    counts: dict[str, int] = {}
    for d in store.datasets():
        counts[d["projectId"]] = counts.get(d["projectId"], 0) + 1
    for it in items:
        it["datasetCount"] = counts.get(it["id"], 0)
    return _ok({"items": items})


@bp.get("/templates")
def templates():
    items = config.find_templates(request.args.get("kind") or "any")
    # 缺失模板宏（JSA 被剥离）是高频事故，顺手带一个可判定的信号给前端
    return _ok({
        "items": items,
        "scannedDirs": [str(p) for p in config.TEMPLATE_DIRS],
        # 被剔除的文件**照实报出来**（锁文件 / 文件名自带 BROKEN 标记的历史坏样本）：
        # 从候选里剔掉是为了不让用户点到一个注定失败的文件，不是把信息藏起来。
        "excluded": config.scan_excluded(),
    })


@bp.get("/templates/<template_id>/modules")
def template_modules(template_id: str):
    """**模板模块体检**：汇总表/日报表缺哪些模块（天气表、天气 API 配置、缓存表…）。

    只读、**不需要 WPS**（纯 zip 读盘）⇒ 面板上可以随时点。
    ``dailyPath`` 可选：给了才连日报表一起查（外链序号、天气区公式）。
    """
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    path = tplconfig.template_path_of(tpl)
    daily = (request.args.get("dailyPath") or "").strip()
    if daily:
        ok, why = pathguard.check_within(
            daily, pathguard.input_roots(_ctx()["store"].settings()), label="日报表")
        if not ok:
            return _err(why, 400)
        if not os.path.isfile(daily):
            return _err(f"日报表文件不存在：{_mask_paths(daily)}", 404)
    try:
        rep = module_autofill.inspect_modules(path, daily or None)
    except Exception as exc:  # noqa: BLE001
        return _err(f"体检失败：{_mask_paths(str(exc))}", 500)
    return _ok(rep)


@bp.post("/templates/<template_id>/modules/autofill")
def template_autofill_modules(template_id: str):
    """**自动补全缺失模块**（幂等；只补结构、不补密钥）。

    补什么：汇总表的天气表 / 天气 API 配置块 / 地理缓存表 / 天气缓存表，
    以及日报表的天气区外链公式（指向**本汇总表**的外链序号，动态取）。

    ⚠ 破坏性有限但**确实改文件** ⇒ 补全前会先备份（复用受管备份池）。

    ⚠ **【§120 轮 · S6-1 · fail-closed】备份不成功 ⇒ 拒绝写入（不做任何修改）**。
      背景：`_backup_template_before_write` 的契约是「**任何失败返回 None 且静默**
      （备份失败不得阻断主写操作）」⇒ 它**自己吞掉异常**⇒ 调用方的 ``except`` 几乎
      永远走不到 ⇒ 端点这层若不**自己判 None**，就会出现「备份失败 → 照样写用户汇总表
      → 无退路」⇒ 与上面 docstring 的承诺**矛盾**。
      ⇒ 故此处显式判 ``bk``：**没有备份路径 = 不写**（宁可不做，也不要改出一份
      **无法回退**的表）。
    """
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    path = tplconfig.template_path_of(tpl)
    body, jerr = _json_body()
    if jerr:
        return jerr
    daily = (str(body.get("dailyPath") or "").strip() or None)
    if daily:
        ok, why = pathguard.check_within(
            daily, pathguard.input_roots(_ctx()["store"].settings()), label="日报表")
        if not ok:
            return _err(why, 400)
        if not os.path.isfile(daily):
            return _err(f"日报表文件不存在：{_mask_paths(daily)}", 404)
    try:
        # ADR-3-lazy: 惰性，避免模块级拖慢后端启动（理由必须在 import 行**上方**：
        # 守卫只认「自身行及其上方 2 行」内的标记）
        from monitor_tool.core.macro_patch import (
            _backup_template_before_write,
        )
        bk = _backup_template_before_write(path)   # 写前自动备份（受管备份池）
    except Exception as exc:  # noqa: BLE001 - 导入/调用异常 ⇒ 同样拒绝写入
        return _err(f"写前备份异常，已放弃本次补全（未做任何修改）：{_mask_paths(str(exc))}",
                    500)
    if not bk:
        # ⚠ 【§120 轮 · S6-1 · fail-closed】备份函数**自己吞异常并返回 None**
        #   （契约：「备份失败不得阻断主写操作」⇒ 共用调用点不改语义）
        #   ⇒ 端点这层**必须自己判 None**：否则「备份失败」会被当成「备份成功」
        #   ⇒ 用户汇总表被改了却**没有退路**（本轮审查发现的唯一一条
        #   「会让用户数据不可回退」的路径）。
        return _err("写前备份未成功（磁盘满 / 备份目录不可写 / 模板文件不存在），"
                    "已**放弃本次补全**（未做任何修改）", 500)
    try:
        res = module_autofill.autofill(path, daily)
    except Exception as exc:  # noqa: BLE001
        return _err(f"自动补全失败：{_mask_paths(str(exc))}", 500)
    res["backup"] = bk
    try:
        res["after"] = module_autofill.inspect_modules(path, daily)
    except Exception:  # noqa: BLE001
        res["after"] = None
    return _ok(res)


# --------------------------------------------------------------------------- #
# 汇总表配置读写（FR-01 数据源 · FR-03「把面板全部配置写回配置表」）
#
# 与桌面版 GUI 的「读取配置 / 保存配置」**同一条代码路径**（config_io），
# 校验规则逐条对齐 app_window._collect_values。详见 tplconfig 模块 docstring。
# --------------------------------------------------------------------------- #
@bp.get("/templates/<template_id>/config")
def get_template_config(template_id: str):
    """读取汇总表配置（只读，不需要 WPS）。

    响应里的 ``stamp`` 是文件 mtime(Nano)，保存时必须原样回传 —— 见 POST 的说明。
    同时带上**宏完整性自检**结果（FR-09）：宏丢了要在这里就告诉用户，
    而不是等运行到一半才拦。
    """
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    path = tplconfig.template_path_of(tpl)
    try:
        data = tplconfig.read_config(path)
    except Exception as exc:
        return _err(f"读取配置失败：{_mask_paths(str(exc))}", 500)
    st = tplops.macro_status(path)
    data["macro"] = dict(st, hint=tplops.macro_hint(st))
    return _ok(data)


# --------------------------------------------------------------------------- #
# 汇总表运维：修补宏（FR-09）· 备份与恢复（FR-13）· 撤销上次追加（FR-15）
# 全部不需要 WPS；恢复类操作会覆盖文件，故必须显式确认。
# --------------------------------------------------------------------------- #
@bp.post("/templates/<template_id>/repair-macro")
def repair_template_macro(template_id: str):
    """一键修补模板宏（幂等）。先看 error 再看 after —— 见 tplops.repair_macro。

    【D04 修复 2026-10-14】文件被占用 → **409**（tplops.repair_macro 抛
    `tplconfig.FileBusy`）：占用是「关掉 WPS/Excel、或等其它读取结束」即可解决的
    状态，修复前裸 `PermissionError [WinError 5]` 一路穿透成 500，把调用方可操作的
    问题伪装成服务端故障（全功能回归实测堆栈 ref=58717eb0）。
    """
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    try:
        res = tplops.repair_macro(tplconfig.template_path_of(tpl))
    except tplconfig.FileBusy as exc:
        return _err(str(exc), 409)
    if res["error"]:
        return _err("修补宏失败：{}".format(res["error"]), 400)
    return _ok(res)


@bp.get("/templates/<template_id>/backups")
def template_backups(template_id: str):
    """列出受管备份（新→旧）。只读。"""
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    try:
        return _ok(tplops.backups_payload(tplconfig.template_path_of(tpl)))
    except Exception as exc:
        return _err(f"读取备份清单失败：{_mask_paths(str(exc))}", 500)


@bp.get("/templates/<template_id>/rerun-options")
def template_rerun_options(template_id: str):
    """列出这份汇总表**可以重跑**的期次（只读）。

    【2026-10-24 · §96】「重跑某一期」：来源是**最近一次留了每轮快照的运行记录**
    （快照 = 逐轮每轮之前的状态副本）。读不到记录 ⇒ 明确说"没有可重跑的期次"，
    **不返回空列表冒充"没有这个功能"**。
    """
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    try:
        res = tplops.rerun_options(tplconfig.template_path_of(tpl))
    except Exception as exc:
        return _err(f"读取可重跑期次失败：{_mask_paths(str(exc))}", 500)
    if not res.get("ok"):
        # 不是 HTTP 错误：**确实没有**可重跑的期次 ⇒ 200 + 明确原因（前端据此提示）
        return _ok({
            "available": False,
            "reason": res.get("reason"),
            "items": [],
            "sourceName": res.get("source") or "",
        })
    return _ok({
        "available": True,
        "reason": None,
        "items": [
            {
                "round": int(it.get("round") or 0),
                "date": str(it.get("date") or ""),
                # ⚠ 快照可能已被清理 ⇒ 仍然列出，但标明"不可重跑"（前端禁用该项）
                "snapshotExists": bool(it.get("snapshotExists")),
                "snapshotName": str(it.get("snapshotName") or ""),
            }
            for it in res.get("items") or []
        ],
        "sourceName": res.get("source") or "",
    })


@bp.post("/templates/<template_id>/restore")
def restore_template(template_id: str):
    """用指定备份覆盖汇总表。**破坏性**，需 `{"confirm": true}`。

    只接受备份文件名（不接受路径）：防路径穿越把用户的其它文件当备份覆盖进来。
    恢复前 core 会先另存当前版本，故可链式回退。
    """
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    body, jerr = _json_body()          # 变量名避开上方 _tpl_or_404 的 bad
    if jerr:
        return jerr
    if body.get("confirm") is not True:
        return _err("恢复会覆盖当前汇总表，需显式确认（confirm=true）")
    try:
        return _ok(tplops.restore(tplconfig.template_path_of(tpl), str(body.get("name") or "")))
    except tplops.UnknownBackup as exc:
        return _err(str(exc), 404)
    except Exception as exc:
        return _err(f"恢复失败：{_mask_paths(str(exc))}", 500)


@bp.post("/templates/<template_id>/undo-last")
def undo_last_append(template_id: str):
    """撤销上次追加：回到最近一份自动备份。**破坏性**，需 `{"confirm": true}`。"""
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    body, jerr = _json_body()          # 变量名避开上方 _tpl_or_404 的 bad
    if jerr:
        return jerr
    if body.get("confirm") is not True:
        return _err("撤销会覆盖当前汇总表，需显式确认（confirm=true）")
    try:
        return _ok(tplops.undo_last_append(tplconfig.template_path_of(tpl)))
    except FileNotFoundError as exc:
        return _err(str(exc), 404)
    except Exception as exc:
        return _err(f"撤销失败：{_mask_paths(str(exc))}", 500)


@bp.post("/templates/<template_id>/config")
def save_template_config(template_id: str):
    """把配置写回汇总表。

    两道闸，都是为了**不静默毁掉用户的东西**：

      ① ``stamp`` **必传**，缺失 → 400；不符 → 409。
         两者都要有，缺一不可：
           · 缺失（400）拦的是"没读就写" —— 调用方压根没有快照可比对；
           · 不符（409）拦的是"读了、但文件之后被 WPS 改过，又拿旧值覆盖回去" ——
             那会把用户在表格里的改动无声抹掉。
         ⚠ 修复前只有"不符 → 409"，缺失时**整段校验被跳过、直接写入**（审查#1，
           高危数据丢失）。前端点「重新读取配置」再改即可。
      ② 校验不过 → 400，**一个键都不写**（与桌面版同口径：宁可报错也不静默回落）。

    文件正被 WPS/Excel 占用 → 409（save_full_config 内部的占用检查）。
    """
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    body, jerr = _json_body()          # 变量名避开上方 _tpl_or_404 的 bad
    if jerr:
        return jerr
    path = tplconfig.template_path_of(tpl)

    # 【2026-10-06 · 审查#1】stamp 必填校验放在**任何读写之前**。
    # 放在 tplconfig 之后、读配置之后都太晚：那已经是"先动了手再问"，
    # 一旦将来 write_config 前面新增别的副作用，这条校验就会变成马后炮。
    #
    # ⚠ 判空口径含**空串/纯空白**：实测 `stamp: ""` 会一路走到 tplconfig 的
    #   `int(str(""))` 抛 ValueError → 500。500 是"服务端内部错误"，对调用方毫无
    #   可操作性（他该做的事是重读配置），且把客户端契约问题伪装成服务端故障。
    #   空白串与"没传"在语义上就是同一件事 —— 没有可比的快照。
    _stamp = body.get("stamp")
    if _stamp is None or (isinstance(_stamp, str) and not _stamp.strip()):
        return _err(
            "保存请求缺少 stamp（配置快照标识），已拒绝写入 —— "
            "请先点「重新读取配置」再修改并保存。缺少 stamp 意味着无法确认"
            "您读取配置之后汇总表是否被改动，直接保存可能覆盖掉您在 WPS 里的改动。",
            400)

    # 允许的表名 = 当前识别结果 ∪ 请求里已给的表名中在配置表已有的
    try:
        snap = tplconfig.read_config(path)
    except Exception as exc:
        return _err(f"写入前无法读取汇总表：{_mask_paths(str(exc))}", 500)

    try:
        result = tplconfig.write_config(
            path,
            raw_values=body.get("values") or {},
            raw_switches=body.get("switches") or {},
            allow_sheets=snap.get("detectedSheets") or [],
            expect_stamp=_stamp,
        )
    except tplconfig.MissingStamp as exc:
        # 路由层已挡住；这里是纵深防御（防止将来有别的入口绕过路由直接调 write_config）。
        return _err(str(exc), 400)
    except tplconfig.StaleRead as exc:
        return _err(str(exc), 409)
    except tplconfig.FileBusy as exc:
        return _err(str(exc), 409)

    if not result.get("saved"):
        return _err("；".join(result.get("errors") or ["保存未执行"]), 400)
    return _ok(result)


# --------------------------------------------------------------------------- #
# 数据快照浏览（客户评审 P3-13 最小兑现：数据工具方向第一步）
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 【T4（2026-10-11）】data-preview 拆分：原函数 cc=63（radon F 级，radon cc top1）
# 拆为「扫描」与「matrix 载荷」两个可独立理解的模块级函数，路由只剩参数解析与分派。
# 行为零变更（既有 data-preview 契约用例全绿为判据）。
# --------------------------------------------------------------------------- #
def _scan_preview_window(ws: Any, start: int, rows_wanted: int,
                         max_scan: int = 50000,
                         tail_mode: bool | None = None) -> dict[str, Any]:
    """窗口化扫描工作表。

    【P2-b 修复 2026-10-11】区分「尾部视图」与「前向分页」两种窗口语义，并补齐
    分页定位字段。

    缺陷形态：原实现对窗口内非空行一律做 deque 弹出（``kept.pop(0)``），永远返回
    窗口的**最后** N 行。对默认视图（"最近怎么样"）是对的，但对分页是**结构性不可
    翻页**：窗口尾部锚定在窗口末端，调用方无论把 start 改成多少，返回的都是同一批
    尾部行。朴素分页方（``start += rows``）会静默跳过每页前 N 行，而响应里没有任何
    字段能让他发现（无 totalRows / nextStart / hasMore）。

    修复口径（**默认行为逐字节不变**）：
      · ``tail_mode=True``（**未传** ``start`` 参数时的既有默认）：返回窗口末尾
        N 行 —— 产品口径「最新追加的日期列在表尾，客户关心的是最近怎么样」，一字未改。
      · ``tail_mode=False``（**显式传了** ``start``，含 ``start=0``）：返回从该行起
        的**前** N 行，并给出 ``nextStart``/``hasMore``/``firstRow``/``lastRow``，
        使「自顶向下逐页取全表」不重不漏。

    ⚠ 为何用"参数是否出现"而非 start 值来分派：若把 tail 语义绑在 ``start == 0``
    上，调用方就**永远无法从第 0 行开始前向翻页**（第 0 行只能走 tail 分支），
    全表分页从第一页起就是残缺的。改成"缺省 ⇒ 尾部、显式 ⇒ 前向"后，两种需求
    互不干扰，且缺省路径与历史逐字节一致。

    另：``iter_rows(min_row=start+1)`` 让 start **真正减少扫描量**（原实现只是
    ``continue`` 跳过，仍从第 1 行迭代，``?start=999999`` 要解析整张表）。
    """
    if tail_mode is None:
        tail_mode = (start == 0)
    grid: list[list[str]] = []          # 窗口内全部非空行（matrix 模式需要）
    kept: list[list[str]] = []          # 展示行
    header_row: list[str] = []
    header_idx = 0
    scanned = 0
    truncated = False
    first_kept_row = 0                  # 返回块的首行（1 起始绝对行号），0 = 未命中
    last_kept_row = 0
    has_more = False                    # 前向模式下"还有未返回的非空行"
    for i, row in enumerate(ws.iter_rows(min_row=start + 1, values_only=True)):
        if i >= max_scan:
            truncated = True
            break
        abs_row = start + i + 1          # 1 起始的绝对行号
        cells = ["" if c is None else str(c).strip() for c in row]
        scanned += 1
        if i < 10 and sum(1 for c in cells if c) > sum(1 for c in header_row if c):
            header_row, header_idx = cells, abs_row
        if any(cells):
            grid.append(cells)
            if tail_mode:
                kept.append(cells)
                if not first_kept_row:
                    first_kept_row = abs_row
                if len(kept) > rows_wanted:
                    kept.pop(0)
                    first_kept_row += 1
                # 尾部视图：最后一次 append 即为表尾，last_kept_row 取最新
                last_kept_row = abs_row
            elif len(kept) < rows_wanted:
                if not first_kept_row:
                    first_kept_row = abs_row
                kept.append(cells)
                last_kept_row = abs_row   # 只记**真正进入返回块**的行
            else:
                # 展示行已填满，又遇到一行非空 ⇒ 后面还有数据
                has_more = True
                # ⚠ 此处**不能**更新 last_kept_row：它必须停在返回块的最后一行，
                #   否则 nextStart 会跳到"已扫描到的最后一行"，整段未返回的行被吞掉。
    if truncated:
        has_more = True
    return {
        "grid": grid, "kept": kept, "headerRow": header_row,
        "headerIdx": header_idx,
        "scannedRows": scanned, "windowRows": scanned, "truncated": truncated,
        "firstRow": first_kept_row, "lastRow": last_kept_row,
        # 前向分页的续取起点 = **最后一条已返回的行**（1 起始）转成 0 起始游标：
        # 下一轮 start=last_kept_row ⇒ min_row=last_kept_row+1，恰好接在返回块之后，
        # 不重不漏。（用 start+scanned 会跳过一整段未返回的行。）
        # 尾部视图没有"下一页"可言（返回的已是表尾），nextStart 如实给 None，
        # 而不是给一个会让调用方"以为能翻页"的值。
        "nextStart": (None if tail_mode
                      else (last_kept_row if last_kept_row else start + scanned)),
        "hasMore": has_more,
        "tailMode": tail_mode,
    }


def _parse_matrix_header(header_row: list[str]) -> tuple[dict[int, str], Any, Any, list[str]]:
    """矩阵表头 → ``(日期列, 测点列, 初始列, 被忽略的表头)``。

    识别顺序有讲究：**先认「测点/编号/点号」与「初始」，再认日期**——
    否则名为「测点编号 2020-08-01」这类表头会被抢先当成日期列。
    非法日历日期（如 2020-02-30）与认不出的表头一律进 ``ignored``：
    静默丢弃会让用户以为数据丢了（它会被 JS 的 Date 静默进位成 3 月，必须拒绝）。
    """
    import datetime as _dt

    from monitor_tool.core.constants import _DATE_RE

    date_cols: dict[int, str] = {}      # 列号 → ISO 日期
    ignored: list[str] = []
    point_col = None
    initial_col = None
    for ci, h in enumerate(header_row):
        if not h:
            continue
        if point_col is None and any(x in h for x in ("测点", "编号", "点号")):
            point_col = ci
            continue
        if initial_col is None and "初始" in h:
            initial_col = ci
            continue
        m = _DATE_RE.search(h)
        if m:
            y, mo, d = m.group(1), m.group(2), m.group(3)
            try:
                _dt.date(int(y), int(mo), int(d))
                date_cols[ci] = f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
            except ValueError:
                ignored.append(h)
        else:
            ignored.append(h)
    return date_cols, point_col, initial_col, ignored


def _matrix_data_rows(grid: list[list[str]], header_row: list[str],
                      point_col: int) -> list[list[str]]:
    """有效数据行：测点列非空，且不等于表头自身（表头被重复写进数据区时不算一行）。"""
    header_point = header_row[point_col] if point_col < len(header_row) else ""
    return [r for r in grid
            if point_col < len(r) and r[point_col] and r[point_col] != header_point]


def _rows_to_points(data_rows: list[list[str]], point_col: int,
                    col_of_date: dict[str, int], initial_col: Any) -> list[dict]:
    """逐行取值 → 曲线点（**按测点去重，保留首条**；非数字 → None，不抛也不编造 0）。"""
    points_out: list[dict] = []
    seen_point: set[str] = set()
    for r in data_rows:
        pid = r[point_col] if point_col < len(r) else ""
        if not pid or pid in seen_point:
            continue
        seen_point.add(pid)
        values: dict[str, float | None] = {}
        for iso, ci in col_of_date.items():
            v = r[ci] if ci < len(r) else ""
            try:
                values[iso] = float(str(v).replace(",", "")) if v else None
            except ValueError:
                values[iso] = None
        initial = None
        if initial_col is not None and initial_col < len(r) and r[initial_col]:
            try:
                initial = float(str(r[initial_col]).replace(",", ""))
            except ValueError:
                initial = None
        points_out.append({"id": pid, "initial": initial, "values": values})
    return points_out


def _matrix_preview_payload(ctx: Any, sheet: str, start: int,
                           scan: dict[str, Any]) -> Any:
    """matrix 模式（历史曲线数据源，P3-13 Phase 2）载荷组装（T4 抽取）。

    判定链：表头识别日期列/测点列/初始列 → 校验可绘制性（400 如实拒绝）→
    按测点去重逐行取值。返回 _ok/_err 结构（与路由层同口径）。

    【2026-10-17 M2 拆分】原为 cc34 / 82 行的单块。拆出
    ``_parse_matrix_header`` / ``_matrix_data_rows`` / ``_rows_to_points`` 三个纯函数，
    本函数只留「判定链 + 组装」。**行为零变更**，由
    ``web/backend/tests/test_matrix_preview.py``（10 条，含 5 条 400 拒绝路径与
    3 条静默丢弃规则）在拆分前后逐条守住。
    """
    header_row = scan["headerRow"]
    date_cols, point_col, initial_col, ignored = _parse_matrix_header(header_row)
    if not date_cols:
        return _err("该表未识别到日期列（表头需含 YYYY-MM-DD 等日期），不适合曲线视图", 400)
    if point_col is None:
        return _err("该表未识别到「测点/编号」列，无法按测点画曲线", 400)
    data_rows = _matrix_data_rows(scan["grid"], header_row, point_col)
    if not data_rows:
        return _err("该表没有可绘制的数据行", 400)
    if len(data_rows) > 400:
        return _err(f"该表数据行数 {len(data_rows)} 超过曲线视图上限 400 行"
                    "（疑似测斜类深度结构），请使用表格视图", 400)
    dates = sorted(set(date_cols.values()))
    col_of_date: dict[str, int] = {}
    for ci, iso in date_cols.items():
        col_of_date.setdefault(iso, ci)   # 同日期多列取先出现的
    return _ok({
        "sheet": sheet, "mode": "matrix", "start": start, "dates": dates,
        "points": _rows_to_points(data_rows, point_col, col_of_date, initial_col),
        "thresholdMm": _threshold_mm(ctx["store"]),
        "ignoredColumns": ignored,
        "scannedRows": scan["scannedRows"], "windowRows": scan["windowRows"],
        "truncated": scan["truncated"],
    })

@bp.get("/templates/<template_id>/data-preview")
def template_data_preview(template_id: str):
    """只读浏览模板监测表的**尾部数据**（最近追加的列在表尾）。

    设计口径：
      · 只读、read_only 模式迭代，不锁文件、不驱动 WPS；
      · 表头行取**窗口内**前 10 行中非空单元格最多的一行（监测表首行常为合并标题）；
      · 返回**末尾** N 行 —— 最新追加的日期列在表尾，客户关心的是"最近怎么样"
        （仅 ``start == 0`` 的默认视图；``start > 0`` 见下方行窗化口径）；
      · 单请求最多扫描 50000 行（``_scan_preview_window`` 的 ``max_scan`` 参数），
        超出如实标注 truncated（与上传解析同一口径）；
      · **start 行游标**（E14 行窗化，2026-10-11）：``?start=N`` 从第 N 行（0 起始）
        开始扫描。**窗口语义由"参数是否出现"决定**（【P2-b 修复】）：
          - 不传 start ⇒ **尾部视图**（既有默认，逐字节不变）：返回表尾 N 行
            （产品口径：最近追加的日期列在表尾）。
          - 传了 start（含 ``start=0``）⇒ **前向分页窗口**：返回从该行起的前 N
            行，并附 ``nextStart``/``hasMore``/``firstRow``/``lastRow``/``windowMode``，
            按 ``nextStart`` 续取即可自顶向下取全表，不重不漏。
        ⚠ 原实现对窗口内非空行一律 deque 弹出、永远返回窗口末尾 N 行：窗口尾部锚定
        在窗口末端 ⇒ 分页在结构上不可翻页，朴素 ``start += rows`` 会静默跳过每页前 N 行，
        且响应里没有任何字段能让调用方发现。
        表头识别窗口随游标走（窗口前 10 行），故分页调用方应按页独立渲染表头。
        非整数 start → 400（游标语义，与 SSE since 同口径——静默回落会掩盖
        调用方 bug）。
    """
    ctx = _ctx()
    tpl, bad = _tpl_or_404(template_id)
    if bad:
        return bad
    path = tplconfig.template_path_of(tpl)
    sheet = request.args.get("sheet") or ""
    mode = request.args.get("mode") or "table"
    try:
        rows_wanted = min(100, max(5, int(request.args.get("rows") or 30)))
    except (TypeError, ValueError):
        rows_wanted = 30
    try:
        start = max(0, int(request.args.get("start") or 0))
    except (TypeError, ValueError):
        return _err("start 应为整数行游标（分页窗口起点，0 起始）", 400)
    # 【P2-b 修复】"是否显式传了 start" 决定窗口语义：缺省 ⇒ 尾部视图（既有默认，
    # 逐字节不变）；显式 ⇒ 前向分页窗口。详见 _scan_preview_window 的口径说明。
    tail_mode = "start" not in request.args

    import openpyxl
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        return _err(f"模板无法打开：{exc}", 400)
    try:
        if sheet not in wb.sheetnames:
            return _err(f"工作表不存在：{sheet}（可用：{'、'.join(wb.sheetnames[:8])}）", 404)
        ws = wb[sheet]
        scan = _scan_preview_window(ws, start, rows_wanted, tail_mode=tail_mode)

        if mode == "matrix":
            return _matrix_preview_payload(ctx, sheet, start, scan)
        # —— table 模式（原有行为）——
        header_row = scan["headerRow"]
        kept = scan["kept"]
        header_idx = scan["headerIdx"]
        total = scan["scannedRows"]
        truncated = scan["truncated"]
        ncols = len(header_row) or max((len(r) for r in kept), default=0)
        cols = [header_row[ci] if ci < len(header_row) else "" for ci in range(ncols)]
        body = [[r[ci] if ci < len(r) else "" for ci in range(ncols)] for r in kept]
        return _ok({
            "sheet": sheet,
            "start": start,
            "columns": cols,
            "rows": body,
            "headerRow": header_idx,
            # 【P2-b 修复】分页定位三件套：调用方按 nextStart 续取即可不重不漏，
            # 无需再猜「末尾 N 行」语义。默认视图（start=0）这几项同样给出，
            # 但产品口径仍是"表尾最近数据"。
            "scannedRows": total,
            "windowRows": scan["windowRows"],
            "truncated": truncated,
            "firstRow": scan["firstRow"],
            "lastRow": scan["lastRow"],
            "nextStart": scan["nextStart"],
            "hasMore": scan["hasMore"],
            "windowMode": "tail" if scan["tailMode"] else "forward",
        })
    finally:
        with contextlib.suppress(Exception):   # finally 清理：close 失败不得覆盖主流程的真实返回值/异常
            wb.close()

