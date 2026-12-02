"""Smoke tests for the Anki integration layer, using a fake main window."""

from __future__ import annotations

import importlib
import logging
from typing import Any

import pytest

import anki_bully
from anki_bully.core.config import AddonConfig
from anki_bully.integration.addon import setup


class FakeAddonManager:
    def __init__(self, config: dict[str, Any] | None) -> None:
        self._config = config
        self.requested_modules: list[str] = []

    def getConfig(self, module: str) -> dict[str, Any] | None:  # noqa: N802 (Anki API name)
        self.requested_modules.append(module)
        return self._config

    def get_logger(self, module: str) -> logging.Logger:
        return logging.getLogger(f"test.{module}")


class FakeMainWindow:
    def __init__(self, config: dict[str, Any] | None) -> None:
        self.addonManager = FakeAddonManager(config)


def test_package_imports_without_anki() -> None:
    importlib.reload(anki_bully)
    assert anki_bully.__version__


def test_setup_reads_config_for_given_module(caplog: pytest.LogCaptureFixture) -> None:
    mw: Any = FakeMainWindow({"enabled": False})
    with caplog.at_level(logging.INFO):
        config = setup(mw, "anki_bully")
    assert config == AddonConfig(enabled=False)
    assert mw.addonManager.requested_modules == ["anki_bully"]
    assert "enabled=False" in caplog.text


def test_setup_logs_config_warnings(caplog: pytest.LogCaptureFixture) -> None:
    mw: Any = FakeMainWindow({"enabled": "nope"})
    with caplog.at_level(logging.WARNING):
        config = setup(mw, "anki_bully")
    assert config == AddonConfig()
    assert "'enabled' must be true or false" in caplog.text
