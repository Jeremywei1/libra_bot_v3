from __future__ import annotations

import re
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from browser.session import SessionBootstrapError, launch_persistent_context
from models import BootstrapEvidence, BootstrapResult, RunSpec
from stages.stage2_group_selection import _choose_result_row, _find_search_input, _normalize, _wait_for_target_result

POPUP_CLOSE_SELECTORS = [
    'button:has-text("知道了")',
    'button:has-text("我知道了")',
    '.arco-modal-close-btn',
    '.arco-drawer-close-btn',
    '.arco-notification-close-btn',
    '[aria-label="Close"]',
]

MODAL_MARKERS = ["当前查询时间", "添加维度拆分", "取消", "智能总结"]


def _clear_popups(page) -> list[str]:
    closed = []
    protected_combobox_texts = ['全部实验组', '全部', 'base', '+', '全局维度', '对照', '实验组']

    for selector in POPUP_CLOSE_SELECTORS:
        locator = page.locator(selector)
        count = locator.count()
        for index in range(count):
            target = locator.nth(index)
            try:
                if not target.is_visible(timeout=500):
                    continue
                protected_text = ''
                try:
                    protected_text = (target.locator('xpath=ancestor::*[self::div][1]').inner_text(timeout=300) or '').strip()
                except Exception:
                    protected_text = ''
                if any(token in protected_text for token in protected_combobox_texts):
                    continue
                inside_chart_wrapper = False
                try:
                    inside_chart_wrapper = target.locator('xpath=ancestor::*[starts-with(@id, "table-chart-wrapper-watching_")]').count() > 0
                except Exception:
                    inside_chart_wrapper = False
                if inside_chart_wrapper:
                    continue
                if selector in {'.arco-modal-close-btn', '.arco-drawer-close-btn', '[aria-label="Close"]'}:
                    overlay_like = False
                    try:
                        overlay_like = target.locator('xpath=ancestor::*[@role="dialog" or contains(@class, "modal") or contains(@class, "drawer") or contains(@class, "notification")][1]').count() > 0
                    except Exception:
                        overlay_like = False
                    if not overlay_like:
                        continue
                target.click(timeout=1000)
                closed.append(selector)
                page.wait_for_timeout(300)
            except Exception:
                continue
    return closed


def _wait_for_group_load(page, run_spec: RunSpec) -> bool:
    for _ in range(10):
        try:
            body_text = page.locator('body').inner_text(timeout=2000)
        except Exception:
            body_text = ''
        group_ready = bool(run_spec.group.group_id and run_spec.group.group_id in page.url)
        name_ready = _normalize(run_spec.group.group_name) in _normalize(body_text)
        if group_ready or name_ready:
            page.wait_for_timeout(700)
            return True
        page.wait_for_timeout(600)
    return False



def _open_target_group(page, run_spec: RunSpec, skip_navigation: bool = False) -> tuple[bool, str | None]:
    if skip_navigation and run_spec.group.group_id and run_spec.group.group_id in page.url:
        return True, run_spec.group.group_name

    _clear_popups(page)
    search_input, _ = _find_search_input(page)
    if not search_input:
        return False, None

    try:
        page.keyboard.press('Escape')
    except Exception:
        pass
    _clear_popups(page)

    search_term = run_spec.group.group_name
    search_input.click()
    search_input.fill("")
    search_input.fill(search_term)
    _wait_for_target_result(page, [run_spec.group.group_name, *run_spec.group.group_aliases])
    clicked_text = _choose_result_row(page, [run_spec.group.group_name, *run_spec.group.group_aliases])
    if clicked_text:
        _wait_for_group_load(page, run_spec)
    page.wait_for_timeout(250)
    selected_ok = bool(clicked_text) and (
        (run_spec.group.group_id and run_spec.group.group_id in page.url)
        or _normalize(run_spec.group.group_name) in _normalize(page.locator("body").inner_text(timeout=5000))
    )
    return selected_ok, clicked_text


def _open_correct_modal(page, run_spec: RunSpec) -> tuple[bool, list[str]]:
    candidate_wrappers = []
    group_id = run_spec.group.group_id
    if group_id:
        wrapper = page.locator(f'#table-chart-wrapper-watching_{group_id}').first
        if wrapper.count():
            candidate_wrappers.append(wrapper)

    group_name = run_spec.group.group_name.strip()
    if group_name:
        wrappers = page.locator('[id^="table-chart-wrapper-watching_"]')
        count = wrappers.count()
        for idx in range(count):
            wrapper = wrappers.nth(idx)
            try:
                text = wrapper.inner_text(timeout=500)
            except Exception:
                continue
            if group_name in text:
                candidate_wrappers.append(wrapper)
                break

    if not candidate_wrappers:
        visible_buttons = page.locator('button:has-text("多维分析")')
        count = visible_buttons.count()
        for idx in range(count):
            button = visible_buttons.nth(idx)
            try:
                if not button.is_visible(timeout=500):
                    continue
                button.click(timeout=5000)
                page.wait_for_timeout(1000)
                body_text = page.locator("body").inner_text(timeout=5000)
                markers = [marker for marker in MODAL_MARKERS if marker in body_text]
                if len(markers) >= 3:
                    return True, markers
            except Exception:
                continue
        return False, []

    for wrapper in candidate_wrappers:
        try:
            button = wrapper.locator('button:has-text("多维分析")').first
            if not button.is_visible(timeout=3000):
                continue
            button.click(timeout=5000)
            page.wait_for_timeout(1500)
            body_text = page.locator("body").inner_text(timeout=5000)
            markers = [marker for marker in MODAL_MARKERS if marker in body_text]
            if len(markers) >= 3:
                return True, markers
        except Exception:
            continue
    return False, []


def run_stage3_modal_entry(playwright, run_spec: RunSpec, state_path: str, output_dir: str) -> BootstrapResult:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    screenshot_path = output_path / "stage3_modal_entry.png"
    html_path = output_path / "stage3_modal_entry.html"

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

    if "sso.tiktok-intl.com" in page.url.lower():
        context.close()
        return BootstrapResult(
            stage_completed="stage1_bootstrap",
            success=False,
            redirected_to_sso=True,
            needs_manual_login=True,
            final_url=page.url,
            title=page.title(),
            report_ready=False,
            run_spec=run_spec.to_dict(),
            evidence=BootstrapEvidence(),
            error="Redirected to SSO",
        )

    selected_ok, clicked_text = _open_target_group(page, run_spec)
    popup_markers = _clear_popups(page)

    modal_ok = False
    modal_markers: list[str] = []
    if selected_ok:
        modal_ok, modal_markers = _open_correct_modal(page, run_spec)

    final_url = page.url
    title = page.title()
    page.screenshot(path=str(screenshot_path), full_page=True)
    html_path.write_text(page.content(), encoding="utf-8")
    context.close()

    markers = []
    if clicked_text:
        markers.append(f"clicked:{clicked_text}")
    markers.extend([f"popup_closed:{selector}" for selector in popup_markers])
    markers.extend([f"modal:{marker}" for marker in modal_markers])

    return BootstrapResult(
        stage_completed="stage3_modal_entry" if modal_ok else ("stage2_group_selection" if selected_ok else "stage1_bootstrap"),
        success=modal_ok,
        redirected_to_sso=False,
        needs_manual_login=False,
        final_url=final_url,
        title=title,
        report_ready=modal_ok,
        report_ready_markers=markers,
        run_spec=run_spec.to_dict(),
        evidence=BootstrapEvidence(
            screenshot_path=str(screenshot_path),
            html_path=str(html_path),
        ),
        error=None if modal_ok else ("Failed to verify correct 多维分析 modal" if selected_ok else "Failed to verify target metric-group selection"),
    )
