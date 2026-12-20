# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

"""PyInstaller runs this hook before importing CakeCam in CPU Only builds."""

import sys

sys._cakecam_cpu_only = True
