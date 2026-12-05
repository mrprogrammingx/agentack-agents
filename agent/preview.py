"""Draft preview links: signed tokens and the rules for serving a draft's files.

A token is `<chat_id>.<round>.<expiry>.<signature>`, the signature an HMAC-SHA256 (with
AGENT_HASH_SECRET, under its own "preview:" label) of the other three parts. It is valid for
TOKEN_SECONDS and only while the chat's draft is still that round (the service checks the draft).
"""

import base64
import hashlib
import hmac
import re

from agent.checks import PAID_EXTENSIONS, extension

TOKEN_SECONDS = 30 * 60
_TOKEN = re.compile(r"(?P<chat>[A-Za-z0-9_-]{1,100})\.(?P<round>\d{1,2})\.(?P<exp>\d{1,12})\.(?P<sig>[A-Za-z0-9_-]{43})")

CONTENT_TYPES = {
    "html": "text/html; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "svg": "image/svg+xml",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "avif": "image/avif",
    "ico": "image/x-icon",
    "woff2": "font/woff2",
    "woff": "font/woff",
    "ttf": "font/ttf",
    "otf": "font/otf",
    "mp4": "video/mp4",
    "webm": "video/webm",
    "txt": "text/plain; charset=utf-8",
    "json": "application/json",
}
assert set(CONTENT_TYPES) == PAID_EXTENSIONS

# Sec-Fetch-Dest values a draft may be fetched with: the frame itself and what a page inside it loads.
# Anything else a browser sends ("document": opened in a tab of its own, "embed", "object", "frame",
# "worker", "empty", ...) is refused, so a draft can't be shared as free hosting.
FRAME_DESTS = {"iframe", "style", "script", "image", "font", "audio", "video", "track"}


def make_token(secret: str, chat_id: str, round_: int, now: float) -> str:
    expires = int(now) + TOKEN_SECONDS
    return f"{chat_id}.{round_}.{expires}.{_sign(secret, chat_id, round_, expires)}"


def read_token(secret: str, token: str, now: float) -> tuple[str, int] | None:
    """(chat_id, round) of a valid, unexpired token; None for anything else."""
    m = _TOKEN.fullmatch(token)
    if not m:
        return None
    chat_id, round_, expires = m["chat"], int(m["round"]), int(m["exp"])
    if not hmac.compare_digest(m["sig"], _sign(secret, chat_id, round_, expires)):
        return None
    if not now < expires <= now + TOKEN_SECONDS + 60:
        return None
    return chat_id, round_


def draft_path(path: str) -> str | None:
    """The draft file a URL path asks for ("" and "x/" mean index.html), or None if not servable."""
    if path == "" or path.endswith("/"):
        path += "index.html"
    if any(segment in ("", ".", "..") or segment.startswith(".") for segment in path.split("/")):
        return None
    return path if extension(path) in PAID_EXTENSIONS else None


def headers(path: str, allowed_origin: str) -> dict[str, str]:
    ancestors = allowed_origin.strip() or "'none'"
    return {
        "Content-Type": CONTENT_TYPES[extension(path)],
        "Content-Security-Policy": f"sandbox allow-scripts allow-forms allow-popups; frame-ancestors {ancestors}",
        "X-Robots-Tag": "noindex, nofollow",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


def _sign(secret: str, chat_id: str, round_: int, expires: int) -> str:
    mac = hmac.new(secret.encode(), f"preview:{chat_id}.{round_}.{expires}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")
