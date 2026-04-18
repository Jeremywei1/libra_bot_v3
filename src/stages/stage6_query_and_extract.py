from __future__ import annotations

from pathlib import Path
import json
import re
from collections import OrderedDict

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from browser.session import SessionBootstrapError, launch_persistent_context
from models import BootstrapEvidence, BootstrapResult, RunSpec
from stages.stage3_modal_entry import _clear_popups, _open_correct_modal, _open_target_group
from stages.stage4_dimension_setup import _find_modal, _submit_enabled
from stages.stage5_metric_selection import _metric_selected, _reset_metric_selector, _select_metric, _setup_dimension

SUBMIT_TEXT = "多维分析"


def _submit_query(modal) -> bool:
    buttons = modal.locator(f'button:has-text("{SUBMIT_TEXT}")')
    count = buttons.count()
    for idx in range(count):
        button = buttons.nth(idx)
        try:
            if button.is_disabled():
                continue
            button.click(timeout=5000)
            return True
        except Exception:
            continue
    return False


def _wait_for_results(page, metrics) -> bool:
    metric_names = [metric.header_aliases[0] for metric in metrics if metric.header_aliases]
    loading_tokens = ('加载中', '查询中', 'loading')
    for _ in range(40):
        try:
            body_text = page.locator('body').inner_text(timeout=3000)
        except Exception:
            body_text = ''
        normalized_body = body_text.lower()
        has_group_header = '实验分组' in body_text
        has_metric_header = any(name in body_text for name in metric_names)
        significance_count = body_text.count('显著') + body_text.count('不显著')
        still_loading = any(token in body_text for token in loading_tokens[:2]) or loading_tokens[2] in normalized_body
        if has_group_header and has_metric_header and significance_count >= 2 and not still_loading:
            page.wait_for_timeout(900)
            return True
        page.wait_for_timeout(900)
    return False


def _normalize_metric_name(text: str) -> str:
    text = text or ''
    text = text.replace('（可变现） /', '（可变现）/')
    text = text.replace('（可变现） ', '（可变现）')
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


def _extract_experiment_period(page) -> dict | None:
    script = r"""
() => {
  const normalize = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const bodyText = normalize(document.body.innerText || '');

  const timezoneMatch = bodyText.match(/UTC\+\d+/);
  const dateRangeMatch = bodyText.match(/(\d{4}-\d{2}-\d{2})\s*[~\-\>]+\s*(\d{4}-\d{2}-\d{2})/);

  if (!timezoneMatch && !dateRangeMatch) return null;

  return {
    timezone: timezoneMatch ? timezoneMatch[0] : null,
    start_date: dateRangeMatch ? dateRangeMatch[1] : null,
    end_date: dateRangeMatch ? dateRangeMatch[2] : null,
  };
}
"""
    try:
        return page.evaluate(script)
    except Exception:
        return None


def _normalize_metric_aliases(metric) -> tuple[list[str], list[str]]:
    aliases = [_normalize_metric_name(alias) for alias in metric.header_aliases]
    tokens = [token.strip().lower() for token in metric.required_tokens if token and token.strip()]
    return aliases, tokens



def _relative_change_direction(relative_change: str | None) -> str | None:
    if not relative_change:
        return None
    if relative_change.startswith('+'):
        return 'positive'
    if relative_change.startswith('-'):
        return 'negative'
    return None



def _build_metric_results(extraction: dict, run_spec: RunSpec) -> tuple[list[str], list[dict]]:
    metric_columns = extraction.get('metric_columns') or []
    raw_rows = extraction.get('rows') or []
    rows_by_group: OrderedDict[str, dict] = OrderedDict()
    for row in raw_rows:
        group = (row.get('group') or '').strip()
        if not group:
            continue
        has_metric_payload = any(
            (payload or {}).get('value') or (payload or {}).get('relative_change') or (payload or {}).get('significance') or (payload or {}).get('margin')
            for payload in (row.get('metrics') or {}).values()
        )
        if not has_metric_payload:
            continue
        rows_by_group.setdefault(group, row)

    detected_groups: list[str] = []
    metric_results: list[dict] = []
    for metric in run_spec.metrics:
        column = next((item for item in metric_columns if item.get('metric_key') == metric.metric_key), None)
        variants = []
        for group, row in rows_by_group.items():
            payload = (row.get('metrics') or {}).get(metric.metric_key)
            if not payload or not payload.get('value'):
                continue
            if row.get('group_looks_like_metric_payload'):
                continue
            if not payload.get('relative_change') and not payload.get('significance') and not payload.get('margin') and group in {
                selection.value for selection in run_spec.dimension_selections if selection.value
            }:
                continue
            variants.append(
                {
                    'group': group,
                    'relative_change': payload.get('relative_change'),
                    'direction': _relative_change_direction(payload.get('relative_change')),
                    'significance': payload.get('significance'),
                    'value': payload.get('value'),
                    'margin': payload.get('margin'),
                }
            )
        if not detected_groups and variants:
            detected_groups = [variant['group'] for variant in variants]
        metric_results.append(
            {
                'metric_key': metric.metric_key,
                'metric_name': metric.header_aliases[0] if metric.header_aliases else (column.get('header') if column else metric.metric_key),
                'variants': variants,
            }
        )
    return detected_groups, metric_results



def _validate_stage6_extraction(extraction: dict, detected_groups: list[str], metric_results: list[dict], run_spec: RunSpec) -> list[str]:
    failures: list[str] = []
    if not extraction.get('found'):
        reason = extraction.get('reason')
        if reason:
            failures.append(reason)
        return failures

    metric_columns = extraction.get('metric_columns') or []
    metric_column_keys = {item.get('metric_key') for item in metric_columns}
    requested_metric_keys = {metric.metric_key for metric in run_spec.metrics}
    raw_rows = extraction.get('rows') or []
    if not detected_groups:
        failures.append('no_detected_groups')
    if any(row.get('group_looks_like_metric_payload') for row in raw_rows):
        failures.append('group_column_contains_metric_payload')
    if metric_column_keys != requested_metric_keys:
        failures.append('metric_header_not_found')
    if not metric_results:
        failures.append('missing_metric_results')

    selected_dimension_values = {selection.value for selection in run_spec.dimension_selections if selection.value}
    for group in detected_groups:
        if not group:
            failures.append('empty_group_name')
            continue
        if group in selected_dimension_values:
            failures.append('dimension_group_collision')
            break

    for metric in metric_results:
        variants = metric.get('variants') or []
        if not variants:
            failures.append('metric_rows_missing')
            continue
        seen_keys: set[tuple] = set()
        payload_like_groups = 0
        for variant in variants:
            dimensions = variant.get('dimensions') or {}
            row_key = (
                variant.get('group'),
                tuple(sorted((key, value) for key, value in dimensions.items() if value)),
            )
            if row_key in seen_keys:
                failures.append('duplicate_variant_rows')
                break
            seen_keys.add(row_key)
            group = variant.get('group') or ''
            if any(token in group for token in ('%', '显著', '不显著', '±')):
                payload_like_groups += 1
        if variants and payload_like_groups == len(variants):
            failures.append('group_column_contains_metric_payload')

    deduped_failures: list[str] = []
    for failure in failures:
        if failure not in deduped_failures:
            deduped_failures.append(failure)
    return deduped_failures



def _extract_metric_results(page, metrics, group_name: str | None = None) -> dict:
    metric_specs = []
    for metric in metrics:
        aliases, tokens = _normalize_metric_aliases(metric)
        metric_specs.append(
            {
                'metric_key': metric.metric_key,
                'metric_name': metric.header_aliases[0] if metric.header_aliases else metric.metric_key,
                'aliases': aliases,
                'tokens': tokens,
            }
        )
    script = r"""
(args) => {
  const { metrics, targetGroupName } = args;
  const normalize = (s) => (s || '').replace(/\s+/g, ' ').trim().replace(/\u00a0/g, ' ');

  const headerMatchesMetric = (header, metricSpec) => {
    const normalizedHeader = normalize(header);
    const lower = normalizedHeader.toLowerCase();
    const aliases = (metricSpec.aliases || []).map(normalize).filter(Boolean);
    const tokens = (metricSpec.tokens || []).map((s) => normalize(s).toLowerCase()).filter(Boolean);
    const aliasOk = aliases.some((alias) => normalizedHeader === alias || normalizedHeader.includes(alias) || alias.includes(normalizedHeader));
    const tokenOk = tokens.length > 0 && tokens.every((token) => lower.includes(token));
    return aliasOk || tokenOk;
  };

  const normalizedTargetGroupName = normalize(targetGroupName || '');
  const targetGroupTokens = normalizedTargetGroupName.toLowerCase().split(/\s+/).filter(Boolean);

  const textMatchesTargetGroup = (text) => {
    const normalizedText = normalize(text);
    if (!normalizedText || !normalizedTargetGroupName) return false;
    const lower = normalizedText.toLowerCase();
    if (lower.includes(normalizedTargetGroupName.toLowerCase())) return true;
    return targetGroupTokens.length > 0 && targetGroupTokens.every((token) => lower.includes(token));
  };

  const groupAnchorForContainer = (container) => {
    if (!normalizedTargetGroupName) return null;
    let node = container;
    while (node) {
      if (textMatchesTargetGroup(node.innerText || '')) {
        return node;
      }
      node = node.parentElement;
    }
    return null;
  };

  const domDistance = (ancestor, node) => {
    if (!ancestor || !node) return 999999;
    let distance = 0;
    let current = node;
    while (current && current !== ancestor) {
      current = current.previousElementSibling;
      distance += 1;
    }
    if (current === ancestor) return distance;
    return 999999;
  };

  const splitMetricCell = (text) => {
    const normalized = normalize(text);
    if (!normalized) {
      return { value: '', relative_change: null, significance: null, margin: null };
    }
    const percentMatches = normalized.match(/[+\-]\d+(?:\.\d+)?%/g) || [];
    const marginMatch = normalized.match(/±\s*\d+(?:\.\d+)?%/);
    const valueMatches = normalized.match(/-?\d[\d,]*(?:\.\d+)?/g) || [];
    const finalValue = valueMatches.length ? valueMatches[valueMatches.length - 1] : '';
    return {
      value: finalValue.replace(/\s+/g, ''),
      relative_change: percentMatches.length ? percentMatches[0] : null,
      significance: normalized.includes('不显著') ? '不显著' : (normalized.includes('显著') ? '显著' : null),
      margin: marginMatch ? marginMatch[0].replace(/\s+/g, '') : null,
    };
  };

  const collectHeaderCells = (container) => {
    const explicitHeaders = Array.from(container.querySelectorAll('thead th, tr th, [role="columnheader"]'));
    if (explicitHeaders.length) return explicitHeaders;
    const allRows = Array.from(container.querySelectorAll('tr, [role="row"]'));
    for (const row of allRows) {
      const cells = Array.from(row.querySelectorAll('th, td, [role="columnheader"], [role="gridcell"], [role="cell"]'));
      const texts = cells.map((cell) => normalize(cell.innerText));
      if (texts.some((text) => text.includes('实验分组')) && texts.length >= 2) {
        return cells;
      }
    }
    const blocks = Array.from(container.querySelectorAll('div, span'));
    const headerTexts = blocks.map((el) => normalize(el.innerText)).filter(Boolean);
    if (headerTexts.includes('实验分组') && headerTexts.length >= 2) {
      return blocks.filter((el) => {
        const text = normalize(el.innerText);
        return text && (text === '实验分组' || metrics.some((metricSpec) => headerMatchesMetric(text, metricSpec)));
      });
    }
    return [];
  };

  const collectDataRows = (container) => {
    const tbodyRows = Array.from(container.querySelectorAll('tbody tr'));
    if (tbodyRows.length) return tbodyRows;
    const semanticRows = Array.from(container.querySelectorAll('tr, [role="row"]')).filter((row) => {
      const text = normalize(row.innerText);
      return text && !text.includes('实验分组');
    });
    if (semanticRows.length) return semanticRows;
    return Array.from(container.querySelectorAll('div')).filter((row) => {
      const text = normalize(row.innerText);
      if (!text || text.includes('实验分组')) return false;
      const hasSignificance = text.includes('显著') || text.includes('不显著');
      const hasPercent = /[+\-]\d+(?:\.\d+)?%/.test(text);
      return hasSignificance || hasPercent;
    });
  };

  const extractPayloadCellsFromText = (text) => {
    const normalized = normalize(text);
    if (!normalized) return [];
    const segments = normalized.match(/(?:[+\-]\d+(?:\.\d+)?%\s*)?(?:显著|不显著)?\s*(?:±\s*\d+(?:\.\d+)?%\s*)?-?\d[\d,]*(?:\.\d+)?/g) || [];
    return segments.map((segment) => normalize(segment)).filter(Boolean);
  };

  const cellHasMetricPayload = (text) => {
    const payload = splitMetricCell(text);
    return !!(payload.value || payload.relative_change || payload.significance || payload.margin);
  };

  const rowPayloadScore = (row, matchedColumns, groupIndex, dimensionIndex) => {
    let cells = Array.from(row.querySelectorAll('td, th, [role="gridcell"], [role="cell"]')).map((cell) => normalize(cell.innerText));
    if (!cells.length) {
      cells = Array.from(row.querySelectorAll(':scope > div, :scope > span')).map((cell) => normalize(cell.innerText)).filter(Boolean);
    }
    if (!cells.length) return 0;
    const directMetricPayloads = matchedColumns.reduce((count, metricColumn) => {
      return count + (cellHasMetricPayload(cells[metricColumn.column_index] || '') ? 1 : 0);
    }, 0);
    const otherPayloadCells = cells.filter((cell, idx) => idx !== groupIndex && idx !== dimensionIndex && cellHasMetricPayload(cell)).length;
    const collapsedPayloads = cells.length === 1 ? extractPayloadCellsFromText(cells[0]).length : 0;
    return Math.max(directMetricPayloads, otherPayloadCells, collapsedPayloads);
  };

  const explicitTables = Array.from(document.querySelectorAll('table, [role="table"], [role="grid"]'));
  const explicitContainers = [
    ...Array.from(document.querySelectorAll('div[data-screenshot-id^="table-watching_"]')),
    ...explicitTables,
  ];
  const semanticContainers = Array.from(document.querySelectorAll('div, section')).filter((container) => {
    const text = normalize(container.innerText);
    if (!text || text.length < 20) return false;
    if (!text.includes('实验分组')) return false;
    if (container.querySelector('table, [role="table"], [role="grid"], div[data-screenshot-id^="table-watching_"]')) return false;
    return metrics.some((metricSpec) => (metricSpec.aliases || []).some((alias) => alias && text.includes(alias)));
  });
  const containers = [...explicitContainers, ...semanticContainers].filter((container) => {
    const text = normalize(container.innerText);
    if (!text || !text.includes('实验分组')) return false;
    const metricAliasMatches = metrics.filter((metricSpec) => (metricSpec.aliases || []).some((alias) => alias && text.includes(alias))).length;
    return metricAliasMatches > 0;
  });
  const containerCandidates = containers.map((container) => {
    const headerCells = collectHeaderCells(container);
    const headers = headerCells.map((el) => normalize(el.innerText));
    const matchedColumns = metrics.map((metricSpec) => {
      const columnIndex = headers.findIndex((header) => headerMatchesMetric(header, metricSpec));
      return {
        metric_key: metricSpec.metric_key,
        metric_name: metricSpec.metric_name,
        header: columnIndex >= 0 ? headers[columnIndex] : null,
        column_index: columnIndex,
      };
    }).filter((item) => item.column_index >= 0);
    const groupIndex = headers.findIndex((header) => {
      const lower = header.toLowerCase();
      return header.includes('实验分组') || lower.includes('group') || lower.includes('variant');
    });
    const headerRoles = headers.map((header) => {
      const lower = header.toLowerCase();
      if (header.includes('实验分组') || lower.includes('group') || lower.includes('variant')) return 'group';
      if (header.includes('维度值') || header.includes('维度') || lower.includes('dimension')) return 'dimension';
      return 'unknown';
    });
    const dimensionIndex = headerRoles.findIndex((role) => role === 'dimension');
    const rows = collectDataRows(container);
    const rowCount = rows.length;
    const payloadRowCount = rows.filter((row) => rowPayloadScore(row, matchedColumns, groupIndex, dimensionIndex) > 0).length;
    const maxPayloadScore = rows.reduce((maxScore, row) => Math.max(maxScore, rowPayloadScore(row, matchedColumns, groupIndex, dimensionIndex)), 0);
    const screenshotId = container.getAttribute && container.getAttribute('data-screenshot-id');
    const watchingPriority = screenshotId && screenshotId.startsWith('table-watching_') ? 1 : 0;
    const groupAnchor = groupAnchorForContainer(container);
    const groupAnchorMatch = groupAnchor ? 1 : 0;
    const groupAnchorDistance = groupAnchor ? domDistance(groupAnchor, container) : 999999;
    return {
      container,
      headers,
      matchedColumns,
      groupIndex,
      headerRoles,
      dimensionIndex,
      rowCount,
      payloadRowCount,
      maxPayloadScore,
      watchingPriority,
      groupAnchorMatch,
      groupAnchorDistance,
    };
  });

  const matchedContainerCandidate = containerCandidates
    .sort((a, b) => {
      if (b.groupAnchorMatch !== a.groupAnchorMatch) return b.groupAnchorMatch - a.groupAnchorMatch;
      if (a.groupAnchorDistance !== b.groupAnchorDistance) return a.groupAnchorDistance - b.groupAnchorDistance;
      if (b.watchingPriority !== a.watchingPriority) return b.watchingPriority - a.watchingPriority;
      const aFullMatch = a.groupIndex >= 0 && a.matchedColumns.length === metrics.length ? 1 : 0;
      const bFullMatch = b.groupIndex >= 0 && b.matchedColumns.length === metrics.length ? 1 : 0;
      if (bFullMatch !== aFullMatch) return bFullMatch - aFullMatch;
      const aGroupMatch = a.groupIndex >= 0 ? 1 : 0;
      const bGroupMatch = b.groupIndex >= 0 ? 1 : 0;
      if (bGroupMatch !== aGroupMatch) return bGroupMatch - aGroupMatch;
      if (b.payloadRowCount !== a.payloadRowCount) return b.payloadRowCount - a.payloadRowCount;
      if (b.maxPayloadScore !== a.maxPayloadScore) return b.maxPayloadScore - a.maxPayloadScore;
      if (b.matchedColumns.length !== a.matchedColumns.length) return b.matchedColumns.length - a.matchedColumns.length;
      if (b.rowCount !== a.rowCount) return b.rowCount - a.rowCount;
      return b.headers.length - a.headers.length;
    })
    .find((candidate) => candidate.matchedColumns.length > 0 && (!normalizedTargetGroupName || candidate.groupAnchorMatch));

  if (!matchedContainerCandidate) {
    return {
      found: false,
      reason: 'table_not_found',
      tableCount: containers.length,
    };
  }

  const { container: matchedTable, headers, matchedColumns, headerRoles } = matchedContainerCandidate;

  let groupIndex = headerRoles.findIndex((role) => role === 'group');
  let groupIndexStrategy = 'header_role';
  if (groupIndex < 0) {
    const metricLeftBoundary = matchedColumns.reduce((acc, item) => {
      if (item.column_index < 0) return acc;
      return acc === null ? item.column_index : Math.min(acc, item.column_index);
    }, null);
    if (metricLeftBoundary !== null) {
      for (let idx = 0; idx < metricLeftBoundary; idx += 1) {
        const header = headers[idx] || '';
        const lower = header.toLowerCase();
        if (lower.includes('value') || lower.includes('dimension') || header.includes('维度')) {
          continue;
        }
        groupIndex = idx;
        groupIndexStrategy = 'left_of_metric';
      }
    }
  }

  if (groupIndex < 0) {
    return { found: false, reason: 'group_column_not_found', headers, headerRoles };
  }

  const dimensionIndex = headerRoles.findIndex((role) => role === 'dimension');
  const rows = collectDataRows(matchedTable).map((row) => {
    let cells = Array.from(row.querySelectorAll('td, th, [role="gridcell"], [role="cell"]')).map((cell) => normalize(cell.innerText));
    if (!cells.length) {
      cells = Array.from(row.querySelectorAll(':scope > div, :scope > span')).map((cell) => normalize(cell.innerText)).filter(Boolean);
    }
    if (!cells.length) return null;

    const expectedColumnCount = Math.max(headers.length, matchedColumns.reduce((maxIndex, column) => Math.max(maxIndex, column.column_index), -1) + 1);
    const hadMissingLeadingCells = expectedColumnCount > 0 && cells.length < expectedColumnCount && dimensionIndex >= 0 && groupIndex > dimensionIndex;
    if (hadMissingLeadingCells) {
      const missingBeforeGroup = groupIndex - cells.length + 1;
      if (missingBeforeGroup > 0) {
        cells = [
          ...Array(missingBeforeGroup).fill(''),
          ...cells,
        ];
      }
    }

    const originalGroupCell = cells[groupIndex] || '';
    const originalGroupPayload = splitMetricCell(originalGroupCell);
    const groupColumnLooksLikeMetric = !!(
      originalGroupPayload.relative_change
      || originalGroupPayload.significance
      || originalGroupPayload.margin
    );

    let candidateGroup = cells[groupIndex] || '';
    if (groupColumnLooksLikeMetric && dimensionIndex >= 0) {
      candidateGroup = cells[dimensionIndex] || candidateGroup;
    }
    if (!candidateGroup || candidateGroup.includes('实验分组')) return null;

    const dimensionCell = dimensionIndex >= 0 ? (cells[dimensionIndex] || '') : '';
    const looksLikeDimensionOnlyRow = !!(
      dimensionCell
      && candidateGroup === dimensionCell
      && cells.every((cell, idx) => idx === dimensionIndex || !normalize(cell))
    );
    if (looksLikeDimensionOnlyRow) return null;

    let metricCells = matchedColumns.map((metricColumn) => cells[metricColumn.column_index] || '');
    const directMetricCells = Array.from(row.querySelectorAll('td.metricTitleClass-HMja8s.current-metric, td.current-metric, td[class*="metricTitleClass"], td[class*="current-metric"]'))
      .map((cell) => normalize(cell.innerText))
      .filter(Boolean);
    const payloadCells = cells.filter((cell, idx) => idx !== dimensionIndex && idx !== groupIndex && cellHasMetricPayload(cell));
    const collapsedPayloadCells = cells.length === 1 ? extractPayloadCellsFromText(cells[0]) : [];
    const fallbackMetricCells = cells.filter((cell, idx) => idx !== dimensionIndex && idx !== groupIndex && normalize(cell));
    let candidatePayloadCells = directMetricCells.length >= matchedColumns.length ? directMetricCells : payloadCells;
    if (candidatePayloadCells.length < matchedColumns.length) {
      candidatePayloadCells = collapsedPayloadCells;
    }
    if (candidatePayloadCells.length < matchedColumns.length && fallbackMetricCells.length >= matchedColumns.length) {
      candidatePayloadCells = fallbackMetricCells;
    }
    const hasMissingMetricPayload = metricCells.some((cell) => !cellHasMetricPayload(cell));
    const shouldRealignMetricCells = groupColumnLooksLikeMetric || hasMissingMetricPayload || hadMissingLeadingCells || directMetricCells.length >= matchedColumns.length;
    if (shouldRealignMetricCells && candidatePayloadCells.length >= matchedColumns.length) {
      metricCells = candidatePayloadCells.slice(0, matchedColumns.length);
    }

    const metricsPayload = {};
    matchedColumns.forEach((metricColumn, idx) => {
      metricsPayload[metricColumn.metric_key] = splitMetricCell(metricCells[idx] || '');
    });

    const metricPayloads = Object.values(metricsPayload || {});
    const groupPayload = splitMetricCell(candidateGroup);
    const groupLooksLikeMetricPayload = !!(
      groupPayload.relative_change
      || groupPayload.significance
      || groupPayload.margin
      || metricPayloads.some((payload) => (
        payload && (
          (groupPayload.value && payload.value === groupPayload.value) ||
          (groupPayload.relative_change && payload.relative_change === groupPayload.relative_change)
        )
      ))
    );

    return {
      group: candidateGroup,
      metrics: metricsPayload,
      group_looks_like_metric_payload: groupLooksLikeMetricPayload,
    };
  }).filter(Boolean);

  return {
    found: true,
    mode: 'dom_table',
    headers,
    header_roles: headerRoles,
    groupIndex,
    groupIndexStrategy,
    metric_columns: matchedColumns,
    rows,
    row_count: rows.length,
  };
}
"""
    return page.evaluate(script, {'metrics': metric_specs, 'targetGroupName': group_name or ''})


def run_stage6_query_and_extract(playwright, run_spec: RunSpec, state_path: str, output_dir: str, page=None, context=None, reuse_page: bool = False) -> BootstrapResult:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    screenshot_path = output_path / 'stage6_query_and_extract.png'
    html_path = output_path / 'stage6_query_and_extract.html'

    owns_context = context is None
    if context is None:
        try:
            context = launch_persistent_context(playwright, state_path)
        except SessionBootstrapError as exc:
            return BootstrapResult(
                stage_completed='stage0_config_resolved',
                success=False,
                redirected_to_sso=False,
                needs_manual_login=True,
                final_url='',
                title='',
                report_ready=False,
                run_spec=run_spec.to_dict(),
                evidence=BootstrapEvidence(),
                error=str(exc),
            )

    if page is None:
        page = context.new_page()
    if not reuse_page:
        try:
            page.goto(run_spec.target_url, wait_until='domcontentloaded', timeout=60000)
            page.wait_for_load_state('networkidle', timeout=15000)
        except PlaywrightTimeoutError:
            pass

    if 'sso.tiktok-intl.com' in page.url.lower():
        if owns_context:
            context.close()
        return BootstrapResult(
            stage_completed='stage1_bootstrap',
            success=False,
            redirected_to_sso=True,
            needs_manual_login=True,
            final_url=page.url,
            title=page.title(),
            report_ready=False,
            run_spec=run_spec.to_dict(),
            evidence=BootstrapEvidence(),
            error='Redirected to SSO',
        )

    selected_ok, clicked_text = _open_target_group(page, run_spec, skip_navigation=reuse_page)
    page.wait_for_timeout(1200)
    popup_markers = _clear_popups(page)

    modal_ok = False
    modal_markers: list[str] = []
    if selected_ok:
        page.wait_for_timeout(900)
        modal_ok, modal_markers = _open_correct_modal(page, run_spec)

    query_ok = False
    markers: list[str] = []
    if clicked_text:
        markers.append(f'clicked:{clicked_text}')
    markers.extend([f'popup_closed:{selector}' for selector in popup_markers])
    markers.extend([f'modal:{marker}' for marker in modal_markers])

    extraction = None
    experiment_period = None
    metric_full_names: list[str] = []
    if modal_ok and run_spec.dimension_selections:
        modal = _find_modal(page)
        if _setup_dimension(page, modal, run_spec, markers):
            all_metrics_selected = True
            for metric in run_spec.metrics:
                metric_full_name = metric.header_aliases[0] if metric.header_aliases else metric.metric_key
                metric_full_names.append(metric_full_name)
                metric_selected = _select_metric(page, modal, metric_full_name)
                if metric_selected and _metric_selected(modal, metric_full_name):
                    markers.append(f'metric_selected:{metric_full_name}')
                    _reset_metric_selector(page, modal)
                else:
                    all_metrics_selected = False
                    markers.append(f'metric_failed:{metric_full_name}')
                    break

            if all_metrics_selected and _submit_enabled(modal):
                markers.append('submit_enabled')
                if _submit_query(modal):
                    markers.append('query_submitted')
                    page.wait_for_timeout(8000)
                    if _wait_for_results(page, run_spec.metrics):
                        experiment_period = _extract_experiment_period(page)
                        if experiment_period:
                            markers.append(f"experiment_period:{json.dumps(experiment_period, ensure_ascii=False)}")
                        extraction = _extract_metric_results(page, run_spec.metrics, run_spec.group.group_name)
                        if extraction.get('found'):
                            detected_groups, metric_results = _build_metric_results(extraction, run_spec)
                            validation_failures = _validate_stage6_extraction(extraction, detected_groups, metric_results, run_spec)
                            extraction['detected_groups'] = detected_groups
                            extraction['metric_results'] = metric_results
                            extraction['validation_failures'] = validation_failures
                            if extraction.get('metric_columns'):
                                markers.append(f'group_column_index:{extraction.get("groupIndex", -1)}')
                                markers.append(f'group_column_strategy:{extraction.get("groupIndexStrategy", "unknown")}')
                                markers.append(f'matched_metrics:{len(extraction.get("metric_columns", []))}')
                                for metric_result in metric_results:
                                    variants = metric_result.get('variants') or []
                                    markers.append(f'dom_metric:{metric_result.get("metric_key")}:{len(variants)}')
                                    markers.append(
                                        f'dom_metric_groups:{metric_result.get("metric_key")}:{",".join(variant.get("group", "") for variant in variants)}'
                                    )
                                markers.append(f'detected_groups:{",".join(detected_groups)}')
                            if validation_failures:
                                markers.extend([f'extraction_contract_failed:{failure}' for failure in validation_failures])
                            else:
                                markers.append('extraction_contract:validated')
                        else:
                            markers.append(f'result_extract_failed:{extraction.get("reason", "unknown")}')

                        if extraction and extraction.get('found') and not extraction.get('validation_failures'):
                            query_ok = True

    final_url = page.url
    try:
        title = page.title()
    except Exception:
        title = ''
    try:
        page.screenshot(path=str(screenshot_path), full_page=True, timeout=10000)
    except Exception:
        pass
    try:
        html_path.write_text(page.content(), encoding='utf-8')
    except Exception:
        pass
    if owns_context:
        context.close()

    run_spec_dict = run_spec.to_dict()
    if extraction is not None:
        stage6_extraction = {
            'found': extraction.get('found', False),
            'mode': extraction.get('mode', 'dom_table'),
            'detected_groups': extraction.get('detected_groups', []),
            'metric_results': extraction.get('metric_results', []),
            'headers': extraction.get('headers', []),
            'header_roles': extraction.get('header_roles', []),
        }
        if extraction.get('groupIndex') is not None:
            stage6_extraction['groupIndex'] = extraction.get('groupIndex')
        if extraction.get('groupIndexStrategy'):
            stage6_extraction['groupIndexStrategy'] = extraction.get('groupIndexStrategy')
        if extraction.get('validation_failures'):
            stage6_extraction['validation_failures'] = extraction.get('validation_failures')
        if extraction.get('reason'):
            stage6_extraction['reason'] = extraction.get('reason')
        run_spec_dict['stage6_extraction'] = stage6_extraction
    if experiment_period is not None:
        run_spec_dict['experiment_period'] = experiment_period
    return BootstrapResult(
        stage_completed='stage6_query_and_extract' if query_ok else ('stage5_metric_selection' if modal_ok else ('stage2_group_selection' if selected_ok else 'stage1_bootstrap')),
        success=query_ok,
        redirected_to_sso=False,
        needs_manual_login=False,
        final_url=final_url,
        title=title,
        report_ready=query_ok,
        report_ready_markers=markers,
        run_spec=run_spec_dict,
        evidence=BootstrapEvidence(
            screenshot_path=str(screenshot_path),
            html_path=str(html_path),
        ),
        error=None if query_ok else ('Failed to submit query or extract results' if modal_ok else ('Failed to verify correct 多维分析 modal' if selected_ok else 'Failed to verify target metric-group selection')),
    )
