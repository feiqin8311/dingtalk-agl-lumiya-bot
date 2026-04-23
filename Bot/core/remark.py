# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Remark template helpers."""

from __future__ import annotations

from typing import Optional

from .pickup_info import default_arrival_date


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


def render_lingxing_remark(
    template: str,
    summary: Optional[dict],
    date_str: Optional[str] = None,
) -> str:
    if not template:
        return ""
    remark = template
    if "{日期}" in remark:
        if not date_str:
            date_str = default_arrival_date()
        remark = remark.replace("{日期}", date_str)
    if "{总箱数}" in remark:
        if not summary or summary.get("箱数") is None:
            raise ValueError("缺少装箱信息汇总，无法生成备注中的总箱数。")
        remark = remark.replace("{总箱数}", _format_ctns(summary.get("箱数")))
    return remark
