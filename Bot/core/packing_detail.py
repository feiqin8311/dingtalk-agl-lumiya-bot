# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Packing detail helpers for SKU-level summaries."""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

import pandas as pd

from .. import config


def _normalize_header(value: str) -> str:
    text = str(value or "").strip()
    text = text.replace("（", "(").replace("）", ")")
    text = text.replace("\u00A0", "")
    text = text.replace("*", "")
    text = re.sub(r"\s+", "", text)
    return text


def _normalize_text(value) -> str:
    if value is None:
        return ""
    if pd.isna(value):
        return ""
    if isinstance(value, (int, float)):
        num = float(value)
        if pd.isna(num):
            return ""
        if num.is_integer():
            return str(int(num))
        return str(value).strip()
    text = str(value).strip()
    if text.lower() == "nan":
        return ""
    if re.fullmatch(r"\d+\.0", text):
        return text[:-2]
    return text


def _to_float(value):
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


ALT_HEADERS = {
    _normalize_header("总重量(kg)-箱子"): "总重量（kg）-箱子",
    _normalize_header("总重量(kg) - 箱子"): "总重量（kg）-箱子",
    _normalize_header("总体积(m³)-箱子"): "总体积（m³）-箱子",
    _normalize_header("总体积(m³) - 箱子"): "总体积（m³）-箱子",
    _normalize_header("总体积(m3)-箱子"): "总体积（m³）-箱子",
}


def _find_header_row(df: pd.DataFrame, headers: Tuple[str, ...], max_scan: int = 50) -> Tuple[int, Dict[str, int]]:
    target = {_normalize_header(h): h for h in headers}
    max_idx = min(max_scan, len(df))
    for idx in range(max_idx):
        row = df.iloc[idx]
        mapping = {}
        for col_idx, value in enumerate(row):
            if value is None or value == "":
                continue
            norm = _normalize_header(value)
            if norm in target:
                mapping[target[norm]] = col_idx
            elif norm in ALT_HEADERS:
                mapping[ALT_HEADERS[norm]] = col_idx
        if len(mapping) == len(headers):
            return idx, mapping
    raise ValueError(f"未找到所需列: {headers}")


def _pick_sheet_name(excel_path: str, sheet_name: str) -> str:
    excel_file = pd.ExcelFile(excel_path)
    if sheet_name in excel_file.sheet_names:
        return sheet_name
    for name in excel_file.sheet_names:
        if "装箱" in name:
            return name
    raise ValueError(f"未找到工作表: {sheet_name}")


def summarize_by_sku(
    excel_path: str,
    shipment_nos: set[str] | None = None,
    shipment_header: str | None = None,
    include_shipment_no: bool = False,
) -> List[Dict[str, object]]:
    sheet = _pick_sheet_name(excel_path, config.PACKING_SHEET_NAME)
    df = pd.read_excel(excel_path, sheet_name=sheet, header=None, dtype=object)
    headers = [config.PACKING_SKU_HEADER, "箱数", "总重量（kg）-箱子", "总体积（m³）-箱子"]
    shipment_header = shipment_header or getattr(config, "PACKING_SHIPMENT_NO_HEADER", "发货单号")
    if shipment_nos is not None or include_shipment_no:
        headers = [shipment_header] + headers
    header_row, col_map = _find_header_row(df, tuple(headers))

    results: List[Dict[str, object]] = []
    if shipment_nos is not None:
        shipment_nos = {_normalize_text(x) for x in shipment_nos if _normalize_text(x)}

    shipment_series = None
    if shipment_nos is not None or include_shipment_no:
        raw_series = df.iloc[header_row + 1 :, col_map[shipment_header]].apply(_normalize_text)
        shipment_series = raw_series.replace("", pd.NA).ffill()

    for offset, idx in enumerate(range(header_row + 1, len(df))):
        row = df.iloc[idx]
        shipment_no = None
        if shipment_nos is not None or include_shipment_no:
            shipment_no = shipment_series.iat[offset] if shipment_series is not None else ""
            shipment_no = _normalize_text(shipment_no)
            if not shipment_no:
                continue
            if shipment_nos is not None and shipment_no not in shipment_nos:
                continue
        sku = row[col_map[config.PACKING_SKU_HEADER]]
        if sku is None or sku == "":
            continue
        ctns = _to_float(row[col_map["箱数"]]) or 0.0
        weight = _to_float(row[col_map["总重量（kg）-箱子"]]) or 0.0
        volume = _to_float(row[col_map["总体积（m³）-箱子"]]) or 0.0
        entry = {
            "sku": _normalize_text(sku),
            "箱数": ctns,
            "总重量（kg）-箱子": weight,
            "总体积（m³）-箱子": volume,
        }
        if include_shipment_no or shipment_nos is not None:
            entry["shipment_no"] = shipment_no
        results.append(entry)
    return results


def extract_first_value(excel_path: str, header_name: str) -> str:
    excel_file = pd.ExcelFile(excel_path)
    sheet = config.PACKING_SHEET_NAME
    if sheet not in excel_file.sheet_names:
        raise ValueError(f"未找到工作表: {sheet}")
    df = pd.read_excel(excel_path, sheet_name=sheet, header=0, dtype=object)
    columns_map = {_normalize_header(col): col for col in df.columns}
    target = _normalize_header(header_name)
    if target not in columns_map:
        raise ValueError(f"未找到所需列: ({header_name!r},)")
    col_name = columns_map[target]
    for value in df[col_name].tolist():
        text = _normalize_text(value)
        if text:
            return text
    raise ValueError(f"{header_name} 列未找到有效值。")
