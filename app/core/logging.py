"""Logging setup with automatic secret redaction."""

import logging
import re

_SECRET_PATTERN = re.compile(r"(sk_test_[A-Za-z0-9]+|sk_live_[A-Za-z0-9]+|whsec_[A-Za-z0-9]+)")


class SecretRedactingFilter(logging.Filter):
    """Mask Stripe secret and webhook signing tokens before emission."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _SECRET_PATTERN.sub("[REDACTED_SECRET]", record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: _SECRET_PATTERN.sub("[REDACTED_SECRET]", v) if isinstance(v, str) else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    _SECRET_PATTERN.sub("[REDACTED_SECRET]", v) if isinstance(v, str) else v
                    for v in record.args
                )
        return True


def configure_logging(level: str = "INFO") -> None:
    """Configure root logger with secret redaction filter."""
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    root = logging.getLogger()
    redactor = SecretRedactingFilter()
    for handler in root.handlers:
        handler.addFilter(redactor)
