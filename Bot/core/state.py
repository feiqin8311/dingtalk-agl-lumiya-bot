# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Simple JSON state for Agl workflow."""

from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Optional

from .. import config

_GLOBAL_USER_KEY = "__global__"


def _user_key(user_id: Optional[str]) -> str:
    return str(user_id) if user_id else _GLOBAL_USER_KEY


def _is_shipment_entry(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    return any(key in value for key in ("order_no", "code", "folder_path", "created_at"))


def _get_user_mapping(state: Dict[str, Any], key: str) -> Dict[str, Any]:
    value = state.get(key)
    if _is_shipment_entry(value):
        # Migrate legacy single-entry format into per-user mapping.
        return {_GLOBAL_USER_KEY: value}
    if isinstance(value, dict):
        return value
    return {}


def _set_user_mapping(state: Dict[str, Any], key: str, mapping: Dict[str, Any]) -> None:
    state[key] = mapping


def _load_state() -> Dict[str, Any]:
    if not config.STATE_FILE_PATH or not os.path.exists(config.STATE_FILE_PATH):
        return {}
    try:
        with open(config.STATE_FILE_PATH, 'r', encoding='utf-8') as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_state(state: Dict[str, Any]) -> None:
    if not config.STATE_FILE_PATH:
        return
    os.makedirs(os.path.dirname(config.STATE_FILE_PATH), exist_ok=True)
    tmp_path = f"{config.STATE_FILE_PATH}.tmp"
    with open(tmp_path, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, config.STATE_FILE_PATH)


def set_last_shipment(
    order_no: str,
    code: str,
    remark: str,
    folder_path: str,
    base_dir: str,
    excel_path: str,
    sheet_name: str,
    user_id: Optional[str] = None,
) -> None:
    state = _load_state()
    entry = {
        'order_no': order_no,
        'code': code,
        'remark': remark,
        'folder_path': folder_path,
        'base_dir': base_dir,
        'excel_path': excel_path,
        'sheet_name': sheet_name,
        'created_at': int(time.time()),
    }
    mapping = _get_user_mapping(state, 'last_shipment')
    mapping[_user_key(user_id)] = entry
    _set_user_mapping(state, 'last_shipment', mapping)
    _save_state(state)


def set_pending_excel(
    sender_user_id: str,
    order_no: str,
    code: str,
    remark: str,
    folder_path: str,
    base_dir: str,
    excel_path: str,
    sheet_name: str,
) -> None:
    state = _load_state()
    pending = state.get('pending_excel', {})
    pending[str(sender_user_id)] = {
        'order_no': order_no,
        'code': code,
        'remark': remark,
        'folder_path': folder_path,
        'base_dir': base_dir,
        'excel_path': excel_path,
        'sheet_name': sheet_name,
        'created_at': int(time.time()),
    }
    state['pending_excel'] = pending
    _save_state(state)


def get_pending_excel(sender_user_id: str) -> Optional[Dict[str, Any]]:
    state = _load_state()
    pending = state.get('pending_excel', {})
    return pending.get(str(sender_user_id))


def clear_pending_excel(sender_user_id: str) -> None:
    state = _load_state()
    pending = state.get('pending_excel', {})
    if str(sender_user_id) in pending:
        pending.pop(str(sender_user_id), None)
        state['pending_excel'] = pending
        _save_state(state)


def clear_all_pending_excel() -> None:
    state = _load_state()
    if 'pending_excel' in state:
        state.pop('pending_excel', None)
        _save_state(state)


def set_pending_ready_date(user_id: str, expected_date: str, action: Optional[str] = None) -> None:
    if not user_id or not expected_date:
        return
    state = _load_state()
    pending = state.get('pending_ready_date')
    if _is_shipment_entry(pending):
        pending = {_GLOBAL_USER_KEY: pending}
    if not isinstance(pending, dict):
        pending = {}
    pending[_user_key(user_id)] = {
        'expected_date': expected_date,
        'action': action,
        'created_at': int(time.time()),
    }
    state['pending_ready_date'] = pending
    _save_state(state)


def get_pending_ready_date(user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    state = _load_state()
    pending = state.get('pending_ready_date')
    if isinstance(pending, dict):
        return pending.get(_user_key(user_id))
    return None


def clear_pending_ready_date(user_id: Optional[str] = None) -> None:
    state = _load_state()
    pending = state.get('pending_ready_date')
    if not isinstance(pending, dict):
        return
    key = _user_key(user_id)
    if key in pending:
        pending.pop(key, None)
        state['pending_ready_date'] = pending
        _save_state(state)


def get_last_shipment(user_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    state = _load_state()
    last = state.get('last_shipment')
    if _is_shipment_entry(last):
        return last
    if isinstance(last, dict):
        return last.get(_user_key(user_id))
    return None


def set_pickup_arrival_date(user_id: str, date_str: str) -> None:
    if not user_id or not date_str:
        return
    state = _load_state()
    mapping = _get_user_mapping(state, 'last_shipment')
    key = _user_key(user_id)
    entry = mapping.get(key) or {'created_at': int(time.time())}
    entry['pickup_arrival_date'] = date_str
    mapping[key] = entry
    _set_user_mapping(state, 'last_shipment', mapping)
    _save_state(state)


def get_pickup_arrival_date(user_id: Optional[str] = None) -> Optional[str]:
    last = get_last_shipment(user_id)
    if not last:
        return None
    return last.get('pickup_arrival_date')


def update_last_shipment_summary(
    summary: Dict[str, Any],
    source_path: Optional[str] = None,
    user_id: Optional[str] = None,
) -> None:
    state = _load_state()
    mapping = _get_user_mapping(state, 'last_shipment')
    key = _user_key(user_id)
    last = mapping.get(key)
    if not last:
        return
    last['packing_summary'] = summary
    if source_path:
        last['packing_source'] = source_path
    last['summary_at'] = int(time.time())
    mapping[key] = last
    _set_user_mapping(state, 'last_shipment', mapping)
    _save_state(state)


def set_last_session_webhook(session_webhook: Optional[str], user_id: Optional[str] = None) -> None:
    if not session_webhook:
        return
    state = _load_state()
    mapping = _get_user_mapping(state, 'last_session_webhook')
    mapping[_user_key(user_id)] = session_webhook
    _set_user_mapping(state, 'last_session_webhook', mapping)
    _save_state(state)


def get_last_session_webhook(user_id: Optional[str] = None) -> Optional[str]:
    state = _load_state()
    value = state.get('last_session_webhook')
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get(_user_key(user_id))
    return None


def set_shipment_id(user_id: str, shipment_id: str) -> None:
    if not shipment_id:
        return
    state = _load_state()
    mapping = _get_user_mapping(state, 'shipment_id')
    mapping[_user_key(user_id)] = shipment_id
    _set_user_mapping(state, 'shipment_id', mapping)
    _save_state(state)


def get_shipment_id(user_id: Optional[str] = None) -> Optional[str]:
    state = _load_state()
    value = state.get('shipment_id')
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return value.get(_user_key(user_id))
    return None
