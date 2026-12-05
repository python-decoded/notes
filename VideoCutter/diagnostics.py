"""Local rotating diagnostics for media playback and export."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re

logger = logging.getLogger("VideoCutter")


def configure_logging(root: Path) -> None:
    if logger.handlers:
        return
    try:
        root.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(root / "VideoCutter.log", maxBytes=1_048_576,
                                      backupCount=2, encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)


def safe_detail(message: str) -> str:
    message = re.sub(r"https?://[^\s]+", "[URL hidden]", message, flags=re.IGNORECASE)
    return " ".join(message.split())[:1500]
