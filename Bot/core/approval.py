# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""In-memory approval tracker for booking submission."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class PendingApproval:
    pending_id: str
    session_webhook: str
    user_id: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    event: threading.Event = field(default_factory=threading.Event)
    action: str = "pending"  # pending | confirm | cancel
    screenshot_path: str | None = None
    manual_shipment_id: str | None = None
    manual_shipment_id_event: threading.Event = field(default_factory=threading.Event)


_PENDING: Dict[str, PendingApproval] = {}
_LOCK = threading.Lock()


def create_pending(
    pending_id: str,
    session_webhook: str,
    user_id: Optional[str] = None,
) -> PendingApproval:
    with _LOCK:
        if pending_id in _PENDING:
            pending = _PENDING[pending_id]
            if user_id and not pending.user_id:
                pending.user_id = user_id
            return pending
        pending = PendingApproval(
            pending_id=pending_id,
            session_webhook=session_webhook,
            user_id=user_id,
        )
        _PENDING[pending_id] = pending
        return pending


def get_pending(pending_id: str) -> Optional[PendingApproval]:
    with _LOCK:
        return _PENDING.get(pending_id)


def confirm_pending(pending_id: str) -> bool:
    with _LOCK:
        pending = _PENDING.get(pending_id)
        if not pending:
            return False
        pending.action = "confirm"
        pending.event.set()
        return True


def cancel_pending(pending_id: str) -> bool:
    with _LOCK:
        pending = _PENDING.get(pending_id)
        if not pending:
            return False
        pending.action = "cancel"
        pending.event.set()
        return True


def clear_pending(pending_id: str) -> None:
    with _LOCK:
        _PENDING.pop(pending_id, None)
