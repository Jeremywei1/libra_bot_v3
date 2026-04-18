from __future__ import annotations

from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from browser.session import SessionBootstrapError, launch_persistent_context
from models import BootstrapEvidence, BootstrapResult, RunSpec
from stages.stage3_modal_entry import _clear_popups, _open_correct_modal, _open_target_group
from stages.stage4_dimension_setup import _find_modal, _select_dimension_name, _select_dimension_value, _submit_enabled

SUBMIT_TEXT = "多维分析"

ADD_DIMENSION_TEXT = "添加维度拆分"


def _get_metric_selector(modal):
    try:
        metric_title = modal.get_by_text('生效指标', exact=True).first
        container = metric_title.locator('xpath=following-sibling::div[1]').first
        if container.is_visible(timeout=2000):
            combobox = container.locator('div[role="combobox"]').first
            if combobox.count() and combobox.is_visible(timeout=1000):
                return combobox
            return container
    except Exception:
        pass
    return None


def _open_metric_selector(modal):
    combobox = _get_metric_selector(modal)
    if not combobox:
        return False
    click_targets = [
        combobox.locator('input:visible').last,
        combobox.locator('[class*="view"]').first,
        combobox,
    ]
    for target in click_targets:
        try:
            if target.count() and target.is_visible(timeout=500):
                target.click(timeout=3000)
                return True
        except Exception:
            continue
    return False


def _reset_metric_selector(page, modal) -> None:
    combobox = _get_metric_selector(modal)
    if not combobox:
        return
    try:
        input_box = combobox.locator('input:visible').last
        if input_box.count() and input_box.is_visible(timeout=500):
            input_box.click(timeout=1000)
            try:
                input_box.fill('')
            except Exception:
                pass
            page.wait_for_timeout(150)
    except Exception:
        pass



def _select_metric(page, modal, metric_full_name: str) -> bool:
    if _metric_selected(modal, metric_full_name):
        return True

    _reset_metric_selector(page, modal)
    if not _open_metric_selector(modal):
        return False
    page.wait_for_timeout(120)

    full_name_candidates = [metric_full_name]
    compact_name = metric_full_name.replace('（可变现） ', '（可变现）').replace(' /', '/').strip()
    if compact_name != metric_full_name:
        full_name_candidates.append(compact_name)

    search_terms = []
    for candidate in full_name_candidates:
        search_terms.append(candidate)
        if ' /' in candidate:
            search_terms.append(candidate.split(' /', 1)[0].strip())

    _reset_metric_selector(page, modal)
    if not _open_metric_selector(modal):
        return False
    page.wait_for_timeout(80)

    for term in search_terms:
        try:
            combobox = _get_metric_selector(modal)
            if not combobox:
                continue
            input_candidates = [
                page.locator('[role="listbox"] input:visible').last,
                combobox.locator('input:visible').last,
                page.locator('input:visible').last,
            ]
            input_box = None
            for candidate in input_candidates:
                try:
                    if candidate.count() and candidate.is_visible(timeout=500):
                        input_box = candidate
                        break
                except Exception:
                    continue
            if input_box is None:
                continue
            input_box.click(timeout=1000)
            input_box.fill('')
            input_box.type(term, delay=4)
            page.wait_for_timeout(500)
        except Exception:
            continue

        popup = None
        try:
            popup = page.locator('[role="listbox"]').last
            popup.wait_for(timeout=1200)
        except Exception:
            popup = None

        if popup is not None:
            for candidate in full_name_candidates:
                try:
                    option = popup.locator(f'[title="{candidate}"]').first
                    if option.is_visible(timeout=500):
                        option.click(timeout=3000)
                        page.wait_for_timeout(180)
                        return True
                except Exception:
                    pass
                try:
                    option = popup.get_by_text(candidate, exact=True).first
                    if option.is_visible(timeout=500):
                        option.click(timeout=3000)
                        page.wait_for_timeout(180)
                        return True
                except Exception:
                    pass
                try:
                    option = popup.get_by_text(candidate, exact=False).first
                    if option.is_visible(timeout=500):
                        option.click(timeout=3000)
                        page.wait_for_timeout(180)
                        return True
                except Exception:
                    pass
        try:
            page.keyboard.press('Enter')
            page.wait_for_timeout(150)
            if _metric_selected(modal, metric_full_name):
                return True
        except Exception:
            pass

    for candidate in full_name_candidates:
        try:
            option = page.get_by_text(candidate, exact=True).first
            if option.is_visible(timeout=1500):
                option.click(timeout=3000)
                page.wait_for_timeout(200)
                return True
        except Exception:
            continue
        try:
            option = page.get_by_text(candidate, exact=False).first
            if option.is_visible(timeout=1500):
                option.click(timeout=3000)
                page.wait_for_timeout(200)
                return True
        except Exception:
            continue
    return False


def _metric_selected(modal, metric_full_name: str) -> bool:
    full_name_candidates = [metric_full_name]
    compact_name = metric_full_name.replace('（可变现） ', '（可变现）').replace(' /', '/').strip()
    if compact_name != metric_full_name:
        full_name_candidates.append(compact_name)

    try:
        metric_title = modal.get_by_text('生效指标', exact=True).first
        container = metric_title.locator('xpath=following-sibling::div[1]').first
        text = (container.inner_text(timeout=1000) or '').replace('\xa0', ' ')
        return any(candidate in text for candidate in full_name_candidates)
    except Exception:
        return False


def _setup_dimension(page, modal, run_spec: RunSpec, markers: list[str]) -> bool:
    selection = run_spec.dimension_selections[0]
    aliases = selection.ui_aliases or [selection.dimension_name]
    current_name = modal.locator('div[role="combobox"]').first.inner_text(timeout=500).strip() if modal.locator('div[role="combobox"]').count() else ''
    normalized_current = current_name.replace(' ', '').lower()
    normalized_aliases = [alias.replace(' ', '').lower() for alias in aliases]

    if normalized_current not in normalized_aliases:
        add_button = modal.get_by_text(ADD_DIMENSION_TEXT, exact=True).first
        try:
            add_button.click(timeout=3000)
            page.wait_for_timeout(800)
            markers.append('clicked:add_dimension_split')
        except Exception:
            return False

    name_ok, selected_dimension = _select_dimension_name(page, modal, aliases)
    if not name_ok or not selected_dimension:
        return False
    markers.append(f'dimension_name:{selected_dimension}')

    value_ok, selected_value = _select_dimension_value(page, modal, selection.value)
    if not value_ok or not selected_value:
        return False
    markers.append(f'dimension_value:{selected_value}')
    return True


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


def run_stage5_metric_selection(playwright, run_spec: RunSpec, state_path: str, output_dir: str) -> BootstrapResult:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    screenshot_path = output_path / 'stage5_metric_selection.png'
    html_path = output_path / 'stage5_metric_selection.html'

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

    selected_ok, clicked_text = _open_target_group(page, run_spec)
    popup_markers = _clear_popups(page)

    modal_ok = False
    modal_markers: list[str] = []
    if selected_ok:
        modal_ok, modal_markers = _open_correct_modal(page, run_spec)

    metric_ok = False
    markers: list[str] = []
    if clicked_text:
        markers.append(f'clicked:{clicked_text}')
    markers.extend([f'popup_closed:{selector}' for selector in popup_markers])
    markers.extend([f'modal:{marker}' for marker in modal_markers])

    if modal_ok and run_spec.dimension_selections:
        modal = _find_modal(page)
        if _setup_dimension(page, modal, run_spec, markers):
            all_metrics_selected = True
            for metric in run_spec.metrics:
                metric_full_name = metric.header_aliases[0] if metric.header_aliases else metric.metric_key
                metric_selected = _select_metric(page, modal, metric_full_name)
                if metric_selected and _metric_selected(modal, metric_full_name):
                    markers.append(f'metric_selected:{metric_full_name}')
                else:
                    markers.append(f'metric_failed:{metric_full_name}')
                    all_metrics_selected = False
                    break
            if all_metrics_selected and _submit_enabled(modal):
                markers.append('submit_enabled')
                if _submit_query(modal):
                    markers.append('query_submitted')
                    metric_ok = True

    final_url = page.url
    title = page.title()
    try:
        page.screenshot(path=str(screenshot_path), full_page=True, timeout=10000)
    except Exception:
        pass
    html_path.write_text(page.content(), encoding='utf-8')
    context.close()

    return BootstrapResult(
        stage_completed='stage5_metric_selection' if metric_ok else ('stage4_dimension_setup' if modal_ok else ('stage2_group_selection' if selected_ok else 'stage1_bootstrap')),
        success=metric_ok,
        redirected_to_sso=False,
        needs_manual_login=False,
        final_url=final_url,
        title=title,
        report_ready=metric_ok,
        report_ready_markers=markers,
        run_spec=run_spec.to_dict(),
        evidence=BootstrapEvidence(
            screenshot_path=str(screenshot_path),
            html_path=str(html_path),
        ),
        error=None if metric_ok else ('Failed to configure target metric selection' if modal_ok else ('Failed to verify correct 多维分析 modal' if selected_ok else 'Failed to verify target metric-group selection')),
    )
