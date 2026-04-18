from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class DimensionSelection:
    dimension_name: str
    value: str
    allowed_values: list[str] = field(default_factory=list)
    ui_aliases: list[str] = field(default_factory=list)
    values: list[str] = field(default_factory=list)

    def selected_values(self) -> list[str]:
        if self.values:
            return self.values
        return [self.value] if self.value else []


@dataclass
class MetricConfig:
    metric_key: str
    header_aliases: list[str] = field(default_factory=list)
    required_tokens: list[str] = field(default_factory=list)


@dataclass
class GroupConfig:
    group_key: str
    group_name: str
    group_aliases: list[str] = field(default_factory=list)
    group_search_terms: list[str] = field(default_factory=list)
    group_id: str | None = None
    default_metric_keys: list[str] = field(default_factory=list)


@dataclass
class RunSpec:
    case_id: str | None
    case_name: str | None
    target_url: str
    group: GroupConfig
    metrics: list[MetricConfig]
    dimension_selections: list[DimensionSelection]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ResolvedCaseDefinition:
    case_id: str
    case_name: str | None
    target_url: str
    subruns: list[RunSpec]

    @property
    def case_mode(self) -> str:
        return 'same_page_sequential_subruns' if len(self.subruns) > 1 else 'single_run'


@dataclass
class BootstrapEvidence:
    screenshot_path: str | None = None
    html_path: str | None = None


@dataclass
class BootstrapResult:
    stage_completed: str
    success: bool
    redirected_to_sso: bool
    needs_manual_login: bool
    final_url: str
    title: str
    report_ready: bool
    report_ready_markers: list[str] = field(default_factory=list)
    run_spec: dict[str, Any] = field(default_factory=dict)
    evidence: BootstrapEvidence = field(default_factory=BootstrapEvidence)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["evidence"] = asdict(self.evidence)
        return data
