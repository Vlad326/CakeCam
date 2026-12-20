# Copyright 2026 Vlad Kolmogorov
# SPDX-License-Identifier: Apache-2.0

import multiprocessing as mp
from cakecam.app import App


def main() -> None:
    mp.freeze_support()
    App().run()


if __name__ == "__main__":
    main()