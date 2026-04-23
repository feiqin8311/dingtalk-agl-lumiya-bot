# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Agl website automation helpers (Playwright)."""

from __future__ import annotations

from typing import Iterable, Mapping
import os
import logging
import random
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

try:
    from PIL import Image
except Exception:  # pragma: no cover - optional dependency
    Image = None

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from .. import config
from ..core.state import get_last_shipment, get_pickup_arrival_date
from .selectors import AGL_SELECTORS

logger = logging.getLogger(__name__)

SCREENSHOT_SCROLL_WAIT_MS = 200
SCROLL_OVERLAP = 50

def _human_pause(min_ms: int = 300, max_ms: int = 900) -> None:
    low = min(min_ms, max_ms)
    high = max(min_ms, max_ms)
    time.sleep(random.uniform(low, high) / 1000.0)


def _wait_for_stability(page, timeout_ms: int = 8000) -> None:
    try:
        page.wait_for_load_state("networkidle", timeout=timeout_ms)
    except PlaywrightTimeoutError:
        try:
            page.wait_for_load_state("domcontentloaded", timeout=3000)
        except PlaywrightTimeoutError:
            pass
    _human_pause(200, 500)


def _click_first_visible(page, selectors: Iterable[str], *, force: bool = False) -> bool:
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0 and locator.first.is_visible():
                locator.first.scroll_into_view_if_needed(timeout=2000)
                try:
                    locator.first.click(timeout=3000, force=force)
                except Exception:
                    locator.first.evaluate("el => el.click()")
                _human_pause()
                return True
        except Exception:
            continue
    return False


def _click_first_ready(page, selectors: Iterable[str]) -> bool:
    """Click first matched element even if not reported visible; best-effort for web components."""
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0:
                locator.first.scroll_into_view_if_needed(timeout=2000)
                try:
                    locator.first.click(timeout=3000, force=True)
                except Exception:
                    locator.first.evaluate("el => el.click()")
                _human_pause()
                return True
        except Exception:
            continue
    return False


def _click_dropdown_header(page, host_selector: str) -> bool:
    try:
        locator = page.locator(host_selector)
        if locator.count() <= 0:
            return False
        locator.first.scroll_into_view_if_needed(timeout=2000)
        ok = locator.first.evaluate(
            """(el) => {
                const root = el.shadowRoot;
                const pick = (node) => node && (node.querySelector('[part="dropdown-header"]') || node.querySelector('.select-header'));
                const header = pick(root) || pick(el);
                if (header) {
                    header.click();
                    return true;
                }
                el.click();
                return true;
            }"""
        )
        if ok:
            _human_pause()
        return bool(ok)
    except Exception:
        return False


def _is_dropdown_ready(page, selector: str) -> bool:
    try:
        locator = page.locator(selector)
        if locator.count() <= 0:
            return False
        return bool(
            locator.first.evaluate(
                """(el) => {
                    const root = el && el.getRootNode ? el.getRootNode() : null;
                    const host =
                        (root && root.host) ? root.host :
                        (el && el.closest ? el.closest('kat-dropdown') : null) ||
                        el;
                    if (!host) return false;
                    const ariaDisabled = host.getAttribute('aria-disabled') || '';
                    const disabled = host.hasAttribute('disabled') || ariaDisabled === 'true';
                    const header =
                        (host.shadowRoot && host.shadowRoot.querySelector('[part="dropdown-header"]')) ||
                        (host.shadowRoot && host.shadowRoot.querySelector('.select-header')) ||
                        null;
                    return !!header && !disabled;
                }"""
            )
        )
    except Exception:
        return False


def _wait_dropdown_ready(page, selectors: Iterable[str], timeout_ms: int) -> bool:
    deadline = time.time() + max(1, timeout_ms) / 1000.0
    while time.time() < deadline:
        for selector in selectors:
            if _is_dropdown_ready(page, selector):
                return True
        _human_pause(200, 400)
    return False


def _extract_host_css(selectors: Iterable[str]) -> str | None:
    for selector in selectors:
        sel = selector.strip()
        if "kat-dropdown" not in sel:
            continue
        if sel.startswith("css="):
            sel = sel[len("css="):].strip()
        if ">>" in sel:
            sel = sel.split(">>", 1)[0].strip()
        if sel.startswith("xpath=") or sel.startswith("//"):
            continue
        return sel
    return None


def _wait_dropdown_options(page, host_css: str, timeout_ms: int) -> bool:
    deadline = time.time() + max(1, timeout_ms) / 1000.0
    while time.time() < deadline:
        try:
            has_options = page.evaluate(
                """(sel) => {
                    const host = document.querySelector(sel);
                    if (!host) return false;
                    return host.querySelectorAll('kat-option').length > 0;
                }""",
                host_css,
            )
            if has_options:
                return True
        except Exception:
            pass
        _human_pause(200, 400)
    return False


def _extract_option_hints(selectors: Iterable[str]) -> dict:
    value_hint = None
    text_hint = None
    for selector in selectors:
        if not value_hint and "value=" in selector:
            match = re.search(r'value=[\'"]([^\'"]+)[\'"]', selector)
            if match:
                value_hint = match.group(1)
        if not text_hint and ":has-text" in selector:
            match = re.search(r':has-text\([\'"](.+?)[\'"]\)', selector)
            if match:
                text_hint = match.group(1)
        if value_hint and text_hint:
            break
    return {"value": value_hint, "text": text_hint}


def _select_dropdown_by_hint(page, host_css: str, option_hints: dict) -> bool:
    value_hint = option_hints.get("value")
    text_hint = option_hints.get("text")
    try:
        return bool(
            page.evaluate(
                """(sel, valueHint, textHint) => {
                    const host = document.querySelector(sel);
                    if (!host) return false;
                    const options = Array.from(host.querySelectorAll('kat-option'));
                    let target = null;
                    if (valueHint) {
                        target = options.find(o => o.getAttribute('value') === valueHint) || null;
                    }
                    if (!target && textHint) {
                        target = options.find(o => (o.textContent || '').trim().includes(textHint)) || null;
                    }
                    if (!target) return false;
                    try { target.scrollIntoView({block: 'center'}); } catch (e) {}
                    try { target.click(); } catch (e) {}
                    const newValue = target.getAttribute('value') || '';
                    if (newValue) {
                        try { host.setAttribute('value', newValue); } catch (e) {}
                        try { host.value = newValue; } catch (e) {}
                    }
                    try { host.dispatchEvent(new Event('input', {bubbles: true})); } catch (e) {}
                    try { host.dispatchEvent(new Event('change', {bubbles: true})); } catch (e) {}
                    return true;
                }""",
                host_css,
                value_hint,
                text_hint,
            )
        )
    except Exception:
        return False


def _select_dropdown_by_selector(page, selector: str, option_hints: dict) -> bool:
    value_hint = option_hints.get("value")
    text_hint = option_hints.get("text")
    if not value_hint and not text_hint:
        return False
    try:
        locator = page.locator(selector).first
        return bool(
            locator.evaluate(
                """(el, valueHint, textHint) => {
                    const root = el && el.getRootNode ? el.getRootNode() : null;
                    const host =
                        (root && root.host) ? root.host :
                        (el && el.closest ? el.closest('kat-dropdown') : null) ||
                        el;
                    if (!host) return false;
                    const options = Array.from(host.querySelectorAll('kat-option'));
                    let target = null;
                    if (valueHint) {
                        target = options.find(o => o.getAttribute('value') === valueHint) || null;
                    }
                    if (!target && textHint) {
                        target = options.find(o => (o.textContent || '').trim().includes(textHint)) || null;
                    }
                    if (!target) return false;
                    try { target.scrollIntoView({block: 'center'}); } catch (e) {}
                    try { target.click(); } catch (e) {}
                    const newValue = target.getAttribute('value') || '';
                    if (newValue) {
                        try { host.setAttribute('value', newValue); } catch (e) {}
                        try { host.value = newValue; } catch (e) {}
                    }
                    try { host.dispatchEvent(new Event('input', {bubbles: true})); } catch (e) {}
                    try { host.dispatchEvent(new Event('change', {bubbles: true})); } catch (e) {}
                    return true;
                }""",
                value_hint,
                text_hint,
            )
        )
    except Exception:
        return False


def _get_dropdown_state(page, host_css: str) -> dict | None:
    try:
        return page.evaluate(
            """(sel) => {
                const host = document.querySelector(sel);
                if (!host) return null;
                const value = host.getAttribute('value') || '';
                const selected = host.querySelector('kat-option[aria-selected="true"]');
                const selectedText = selected ? (selected.textContent || '').trim() : '';
                const selectedValue = selected ? (selected.getAttribute('value') || '') : '';
                const header =
                    (host.shadowRoot && host.shadowRoot.querySelector('.selection-text')) ||
                    (host.shadowRoot && host.shadowRoot.querySelector('[part=\"dropdown-header\"]')) ||
                    null;
                const headerText = header ? (header.textContent || '').trim() : '';
                return { value, selectedText, selectedValue, headerText };
            }""",
            host_css,
        )
    except Exception:
        return None


def _get_dropdown_state_by_selector(page, selector: str) -> dict | None:
    try:
        locator = page.locator(selector).first
        return locator.evaluate(
            """(el) => {
                const root = el && el.getRootNode ? el.getRootNode() : null;
                const host =
                    (root && root.host) ? root.host :
                    (el && el.closest ? el.closest('kat-dropdown') : null) ||
                    el;
                if (!host) return null;
                const value = host.getAttribute('value') || '';
                const selected = host.querySelector('kat-option[aria-selected="true"]');
                const selectedText = selected ? (selected.textContent || '').trim() : '';
                const selectedValue = selected ? (selected.getAttribute('value') || '') : '';
                const header =
                    (host.shadowRoot && host.shadowRoot.querySelector('.selection-text')) ||
                    (host.shadowRoot && host.shadowRoot.querySelector('[part="dropdown-header"]')) ||
                    null;
                const headerText = header ? (header.textContent || '').trim() : '';
                return { value, selectedText, selectedValue, headerText };
            }"""
        )
    except Exception:
        return None


def _is_dropdown_selected(state: dict | None) -> bool:
    if not state:
        return False
    if state.get("value"):
        return True
    if state.get("selectedText") or state.get("selectedValue"):
        return True
    header_text = state.get("headerText") or ""
    if header_text and "选择一个选项" not in header_text and "Select" not in header_text:
        return True
    return False


def _check_radio_no_scroll(page, selectors: Iterable[str]) -> bool:
    """不触发滚动的情况下勾选 radio（通过 JS 设置 checked 并派发事件）。"""
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0:
                ok = locator.first.evaluate(
                    "(el) => {"
                    "  if (!(el instanceof HTMLInputElement) || el.type !== 'radio') return false;"
                    "  el.checked = true;"
                    "  el.dispatchEvent(new Event('input', {bubbles: true}));"
                    "  el.dispatchEvent(new Event('change', {bubbles: true}));"
                    "  return true;"
                    "}"
                )
                if ok:
                    _human_pause()
                    return True
        except Exception:
            continue
    return False


def _wait_for_any_selector(page, selectors: Iterable[str], timeout_ms: int) -> bool:
    for selector in selectors:
        try:
            page.wait_for_selector(selector, timeout=timeout_ms)
            return True
        except PlaywrightTimeoutError:
            continue
    return False


def _maximize_page_window(page) -> None:
    """Best-effort maximize for headed Chromium."""
    try:
        cdp = page.context.new_cdp_session(page)
        window_info = cdp.send("Browser.getWindowForTarget")
        window_id = window_info.get("windowId")
        if window_id is None:
            return
        cdp.send(
            "Browser.setWindowBounds",
            {"windowId": window_id, "bounds": {"windowState": "maximized"}},
        )
        page.wait_for_timeout(300)
    except Exception:
        return


def _start_cdp_chrome() -> bool:
    if os.name != "nt":
        return False
    script_path = config.PROJECT_ROOT / "Scripts" / "start_chrome.py"
    if not script_path.exists():
        return False
    try:
        subprocess.Popen(
            [sys.executable, str(script_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True
    except Exception as exc:
        logger.warning("自动启动 Chrome 调试模式失败: %s", exc)
        return False


def _wait_for_cdp_ready(endpoint: str, timeout_sec: int) -> bool:
    parsed = urlparse(endpoint)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 9222
    deadline = time.time() + max(1, timeout_sec)
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return True
        except OSError:
            time.sleep(0.5)
    return False


def _connect_browser(playwright, headless: bool):
    """Connect to existing Chrome via CDP or launch a new Chromium."""
    use_cdp = (not headless) and config.AGL_USE_CDP
    if use_cdp:
        try:
            browser = playwright.chromium.connect_over_cdp(config.AGL_CDP_ENDPOINT)
            return browser, True
        except Exception as exc:
            if config.AGL_AUTO_START_CDP:
                logger.info("未检测到调试端口，尝试自动启动 Chrome...")
                started = _start_cdp_chrome()
                if started and _wait_for_cdp_ready(
                    config.AGL_CDP_ENDPOINT, config.AGL_CDP_START_TIMEOUT_SEC
                ):
                    try:
                        browser = playwright.chromium.connect_over_cdp(config.AGL_CDP_ENDPOINT)
                        return browser, True
                    except Exception:
                        pass
            raise RuntimeError(
                f"连接 Chrome 调试端口失败：{config.AGL_CDP_ENDPOINT}。"
                "请先运行 Scripts/start_chrome.py，或设置 AGL_USE_CDP=false 使用内置浏览器。"
            ) from exc
    browser = playwright.chromium.launch(headless=headless, args=["--start-maximized"])
    return browser, False


def _get_browser_context(browser, use_cdp: bool):
    if use_cdp:
        if browser.contexts:
            return browser.contexts[0]
        return browser.new_context(viewport=None)
    return browser.new_context(viewport=None)


def _is_editable(locator) -> bool:
    try:
        return bool(
            locator.evaluate(
                "el => el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement || el.isContentEditable"
            )
        )
    except Exception:
        return False


def _fill_locator_with_fallback(page, locator, value: str) -> bool:
    try:
        # 模拟人类按键，每个字符随机延迟 50-150ms
        locator.press_sequential(value, delay=random.randint(50, 150))
        return True
    except Exception:
        pass

    try:
        locator.fill(value)
        return True
    except Exception:
        pass

    try:
        locator.evaluate(
            "(el, v) => {"
            "  const isEditable = el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || el instanceof HTMLSelectElement || el.isContentEditable;"
            "  const target = isEditable ? el : (el.shadowRoot && el.shadowRoot.querySelector('input, textarea, [contenteditable=\"true\"]')) || el;"
            "  if ('value' in target) { target.value = v; }"
            "  target.dispatchEvent(new Event('input', {bubbles: true}));"
            "  target.dispatchEvent(new Event('change', {bubbles: true}));"
            "}",
            value,
        )
        return True
    except Exception:
        pass

    try:
        locator.click()
        page.keyboard.press("Control+A")
        page.keyboard.type(value)
        return True
    except Exception:
        return False


def _fill_first(page, selectors: Iterable[str], value: str) -> bool:
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0 and locator.first.is_visible():
                target = locator.first
                if not _is_editable(target):
                    inner = target.locator("input, textarea, [contenteditable='true']")
                    try:
                        if inner.count() > 0 and inner.first.is_visible():
                            target = inner.first
                    except Exception:
                        pass
                if _fill_locator_with_fallback(page, target, value):
                    _human_pause()
                    return True
        except Exception:
            continue
    return False


def _get_first_value(page, selectors: Iterable[str]) -> str | None:
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0 and locator.first.is_visible():
                try:
                    return locator.first.input_value()
                except Exception:
                    return locator.first.text_content()
        except Exception:
            continue
    return None


def _normalize_match_text(value: str) -> str:
    text = str(value)
    text = re.sub(r"\s+", "", text)
    return text.lower()


def _match_field_value(actual: str | None, expected: str | None) -> bool:
    if not actual or not expected:
        return False
    return _normalize_match_text(expected) in _normalize_match_text(actual)


def _take_prefix(value: str | None, length: int) -> str | None:
    if not value:
        return None
    text = re.sub(r"\s+", "", str(value))
    if not text:
        return None
    return text[:length]


def _normalize_label_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", "", str(value).strip())


def _extract_field_from_lines(lines: list[str], label: str) -> str | None:
    for idx, line in enumerate(lines):
        if line == label and idx + 1 < len(lines):
            return lines[idx + 1]
    return None


def _extract_field_by_label(card, label: str) -> str | None:
    # Try label-following element first.
    try:
        locator = card.locator(f'xpath=.//*[normalize-space()="{label}"]/following::*[1]')
        if locator.count() > 0:
            value = (locator.first.text_content() or "").strip()
            if value:
                return value
    except Exception:
        pass

    # Fallback to parsing text lines.
    try:
        text = card.text_content() or ""
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        value = _extract_field_from_lines(lines, label)
        if value:
            return value
    except Exception:
        pass

    # Regex fallback on full text.
    try:
        text = card.text_content() or ""
        pattern = rf"{re.escape(label)}\s*[:：]?\s*([^\n\r]+)"
        match = re.search(pattern, text)
        if match:
            value = match.group(1).strip()
            for other_label in ("配送类型", "集装箱类型"):
                if other_label != label and other_label in value:
                    value = value.split(other_label)[0].strip()
            return value or None
    except Exception:
        pass
    return None


def _extract_from_card_selectors(card, selectors: Iterable[str]) -> str | None:
    for selector in selectors:
        try:
            locator = card.locator(selector)
            if locator.count() > 0:
                value = (locator.first.text_content() or "").strip()
                if not value:
                    try:
                        value = (locator.first.inner_text() or "").strip()
                    except Exception:
                        value = ""
                if value:
                    return value
        except Exception:
            continue
    return None


def _find_booking_card(page) -> object | None:
    selectors = AGL_SELECTORS.get("booking_cards", [])
    for selector in selectors:
        locator = page.locator(selector)
        try:
            if locator.count() > 0:
                return locator
        except Exception:
            continue
    return None


def _click_first_booking_in_any_card(page) -> bool:
    cards = _find_booking_card(page)
    if not cards:
        return False
    try:
        count = cards.count()
    except Exception:
        count = 0
    if count <= 0:
        return False
    for idx in range(count):
        card = cards.nth(idx)
        try:
            if hasattr(card, "is_visible") and not card.is_visible():
                continue
        except Exception:
            pass
        if _click_first_visible(card, AGL_SELECTORS.get("booking_button_in_card", [])):
            logger.info("已点击第 %s 张卡片的预订按钮", idx + 1)
            return True
    return False


def _book_by_delivery_and_container(page, delivery_type: str, container_type: str) -> bool:
    cards = _find_booking_card(page)
    if not cards:
        logger.warning("未找到配送方式结果卡片")
        return False
    try:
        count = cards.count()
    except Exception:
        count = 0
    if count <= 0:
        logger.warning("配送方式结果卡片为空")
        return False

    for idx in range(count):
        card = cards.nth(idx)
        try:
            if hasattr(card, "is_visible") and not card.is_visible():
                continue
        except Exception:
            pass
        delivery_value = _extract_from_card_selectors(card, AGL_SELECTORS.get("delivery_type_in_card", []))
        container_value = _extract_from_card_selectors(card, AGL_SELECTORS.get("container_type_in_card", []))
        if not delivery_value:
            delivery_value = _extract_field_by_label(card, "配送类型")
        if not container_value:
            container_value = _extract_field_by_label(card, "集装箱类型")
        delivery_short = _take_prefix(delivery_value, 2)
        container_short = _take_prefix(container_value, 3)
        expect_delivery_short = _take_prefix(delivery_type, 2)
        expect_container_short = _take_prefix(container_type, 3)
        logger.info(
            "配送方式卡片[%s] 配送类型=%s(%s) 集装箱类型=%s(%s)",
            idx + 1,
            delivery_value,
            delivery_short,
            container_value,
            container_short,
        )
        matched = (
            delivery_short
            and container_short
            and expect_delivery_short
            and expect_container_short
            and _normalize_match_text(delivery_short) == _normalize_match_text(expect_delivery_short)
            and _normalize_match_text(container_short) == _normalize_match_text(expect_container_short)
        )
        if not matched:
            try:
                has_delivery = card.locator(f"text={delivery_type}").count() > 0
                has_container = card.locator(f"text={container_type}").count() > 0
                matched = has_delivery and has_container
            except Exception:
                matched = False
        if matched:
            logger.info("命中配送方式卡片[%s]，准备点击预订", idx + 1)
            if _click_first_visible(card, AGL_SELECTORS.get("booking_button_in_card", [])):
                return True
    return False


def _toggle_checkbox(box, *, checked: bool) -> bool:
    try:
        current = box.evaluate(
            """(el) => {
                const root = el.shadowRoot;
                const part = root ? root.querySelector('[part="checkbox-check"]') : null;
                const ariaChecked = part ? part.getAttribute('aria-checked') : null;
                return el.hasAttribute('checked') || ariaChecked === 'true';
            }"""
        )
        if bool(current) == checked:
            return True
        box.click(timeout=2000, force=True)
        _human_pause(200, 500)
        return True
    except Exception:
        return False


def _apply_delivery_filters(page, delivery_type: str, container_type: str) -> bool:
    target_delivery = _normalize_label_text(delivery_type)
    target_container = _normalize_label_text(container_type)
    if not target_delivery or not target_container:
        return False

    container = page.locator("div.CheckboxFilter-GMShCQuotationResultsShippingColumnName")
    if container.count() <= 0:
        logger.warning("未找到配送类型筛选区域")
        return False
    boxes = container.locator("kat-checkbox")
    try:
        count = boxes.count()
    except Exception:
        count = 0
    if count <= 0:
        logger.warning("配送类型筛选区域无复选框")
        return False

    for idx in range(count):
        box = boxes.nth(idx)
        try:
            label = box.evaluate("(el) => (el.textContent || '').trim()")
        except Exception:
            label = ""
        label_norm = _normalize_label_text(label)
        is_target = (
            label_norm
            and target_delivery in label_norm
            and target_container in label_norm
        )
        try:
            disabled = box.evaluate(
                """(el) => {
                    const root = el.shadowRoot;
                    const part = root ? root.querySelector('[part="checkbox-check"]') : null;
                    const ariaDisabled = part ? part.getAttribute('aria-disabled') : null;
                    return el.hasAttribute('disabled') || ariaDisabled === 'true';
                }"""
            )
        except Exception:
            disabled = False
        if disabled:
            continue
        _toggle_checkbox(box, checked=is_target)

    _wait_for_stability(page, timeout_ms=8000)
    logger.info("已应用配送类型筛选: %s %s", delivery_type, container_type)
    return True


def _select_dropdown(
    page, input_selectors: Iterable[str], option_selectors: Iterable[str], *, prefer_js: bool = False
) -> bool:
    logger.info("尝试选择下拉项")
    host_css = _extract_host_css(input_selectors)
    option_hints = _extract_option_hints(option_selectors)
    if host_css:
        _wait_dropdown_ready(page, input_selectors, timeout_ms=config.AGL_PAGE_TIMEOUT_MS)
    if prefer_js and host_css and (option_hints.get("value") or option_hints.get("text")):
        _wait_dropdown_options(page, host_css, timeout_ms=config.AGL_PAGE_TIMEOUT_MS)
        selected = _select_dropdown_by_hint(page, host_css, option_hints)
        if selected:
            state = _get_dropdown_state(page, host_css)
            if _is_dropdown_selected(state):
                return True
    if prefer_js and option_hints and input_selectors:
        selector = next(iter(input_selectors))
        selected = _select_dropdown_by_selector(page, selector, option_hints)
        if selected:
            state = _get_dropdown_state_by_selector(page, selector)
            if _is_dropdown_selected(state):
                return True
    clicked = _click_first_visible(page, input_selectors)
    if not clicked:
        clicked = _click_first_visible(page, input_selectors, force=True)
    if not clicked:
        # Fallback: click host element before shadow header (for web components).
        host_selectors = []
        for selector in input_selectors:
            if ">>" in selector:
                host = selector.split(">>", 1)[0].strip()
                if host:
                    host_selectors.append(host)
        # Try to click shadow header if available.
        for host in host_selectors:
            if _click_dropdown_header(page, host):
                clicked = True
                break
        if host_selectors:
            clicked = _click_first_ready(page, host_selectors)
    if not clicked:
        clicked = _click_first_ready(page, input_selectors)
    if not clicked:
        logger.warning("未能点击下拉输入框")
        return False
    _wait_for_any_selector(page, option_selectors, timeout_ms=config.AGL_PAGE_TIMEOUT_MS)
    selected = _click_first_visible(page, option_selectors)
    if not selected:
        selected = _click_first_visible(page, option_selectors, force=True)
    if not selected:
        selected = _click_first_ready(page, option_selectors)
    if not selected:
        if host_css and (option_hints.get("value") or option_hints.get("text")):
            selected = _select_dropdown_by_hint(page, host_css, option_hints)
    if not selected:
        logger.warning("未能点击下拉选项")
        return False

    if host_css:
        state = _get_dropdown_state(page, host_css)
        if not _is_dropdown_selected(state):
            logger.warning("下拉选项未确认选中: %s", state)
            return False
    return True


def _dismiss_datepicker(page) -> None:
    for key in ("Enter", "Escape"):
        try:
            page.keyboard.press(key)
            _human_pause(100, 200)
        except Exception:
            pass
    try:
        page.mouse.click(5, 5)
        _human_pause(100, 200)
    except Exception:
        pass


def _click_customs_info_radio(page, label_text: str) -> bool:
    selectors = AGL_SELECTORS.get("customs_info_radio", [])
    if _check_radio_no_scroll(page, selectors):
        return True

    # Fallback: set checked via DOM search (handles shadow-dom rendered text).
    try:
        clicked = page.evaluate(
            """(labelText) => {
                const normalize = (s) => (s || "").replace(/\\s+/g, "").toLowerCase();
                const target = normalize(labelText);

                const inputs = Array.from(document.querySelectorAll('input.kat-radio[aria-label]'));
                for (const input of inputs) {
                    const aria = normalize(input.getAttribute('aria-label'));
                    if (aria && aria.includes(target)) {
                        input.checked = true;
                        input.dispatchEvent(new Event('input', {bubbles: true}));
                        input.dispatchEvent(new Event('change', {bubbles: true}));
                        return true;
                    }
                }

                const radios = Array.from(document.querySelectorAll('kat-radiobutton'));
                for (const radio of radios) {
                    const label = normalize(radio.getAttribute('label') || radio.getAttribute('aria-label') || '');
                    if (label && label.includes(target)) {
                        const input = radio.querySelector('input[type="radio"]');
                        if (input) {
                            input.checked = true;
                            input.dispatchEvent(new Event('input', {bubbles: true}));
                            input.dispatchEvent(new Event('change', {bubbles: true}));
                            return true;
                        }
                        return true;
                    }
                }

                const labels = Array.from(document.querySelectorAll('kat-label, span[part="label-text"]'));
                for (const node of labels) {
                    const text = normalize(node.textContent || '');
                    if (text && text.includes(target)) {
                        const parentRadio = node.closest('kat-radiobutton');
                        if (parentRadio) {
                            const input = parentRadio.querySelector('input[type="radio"]');
                            if (input) {
                                input.checked = true;
                                input.dispatchEvent(new Event('input', {bubbles: true}));
                                input.dispatchEvent(new Event('change', {bubbles: true}));
                                return true;
                            }
                            return true;
                        }
                        if (node instanceof HTMLInputElement && node.type === 'radio') {
                            node.checked = true;
                            node.dispatchEvent(new Event('input', {bubbles: true}));
                            node.dispatchEvent(new Event('change', {bubbles: true}));
                            return true;
                        }
                        return false;
                    }
                }
                return false;
            }""",
            label_text,
        )
        return bool(clicked)
    except Exception:
        return False


def _handle_account_selection(page) -> bool:
    selectors = AGL_SELECTORS.get("login_account_select", [])
    if not selectors:
        return False
    try:
        found = _wait_for_any_selector(page, selectors, timeout_ms=10000)
        logger.info("选择账号检测: found=%s url=%s", found, page.url)
        for selector in selectors:
            try:
                locator = page.locator(selector)
                count = locator.count()
                visible = locator.first.is_visible() if count else False
                if count or visible:
                    logger.info("选择账号 selector: %s count=%s visible=%s", selector, count, visible)
            except Exception as exc:
                logger.warning("选择账号 selector 检查失败: %s error=%s", selector, exc)
        if found:
            logger.info("检测到选择账号页面，尝试点击")
            return _click_first_visible(page, selectors)
    except Exception:
        return False
    return False


def _switch_language_to_zh_cn(page) -> bool:
    dropdown = AGL_SELECTORS.get("language_dropdown", [])
    option = AGL_SELECTORS.get("language_option_zh_cn", [])
    if not dropdown or not option:
        return False
    def _wait_language_ready(timeout_ms: int = 12000) -> bool:
        deadline = time.time() + max(1, timeout_ms) / 1000.0
        while time.time() < deadline:
            current = _get_first_value(page, dropdown)
            if current and "简体中文" in current:
                return True
            _human_pause(200, 400)
        return False
    # If already Simplified Chinese, skip switching to avoid unnecessary clicks.
    current_text = _get_first_value(page, dropdown)
    if current_text and "简体中文" in current_text:
        logger.info("语言已为简体中文，跳过切换")
        return True
    if not _click_first_visible(page, dropdown):
        logger.warning("未能打开语言下拉框")
        return False
    _wait_for_any_selector(page, option, timeout_ms=8000)
    selected = _click_first_visible(page, option)
    if selected:
        if _wait_language_ready():
            logger.info("已切换语言为简体中文")
            return True
        logger.warning("语言切换未确认完成")
        return False
    else:
        logger.warning("未能选择简体中文")
    return False


def _check_keep_signed_in(page) -> bool:
    selectors = AGL_SELECTORS.get("login_keep_signed_in", [])
    if not selectors:
        return False
    clicked = _click_first_visible(page, selectors)
    if clicked:
        logger.info("已勾选保持登录状态")
    return clicked


def _login_if_needed(page, account: str | None = None, password: str | None = None) -> bool:
    account = account or config.AGL_USERNAME
    password = password or config.AGL_PASSWORD
    if not account or not password:
        raise RuntimeError("缺少 AGL_USERNAME/AGL_PASSWORD，无法登录。")

    logger.info("检查是否需要登录")
    account_selectors = AGL_SELECTORS["login_account"]
    password_selectors = AGL_SELECTORS["login_password"]
    continue_btns = AGL_SELECTORS["login_continue"]
    login_btns = AGL_SELECTORS["login_submit"]

    # If password field already visible, fill both and login.
    if _fill_first(page, password_selectors, password):
        logger.info("检测到密码输入框，开始登录")
        _fill_first(page, account_selectors, account)
        _check_keep_signed_in(page)
        if _click_first_visible(page, login_btns):
            logger.info("已点击登录按钮")
            try:
                page.wait_for_load_state("domcontentloaded", timeout=15000)
            except PlaywrightTimeoutError:
                logger.warning("登录后页面加载超时，继续尝试选择账号")
            _handle_account_selection(page)
            return True
        _handle_account_selection(page)
        return True

    # Otherwise fill account then continue, then fill password.
    account_filled = _fill_first(page, account_selectors, account)
    if account_filled:
        logger.info("已填写账号，点击继续")
        _click_first_visible(page, continue_btns)
        try:
            page.wait_for_selector("input[type='password']", timeout=8000)
        except PlaywrightTimeoutError:
            logger.warning("未等待到密码输入框，跳过登录")
            return True
        _fill_first(page, password_selectors, password)
        _check_keep_signed_in(page)
        _click_first_visible(page, login_btns)
        logger.info("已点击登录按钮")
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
        except PlaywrightTimeoutError:
            logger.warning("登录后页面加载超时，继续尝试选择账号")
        _handle_account_selection(page)
        return True

    return False


def _compute_next_tuesday() -> str:
    from datetime import datetime, timedelta

    today = datetime.now().date()
    base = today + timedelta(days=7)
    target_weekday = 1  # Tuesday
    delta = (target_weekday - base.weekday()) % 7
    target_date = base + timedelta(days=delta)
    return target_date.strftime("%Y/%m/%d")


def _format_ready_date(date_str: str | None) -> str | None:
    if not date_str:
        return None
    from datetime import datetime
    cleaned = str(date_str).strip().replace("/", "-")
    parts = cleaned.split("-")
    if len(parts) != 3:
        return None
    try:
        year, month, day = (int(p) for p in parts)
        return datetime(year, month, day).strftime("%Y/%m/%d")
    except Exception:
        return None


def fill_draft_fields(page, volume: float, weight: float, ready_date: str | None = None) -> None:
    entry_input = AGL_SELECTORS["entry_destination_input"]
    entry_option = AGL_SELECTORS["entry_destination_option_amp"]
    volume_input = AGL_SELECTORS["volume_input"]
    weight_input = AGL_SELECTORS["weight_input"]
    date_input = AGL_SELECTORS["cargo_ready_date_input"]

    logger.info("开始切换语言")
    _switch_language_to_zh_cn(page)
    # Wait for page to settle after language switch before interacting with inputs.
    _wait_for_stability(page, timeout_ms=15000)
    logger.info("开始填写订舱草稿字段")
    _wait_for_any_selector(page, entry_input, timeout_ms=config.AGL_PAGE_TIMEOUT_MS)
    _human_pause(800, 1500)
    _click_first_visible(page, entry_input)
    _human_pause(500, 1000)
    _click_first_visible(page, entry_option)

    _human_pause(600, 1200)
    _fill_first(page, volume_input, str(volume))
    _human_pause(500, 1000)
    _fill_first(page, weight_input, str(weight))

    ready_date = _format_ready_date(ready_date) or _compute_next_tuesday()
    _human_pause(700, 1500)
    _click_first_visible(page, date_input)
    _human_pause(500, 1000)
    _fill_first(page, date_input, ready_date)
    _dismiss_datepicker(page)


def search_and_book(page) -> None:
    search_btn = AGL_SELECTORS["search_button"]
    target_delivery = config.AGL_TARGET_DELIVERY_TYPE
    target_container = config.AGL_TARGET_CONTAINER_TYPE

    logger.info("点击搜索报价")
    _human_pause(1000, 2000)
    _click_first_visible(page, search_btn)
    if not _wait_for_any_selector(page, AGL_SELECTORS.get("booking_cards", []), timeout_ms=config.AGL_PAGE_TIMEOUT_MS):
        raise RuntimeError("搜索报价失败，未进入配送方式页面")
    
    _human_pause(1500, 3000)
    if target_delivery and target_container:
        logger.info("按配送类型/集装箱类型筛选预订: %s / %s", target_delivery, target_container)
        if not _apply_delivery_filters(page, target_delivery, target_container):
            raise RuntimeError("未找到配送类型筛选区域，无法勾选快船 LCL。")
        _human_pause(1000, 2000)
        if _click_first_booking_in_any_card(page):
            return
        raise RuntimeError(f"筛选后未找到可预订卡片：{target_delivery} + {target_container}")
    logger.info("点击预订（默认第一个卡片）")
    _human_pause(1000, 2000)
    if _click_first_booking_in_any_card(page):
        return
    logger.warning("未找到卡片内预订按钮，尝试页面级预订按钮")
    _human_pause(800, 1500)
    _click_first_visible(page, AGL_SELECTORS.get("booking_button_in_card", []))


def _fill_draft_booking(page, volume: float, weight: float, ready_date: str | None = None) -> None:
    fill_draft_fields(page, volume=volume, weight=weight, ready_date=ready_date)
    search_and_book(page)


def fill_complete_booking(page, data: Mapping[str, object], submit: bool = False) -> None:
    loading_input = AGL_SELECTORS["loading_method_input"]
    loading_option = AGL_SELECTORS["loading_method_option_amazon_pickup"]
    pickup_input = AGL_SELECTORS["pickup_location_input"]
    pickup_option = AGL_SELECTORS["pickup_location_option_yuhang"]
    location_input = AGL_SELECTORS["location_input"]
    location_option = AGL_SELECTORS["location_option_at_port"]
    customs_radio = AGL_SELECTORS["customs_info_radio"]
    goods_desc_input = AGL_SELECTORS["goods_description_input"]
    goods_qty_input = AGL_SELECTORS["goods_quantity_input"]
    carton_qty_input = AGL_SELECTORS["carton_quantity_input"]
    shipper_input = AGL_SELECTORS["shipper_input"]
    shipper_option = AGL_SELECTORS["shipper_option"]
    consignee_input = AGL_SELECTORS["consignee_input"]
    consignee_option = AGL_SELECTORS["consignee_option"]
    main_contact_input = AGL_SELECTORS["main_contact_input"]
    main_contact_option = AGL_SELECTORS["main_contact_option"]
    notify_input = AGL_SELECTORS["notify_party_input"]
    notify_option = AGL_SELECTORS["notify_party_option"]
    import_doc_input = AGL_SELECTORS["import_doc_provider_input"]
    import_doc_option = AGL_SELECTORS["import_doc_provider_option"]
    booking_party_input = AGL_SELECTORS["booking_party_input"]
    booking_party_option = AGL_SELECTORS["booking_party_option"]
    importer_input = AGL_SELECTORS["importer_of_record_input"]
    importer_option = AGL_SELECTORS["importer_of_record_option"]
    shipment_name_input = AGL_SELECTORS["shipment_name_input"]
    submit_btn = AGL_SELECTORS["submit_button"]

    logger.info("进入完成预订页面，开始填写信息")
    _wait_for_any_selector(page, loading_input, timeout_ms=config.AGL_PAGE_TIMEOUT_MS)
    _wait_for_stability(page, timeout_ms=15000)

    if not _select_dropdown(page, loading_input, loading_option, prefer_js=True):
        raise RuntimeError("装货方法选择失败")
    _wait_for_any_selector(page, pickup_input, timeout_ms=config.AGL_PAGE_TIMEOUT_MS)
    _human_pause(800, 1500)
    if not _select_dropdown(page, pickup_input, pickup_option):
        raise RuntimeError("提货位置选择失败")
    _human_pause(500, 1200)
    if not _select_dropdown(page, location_input, location_option):
        raise RuntimeError("位置选择失败")

    logger.info("选择海关入境申报单信息")
    _wait_for_any_selector(page, customs_radio, timeout_ms=config.AGL_PAGE_TIMEOUT_MS)
    _human_pause(1000, 2000)
    if not _click_customs_info_radio(page, "立即输入海关入境申报单信息"):
        raise RuntimeError("未能选择海关入境申报单信息选项")
    _wait_for_any_selector(page, goods_desc_input, timeout_ms=config.AGL_PAGE_TIMEOUT_MS)

    goods_desc = data.get("item_name")
    goods_qty = data.get("goods_qty")
    carton_qty = data.get("carton_qty")
    invoice_code = data.get("invoice_code")

    if goods_desc:
        _fill_first(page, goods_desc_input, str(goods_desc))
    if goods_qty is not None:
        _fill_first(page, goods_qty_input, str(goods_qty))
    if carton_qty is not None:
        _fill_first(page, carton_qty_input, str(carton_qty))

    _select_dropdown(page, shipper_input, shipper_option)
    _select_dropdown(page, consignee_input, consignee_option)
    _select_dropdown(page, main_contact_input, main_contact_option)
    _select_dropdown(page, notify_input, notify_option)
    _select_dropdown(page, import_doc_input, import_doc_option)
    _select_dropdown(page, booking_party_input, booking_party_option)
    _select_dropdown(page, importer_input, importer_option)

    if invoice_code:
        _fill_first(page, shipment_name_input, str(invoice_code))

    if submit:
        logger.info("点击提交")
        _click_first_visible(page, submit_btn)


def get_booking_payload(user_id: str) -> dict[str, object] | None:
    last = get_last_shipment(user_id)
    if not last:
        return None
    summary = last.get("packing_summary")
    if not summary:
        return None
    try:
        volume = float(summary.get("总体积（m³）-箱子"))
        weight = float(summary.get("总重量（kg）-箱子"))
        goods_qty = float(summary.get("发货数量"))
        carton_qty = float(summary.get("箱数"))
        ready_date = get_pickup_arrival_date(user_id)
        return {
            "volume": volume,
            "weight": weight,
            "goods_qty": goods_qty,
            "carton_qty": carton_qty,
            "item_name": summary.get("品名_首值"),
            "invoice_code": last.get("code"),
            "ready_date": ready_date,
        }
    except Exception:
        return None


def open_agl_page(page, account: str | None = None, password: str | None = None) -> None:
    logger.info("打开 Agl 页面")
    page.goto(config.AGL_URL, wait_until="domcontentloaded")
    _login_if_needed(page, account=account, password=password)
    logger.info("进入草稿订舱页面")
    page.goto(config.AGL_DRAFT_BOOKING_URL, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=config.AGL_PAGE_TIMEOUT_MS)
    except PlaywrightTimeoutError:
        pass


def prepare_booking(page, payload: Mapping[str, object], submit: bool = False) -> None:
    _fill_draft_booking(
        page,
        volume=payload["volume"],
        weight=payload["weight"],
        ready_date=payload.get("ready_date"),
    )
    fill_complete_booking(page, payload, submit=submit)


def submit_booking(page) -> None:
    submit_btn = AGL_SELECTORS["submit_button"]
    logger.info("提交订舱")
    _human_pause(800, 2000)
    _click_first_visible(page, submit_btn)


def query_shipment_id(page, invoice_no: str) -> str | None:
    """查询并获取预订单号 (Shipment ID)。"""
    logger.info("开始查询预订单号，发票号: %s", invoice_no)
    try:
        # 尝试等待搜索框出现
        found = _wait_for_any_selector(page, AGL_SELECTORS.get("management_search_bar", []), timeout_ms=10000)
        if not found:
            logger.info("未发现搜索框，尝试跳转到管理页面: %s", config.AGL_SHIPMENTS_URL)
            page.goto(config.AGL_SHIPMENTS_URL, wait_until="domcontentloaded")
            _wait_for_stability(page)

        _human_pause(500, 1200)
        if not _fill_first(page, AGL_SELECTORS.get("management_search_bar", []), invoice_no):
            logger.warning("无法填写搜索框")
            return None
        
        _human_pause(600, 1500)
        if not _click_first_ready(page, AGL_SELECTORS.get("management_search_icon", [])):
            logger.warning("无法点击搜索按钮")
            return None
        
        _wait_for_stability(page)
        
        # 等待链接出现
        link_selector = AGL_SELECTORS.get("shipment_id_link", ["//kat-link"])[0]
        try:
            page.wait_for_selector(link_selector, timeout=15000)
        except Exception:
            logger.warning("等待预订单号链接超时")
            return None
        
        _human_pause(800, 2000)
        link_locator = page.locator(link_selector).first
        shipment_id = (link_locator.text_content() or "").strip()
        if shipment_id:
            logger.info("成功获取预订单号: %s", shipment_id)
            return shipment_id
            
    except Exception as exc:
        logger.error("查询预订单号失败: %s", exc)
    return None


def take_full_page_screenshot(page, path: str) -> None:
    logger.info(f"保存截图: {path}")
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    if Image is None:
        logger.warning("未安装 Pillow，使用浏览器原生全页截图。")
        page.screenshot(path=path, full_page=True)
        return

    if _take_long_screenshot_improved(page, output_path):
        return

    logger.warning("滚动拼接截图失败，回退到浏览器原生全页截图。")
    page.screenshot(path=path, full_page=True)


def take_full_page_screenshot_zoom(page, path: str) -> None:
    logger.info(f"保存截图(破解滚动容器): {path}")
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _expand_scroll_containers_for_screenshot(page)
        _pre_scroll_for_lazy_load_zoom(page)
        _human_pause(800, 1200)
        page.screenshot(path=path, full_page=True, animations="disabled", timeout=60000)
        return
    except Exception as exc:
        logger.warning("破解滚动容器截图失败，回退默认截图: %s", exc)

    take_full_page_screenshot(page, path)


def _expand_scroll_containers_for_screenshot(page) -> None:
    page.evaluate(
        """
        async () => {
            const expandElement = (el) => {
                if (!el) return;
                el.style.height = 'auto';
                el.style.maxHeight = 'none';
                el.style.overflow = 'visible';
                el.style.position = 'relative';
            };

            document.querySelectorAll('*').forEach(el => {
                const style = window.getComputedStyle(el);
                if (style.overflowY === 'auto' || style.overflowY === 'scroll' || el.classList.contains('ember')) {
                    expandElement(el);
                }
            });
        }
        """
    )


def _pre_scroll_for_lazy_load_zoom(page) -> None:
    page.evaluate(
        """
        async () => {
            let totalHeight = document.body.scrollHeight;
            for (let i = 0; i < totalHeight; i += 800) {
                window.scrollTo(0, i);
                await new Promise(r => setTimeout(r, 100));
            }
            window.scrollTo(0, 0);
        }
        """
    )


def take_full_page_screenshot_expanded(page, path: str) -> None:
    logger.info(f"保存截图(扩展布局): {path}")
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        _expand_layout_for_screenshot(page)
        _pre_scroll_for_lazy_load(page)
        _human_pause(800, 1200)
        page.screenshot(path=path, full_page=True, animations="disabled")
        return
    except Exception as exc:
        logger.warning("扩展布局截图失败，回退默认截图: %s", exc)

    take_full_page_screenshot(page, path)


def _expand_layout_for_screenshot(page) -> None:
    page.evaluate(
        """
        async () => {
            const selectors = [
                '.desktop',
                '.flex-container',
                '.css-yj975h',
                '.help-panel-body',
                '.katal',
                'main',
                '#container'
            ];

            const fixStyle = (el) => {
                el.style.height = 'auto';
                el.style.maxHeight = 'none';
                el.style.overflow = 'visible';
                el.style.flex = 'none';
            };

            selectors.forEach(s => {
                document.querySelectorAll(s).forEach(fixStyle);
            });

            document.querySelectorAll('*').forEach(el => {
                const s = window.getComputedStyle(el);
                if (s.overflowY === 'auto' || s.overflowY === 'scroll' || s.display === 'flex') {
                    el.style.height = 'auto';
                    el.style.overflow = 'visible';
                }
            });

            document.documentElement.style.height = 'auto';
            document.body.style.height = 'auto';
        }
        """
    )


def _pre_scroll_for_lazy_load(page) -> None:
    page.evaluate(
        """
        async () => {
            for (let i = 0; i < document.body.scrollHeight; i += 800) {
                window.scrollTo(0, i);
                await new Promise(r => setTimeout(r, 50));
            }
            window.scrollTo(0, 0);
        }
        """
    )


def _init_scroll_target(page) -> dict | None:
    """初始化滚动目标：优先使用 window，必要时使用可滚动容器。"""
    try:
        return page.evaluate(
            """() => {
                const doc = document.documentElement;
                const body = document.body || {};
                const docScrollHeight = Math.max(
                    body.scrollHeight || 0,
                    doc.scrollHeight || 0,
                    body.offsetHeight || 0,
                    doc.offsetHeight || 0
                );
                const docScrollWidth = Math.max(
                    body.scrollWidth || 0,
                    doc.scrollWidth || 0,
                    body.offsetWidth || 0,
                    doc.offsetWidth || 0
                );
                const windowHeight = window.innerHeight || doc.clientHeight || 0;
                const windowWidth = window.innerWidth || doc.clientWidth || 0;
                const devicePixelRatio = window.devicePixelRatio || 1;

                // 优先使用 window 滚动
                if ((docScrollHeight - windowHeight) > 50) {
                    return {
                        source: 'window',
                        scrollHeight: docScrollHeight,
                        clientHeight: windowHeight,
                        clientWidth: windowWidth,
                        scrollTop: window.scrollY || 0,
                        rectLeft: 0,
                        rectTop: 0,
                        rectBottom: windowHeight,
                        rectHeight: windowHeight,
                        rectWidth: windowWidth,
                        docScrollWidth,
                        docScrollHeight,
                        devicePixelRatio,
                    };
                }

                const pickScrollable = () => {
                    const candidates = Array.from(document.querySelectorAll('*')).filter(el => {
                        const style = window.getComputedStyle(el);
                        const overflowY = style.overflowY || '';
                        if (style.display === 'none' || style.visibility === 'hidden') return false;
                        const rect = el.getBoundingClientRect();
                        const inView = rect.height > 50 && rect.width > 50 && rect.bottom > 0 && rect.top < window.innerHeight;
                        const scrollable = /(auto|scroll)/.test(overflowY);
                        const enough = (el.scrollHeight - el.clientHeight) > 50;
                        return inView && scrollable && enough;
                    });
                    let best = null;
                    let bestScore = 0;
                    for (const el of candidates) {
                        const rect = el.getBoundingClientRect();
                        const delta = el.scrollHeight - el.clientHeight;
                        const score = delta + rect.height * 0.5 + rect.width * 0.1;
                        if (score > bestScore) {
                            bestScore = score;
                            best = el;
                        }
                    }
                    return best;
                };

                const target = pickScrollable();
                if (target) {
                    const rect = target.getBoundingClientRect();
                    window.__agl_scroll_target = target;
                    return {
                        source: 'element',
                        scrollHeight: target.scrollHeight || 0,
                        clientHeight: target.clientHeight || 0,
                        clientWidth: target.clientWidth || 0,
                        scrollTop: target.scrollTop || 0,
                        rectLeft: rect.left,
                        rectTop: rect.top,
                        rectBottom: rect.bottom,
                        rectHeight: rect.height,
                        rectWidth: rect.width,
                        docScrollWidth,
                        docScrollHeight,
                        devicePixelRatio,
                    };
                }

                return {
                    source: 'window',
                    scrollHeight: docScrollHeight,
                    clientHeight: windowHeight,
                    clientWidth: windowWidth,
                    scrollTop: window.scrollY || 0,
                    rectLeft: 0,
                    rectTop: 0,
                    rectBottom: windowHeight,
                    rectHeight: windowHeight,
                    rectWidth: windowWidth,
                    docScrollWidth,
                    docScrollHeight,
                    devicePixelRatio,
                };
            }"""
        )
    except Exception:
        return None


def _take_long_screenshot_improved(page, output_path: Path) -> bool:
    """改进的滚动拼接截图方案（避免缩放导致右侧被裁切）。"""
    if Image is None:
        return False

    metrics = _init_scroll_target(page)
    if not metrics:
        logger.warning("无法获取页面尺寸信息，跳过滚动拼接。")
        return False

    scroll_height = int(metrics.get("scrollHeight") or 0)
    viewport_height = int(metrics.get("clientHeight") or 0)
    viewport_width = int(metrics.get("clientWidth") or 0)
    scroll_source = metrics.get("source")
    rect_height = int(metrics.get("rectHeight") or 0)
    rect_width = int(metrics.get("rectWidth") or 0)
    rect_top = float(metrics.get("rectTop") or 0)
    rect_left = float(metrics.get("rectLeft") or 0)

    clip = None

    if scroll_height <= 0 or viewport_height <= 0 or viewport_width <= 0:
        logger.warning("页面尺寸无效，跳过滚动拼接。")
        return False

    overlap = SCROLL_OVERLAP
    positions: list[int] = []
    if scroll_height <= viewport_height:
        positions = [0]
    else:
        current_pos = 0
        while current_pos < scroll_height:
            positions.append(current_pos)
            next_pos = current_pos + viewport_height - overlap
            if next_pos >= scroll_height - viewport_height:
                break
            current_pos = next_pos
        last_pos = max(0, scroll_height - viewport_height)
        if not positions or positions[-1] < last_pos:
            positions.append(last_pos)

    shots: list[Image.Image] = []
    try:
        from io import BytesIO

        for idx, y in enumerate(positions):
            page.evaluate(
                """(pos) => {
                    const target = window.__agl_scroll_target;
                    if (target) {
                        target.scrollTop = pos;
                        return {source: 'element', scrollTop: target.scrollTop || 0};
                    }
                    window.scrollTo(0, pos);
                    return {source: 'window', scrollTop: window.scrollY || 0};
                }""",
                y,
            )
            page.wait_for_timeout(max(SCREENSHOT_SCROLL_WAIT_MS, 500))

            temp_path = output_path.with_suffix(f".part{idx}.png")
            scale = float(metrics.get("devicePixelRatio") or 1)
            img_bytes = page.screenshot()
            img = Image.open(BytesIO(img_bytes)).convert("RGB")

            img.save(temp_path)
            shots.append(img)

        scale = float(metrics.get("devicePixelRatio") or 1)
        scroll_height_px = int(scroll_height * scale)
        full_width_css = int(metrics.get("docScrollWidth") or viewport_width)
        full_width_px = int(full_width_css * scale)

        stitched = Image.new("RGB", (full_width_px, scroll_height_px), color=(255, 255, 255))
        for idx, (y, img) in enumerate(zip(positions, shots)):
            paste_y_px = int(y * scale)
            paste_x_px = 0

            if paste_y_px + img.height > scroll_height_px:
                crop_h_px = scroll_height_px - paste_y_px
                if crop_h_px <= 0:
                    img.close()
                    continue
                img = img.crop((0, 0, img.width, crop_h_px))

            stitched.paste(img, (paste_x_px, paste_y_px))
            img.close()

            temp_path = output_path.with_suffix(f".part{idx}.png")
            temp_path.unlink(missing_ok=True)

        stitched.save(output_path)
        stitched.close()
        page.evaluate("() => window.scrollTo(0, 0)")
        return True
    except Exception as exc:
        logger.warning(f"滚动拼接截图失败: {exc}")
        for idx in range(len(shots) + 5):
            temp_path = output_path.with_suffix(f".part{idx}.png")
            temp_path.unlink(missing_ok=True)
        return False


def open_agl_draft_booking(
    headless: bool = False,
    auto_submit: bool = False,
    account: str | None = None,
    password: str | None = None,
) -> None:
    with sync_playwright() as p:
        browser, using_cdp = _connect_browser(p, headless=headless)
        context = _get_browser_context(browser, using_cdp)
        page = context.new_page()
        if not headless:
            _maximize_page_window(page)

        open_agl_page(page, account=account, password=password)

        summary = get_booking_payload()
        if not summary:
            raise RuntimeError("未找到装箱信息汇总，请先上传发货单Excel完成汇总。")
        prepare_booking(page, summary, submit=auto_submit)

        if not headless:
            # Keep browser open for manual steps.
            page.wait_for_timeout(24 * 60 * 60 * 1000)

        if not using_cdp:
            browser.close()


def open_agl_order_management(headless: bool = False) -> None:
    open_agl_draft_booking(headless=headless)


if __name__ == "__main__":
    open_agl_draft_booking(headless=config.AGL_HEADLESS, auto_submit=False)
