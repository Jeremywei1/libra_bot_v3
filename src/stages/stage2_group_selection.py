from __future__ import annotations

import re
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from browser.session import SessionBootstrapError, launch_persistent_context
from models import BootstrapEvidence, BootstrapResult, RunSpec

SEARCH_INPUT_SELECTORS = [
    'input[placeholder*="请搜索"]',
    'input[placeholder*="搜索"]',
]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def _find_search_input(page):
    for selector in SEARCH_INPUT_SELECTORS:
        locator = page.locator(selector).first
        try:
            if locator.is_visible(timeout=2000):
                return locator, selector
        except Exception:
            continue
    return None, None


def _wait_for_target_result(page, candidates: list[str]) -> None:
    for _ in range(10):
        for text in candidates:
            if not text:
                continue
            try:
                if page.locator('[id^="metric-group-item-"]', has_text=text).first.is_visible(timeout=100):
                    return
            except Exception:
                pass
            try:
                if page.get_by_text(text, exact=True).first.is_visible(timeout=100):
                    return
            except Exception:
                pass
        page.wait_for_timeout(80)


def _choose_result_row(page, candidates: list[str]):
    for text in candidates:
        if not text:
            continue
        exact_targets = [
            page.locator('[id^="metric-group-item-"]', has_text=text).first,
            page.get_by_text(text, exact=True).first,
        ]
        for locator in exact_targets:
            try:
                if locator.count() and locator.is_visible(timeout=200):
                    locator.click(timeout=3000)
                    return text
            except Exception:
                continue

    normalized_candidates = [_normalize(item) for item in candidates if item]
    metric_items = page.locator('[id^="metric-group-item-"]')
    for index in range(metric_items.count()):
        locator = metric_items.nth(index)
        try:
            text = locator.inner_text(timeout=200)
        except Exception:
            continue
        if _normalize(text) in normalized_candidates:
            locator.click(timeout=3000)
            return text

    return None


def run_stage2_group_selection(playwright, run_spec: RunSpec, state_path: str, output_dir: str) -> BootstrapResult:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    screenshot_path = output_path / "stage2_group_selection.png"
    html_path = output_path / "stage2_group_selection.html"

    try:
        context = launch_persistent_context(playwright, state_path)
    except SessionBootstrapError as exc:
        return BootstrapResult(
            stage_completed="stage0_config_resolved",
            success=False,
            redirected_to_sso=False,
            needs_manual_login=True,
            final_url="",
            title="",
            report_ready=False,
            run_spec=run_spec.to_dict(),
            evidence=BootstrapEvidence(),
            error=str(exc),
        )

    page = context.new_page()
    try:
        page.goto(run_spec.target_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_load_state("networkidle", timeout=15000)
    except PlaywrightTimeoutError:
        pass

    final_url = page.url
    if "sso.tiktok-intl.com" in final_url.lower():
        context.close()
        return BootstrapResult(
            stage_completed="stage1_bootstrap",
            success=False,
            redirected_to_sso=True,
            needs_manual_login=True,
            final_url=final_url,
            title=page.title(),
            report_ready=False,
            run_spec=run_spec.to_dict(),
            evidence=BootstrapEvidence(),
            error="Redirected to SSO",
        )

    search_input, selector = _find_search_input(page)
    if not search_input:
        page.screenshot(path=str(screenshot_path), full_page=True)
        html_path.write_text(page.content(), encoding="utf-8")
        context.close()
        return BootstrapResult(
            stage_completed="stage1_bootstrap",
            success=False,
            redirected_to_sso=False,
            needs_manual_login=False,
            final_url=page.url,
            title=page.title(),
            report_ready=False,
            run_spec=run_spec.to_dict(),
            evidence=BootstrapEvidence(str(screenshot_path), str(html_path)),
            error="Metric-group search input not found",
        )

    search_term = run_spec.group.group_name
    search_input.click()
    search_input.fill("")
    search_input.fill(search_term)
    _wait_for_target_result(page, [run_spec.group.group_name, *run_spec.group.group_aliases])

    clicked_text = _choose_result_row(page, [run_spec.group.group_name, *run_spec.group.group_aliases])
    page.wait_for_timeout(500)

    final_url = page.url
    title = page.title()
    group_id_ok = bool(run_spec.group.group_id and run_spec.group.group_id in final_url)
    page_text = page.locator("body").inner_text(timeout=5000)
    group_name_ok = _normalize(run_spec.group.group_name) in _normalize(page_text)

    card_title_ok = False
    try:
        card_title = page.locator(f'a:has-text("{run_spec.group.group_name}")').first
        card_title_ok = card_title.is_visible(timeout=3000)
    except Exception:
        card_title_ok = False

    selected_ok = bool(clicked_text) and group_id_ok and (card_title_ok or group_name_ok)

    page.screenshot(path=str(screenshot_path), full_page=True)
    html_path.write_text(page.content(), encoding="utf-8")
    context.close()

    markers = [f"search_input:{selector}"] if selector else []
    if clicked_text:
        markers.append(f"clicked:{clicked_text}")
    if group_id_ok:
        markers.append("group_id_verified")
    if group_name_ok:
        markers.append("group_name_visible")
    if card_title_ok:
        markers.append("right_card_title_verified")
    elif group_id_ok and group_name_ok:
        markers.append("selection_verified_without_card_title")

    return BootstrapResult(
        stage_completed="stage2_group_selection" if selected_ok else "stage1_bootstrap",
        success=selected_ok,
        redirected_to_sso=False,
        needs_manual_login=False,
        final_url=final_url,
        title=title,
        report_ready=selected_ok,
        report_ready_markers=markers,
        run_spec=run_spec.to_dict(),
        evidence=BootstrapEvidence(
            screenshot_path=str(screenshot_path),
            html_path=str(html_path),
        ),
        error=None if selected_ok else "Failed to verify target metric-group selection",
    )
