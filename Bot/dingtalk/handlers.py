# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Message handlers for Agl DingTalk bot."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timedelta
from typing import Optional

import dingtalk_stream
from dingtalk_stream import AckMessage

from .. import config
from ..agl.booking_flow import run_booking_with_confirmation
from ..core.approval import cancel_pending, clear_pending, confirm_pending, create_pending, get_pending
from ..core.file_utils import sanitize_filename
from ..core.pending_action import EMAIL_REVIEW_STORE, REPLY_REVIEW_STORE
from ..core.packing import summarize_packing_info
from ..core.packing_detail import extract_first_value as extract_packing_first_value
from ..core.shipment import extract_shipment_no
from ..core.state import (
    clear_pending_excel,
    clear_pending_ready_date,
    get_pending_excel,
    get_pending_ready_date,
    get_pickup_arrival_date,
    get_last_shipment,
    get_last_session_webhook,
    set_pending_ready_date,
    set_pickup_arrival_date,
    set_last_session_webhook,
    set_last_shipment,
    set_shipment_id,
    update_last_shipment_summary,
)
from ..core.storage import create_next_entry
from ..email import is_email_polling_active, start_email_polling, stop_email_polling
from .dingtalk_api import download_file_by_code


class AglBotHandler(dingtalk_stream.ChatbotHandler):
    """Handle text messages and create Agl booking entries."""

    def __init__(
        self,
        logger: Optional[logging.Logger] = None,
        excel_path: Optional[str] = None,
        sheet_name: Optional[str] = None,
        base_dir: Optional[str] = None,
        remark: Optional[str] = None,
    ):
        super(dingtalk_stream.ChatbotHandler, self).__init__()
        self.logger = logger or logging.getLogger(__name__)
        self.excel_path = excel_path or config.REGISTER_EXCEL_PATH
        self.sheet_name = sheet_name or config.REGISTER_SHEET
        self.base_dir = base_dir or config.FOLDER_BASE_DIR
        self.remark = remark or config.DEFAULT_REMARK

    async def process(self, callback: dingtalk_stream.CallbackMessage):
        try:
            incoming_message = dingtalk_stream.ChatbotMessage.from_dict(callback.data)
            msg_type = incoming_message.message_type
            sender_id = getattr(incoming_message, 'sender_id', None)
            sender_staff_id = getattr(incoming_message, 'sender_staff_id', None) or getattr(incoming_message, 'senderStaffId', None)
            sender_user_id = sender_staff_id or sender_id
            self.logger.info("收到消息: type=%s sender=%s", msg_type, sender_user_id)

            if msg_type == 'text':
                await self._handle_text_message(incoming_message, callback.data)
            elif msg_type == 'file':
                await self._handle_file_message(incoming_message, callback.data)
            else:
                self._send_text_reply(f"暂不支持的消息类型: {msg_type}", incoming_message)
            return AckMessage.STATUS_OK, 'OK'
        except Exception as exc:
            self.logger.error(f"处理消息失败: {exc}", exc_info=True)
            try:
                self._send_text_reply(f"❌ 处理消息失败: {exc}", incoming_message)
            except Exception:
                pass
            return AckMessage.STATUS_OK, 'ERROR'

    async def _handle_text_message(self, incoming_message, raw_data):
        sender_id = getattr(incoming_message, 'sender_id', None)
        sender_staff_id = getattr(incoming_message, 'sender_staff_id', None) or getattr(incoming_message, 'senderStaffId', None)
        sender_user_id = sender_staff_id or sender_id
        session_webhook = self._extract_session_webhook(incoming_message, raw_data)
        if session_webhook and session_webhook != get_last_session_webhook(sender_user_id):
            set_last_session_webhook(session_webhook, user_id=sender_user_id)

        if not self._is_allowed_user(sender_user_id):
            self._send_text_reply("❌ 您没有权限使用该机器人，请联系管理员。", incoming_message)
            return

        text_content = self._extract_text_content(incoming_message)
        if not text_content:
            self._send_text_reply("请直接上传发货单Excel。", incoming_message)
            return
        self.logger.info("文本内容: %s", text_content)

        if self._handle_continue_review_response(text_content, incoming_message, raw_data, sender_user_id):
            return

        if self._handle_ready_date_response(text_content, incoming_message, raw_data, sender_user_id):
            return

        if await self._handle_command(text_content, incoming_message, raw_data, sender_user_id):
            return

        # 严格处理预订单号 (AL0-XXXXXX)
        if text_content.upper().startswith("AL0-"):
            pending_id = self._extract_conversation_id(incoming_message, raw_data) or sender_user_id
            from ..core.approval import get_pending, clear_pending
            
            shipment_id = text_content.strip().upper()
            pending = get_pending(pending_id)
            
            # 情况1：正在等待订舱确认后的单号输入 (pending)
            if pending and pending.action == "pending":
                pending.manual_shipment_id = shipment_id
                pending.manual_shipment_id_event.set()
                self._send_text_reply(f"✅ 已接收预订单号：{pending.manual_shipment_id}，正在继续流程...", incoming_message)
                return
                
            # 情况2：正在等待手动启动后半段的单号输入 (wait_shipment_id)
            if pending and pending.action == "wait_shipment_id":
                last = get_last_shipment(sender_user_id) or {}
                folder_path = last.get("folder_path")
                if not folder_path:
                    self._send_text_reply("❌ 未找到发货单登记记录，请先上传 Excel。", incoming_message)
                    clear_pending(pending_id)
                    return
                
                set_shipment_id(sender_user_id, shipment_id)
                session_webhook = pending.session_webhook
                
                if is_email_polling_active(pending_id):
                    self._send_text_reply("⚠️ 邮箱轮询已在运行中。", incoming_message)
                    clear_pending(pending_id)
                    return
                    
                started = start_email_polling(pending_id, session_webhook, folder_path, sender_user_id, logger=self.logger)
                if started:
                    self._send_text_reply(f"✅ 已关联单号 {shipment_id}，启动邮箱轮询...", incoming_message)
                else:
                    self._send_text_reply("⚠️ 流程启动失败。", incoming_message)
                
                clear_pending(pending_id)
                return

            # 如果不是以上两种情况（即没有任何主动索要单号的动作），则无视该单号，按普通消息处理
            pass
        self._send_text_reply("当前流程仅支持上传发货单Excel，请直接上传。", incoming_message)
        return

    async def _handle_file_message(self, incoming_message, raw_data):
        sender_id = getattr(incoming_message, 'sender_id', None)
        sender_staff_id = getattr(incoming_message, 'sender_staff_id', None) or getattr(incoming_message, 'senderStaffId', None)
        sender_user_id = sender_staff_id or sender_id
        session_webhook = self._extract_session_webhook(incoming_message, raw_data)
        if session_webhook and session_webhook != get_last_session_webhook(sender_user_id):
            set_last_session_webhook(session_webhook, user_id=sender_user_id)

        if not self._is_allowed_user(sender_user_id):
            self._send_text_reply("❌ 您没有权限使用该机器人，请联系管理员。", incoming_message)
            return

        if not sender_user_id:
            self._send_text_reply("无法识别发送人，请重新发送发货单号。", incoming_message)
            return

        pending = get_pending_excel(sender_user_id)

        file_info = self._extract_file_info(incoming_message, raw_data)
        if not file_info:
            self._send_text_reply("未识别到文件信息，请重新上传发货单Excel。", incoming_message)
            return

        download_code = file_info.get('downloadCode') or file_info.get('download_code')
        file_name = file_info.get('fileName') or file_info.get('file_name') or "发货单.xlsx"
        self.logger.info("收到文件: name=%s downloadCode=%s", file_name, download_code)

        if not download_code:
            self._send_text_reply("未获取到下载码，请重新上传发货单Excel。", incoming_message)
            return

        if not file_name.lower().endswith(('.xlsx', '.xlsm', '.xls')):
            self._send_text_reply("请上传Excel格式的发货单文件。", incoming_message)
            return

        safe_name = sanitize_filename(file_name)
        download_dir = self._create_timestamp_dir(config.DOWNLOAD_DIR)
        local_path = os.path.join(download_dir, safe_name)

        try:
            download_file_by_code(download_code, local_path)
            sums = summarize_packing_info(local_path, sheet_name=config.PACKING_SHEET_NAME)
            extracted_order_no = self._extract_order_no_from_excel(local_path)
            if pending:
                order_no = pending["order_no"]
                code = pending["code"]
                remark = pending["remark"]
                folder_path = pending["folder_path"]
                if extracted_order_no and extracted_order_no != order_no:
                    self._send_text_reply(
                        f"⚠️ Excel 中发货单号({extracted_order_no})与已登记发货单号({order_no})不一致，将以已登记为准。",
                        incoming_message,
                    )
                set_last_shipment(
                    user_id=sender_user_id,
                    order_no=order_no,
                    code=code,
                    remark=remark,
                    folder_path=folder_path,
                    base_dir=pending["base_dir"],
                    excel_path=pending["excel_path"],
                    sheet_name=pending["sheet_name"],
                )
                clear_pending_excel(sender_user_id)
            else:
                if not extracted_order_no:
                    self._send_text_reply(
                        "❌ 未从Excel中解析到发货单号，请确认“发货单详情/发货单号”或“装箱信息/发货单号”列存在。",
                        incoming_message,
                    )
                    return
                code, folder_path = create_next_entry(
                    excel_path=self.excel_path,
                    sheet_name=self.sheet_name,
                    base_dir=self.base_dir,
                    remark=self.remark,
                )
                set_last_shipment(
                    user_id=sender_user_id,
                    order_no=extracted_order_no,
                    code=code,
                    remark=self.remark,
                    folder_path=folder_path,
                    base_dir=self.base_dir,
                    excel_path=self.excel_path,
                    sheet_name=self.sheet_name,
                )
            update_last_shipment_summary(sums, source_path=local_path, user_id=sender_user_id)
        except Exception as exc:
            self.logger.error(f"处理Excel失败: {exc}", exc_info=True)
            self._send_text_reply(f"❌ 处理Excel失败: {exc}", incoming_message)
            return

        item_name = sums.get("品名_首值")
        last = get_last_shipment(sender_user_id) or {}
        order_no = last.get("order_no") or (pending.get("order_no") if pending else "")
        code = last.get("code") or (pending.get("code") if pending else "")
        folder_path = last.get("folder_path") or (pending.get("folder_path") if pending else "")
        reply = (
            "✅ 已汇总装箱信息：\n"
            f"发货单号：{order_no}\n"
            f"登记编号：{code}\n"
            f"发货数量：{sums['发货数量']}\n"
            f"箱数：{sums['箱数']}\n"
            f"总重量（kg）-箱子：{sums['总重量（kg）-箱子']}\n"
            f"总体积（m³）-箱子：{sums['总体积（m³）-箱子']}\n"
        )
        if item_name:
            reply += f"品名（首个）：{item_name}\n"
        if folder_path:
            reply += f"文件夹：{folder_path}\n"
            # 复制发货单到共享盘文件夹
            try:
                import shutil
                dest_path = os.path.join(folder_path, os.path.basename(local_path))
                shutil.copy2(local_path, dest_path)
                reply += f"发货单已复制至：{dest_path}\n"
            except Exception as copy_err:
                self.logger.warning(f"复制发货单到共享盘失败: {copy_err}")
                reply += f"⚠️ 复制发货单到共享盘失败: {copy_err}\n"
        # 不在回复中展示本地保存路径
        if config.AGL_AUTO_START_BOOKING:
            expected_date = self._next_weekday_date(1)
            set_pending_ready_date(sender_user_id, expected_date, action="start_booking")
            reply += (
                f"\n货好日期是否是下周二：{expected_date}？\n"
                "若是请回复“是”，“否”则请回复日期（YYYY-MM-DD）。"
                "确认后将自动开始订舱。"
            )
        else:
            reply += "\n⏸️ 已关闭自动订舱，可手动发送“开始订舱”或“开始后半段”。"
        self._send_text_reply(reply, incoming_message)

    def _extract_order_no_from_excel(self, excel_path: str) -> Optional[str]:
        try:
            return extract_shipment_no(
                excel_path,
                sheet_name=config.AGL_SHIPMENT_DETAIL_SHEET,
                header_name=config.AGL_SHIPMENT_NO_HEADER,
            )
        except Exception:
            pass
        header = getattr(config, "PACKING_SHIPMENT_NO_HEADER", None)
        if not header:
            return None
        try:
            return extract_packing_first_value(excel_path, header)
        except Exception:
            return None

    def _start_booking_flow(
        self,
        incoming_message,
        raw_data,
        sender_user_id: Optional[str],
        session_webhook_override: Optional[str] = None,
    ) -> bool:
        pending_id = self._extract_conversation_id(incoming_message, raw_data) or sender_user_id
        if not pending_id:
            return False
        if get_pending(pending_id):
            return False
        session_webhook = (
            self._extract_session_webhook(incoming_message, raw_data)
            or session_webhook_override
            or get_last_session_webhook(sender_user_id)
        )
        if not session_webhook:
            return False
        pending = create_pending(pending_id, session_webhook, sender_user_id)
        thread = threading.Thread(
            target=run_booking_with_confirmation,
            args=(pending, self.logger),
            daemon=True,
        )
        thread.start()
        return True

    def _start_email_flow(
        self,
        incoming_message,
        raw_data,
        sender_user_id: Optional[str],
    ) -> bool:
        pending_id = self._extract_conversation_id(incoming_message, raw_data) or sender_user_id
        if not pending_id:
            self._send_text_reply("无法识别发送人，请重试。", incoming_message)
            return False
        session_webhook = (
            self._extract_session_webhook(incoming_message, raw_data)
            or get_last_session_webhook(sender_user_id)
        )
        if not session_webhook:
            self._send_text_reply("未获取会话信息，无法启动后半段流程。", incoming_message)
            return False
        last = get_last_shipment(sender_user_id) or {}
        folder_path = last.get("folder_path")
        if not folder_path:
            self._send_text_reply("未找到登记文件夹，请先上传发货单Excel。", incoming_message)
            return False

        shipment_id = last.get("shipment_id")
        if not shipment_id:
        pending = create_pending(pending_id, session_webhook, sender_user_id)
        pending.action = "wait_shipment_id"
            self._send_text_reply("⚠️ 尚未记录此订单号 (Shipment ID)，请直接回复单号（格式：AL0-XXXXXX）以启动后半段流程。", incoming_message)
            return True
        if is_email_polling_active(pending_id):
            self._send_text_reply("⚠️ 后半段流程已在运行，可先发送“重置”再试。", incoming_message)
            return True
        started = start_email_polling(pending_id, session_webhook, folder_path, sender_user_id, logger=self.logger)
        if started:
            self._send_text_reply("✅ 已启动后半段流程（邮箱轮询）。", incoming_message)
        else:
            self._send_text_reply("⚠️ 后半段流程已在运行或缺少会话信息。", incoming_message)
        return True

    async def _handle_command(self, text: str, incoming_message, raw_data, sender_user_id: Optional[str]) -> bool:
        text = text.strip()
        pending_id = self._extract_conversation_id(incoming_message, raw_data) or sender_user_id
        if text == config.AGL_COMMAND_CONFIRM:
            if not pending_id or not confirm_pending(pending_id):
                self._send_text_reply("没有待确认的订舱流程。", incoming_message)
                return True
            self._send_text_reply("✅ 已收到确认，正在提交，请稍候。", incoming_message)
            return True

        if text == config.AGL_COMMAND_CANCEL:
            if not pending_id or not cancel_pending(pending_id):
                self._send_text_reply("没有可取消的订舱流程。", incoming_message)
                return True
            self._send_text_reply("✅ 已取消订舱流程。", incoming_message)
            return True
        if text == config.AGL_COMMAND_RESET:
            if not pending_id:
                self._send_text_reply("无法识别发送人，请重试。", incoming_message)
                return True
            clear_pending(pending_id)
            EMAIL_REVIEW_STORE.clear(pending_id)
            REPLY_REVIEW_STORE.clear(pending_id)
            clear_pending_ready_date(sender_user_id)
            if stop_email_polling(pending_id):
                self._send_text_reply("✅ 已重置流程并停止邮箱轮询。", incoming_message)
            else:
                self._send_text_reply("✅ 已重置流程。", incoming_message)
            return True

        if text == config.IMAP_COMMAND_CONFIRM:
            if not pending_id or not EMAIL_REVIEW_STORE.confirm(pending_id):
                self._send_text_reply("没有待确认的邮件附件下载。", incoming_message)
                return True
            return True

        if text == config.IMAP_COMMAND_CANCEL:
            if not pending_id or not EMAIL_REVIEW_STORE.cancel(pending_id):
                self._send_text_reply("没有可取消的邮件附件下载。", incoming_message)
                return True
            self._send_text_reply("✅ 已取消下载邮件附件。", incoming_message)
            return True

        if text == config.SMTP_COMMAND_CONFIRM:
            if not pending_id or not REPLY_REVIEW_STORE.confirm(pending_id):
                self._send_text_reply("没有待确认的邮件回复发送。", incoming_message)
                return True
            self._send_text_reply("✅ 已确认发送邮件回复。", incoming_message)
            return True

        if text == config.SMTP_COMMAND_CANCEL:
            if not pending_id or not REPLY_REVIEW_STORE.cancel(pending_id):
                self._send_text_reply("没有可取消的邮件回复发送。", incoming_message)
                return True
            self._send_text_reply("✅ 已取消发送邮件回复。", incoming_message)
            return True

        if text == config.AGL_COMMAND_START:
            if not pending_id:
                self._send_text_reply("无法识别发送人，请重试。", incoming_message)
                return True
            if not get_pickup_arrival_date(sender_user_id):
                expected_date = self._next_weekday_date(1)
                set_pending_ready_date(sender_user_id, expected_date, action="start_booking")
                self._send_text_reply(
                    f"货好日期是否是下周二：{expected_date}？\n"
                    "若是请回复“是”，“否”则请回复日期（YYYY-MM-DD）。",
                    incoming_message,
                )
                return True
            if not self._start_booking_flow(incoming_message, raw_data, sender_user_id):
                self._send_text_reply("未能开始订舱（未获取会话信息或已有待确认流程）。", incoming_message)
                return True
            self._send_text_reply("已开始订舱，稍后将发送截图，请等待。", incoming_message)
            return True
        if text == config.AGL_COMMAND_START_EMAIL:
            if not pending_id:
                self._send_text_reply("无法识别发送人，请重试。", incoming_message)
                return True
            if not get_pickup_arrival_date(sender_user_id):
                expected_date = self._next_weekday_date(1)
                set_pending_ready_date(sender_user_id, expected_date, action="start_email")
                self._send_text_reply(
                    f"货好日期是否是下周二：{expected_date}？\n"
                    "若是请回复“是”，“否”则请回复日期（YYYY-MM-DD）。",
                    incoming_message,
                )
                return True
            return self._start_email_flow(incoming_message, raw_data, sender_user_id)
        return False

    def _extract_text_content(self, incoming_message) -> Optional[str]:
        text = None
        if hasattr(incoming_message, 'text') and incoming_message.text is not None:
            text_obj = incoming_message.text
            if isinstance(text_obj, str):
                text = text_obj
            elif isinstance(text_obj, dict):
                text = text_obj.get('content') or text_obj.get('text')
            else:
                text = getattr(text_obj, 'content', None) or getattr(text_obj, 'text', None)
        if not text and hasattr(incoming_message, 'content'):
            text = getattr(incoming_message, 'content', None)
        if not text and hasattr(incoming_message, 'text_content'):
            text = getattr(incoming_message, 'text_content', None)
        return str(text).strip() if text else None

    def _extract_session_webhook(self, incoming_message, raw_data) -> Optional[str]:
        for attr in ("session_webhook", "sessionWebhook"):
            if hasattr(incoming_message, attr):
                value = getattr(incoming_message, attr)
                if value:
                    return value
        if isinstance(raw_data, str):
            try:
                raw_data = json.loads(raw_data)
            except Exception:
                raw_data = None
        if isinstance(raw_data, dict):
            for key in ("sessionWebhook", "session_webhook"):
                value = raw_data.get(key)
                if value:
                    return value
            nested = raw_data.get("data")
            if isinstance(nested, dict):
                for key in ("sessionWebhook", "session_webhook"):
                    value = nested.get(key)
                    if value:
                        return value
        return None

    def _extract_conversation_id(self, incoming_message, raw_data) -> Optional[str]:
        for attr in ("open_conversation_id", "openConversationId", "conversation_id", "conversationId"):
            if hasattr(incoming_message, attr):
                value = getattr(incoming_message, attr)
                if value:
                    return value
        if isinstance(raw_data, str):
            try:
                raw_data = json.loads(raw_data)
            except Exception:
                raw_data = None
        if isinstance(raw_data, dict):
            for key in ("openConversationId", "conversationId", "open_conversation_id", "conversation_id"):
                value = raw_data.get(key)
                if value:
                    return value
            nested = raw_data.get("data")
            if isinstance(nested, dict):
                for key in ("openConversationId", "conversationId", "open_conversation_id", "conversation_id"):
                    value = nested.get(key)
                    if value:
                        return value
        return None

    def _extract_file_info(self, incoming_message, raw_data):
        candidates = []
        if hasattr(incoming_message, 'content'):
            candidates.append(getattr(incoming_message, 'content'))
        if hasattr(incoming_message, 'file'):
            candidates.append(getattr(incoming_message, 'file'))
        if isinstance(raw_data, str):
            try:
                raw_data = json.loads(raw_data)
            except Exception:
                raw_data = None
        if isinstance(raw_data, dict):
            candidates.append(raw_data.get('content'))
            candidates.append(raw_data.get('file'))
        for candidate in candidates:
            if not candidate:
                continue
            if isinstance(candidate, dict):
                return candidate
            if isinstance(candidate, str):
                try:
                    parsed = json.loads(candidate)
                except Exception:
                    parsed = None
                if isinstance(parsed, dict):
                    return parsed
            try:
                value = vars(candidate)
            except Exception:
                value = None
            if isinstance(value, dict):
                return value
        return None

    def _create_timestamp_dir(self, base_dir: str) -> str:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = os.path.join(base_dir, timestamp)
        counter = 1
        while os.path.exists(target):
            target = os.path.join(base_dir, f"{timestamp}-{counter}")
            counter += 1
        os.makedirs(target, exist_ok=True)
        return target

    def _is_allowed_user(self, sender_user_id: Optional[str]) -> bool:
        if config.OPERATION_USERS:
            return sender_user_id in config.OPERATION_USERS
        return config.ALLOW_ALL_IF_NO_USERS

    def _send_text_reply(self, text: str, incoming_message):
        try:
            self.reply_text(text, incoming_message)
        except Exception as exc:
            self.logger.error(f"发送文本回复失败: {exc}")

    def _next_weekday_date(self, target_weekday: int) -> str:
        """Return the date for next week's target weekday (not this week)."""
        today = datetime.now().date()
        days_to_next_week = 7 - today.weekday()
        target = today + timedelta(days=days_to_next_week + target_weekday)
        return target.strftime("%Y-%m-%d")

    def _extract_date_from_text(self, text: str) -> Optional[str]:
        match = re.search(r"(20\d{2})[/-](\d{1,2})[/-](\d{1,2})", text)
        if not match:
            return None
        year, month, day = match.groups()
        try:
            parsed = datetime(int(year), int(month), int(day)).date()
        except ValueError:
            return None
        return parsed.strftime("%Y-%m-%d")

    def _is_yes_text(self, text: str) -> bool:
        normalized = text.strip().lower()
        return normalized in {"是", "是的", "对", "好的", "ok", "okay", "yes", "y"}

    def _is_no_text(self, text: str) -> bool:
        normalized = text.strip().lower()
        return normalized in {"否", "不是", "不对", "no", "n"}

    def _is_command_text(self, text: str) -> bool:
        normalized = text.strip()
        return normalized in {
            config.AGL_COMMAND_CONFIRM,
            config.AGL_COMMAND_CANCEL,
            config.AGL_COMMAND_RESET,
            config.AGL_COMMAND_START,
            config.AGL_COMMAND_START_EMAIL,
            config.IMAP_COMMAND_CONFIRM,
            config.IMAP_COMMAND_CANCEL,
            config.SMTP_COMMAND_CONFIRM,
            config.SMTP_COMMAND_CANCEL,
        }

    def _handle_ready_date_response(self, text: str, incoming_message, raw_data, sender_user_id: Optional[str]) -> bool:
        pending = get_pending_ready_date(sender_user_id)
        if not pending:
            return False
        expected_date = pending.get("expected_date") or self._next_weekday_date(1)
        action = pending.get("action") or "start_booking"
        if text.strip() == config.AGL_COMMAND_START:
            self._send_text_reply(
                f"请先确认货好日期（默认下周二：{expected_date}）。",
                incoming_message,
            )
            return True
        if self._is_command_text(text):
            return False
        date_from_text = self._extract_date_from_text(text)
        if date_from_text:
            return self._confirm_ready_date(date_from_text, action, incoming_message, raw_data, sender_user_id)
        if "下周二" in text or self._is_yes_text(text):
            return self._confirm_ready_date(expected_date, action, incoming_message, raw_data, sender_user_id)
        if self._is_no_text(text):
            self._send_text_reply("请回复货好日期（格式：YYYY-MM-DD）。", incoming_message)
            return True
        self._send_text_reply(
            f"请确认货好日期。若是下周二（{expected_date}）回复“是”，否则回复日期（YYYY-MM-DD）。",
            incoming_message,
        )
        return True

    def _confirm_ready_date(
        self,
        date_str: str,
        action: str,
        incoming_message,
        raw_data,
        sender_user_id: Optional[str],
    ) -> bool:
        if sender_user_id:
            set_pickup_arrival_date(sender_user_id, date_str)
            clear_pending_ready_date(sender_user_id)
        session_webhook = self._extract_session_webhook(incoming_message, raw_data)
        if session_webhook and session_webhook != get_last_session_webhook(sender_user_id):
            set_last_session_webhook(session_webhook, user_id=sender_user_id)
        if action == "start_email":
            self._send_text_reply(f"✅ 已记录货好日期：{date_str}，正在启动后半段流程...", incoming_message)
            if not self._start_email_flow(incoming_message, raw_data, sender_user_id):
                self._send_text_reply("⚠️ 未能启动后半段流程（未获取会话信息或缺少登记信息）。", incoming_message)
            return True
        self._send_text_reply(f"✅ 已记录货好日期：{date_str}，正在开始订舱...", incoming_message)
        started = self._start_booking_flow(
            incoming_message,
            raw_data,
            sender_user_id,
            session_webhook_override=session_webhook,
        )
        if not started:
            self._send_text_reply("⚠️ 未能自动开始订舱（未获取会话信息或已有待确认流程）。", incoming_message)
        return True

    def _handle_continue_review_response(
        self,
        text: str,
        incoming_message,
        raw_data,
        sender_user_id: Optional[str],
    ) -> bool:
        """Handle response for continue workflow review (Yes/No)."""
        pending_id = self._extract_conversation_id(incoming_message, raw_data) or sender_user_id
        if not pending_id:
            return False
            
        # Check for the specific continuation review key
        review_key = pending_id + "_continue"
        if not REPLY_REVIEW_STORE.exists(review_key):
            return False
            
        if self._is_yes_text(text):
            if REPLY_REVIEW_STORE.confirm(review_key):
                self._send_text_reply("✅ 已确认，正在继续后续流程...", incoming_message)
                return True
        elif self._is_no_text(text):
            if REPLY_REVIEW_STORE.cancel(review_key):
                self._send_text_reply("✅ 已取消后续流程。", incoming_message)
                return True
        
        # If text is not clearly yes or no, let the user know we are waiting
        self._send_text_reply(
            "🔔 请确认是否继续后续流程？回复“是”继续，回复“否”取消。",
            incoming_message
        )
        return True
