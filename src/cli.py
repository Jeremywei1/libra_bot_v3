from __future__ import annotations

import argparse
import os
from pathlib import Path

from playwright.sync_api import sync_playwright

from case_resolver import CaseResolver
from config_loader import ConfigLoader
from reporting import write_json_report
from stages.stage1_bootstrap import run_stage1_bootstrap
from stages.stage2_group_selection import run_stage2_group_selection
from stages.stage3_modal_entry import run_stage3_modal_entry
from stages.stage4_dimension_setup import run_stage4_dimension_setup
from stages.stage4_variant_discovery import run_stage4_variant_discovery
from stages.stage5_metric_selection import run_stage5_metric_selection
from stages.stage6_query_and_extract import run_stage6_query_and_extract

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PLAYBOOK_PATH = BASE_DIR / "libra_playbook.json"
DEFAULT_CASES_PATH = BASE_DIR / "libra_cases.md"
DEFAULT_OUTPUT_DIR = BASE_DIR / "outputs"
DEFAULT_REPORT_PATH = DEFAULT_OUTPUT_DIR / "bootstrap_result.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Libra Bot v3 bootstrap runner")
    parser.add_argument("--case", help="Case number from libra_cases.md, e.g. 1")
    parser.add_argument("--target-url", help="Override target URL directly")
    parser.add_argument("--playbook-path", default=os.getenv("LIBRA_PLAYBOOK_PATH", str(DEFAULT_PLAYBOOK_PATH)))
    parser.add_argument("--cases-path", default=str(DEFAULT_CASES_PATH))
    parser.add_argument("--state-path", default=os.getenv("LIBRA_STATE_PATH"))
    parser.add_argument("--output-dir", default=os.getenv("LIBRA_OUTPUT_DIR", str(DEFAULT_OUTPUT_DIR)))
    parser.add_argument("--stage", choices=["bootstrap", "group-selection", "modal-entry", "dimension-setup", "variant-discovery", "metric-selection", "query-and-extract"], default="group-selection")
    return parser


def _build_aggregate_query_extract_result(resolved_case, subrun_results):
    subruns = []
    for subrun_id, result in subrun_results:
        payload = result.to_dict()
        payload['subrun_id'] = subrun_id
        subruns.append(payload)
    return {
        'case_id': resolved_case.case_id,
        'case_name': resolved_case.case_name,
        'target_url': resolved_case.target_url,
        'case_mode': resolved_case.case_mode,
        'stage_completed': 'stage6_query_and_extract',
        'success': all(result.success for _, result in subrun_results),
        'subrun_count': len(subrun_results),
        'subruns': subruns,
    }



def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if not args.case and not args.target_url:
        parser.error("Provide either --case or --target-url")

    playbook = ConfigLoader(args.playbook_path).load()
    state_path = args.state_path or playbook.get("state_path")
    if not state_path:
        parser.error("No state path configured. Use --state-path or add state_path to the playbook")

    resolved_case = None
    if args.case:
        resolver = CaseResolver(args.cases_path, playbook)
        resolved_case = resolver.resolve_case_definition(args.case)
        run_spec = resolved_case.subruns[0]
    else:
        groups = playbook.get("groups", {})
        first_group_key, first_group = next(iter(groups.items()))
        first_metric_key = first_group.get("default_metric_keys", [])[0]
        metric = first_group["metrics"][first_metric_key]
        dimension_name, dimension_cfg = next(iter(first_group.get("dimensions", {}).items()))
        from models import DimensionSelection, GroupConfig, MetricConfig, RunSpec

        run_spec = RunSpec(
            case_id=None,
            case_name=None,
            target_url=args.target_url,
            group=GroupConfig(
                group_key=first_group_key,
                group_name=first_group.get("group_name", ""),
                group_aliases=first_group.get("group_aliases", []),
                group_search_terms=first_group.get("group_search_terms", []),
                group_id=first_group.get("group_id"),
                default_metric_keys=first_group.get("default_metric_keys", []),
            ),
            metrics=[
                MetricConfig(
                    metric_key=first_metric_key,
                    header_aliases=metric.get("header_aliases", []),
                    required_tokens=metric.get("required_tokens", []),
                )
            ],
            dimension_selections=[
                DimensionSelection(
                    dimension_name=dimension_name,
                    value=dimension_cfg.get("default_value", ""),
                    allowed_values=dimension_cfg.get("allowed_values", []),
                    ui_aliases=dimension_cfg.get("ui_aliases", []),
                )
            ],
        )

    with sync_playwright() as playwright:
        if resolved_case and args.stage == "query-and-extract" and len(resolved_case.subruns) > 1:
            from browser.session import launch_persistent_context

            context = launch_persistent_context(playwright, state_path)
            page = context.new_page()
            try:
                page.goto(resolved_case.target_url, wait_until='domcontentloaded', timeout=60000)
                page.wait_for_load_state('networkidle', timeout=15000)
            except Exception:
                pass

            subrun_results = []
            for index, subrun in enumerate(resolved_case.subruns, start=1):
                subrun_output_dir = str(Path(args.output_dir) / f"subrun{index}")
                result = run_stage6_query_and_extract(
                    playwright=playwright,
                    run_spec=subrun,
                    state_path=state_path,
                    output_dir=subrun_output_dir,
                    page=page,
                    context=context,
                    reuse_page=True,
                )
                subrun_results.append((f"subrun{index}", result))
            context.close()
            aggregate = _build_aggregate_query_extract_result(resolved_case, subrun_results)
            report_path = Path(args.output_dir) / "query_and_extract_result.json"
            write_json_report(report_path, aggregate)
            success = aggregate['success']
            print(f"Wrote bootstrap report to {report_path}")
            print(f"Success: {success}")
            print(f"Final URL: {subrun_results[-1][1].final_url}")
            failed = next((result for _, result in subrun_results if not result.success), None)
            if failed and failed.error:
                print(f"Error: {failed.error}")
            return 0 if success else 1

        if args.stage == "bootstrap":
            result = run_stage1_bootstrap(
                playwright=playwright,
                run_spec=run_spec,
                state_path=state_path,
                output_dir=args.output_dir,
            )
            report_path = Path(args.output_dir) / "bootstrap_result.json"
        elif args.stage == "group-selection":
            result = run_stage2_group_selection(
                playwright=playwright,
                run_spec=run_spec,
                state_path=state_path,
                output_dir=args.output_dir,
            )
            report_path = Path(args.output_dir) / "group_selection_result.json"
        elif args.stage == "modal-entry":
            result = run_stage3_modal_entry(
                playwright=playwright,
                run_spec=run_spec,
                state_path=state_path,
                output_dir=args.output_dir,
            )
            report_path = Path(args.output_dir) / "modal_entry_result.json"
        elif args.stage == "dimension-setup":
            result = run_stage4_dimension_setup(
                playwright=playwright,
                run_spec=run_spec,
                state_path=state_path,
                output_dir=args.output_dir,
            )
            report_path = Path(args.output_dir) / "dimension_setup_result.json"
        elif args.stage == "variant-discovery":
            result = run_stage4_variant_discovery(
                playwright=playwright,
                run_spec=run_spec,
                state_path=state_path,
                output_dir=args.output_dir,
            )
            report_path = Path(args.output_dir) / "variant_discovery_result.json"
        elif args.stage == "metric-selection":
            result = run_stage5_metric_selection(
                playwright=playwright,
                run_spec=run_spec,
                state_path=state_path,
                output_dir=args.output_dir,
            )
            report_path = Path(args.output_dir) / "metric_selection_result.json"
        else:
            result = run_stage6_query_and_extract(
                playwright=playwright,
                run_spec=run_spec,
                state_path=state_path,
                output_dir=args.output_dir,
            )
            report_path = Path(args.output_dir) / "query_and_extract_result.json"

    write_json_report(report_path, result.to_dict())

    print(f"Wrote bootstrap report to {report_path}")
    print(f"Success: {result.success}")
    print(f"Final URL: {result.final_url}")
    if result.error:
        print(f"Error: {result.error}")
    return 0 if result.success else 1


if __name__ == "__main__":
    raise SystemExit(main())
