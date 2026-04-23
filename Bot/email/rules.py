# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Rules for matching inbound email attachments."""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlparse


SUBJECT_KEYWORDS = (
    "进仓通知",
)

ATTACHMENT_KEYWORDS = {
    "进仓通知单": "inbound_notice",
}

VALID_EXTENSIONS = (
    ".pdf",
    ".xls",
    ".xlsx",
    ".xlsm",
)

SECURE_ATTACH_HOST_SUFFIX = "secure-attach.amazon.com"


def normalize_text(value: str) -> str:
    text = str(value or "").strip()
    text = text.replace("\u00A0", " ")
    text = re.sub(r"\s+", "", text)
    return text


def is_candidate_subject(subject: str) -> bool:
    if not subject:
        return False
    for keyword in SUBJECT_KEYWORDS:
        if keyword in subject:
            return True
    return False


def match_attachment(filename: str) -> Optional[str]:
    if not filename:
        return None
    normalized = normalize_text(filename)
    for keyword, tag in ATTACHMENT_KEYWORDS.items():
        if keyword in normalized:
            return tag
    return None


def has_valid_extension(filename: str) -> bool:
    if not filename:
        return False
    lower = filename.lower()
    return any(lower.endswith(ext) for ext in VALID_EXTENSIONS)


def is_secure_attach_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    return host.endswith(SECURE_ATTACH_HOST_SUFFIX)
