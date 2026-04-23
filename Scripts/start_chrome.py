#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Start Chrome with remote debugging enabled on port 9222."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Optional


def _find_chrome_path() -> Optional[str]:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        candidates.append(os.path.join(local_appdata, "Google", "Chrome", "Application", "chrome.exe"))
    for path in candidates:
        if os.path.exists(path):
            return path
    for cmd in ("chrome.exe", "chrome"):
        found = shutil.which(cmd)
        if found:
            return found
    return None


def main() -> int:
    chrome_path = _find_chrome_path()
    if not chrome_path:
        print("ERROR: Chrome not found. Please install Chrome or add it to PATH.", file=sys.stderr)
        return 1

    user_data_dir = r"C:\tmp\chrome-debug"
    args = [
        chrome_path,
        "--remote-debugging-port=9222",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    try:
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        print(f"ERROR: Failed to start Chrome: {exc}", file=sys.stderr)
        return 1

    print("Chrome started with remote debugging on port 9222.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
