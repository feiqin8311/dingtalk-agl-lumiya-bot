# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Generic in-memory approval tracker for simple confirm/cancel flows."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class PendingAction:
    pending_id: str
    session_webhook: str
    created_at: float = field(default_factory=time.time)
    event: threading.Event = field(default_factory=threading.Event)
    action: str = "pending"  # pending | confirm | cancel


class PendingActionStore:
    def __init__(self) -> None:
        self._pending: Dict[str, PendingAction] = {}
        self._lock = threading.Lock()

    def create(self, pending_id: str, session_webhook: str) -> PendingAction:
        with self._lock:
            if pending_id in self._pending:
                return self._pending[pending_id]
            pending = PendingAction(pending_id=pending_id, session_webhook=session_webhook)
            self._pending[pending_id] = pending
            return pending

    def get(self, pending_id: str) -> Optional[PendingAction]:
        with self._lock:
            return self._pending.get(pending_id)

    def exists(self, pending_id: str) -> bool:
        with self._lock:
            return pending_id in self._pending

    def confirm(self, pending_id: str) -> bool:
        with self._lock:
            pending = self._pending.get(pending_id)
            if not pending:
                return False
            pending.action = "confirm"
            pending.event.set()
            return True

    def cancel(self, pending_id: str) -> bool:
        with self._lock:
            pending = self._pending.get(pending_id)
            if not pending:
                return False
            pending.action = "cancel"
            pending.event.set()
            return True

    def clear(self, pending_id: str) -> None:
        with self._lock:
            self._pending.pop(pending_id, None)


EMAIL_REVIEW_STORE = PendingActionStore()
REPLY_REVIEW_STORE = PendingActionStore()
