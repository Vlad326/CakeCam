# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""Resolve paths relative to the executable or the source root."""

from __future__ import annotations

import sys
from pathlib import Path


def app_dir() -> Path:
    """Keep settings, layout and recordings beside the executable. PyInstaller places module
    files inside _internal.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent
