# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Shared file/path helpers."""

from __future__ import annotations

import os
import re
from typing import Optional


def sanitize_filename(name: str) -> str:
    base = os.path.basename(name)
    base = re.sub(r'[\\\\/:*?"<>|]+', "_", base)
    return base[:200] if len(base) > 200 else base


def parse_al0_code(value: str) -> Optional[str]:
    if not value:
        return None
    name = os.path.basename(value)
    base = name.split("_", 1)[0]
    if base.startswith("AL0-"):
        return base
    match = re.search(r"(AL0-[A-Z0-9]+)", name, flags=re.I)
    if match:
        return match.group(1).upper()
    return None
