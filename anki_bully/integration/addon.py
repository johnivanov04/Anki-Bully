"""Wires the add-on into a running Anki instance.

``aqt`` is imported for type checking only. At runtime the main window is
passed in by the entry point, which keeps this module importable (and
testable with a fake main window) outside Anki.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ..core.config import AddonConfig, parse_config

if TYPE_CHECKING:
    from aqt.main import AnkiQt


def setup(mw: AnkiQt, module: str) -> AddonConfig:
    """Load and validate configuration, then log the add-on's state.

    Phase 0 registers no hooks; later phases attach reviewer hooks here.
    """
    logger = mw.addonManager.get_logger(module)
    result = parse_config(mw.addonManager.getConfig(module))
    for warning in result.warnings:
        logger.warning(warning)
    logger.info("Anki Bully loaded (enabled=%s).", result.config.enabled)
    return result.config
