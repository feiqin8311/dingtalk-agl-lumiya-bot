# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Lingxing delivery order update flow."""

from __future__ import annotations

import logging
import time
from typing import Optional

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .. import config
from ..agl import agl_web
from .lingxing_web import (
    click_edit_button,
    ensure_language_cn,
    fill_login_if_needed,
    open_delivery_detail,
    open_lingxing_home,
    upload_file,
    wait_for_page_ready,
    wait_for_upload_ready,
    wait_for_login_form,
    wait_for_login_complete,
    wait_for_edit_button,
)


def run_lingxing_update(
    order_no: str,
    inbound_notice_path: str,
    allow_manual_login: bool = False,
    manual_login_timeout_sec: int = 180,
    logger: Optional[logging.Logger] = None,
) -> None:
    logger = logger or logging.getLogger(__name__)
    if not order_no:
        raise ValueError("缺少货件单号。")
    if not inbound_notice_path:
        raise ValueError("缺少进仓通知单路径。")

    playwright = None
    browser = None
    page = None
    using_cdp = False
    try:
        playwright = sync_playwright().start()
        browser, using_cdp = agl_web._connect_browser(playwright, headless=config.AGL_HEADLESS)
        context = agl_web._get_browser_context(browser, using_cdp)
        page = context.new_page()
        if not config.AGL_HEADLESS:
            agl_web._maximize_page_window(page)

        open_lingxing_home(page)
        wait_for_page_ready(page, timeout_sec=20)
        if ensure_language_cn(page):
            logger.info("已切换语言为简体中文")

        _ensure_logged_in(
            page,
            allow_manual_login=allow_manual_login,
            manual_login_timeout_sec=manual_login_timeout_sec,
            logger=logger,
        )

        open_delivery_detail(page, order_no)
        wait_for_page_ready(page, timeout_sec=20)
        _ensure_logged_in(
            page,
            allow_manual_login=allow_manual_login,
            manual_login_timeout_sec=manual_login_timeout_sec,
            logger=logger,
            login_failure_message="进入货件详情前登录失败，请先登录领星。",
        )

        if not click_edit_button(page):
            raise RuntimeError("未找到编辑按钮，请确认已进入领星发货单详情页。")
        wait_for_upload_ready(page, timeout_sec=10)
        upload_file(page, inbound_notice_path)
        page.wait_for_timeout(max(0, config.LINGXING_UPLOAD_WAIT_SEC) * 1000)
        click_confirm_button_with_retry(page)
        page.wait_for_timeout(max(0, config.LINGXING_CONFIRM_WAIT_SEC) * 1000)
        wait_for_edit_button(page)
    except PlaywrightTimeoutError as exc:
        raise RuntimeError(f"领星操作超时: {exc}") from exc
    finally:
        if page:
            try:
                page.close()
            except Exception:
                pass
        if browser and (not using_cdp or config.LINGXING_CLOSE_BROWSER):
            if using_cdp:
                try:
                    for context in list(browser.contexts):
                        try:
                            context.close()
                        except Exception:
                            pass
                except Exception:
                    pass
                try:
                    cdp = browser.new_browser_cdp_session()
                    cdp.send("Browser.close")
                except Exception:
                    pass
            try:
                browser.close()
            except Exception:
                pass
        try:
            if playwright:
                playwright.stop()
        except Exception:
            pass


def click_confirm_button_with_retry(page) -> None:
    from .lingxing_web import click_confirm_button

    if click_confirm_button(page):
        return
    time.sleep(1)
    click_confirm_button(page)


def _ensure_logged_in(
    page,
    *,
    allow_manual_login: bool,
    manual_login_timeout_sec: int,
    logger: logging.Logger,
    login_failure_message: str | None = None,
) -> None:
    if not wait_for_login_form(page, timeout_sec=20):
        return

    attempted = fill_login_if_needed(page)
    if attempted:
        logger.info("已尝试登录领星")
        if wait_for_login_complete(page, timeout_sec=90):
            return

    if allow_manual_login:
        logger.info("等待人工登录领星...")
        if wait_for_login_complete(page, timeout_sec=manual_login_timeout_sec):
            return
        raise RuntimeError("领星登录未完成，可能需要验证码或人工确认。")

    if not (config.LINGXING_USERNAME and config.LINGXING_PASSWORD):
        raise RuntimeError("领星未配置账号密码，请在 .env 设置 LINGXING_USERNAME/LINGXING_PASSWORD 或手动登录。")

    raise RuntimeError(login_failure_message or "领星未登录，请检查账号密码或手动登录。")
