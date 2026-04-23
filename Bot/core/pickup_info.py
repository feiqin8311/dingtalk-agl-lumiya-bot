# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Fill pickup info sheet in inbound notice workbook."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Dict, Optional, Sequence

from openpyxl import load_workbook

from .file_utils import parse_al0_code
from .openpyxl_patch import apply_openpyxl_merge_patch

SHEET_NAME = "提货信息表（必填）"

LABEL_MAP = {
    "AL0 NO. （必填）": "al0_no",
    "工厂名称（必填）": "factory_name",
    "提货地址(详细地址, 必填）": "pickup_address",
    "提货地省份（必填）": "pickup_province",
    "提货地城市（必填）": "pickup_city",
    "提货地行政区（必填）": "pickup_district",
    "提货地街道（必填）": "pickup_street",
    "预约到达工厂日期（必填）": "arrival_date",
    "联系人以及联系方式（必填）": "contact",
    "总箱数/总托数（CTNS/Pallets/Packages)（必填）": "ctns",
    "总毛重（KGS)（必填）": "weight",
    "总体积（CBM)（必填）": "volume",
}

DEFAULT_PICKUP_LOCATION = {
    "factory_name": "杭州易达工具有限公司",
    "pickup_address": "杭州市余杭区羊城路19号5幢4楼",
    "pickup_province": "浙江省",
    "pickup_city": "杭州市",
    "pickup_district": "余杭区",
    "pickup_street": "瓶窑镇",
}


def update_pickup_info(
    file_path: str,
    summary: Dict[str, float | str],
    inbound_code: Optional[str] = None,
    contact: Optional[str] = None,
    arrival_date: Optional[str] = None,
    pickup_location: Optional[Dict[str, str]] = None,
) -> Dict[str, object]:
    inbound_code = inbound_code or parse_al0_code(file_path)
    if not inbound_code:
        raise ValueError("无法解析进仓单号(AL0-xxxx)。")

    arrival_date = arrival_date or _next_monday_str()
    contact = contact or "王主管 +86 18989885025"

    values: Dict[str, object] = {
        "al0_no": inbound_code,
        "arrival_date": arrival_date,
        "contact": contact,
        "ctns": _format_ctns(summary.get("箱数")),
        "weight": _format_float(summary.get("总重量（kg）-箱子")),
        "volume": _format_float(summary.get("总体积（m³）-箱子")),
    }
    location = dict(DEFAULT_PICKUP_LOCATION)
    if pickup_location:
        location.update({k: v for k, v in pickup_location.items() if v is not None})
    values.update(location)

    apply_openpyxl_merge_patch()
    wb = load_workbook(file_path, keep_vba=True)
    try:
        ws = _pick_sheet(wb)
        missing = _fill_sheet(ws, values)
        wb.save(file_path)
    finally:
        wb.close()

    return {"updated": True, "missing_labels": missing, "inbound_code": inbound_code}


def update_pickup_info_multi(
    file_path: str,
    entries: Sequence[Dict[str, object]],
) -> Dict[str, object]:
    if not entries:
        raise ValueError("缺少提货信息表填充数据。")
    apply_openpyxl_merge_patch()
    wb = load_workbook(file_path, keep_vba=True)
    results = []
    try:
        template = _pick_sheet(wb)
        for idx, entry in enumerate(entries, start=1):
            title = entry.get("sheet_name") or f"地址{idx}"
            if idx == 1:
                template.title = _unique_sheet_title(wb, str(title))
                ws = template
            else:
                ws = wb.copy_worksheet(template)
                ws.title = _unique_sheet_title(wb, str(title))
            values = entry.get("values") or {}
            missing = _fill_sheet(ws, values)
            results.append({"sheet": ws.title, "missing_labels": missing})
        wb.save(file_path)
    finally:
        wb.close()
    return {"updated": True, "results": results}


def _pick_sheet(workbook):
    if SHEET_NAME in workbook.sheetnames:
        return workbook[SHEET_NAME]
    for name in workbook.sheetnames:
        if "提货信息表" in name:
            return workbook[name]
    raise ValueError(f"未找到工作表: {SHEET_NAME}")


def _unique_sheet_title(workbook, title: str) -> str:
    if title not in workbook.sheetnames:
        return title
    counter = 1
    while True:
        candidate = f"{title}_{counter}"
        if candidate not in workbook.sheetnames:
            return candidate
        counter += 1


def _find_label_cells(ws) -> Dict[str, Dict[str, int]]:
    labels = {normalize_label(k): k for k in LABEL_MAP.keys()}
    found = {}
    for row in ws.iter_rows(min_row=1, max_row=120, min_col=1, max_col=12):
        for cell in row:
            value = cell.value
            if value is None:
                continue
            normalized = normalize_label(str(value))
            if normalized in labels:
                original = labels[normalized]
                if original not in found:
                    found[original] = {"row": cell.row, "col": cell.col_idx}
    return found


def _fill_sheet(ws, values: Dict[str, object]) -> list:
    label_cells = _find_label_cells(ws)
    missing = []
    for label, key in LABEL_MAP.items():
        cell = label_cells.get(label)
        if not cell:
            missing.append(label)
            continue
        if key not in values:
            continue
        value = values[key]
        if key == "ctns":
            value = _format_ctns(value)
        elif key in ("weight", "volume"):
            value = _format_float(value)
        ws.cell(row=cell["row"], column=cell["col"] + 1, value=value)
    return missing


def normalize_label(value: str) -> str:
    text = str(value).strip()
    text = text.replace("（", "(").replace("）", ")")
    text = text.replace("，", ",")
    text = text.replace("\u00A0", "")
    text = re.sub(r"\s+", "", text)
    return text


def _next_monday_str() -> str:
    today = datetime.now().date()
    days_ahead = (7 - today.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    target = today + timedelta(days=days_ahead)
    return target.strftime("%Y-%m-%d")


def default_arrival_date() -> str:
    return _next_monday_str()


def _format_ctns(value) -> str:
    if value is None:
        return ""
    try:
        num = float(value)
    except Exception:
        return str(value)
    if num.is_integer():
        return str(int(num))
    return str(round(num, 2))


def _format_float(value) -> str:
    if value is None:
        return ""
    try:
        num = float(value)
    except Exception:
        return str(value)
    return str(round(num, 2))
