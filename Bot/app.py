# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Entrypoint for Agl DingTalk bot."""

from __future__ import annotations

import argparse
import logging
import sys
from typing import Optional

import dingtalk_stream

from . import config
from .core.openpyxl_patch import apply_openpyxl_merge_patch
from .core.state import clear_all_pending_excel
from .dingtalk.handlers import AglBotHandler


def setup_logger() -> logging.Logger:
    logger = logging.getLogger()
    if logger.handlers:
        logger.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(config.LOG_FORMAT))
    logger.addHandler(handler)
    logger.setLevel(getattr(logging, config.LOG_LEVEL))
    logger.propagate = False
    return logger


def define_options():
    parser = argparse.ArgumentParser(description='钉钉机器人 - AGL订仓流程')
    parser.add_argument('--client_id', dest='client_id', required=False)
    parser.add_argument('--client_secret', dest='client_secret', required=False)
    parser.add_argument('--excel', default=config.REGISTER_EXCEL_PATH, help='登记表路径')
    parser.add_argument('--sheet', default=config.REGISTER_SHEET, help='Sheet名称')
    parser.add_argument('--base', default=config.FOLDER_BASE_DIR, help='文件夹根目录')
    parser.add_argument('--remark', default=config.DEFAULT_REMARK, help='L列备注')
    return parser.parse_args()


def main(client_id: Optional[str] = None, client_secret: Optional[str] = None):
    logger = setup_logger()
    logger.info("=" * 40)
    logger.info("钉钉机器人启动中...")
    logger.info("=" * 40)
    apply_openpyxl_merge_patch(logger)
    clear_all_pending_excel()

    try:
        options = define_options()
    except Exception:
        options = None

    if client_id is None:
        client_id = (options.client_id if options else None) or config.CLIENT_ID
    if client_secret is None:
        client_secret = (options.client_secret if options else None) or config.CLIENT_SECRET

    if not client_id or not client_secret:
        logger.error("❌ 缺少 client_id 或 client_secret")
        sys.exit(1)

    credential = dingtalk_stream.Credential(client_id, client_secret)
    client = dingtalk_stream.DingTalkStreamClient(credential)

    handler = AglBotHandler(
        logger=logger,
        excel_path=(options.excel if options else None),
        sheet_name=(options.sheet if options else None),
        base_dir=(options.base if options else None),
        remark=(options.remark if options else None),
    )

    client.register_callback_handler(
        dingtalk_stream.chatbot.ChatbotMessage.TOPIC,
        handler,
    )

    logger.info("✅ 钉钉机器人启动成功，等待消息...")

    try:
        client.start_forever()
    except KeyboardInterrupt:
        logger.info("\n⏹️  收到停止信号，正在关闭...")
    except Exception as exc:
        logger.error(f"❌ 运行时错误: {exc}", exc_info=True)
        sys.exit(1)


if __name__ == '__main__':
    main(config.CLIENT_ID, config.CLIENT_SECRET)
