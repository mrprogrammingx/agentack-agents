"""A small, tested set of line icons (24×24, stroked in currentColor by base.css).

The Builder writes <span class="icon" data-icon="NAME"></span>; autofix puts the SVG in, so a site
never shows a model's own scribble. Our own drawings, no third-party icon set.
"""

ICONS: dict[str, str] = {
    "phone": '<path d="M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2"/>',
    "mail": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
    "map-pin": '<path d="M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11z"/><circle cx="12" cy="10" r="2.5"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "calendar": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M16 3v4M8 3v4M3 10h18"/>',
    "chat": '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 21l1.9-5.4A8 8 0 1 1 21 12z"/>',
    "flower": '<circle cx="12" cy="12" r="2.5"/><circle cx="12" cy="6.5" r="3"/><circle cx="17.5" cy="12" r="3"/>'
              '<circle cx="12" cy="17.5" r="3"/><circle cx="6.5" cy="12" r="3"/>',
    "leaf": '<path d="M5 19C5 11 11 5 20 5c0 9-6 15-14 15"/><path d="M5 19l8-8"/>',
    "heart": '<path d="M12 20s-7-4.4-9-8.5C1.6 8.4 3.5 5 7 5c2 0 3.5 1.2 5 3 1.5-1.8 3-3 5-3 3.5 0 5.4 3.4 4 6.5C19 15.6 12 20 12 20z"/>',
    "gift": '<rect x="3" y="8" width="18" height="4" rx="1"/><path d="M5 12v9h14v-9M12 8v13"/>'
            '<path d="M12 8C10.5 4 7 3.5 7 6s3 2 5 2zm0 0c1.5-4 5-4.5 5-2s-3 2-5 2z"/>',
    "star": '<polygon points="12 3 14.8 8.8 21 9.6 16.5 14 17.6 20.2 12 17.2 6.4 20.2 7.5 14 3 9.6 9.2 8.8"/>',
    "check": '<path d="M5 12.5 10 17 19 7"/>',
    "truck": '<rect x="2" y="7" width="12" height="9" rx="1"/><path d="M14 10h4l3 3v3h-7"/>'
             '<circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>',
    "sparkle": '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.4 1.4M17.6 17.6 19 19M5 19l1.4-1.4M17.6 6.4 19 5"/>',
    "bread": '<path d="M4 11a4 4 0 0 1 3-6h10a4 4 0 0 1 3 6v8a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1z"/><path d="M9 10v3M15 10v3"/>',
    "cup": '<path d="M4 8h12v6a5 5 0 0 1-5 5H9a5 5 0 0 1-5-5z"/><path d="M16 10h2a2 2 0 0 1 0 4h-2M8 3v2M12 3v2"/>',
    "camera": '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7l1.5-3h5L16 7"/><circle cx="12" cy="13.5" r="3.5"/>',
    "user": '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    "home": '<path d="M3 11 12 4l9 7M5 10v10h14V10"/>',
    "bag": '<path d="M5 8h14l-1 13H6z"/><path d="M9 8a3 3 0 0 1 6 0"/>',
    "book": '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19V5"/>',
    "scissors": '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/><path d="M8 7.5 20 18M8 16.5 20 6"/>',
    "briefcase": '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V5h6v2M3 13h18"/>',
    "globe": '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
    "pen": '<path d="M4 20l4-1L19 8l-3-3L5 16z"/>',
    "code": '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4"/>',
    "shield": '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/>',
    "arrow-right": '<path d="M5 12h14M13 6l6 6-6 6"/>',
}


def svg(name: str) -> str | None:
    body = ICONS.get(name)
    if body is None:
        return None
    return f'<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">{body}</svg>'
