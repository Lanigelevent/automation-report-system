# Monitoring Data Auto-Add Tool

![License](https://img.shields.io/badge/license-Apache--2.0-blue) ![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4) ![Python](https://img.shields.io/badge/python-3.13%2B-3776AB) ![WPS](https://img.shields.io/badge/WPS-JSA%20macro%20support-orange)

[简体中文](README.md) | [English](README.en.md)

## Project Overview

Stop adding columns to Excel by hand for every daily monitoring period: pick the workbooks, click "Run" once, and the summary workbook gains a period, the daily report links to it automatically, and each period's PDF is exported with layout identical to manual export.

Technically it is a Windows desktop tool: recognize the monitoring report template → inject/idempotently patch the WPS JS macro (JSA) → append monitoring date columns per configuration → let the daily report link through external references → export PDFs identical to manual layout.

Scope (read first): this tool does **not** generate proposal/report documents (there is no docx generation capability in the code). It does "add one period of data to the summary workbook + feed the daily report with new data + export layout-identical PDFs"; proposal documents are compiled by engineers from the output.

| Key fact | Value |
|---|---|
| Platform | Windows 10/11; single-machine desktop app (portable exe or installer), no server dependency |
| Dependencies | WPS Office (with JSA macro support) for the real-device path; daily development and default gates do not need WPS |
| Network | Offline by default; weather takeover and the workbook macro's weather APIs can be disabled entirely, and updates only contact a configured update source |
| License | **Apache-2.0** (unified on 2026-12-03; full text in [LICENSE](LICENSE)) |

## Table of Contents

- [Project Overview](#project-overview)
- [Use Cases](#use-cases)
- [Core Features](#core-features)
- [Installation & Usage](#installation--usage)
- [Configuration](#configuration)
- [Usage Examples](#usage-examples)
- [Repository Layout](#repository-layout)
- [Testing](#testing)
- [Contributing](#contributing)
- [License](#license)

## Use Cases

**Suitable for**:

- Batch generation of daily/periodic reports for foundation-pit / utility-tunnel / tunnel deformation monitoring.
- Teams that already have a "summary + daily report" template and only need to append a new observation-date column each period.
- Classified / offline environments (disable all weather APIs and leave the update source unconfigured).

**Not suitable for**:

- Non-Windows environments or machines without WPS (including JSA macro support).
- Expectations of "input data → directly produce a proposal Word document".
- Rewriting template structure (the tool works only with the formulas and macros of an existing template).

### Division of labour with other monitoring systems (scope statement)

This tool **automates the reporting tail end only**; it is not a monitoring platform. Check the table below before choosing it, to avoid a scope mismatch:

| Stage | This tool | Typically handled by |
|---|---|---|
| Sensor acquisition / time-series storage (Modbus, RS485, MQTT, TSDB) | ❌ No | Acquisition-side software (e.g. DMPACK, OpenADMS) or vendor gateways |
| Multi-user / permissions / tiered alarm notification | ❌ No | Commercial monitoring platforms (e.g. ARGUS-class), in-house B/S systems |
| Deformation computation and tolerance judging | ✅ Yes (writes parameters into the template's own formulas and recalculates; no parallel calculation path) | — |
| Appending period columns to the summary workbook / daily-report linkage / layout-identical PDF | ✅ Yes (the core of this tool) | Manual per-period work, or bespoke VBA / scripts |
| Proposal / report documents | ❌ No | Written by engineers; this tool only produces workbooks and PDFs |

In one sentence: **the upstream system computes data into the summary workbook; this tool advances that workbook by one period and exports PDFs identical to manual export.** If you already run an acquisition/analysis platform, this tool can sit downstream as the reporting/publishing stage; if not, it will not acquire data for you.

### Three hard constraints

| Constraint | Meaning and cost |
|---|---|
| Dates are not owned by this tool | No date value is read, computed or written; dates follow the summary workbook's formulas and macro continuation, so template changes need no code changes |
| PDF layout must match manual export | Default path is COM `ExportAsFixedFormat` (no dialog, no focus stealing); under the same WPS rendering engine, measured 8/8 pages in identical orientation with 0.0000% pixel difference vs. the native dialog; `dialog` remains as an optional verification path |
| Macros and parts must not be destroyed | Writes use in-place zip replacement; never `wb.save()` over a workbook with charts/macros (that silently strips macros and JDEData) |

## Core Features

| Capability | Behavior | Code location |
|---|---|---|
| Template recognition | Discovers and recognizes summary/daily-report and data-sheet roles; unregistered roles are refused, never guessed | `src/monitor_tool/core/template_patch.py` |
| Macro injection and idempotent repatch | Injects WPS JS macros; repatching uses idempotency markers so repeated processing never duplicates code; hard-checks macro presence before running | `core/macro_patch.py` |
| Configuration write-back | Panel parameters are written back to `_WeatherConfig` and synced to sheet-level switches | `core/config_io.py` |
| Date column append and linking | Appends N observation-date columns → opens the daily report → refreshes external links → saves | `core/module_autofill.py` / `core/run_shift.py` |
| Random data injection | Injects per-sheet parameter families (noise range / tolerance / step / unit); formula parsing accepts only fully understood shapes | `core/random_inject.py` / `core/limit_judge.py` |
| PDF export | Reuses the native WPS "Export to PDF" path to preserve automatic orientation; supports per-round export | `wps/wps_pdf.py` (COM worker-thread timeout guard) |
| Read-back reconciliation | Cell-by-cell verification after writing; partial or missing appends never display "completed" | `core/readback.py` |

### Known Limitations

| Limitation | Meaning | Status / how to verify |
|---|---|---|
| Real-device path depends on WPS | "Layout identical to manual" relies on the WPS rendering engine and cannot enter the push gate | `release-gate` runs device tests only manually or nightly; a green CI is not device verification; read `verdict` in `logs/e2e_evidence.json` |
| Auto-update not enabled | Code and criteria exist and fail closed, but there is no public manifest host | Disabled by design; enabling steps in [OPERATIONS.md (auto-update section)](docs/OPERATIONS.md) |
| External trust relies on an internal chain | An internal CA cannot suppress SmartScreen "unknown publisher", and EV certificates no longer bypass it since 2024-08 | External trust uses GPO root distribution + internal trusted source + SHA256 manifest; one prompt may appear on first run |
| Browser-level checks are not in CI | Visual regression, full keyboard walkthrough and cross-page E2E need local Edge + built assets | Run `tools/_visual_regression.py` / `_uat_keyboard.py` / `_fe_flow_e2e.py` locally; baselines in `tests/visual_baseline/` |
| Works only with existing templates | No template restructuring, no proposal documents, no non-Windows/WPS-free environments | See "Use Cases" above |

### Key Decisions

> Two settled positions; read this section before changing either. The decision records live in `docs/DECISIONS.md` and the corresponding rounds under `records/`.

- **PDF export defaults to direct COM export** (same WPS rendering engine, via `ExportAsFixedFormat`, not through the "Export to PDF" dialog): page-for-page identical to manual "Export to PDF" inside WPS (measured 0.0000% pixel difference); `dialog` (native dialog) remains an optional verification path and is not used in automated batches. Decided by the maintainer on 2026-11-19.
- **No EV certificate purchase**: since 2024-08 EV certificates no longer bypass SmartScreen (Microsoft's official position), so buying one would not remove the prompt; external trust instead uses "internal CA + GPO root distribution + SHA256 manifest + internal trusted source". Decided on 2026-11-12, premise corrected on 2026-11-20.

## Installation & Usage

### Requirements

| Item | Requirement | Notes |
|---|---|---|
| OS | Windows 10/11 | The desktop shell needs WebView2 |
| WPS | With JSA macro support | Only for device E2E / UAT; not for daily development or default gates |
| Python | 3.13+, always via `py -3` | The backend venv must use `--system-site-packages` to inherit system `win32com` / `openpyxl` |
| Node.js | `^20.19.0 \|\| >=22.12.0` | Frontend assets are not committed; build locally before packaging. See `web/frontend/package.json` |

### Shortest path (with a delivery package)

1. Unzip → double-click `监测数据自动添加工具.exe`.
2. Choose "数据导入" (Import Data) in the left nav → review periods / gap / start date list / PDF export / daily-report and PDF paths in the config card.
3. Go back to "工作台" (Dashboard) and click "直接用汇总表生成" (generate directly from the summary workbook).
4. Read the result summary: completed rounds, appended date range, PDF count, save status, read-back conclusion.

> The legacy desktop fallback UI (4th render layer, only used when both WebView2 and Edge are unavailable) keeps the older flow: select summary → select daily report → click "▶ Run".

On a machine without WPS you can still inspect the UI: set `MONITOR_WPS_MODE=simulated` (outputs and UI are marked as simulated, never pretending to be a real run).

Both distributions share the same program; only data locations differ (auto-detected):

| Form | Suitable for | Data location |
|---|---|---|
| Portable exe (recommended) | Machine changes / parallel projects / classified offline | `backups\` / `logs\` / `config\` next to the exe |
| Installer exe | Long-term single-machine use with Start Menu / shortcuts / uninstall | Falls back to `%LOCALAPPDATA%\监测数据自动添加工具\` when Program Files is not writable |

Delivery packages are produced by maintainers through the release pipeline (zip and sha256 per release in `release/README.md`（内部记录，未随公开仓发布）); this repository hosts no download mirror. Uninstalling the installed version does not delete monitoring data or backups.

### Run from source

```powershell
py -3 -m pip install -r requirements.txt
py -3 src/app.py                        # desktop app (WebView2 shell)
# Legacy entry shim: py -3 src/自动添加监测数据_GUI.py
```

Full development environment:

```powershell
# 1) Root environment (runtime + toolchain)
py -3 -m pip install -r requirements-dev.txt
# 2) Isolated backend venv
py -3 -m venv --system-site-packages web/backend/.venv
web/backend/.venv/Scripts/python -m pip install -r web/backend/requirements.txt
# 3) Frontend dependencies
cd web/frontend; npm install; cd ../..
# 4) (Optional) hash-locked install for byte-reproducible / supply-chain verification
py -3 -m pip install --require-hashes -r requirements.lock
py -3 tools/_verify_requirements_lock.py
```

## Configuration

### Data locations

| Location | Contents |
|---|---|
| `config/settings.json` | UI and runtime preferences: `pdf_mode` (`com`/`dialog`), `config_mode` (`core`/`advanced`), `export_pdf`, `pdf_append_date`, `rounds`, `sleep_scale`, `geometry`, etc. |
| `backups\` | Dual backup pools (30 automatic / 5 pre-run, rotated independently) |
| `logs\` | Runtime and crash logs (redacted, 8 MB rotation); device evidence `e2e_evidence.json` |
| `%LOCALAPPDATA%\MonitorReportShell\` | UI-layer task records and artifacts (`store.json` / `uploads\` / `reports\`) |
| `web/backend/.data` | Backend data directory (installed version falls back to the user profile; override with `MONITOR_WEB_DATA`) |

### Environment variables (common)

The authoritative full list is [OPERATIONS.md ("environment variable inventory" section)](docs/OPERATIONS.md); drift is detected both ways by `tools/_verify_env_inventory.py`.

| Variable | Value / default | Description |
|---|---|---|
| `MONITOR_WPS_MODE` | `auto` (default) / `com` / `simulated` | Execution engine; `simulated` is a sandbox marked in outputs and UI |
| `MONITOR_RANDOM_BACKEND` | `com` (default) / `openpyxl` | Random-injection writer; `openpyxl` is a stop-the-bleeding fallback when WPS fails (PDF export still needs WPS) |
| `MONITOR_WEB_HOST` / `MONITOR_WEB_PORT` | `127.0.0.1` / `8770` | Backend listen address and port |
| `MONITOR_API_TOKEN` | Generated and injected by the desktop shell | Local API auth token; enabled by default, `--no-token` is an explicit escape hatch |
| `MONITOR_MAX_UPLOAD_MB` | `50` | Upload size limit (rejected at the entry, never written) |
| `MONITOR_COM_*_TIMEOUT` | See `src/monitor_tool/wps/com_guard.py` | COM worker-thread timeout family; on timeout it aborts and leaves honest traces |

### Security constraints

- The tool is offline by default. Weather takeover (enabled by default) and the workbook macro's weather APIs can be fully disabled on the "Weather and network" page; updates only contact a configured update source. Backend egress goes through `netguard` (scheme/host allowlist).
- The local API carries a token by default and trusts loopback only; LAN access requires explicit `MONITOR_TRUSTED_HOSTS`.
- All writes are constrained by `pathguard`; out-of-scope paths return 400.
- The exe and installer carry Authenticode signatures + RFC3161 timestamps; auto-update verifies SHA256 plus a locally pinned signer fingerprint.

## Usage Examples

**Example 1: pre-commit gate**

```powershell
py -3 tools/dev.py gate
# Expected last line: 4 PASS / 0 SKIP / 0 FAIL (lint + main suite + contract + guards)
```

**Example 2: run only affected suites during iteration**

```powershell
py -3 tools/dev.py test --affected   # suites related to the git change set, not a commit gate
py -3 tools/dev.py contract          # backend contract (not in the main suite entry)
py -3 tools/dev.py fe                # frontend tsc + eslint + vitest
```

**Example 3: open the web version in a browser**

```powershell
# Terminal A: backend
web/backend/.venv/Scripts/python web/backend/run.py --port 8770
# Terminal B: frontend dev server
cd web/frontend; npm run dev          # Vite 5173, proxies /api → 8770
```

**Example 4: build and sign**

```powershell
py -3 tools/dev.py build --version <year.month.day.HHMM>
py -3 tools/dev.py sign ...
```

## Repository Layout

```text
自动化报告生成系统/
├─ src/                         Single source of business truth (shared by desktop and backend)
│   ├─ app.py                   Source-run entry
│   └─ monitor_tool/
│       ├─ core/                Main chain: template, macro patch, date columns, injection, PDF, read-back
│       ├─ wps/                 COM worker-thread timeout guard and window traits
│       ├─ ui/                  Theme, widgets, token single source
│       └─ utils/               Log redaction, path guard, version.py (single version source)
├─ web/
│   ├─ desktop_shell.py         WebView2 shell + API token injection
│   ├─ backend/                 Flask API, security governance, scheduler (tests are contract tests)
│   └─ frontend/                React + TS + Tailwind (build output not committed)
├─ tests/                       Main suite; run_all_tests.py::SUITES is the authority
│   └─ visual_baseline/         Visual regression baselines
├─ tools/                       Guards, release pipeline, UAT; dev.py is the command entry
├─ packaging/                   PyInstaller spec + Inno Setup installer
├─ docs/                        8 daily documents (INDEX/ARCHITECTURE/DECISIONS/OPERATIONS/USAGE/TESTING/CONTRIBUTING/TROUBLESHOOTING)
├─ records/                     Append-only records, verbatim (TODO, dev-log volumes 1-29, release notes, reports, archive)
├─ memory/                      In-repo cross-session memory (working state / preferences / session logs)
├─ release/                     Release index and version history (authoritative release pipeline table)
└─ .gitea/workflows/ci.yml      CI definition
```

## Testing

| Layer | Command | Description |
|---|---|---|
| Commit gate | `py -3 tools/dev.py gate` | lint + main suite + contract + static guards |
| Main suite | `py -3 tests/run_all_tests.py` | CPU-only by default, no WPS; suite list from `SUITES` |
| Backend contract | `web/backend/.venv/Scripts/python -m pytest web/backend/tests -q` | Not part of the main suite entry |
| Frontend | `py -3 tools/dev.py fe` | tsc + eslint + vitest |
| Full gate | `py -3 tools/dev.py test --full` | Includes device WPS E2E and package verification (needs WPS and `dist/*.exe`) |
| Static guards | `py -3 tools/dev.py guards` | Derived from the `tools/_guards.toml` registry |

Passing criteria: exit code `0` pass / `1` failure / `2` guard refusal (mutation residue or unregistered orphan suite). Explicit SKIPs print their reason, and **a skip is not a pass**; device evidence is the `verdict` in `e2e_evidence.json` (`EXECUTED` means it ran, `SKIPPED` means it did not run this round). See [TESTING.md](docs/TESTING.md) for criteria and coverage boundaries.

CI (`.gitea/workflows/ci.yml`（内部记录，未随公开仓发布）): `gate-test` / `gate-static` / `gate-frontend` / `quick-gate` run on push; `release-gate` (build + signing + device E2E + package verification) runs only on `workflow_dispatch` or the nightly schedule.

## Contributing

- Branch from `master`; use conventional commits (`feat:` / `fix:` / `docs:` / `refactor:`).
- pre-commit blocks ruff (F,I), orphan suites, dead imports/undefined names in `tests/tools`, docstring deltas and U+FFFD.
- **Questions and defects**: use ``.gitea/ISSUE_TEMPLATE/``（内部记录，未随公开仓发布） (issues are the only intake channel).
- **Pull requests**: accepted; fill ``.gitea/PULL_REQUEST_TEMPLATE.md``（内部记录，未随公开仓发布） and attach raw gate output.
- **Code of conduct and security**: collaboration rules are in [CONTRIBUTING.md](docs/CONTRIBUTING.md) §1 (iron rules) and §6 (review checklist); security constraints and the disclosure policy are in §10 of the same file (report security issues to the maintainer privately, never as a public issue).
- Three red lines (full text in [CONTRIBUTING.md §2](docs/CONTRIBUTING.md)): building the exe must use `web/backend/.venv/Scripts/python.exe` (system `py -3` silently produces a broken exe); never drive WPS concurrently; new assertions/guards need discriminating self-tests.
- Onboarding order: [AGENTS.md](AGENTS.md) → `memory/工作现场.md`（内部记录，未随公开仓发布） → `records/TODO.md`（内部记录，未随公开仓发布） → `records/开发日志.md`（内部记录，未随公开仓发布）. Check [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) before asking.
- Daily documentation entry: [docs/INDEX.md](docs/INDEX.md).

## License

**Apache License 2.0**: use, modify and distribute under the license terms (keep copyright and license notices, state changes); full text in [LICENSE](LICENSE).

Third-party dependencies follow their own licenses, listed in [docs/THIRD-PARTY.md](docs/THIRD-PARTY.md) and [requirements.txt](requirements.txt); third-party assets and business data are not licensed together with this repository's code.
