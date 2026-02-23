"""
RoboRagazzi — Configuration Loader
Merges settings.yaml with .env overrides.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

_ROOT = Path(__file__).parent.parent.parent  # robo/core/config.py -> robo/core -> robo -> project_root
_CONFIG_PATH = _ROOT / "config" / "settings.yaml"
_ENV_PATH = _ROOT / ".env"


def _load_yaml(path: Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


class Config:
    """
    Central configuration object. Access via get_config() singleton.

    Usage:
        from robo.core.config import get_config
        cfg = get_config()
        budget = cfg.risk.budget
        mode   = cfg.bot.mode
    """

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    def __getattr__(self, key: str) -> "Config | Any":
        if key.startswith("_"):
            raise AttributeError(key)
        val = self._data.get(key)
        if isinstance(val, dict):
            return Config(val)
        return val

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def as_dict(self) -> dict[str, Any]:
        return dict(self._data)


@lru_cache(maxsize=1)
def get_config() -> Config:
    """Load and cache configuration. Call once at startup."""
    load_dotenv(_ENV_PATH, override=False)

    data = _load_yaml(_CONFIG_PATH)

    # Allow ENV to override bot.mode
    env_mode = os.getenv("BOT_MODE")
    if env_mode:
        data.setdefault("bot", {})["mode"] = env_mode

    # Allow ENV to override log level
    env_log = os.getenv("LOG_LEVEL")
    if env_log:
        data.setdefault("logging", {})["level"] = env_log

    return Config(data)


def reload_config() -> Config:
    """Force reload (clears cache). Useful in tests."""
    get_config.cache_clear()
    return get_config()
