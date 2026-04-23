# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Minimal DingTalk OpenAPI helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Dict
from pathlib import Path

from .. import config

# Allow shared Common API usage if available.
_common_path = Path(__file__).resolve().parents[3] / "Common"
if str(_common_path) not in sys.path:
    sys.path.insert(0, str(_common_path))

try:
    from Api_Library.dingtalk_client import DingTalkNotifier
except Exception:  # pragma: no cover - optional shared dependency
    DingTalkNotifier = None

_COMMON_NOTIFIER = (
    DingTalkNotifier(
        app_key=config.CLIENT_ID,
        app_secret=config.CLIENT_SECRET,
        robot_code=config.ROBOT_CODE,
        group_webhook=config.AGL_GROUP_WEBHOOK,
        group_secret=config.AGL_GROUP_SECRET,
    )
    if DingTalkNotifier
    else None
)

_TOKEN_CACHE: Dict[str, Any] = {"access_token": None, "expires_at": 0}


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str] | None = None) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"请求失败: {exc.code} {exc.reason}. {detail}") from exc
    if not body:
        return {}
    return json.loads(body)


def _post_raw(url: str, data: bytes, headers: Dict[str, str]) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=data, method="POST")
    for key, value in headers.items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"请求失败: {exc.code} {exc.reason}. {detail}") from exc
    if not body:
        return {}
    return json.loads(body)


def get_access_token() -> str:
    if _TOKEN_CACHE["access_token"] and time.time() < _TOKEN_CACHE["expires_at"] - 60:
        return _TOKEN_CACHE["access_token"]

    if not config.CLIENT_ID or not config.CLIENT_SECRET:
        raise RuntimeError("缺少 CLIENT_ID/CLIENT_SECRET，无法获取 accessToken。")

    payload = {"appKey": config.CLIENT_ID, "appSecret": config.CLIENT_SECRET}
    result = _post_json(config.DINGTALK_TOKEN_URL, payload)
    token = result.get("accessToken") or result.get("access_token")
    if not token:
        raise RuntimeError(f"获取 accessToken 失败: {result}")
    expires_in = result.get("expireIn") or result.get("expires_in") or 7200
    _TOKEN_CACHE["access_token"] = token
    _TOKEN_CACHE["expires_at"] = time.time() + int(expires_in)
    return token


def get_download_url(download_code: str, robot_code: str | None = None) -> str:
    token = get_access_token()
    headers = {"x-acs-dingtalk-access-token": token}
    payload = {"downloadCode": download_code}
    if robot_code:
        payload["robotCode"] = robot_code
    elif config.ROBOT_CODE:
        payload["robotCode"] = config.ROBOT_CODE
    try:
        result = _post_json(
            config.DINGTALK_FILE_DOWNLOAD_URL,
            payload,
            headers=headers,
        )
    except RuntimeError as exc:
        # If a wrong robotCode is supplied, retry without robotCode.
        if "invalidParameter.robotCode.downloadCode" in str(exc) and "robotCode" in payload:
            fallback_payload = {"downloadCode": download_code}
            result = _post_json(
                config.DINGTALK_FILE_DOWNLOAD_URL,
                fallback_payload,
                headers=headers,
            )
        else:
            raise
    download_url = result.get("downloadUrl") or result.get("download_url")
    if not download_url:
        raise RuntimeError(f"获取下载链接失败: {result}")
    return download_url


def download_file(download_url: str, dest_path: str) -> str:
    req = urllib.request.Request(download_url, method="GET")
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    with open(dest_path, "wb") as f:
        f.write(data)
    return dest_path


def download_file_by_code(download_code: str, dest_path: str, robot_code: str | None = None) -> str:
    url = get_download_url(download_code, robot_code=robot_code)
    return download_file(url, dest_path)


def _build_multipart_formdata(field_name: str, file_path: str) -> tuple[str, bytes]:
    boundary = uuid.uuid4().hex
    filename = os.path.basename(file_path)
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    with open(file_path, "rb") as f:
        file_data = f.read()

    lines = []
    lines.append(f"--{boundary}\r\n".encode("utf-8"))
    lines.append(
        (
            f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    lines.append(file_data)
    lines.append(b"\r\n")
    lines.append(f"--{boundary}--\r\n".encode("utf-8"))
    return boundary, b"".join(lines)


def upload_media(file_path: str, media_type: str = "image") -> str:
    token = get_access_token()
    query = urllib.parse.urlencode({"access_token": token, "type": media_type})
    url = f"https://oapi.dingtalk.com/media/upload?{query}"
    boundary, body = _build_multipart_formdata("media", file_path)
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    result = _post_raw(url, body, headers)
    media_id = result.get("media_id") or result.get("mediaId")
    if not media_id:
        raise RuntimeError(f"上传媒体失败: {result}")
    return media_id


def upload_message_file(file_path: str) -> str:
    token = get_access_token()
    url = f"{config.DINGTALK_API_BASE_URL}/v1.0/robot/messageFiles/upload"
    boundary, body = _build_multipart_formdata("media", file_path)
    headers = {
        "Content-Type": f"multipart/form-data; boundary={boundary}",
        "x-acs-dingtalk-access-token": token,
    }
    result = _post_raw(url, body, headers)
    media_id = result.get("media_id") or result.get("mediaId")
    if not media_id:
        raise RuntimeError(f"上传文件失败: {result}")
    return media_id


def send_session_text(session_webhook: str, text: str) -> Dict[str, Any]:
    return _post_json(session_webhook, {"msgtype": "text", "text": {"content": text}})


def send_session_text_with_at(
    session_webhook: str,
    text: str,
    at_user_ids: list[str] | None = None,
    at_all: bool = False,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"msgtype": "text", "text": {"content": text}}
    if at_user_ids or at_all:
        payload["at"] = {"atUserIds": at_user_ids or [], "isAtAll": bool(at_all)}
    return _post_json(session_webhook, payload)


def send_robot_text_with_at_mobiles(
    webhook_url: str,
    text: str,
    at_mobiles: list[str] | None = None,
    at_all: bool = False,
    secret: str | None = None,
) -> Dict[str, Any]:
    if _COMMON_NOTIFIER:
        return _COMMON_NOTIFIER.send_group_text(
            text,
            webhook_url=webhook_url,
            at_mobiles=at_mobiles,
            at_all=at_all,
            secret=secret,
        )
    secret = secret if secret is not None else (config.AGL_GROUP_SECRET or None)
    if secret:
        webhook_url = _sign_webhook_url(webhook_url, secret)
    payload: Dict[str, Any] = {"msgtype": "text", "text": {"content": text}}
    if at_mobiles or at_all:
        payload["at"] = {"atMobiles": at_mobiles or [], "isAtAll": bool(at_all)}
    return _post_json(webhook_url, payload)


def _sign_webhook_url(webhook_url: str, secret: str) -> str:
    timestamp = str(int(time.time() * 1000))
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    sign = base64.b64encode(hmac_code).decode("utf-8")
    parsed = urllib.parse.urlparse(webhook_url)
    params = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
    params.update({"timestamp": timestamp, "sign": sign})
    new_query = urllib.parse.urlencode(params)
    return urllib.parse.urlunparse(parsed._replace(query=new_query))


def send_robot_single_chat_text(
    user_id: str,
    text: str,
    robot_code: str | None = None,
) -> Dict[str, Any]:
    """使用企业内部机器人发送单聊文本消息给指定用户。
    
    Args:
        user_id: 目标用户的钉钉 userId
        text: 消息内容
        robot_code: 机器人代码（默认使用 config.ROBOT_CODE）
    """
    if _COMMON_NOTIFIER:
        return _COMMON_NOTIFIER.send_user_text(user_id, text, robot_code=robot_code)
    token = get_access_token()
    robot_code = robot_code or config.ROBOT_CODE
    if not robot_code:
        raise RuntimeError("缺少 ROBOT_CODE，无法发送单聊消息。")

    url = f"{config.DINGTALK_API_BASE_URL}/v1.0/robot/oToMessages/batchSend"
    payload = {
        "robotCode": robot_code,
        "userIds": [user_id],
        "msgKey": "sampleText",
        "msgParam": json.dumps({"content": text}),
    }
    headers = {"x-acs-dingtalk-access-token": token}
    result = _post_json(url, payload, headers=headers)
    return result


def send_robot_single_chat_file(
    user_id: str,
    file_path: str,
    robot_code: str | None = None,
) -> Dict[str, Any]:
    """使用企业内部机器人发送单聊文件消息给指定用户。
    
    Args:
        user_id: 目标用户的钉钉 userId
        file_path: 文件路径
        robot_code: 机器人代码（默认使用 config.ROBOT_CODE）
    """
    if _COMMON_NOTIFIER:
        return _COMMON_NOTIFIER.send_user_file(user_id, file_path, robot_code=robot_code)
    token = get_access_token()
    robot_code = robot_code or config.ROBOT_CODE
    if not robot_code:
        raise RuntimeError("缺少 ROBOT_CODE，无法发送单聊消息。")

    # 上传文件获取 mediaId
    try:
        media_id = upload_message_file(file_path)
    except Exception:
        media_id = upload_media(file_path, media_type="file")

    filename = os.path.basename(file_path)
    url = f"{config.DINGTALK_API_BASE_URL}/v1.0/robot/oToMessages/batchSend"
    payload = {
        "robotCode": robot_code,
        "userIds": [user_id],
        "msgKey": "sampleFile",
        "msgParam": json.dumps(
            {
                "mediaId": media_id,
                "fileName": filename,
                "fileType": _guess_file_type(file_path),
            }
        ),
    }
    headers = {"x-acs-dingtalk-access-token": token}
    result = _post_json(url, payload, headers=headers)
    return result


def send_session_markdown(session_webhook: str, title: str, text: str) -> Dict[str, Any]:
    return _post_json(session_webhook, {"msgtype": "markdown", "markdown": {"title": title, "text": text}})


def _guess_file_type(file_path: str) -> str:
    ext = os.path.splitext(file_path)[1].lower()
    if ext in {".doc", ".docx"}:
        return "doc"
    if ext in {".xls", ".xlsx", ".xlsm"}:
        return "xls"
    if ext in {".ppt", ".pptx"}:
        return "ppt"
    if ext == ".pdf":
        return "pdf"
    if ext in {".zip", ".rar", ".7z"}:
        return "zip"
    if ext in {".png", ".jpg", ".jpeg", ".gif", ".bmp"}:
        return "image"
    if ext in {".txt", ".log"}:
        return "txt"
    return "file"


def send_session_file(session_webhook: str, file_path: str) -> Dict[str, Any]:
    try:
        media_id = upload_message_file(file_path)
    except Exception:
        media_id = upload_media(file_path, media_type="file")
    filename = os.path.basename(file_path)
    payload = {"msgtype": "file", "file": {"mediaId": media_id, "fileName": filename, "fileType": _guess_file_type(file_path)}}
    result = _post_json(session_webhook, payload)
    if not result:
        raise RuntimeError("发送文件失败: 返回为空")
    errcode = result.get("errcode")
    if errcode not in (None, 0):
        raise RuntimeError(f"发送文件失败: {result}")
    if result.get("code") not in (None, "SUCCESS"):
        raise RuntimeError(f"发送文件失败: {result}")
    return result
