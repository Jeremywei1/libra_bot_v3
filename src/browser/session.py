from __future__ import annotations

from pathlib import Path

from playwright.sync_api import BrowserContext, Playwright


class SessionBootstrapError(Exception):
    pass


def launch_persistent_context(playwright: Playwright, state_path: str | Path) -> BrowserContext:
    state_file = Path(state_path)
    if not state_file.exists():
        raise SessionBootstrapError(f"Storage state file not found: {state_file}")

    browser = playwright.chromium.launch(headless=False)
    context = browser.new_context(storage_state=str(state_file), viewport={"width": 1600, "height": 1000})
    return context
