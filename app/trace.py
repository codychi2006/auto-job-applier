"""A plain log of the app's page decisions (data/trace.log), so a stuck run can be followed step by step.

One JSON object per line. It holds page addresses without their query strings, headings, button texts and box
labels, never what is typed into a box. The file is cut back to its newer half once it passes MAX_BYTES.
"""
import json
import threading
import time
from urllib.parse import urlsplit, urlunsplit

from .config import data_dir

MAX_BYTES = 2_000_000
_lock = threading.Lock()


def path():
    return data_dir() / "trace.log"


def clean_url(url) -> str:
    """The address without query string or fragment (they can carry sign-in tokens)."""
    try:
        p = urlsplit(url or "")
        return urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    except Exception:
        return ""


def page(snap: dict | None) -> dict:
    """What identifies a page in the log: host, path, first heading, buttons and boxes (labels and types only)."""
    snap = snap or {}
    return {"host": snap.get("host", ""), "path": snap.get("path", ""),
            "heading": (snap.get("headings") or [""])[0], "buttons": list(snap.get("buttons") or [])[:20],
            "inputs": [list(i) for i in (snap.get("inputs") or [])][:20]}


def fields(fs) -> list:
    return [[getattr(f, "label", ""), getattr(f, "field_type", "")] for f in (fs or [])][:30]


def log(event: str, **data) -> None:
    """Never raises: the log must not change what the app does."""
    try:
        line = json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "thread": threading.current_thread().name,
                           "event": event, **data}, default=str, ensure_ascii=False)
        with _lock:
            p = path()
            with open(p, "a", encoding="utf-8") as f:
                f.write(line + "\n")
            if p.stat().st_size > MAX_BYTES:
                text = p.read_text(encoding="utf-8")
                p.write_text(text[len(text) // 2:].split("\n", 1)[-1], encoding="utf-8")
    except Exception:
        pass
