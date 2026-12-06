import logging
import sys
from logging.handlers import RotatingFileHandler
from .config import ROOT

_configured = False


def get(name: str) -> logging.Logger:
    global _configured
    if not _configured:
        (ROOT / "logs").mkdir(exist_ok=True)
        fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        root = logging.getLogger("ssk")
        root.setLevel(logging.INFO)
        fh = RotatingFileHandler(ROOT / "logs" / "ssk.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(fmt)
        root.addHandler(fh)
        root.addHandler(sh)
        _configured = True
    return logging.getLogger(f"ssk.{name}")
