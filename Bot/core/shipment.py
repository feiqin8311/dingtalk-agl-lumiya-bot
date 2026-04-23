# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Shipment helpers for extracting shipment number from Excel."""

from __future__ import annotations

import re
from typing import Dict, Optional, Tuple, List

from openpyxl import load_workbook

from .. import config


def _normalize_header(value: str) -> str:
    text = str(value or "").strip()
    text = text.replace("（", "(").replace("）", ")")
    text = text.replace("\u00A0", "")
    text = re.sub(r"\s+", "", text)
    return text


def _find_header_row(rows, header_name: str, max_scan: int = 50) -> Tuple[int, int]:
    target = _normalize_header(header_name)
    for idx, row in enumerate(rows, start=1):
        if idx > max_scan:
            break
        for col_idx, value in enumerate(row, start=1):
            if value is None or value == "":
                continue
            if _normalize_header(value) == target:
                return idx, col_idx
    raise ValueError(f"未找到列名: {header_name}")


def _find_header_row_multi(rows, headers: Tuple[str, ...], max_scan: int = 50) -> Tuple[int, Dict[str, int]]:
    """查找包含多个列名的表头行。
    
    headers 中的每个元素可以是：
    - 单个字符串：必须精确匹配
    - 元组形式 (主列名, 备选列名1, 备选列名2, ...)：按顺序尝试匹配
    
    返回的 mapping 使用第一个列名（主列名）作为 key。
    """
    # 构建查找映射：{规范化列名: 主列名}
    target: Dict[str, str] = {}
    primary_headers: List[str] = []  # 用于确定需要匹配的数量
    for h in headers:
        if isinstance(h, tuple):
            # 元组形式的备选列名
            primary = h[0]
            primary_headers.append(primary)
            for alt in h:
                target[_normalize_header(alt)] = primary
        else:
            # 单个字符串
            primary_headers.append(h)
            target[_normalize_header(h)] = h
    
    for idx, row in enumerate(rows, start=1):
        if idx > max_scan:
            break
        mapping: Dict[str, int] = {}
        for col_idx, value in enumerate(row, start=1):
            if value is None or value == "":
                continue
            norm = _normalize_header(value)
            if norm in target:
                primary_key = target[norm]
                # 只记录第一个匹配的列（避免备选列覆盖主列）
                if primary_key not in mapping:
                    mapping[primary_key] = col_idx
        if len(mapping) == len(primary_headers):
            return idx, mapping
    raise ValueError(f"未找到列名: {headers}")


def _pick_sheet(workbook, sheet_name: str):
    if sheet_name in workbook.sheetnames:
        return workbook[sheet_name]
    for name in workbook.sheetnames:
        if sheet_name in name:
            return workbook[name]
    return None


def _extract_first_value(
    excel_path: str,
    sheet_name: str,
    header_name: str,
) -> str:
    wb = load_workbook(excel_path, data_only=True)
    try:
        ws = _pick_sheet(wb, sheet_name)
        if ws is None:
            raise ValueError(f"未找到工作表: {sheet_name}")
        rows = list(ws.iter_rows(values_only=True))
        header_row, col_idx = _find_header_row(rows, header_name)
        for row in rows[header_row:]:
            value = row[col_idx - 1]
            if value is None or value == "":
                continue
            text = str(value).strip()
            if text:
                return text
        raise ValueError(f"{header_name} 列未找到有效值。")
    finally:
        wb.close()


def extract_shipment_no(
    excel_path: str,
    sheet_name: Optional[str] = None,
    header_name: Optional[str] = None,
) -> str:
    sheet_name = sheet_name or config.AGL_SHIPMENT_DETAIL_SHEET
    header_name = header_name or config.AGL_SHIPMENT_NO_HEADER
    return _extract_first_value(excel_path, sheet_name, header_name)


def extract_shipment_warehouse(
    excel_path: str,
    sheet_name: Optional[str] = None,
    header_name: Optional[str] = None,
) -> str:
    sheet_name = sheet_name or config.AGL_SHIPMENT_DETAIL_SHEET
    header_name = header_name or config.AGL_SHIPMENT_WAREHOUSE_HEADER
    return _extract_first_value(excel_path, sheet_name, header_name)


def extract_shipment_warehouses(
    excel_path: str,
    sheet_name: Optional[str] = None,
    header_name: Optional[str] = None,
) -> List[str]:
    sheet_name = sheet_name or config.AGL_SHIPMENT_DETAIL_SHEET
    header_name = header_name or config.AGL_SHIPMENT_WAREHOUSE_HEADER

    wb = load_workbook(excel_path, data_only=True)
    try:
        ws = _pick_sheet(wb, sheet_name)
        if ws is None:
            raise ValueError(f"未找到工作表: {sheet_name}")
        rows = list(ws.iter_rows(values_only=True))
        header_row, col_idx = _find_header_row(rows, header_name)
        results: List[str] = []
        seen = set()
        for row in rows[header_row:]:
            value = row[col_idx - 1]
            if value is None or value == "":
                continue
            text = str(value).strip()
            if not text or text in seen:
                continue
            seen.add(text)
            results.append(text)
        return results
    finally:
        wb.close()


def extract_shipment_numbers_by_warehouse(
    excel_path: str,
    target_warehouse: str,
    sheet_name: Optional[str] = None,
    shipment_header: Optional[str] = None,
    warehouse_header: Optional[str] = None,
) -> List[str]:
    sheet_name = sheet_name or config.AGL_SHIPMENT_DETAIL_SHEET
    shipment_header = shipment_header or config.AGL_SHIPMENT_NO_HEADER
    warehouse_header = warehouse_header or config.AGL_SHIPMENT_WAREHOUSE_HEADER

    wb = load_workbook(excel_path, data_only=True)
    try:
        ws = _pick_sheet(wb, sheet_name)
        if ws is None:
            raise ValueError(f"未找到工作表: {sheet_name}")
        rows = list(ws.iter_rows(values_only=True))
        # 使用元组支持备选列名：如果"发货仓库（单据明细）"找不到，尝试"发货仓库（单据）"
        warehouse_alternatives = (warehouse_header, "发货仓库（单据）")
        header_row, col_map = _find_header_row_multi(rows, (shipment_header, warehouse_alternatives))
        results: List[str] = []
        seen = set()
        for row in rows[header_row:]:
            shipment_cell = row[col_map[shipment_header] - 1]
            warehouse_cell = row[col_map[warehouse_header] - 1]
            if not shipment_cell or not warehouse_cell:
                continue
            shipment_no = str(shipment_cell).strip()
            warehouse_text = str(warehouse_cell).strip()
            if not shipment_no or not warehouse_text:
                continue
            if target_warehouse in warehouse_text and shipment_no not in seen:
                seen.add(shipment_no)
                results.append(shipment_no)
        return results
    finally:
        wb.close()


def extract_shipment_numbers_grouped(
    excel_path: str,
    sheet_name: Optional[str] = None,
    shipment_header: Optional[str] = None,
    warehouse_header: Optional[str] = None,
) -> Dict[str, List[str]]:
    sheet_name = sheet_name or config.AGL_SHIPMENT_DETAIL_SHEET
    shipment_header = shipment_header or config.AGL_SHIPMENT_NO_HEADER
    warehouse_header = warehouse_header or config.AGL_SHIPMENT_WAREHOUSE_HEADER

    wb = load_workbook(excel_path, data_only=True)
    try:
        ws = _pick_sheet(wb, sheet_name)
        if ws is None:
            raise ValueError(f"未找到工作表: {sheet_name}")
        rows = list(ws.iter_rows(values_only=True))
        # 使用元组支持备选列名
        warehouse_alternatives = (warehouse_header, "发货仓库（单据）")
        header_row, col_map = _find_header_row_multi(rows, (shipment_header, warehouse_alternatives))
        grouped: Dict[str, List[str]] = {}
        seen = set()
        for row in rows[header_row:]:
            shipment_cell = row[col_map[shipment_header] - 1]
            warehouse_cell = row[col_map[warehouse_header] - 1]
            if not shipment_cell or not warehouse_cell:
                continue
            shipment_no = str(shipment_cell).strip()
            warehouse_text = str(warehouse_cell).strip()
            if not shipment_no or not warehouse_text:
                continue
            key = (shipment_no, warehouse_text)
            if key in seen:
                continue
            seen.add(key)
            grouped.setdefault(warehouse_text, []).append(shipment_no)
        return grouped
    finally:
        wb.close()


def extract_shipment_no_warehouse_map(
    excel_path: str,
    sheet_name: Optional[str] = None,
    shipment_header: Optional[str] = None,
    warehouse_header: Optional[str] = None,
) -> Dict[str, str]:
    sheet_name = sheet_name or config.AGL_SHIPMENT_DETAIL_SHEET
    shipment_header = shipment_header or config.AGL_SHIPMENT_NO_HEADER
    warehouse_header = warehouse_header or config.AGL_SHIPMENT_WAREHOUSE_HEADER

    wb = load_workbook(excel_path, data_only=True)
    try:
        ws = _pick_sheet(wb, sheet_name)
        if ws is None:
            raise ValueError(f"未找到工作表: {sheet_name}")
        rows = list(ws.iter_rows(values_only=True))
        # 使用元组支持备选列名
        warehouse_alternatives = (warehouse_header, "发货仓库（单据）")
        header_row, col_map = _find_header_row_multi(rows, (shipment_header, warehouse_alternatives))
        mapping: Dict[str, str] = {}
        for row in rows[header_row:]:
            shipment_cell = row[col_map[shipment_header] - 1]
            warehouse_cell = row[col_map[warehouse_header] - 1]
            if not shipment_cell or not warehouse_cell:
                continue
            shipment_no = str(shipment_cell).strip()
            warehouse_text = str(warehouse_cell).strip()
            if not shipment_no or not warehouse_text:
                continue
            if shipment_no not in mapping:
                mapping[shipment_no] = warehouse_text
        return mapping
    finally:
        wb.close()
