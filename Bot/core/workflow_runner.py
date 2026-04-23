# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Workflow resume helpers."""

from __future__ import annotations

import threading

from ..agl.booking_flow import run_booking_with_confirmation
from ..email import resume_after_attachments, start_email_polling
from .state import list_active_workflows


def _start_booking_thread(workflow_id: str, logger) -> None:
    thread = threading.Thread(
        target=run_booking_with_confirmation,
        args=(workflow_id, logger),
        daemon=True,
    )
    thread.start()


def resume_pending_workflows(logger) -> None:
    workflows = list_active_workflows()
    for workflow in workflows:
        workflow_id = workflow.get("workflow_id")
        if not workflow_id:
            continue
        stage = workflow.get("stage") or ""
        session_webhook = workflow.get("session_webhook")
        if not session_webhook:
            continue
        if stage in (
            "created",
            "received_excel",
            "booking_in_progress",
            "booking_pending_confirm",
            "booking_confirmed",
            "booking_timeout",
            "booking_failed",
            "booking_cancelled",
        ):
            _start_booking_thread(workflow_id, logger)
            continue
        if stage in ("booking_submitted", "email_polling"):
            email_info = workflow.get("email") or {}
            target_dir = email_info.get("target_dir") or workflow.get("folder_path")
            if target_dir:
                start_email_polling(workflow_id, session_webhook, target_dir, logger=logger)
            continue
        if stage in (
            "attachments_downloaded",
            "pickup_filled",
            "reply_pending_confirm",
            "reply_sent",
            "lingxing_done",
            "group_notified",
        ):
            if stage == "pickup_filled":
                email_info = workflow.get("email") or {}
                if not email_info.get("reply_info"):
                    continue
            resume_after_attachments(workflow_id, session_webhook, logger)
