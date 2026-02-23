"""
Tests for core/config.py
"""
import os
import tempfile
import textwrap
from pathlib import Path

import pytest

from robo.core.config import Config, reload_config


def _write_yaml(content: str) -> Path:
    f = tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False)
    f.write(textwrap.dedent(content))
    f.close()
    return Path(f.name)


class TestConfig:
    def test_attribute_access(self):
        cfg = Config({"bot": {"name": "Test", "mode": "paper"}, "risk": {"budget": 500.0}})
        assert cfg.bot.name == "Test"
        assert cfg.bot.mode == "paper"
        assert cfg.risk.budget == 500.0

    def test_missing_key_returns_none(self):
        cfg = Config({"bot": {"mode": "paper"}})
        assert cfg.bot.nonexistent is None

    def test_get_with_default(self):
        cfg = Config({"risk": {}})
        assert cfg.risk.get("budget", 100.0) == 100.0

    def test_nested_dict_returns_config_instance(self):
        cfg = Config({"a": {"b": {"c": 42}}})
        assert isinstance(cfg.a, Config)
        assert isinstance(cfg.a.b, Config)
        assert cfg.a.b.c == 42

    def test_scalar_returned_directly(self):
        cfg = Config({"value": 3.14})
        assert cfg.value == 3.14

    def test_as_dict(self):
        data = {"x": 1, "y": 2}
        cfg = Config(data)
        assert cfg.as_dict() == data

    def test_reload_config_clears_cache(self, monkeypatch, tmp_path):
        yaml_content = "bot:\n  mode: paper\n  version: '0.1.0'\n  name: Test\nlogging:\n  level: INFO\n  json_format: false\n  file: null\nrisk:\n  budget: 100\n  max_risk_per_trade_pct: 1.0\n  max_open_positions: 3\nmarket_data:\n  timeframes: ['5m']\n  candle_history_limit: 100\nexchanges:\n  bybit:\n    enabled: true\n    market_type: linear\nstrategies: {}\nexecution:\n  entry_dist_pct:\n    entry_50: 0.2\n    entry_618: 0.4\n    entry_705: 0.4\n  partial_exit_pct: 0.7\n  final_target_rr: 3.0\n  order_timeout_5m_candles: 48\nmss:\n  swing_lookback: 5\n  timeframe: '5m'\n"
        yaml_file = tmp_path / "settings.yaml"
        yaml_file.write_text(yaml_content)

        import robo.core.config as cfg_module
        monkeypatch.setattr(cfg_module, "_CONFIG_PATH", yaml_file)
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")

        cfg = reload_config()
        assert cfg.bot.mode == "paper"
