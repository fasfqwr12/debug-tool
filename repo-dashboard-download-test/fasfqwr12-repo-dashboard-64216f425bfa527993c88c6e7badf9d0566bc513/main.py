#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""repo-dashboard 启动入口: python main.py"""

import sys

from backend.server import run

if __name__ == "__main__":
    run(open_browser="--no-browser" not in sys.argv)
