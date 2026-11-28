"""Device configuration (per machine, never in the cloud folder).

Stored in ~/.syllaai/config.json. Holds only paths and the Canvas address –
the token itself stays in its own file on this device (rule: passwords/tokens
only on the device).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field
from pathlib import Path

import os as _os

# SYLLAAI_HOME: separate device config (tests, several users on one machine)
CONFIG_DIR = Path(_os.environ.get("SYLLAAI_HOME") or (Path.home() / ".syllaai"))
CONFIG_FILE = CONFIG_DIR / "config.json"


@dataclass
class DeviceConfig:
    canvas_url: str = ""            # e.g. https://lsb.instructure.com
    token_file: str = ""            # path to a file containing the Canvas token (device only)
    data_dir: str = ""              # the SyllaAI/ folder (user's cloud: iCloud or OneDrive)
    language: str = "en"            # language the user writes in (de, en, ...)
    extra: dict = field(default_factory=dict)

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir)

    def token(self) -> str:
        p = Path(self.token_file).expanduser()
        if not p.is_file():
            raise FileNotFoundError(f"Canvas token file not found: {p}")
        return p.read_text(encoding="utf-8").strip()


def load() -> DeviceConfig | None:
    if not CONFIG_FILE.is_file():
        return None
    data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    return DeviceConfig(**data)


def save(cfg: DeviceConfig) -> Path:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(asdict(cfg), indent=2, ensure_ascii=False), encoding="utf-8")
    return CONFIG_FILE
