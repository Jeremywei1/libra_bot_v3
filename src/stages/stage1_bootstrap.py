from __future__ import annotations

from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from browser.session import SessionBootstrapError, launch_persistent_context
from models import BootstrapEvidence, BootstrapResult, RunSpec


REPORT_READY_SELECTORS = [
    'input[placeholder*="请搜索"]',
    'input[placeholder*="搜索"]',
    '#app main',
]


def run_stage1_bootstrap(playwright, run_spec: RunSpec, state_path: str, output_dir: str) -> BootstrapResult:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    screenshot_path = output_path / "bootstrap_latest.png"
    html_path = output_path / "bootstrap_latest.html"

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
    title = page.title()
    redirected_to_sso = "sso.tiktok-intl.com" in final_url.lower()

    report_ready_markers = []
    for selector in REPORT_READY_SELECTORS:
        try:
            if page.locator(selector).first.is_visible(timeout=2000):
                report_ready_markers.append(selector)
        except Exception:
            continue

    report_ready = (not redirected_to_sso) and bool(report_ready_markers)

    page.screenshot(path=str(screenshot_path), full_page=True)
    html_path.write_text(page.content(), encoding="utf-8")

    result = BootstrapResult(
        stage_completed="stage1_bootstrap" if report_ready else "stage0_config_resolved",
        success=report_ready,
        redirected_to_sso=redirected_to_sso,
        needs_manual_login=redirected_to_sso,
        final_url=final_url,
        title=title,
        report_ready=report_ready,
        report_ready_markers=report_ready_markers,
        run_spec=run_spec.to_dict(),
        evidence=BootstrapEvidence(
            screenshot_path=str(screenshot_path),
            html_path=str(html_path),
        ),
        error=None if report_ready else "Libra report page not ready" if not redirected_to_sso else "Redirected to SSO",
    )
    context.close()
    return result
