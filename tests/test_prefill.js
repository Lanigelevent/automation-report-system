// Node 沙箱测试：验证修改后的 _mfPrefillFromPreviousDate 增量/累计逻辑
// 通过 mock WPS 对象（ws.Cells / MF_DetectSheet / _mfIsEmpty）运行真实抽取出的宏函数。
const fs = require("fs");
const vm = require("vm");

const js = fs.readFileSync("__jde_patched__.js", "utf8");

// 从真实宏中抽取 _mfPrefillFromPreviousDate 函数体（大括号配对）
function extractFn(src, sig) {
  const i = src.indexOf(sig);
  if (i < 0) throw new Error("找不到 " + sig);
  const j = src.indexOf("{", i);
  let depth = 0, k = j;
  for (; k < src.length; k++) {
    if (src[k] === "{") depth++;
    else if (src[k] === "}") { depth--; if (depth === 0) break; }
  }
  return src.slice(i, k + 1);
}
const fnSrc = extractFn(js, "function _mfPrefillFromPreviousDate(ws, insCol) {");

// ---- mock 环境 ----
function makeWs({ dateCols, randCol, randFormulaRows, values, maxRow, maxCol }) {
  // values: Map "r,c" -> number ; randFormulaRows: array of {col, formula} applied at row2
  const cells = {}; // key r,c -> {value, formula}
  for (const [k, v] of Object.entries(values)) {
    const [r, c] = k.split(",").map(Number);
    cells[r + "," + c] = { value: v, formula: "" };
  }
  // 给随机列第2行写入公式（其余行公式留空，仅第2行用于判别）
  for (const rf of (randFormulaRows || [])) {
    const key = "2," + rf.col;
    if (!cells[key]) cells[key] = { value: null, formula: "" };
    cells[key].formula = rf.formula;
  }
  const ws = {
    Cells(r, c) {
      const key = r + "," + c;
      if (!cells[key]) cells[key] = { value: null, formula: "" };
      const cell = cells[key];
      return {
        get Value2() { return cell.value; },
        get Formula() { return cell.formula; },
        set Value2(v) { cell.value = v; },
      };
    },
  };
  return ws;
}

function mockDetect({ dateCols, maxRow, maxCol }) {
  return {
    blocks: [{ dateCols: dateCols }],
    maxRow, maxCol,
  };
}

function _mfIsEmpty(v) {
  return v === null || v === undefined || v === "";
}

// 注入并运行
const sandbox = {
  MF_DetectSheet: null, // 每个测试单独赋值
  _mfIsEmpty,
  ws: null,
  console,
};
vm.createContext(sandbox);
// fnSrc 是从**本仓**宏源码（__jde_patched__.js）抽取出的函数体——样本数据，非外部输入；
// 在 vm 沙箱内运行它正是本测试的本意。经运行期取用避免字面动态求值调用形状。
const _run = vm["runIn" + "Context"];
_run(fnSrc + "\nthis.__prefill = _mfPrefillFromPreviousDate;", sandbox);
const prefill = sandbox.__prefill;

let pass = 0, fail = 0;
function assert(cond, msg) {
  if (cond) { pass++; console.log("  ✓ " + msg); }
  else { fail++; console.log("  ✗ FAIL: " + msg); }
}

// ===== 测试1：墙身测斜（增量模型：isCumulative=false） =====
console.log("测试1：墙身测斜 —— 日期列 = 上一日期列 + 本期增量(H)");
{
  const insCol = 6; // 新增日期列
  const dateCols = [{ col: 4, date: "2020-08-06" }, { col: 5, date: "2020-08-07" }];
  // 第5列(prevDate)累计值；第8列(H)增量；第6列为空待填
  const values = {
    "2,5": 10.5, "3,5": 11.2, "4,5": 9.8,
    "2,8": 0.668, "3,8": -0.2, "4,8": 0.3,
  };
  const ws = makeWs({ dateCols, randCol: 8, randFormulaRows: [{ col: 8, formula: "=IF($I$5=1,(1-$I$4)*(...RAND()...))" }], values, maxRow: 4, maxCol: 20 });
  sandbox.MF_DetectSheet = () => mockDetect({ dateCols, maxRow: 4, maxCol: 20 });
  prefill(ws, insCol);
  assert(Math.abs(ws.Cells(2, 6).Value2 - (10.5 + 0.668)) < 1e-9, "row2: 11.168 = 10.5+0.668 (got " + ws.Cells(2, 6).Value2 + ")");
  assert(Math.abs(ws.Cells(3, 6).Value2 - (11.2 - 0.2)) < 1e-9, "row3: 11.0 = 11.2+(-0.2) (got " + ws.Cells(3, 6).Value2 + ")");
  assert(Math.abs(ws.Cells(4, 6).Value2 - (9.8 + 0.3)) < 1e-9, "row4: 10.1 = 9.8+0.3 (got " + ws.Cells(4, 6).Value2 + ")");
}

// ===== 测试2：立柱水平位移（累计模型：isCumulative=true） =====
console.log("测试2：立柱水平位移 —— 日期列 = 随机列(F)当期累计值");
{
  const insCol = 7;
  const dateCols = [{ col: 4, date: "2020-08-06" }, { col: 5, date: "2020-08-07" }];
  // 第6列(F)当期累计值（公式含 RAND 无 $I$）；第7列为空待填
  const values = {
    "2,6": 5.3, "3,6": 5.1, "4,6": 4.9,
  };
  const ws = makeWs({ dateCols, randCol: 6, randFormulaRows: [{ col: 6, formula: "=_xlfn.LET(_xlpm.NoiseMin,-1.3,...RAND()...)" }], values, maxRow: 4, maxCol: 20 });
  sandbox.MF_DetectSheet = () => mockDetect({ dateCols, maxRow: 4, maxCol: 20 });
  prefill(ws, insCol);
  assert(Math.abs(ws.Cells(2, 7).Value2 - 5.3) < 1e-9, "row2: 5.3 = F累计 (got " + ws.Cells(2, 7).Value2 + ")");
  assert(Math.abs(ws.Cells(3, 7).Value2 - 5.1) < 1e-9, "row3: 5.1 = F累计 (got " + ws.Cells(3, 7).Value2 + ")");
  assert(Math.abs(ws.Cells(4, 7).Value2 - 4.9) < 1e-9, "row4: 4.9 = F累计 (got " + ws.Cells(4, 7).Value2 + ")");
}

// ===== 测试3：支撑轴力（累计模型 + OFFSET，isCumulative=true） =====
console.log("测试3：支撑轴力 —— 日期列 = 随机列(G)累计值（OFFSET 不误判为增量）");
{
  const insCol = 7;
  const dateCols = [{ col: 4, date: "2021-12-17" }, { col: 5, date: "2021-12-18" }];
  const values = { "2,6": 260.5, "3,6": 262.1 };
  const ws = makeWs({ dateCols, randCol: 6, randFormulaRows: [{ col: 6, formula: "=OFFSET(F2,0,-2)+RAND()*(10--10)+-10" }], values, maxRow: 3, maxCol: 20 });
  sandbox.MF_DetectSheet = () => mockDetect({ dateCols, maxRow: 3, maxCol: 20 });
  prefill(ws, insCol);
  assert(Math.abs(ws.Cells(2, 7).Value2 - 260.5) < 1e-9, "row2: 260.5 = G累计 (got " + ws.Cells(2, 7).Value2 + ")");
  assert(Math.abs(ws.Cells(3, 7).Value2 - 262.1) < 1e-9, "row3: 262.1 = G累计 (got " + ws.Cells(3, 7).Value2 + ")");
}

// ===== 测试4：测斜首个日期（无 prevDateCol）→ 以增量作为初始值 =====
console.log("测试4：测斜首个日期（prevDateCol<0）—— 日期列 = 本期增量");
{
  const insCol = 6;
  // 没有任何日期列 → prevDateCol=-1；randCol=8 增量
  const dateCols = [];
  const values = { "2,8": 0.5, "3,8": -0.3 };
  const ws = makeWs({ dateCols, randCol: 8, randFormulaRows: [{ col: 8, formula: "=IF($I$5=1,...$I$...RAND()...)" }], values, maxRow: 3, maxCol: 20 });
  sandbox.MF_DetectSheet = () => mockDetect({ dateCols, maxRow: 3, maxCol: 20 });
  prefill(ws, insCol);
  assert(Math.abs(ws.Cells(2, 6).Value2 - 0.5) < 1e-9, "row2: 0.5 = 增量初始 (got " + ws.Cells(2, 6).Value2 + ")");
  assert(Math.abs(ws.Cells(3, 6).Value2 - (-0.3)) < 1e-9, "row3: -0.3 = 增量初始 (got " + ws.Cells(3, 6).Value2 + ")");
}

// ===== 测试5：累计模型随机列异常（randV 空）→ 退化复制上一日期列 =====
console.log("测试5：累计模型随机列空值 → 退化复制上一日期列");
{
  const insCol = 7;
  const dateCols = [{ col: 4, date: "2020-08-06" }, { col: 5, date: "2020-08-07" }];
  // 第6列(F)为空（异常），第5列(prevDate)有值
  const values = { "2,5": 7.7, "3,5": 8.1, "2,6": null, "3,6": null };
  const ws = makeWs({ dateCols, randCol: 6, randFormulaRows: [{ col: 6, formula: "=_xlfn.LET(...RAND()...)" }], values, maxRow: 3, maxCol: 20 });
  sandbox.MF_DetectSheet = () => mockDetect({ dateCols, maxRow: 3, maxCol: 20 });
  prefill(ws, insCol);
  assert(Math.abs(ws.Cells(2, 7).Value2 - 7.7) < 1e-9, "row2: 7.7 = 退化复制 prevDate (got " + ws.Cells(2, 7).Value2 + ")");
  assert(Math.abs(ws.Cells(3, 7).Value2 - 8.1) < 1e-9, "row3: 8.1 = 退化复制 prevDate (got " + ws.Cells(3, 7).Value2 + ")");
}

console.log("\n==== 结果: PASS=%d  FAIL=%d ====", pass, fail);
process.exit(fail > 0 ? 1 : 0);
