# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0
import ctypes
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "startup.log"

sys._cakecam_cpu_only = (ROOT / "runtime" / "cpu-only").is_file()

if __name__ == "__main__":
    try:
        from main import main
        main()
    except Exception:
        LOG.write_text(traceback.format_exc(), encoding="utf-8")
        ctypes.windll.user32.MessageBoxW(None, f"CakeCam could not start. See {LOG}", "CakeCam", 16)
