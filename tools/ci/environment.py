"""Print the CI machine's platform, Qt versions and audio outputs (for diagnosing failures)."""

from __future__ import annotations

import platform
import sys

from aqt.qt import PYQT_VERSION_STR, QT_VERSION_STR, QCoreApplication

print(platform.platform(), sys.version.split()[0], "Qt", QT_VERSION_STR, "PyQt", PYQT_VERSION_STR)
try:
    from PyQt6.QtMultimedia import QMediaDevices
except ImportError as exc:
    print("Qt Multimedia unavailable:", exc)
else:
    app = QCoreApplication([])  # Qt Multimedia needs one
    print("Audio outputs:", len(QMediaDevices.audioOutputs()))
