# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Booking flow with screenshot + confirmation."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import agl_web
from .. import config
from ..core.approval import PendingApproval, clear_pending
from ..core.state import get_last_shipment, set_shipment_id
from ..dingtalk.dingtalk_api import send_session_markdown, send_session_text, upload_media
from ..email import start_email_polling

_common_path = Path(__file__).resolve().parents[3] / "Common"
if str(_common_path) not in sys.path:
    sys.path.insert(0, str(_common_path))

from Web_Library.base_driver import BrowserDriver
from Web_Library import config as web_config


def _create_screenshot_dir(name: str = None) -> str:
    from datetime import datetime

    if not name:
        name = datetime.now().strftime("%Y%m%d-%H%M%S")
        
    base_dir = config.SCREENSHOTS_DIR
    target = os.path.join(base_dir, name)
    os.makedirs(target, exist_ok=True)
    return target


def run_booking_with_confirmation(pending: PendingApproval, logger) -> None:
    pending_cleared = False
    try:
        payload = agl_web.get_booking_payload(pending.user_id)
        if not payload:
            send_session_text(pending.session_webhook, "❌ 未找到装箱信息汇总，请先上传发货单Excel完成汇总。")
            return

        # Get registration code for folder name
        last_shipment = get_last_shipment(pending.user_id)
        reg_code = last_shipment.get("code") if last_shipment else None
        
        screenshot_dir = _create_screenshot_dir(reg_code)
        page1_path = os.path.join(screenshot_dir, "Shipment_details.png")
        page3_path = os.path.join(screenshot_dir, "Complete_booking.png")
        pending.screenshot_path = page3_path

        account = config.AGL_USERNAME
        password = config.AGL_PASSWORD
        if not account or not password:
            send_session_text(pending.session_webhook, "❌ 缺少 Agl 账号配置，请联系管理员。")
            return

        web_config.AUTO_START_CDP = config.AGL_AUTO_START_CDP
        if config.AGL_CHROME_USER_DATA_DIR:
            web_config.CHROME_USER_DATA_DIR = config.AGL_CHROME_USER_DATA_DIR
        if config.AGL_CDP_ENDPOINT:
            web_config.CDP_ENDPOINT = config.AGL_CDP_ENDPOINT

        driver = BrowserDriver(
            headless=config.AGL_HEADLESS,
            use_cdp=config.AGL_USE_CDP,
            cdp_endpoint=config.AGL_CDP_ENDPOINT,
            cdp_timeout_sec=config.AGL_CDP_START_TIMEOUT_SEC,
        )

        with driver.session() as page:
            if not config.AGL_HEADLESS:
                driver.maximize_window(page)

            try:
                agl_web.open_agl_page(page, account=account, password=password)
                agl_web.fill_draft_fields(
                    page,
                    payload["volume"],
                    payload["weight"],
                    ready_date=payload.get("ready_date"),
                )
                agl_web.take_full_page_screenshot_zoom(page, page1_path)

                agl_web.search_and_book(page)
                agl_web.fill_complete_booking(page, payload, submit=False)
                agl_web.take_full_page_screenshot_expanded(page, page3_path)

                media_id_1 = upload_media(page1_path, media_type="image")
                media_id_3 = upload_media(page3_path, media_type="image")
                confirm_text = (
                    "请核对信息后回复：确认提交\n\n"
                    "如需取消，回复：取消提交\n\n"
                    f"【第一个页面】\n![AGL订舱页面1]({media_id_1})\n\n"
                    f"【第三个页面】\n![AGL订舱页面3]({media_id_3})"
                )
                send_session_markdown(pending.session_webhook, "AGL订舱确认", confirm_text)

                if not pending.event.wait(timeout=config.AGL_CONFIRM_TIMEOUT_SEC):
                    send_session_text(pending.session_webhook, "❌ 超时未确认，已取消提交。")
                    return

                if pending.action == "cancel":
                    send_session_text(pending.session_webhook, "✅ 已取消提交。")
                    return

                agl_web.submit_booking(page)

                # 获取预订单号
                invoice_code = str(payload.get("invoice_code", ""))
                shipment_id = agl_web.query_shipment_id(page, invoice_code)
                if shipment_id:
                    set_shipment_id(pending.user_id, shipment_id)
                    send_session_text(pending.session_webhook, f"✅ 已提交，预订单号 (Shipment ID)：{shipment_id}")
                else:
                    send_session_text(
                        pending.session_webhook,
                        "❌ 未能自动获取到预订单号，请手动输入（格式：AL0-XXXXXX），或输入“取消提交”停止流程。"
                    )
                    # 等待人工输入单号或取消信号
                    if not pending.manual_shipment_id_event.wait(timeout=config.AGL_CONFIRM_TIMEOUT_SEC):
                        send_session_text(pending.session_webhook, "⏱️ 等待人工输入单号超时，已停止。")
                        return

                    if pending.action == "cancel":
                        send_session_text(pending.session_webhook, "✅ 已手动取消流程。")
                        return

                    shipment_id = pending.manual_shipment_id
                    if not shipment_id:
                        send_session_text(pending.session_webhook, "❌ 未能获取到有效的预订单号。")
                        return

                    set_shipment_id(pending.user_id, shipment_id)
                    send_session_text(pending.session_webhook, f"✅ 已关联手动输入的单号：{shipment_id}")

                _start_email_polling(pending, logger)
            except Exception as exc:
                logger.error(f"订舱自动化失败: {exc}", exc_info=True)
                try:
                    send_session_text(pending.session_webhook, f"❌ 订舱自动化失败: {exc}")
                except Exception:
                    pass
                if not config.AGL_HEADLESS:
                    try:
                        send_session_text(pending.session_webhook, "⚠️ 发生错误，浏览器已保持打开，处理完请手动关闭。")
                    except Exception:
                        pass
                    try:
                        clear_pending(pending.pending_id)
                        pending_cleared = True
                        page.wait_for_timeout(24 * 60 * 60 * 1000)
                    except Exception:
                        pass
                return
    finally:
        if not pending_cleared:
            clear_pending(pending.pending_id)


def _start_email_polling(pending: PendingApproval, logger) -> None:
    if not config.IMAP_HOST or not config.IMAP_USER or not config.IMAP_PASS:
        send_session_text(
            pending.session_webhook,
            "⚠️ 未配置 IMAP 邮箱信息，无法自动下载进仓通知单/提货信息表。",
        )
        return
    last_shipment = get_last_shipment(pending.user_id)
    folder_path = last_shipment.get("folder_path") if last_shipment else None
    if not folder_path:
        send_session_text(
            pending.session_webhook,
            "⚠️ 未找到本次登记编号文件夹，无法保存邮件附件。",
        )
        return
    started = start_email_polling(pending.pending_id, pending.session_webhook, folder_path, pending.user_id, logger=logger)
    if not started:
        send_session_text(
            pending.session_webhook,
            "⚠️ 邮箱轮询已在进行中或缺少会话信息。",
        )
