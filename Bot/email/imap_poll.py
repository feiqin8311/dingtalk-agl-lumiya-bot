# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""IMAP polling to download inbound notice attachments."""

from __future__ import annotations

import asyncio
import email
import imaplib
import logging
import os
import re
import threading
import time
import mimetypes
import shutil
import smtplib
import urllib.request
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import getaddresses
from email.message import Message
from typing import Dict, Optional, Tuple

from .. import config
from ..core.file_utils import parse_al0_code, sanitize_filename
from ..core.pending_action import EMAIL_REVIEW_STORE, REPLY_REVIEW_STORE
from ..core.pickup_info import default_arrival_date, update_pickup_info
from ..core.remark import render_lingxing_remark
from ..core.shipment import extract_shipment_numbers_by_warehouse
from ..core.packing_detail import extract_first_value as extract_packing_first_value, summarize_by_sku
from ..core.state import get_last_shipment, get_pickup_arrival_date, get_shipment_id
from ..lingxing import run_lingxing_update
from ..dingtalk.dingtalk_api import (
    send_robot_text_with_at_mobiles,
    send_robot_single_chat_text,
    send_robot_single_chat_file,
    send_session_file,
    send_session_text,
    send_session_text_with_at,
)
from . import rules


_ACTIVE_POLLS: Dict[str, threading.Thread] = {}
_LOCK = threading.Lock()


def is_email_polling_active(pending_id: str) -> bool:
    with _LOCK:
        return pending_id in _ACTIVE_POLLS


def stop_email_polling(pending_id: str) -> bool:
    with _LOCK:
        if pending_id not in _ACTIVE_POLLS:
            return False
        _ACTIVE_POLLS.pop(pending_id, None)
        return True


def start_email_polling(
    pending_id: str,
    session_webhook: str,
    target_dir: str,
    user_id: str,
    logger: Optional[logging.Logger] = None,
) -> bool:
    if not session_webhook or not pending_id:
        return False
    logger = logger or logging.getLogger(__name__)
    with _LOCK:
        if pending_id in _ACTIVE_POLLS:
            logger.info("邮箱轮询已在运行: %s", pending_id)
            return False
        thread = threading.Thread(
            target=poll_for_attachments,
            args=(pending_id, session_webhook, target_dir, user_id, logger),
            daemon=True,
        )
        _ACTIVE_POLLS[pending_id] = thread
    logger.info("启动邮箱轮询: %s", pending_id)
    thread.start()
    return True


def poll_for_attachments(
    pending_id: str,
    session_webhook: str,
    target_dir: str,
    user_id: str,
    logger: logging.Logger,
) -> None:
    start_time = time.time()
    if config.IMAP_LOOKBACK_YESTERDAY:
        now = datetime.now()
        start_time = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    elif config.IMAP_LOOKBACK_MINUTES > 0:
        start_time -= config.IMAP_LOOKBACK_MINUTES * 60
    if config.IMAP_POLL_TIMEOUT_SEC and config.IMAP_POLL_TIMEOUT_SEC > 0:
        deadline = start_time + config.IMAP_POLL_TIMEOUT_SEC
    else:
        deadline = float("inf")
    poll_interval = max(5, config.IMAP_POLL_INTERVAL)
    found: Dict[str, str] = {}
    processed_uids = set()
    reply_info = None
    finalized = False

    os.makedirs(target_dir, exist_ok=True)
    logger.info("邮箱轮询目标目录: %s", target_dir)
    send_session_text(session_webhook, "📬 已开始轮询邮箱，等待进仓通知单。")

    connection: Optional[imaplib.IMAP4] = None
    try:
        while time.time() < deadline and len(found) < len(rules.ATTACHMENT_KEYWORDS):
            with _LOCK:
                if pending_id not in _ACTIVE_POLLS:
                    logger.info("邮箱轮询被重置，中止流程: %s", pending_id)
                    break
            if EMAIL_REVIEW_STORE.get(pending_id):
                time.sleep(poll_interval)
                continue
            if connection is None:
                connection = _connect_imap(logger)
                if connection is None:
                    time.sleep(poll_interval)
                    continue

            try:
                uids = _search_since(connection, start_time, logger)
                if uids is None:
                    _safe_logout(connection)
                    connection = None
                    time.sleep(poll_interval)
                    continue
                logger.info("本轮轮询获取到邮件数量: %s", len(uids))
                for uid in uids:
                    if uid in processed_uids:
                        continue
                    processed_uids.add(uid)
                    internal_ts, message = _fetch_message(connection, uid, logger)
                    if internal_ts and internal_ts < start_time:
                        continue
                    result = _process_message(
                        pending_id,
                        session_webhook,
                        message,
                        target_dir,
                        found,
                        user_id,
                        logger,
                    )
                    if result:
                        if result.get("reply_info") and reply_info is None:
                            reply_info = result.get("reply_info")
                        if len(found) >= len(rules.ATTACHMENT_KEYWORDS):
                            if not finalized:
                                finalized = _finalize_attachments(
                                    pending_id,
                                    found,
                                    session_webhook,
                                    user_id,
                                    logger,
                                    reply_info,
                                )
                            break
            except (imaplib.IMAP4.abort, imaplib.IMAP4.error) as exc:
                logger.warning("IMAP 连接异常，稍后重试: %s", exc)
                _safe_logout(connection)
                connection = None
            except Exception as exc:
                logger.warning("轮询异常: %s", exc)
            time.sleep(poll_interval)
    finally:
        _safe_logout(connection)
        with _LOCK:
            _ACTIVE_POLLS.pop(pending_id, None)

    if len(found) >= len(rules.ATTACHMENT_KEYWORDS):
        if not finalized:
            _finalize_attachments(pending_id, found, session_webhook, user_id, logger, reply_info)
    else:
        missing = [k for k in rules.ATTACHMENT_KEYWORDS.values() if k not in found]
        send_session_text(
            session_webhook,
            "⚠️ 邮箱轮询超时，未下载齐全附件。\n"
            f"缺少: {', '.join(missing)}",
        )


def _connect_imap(logger: logging.Logger) -> Optional[imaplib.IMAP4]:
    try:
        if config.IMAP_USE_SSL:
            connection = imaplib.IMAP4_SSL(config.IMAP_HOST, config.IMAP_PORT)
        else:
            connection = imaplib.IMAP4(config.IMAP_HOST, config.IMAP_PORT)
        connection.login(config.IMAP_USER, config.IMAP_PASS)
        return connection
    except Exception as exc:
        logger.error("IMAP 登录失败: %s", exc)
        return None


def _search_since(connection: imaplib.IMAP4, start_time: float, logger: logging.Logger) -> Optional[list[bytes]]:
    try:
        connection.select(config.IMAP_FOLDER, readonly=True)
        since_str = datetime.fromtimestamp(start_time).strftime("%d-%b-%Y")
        typ, data = connection.uid("search", None, f'(SINCE "{since_str}")')
        if typ != "OK" or not data or not data[0]:
            return []
        return data[0].split()
    except Exception as exc:
        logger.warning("IMAP 搜索失败: %s", exc)
        return None


def _fetch_message(
    connection: imaplib.IMAP4,
    uid: bytes,
    logger: logging.Logger,
) -> Tuple[Optional[float], Optional[Message]]:
    try:
        typ, data = connection.uid("fetch", uid, "(RFC822 INTERNALDATE)")
        if typ != "OK" or not data:
            return None, None
        raw_bytes = None
        internal_ts = None
        for item in data:
            if isinstance(item, tuple) and item[1]:
                raw_bytes = item[1]
                if item[0]:
                    internal_ts = _parse_internaldate(item[0])
                break
        if not raw_bytes:
            return internal_ts, None
        message = email.message_from_bytes(raw_bytes)
        return internal_ts, message
    except Exception as exc:
        logger.warning("IMAP 读取邮件失败: %s", exc)
        return None, None


def _process_message(
    pending_id: str,
    session_webhook: str,
    message: Optional[Message],
    target_dir: str,
    found: Dict[str, str],
    user_id: str,
    logger: logging.Logger,
) -> Optional[Dict[str, object]]:
    if message is None:
        return None

    subject = _decode_header(message.get("Subject", ""))
    if subject and not rules.is_candidate_subject(subject):
        return None

    # 新增逻辑：如果状态中有预订单号，邮件标题必须包含该号
    shipment_id = get_shipment_id(user_id)
    if shipment_id and subject:
        if shipment_id not in subject:
            logger.info("跳过邮件（标题未包含预订单号 %s）: %s", shipment_id, subject)
            return None

    candidates = _collect_candidate_attachments(message, found)
    if not candidates:
        return None

    if not _await_review(pending_id, session_webhook, message, candidates, logger):
        return None

    saved_tags = _save_attachments(candidates, target_dir, found, session_webhook, logger)
    if not saved_tags:
        return None
    reply_info = _build_reply_info(message) if "inbound_notice" in saved_tags else None
    return {"tags": saved_tags, "reply_info": reply_info}


def _collect_candidate_attachments(message: Message, found: Dict[str, str]):
    candidates = []
    found_tags = set(found.keys())
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        if not filename:
            continue
        decoded_name = _decode_header(filename)
        if not rules.has_valid_extension(decoded_name):
            continue
        tag = rules.match_attachment(decoded_name)
        if not tag or tag in found_tags:
            continue
        candidates.append((tag, decoded_name, part, None))
        found_tags.add(tag)

    text_links = _extract_secure_attach_links(message)
    for filename, url in text_links:
        if not rules.has_valid_extension(filename):
            continue
        tag = rules.match_attachment(filename)
        if not tag or tag in found_tags:
            continue
        if not rules.is_secure_attach_url(url):
            continue
        candidates.append((tag, filename, None, url))
        found_tags.add(tag)
    return candidates


def _await_review(
    pending_id: str,
    session_webhook: str,
    message: Message,
    candidates,
    logger: logging.Logger,
) -> bool:
    subject = _decode_header(message.get("Subject", ""))
    sender = _decode_header(message.get("From", ""))
    date_value = _decode_header(message.get("Date", ""))
    attachment_names = [name for _, name, _, _ in candidates]

    review = EMAIL_REVIEW_STORE.create(pending_id, session_webhook)
    try:
        send_session_text(
            session_webhook,
            "📥 发现一封可能的进仓通知邮件，请确认是否下载附件：\n"
            f"标题：{subject}\n"
            f"发件人：{sender}\n"
            f"时间：{date_value}\n"
            f"附件：{', '.join(attachment_names)}\n\n"
            f"回复：{config.IMAP_COMMAND_CONFIRM} / {config.IMAP_COMMAND_CANCEL}",
        )
        if not review.event.wait(timeout=config.IMAP_REVIEW_TIMEOUT_SEC):
            send_session_text(session_webhook, "⏱️ 邮件确认超时，已忽略此邮件。")
            return False
        if review.action != "confirm":
            send_session_text(session_webhook, "❎ 已取消下载该邮件附件。")
            return False
        return True
    except Exception as exc:
        logger.warning("邮件确认失败: %s", exc)
        return False
    finally:
        EMAIL_REVIEW_STORE.clear(pending_id)


def _save_attachments(candidates, target_dir, found, session_webhook, logger):
    saved_tags = set()
    for tag, decoded_name, part, url in candidates:
        payload = None
        if part is not None:
            payload = part.get_payload(decode=True)
        elif url:
            payload = _download_url(url, logger)
        if not payload:
            continue
        safe_name = sanitize_filename(decoded_name)
        save_path = _ensure_unique_path(os.path.join(target_dir, safe_name))
        try:
            with open(save_path, "wb") as handle:
                handle.write(payload)
            found[tag] = save_path
            saved_tags.add(tag)
            logger.info("附件已保存: tag=%s path=%s", tag, save_path)
            send_session_text(session_webhook, f"✅ 已下载附件：{save_path}")
        except Exception as exc:
            logger.warning("保存附件失败: %s", exc)
    return saved_tags


def _update_pickup_info_sheet(
    pending_id: str,
    found: Dict[str, str],
    session_webhook: str,
    user_id: str,
    logger: logging.Logger,
    reply_info: Optional[Dict[str, object]] = None,
) -> None:
    last = get_last_shipment(user_id) or {}
    folder_path = last.get("folder_path")
    if not folder_path:
        send_session_text(session_webhook, "⚠️ 未找到登记文件夹路径，无法创建提货信息表。")
        return

    # 复制模板
    template_path = config.PICKUP_INFO_TEMPLATE
    if not os.path.exists(template_path):
        send_session_text(session_webhook, f"❌ 模板文件不存在: {template_path}")
        return
        
    pickup_filename = "提货信息表-汇总.xlsm"
    pickup_path = os.path.join(folder_path, pickup_filename)
    
    try:
        shutil.copy2(template_path, pickup_path)
        logger.info("已复制模板到: %s", pickup_path)
    except Exception as exc:
        logger.error("复制模板失败: %s", exc)
        send_session_text(session_webhook, f"❌ 复制模板失败: {exc}")
        return

    summary = last.get("packing_summary")
    if not summary:
        send_session_text(session_webhook, "⚠️ 未找到装箱信息汇总，无法填写提货信息表。")
        return
    # 仅从状态中（网页抓取或人工输入）获取预订单号
    inbound_code = get_shipment_id(user_id)
    logger.info("开始填写提货信息表: %s", pickup_path)
    try:
        send_session_text(session_webhook, "📝 开始填写提货信息表...")
    except Exception as exc:
        logger.warning("发送填写提示失败: %s", exc)
    arrival_date = get_pickup_arrival_date(user_id) or default_arrival_date()
    try:
        result = update_pickup_info(
            pickup_path,
            summary=summary,
            inbound_code=inbound_code,
            contact=config.AGL_PICKUP_CONTACT,
            arrival_date=arrival_date,
        )
        logger.info("填写提货信息表完成: %s", pickup_path)
        missing = result.get("missing_labels") or []
        note = f"\n未找到字段: {', '.join(missing)}" if missing else ""
        send_session_text(
            session_webhook,
            f"✅ 已填写提货信息表：{pickup_path}{note}",
        )
        try:
            send_session_file(session_webhook, pickup_path)
            logger.info("已发送提货信息表到钉钉: %s", pickup_path)
        except Exception as exc:
            logger.warning("发送提货信息表到钉钉失败: %s", exc)
            send_session_text(session_webhook, f"⚠️ 发送提货信息表失败: {exc}")
            send_session_text(session_webhook, f"请手动打开提货信息表文件：{pickup_path}")
        
        # 邮件回复流程
        should_continue = True
        if reply_info:
            confirmed = _await_reply_confirmation(pending_id, session_webhook, reply_info, pickup_path, logger)
            if confirmed:
                _send_reply_email(reply_info, pickup_path, session_webhook, logger)
            else:
                # 问用户是否继续执行后续通知流程
                send_session_text(
                    session_webhook,
                    '🔔 是否继续执行后续通知流程（通知采购、群通知）？\n'
                    '回复“是”继续，回复“否”取消。'
                )
                # 复用确认机制，等待用户回复
                continue_review = REPLY_REVIEW_STORE.create(pending_id + "_continue", session_webhook)
                try:
                    # 改为一直等待，直到用户回复“是”或“否”
                    continue_review.event.wait()
                    should_continue = continue_review.action == "confirm"
                finally:
                    REPLY_REVIEW_STORE.clear(pending_id + "_continue")
                
                if not should_continue:
                    pass
        
        # 执行后续通知流程
        if should_continue:
            _handle_after_reply(
                pending_id,
                found,
                session_webhook,
                user_id,
                logger,
                arrival_date=arrival_date,
            )
    except Exception as exc:
        logger.warning("填写提货信息表失败: %s", exc)
        send_session_text(session_webhook, f"❌ 填写提货信息表失败: {exc}")


def _finalize_attachments(
    pending_id: str,
    found: Dict[str, str],
    session_webhook: str,
    user_id: str,
    logger: logging.Logger,
    reply_info: Optional[Dict[str, object]] = None,
) -> bool:
    inbound_code = get_shipment_id(user_id)
    extra = f"\n进仓单号：{inbound_code}" if inbound_code else ""
    logger.info("已收齐附件，开始后续流程: %s", found)
    if extra:
        logger.info("进仓单号: %s", inbound_code)
    _update_pickup_info_sheet(pending_id, found, session_webhook, user_id, logger, reply_info)
    return True




def _build_reply_info(message: Message) -> Dict[str, object]:
    subject = _decode_header(message.get("Subject", ""))
    message_id = _decode_header(message.get("Message-ID", ""))
    references = _decode_header(message.get("References", ""))
    reply_to_list = _extract_reply_to_list(message)
    to_list, cc_list = _extract_reply_all_lists(message, reply_to_list)

    # 提取原文内容用于引用（同时提取纯文本和 HTML）
    body_text = ""
    body_html = ""
    if message.is_multipart():
        for part in message.walk():
            content_type = part.get_content_type()
            try:
                payload = part.get_payload(decode=True)
                if not payload:
                    continue
                charset = part.get_content_charset() or "utf-8"
                decoded = payload.decode(charset, errors="replace")
                if content_type == "text/plain" and not body_text:
                    body_text = decoded
                elif content_type == "text/html" and not body_html:
                    body_html = decoded
            except Exception:
                continue
    else:
        content_type = message.get_content_type()
        try:
            payload = message.get_payload(decode=True)
            if payload:
                charset = message.get_content_charset() or "utf-8"
                decoded = payload.decode(charset, errors="replace")
                if content_type == "text/plain":
                    body_text = decoded
                elif content_type == "text/html":
                    body_html = decoded
        except Exception:
            pass
    
    # 提取发件人和时间用于引用头
    from_sender = _decode_header(message.get("From", ""))
    date_str = _decode_header(message.get("Date", ""))

    return {
        "to_list": to_list,
        "cc_list": cc_list,
        "subject": subject,
        "message_id": message_id,
        "references": references,
        "original_body": body_text,
        "original_body_html": body_html,
        "original_from": from_sender,
        "original_date": date_str,
    }


def _extract_reply_to_list(message: Message) -> list[str]:
    raw = message.get_all("Reply-To", []) or message.get_all("From", []) or []
    addresses = [addr for _, addr in getaddresses(raw) if addr]
    return addresses


def _extract_reply_all_lists(message: Message, reply_to_list: list[str]) -> tuple[list[str], list[str]]:
    self_addrs = {
        (config.SMTP_FROM or "").lower(),
        (config.SMTP_USER or "").lower(),
        (config.IMAP_USER or "").lower(),
    }
    seen = set()
    filtered_to = []
    
    # 1. 将发件人（Reply-To 或 From）放入 To
    for addr in reply_to_list:
        lower = addr.lower()
        if not lower or lower in self_addrs or lower in seen:
            continue
        seen.add(lower)
        filtered_to.append(addr)

    # 2. 将原邮件的 To 收件人也放入回复的 To
    raw_to = message.get_all("To", []) or []
    for _, addr in getaddresses(raw_to):
        if not addr:
            continue
        lower = addr.lower()
        if not lower or lower in self_addrs or lower in seen:
            continue
        seen.add(lower)
        filtered_to.append(addr)

    # 3. 将原邮件的 Cc 抄送人放入回复的 Cc
    raw_cc = message.get_all("Cc", []) or []
    filtered_cc = []
    for _, addr in getaddresses(raw_cc):
        if not addr:
            continue
        lower = addr.lower()
        if not lower or lower in self_addrs or lower in seen:
            continue
        seen.add(lower)
        filtered_cc.append(addr)

    return filtered_to, filtered_cc


def _send_reply_email(
    reply_info: Dict[str, object],
    attachment_path: str,
    session_webhook: str,
    logger: logging.Logger,
) -> bool:
    if not config.SMTP_HOST or not config.SMTP_USER or not config.SMTP_PASS:
        send_session_text(session_webhook, "⚠️ 未配置 SMTP 信息，无法回复邮件。")
        return False
    to_list = reply_info.get("to_list") or []
    cc_list = reply_info.get("cc_list") or []
    if not to_list:
        send_session_text(session_webhook, "⚠️ 未获取到收件人地址，无法回复邮件。")
        return False

    subject = reply_info.get("subject") or ""
    if subject.lower().startswith("re:"):
        reply_subject = subject
    else:
        reply_subject = f"Re: {subject}".strip()

    msg = EmailMessage()
    msg["Subject"] = reply_subject
    msg["From"] = config.SMTP_FROM or config.SMTP_USER
    msg["To"] = ", ".join(to_list)
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    message_id = reply_info.get("message_id") or ""
    if message_id:
        msg["In-Reply-To"] = message_id
        refs = reply_info.get("references") or ""
        if message_id not in refs:
            refs = (refs + " " + message_id).strip()
        if refs:
            msg["References"] = refs

    # 提取原文信息
    original_body_text = reply_info.get("original_body") or ""
    original_body_html = reply_info.get("original_body_html") or ""
    original_from = reply_info.get("original_from") or ""
    original_date = reply_info.get("original_date") or ""
    
    # 纯文本内容
    text_content = "你好\n\n提货信息表请查收"
    if original_body_text:
        quote_header = f"\n\n------------------ 原始邮件 ------------------\n"
        quote_header += f"发件人: {original_from}\n"
        quote_header += f"发送时间: {original_date}\n"
        quote_header += f"主题: {subject}\n\n"
        quoted_lines = "\n".join([f"> {line}" for line in original_body_text.splitlines()])
        text_content += quote_header + quoted_lines
    
    # HTML 内容（保留原邮件的 HTML 格式）
    html_content = None
    if original_body_html:
        # 构建 HTML 回复，保留原邮件的完整 HTML 格式
        html_content = f'''<div>你好</div>
<div><br></div>
<div>提货信息表请查收</div>
<div><br></div>
<div style="border-left: 1px solid #ccc; padding-left: 10px; margin-left: 5px; color: #666;">
<div style="margin-bottom: 10px;">
<b>发件人:</b> {original_from}<br>
<b>发送时间:</b> {original_date}<br>
<b>收件人:</b> {msg.get("To", "")}<br>
<b>抄送:</b> {msg.get("Cc", "") or ""}<br>
<b>主题:</b> {subject}
</div>
<div>{original_body_html}</div>
</div>'''
    
    # 设置邮件内容
    msg.set_content(text_content)
    if html_content:
        msg.add_alternative(html_content, subtype="html")

    ctype, encoding = mimetypes.guess_type(attachment_path)
    if ctype is None or encoding is not None:
        ctype = "application/octet-stream"
    maintype, subtype = ctype.split("/", 1)
    with open(attachment_path, "rb") as handle:
        msg.add_attachment(handle.read(), maintype=maintype, subtype=subtype, filename=os.path.basename(attachment_path))

    try:
        if config.SMTP_USE_SSL:
            smtp = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=30)
        else:
            smtp = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30)
            smtp.starttls()
        smtp.login(config.SMTP_USER, config.SMTP_PASS)
        smtp.send_message(msg)
        smtp.quit()
        send_session_text(session_webhook, f"✅ 已回复邮件并附上提货信息表：{attachment_path}")
        return True
    except Exception as exc:
        logger.warning("回复邮件失败: %s", exc)
        send_session_text(session_webhook, f"❌ 回复邮件失败: {exc}")
        return False


def _await_reply_confirmation(
    pending_id: str,
    session_webhook: str,
    reply_info: Dict[str, object],
    attachment_path: str,
    logger: logging.Logger,
) -> bool:
    if not session_webhook:
        return False
    review = REPLY_REVIEW_STORE.create(pending_id, session_webhook)
    try:
        to_list = reply_info.get("to_list") or []
        cc_list = reply_info.get("cc_list") or []
        to_display = ", ".join(to_list) if to_list else "(无)"
        cc_display = ", ".join(cc_list) if cc_list else "(无)"
        email_content = "你好\n\n提货信息表请查收"
        send_session_text(
            session_webhook,
            "📧 已填写提货信息表并发送给你查看，是否发送邮件回复并附上附件？\n"
            f"收件人：{to_display}\n"
            f"抄送：{cc_display}\n"
            f"主题：Re: {reply_info.get('subject')}\n"
            f"内容：\n---\n{email_content}\n---\n"
            f"附件：{attachment_path}\n\n"
            f"回复：{config.SMTP_COMMAND_CONFIRM} / {config.SMTP_COMMAND_CANCEL}",
        )
        if not review.event.wait(timeout=config.SMTP_REVIEW_TIMEOUT_SEC):
            send_session_text(session_webhook, "⏱️ 邮件回复确认超时，已取消发送。")
            return False
        if review.action != "confirm":
            return False
        return True
    except Exception as exc:
        logger.warning("邮件回复确认失败: %s", exc)
        return False
    finally:
        REPLY_REVIEW_STORE.clear(pending_id)


def _handle_after_reply(
    pending_id: str,
    found: Dict[str, str],
    session_webhook: str,
    user_id: str,
    logger: logging.Logger,
    *,
    arrival_date: Optional[str] = None,
) -> None:
    last = get_last_shipment(user_id) or {}
    excel_path = last.get("packing_source") or ""
    summary = last.get("packing_summary") or {}
    inbound_path = found.get("inbound_notice")
    arrival_date = arrival_date or get_pickup_arrival_date(user_id) or default_arrival_date()

    remark_text = _render_remark_text(summary, arrival_date, logger)
    local_shipments = _extract_local_shipments(excel_path, logger)

    if local_shipments:
        target_order_no = local_shipments[0]
        send_session_text(
            session_webhook,
            f"🏷️ 检测到余杭新仓库，使用发货单号：{target_order_no}",
        )
        _run_lingxing_step(
            found,
            session_webhook,
            user_id,
            logger,
            order_no=target_order_no,
            remark_text=remark_text,
        )
    else:
        _notify_procurement(
            session_webhook,
            user_id,
            inbound_path,
            remark_text,
            excel_path,
            logger,
        )

    _notify_group(
        session_webhook,
        user_id,
        summary,
        excel_path,
        inbound_path,
        logger,
        arrival_date=arrival_date,
    )


def _render_remark_text(summary: Dict[str, object], arrival_date: str, logger: logging.Logger) -> str:
    template = config.LINGXING_REMARK or ""
    if not template:
        return ""
    try:
        return render_lingxing_remark(template, summary, date_str=arrival_date)
    except Exception as exc:
        logger.warning("生成领星备注失败，使用降级模板: %s", exc)
        remark = template
        date_str = arrival_date or ""
        ctns = summary.get("箱数") if isinstance(summary, dict) else None
        ctns_text = str(ctns) if ctns not in (None, "") else "?"
        if "{日期}" in remark:
            remark = remark.replace("{日期}", date_str)
        if "{总箱数}" in remark:
            remark = remark.replace("{总箱数}", ctns_text)
        return remark


def _extract_local_shipments(excel_path: str, logger: logging.Logger) -> list[str]:
    if not excel_path or not os.path.exists(excel_path):
        return []
    try:
        return extract_shipment_numbers_by_warehouse(
            excel_path,
            target_warehouse="余杭新仓库",
            warehouse_header=config.AGL_SHIPMENT_WAREHOUSE_HEADER,
        )
    except Exception as exc:
        logger.warning("读取发货仓库信息失败: %s", exc)
        return []


def _notify_procurement(
    session_webhook: str,
    user_id: str,
    inbound_path: Optional[str],
    remark_text: str,
    excel_path: str,
    logger: logging.Logger,
) -> None:
    if not session_webhook:
        return
    shipment_id = _resolve_logistics_order_no(user_id, inbound_path)
    skus = _extract_skus(excel_path, logger)
    
    # 动态匹配采购人员
    at_user_ids = []
    if skus:
        try:
            from ..lingxing.lingxing_api import batch_get_local_product_info
            # 领星 API 获取 SKU 详情
            resp = asyncio.run(batch_get_local_product_info(skus))
            cg_names = set()
            for item in resp.get("data", []):
                name = item.get("cg_opt_username")
                if name:
                    cg_names.add(name)
            
            # 根据姓名匹配钉钉 ID
            for name in cg_names:
                uid = config.AGL_PROCUREMENT_USER_MAP.get(name)
                if uid:
                    at_user_ids.append(uid)
            
            if cg_names:
                logger.info("动态匹配到采购人员: %s -> %s", cg_names, at_user_ids)
        except Exception as exc:
            logger.warning("动态获取采购员失败: %s", exc)

    # 没匹配到则使用默认所有人
    if not at_user_ids and config.AGL_PROCUREMENT_NOTIFY_ENABLED:
        at_user_ids = list(config.AGL_PROCUREMENT_USER_MAP.values())

    sku_text = ""
    if skus:
        display = ", ".join(skus[:20])
        suffix = f"…共{len(skus)}个" if len(skus) > 20 else ""
        sku_text = f"\nSKU：{display}{suffix}"

    base_text = (
        "⚠️ 发货单详情未包含“余杭新仓库”，请采购在领星【产品管理】按 SKU 查询处理。\n"
        f"物流商单号：{shipment_id or '未知'}\n"
        f"备注：{remark_text or '(无)'}"
        f"{sku_text}"
    )

    # 使用企业机器人根据 userId 发送单聊消息给采购人员
    if at_user_ids:
        for uid in at_user_ids:
            try:
                send_robot_single_chat_text(uid, base_text)
                logger.info("已发送采购通知给用户: %s", uid)
            except Exception as exc:
                logger.warning("发送采购通知给用户 %s 失败: %s", uid, exc)
        
        # 发送进仓通知单文件给采购
        if inbound_path and os.path.exists(inbound_path):
            for uid in at_user_ids:
                try:
                    send_robot_single_chat_file(uid, inbound_path)
                    logger.info("已发送进仓通知单给用户: %s", uid)
                except Exception as exc:
                    logger.warning("发送进仓通知单给用户 %s 失败: %s", uid, exc)
    
    # 同时在 session 中也发送一份（如果 session 有效）
    if session_webhook:
        try:
            if at_user_ids:
                send_session_text_with_at(session_webhook, base_text, at_user_ids=at_user_ids, at_all=False)
            else:
                send_session_text(session_webhook, base_text)
        except Exception as exc:
            logger.debug("Session 发送失败（已通过单聊发送）: %s", exc)


def _notify_group(
    session_webhook: str,
    user_id: str,
    summary: Dict[str, object],
    excel_path: str,
    inbound_path: Optional[str],
    logger: logging.Logger,
    *,
    arrival_date: Optional[str] = None,
) -> None:
    if not config.AGL_GROUP_WEBHOOK:
        logger.warning("未配置 AGL_GROUP_WEBHOOK，跳过群通知")
        return
    logger.info("准备发送群通知: %s", config.AGL_GROUP_WEBHOOK[:10] + "***")
    # 获取登记编号（发票号）作为显示单号
    last = get_last_shipment(user_id) or {}
    display_id = last.get("code") or _resolve_logistics_order_no(user_id, inbound_path) or "未知"
    country = _extract_country(excel_path, logger) or "未知"
    ctns = summary.get("箱数") if isinstance(summary, dict) else None
    ctns_text = f"{ctns}箱" if ctns not in (None, "") else "未知"
    
    pickup_date_str = arrival_date or "未知"
    pickup_time = (config.AGL_PICKUP_TIME or "").strip()
    pickup_time_str = f"{pickup_date_str} {pickup_time}".strip()
    text = f"{display_id} + {country} + {ctns_text} + 龙舟 + {pickup_time_str}"
    logger.info("群通知内容: %s", text)
    
    # 构建 @ 列表：仓库 + 单证
    at_mobiles = list(config.AGL_WAREHOUSE_AT_MOBILES)
    for mobile in config.AGL_DOC_AT_MOBILES:
        if mobile and mobile not in at_mobiles:
            at_mobiles.append(mobile)
    
    try:
        send_robot_text_with_at_mobiles(
            config.AGL_GROUP_WEBHOOK,
            text,
            at_mobiles=at_mobiles,
            at_all=False,
        )
    except Exception as exc:
        logger.warning("钉钉群通知失败: %s", exc)
        if session_webhook:
            send_session_text(session_webhook, f"⚠️ 群通知失败: {exc}")


def _extract_country(excel_path: str, logger: logging.Logger) -> str:
    if not excel_path or not os.path.exists(excel_path):
        return ""
    try:
        return extract_packing_first_value(excel_path, config.PACKING_COUNTRY_HEADER)
    except Exception as exc:
        logger.warning("提取国家失败: %s", exc)
        return ""


def _extract_skus(excel_path: str, logger: logging.Logger) -> list[str]:
    if not excel_path or not os.path.exists(excel_path):
        return []
    try:
        rows = summarize_by_sku(excel_path, include_shipment_no=False)
        skus = sorted({row.get("sku") for row in rows if row.get("sku")})
        return [sku for sku in skus if sku]
    except Exception as exc:
        logger.warning("提取 SKU 失败: %s", exc)
        return []


def _resolve_logistics_order_no(user_id: str, inbound_path: Optional[str]) -> str:
    shipment_id = get_shipment_id(user_id)
    if not shipment_id and inbound_path:
        shipment_id = parse_al0_code(inbound_path)
    return shipment_id or ""


def _append_lingxing_remark(
    shipment_sn: str,
    remark_text: str,
    session_webhook: str,
    logger: logging.Logger,
) -> None:
    if not shipment_sn or not remark_text:
        return
    try:
        from ..lingxing.lingxing_api import get_shipment_remark, update_shipment_remark
        current = asyncio.run(get_shipment_remark(shipment_sn))
        current = (current or "").strip()
        target = f"{current}\n{remark_text}".strip() if current else remark_text
        asyncio.run(update_shipment_remark(shipment_sn, target))
        send_session_text(session_webhook, "✅ 领星备注已更新。")
    except Exception as exc:
        logger.warning("领星备注更新失败: %s", exc)
        send_session_text(session_webhook, f"⚠️ 领星备注更新失败: {exc}")


def _run_lingxing_step(
    found: Dict[str, str],
    session_webhook: str,
    user_id: str,
    logger: logging.Logger,
    *,
    order_no: Optional[str] = None,
    remark_text: Optional[str] = None,
) -> None:
    inbound_path = found.get("inbound_notice")
    if not inbound_path:
        send_session_text(session_webhook, "⚠️ 未找到进仓通知单，无法操作领星。")
        return
    last = get_last_shipment(user_id) or {}
    order_no = order_no or (last.get("order_no") or "")
    if not order_no:
        send_session_text(session_webhook, "⚠️ 未找到货件单号，无法操作领星。")
        return
    try:
        run_lingxing_update(
            order_no=order_no,
            inbound_notice_path=inbound_path,
            logger=logger,
        )
        send_session_text(session_webhook, f"✅ 领星上传进仓通知单完成：{order_no}")
    except Exception as exc:
        logger.warning("领星更新失败: %s", exc)
        send_session_text(session_webhook, f"❌ 领星更新失败: {exc}")
        return
    if remark_text:
        _append_lingxing_remark(order_no, remark_text, session_webhook, logger)


def _extract_secure_attach_links(message: Message) -> list[tuple[str, str]]:
    links = []
    for part in message.walk():
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        if content_type not in ("text/plain", "text/html"):
            continue
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        text = payload.decode("utf-8", errors="ignore")
        links.extend(_parse_secure_attach_text(text))
        if content_type == "text/html":
            links.extend(_parse_secure_attach_html(text))
    return links


def _parse_secure_attach_text(text: str) -> list[tuple[str, str]]:
    links = []
    lines = [line.strip() for line in text.splitlines()]
    for idx, line in enumerate(lines):
        if not (line.startswith("[") and line.endswith("]")):
            continue
        filename = line[1:-1].strip()
        url = None
        for next_line in lines[idx + 1:]:
            if not next_line:
                continue
            match = re.search(r"https?://\\S+", next_line)
            if match:
                url = match.group(0).strip().strip("<>")
            break
        if filename and url:
            links.append((filename, url))
    return links


def _parse_secure_attach_html(text: str) -> list[tuple[str, str]]:
    links = []
    for match in re.findall(r'<a[^>]+href=[\"\\\'](https?://[^\"\\\']+)[\"\\\'][^>]*>([^<]+)</a>', text, flags=re.I):
        url, label = match
        filename = label.strip()
        if filename:
            links.append((filename, url.strip().strip("<>")))
    return links


def _download_url(url: str, logger: logging.Logger) -> Optional[bytes]:
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()
    except Exception as exc:
        logger.warning("下载安全链接失败: %s", exc)
        return None


def _decode_header(value: str) -> str:
    try:
        decoded = make_header(decode_header(value))
        return str(decoded)
    except Exception:
        return str(value or "")


def _ensure_unique_path(path: str) -> str:
    if not os.path.exists(path):
        return path
    root, ext = os.path.splitext(path)
    counter = 1
    while True:
        candidate = f"{root}_{counter}{ext}"
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def _parse_internaldate(value: bytes) -> Optional[float]:
    try:
        date_tuple = imaplib.Internaldate2tuple(value)
        if not date_tuple:
            return None
        return time.mktime(date_tuple)
    except Exception:
        return None


def _safe_logout(connection: Optional[imaplib.IMAP4]) -> None:
    if not connection:
        return
    try:
        connection.logout()
    except Exception:
        return
