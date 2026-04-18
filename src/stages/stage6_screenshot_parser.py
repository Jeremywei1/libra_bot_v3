from __future__ import annotations

from models import MetricConfig


def build_screenshot_first_result(
    module_image_path: str,
    metrics: list[MetricConfig],
    detected_groups: list[str],
    metric_rows: dict[str, list[dict]],
) -> dict:
    metric_results = []
    for metric in metrics:
        rows = metric_rows.get(metric.metric_key, [])
        metric_results.append(
            {
                "metric_key": metric.metric_key,
                "metric_name": metric.header_aliases[0] if metric.header_aliases else metric.metric_key,
                "variants": rows,
            }
        )

    return {
        "found": True,
        "mode": "screenshot_first",
        "module_image_path": module_image_path,
        "detected_groups": detected_groups,
        "metric_results": metric_results,
    }


def parse_group_module_screenshot(
    module_image_path: str,
    metrics: list[MetricConfig],
    detected_groups: list[str],
    metric_rows: dict[str, list[dict]],
) -> dict:
    if not detected_groups or not metric_rows:
        return {
            "found": False,
            "reason": "screenshot_parser_missing_dynamic_inputs",
            "module_image_path": module_image_path,
            "metric_keys": [metric.metric_key for metric in metrics],
        }

    return build_screenshot_first_result(
        module_image_path=module_image_path,
        metrics=metrics,
        detected_groups=detected_groups,
        metric_rows=metric_rows,
    )
