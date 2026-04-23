# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Supplier lookup helpers."""

from __future__ import annotations

import re
from typing import Dict, List

import pandas as pd

from .. import config


def _normalize_header(value: str) -> str:
    text = str(value or "").strip()
    text = text.replace("（", "(").replace("）", ")")
    text = text.replace("\u00A0", "")
    text = text.replace("*", "")
    text = re.sub(r"\s+", "", text)
    return text


def _normalize_sku(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        num = float(value)
        if num.is_integer():
            return str(int(num))
        return str(value).strip()
    text = str(value).strip()
    if re.fullmatch(r"\d+\.0", text):
        return text[:-2]
    return text


def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    rename = {col: _normalize_header(col) for col in df.columns}
    return df.rename(columns=rename)


def _resolve_column_index(df: pd.DataFrame, header_name: str) -> int:
    target = _normalize_header(header_name)
    for idx, col in enumerate(df.columns):
        if _normalize_header(col) == target:
            return idx
    raise ValueError(f"未找到列名: {header_name}")


def _resolve_column_index_exact(df: pd.DataFrame, header_name: str) -> int:
    target = str(header_name).strip()
    for idx, col in enumerate(df.columns):
        if str(col).strip() == target:
            return idx
    raise ValueError(f"未找到列名: {header_name}")


def _load_product_info_df() -> pd.DataFrame:
    path = config.PRODUCT_INFO_PATH
    sheet_name = config.PRODUCT_INFO_SHEET
    df = pd.read_excel(path, sheet_name=sheet_name, dtype=object)
    sku_idx = _resolve_column_index_exact(df, config.PRODUCT_INFO_SKU_HEADER)
    supplier_idx = _resolve_column_index_exact(df, config.PRODUCT_INFO_SUPPLIER_HEADER)
    if sku_idx == supplier_idx:
        raise ValueError("SKU 列与供应商列解析为同一列，请检查表头。")
    result = df.iloc[:, [sku_idx, supplier_idx]].copy()
    result.columns = ["sku", "supplier"]
    result["sku"] = result["sku"].apply(_normalize_sku)
    result["supplier"] = result["supplier"].astype(str).str.strip()
    result["supplier"] = result["supplier"].replace({"nan": "", "None": ""})
    result = result[(result["sku"] != "") & (result["supplier"] != "")]
    result = result.drop_duplicates(subset=["sku"])
    return result


def _load_factory_df() -> pd.DataFrame:
    path = config.FACTORY_LIST_PATH
    sheet_name = config.FACTORY_LIST_SHEET
    df = pd.read_excel(path, sheet_name=sheet_name, header=1, dtype=object)
    df = _normalize_columns(df)
    supplier_idx = _resolve_column_index(df, config.FACTORY_LIST_SUPPLIER_HEADER)
    address_idx = _resolve_column_index(df, config.FACTORY_LIST_ADDRESS_HEADER)
    contact_idx = _resolve_column_index(df, config.FACTORY_LIST_CONTACT_HEADER)
    phone_idx = _resolve_column_index(df, config.FACTORY_LIST_PHONE_HEADER)
    result = df.iloc[:, [supplier_idx, address_idx, contact_idx, phone_idx]].copy()
    result.columns = ["supplier", "address", "contact", "phone"]
    result["supplier"] = result["supplier"].astype(str).str.strip()
    result["address"] = result["address"].astype(str).str.strip()
    result["contact"] = result["contact"].astype(str).str.strip()
    result["phone"] = result["phone"].astype(str).str.strip()
    result = result.replace({"nan": "", "None": ""})
    result = result[result["supplier"] != ""]
    result = result.drop_duplicates(subset=["supplier"])
    return result


def load_supplier_by_sku() -> Dict[str, str]:
    df = _load_product_info_df()
    return dict(zip(df["sku"].tolist(), df["supplier"].tolist()))


def load_factory_by_supplier() -> Dict[str, Dict[str, str]]:
    df = _load_factory_df()
    mapping = {}
    for _, row in df.iterrows():
        supplier = row.get("supplier")
        if not supplier:
            continue
        mapping[str(supplier).strip()] = {
            "address": str(row.get("address") or "").strip(),
            "contact": str(row.get("contact") or "").strip(),
            "phone": str(row.get("phone") or "").strip(),
        }
    return mapping


def merge_sku_supplier_factory(sku_rows: List[Dict[str, object]]):
    if not sku_rows:
        raise ValueError("未从装箱信息中读取到 SKU 明细。")
    sku_df = pd.DataFrame(sku_rows)
    if "sku" not in sku_df.columns:
        raise ValueError("SKU 明细缺少 sku 列。")
    sku_df["sku"] = sku_df["sku"].apply(_normalize_sku)
    sku_df = sku_df[sku_df["sku"] != ""]
    supplier_df = _load_product_info_df()
    merged = sku_df.merge(supplier_df, on="sku", how="left")
    merged["supplier"] = merged["supplier"].astype(str).str.strip()
    merged["supplier"] = merged["supplier"].replace({"nan": "", "None": ""})
    missing_skus = (
        merged.loc[merged["supplier"].isna() | (merged["supplier"] == ""), "sku"]
        .dropna()
        .unique()
        .tolist()
    )
    merged_valid = merged[~(merged["supplier"].isna() | (merged["supplier"] == ""))].copy()
    grouped = (
        merged_valid.groupby("supplier", as_index=False)[
            ["箱数", "总重量（kg）-箱子", "总体积（m³）-箱子"]
        ]
        .sum()
    )
    factory_df = _load_factory_df()
    merged_factory = grouped.merge(factory_df, on="supplier", how="left")
    merged_factory["address"] = merged_factory["address"].astype(str).str.strip()
    merged_factory["address"] = merged_factory["address"].replace({"nan": "", "None": ""})
    missing_suppliers = (
        merged_factory.loc[merged_factory["address"] == "", "supplier"]
        .dropna()
        .unique()
        .tolist()
    )
    return merged_factory, missing_skus, missing_suppliers
