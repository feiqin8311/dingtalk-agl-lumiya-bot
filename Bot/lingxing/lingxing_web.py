# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Lingxing web helpers (Playwright)."""

from __future__ import annotations

import random
import time
from typing import Iterable

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from .. import config
from .selectors import (
    XPATH_ACCOUNT_INPUT,
    XPATH_CONFIRM_BUTTON,
    XPATH_EDIT_BUTTON,
    XPATH_LANG_OPTION_CN,
    XPATH_LANG_TRIGGER,
    XPATH_LOGIN_BUTTON,
    XPATH_PASSWORD_INPUT,
    XPATH_UPLOAD_BUTTON,
)


def open_lingxing_home(page) -> None:
    page.goto(config.LINGXING_URL, wait_until="domcontentloaded", timeout=config.LINGXING_TIMEOUT_MS)


def open_delivery_detail(page, order_no: str) -> None:
    url = f"{config.LINGXING_DELIVERY_URL}{order_no}"
    page.goto(url, wait_until="domcontentloaded", timeout=config.LINGXING_TIMEOUT_MS)


def ensure_language_cn(page) -> bool:
    # Check current language then switch if needed.
    try:
        trigger = page.locator(f"xpath={XPATH_LANG_TRIGGER}").first
        if trigger.count() > 0 and trigger.is_visible():
            current = (trigger.inner_text() or "").strip()
            if "简体中文" in current:
                return True
            trigger.click()
            _click_first_visible(page, [f"xpath={XPATH_LANG_OPTION_CN}", "text=简体中文", "text=中文"])
            return True
    except Exception:
        pass
    return False


def wait_for_page_ready(page, timeout_sec: int = 20) -> bool:
    deadline = time.time() + max(1, timeout_sec)
    try:
        page.wait_for_load_state("domcontentloaded", timeout=5000)
    except PlaywrightTimeoutError:
        pass
    try:
        page.wait_for_load_state("networkidle", timeout=5000)
    except PlaywrightTimeoutError:
        pass
    while time.time() < deadline:
        try:
            ready = page.evaluate("() => document.readyState")
        except Exception:
            ready = "loading"
        if ready == "complete":
            return True
        time.sleep(0.5)
    return False


def fill_login_if_needed(page) -> bool:
    if not is_login_page(page):
        return False
    if not wait_for_login_form(page, timeout_sec=20):
        return False
    if not (config.LINGXING_USERNAME and config.LINGXING_PASSWORD):
        return False

    _human_pause(500, 1200)
    _type_first(
        page,
        [
            f"xpath={XPATH_ACCOUNT_INPUT}",
            "input[name='account']",
            "input[placeholder*='账号']",
            "input[placeholder*='邮箱']",
        ],
        config.LINGXING_USERNAME,
    )
    _human_pause(300, 800)
    _type_first(
        page,
        [
            f"xpath={XPATH_PASSWORD_INPUT}",
            "input[name='pwd']",
            "input[type='password']",
            "input[placeholder*='密码']",
        ],
        config.LINGXING_PASSWORD,
    )
    _human_pause(500, 1200)
    _click_first_visible_in_frames(page, [f"xpath={XPATH_LOGIN_BUTTON}", "text=登录", "text=Login"])
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except PlaywrightTimeoutError:
        pass
    return True


def click_edit_button(page) -> bool:
    selectors = [
        f"xpath={XPATH_EDIT_BUTTON}",
        "text=编辑",
        "text=/编\\s*辑/",
        "xpath=//button[.//span[contains(translate(normalize-space(.), ' ', ''), '编辑')]]",
    ]
    return _click_first_visible(page, selectors)


def click_upload_button(page) -> bool:
    return _click_first_visible_in_frames(
        page,
        [f"xpath={XPATH_UPLOAD_BUTTON}", "text=上传", "text=Upload", "text=添加附件"],
    )


def upload_file(page, file_path: str) -> None:
    if _try_set_input_files(page, file_path, timeout_ms=1500):
        return

    if not wait_for_upload_ready(page, timeout_sec=8):
        raise RuntimeError("未找到上传按钮或文件输入框，请确认已进入编辑页面。")

    try:
        with page.expect_file_chooser(timeout=4000) as chooser:
            click_upload_button(page)
        chooser.value.set_files(file_path)
        return
    except PlaywrightTimeoutError:
        pass

    if _try_set_input_files(page, file_path, timeout_ms=2000):
        return
    raise RuntimeError("未找到上传文件输入框。")


def click_confirm_button(page) -> bool:
    return _click_first_visible(page, [f"xpath={XPATH_CONFIRM_BUTTON}", "text=确定", "text=保存", "text=确认", "text=OK"])


def wait_for_edit_button(page) -> None:
    for selector in ("text=编辑", "text=Edit"):
        try:
            page.wait_for_selector(selector, timeout=10000)
            return
        except PlaywrightTimeoutError:
            continue


def wait_for_upload_ready(page, timeout_sec: int = 8) -> bool:
    selectors = [
        f"xpath={XPATH_UPLOAD_BUTTON}",
        "text=上传",
        "text=Upload",
        "text=添加附件",
        "input[type='file']",
        "css=input[accept]",
    ]
    deadline = time.time() + max(1, timeout_sec)
    while time.time() < deadline:
        if _has_any_in_frames(page, selectors):
            return True
        time.sleep(0.3)
    return False




def is_login_page(page) -> bool:
    selectors = [
        f"xpath={XPATH_ACCOUNT_INPUT}",
        f"xpath={XPATH_PASSWORD_INPUT}",
        "input[name='account']",
        "input[name='pwd']",
        "input[type='password']",
    ]
    return _has_any_in_frames(page, selectors)


def wait_for_login_complete(page, timeout_sec: int = 60) -> bool:
    deadline = time.time() + max(1, timeout_sec)
    while time.time() < deadline:
        if not is_login_page(page):
            return True
        time.sleep(0.5)
    return False


def wait_for_login_form(page, timeout_sec: int = 15) -> bool:
    selectors = [
        f"xpath={XPATH_ACCOUNT_INPUT}",
        f"xpath={XPATH_PASSWORD_INPUT}",
        f"xpath={XPATH_LOGIN_BUTTON}",
        "input[name='account']",
        "input[name='pwd']",
        "input[type='password']",
    ]
    deadline = time.time() + max(1, timeout_sec)
    while time.time() < deadline:
        if _has_any_in_frames(page, selectors):
            return True
        time.sleep(0.3)
    return False


def _click_first_visible(page, selectors: Iterable[str]) -> bool:
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0 and locator.first.is_visible():
                locator.first.scroll_into_view_if_needed(timeout=2000)
                try:
                    locator.first.click(timeout=3000)
                except Exception:
                    locator.first.evaluate("el => el.click()")
                return True
        except Exception:
            continue
    return False


def _click_first_visible_in_frames(page, selectors: Iterable[str]) -> bool:
    if _click_first_visible(page, selectors):
        return True
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        if _click_first_visible(frame, selectors):
            return True
    return False


def _has_any(page, selectors: Iterable[str]) -> bool:
    for selector in selectors:
        try:
            locator = page.locator(selector)
            if locator.count() > 0:
                return True
        except Exception:
            continue
    return False


def _has_any_in_frames(page, selectors: Iterable[str]) -> bool:
    if _has_any(page, selectors):
        return True
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        if _has_any(frame, selectors):
            return True
    return False


def _iter_file_inputs(page, selectors: Iterable[str]):
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0:
                yield locator.first
        except Exception:
            continue
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        for selector in selectors:
            locator = frame.locator(selector)
            try:
                if locator.count() > 0:
                    yield locator.first
            except Exception:
                continue


def _try_set_input_files(page, file_path: str, timeout_ms: int) -> bool:
    selectors = ["input[type='file']", "css=input[accept]"]
    deadline = time.time() + max(1, timeout_ms) / 1000.0
    while time.time() < deadline:
        for locator in _iter_file_inputs(page, selectors):
            try:
                locator.set_input_files(file_path)
                return True
            except Exception:
                continue
        time.sleep(0.2)
    return False


def _fill_first(page, selectors: Iterable[str], value: str) -> bool:
    if _fill_first_in_context(page, selectors, value):
        return True
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        if _fill_first_in_context(frame, selectors, value):
            return True
    return False


def _fill_first_in_context(page, selectors: Iterable[str], value: str) -> bool:
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0 and locator.first.is_visible():
                locator.first.fill(value)
                return True
        except Exception:
            continue
    return False


def _type_first(page, selectors: Iterable[str], value: str, delay_ms: int = 120) -> bool:
    if _type_first_in_context(page, selectors, value, delay_ms):
        return True
    for frame in page.frames:
        if frame == page.main_frame:
            continue
        if _type_first_in_context(frame, selectors, value, delay_ms):
            return True
    return False


def _type_first_in_context(page, selectors: Iterable[str], value: str, delay_ms: int) -> bool:
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0 and locator.first.is_visible():
                target = locator.first
                target.click()
                try:
                    target.press("Control+A")
                    target.press("Backspace")
                except Exception:
                    pass
                target.type(value, delay=delay_ms)
                return True
        except Exception:
            continue
    return False


def _human_pause(min_ms: int = 400, max_ms: int = 900) -> None:
    low = min(min_ms, max_ms)
    high = max(min_ms, max_ms)
    time.sleep(random.uniform(low, high) / 1000.0)
