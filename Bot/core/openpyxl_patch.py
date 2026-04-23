#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Openpyxl compatibility patch for merged cells."""

from __future__ import annotations

from typing import Optional


def apply_openpyxl_merge_patch(logger: Optional[object] = None) -> None:
    """Allow setting values on merged cells by redirecting to the top-left cell."""
    try:
        from openpyxl.cell.cell import MergedCell
        from openpyxl.worksheet.worksheet import Worksheet
    except Exception as exc:
        if logger:
            logger.warning("openpyxl 不可用，跳过合并单元格补丁: %s", exc)
        return

    if getattr(Worksheet, "_agl_merge_patch_applied", False):
        return

    original_cell = Worksheet.cell

    def patched_cell(self, row=None, column=None, value=None):
        cell = original_cell(self, row=row, column=column)
        if value is not None:
            if isinstance(cell, MergedCell):
                target = None
                for merged_range in self.merged_cells.ranges:
                    try:
                        if (row, column) in merged_range:
                            min_row, min_col, _max_row, _max_col = merged_range.bounds
                            target = original_cell(self, row=min_row, column=min_col)
                            break
                    except Exception:
                        continue
                if target is not None:
                    target.value = value
                    return cell
            try:
                cell.value = value
            except Exception:
                pass
        return cell

    Worksheet.cell = patched_cell
    Worksheet._agl_merge_patch_applied = True
    if logger:
        logger.info("已应用 openpyxl 合并单元格写入补丁。")
