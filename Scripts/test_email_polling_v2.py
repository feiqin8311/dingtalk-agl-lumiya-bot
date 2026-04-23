import os
import sys
import logging
import time
from pathlib import Path

# Add project root to sys.path
project_root = Path(__file__).parent.parent.absolute()
sys.path.append(str(project_root))

from Bot import config
from Bot.core.state import set_last_shipment, set_shipment_id, update_last_shipment_summary
from Bot.email.imap_poll import start_email_polling

# Setup logging
config.IMAP_LOOKBACK_TODAY = True  # 强制从今天开始
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger("TestEmailPolling")

# Mock DingTalk functions to avoid real network requests during test
import Bot.dingtalk.dingtalk_api as dingtalk_api
def mock_send_text(webhook, text):
    logger.info(f"[MOCK DINGTALK TEXT] Webhook: {webhook}, Content: {text}")
    return True

def mock_send_file(webhook, path):
    logger.info(f"[MOCK DINGTALK FILE] Webhook: {webhook}, Path: {path}")
    return True

dingtalk_api.send_session_text = mock_send_text
dingtalk_api.send_session_file = mock_send_file

# --- 注入调试逻辑：打印所有轮询到的邮件标题 ---
import Bot.email.imap_poll as imap_poll
original_process = imap_poll._process_message

def wrapped_process(pending_id, session_webhook, message, target_dir, found, user_id, logger):
    if message:
        subject = imap_poll._decode_header(message.get("Subject", ""))
        logger.info(f">>> [轮询到邮件] 标题: {subject}")
    return original_process(pending_id, session_webhook, message, target_dir, found, user_id, logger)

imap_poll._process_message = wrapped_process

# --- 进一步注入：打印所有附件名称和匹配结果 ---
original_collect = imap_poll._collect_candidate_attachments

def wrapped_collect(message, found):
    candidates = original_collect(message, found)
    # 打印所有附件看看
    for part in message.walk():
        if part.is_multipart(): continue
        filename = part.get_filename()
        if filename:
            decoded = imap_poll._decode_header(filename)
            tag = imap_poll.rules.match_attachment(decoded)
            logger.info(f"  - [发现附件] 文件名: {decoded}, 匹配标签: {tag}")
    
    # 也打印通过链接识别的“附件”
    text_links = imap_poll._extract_secure_attach_links(message)
    for filename, url in text_links:
        tag = imap_poll.rules.match_attachment(filename)
        logger.info(f"  - [发现链接附件] 文件名: {filename}, 标签: {tag}, URL: {url}")

    return candidates

imap_poll._collect_candidate_attachments = wrapped_collect
# ----------------------------------------------

def test_polling():
    # 模拟用户和会话信息
    user_id = "test_user_001"
    pending_id = user_id
    session_webhook = config.AGL_GROUP_WEBHOOK or "https://oapi.dingtalk.com/robot/send?access_token=mock"
    
    # 准备测试单号和文件夹
    shipment_id = "AL0-VSYQJ6PUPUGEE"
    invoice_no = "26LT019"
    folder_name = f"{invoice_no} Test Shipment"
    target_dir = os.path.join(config.FOLDER_BASE_DIR, folder_name)
    
    # 创建测试文件夹
    if not os.path.exists(target_dir):
        os.makedirs(target_dir)
        logger.info(f"创建测试文件夹: {target_dir}")
    
    # 设置状态
    logger.info(f"设置测试状态: user_id={user_id}, shipment_id={shipment_id}")
    set_last_shipment(
        user_id=user_id,
        order_no=invoice_no,
        code="2026-TEST-001",
        remark="测试备注",
        folder_path=target_dir,
        base_dir=config.FOLDER_BASE_DIR,
        excel_path=config.REGISTER_EXCEL_PATH,
        sheet_name=config.REGISTER_SHEET
    )
    set_shipment_id(user_id, shipment_id)
    
    # 准备装箱汇总数据（模拟）
    mock_summary = {
        "total_boxes": 10,
        "total_weight": 200,
        "total_cbm": 1.5,
        "details": []
    }
    update_last_shipment_summary(user_id, mock_summary)
    
    logger.info(f"启动邮箱轮询测试，预订单号: {shipment_id}")
    success = start_email_polling(
        pending_id=pending_id,
        session_webhook=session_webhook,
        target_dir=target_dir,
        user_id=user_id,
        logger=logger
    )
    
    if success:
        logger.info("轮询线程已启动，请查看后续日志输出。")
        logger.info("程序将保持运行 5 分钟以供观察...")
        try:
            time.sleep(300)
        except KeyboardInterrupt:
            logger.info("测试手动停止。")
    else:
        logger.error("轮询启动失败。")

if __name__ == "__main__":
    test_polling()
