from __future__ import annotations

import re
from pathlib import Path

from models import DimensionSelection, GroupConfig, MetricConfig, ResolvedCaseDefinition, RunSpec


class CaseResolutionError(Exception):
    pass


class CaseResolver:
    def __init__(self, cases_path: str | Path, playbook: dict) -> None:
        self.cases_path = Path(cases_path)
        self.playbook = playbook

    def resolve_case(self, case_id: str) -> RunSpec:
        resolved_case = self.resolve_case_definition(case_id)
        return resolved_case.subruns[0]

    def resolve_case_definition(self, case_id: str) -> ResolvedCaseDefinition:
        content = self._read_cases()
        block = self._extract_case_block(content, case_id)
        case_name = self._try_extract_section(block, "名称")
        target_url = self._extract_inline_code(block, "Libra URL")
        subrun_blocks = self._extract_subrun_blocks(block)
        if not subrun_blocks:
            subrun_blocks = [(None, block)]

        subruns = [
            self._build_run_spec(case_id, case_name, target_url, subrun_block)
            for _, subrun_block in subrun_blocks
        ]
        return ResolvedCaseDefinition(
            case_id=case_id,
            case_name=case_name,
            target_url=target_url,
            subruns=subruns,
        )

    def _read_cases(self) -> str:
        if not self.cases_path.exists():
            raise CaseResolutionError(f"Cases file not found: {self.cases_path}")
        return self.cases_path.read_text(encoding="utf-8")

    def _extract_case_block(self, content: str, case_id: str) -> str:
        pattern = rf"##\s+Case\s+{re.escape(case_id)}\n(.*?)(?:\n---\n|\Z)"
        match = re.search(pattern, content, re.S)
        if not match:
            raise CaseResolutionError(f"Case {case_id} not found in {self.cases_path}")
        return match.group(1)

    def _extract_section(self, block: str, title: str) -> str:
        pattern = rf"###\s+{re.escape(title)}\n(.+?)(?:\n###\s|\Z)"
        match = re.search(pattern, block, re.S)
        if not match:
            raise CaseResolutionError(f"Section '{title}' missing in case block")
        return match.group(1).strip().splitlines()[0].strip()

    def _try_extract_section(self, block: str, title: str) -> str | None:
        try:
            return self._extract_section(block, title)
        except CaseResolutionError:
            return None

    def _extract_inline_code(self, block: str, title: str) -> str:
        section = self._extract_section(block, title)
        code = re.search(r"`([^`]+)`", section)
        if not code:
            raise CaseResolutionError(f"Inline code missing for section '{title}'")
        return code.group(1)

    def _extract_bullet_value(self, block: str, key: str) -> str:
        pattern = rf"-\s+{re.escape(key)}:\s+(.+)"
        match = re.search(pattern, block)
        if not match:
            raise CaseResolutionError(f"Bullet key '{key}' missing in case block")
        return match.group(1).strip().strip('`')

    def _extract_subrun_blocks(self, block: str) -> list[tuple[str | None, str]]:
        pattern = r"###\s+Subrun\s+(\d+)\n(.*?)(?=\n###\s+Subrun\s+\d+\n|\Z)"
        return [(match.group(1), match.group(2)) for match in re.finditer(pattern, block, re.S)]

    def _extract_all_bullet_values(self, block: str, key: str) -> list[str]:
        pattern = rf"-\s+{re.escape(key)}:\s+(.+)"
        return [match.strip().strip('`') for match in re.findall(pattern, block)]

    def _split_csv_values(self, raw: str) -> list[str]:
        return [part.strip() for part in re.split(r'`,`', raw) if part.strip()]

    def _resolve_group_key(self, raw_group_key: str) -> str:
        groups = self.playbook.get('groups', {})
        if raw_group_key in groups:
            return raw_group_key
        lowered = raw_group_key.strip().lower()
        for group_key, group_config in groups.items():
            if lowered == group_config.get('group_name', '').strip().lower():
                return group_key
            aliases = [alias.strip().lower() for alias in group_config.get('group_aliases', [])]
            if lowered in aliases:
                return group_key
        raise CaseResolutionError(f"Unknown group_key: {raw_group_key}")

    def _resolve_metric_keys(self, group_config: dict, raw_metric_value: str) -> list[str]:
        metric_values = self._split_csv_values(raw_metric_value)
        resolved: list[str] = []
        metrics = group_config.get('metrics', {})
        for metric_value in metric_values:
            if metric_value in metrics:
                resolved.append(metric_value)
                continue
            lowered = metric_value.strip().lower()
            matched_key = None
            for metric_key, metric_config in metrics.items():
                aliases = [alias.strip().lower() for alias in metric_config.get('header_aliases', [])]
                if lowered in aliases:
                    matched_key = metric_key
                    break
            if not matched_key:
                raise CaseResolutionError(f"Unknown metric_key: {metric_value}")
            resolved.append(matched_key)
        return resolved

    def _build_run_spec(self, case_id: str, case_name: str | None, target_url: str, block: str) -> RunSpec:
        raw_group_key = self._extract_bullet_value(block, 'group_key')
        group_key = self._resolve_group_key(raw_group_key)
        group_config = self.playbook.get('groups', {}).get(group_key)
        if not group_config:
            raise CaseResolutionError(f"Unknown group_key in case {case_id}: {group_key}")

        raw_metric_value = self._extract_bullet_value(block, 'metric_key')
        metric_keys = self._resolve_metric_keys(group_config, raw_metric_value)
        metrics = [
            MetricConfig(
                metric_key=metric_key,
                header_aliases=group_config.get('metrics', {}).get(metric_key, {}).get('header_aliases', []),
                required_tokens=group_config.get('metrics', {}).get(metric_key, {}).get('required_tokens', []),
            )
            for metric_key in metric_keys
        ]

        dimension_names = self._extract_all_bullet_values(block, 'dimension_name')
        dimension_values = self._extract_all_bullet_values(block, 'dimension_value')
        if len(dimension_names) != len(dimension_values):
            raise CaseResolutionError(f"Mismatched dimension_name and dimension_value count in case {case_id}")

        dimension_selections: list[DimensionSelection] = []
        for dimension_name, raw_dimension_value in zip(dimension_names, dimension_values):
            dimension_config = group_config.get('dimensions', {}).get(dimension_name)
            if not dimension_config:
                raise CaseResolutionError(f"Unknown dimension_name in case {case_id}: {dimension_name}")
            selected_values = self._split_csv_values(raw_dimension_value)
            allowed_values = dimension_config.get('allowed_values', [])
            if allowed_values:
                invalid_values = [value for value in selected_values if value not in allowed_values]
                if invalid_values:
                    raise CaseResolutionError(
                        f"Dimension values {invalid_values} are not allowed for {group_key}.{dimension_name}"
                    )
            dimension_selections.append(
                DimensionSelection(
                    dimension_name=dimension_name,
                    value=selected_values[0] if selected_values else '',
                    values=selected_values,
                    allowed_values=allowed_values,
                    ui_aliases=dimension_config.get('ui_aliases', []),
                )
            )

        return RunSpec(
            case_id=case_id,
            case_name=case_name,
            target_url=target_url,
            group=GroupConfig(
                group_key=group_key,
                group_name=group_config.get('group_name', ''),
                group_aliases=group_config.get('group_aliases', []),
                group_search_terms=group_config.get('group_search_terms', []),
                group_id=group_config.get('group_id'),
                default_metric_keys=group_config.get('default_metric_keys', []),
            ),
            metrics=metrics,
            dimension_selections=dimension_selections,
        )
