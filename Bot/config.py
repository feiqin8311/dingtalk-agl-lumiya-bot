# !/usr/bin/env python
# -*- coding: utf-8 -*-
"""Config for the Agl DingTalk bot."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent

# Load .env (project root first, then package dir)
for candidate in (PROJECT_ROOT / '.env', PACKAGE_DIR / '.env'):
    if candidate.exists():
        load_dotenv(candidate)
        break

# DingTalk credentials (validated in app.py)
CLIENT_ID = os.getenv('CLIENT_ID')
CLIENT_SECRET = os.getenv('CLIENT_SECRET')
ROBOT_CODE = os.getenv('ROBOT_CODE')

# Operation users (optional). If empty, allow all.
_operation_users_str = os.getenv('AGL_OPERATION_USERS')
OPERATION_USERS = [uid.strip() for uid in _operation_users_str.split(',') if uid.strip()]

ALLOW_ALL_IF_NO_USERS = True

# Paths

REGISTER_EXCEL_PATH = r"\\192.168.0.45\供应链管理\2 物流发货管理\17.单证数据表维护\测试\2026出货发票号登记表.xlsx"
# REGISTER_EXCEL_PATH = r"\\192.168.0.45\供应链管理\2 物流发货管理\2026出货发票号登记表.xlsx"
REGISTER_SHEET = '报关'
FOLDER_BASE_DIR = r"\\192.168.0.45\供应链管理\2 物流发货管理\17.单证数据表维护\测试"
# FOLDER_BASE_DIR = r"\\192.168.0.45\供应链管理\2 物流发货管理\5 鲁米亚 发货登记\2025年\3.B2B"
DEFAULT_REMARK = '美国AGLAMP'
PACKING_SHEET_NAME = '装箱信息'
PICKUP_INFO_TEMPLATE = str(PROJECT_ROOT / "Template" / "提货信息表-汇总.xlsm")

# Agl website
AGL_URL = 'https://www.agl.amazon.com/freight-puma/'
AGL_SHIPMENTS_URL = 'https://www.agl.amazon.com/shipments'
AGL_USERNAME = os.getenv('AGL_USERNAME')
AGL_PASSWORD = os.getenv('AGL_PASSWORD')
AGL_DRAFT_BOOKING_URL = 'https://www.agl.amazon.com/draft-booking'
AGL_PAGE_TIMEOUT_MS = 180000

AGL_CONFIRM_TIMEOUT_SEC = 86400  # 延长到 24 小时，基本取消限制
AGL_HEADLESS = False
AGL_USE_CDP = True
AGL_CDP_ENDPOINT = os.getenv('CDP_ENDPOINT')
AGL_AUTO_START_CDP = True
AGL_CDP_START_TIMEOUT_SEC = 15
AGL_CHROME_USER_DATA_DIR = os.getenv('CHROME_USER_DATA_DIR')

AGL_COMMAND_START = '开始订舱'
AGL_COMMAND_CONFIRM = '确认提交'
AGL_COMMAND_CANCEL = '取消提交'
AGL_COMMAND_RESET = '重置'
AGL_COMMAND_START_EMAIL = '开始后半段'
AGL_AUTO_START_BOOKING = os.getenv('AGL_AUTO_START_BOOKING').lower() in ('1', 'true', 'yes')

# Booking selection rules (delivery method page)
AGL_TARGET_DELIVERY_TYPE = '快船'
AGL_TARGET_CONTAINER_TYPE = 'LCL'

# IMAP settings for inbound notice attachments
IMAP_HOST = os.getenv('IMAP_HOST')
IMAP_PORT = int(os.getenv('IMAP_PORT'))
IMAP_USE_SSL = os.getenv('IMAP_USE_SSL').lower() in ('1', 'true', 'yes')
IMAP_USER = os.getenv('IMAP_USER')
IMAP_PASS = os.getenv('IMAP_PASS')
IMAP_FOLDER = 'INBOX'
# Poll every 10 minutes; set timeout <= 0 for no limit.
IMAP_POLL_INTERVAL = 600
IMAP_POLL_TIMEOUT_SEC = 0
IMAP_REVIEW_TIMEOUT_SEC = 86400  # 延长到 24 小时
IMAP_COMMAND_CONFIRM = '确认下载'
IMAP_COMMAND_CANCEL = '取消下载'
IMAP_LOOKBACK_YESTERDAY = os.getenv('IMAP_LOOKBACK_YESTERDAY').lower() in ('1', 'true', 'yes')
IMAP_LOOKBACK_MINUTES = int(os.getenv('IMAP_LOOKBACK_MINUTES'))

# Pickup info default contact
AGL_PICKUP_CONTACT = '王主管 +86 18989885025'
AGL_PICKUP_TIME = os.getenv('AGL_PICKUP_TIME')
AGL_SHIPMENT_DETAIL_SHEET = '发货单详情'
AGL_SHIPMENT_NO_HEADER = '发货单号'
AGL_SHIPMENT_WAREHOUSE_HEADER = '发货仓库（单据明细）'
PACKING_SKU_HEADER = 'SKU'
PACKING_COUNTRY_HEADER = '国家'
PACKING_SHIPMENT_NO_HEADER = '发货单号'

AGL_PROCUREMENT_NOTIFY_ENABLED = True
AGL_PROCUREMENT_USER_MAP = {
    '孙倩倩': '15534814437058863',
    '辛方': '0109272824441165694',
}

AGL_GROUP_WEBHOOK = os.getenv('AGL_GROUP_WEBHOOK')
AGL_GROUP_SECRET = os.getenv('AGL_GROUP_SECRET')
_warehouse_at_mobiles = os.getenv('AGL_WAREHOUSE_AT_MOBILES')
AGL_WAREHOUSE_AT_MOBILES = [mobile.strip() for mobile in _warehouse_at_mobiles.split(',') if mobile.strip()]
_doc_at_mobiles = os.getenv('AGL_DOC_AT_MOBILES')
AGL_DOC_AT_MOBILES = [mobile.strip() for mobile in _doc_at_mobiles.split(',') if mobile.strip()]

# Product info + supplier lookup
PRODUCT_INFO_PATH = r"\\192.168.0.45\供应链管理\2 物流发货管理\17.单证数据表维护\产品信息单证专用.xlsx"
PRODUCT_INFO_SHEET = '产品信息单证专用'
PRODUCT_INFO_SKU_HEADER = '*SKU'
PRODUCT_INFO_SUPPLIER_HEADER = '供应商名称'

# Factory inbound list
FACTORY_LIST_PATH = r"\\192.168.0.45\供应链管理\2 物流发货管理\8 芋圆\工厂进仓清单20251103.xlsx"
FACTORY_LIST_SHEET = 'Sheet1'
FACTORY_LIST_SUPPLIER_HEADER = '供应商名称'
FACTORY_LIST_ADDRESS_HEADER = '详细地址，精确到门牌号'
FACTORY_LIST_CONTACT_HEADER = '联系人'
FACTORY_LIST_PHONE_HEADER = '联系电话'

# SMTP settings (reply with pickup info attachment)
SMTP_HOST = os.getenv('SMTP_HOST')
SMTP_PORT = int(os.getenv('SMTP_PORT'))
SMTP_USE_SSL = os.getenv('SMTP_USE_SSL').lower() in ('1', 'true', 'yes')
SMTP_USER = os.getenv('SMTP_USER')
SMTP_PASS = os.getenv('SMTP_PASS')
SMTP_FROM = SMTP_USER or ''
SMTP_REVIEW_TIMEOUT_SEC = int(os.getenv('SMTP_REVIEW_TIMEOUT_SEC'))
SMTP_COMMAND_CONFIRM = os.getenv('SMTP_COMMAND_CONFIRM')
SMTP_COMMAND_CANCEL = os.getenv('SMTP_COMMAND_CANCEL')

# Lingxing (领星) automation
LINGXING_URL = 'https://erp.lingxing.com/erp/home'
LINGXING_DELIVERY_URL = 'https://erp.lingxing.com/erp/msupply/DeliveryOrderDetail?order_sn='
LINGXING_USERNAME = os.getenv('LINGXING_USERNAME')
LINGXING_PASSWORD = os.getenv('LINGXING_PASSWORD')
LINGXING_HEADLESS = False
LINGXING_TIMEOUT_MS = 60000
LINGXING_REMARK = '资料已全部上传，FBA标签一式两份，进仓单打印两份 代取件+{总箱数}箱+龙舟+{日期}取件'

# Lingxing OpenAPI (fetch shipment "remark"/备货字段)
LINGXING_API_HOST = os.getenv('LINGXING_API_HOST')
LINGXING_TOKEN_URL = os.getenv('LINGXING_TOKEN_URL')
LINGXING_API_KEY = os.getenv('LINGXING_API_KEY')
LINGXING_API_SECRET = os.getenv('LINGXING_API_SECRET')
LINGXING_TOKEN_REQUEST_KEY = os.getenv('LINGXING_TOKEN_REQUEST_KEY')
LINGXING_SSL_VERIFY = True
LINGXING_COMMAND_STOCK = '查询备货'
LINGXING_CLOSE_BROWSER = os.getenv('LINGXING_CLOSE_BROWSER').lower() in ('1', 'true', 'yes')
LINGXING_UPLOAD_WAIT_SEC = int(os.getenv('LINGXING_UPLOAD_WAIT_SEC'))
LINGXING_CONFIRM_WAIT_SEC = int(os.getenv('LINGXING_CONFIRM_WAIT_SEC'))

CODE_COL_INDEX = 11  # K
REMARK_COL_INDEX = 12  # L

# State file
STATE_DIR = os.path.join(str(PROJECT_ROOT), 'State')
STATE_FILE_PATH = os.path.join(STATE_DIR, 'agl_state.json')
os.makedirs(STATE_DIR, exist_ok=True)

# Downloaded files
DOWNLOAD_DIR = os.path.join(str(PROJECT_ROOT), 'Files')
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

# Screenshots
SCREENSHOTS_DIR = os.path.join(str(PROJECT_ROOT), 'Screenshots')
os.makedirs(SCREENSHOTS_DIR, exist_ok=True)

# DingTalk API endpoints
DINGTALK_API_BASE_URL = 'https://api.dingtalk.com'
DINGTALK_TOKEN_URL = f'{DINGTALK_API_BASE_URL}/v1.0/oauth2/accessToken'
DINGTALK_FILE_DOWNLOAD_URL = f'{DINGTALK_API_BASE_URL}/v1.0/robot/messageFiles/download'

# Logging
LOG_LEVEL = 'INFO'
LOG_FORMAT = '%(asctime)s %(name)-12s %(levelname)-8s %(message)s [%(filename)s:%(lineno)d]'
