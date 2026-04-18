from __future__ import annotations

from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from browser.session import SessionBootstrapError, launch_persistent_context
from models import BootstrapEvidence, BootstrapResult, RunSpec
from stages.stage3_modal_entry import _clear_popups
from stages.stage2_group_selection import _find_search_input, _choose_result_row


def _discover_variants(page) -> tuple[list[str], bool]:
    combos = page.locator('div[role="combobox"]')
    target = None
    for idx in range(combos.count()):
        combo = combos.nth(idx)
        try:
            text = combo.inner_text(timeout=500)
        except Exception:
            continue
        if '全部' in text and ('base' in text or '+3' in text or '实验组' not in text):
            target = combo
            break
    if target is None:
        return [], False

    before_text = target.inner_text(timeout=1000)
    target.click(timeout=3000)
    page.wait_for_timeout(800)

    popup = page.locator('[role="listbox"]').last
    variant_names = []
    items = popup.locator('li[role="option"]')
    for idx in range(items.count()):
        item = items.nth(idx)
        try:
            text = item.inner_text(timeout=500).strip()
        except Exception:
            continue
        if not text or text == '全选':
            continue
        variant_names.append(text)

    page.keyboard.press('Escape')
    page.wait_for_timeout(500)
    after_text = target.inner_text(timeout=1000)
    return variant_names, before_text == after_text


def run_stage4_variant_discovery(playwright, run_spec: RunSpec, state_path: str, output_dir: str) -> BootstrapResult:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    screenshot_path = output_path / 'stage4_variant_discovery.png'
    html_path = output_path / 'stage4_variant_discovery.html'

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

    page = context.new_page()
    try:
        page.goto(run_spec.target_url, wait_until='domcontentloaded', timeout=60000)
        page.wait_for_load_state('networkidle', timeout=15000)
    except PlaywrightTimeoutError:
        pass

    if 'sso.tiktok-intl.com' in page.url.lower():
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

    search_input, _ = _find_search_input(page)
    clicked_text = None
    if search_input:
        search_input.click()
        search_input.fill('')
        search_input.fill(run_spec.group.group_name)
        page.wait_for_timeout(1500)
        clicked_text = _choose_result_row(page, [run_spec.group.group_name, *run_spec.group.group_aliases])
        page.wait_for_timeout(1500)

    _clear_popups(page)
    variants, preserved = _discover_variants(page)

    markers = []
    if clicked_text:
        markers.append(f'clicked:{clicked_text}')
    for variant in variants:
        markers.append(f'variant:{variant}')
    if preserved:
        markers.append('variant_filter_preserved')

    final_url = page.url
    title = page.title()
    page.screenshot(path=str(screenshot_path), full_page=True)
    html_path.write_text(page.content(), encoding='utf-8')
    context.close()

    return BootstrapResult(
        stage_completed='stage4_variant_discovery' if variants and preserved else 'stage2_group_selection',
        success=bool(variants) and preserved,
        redirected_to_sso=False,
        needs_manual_login=False,
        final_url=final_url,
        title=title,
        report_ready=bool(variants) and preserved,
        report_ready_markers=markers,
        run_spec=run_spec.to_dict(),
        evidence=BootstrapEvidence(
            screenshot_path=str(screenshot_path),
            html_path=str(html_path),
        ),
        error=None if variants and preserved else 'Failed to discover variants without mutating filter state',
    )
