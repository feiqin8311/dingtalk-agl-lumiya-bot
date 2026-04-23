# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Excel and folder helpers for Agl workflow.

This module wraps the common excel_registry utilities with Agl-specific configuration.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional, Tuple

# Add Common to path for imports
_common_path = Path(__file__).resolve().parents[3] / "Common"
if str(_common_path) not in sys.path:
    sys.path.insert(0, str(_common_path))

from Utils.excel_registry import (
    RegistryConfig,
    create_next_entry as _create_next_entry,
    ensure_target_folder,
    get_latest_entry as _get_latest_entry,
)

from .. import config


def _get_config(
    excel_path: Optional[str] = None,
    sheet_name: Optional[str] = None,
    base_dir: Optional[str] = None,
    remark: Optional[str] = None,
    code_col_index: Optional[int] = None,
    remark_col_index: Optional[int] = None,
) -> RegistryConfig:
    """Build a RegistryConfig from provided values or Agl defaults."""
    return RegistryConfig(
        excel_path=excel_path or config.REGISTER_EXCEL_PATH,
        sheet_name=sheet_name or config.REGISTER_SHEET,
        code_col_index=code_col_index if code_col_index is not None else config.CODE_COL_INDEX,
        remark_col_index=remark_col_index if remark_col_index is not None else config.REMARK_COL_INDEX,
        folder_base_dir=base_dir or config.FOLDER_BASE_DIR,
        default_remark=remark or config.DEFAULT_REMARK,
    )


def get_latest_entry(
    excel_path: Optional[str] = None,
    sheet_name: Optional[str] = None,
    default_remark: Optional[str] = None,
    code_col_index: Optional[int] = None,
    remark_col_index: Optional[int] = None,
) -> Tuple[str, str]:
    """Get the latest entry (code and remark) from the registry.

    Args:
        excel_path: Path to Excel file (uses config default if None)
        sheet_name: Sheet name (uses config default if None)
        default_remark: Default remark if not found (uses config default if None)
        code_col_index: Column index for code (uses config default if None)
        remark_col_index: Column index for remark (uses config default if None)

    Returns:
        Tuple of (code, remark)
    """
    cfg = _get_config(
        excel_path,
        sheet_name,
        remark=default_remark,
        code_col_index=code_col_index,
        remark_col_index=remark_col_index,
    )
    return _get_latest_entry(cfg)


def create_next_entry(
    excel_path: Optional[str] = None,
    sheet_name: Optional[str] = None,
    base_dir: Optional[str] = None,
    remark: Optional[str] = None,
    code_col_index: Optional[int] = None,
    remark_col_index: Optional[int] = None,
) -> Tuple[str, str]:
    """Create a new entry in the registry and corresponding folder.

    This function:
    1. Reads the last code from the Excel file
    2. Generates the next code by incrementing
    3. Writes the new code and remark to the next row
    4. Creates a folder with the naming convention "{code} {remark}"

    Args:
        excel_path: Path to Excel file (uses config default if None)
        sheet_name: Sheet name (uses config default if None)
        base_dir: Base directory for folders (uses config default if None)
        remark: Remark value (uses config default if None)
        code_col_index: Column index for code (uses config default if None)
        remark_col_index: Column index for remark (uses config default if None)

    Returns:
        Tuple of (new_code, folder_path)
    """
    cfg = _get_config(
        excel_path,
        sheet_name,
        base_dir,
        remark,
        code_col_index=code_col_index,
        remark_col_index=remark_col_index,
    )
    return _create_next_entry(cfg, remark=remark or config.DEFAULT_REMARK)


# Re-export ensure_target_folder for backward compatibility
__all__ = ["get_latest_entry", "create_next_entry", "ensure_target_folder"]
