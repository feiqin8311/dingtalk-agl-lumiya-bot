"""Email helpers for Agl workflow."""

from .imap_poll import is_email_polling_active, start_email_polling, stop_email_polling

__all__ = [
    "is_email_polling_active",
    "start_email_polling",
    "stop_email_polling",
]
