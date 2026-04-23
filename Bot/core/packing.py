# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Packing info helpers for shipment Excel."""

from __future__ import annotations

import re
from typing import Dict, Iterable, Tuple

from openpyxl import load_workbook

from .. import config

REQUIRED_HEADERS = (
    "发货数量",
    "箱数",
    "总重量（kg）-箱子",
    "总体积（m³）-箱子",
)

NAME_HEADERS = (
    "品名",
    "品名(中文)",
    "商品名称",
)


def _normalize_header(value: str) -> str:
    text = str(value).strip()
    text = text.replace("（", "(").replace("）", ")")
    text = text.replace("\u00A0", "")
    text = re.sub(r"\s+", "", text)
    return text


ALT_HEADERS = {
    _normalize_header("总重量(kg)-箱子"): "总重量（kg）-箱子",
    _normalize_header("总重量(kg) - 箱子"): "总重量（kg）-箱子",
    _normalize_header("总体积(m³)-箱子"): "总体积（m³）-箱子",
    _normalize_header("总体积(m³) - 箱子"): "总体积（m³）-箱子",
    _normalize_header("总体积(m3)-箱子"): "总体积（m³）-箱子",
}

ALT_NAME_HEADERS = {
    _normalize_header("品名（中文）"): "品名(中文)",
}


def _to_float(value) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        cleaned = re.sub(r"[^0-9.+-]", "", cleaned)
        if not cleaned:
            return None
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _find_header_row(rows: Iterable[Tuple], max_scan: int = 50) -> Tuple[int, Dict[str, int]]:
    required_norm = {_normalize_header(x): x for x in REQUIRED_HEADERS}
    for idx, row in enumerate(rows, start=1):
        if idx > max_scan:
            break
        norm_map = {}
        for col_idx, value in enumerate(row, start=1):
            if value is None or value == "":
                continue
            norm_value = _normalize_header(value)
            if not norm_value:
                continue
            norm_map[norm_value] = col_idx
        normalized_keys = set(norm_map.keys())
        for alt_key, canonical in ALT_HEADERS.items():
            if alt_key in normalized_keys:
                normalized_keys.add(_normalize_header(canonical))
        if all(key in normalized_keys for key in required_norm):
            col_map = {}
            for norm_value, col_idx in norm_map.items():
                if norm_value in required_norm:
                    col_map[required_norm[norm_value]] = col_idx
                elif norm_value in ALT_HEADERS:
                    col_map[ALT_HEADERS[norm_value]] = col_idx
            if len(col_map) == len(REQUIRED_HEADERS):
                return idx, col_map
    raise ValueError("未找到包含所需列名的表头。")


def _pick_sheet(workbook, sheet_name: str):
    if sheet_name in workbook.sheetnames:
        return workbook[sheet_name]
    for name in workbook.sheetnames:
        if "装箱" in name:
            return workbook[name]
    raise ValueError(f"未找到工作表: {sheet_name}")


def _find_name_col(header_row: Tuple) -> int | None:
    name_norm = {_normalize_header(x): x for x in NAME_HEADERS}
    for col_idx, value in enumerate(header_row, start=1):
        if value is None or value == "":
            continue
        norm_value = _normalize_header(value)
        if norm_value in name_norm or norm_value in ALT_NAME_HEADERS:
            return col_idx
    return None


def summarize_packing_info(excel_path: str, sheet_name: str | None = None) -> Dict[str, float | str]:
    sheet_name = sheet_name or config.PACKING_SHEET_NAME
    wb = load_workbook(excel_path, data_only=True)
    try:
        ws = _pick_sheet(wb, sheet_name)
        rows = list(ws.iter_rows(values_only=True))
        header_row, col_map = _find_header_row(rows)
        name_col = _find_name_col(rows[header_row - 1])
        sums = {key: 0.0 for key in REQUIRED_HEADERS}
        first_name = None
        for row in rows[header_row:]:
            if all(row[col_map[key] - 1] in (None, "") for key in REQUIRED_HEADERS):
                continue
            for key in REQUIRED_HEADERS:
                val = _to_float(row[col_map[key] - 1])
                if val is None:
                    continue
                sums[key] += val
            if name_col and not first_name:
                candidate = row[name_col - 1]
                if candidate not in (None, ""):
                    first_name = str(candidate).strip()
        for key in ("发货数量", "箱数"):
            try:
                num = float(sums[key])
            except Exception:
                continue
            sums[key] = int(round(num))
        for key in ("总重量（kg）-箱子", "总体积（m³）-箱子"):
            try:
                num = float(sums[key])
            except Exception:
                continue
            sums[key] = f"{num:.2f}"
        if first_name:
            sums["品名_首值"] = first_name
        return sums
    finally:
        wb.close()
