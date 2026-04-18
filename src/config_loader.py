from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class ConfigError(Exception):
    pass


class ConfigLoader:
    def __init__(self, playbook_path: str | Path) -> None:
        self.playbook_path = Path(playbook_path)

    def load(self) -> dict[str, Any]:
        if not self.playbook_path.exists():
            raise ConfigError(f"Playbook file not found: {self.playbook_path}")
        with self.playbook_path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
