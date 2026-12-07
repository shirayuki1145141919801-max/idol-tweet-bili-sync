import logging
import re
from typing import Any


SENSITIVE_PATTERNS = [
    re.compile(r"(password\s*=\s*)[^&\s]+", re.IGNORECASE),
    re.compile(r"(token\s*=\s*)[^&\s]+", re.IGNORECASE),
    re.compile(r"(cookie\s*=\s*)[^&\s]+", re.IGNORECASE),
    re.compile(r"(authorization\s*[:=]\s*)[^&\s]+", re.IGNORECASE),
]


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def redact(value: Any) -> str:
    text = str(value)
    for pattern in SENSITIVE_PATTERNS:
        text = pattern.sub(r"\1[REDACTED]", text)
    return text


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    root = logging.getLogger()
    if not any(isinstance(f, RedactingFilter) for f in root.filters):
        root.addFilter(RedactingFilter())
