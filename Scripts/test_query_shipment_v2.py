# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Enhanced test script for Agl shipment ID query selectors."""

import sys
import os
import logging
import random
import time

# Add project root to sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(PROJECT_ROOT)

from playwright.sync_api import sync_playwright
from Bot.agl import agl_web, selectors
from Bot import config

# Ensure logging is visible
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def test_query():
    playwright = None
    browser = None
    try:
        playwright = sync_playwright().start()
        
        # Connect to the existing browser opened by start_chrome.bat (CDP)
        logger.info(f"正在尝试连接到 CDP 端点: {config.AGL_CDP_ENDPOINT}")
        browser = playwright.chromium.connect_over_cdp(config.AGL_CDP_ENDPOINT)
        
        # Get the current page
        context = browser.contexts[0]
        if not context.pages:
            logger.error("未找到打开的页面，请确保已经打开了 Agl 页面。")
            return
            
        page = context.pages[0]
        logger.info(f"已连接到页面: {page.url}")
        
        # 记录当前页面状态
        screenshot_path = os.path.join(PROJECT_ROOT, "Scripts", "debug_management_page.png")
        page.screenshot(path=screenshot_path)
        logger.info(f"已保存当前页面截图到: {screenshot_path}")

        # 检查搜索框
        search_selectors = selectors.AGL_SELECTORS.get("management_search_bar", [])
        logger.info(f"正在检查搜索框定位符: {search_selectors}")
        found_bar = False
        for s in search_selectors:
            loc = page.locator(s)
            if loc.count() > 0 and loc.first.is_visible():
                logger.info(f"✅ 找到可见的搜索框: {s}")
                found_bar = True
                break
        
        if not found_bar:
            logger.warning("❌ 所有的搜索框定位符均不可见。正在尝试跳转到正确地址...")
            page.goto(config.AGL_SHIPMENTS_URL, wait_until="domcontentloaded")
            time.sleep(3) # 等待渲染
            page.screenshot(path=screenshot_path)
            logger.info("已重新跳转并更新截图。")

        # 执行查询逻辑
        invoice_no = "26LT019"
        shipment_id = agl_web.query_shipment_id(page, invoice_no)
        
        if shipment_id:
            print(f"\n[SUCCESS] 成功提取到预订单号: {shipment_id}")
        else:
            print("\n[FAILED] 未能提取到预订单号。")
            
    except Exception as e:
        logger.error(f"测试脚本执行出错: {e}")
    finally:
        if playwright:
            playwright.stop()

if __name__ == "__main__":
    test_query()
