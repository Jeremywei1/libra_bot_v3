# libra_bot_v3

This folder contains the Libra automation playbook discussed in the session.
It now also includes the first executable v3 bootstrap slice for Stage 0 + Stage 1/1.5.

## Files
- `LIBRA_PLAYBOOK.md` — staged best-practice guide for automating Libra metric extraction
- `libra_playbook.json` — 指标组标准格式配置模板，已从现有 Libra 配置抄入
- `libra_cases.md` — 极简 case 定义；单次 case 保留运行所需字段，多次顺序抓取 case 使用同一 URL 下的 `Subrun` 段落描述多个运行单元
- `src/` — first executable v3 bootstrap code (case resolution + Stage 1 bootstrap)
- `outputs/` — bootstrap evidence and result JSON
- `state/` — reserved for v3 runtime state

## Intended use
Use this as the design/reference document before implementing:
- Playwright page-flow automation
- DOM-based metric extraction
- future API-based acceleration

Use `libra_playbook.json` as the standard config format for metric groups, dimensions, and metric-header matching.
Use `libra_cases.md` to store and run predefined benchmark cases. Keep each case minimal: only the fields required for execution should live in the file. When one logical case needs multiple sequential extractions on the same URL, define them as ordered `Subrun` sections; composite orchestration is currently supported for `--stage query-and-extract`, and Case 4 reuses the same open Libra page across subruns instead of reopening the page each time.

Current matching convention:
- 搜索指标组时使用目标指标组**全称**
- 定位目标指标时使用目标指标**全称**
- 不再把简称/关键词作为主输入

## First runnable slice
The current implementation covers:
- Stage 0: case/config resolution
- Stage 1 / 1.5: page bootstrap + session reuse verification
- Stage 2: target metric-group selection and verification
- Stage 2.5 / 3: popup clearing + correct 多维分析 modal entry verification
- Stage 4.1: read-only variant discovery with preserved filter state
- Stage 4: first dimension split setup and submit-readiness verification
- Stage 5: 生效指标模块中的目标指标全称输入与勾选
- Stage 6: 提交多维分析并抽取实验组结果（DOM-first 结构化解析；截图仅保留为 evidence/debug）

Example runs:
```bash
python3 /Users/bytedance/libra_bot_v3/src/cli.py --case 1 --stage bootstrap
python3 /Users/bytedance/libra_bot_v3/src/cli.py --case 1 --stage group-selection
python3 /Users/bytedance/libra_bot_v3/src/cli.py --case 1 --stage modal-entry
python3 /Users/bytedance/libra_bot_v3/src/cli.py --case 1 --stage variant-discovery
python3 /Users/bytedance/libra_bot_v3/src/cli.py --case 1 --stage dimension-setup
python3 /Users/bytedance/libra_bot_v3/src/cli.py --case 1 --stage metric-selection
python3 /Users/bytedance/libra_bot_v3/src/cli.py --case 1 --stage query-and-extract
```

Output:
- `outputs/case1/`, `outputs/case2/`, `outputs/case3/` — canonical case fixtures and reference outputs
- `outputs/case*_rerun/` — latest end-to-end rerun evidence for recent verification
- `outputs/case3_raw_groups_final/` — preserved milestone output for the raw-group extraction fix
- Each case directory may contain:
  - `query_and_extract_result.json` — structured Stage 6 extraction result
  - `stage6_query_and_extract_case*.html` — HTML snapshot used for regression/debugging
  - `stage6_group_module_case*.png` / `stage6_group_metric_only_case*.png` / full-page screenshots — evidence/debug artifacts
- Stage 6 structured output should also include experiment period fields: `timezone`, `start_date`, `end_date`
