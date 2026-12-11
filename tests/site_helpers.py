"""Small builders for the tests of what autofix adds (share cards, icon, action bar, JSON-LD)."""

import base64
import io
from datetime import date

from PIL import Image

from agent.autofix import autofix
from agent.pipeline import base_css
from agent.schemas import SiteFile
from tests.fakes import FONTS

TODAY = date(2026, 12, 11)


def png(path: str, w: int, h: int) -> SiteFile:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "#8899aa").save(buf, "PNG")
    return SiteFile(path=path, content=base64.b64encode(buf.getvalue()).decode(), encoding="base64")


def page(
    body: str = "<p>Hello</p>", *, title: str = "Padaria Sol | Bakery in Lisbon", desc: str | None = "Fresh bread every morning.",
    lang: str = "en", head: str = "", css: str = "base.css", path_up: str = "",
) -> str:
    meta = f'<meta name="description" content="{desc}">' if desc is not None else ""
    title_tag = f"<title>{title}</title>" if title is not None else ""
    return (
        f'<!doctype html><html lang="{lang}"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">{title_tag}{meta}'
        f'<link rel="stylesheet" href="{FONTS}"><link rel="stylesheet" href="{path_up}{css}">'
        f'<link rel="stylesheet" href="{path_up}styles.css">{head}</head><body>{body}</body></html>'
    )


def site(body: str = "<p>Hello</p>", *, extra=(), styles: str = ":root{--accent:#0b5d6b}", **kw) -> list[SiteFile]:
    files = [
        SiteFile(path="index.html", content=page(body, **kw), encoding="utf8"),
        SiteFile(path="styles.css", content=styles, encoding="utf8"),
        base_css(),
        *extra,
    ]
    return files


def run(files, *, name="Padaria Sol", language="en", **kw):
    return autofix(files, site_name=name, logos=set(), uploaded=set(), today=TODAY, language=language, **kw)


def get(files, path) -> SiteFile | None:
    return next((f for f in files if f.path == path), None)
