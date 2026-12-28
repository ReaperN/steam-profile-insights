"""Logging setup with redaction of Steam credentials and user identifiers."""

import logging
import logging.handlers
import re
from typing import Literal
from urllib.parse import quote

from .config import config


def mask_secrets(text: object) -> str | None:
    """Replace configured secrets and URL keys with safe placeholders."""
    if text is None:
        return text
    value = str(text)
    spans: list[tuple[int, int, str]] = []

    def collect(pattern: str, replacement: str, flags: int = 0) -> None:
        """Collect the sensitive span from capture group 1 of each match."""
        for match in re.finditer(pattern, value, flags):
            start, end = match.span(1)
            spans.append((start, end, replacement))

    if config.STEAM_VANITY:
        for vanity in {config.STEAM_VANITY, quote(config.STEAM_VANITY, safe="")}:
            collect(
                rf"(?<![A-Za-z0-9])({re.escape(vanity)})(?![A-Za-z0-9])",
                "<REDACTED_VANITY>",
                re.IGNORECASE,
            )
    collect(
        r"(?:(?:https?:)?//(?:[A-Za-z0-9-]+\.)*steamcommunity\.com"
        r"(?::[0-9]+)?|(?<![A-Za-z0-9_/]))/id/([^/?#\s]+)",
        "<REDACTED_VANITY>",
        re.IGNORECASE,
    )
    api = config.API_KEY.get()
    if api:
        collect(
            rf"(?<![A-Za-z0-9])({re.escape(api)})(?![A-Za-z0-9])",
            "<REDACTED_API_KEY>",
        )
    if config.STEAM_ID:
        collect(
            rf"(?<![A-Za-z0-9])({re.escape(config.STEAM_ID)})(?![A-Za-z0-9])",
            "<REDACTED_STEAMID>",
        )
    collect(r"[?&]key=([^&\s]+)", "<REDACTED>", re.IGNORECASE)

    merged: list[tuple[int, int, str]] = []
    for start, end, replacement in sorted(spans):
        if merged and start < merged[-1][1]:
            previous_start, previous_end, previous_replacement = merged[-1]
            merged[-1] = (
                previous_start,
                max(previous_end, end),
                replacement if replacement == previous_replacement else "<REDACTED>",
            )
        else:
            merged.append((start, end, replacement))
    for start, end, replacement in reversed(merged):
        value = value[:start] + replacement + value[end:]
    return value


logger = logging.getLogger("steam_scraper")
logger.setLevel(logging.INFO)
try:
    handler = logging.handlers.RotatingFileHandler(
        config.LOGFILE,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
except OSError:
    handler = logging.FileHandler(config.LOGFILE, encoding="utf-8")
handler.setFormatter(
    logging.Formatter("%(asctime)s %(message)s", datefmt="[%Y-%m-%d %H:%M:%S]")
)
logger.addHandler(handler)

LogLevel = Literal["debug", "info", "warning", "error", "critical", "exception"]


def log(msg: object, source: str | None = None, level: LogLevel = "info") -> None:
    """Write a masked message at the requested log level."""
    masked_msg = mask_secrets(msg)
    final = f"SOURCE: {mask_secrets(source)} {masked_msg}" if source else masked_msg
    if level == "exception":
        logger.exception(final)
    else:
        getattr(logger, level)(final)
