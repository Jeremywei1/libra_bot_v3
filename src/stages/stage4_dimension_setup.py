from __future__ import annotations

from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from browser.session import SessionBootstrapError, launch_persistent_context
from models import BootstrapEvidence, BootstrapResult, RunSpec
from stages.stage3_modal_entry import _clear_popups, _open_correct_modal, _open_target_group

MODAL_BUTTON_TEXT = "添加维度拆分"
SUBMIT_BUTTON_TEXT = "多维分析"


def _record_version_filter_state(markers: list[str], label: str, state: str) -> None:
    if state:
        markers.append(f"version_filter_{label}:{state}")


def _find_modal(page):
    return page.locator('[role="dialog"]').last


def _open_dimension_name_dropdown(modal):
    combos = modal.locator('div[role="combobox"]')
    count = combos.count()
    for idx in range(count):
        combo = combos.nth(idx)
        try:
            html = combo.inner_html(timeout=500)
        except Exception:
            html = ""
        if 'placeholder="维度名称"' in html or '维度名称' in html:
            combo.click(timeout=3000)
            return True
    return False


def _current_dimension_name(modal) -> str:
    try:
        combos = modal.locator('div[role="combobox"]')
        count = combos.count()
        for idx in range(count):
            combo = combos.nth(idx)
            text = (combo.inner_text(timeout=300) or '').strip()
            if text and '维度' not in text and '请选择' not in text:
                return text
    except Exception:
        pass
    return ''



def _select_dimension_name(page, modal, aliases: list[str]) -> tuple[bool, str | None]:
    current_name = _current_dimension_name(modal)
    normalized_current = current_name.replace(' ', '').lower()
    for alias in aliases:
        if alias.replace(' ', '').lower() == normalized_current:
            return True, current_name or alias

    if not _open_dimension_name_dropdown(modal):
        return False, None
    page.wait_for_timeout(500)

    popup = page.locator('[role="listbox"]').last
    try:
        popup_text = popup.inner_text(timeout=1000)
    except Exception:
        popup_text = ""

    for alias in aliases:
        option = popup.get_by_text(alias, exact=True).first
        try:
            if option.is_visible(timeout=1000):
                option.click(timeout=3000)
                return True, alias
        except Exception:
            continue

    for alias in aliases:
        option = popup.get_by_text(alias).first
        try:
            if option.is_visible(timeout=1000):
                option.click(timeout=3000)
                return True, alias
        except Exception:
            continue

    if 'region' in popup_text:
        option = popup.get_by_text('region').first
        try:
            if option.is_visible(timeout=1000):
                option.click(timeout=3000)
                return True, 'region'
        except Exception:
            pass
    return False, None


def _find_dimension_value_input(page, modal):
    input_candidates = [
        modal.locator('input[placeholder*="维度值"]:visible').last,
        modal.locator('input[placeholder*="可批量输入"]:visible').last,
        modal.locator('input[placeholder*="请输入"]:visible').last,
        modal.locator('input:visible').last,
        page.locator('[role="dialog"] input:visible').last,
        page.locator('input:visible').last,
    ]
    for candidate in input_candidates:
        try:
            if candidate.count():
                return candidate
        except Exception:
            continue
    return None



def _activate_dimension_value_input(page, modal):
    input_box = _find_dimension_value_input(page, modal)
    if input_box is not None:
        try:
            input_box.click(timeout=3000)
            return input_box
        except Exception:
            pass

    combos = modal.locator('div[role="combobox"]')
    count = combos.count()
    for idx in range(count - 1, -1, -1):
        combo = combos.nth(idx)
        try:
            html = combo.inner_html(timeout=500)
        except Exception:
            html = ""
        if '可批量输入' in html or '请选择维度值' in html or '维度值' in html:
            try:
                combo.click(timeout=3000)
                page.wait_for_timeout(120)
                input_box = _find_dimension_value_input(page, modal)
                if input_box is not None:
                    return input_box
            except Exception:
                continue

    triggers = [
        modal.get_by_text('可批量输入', exact=False).first,
        modal.get_by_text('请选择维度值', exact=False).first,
        modal.get_by_text('维度值', exact=False).first,
    ]
    for trigger in triggers:
        try:
            if trigger.is_visible(timeout=500):
                trigger.click(timeout=3000)
                page.wait_for_timeout(300)
                input_box = _find_dimension_value_input(page, modal)
                if input_box is not None:
                    return input_box
        except Exception:
            continue
    return None



def _select_dimension_value(page, modal, value: str) -> tuple[bool, str | None]:
    input_box = _activate_dimension_value_input(page, modal)
    if input_box is None:
        return False, None

    try:
        input_box.type(value, delay=40)
        page.wait_for_timeout(700)
    except Exception:
        try:
            input_box.fill(value)
            page.wait_for_timeout(700)
        except Exception:
            return False, None

    option_candidates = [
        page.locator('[role="listbox"] [title="%s"]' % value).first,
        page.locator('[role="listbox"] [label="%s"]' % value).first,
        page.locator('[role="listbox"] [aria-label="%s"]' % value).first,
        page.locator('[role="listbox"]').last.get_by_text(value, exact=True).first,
        page.get_by_role('option', name=value, exact=True).first,
        page.get_by_text(value, exact=True).first,
    ]
    for option in option_candidates:
        try:
            if option.is_visible(timeout=2000):
                option.click(timeout=3000)
                return True, value
        except Exception:
            continue
    return False, None


def _submit_enabled(modal) -> bool:
    buttons = modal.locator('button:has-text("多维分析")')
    count = buttons.count()
    for idx in range(count):
        button = buttons.nth(idx)
        try:
            disabled = button.is_disabled()
        except Exception:
            disabled = True
        if not disabled:
            return True
    return False


def run_stage4_dimension_setup(playwright, run_spec: RunSpec, state_path: str, output_dir: str) -> BootstrapResult:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    screenshot_path = output_path / "stage4_dimension_setup.png"
    html_path = output_path / "stage4_dimension_setup.html"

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

    dimension_ok = False
    markers: list[str] = []
    selected_dimension = None
    selected_value = None
    submit_ready = False

    if clicked_text:
        markers.append(f"clicked:{clicked_text}")
    markers.extend([f"popup_closed:{selector}" for selector in popup_markers])
    markers.extend([f"modal:{marker}" for marker in modal_markers])

    if modal_ok and run_spec.dimension_selections:
        modal = _find_modal(page)
        selection = run_spec.dimension_selections[0]
        name_ok, selected_dimension = _select_dimension_name(page, modal, selection.ui_aliases or [selection.dimension_name])
        if name_ok and selected_dimension:
            markers.append(f"dimension_name:{selected_dimension}")
            value_ok, selected_value = _select_dimension_value(page, modal, selection.value)
            if value_ok and selected_value:
                markers.append(f"dimension_value:{selected_value}")
                submit_ready = _submit_enabled(modal)
                if submit_ready:
                    markers.append("submit_enabled")
                dimension_ok = submit_ready

    final_url = page.url
    title = page.title()
    page.screenshot(path=str(screenshot_path), full_page=True)
    html_path.write_text(page.content(), encoding="utf-8")
    context.close()

    return BootstrapResult(
        stage_completed="stage4_dimension_setup" if dimension_ok else ("stage3_modal_entry" if modal_ok else ("stage2_group_selection" if selected_ok else "stage1_bootstrap")),
        success=dimension_ok,
        redirected_to_sso=False,
        needs_manual_login=False,
        final_url=final_url,
        title=title,
        report_ready=dimension_ok,
        report_ready_markers=markers,
        run_spec=run_spec.to_dict(),
        evidence=BootstrapEvidence(
            screenshot_path=str(screenshot_path),
            html_path=str(html_path),
        ),
        error=None if dimension_ok else ("Failed to configure target dimension" if modal_ok else ("Failed to verify correct 多维分析 modal" if selected_ok else "Failed to verify target metric-group selection")),
    )
