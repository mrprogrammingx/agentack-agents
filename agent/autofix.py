"""Fixes made in code, before the checks, so a simple mistake doesn't cost a whole Builder round.

- a copyright year that isn't this year becomes this year;
- on a site we built, aria-current is taken off links to a part of a page (#services): it would look active forever;
- on a site we built, .button--whatsapp-green becomes the plain accent .button unless the person asked for that green;
- a logo the person did not upload: the file is removed, an <img> showing it becomes the name in type;
- a page without a web font gets a Google Fonts <link> for the fonts its CSS already names
  (the base.css defaults if it names none);
- <span class="icon" data-icon="NAME"> gets that icon from our set (agent/design/icons.py);
- fonts follow the site's language: a font without its letters (Fraunces on a Persian site) is
  swapped for the script's pair from agent/design/fonts.py, and right-to-left pages get dir="rtl";
- on right-to-left pages, phone numbers are wrapped in <bdi dir="ltr"> so "+374 98765432" is not
  shown as "98765432 374+";
- a phone number in page text becomes a tel: link (the visible text and any <bdi dir="ltr"> kept; a number
  already inside a link is left alone; a number that isn't valid once normalised is skipped);
- CSS rules for pieces no page uses (a .faq with no FAQ) are removed (agent/dead_css.py), if unsure they stay;
- a site we built without a robots.txt gets one that lets everything be crawled;
- on a right-to-left site we built, the Builder's CSS follows the text direction: no direction: ltr on
  blocks, no row-reverse that undoes the mirroring, logical sides instead of left/right (agent/rtl_fix.py);
- on a site we built (one that has base.css), every page links base.css before its own stylesheets,
  so the header, menu, sections and icons never depend on the Builder remembering the link;
- on a site we built, the header's .brand (the site name or logo) links to the home page;
- on a site we built, the header gets our menu button, HTML and CSS only (guest sites have no JavaScript): a checkbox
  and a <label> with a three-line icon and "Menu" in the site's language, just before nav.site-nav (given
  id="site-nav"); base.css shows it on phones and opens the nav when it is checked. Any menu button the Builder drew
  (a checkbox, its label, a .menu-toggle or hamburger button) is removed first, so adding it again changes nothing
  (menu_toggle);
- on a site we built, each page with a WhatsApp/Telegram/email, tel: or map link gets the small phone-only action bar
  (agent/action_bar.py), every page gets Open Graph and Twitter share tags and the site an SVG icon drawn from its
  accent colour and the first letter of its name (agent/share.py), and the home page gets schema.org JSON-LD for a local
  business from the facts the text states (agent/jsonld.py). Each is rewritten on every run and left alone where the
  page has its own. `allow_scripts` is False for guest and Free sites, whose upload rules forbid every
  <script>, and `allow_svg` when AgenTack's account answer has no svg among the file types; `site_url` (not known before publishing) makes the share image absolute;
- on a site we built, every link to another site (t.me, wa.me, Instagram, a map) opens in a new tab
  (target="_blank" rel="noopener"); tel:, mailto: and the site's own links stay as they are (new_tab_links);
- on a styled site, a list of steps written as products becomes .steps, a card list of contact links (Telegram,
  Phone) written as products becomes the contact section's buttons, and a section shows each contact link once
  (the buttons, not a list of the same links: agent/structure.py); in the shop style the contact section is marked
  to be centred, and a home page with no products gets its order band before the contact section (add_order_band);
- on a styled site, a step in any .steps list loses the number badges and "1." the Builder wrote: the style numbers
  it (structure.clean_steps); in the shop style the tiles are written in the classes shop.css draws
  (structure.normalise_tiles), and on a new site a tile naming a kind of goods the person never named goes, a section
  left with none becoming one "What we carry" block with a store photo and a button to ask (carry_block);
- on a site we built, the first screen's picture loads first and those further down only when near (image_hints);
- on a site we built, each picture is shown at most once per page, the hero included (one_picture_each), and a shop's
  About page with no picture gets a stock photo no page uses (about_photo).
Anything not fixed here is still caught by quality.check_quality and goes back to the Builder.
"""

import base64
import re
import unicodedata
from datetime import date
from html import escape
from urllib.parse import quote_plus, urlparse

from agent import action_bar, claims_fix, dead_css, dead_ends, finish, i18n, jsonld, look, quality, rtl_fix, share, structure, wording
from agent.checks import FONT_HOSTS, extension, resolve
from agent.design import styles
from agent.design.fonts import covers, script_for
from agent.design.icons import svg as icon_svg
from agent.images import too_dark
from agent.quality import _LOGO_WORD, BASE_CSS, find_brand, home_href
from agent.questions import gives_contact
from agent.schemas import SiteFile
from agent.stock import goods

__all__ = ["BASE_CSS", "ROBOTS", "add_order_band", "autofix", "font_link", "link_base_css", "link_brand", "link_phones",
           "ltr_numbers", "menu_toggle", "new_tab_links"]
ROBOTS = "robots.txt"
STYLES = "styles.css"
ROBOTS_TEXT = "User-agent: *\nAllow: /\n"  # no Sitemap line: that needs the site's own address, which a file here can't know
_GENERIC = {
    "serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-sans-serif", "ui-serif",
    "ui-monospace", "-apple-system", "blinkmacsystemfont", "segoe ui", "roboto", "helvetica", "helvetica neue",
    "arial", "georgia", "times new roman", "times", "inherit", "initial", "var", "apple color emoji",
}
_YEAR = re.compile(r"((?:©|&copy;|\(c\)|copyright)\s*(?:\d{4}\s*(?:-|–|&ndash;)\s*)?)(\d{4})", re.I)
_IMG = re.compile(r"<img\b[^>]*>", re.I)
_ATTR = re.compile(r"""\b(src|alt|class|id)\s*=\s*(["'])(.*?)\2""", re.I | re.S)
_FONT_VAR = re.compile(r"--font-(?:heading|body)\s*:\s*([^;}{]+)", re.I)
_FONT_FAMILY = re.compile(r"font-family\s*:\s*([^;}{]+)", re.I)
# An element carrying data-icon="NAME", with whatever the model put inside it (no nested span/div/i).
_ICON_EL = re.compile(
    r"""<(span|div|i)\b([^>]*\bdata-icon\s*=\s*["']([a-z0-9-]+)["'][^>]*)>(.*?)</\1>""", re.I | re.S
)
_FONT_LINK_TAG = re.compile(r"<link\b[^>]*https://(?:%s)/[^>]*>" % "|".join(map(re.escape, FONT_HOSTS)), re.I)
_HAS_FONT_LINK = re.compile(r"<link\b[^>]*https://(?:%s)/" % "|".join(map(re.escape, FONT_HOSTS)), re.I)


# Notes the pipeline reads: the finished pages needed a contact nobody gave, so the owner is asked for it.
NOTES_OUT = "took out notes to visitors about what is missing"
REQUESTS_OUT = "took out requests visitors have no way to answer"


def reachable(said: str) -> bool:
    """The person's words hold a contact, or a link of their own (a booking page, a profile)."""
    return gives_contact(said) or bool(re.search(r"https?://|\bwww\.|\binstagram\b|\bfacebook\b|\btelegram\b|\bwhatsapp\b", said, re.I))


def _shape(f: SiteFile, first_screen: str, version: int = 2) -> str:
    """A page of a site with look 2 or 3. `first_screen`: only on a new site; a change keeps the shapes the page has."""
    html = look.fit_headlines(f.content)
    if first_screen:
        html = look.vary_splits(look.no_echoes(html))
        html = look.open_page(html, first_screen) if f.path == "index.html" else html
    if version >= 3:
        html = look.unbroken(look.one_number(look.one_sentence_large(html)))
        html = look.header_button(html, add=bool(first_screen) and f.path == "index.html")
    return html


def autofix(
    files: list[SiteFile], *, site_name: str, logos: set[str], uploaded: set[str], today: date | None = None,
    language: str = "en", allow_svg: bool = True, allow_scripts: bool = True, site_url: str | None = None,
    whatsapp_green: bool = False, heavy: set[str] | None = None, given: str = "", off: set[str] | None = None,
    said: str | None = None, not_first: set[str] = frozenset(), no_contact: bool = False, headline: str = "",
    alts: dict[str, str] | None = None, keep_fonts: bool = False, first_screen: str = "",
) -> tuple[list[SiteFile], list[str]]:
    """The fixed files and one line per kind of fix made (for the log). `heavy`: the pictures that are mostly
    text (quality.heavy_images; found here when not given). `given`: the person's own words, for the number a
    Telegram or WhatsApp button needs (contact_number). `off`: the person's pictures that don't fit the business
    (agent/stock.picture_checker): kept in the site, never in the hero (out_of_hero). `said`: on a new site, the
    request and every answer, which a shop's tiles must name their kinds from (carry_block); None (a follow-up)
    leaves the tiles alone. `not_first`: stock photos that never open a page (stock.NOT_FIRST). `no_contact`:
    a new site that needs a contact the person didn't give (dead_ends.close). `headline`: the plan's, for a new
    site's first screen that opens with nothing but the name (wording.set_headline). `alts`: what each stock photo
    really shows (stock.photo_checker), its alt text wherever it stands. `keep_fonts`: a site its owner made; its
    fonts are never swapped and none are added."""
    year = (today or date.today()).year
    notes: list[str] = []
    removed = {
        f.path for f in files
        if _LOGO_WORD.search(f.path.rsplit("/", 1)[-1]) and f.path not in logos and f.path not in uploaded
    }
    if removed:
        notes.append("removed logo files the person did not upload")
    kept = [f for f in files if f.path not in removed]
    if not allow_scripts and said is not None:  # a new guest or Free site; an existing one's own scripts go to the checks
        plain = no_scripts(kept)
        if plain != kept:
            notes.append("left out scripts the account's sites may not have")
            kept = plain
    if any(f.path == BASE_CSS for f in kept):
        told = dead_ends.without_notes(kept, f"{given}\n{said}" if said is not None else None)
        if told != kept:
            notes.append(NOTES_OUT)
            kept = told
    # Nobody planned for a contact and there is none: people can walk in, and still can't "get in touch".
    walk_in = not no_contact and said is not None and not reachable(f"{given}\n{said}")
    if (no_contact or walk_in) and said is not None:
        closed = dead_ends.close(kept, said, walk_in)
        if closed != kept:
            notes.append(REQUESTS_OUT)
            kept = closed
    if headline and said is not None:
        opened = wording.set_headline(kept, headline, site_name, said)
        if opened != kept:
            notes.append("gave the first screen the plan's headline")
            kept = opened
    css_text = "\n".join(f.content for f in kept if f.encoding == "utf8" and extension(f.path) == "css")
    script = script_for(language)
    fonts = _named_fonts(css_text)
    # No web font named, or one without this language's letters: use the script's own pair.
    swap = not keep_fonts and (not fonts or not all(covers(script, f) for f in fonts))
    if swap:
        fonts = list(dict.fromkeys([script.heading, script.body]))
        if any(_named_fonts(css_text)):
            notes.append(f"swapped fonts without {script.name} letters")
    has_base = any(f.path == BASE_CSS for f in kept)
    number = contact_number(given, kept) if has_base else None
    style = styles.of_site(kept)  # "" for a site from before styles: nothing below changes its structure
    out: list[SiteFile] = []
    for f in kept:
        if style and f.encoding == "utf8" and extension(f.path) == "css" and f.path != BASE_CSS:
            css = structure.strip_css(f.content)
            if css != f.content:
                notes.append("removed CSS that redraws the style's lists")
                f = f.model_copy(update={"content": css})
        if f.encoding != "utf8" or extension(f.path) != "html":
            out.append(f)
            continue
        html = f.content
        if style:
            before = html
            html = _JOINED_BREAK.sub(r"\1 \2", html)
            if html != before:
                notes.append("kept the words apart where a wide line break is hidden")
            before = html
            html = even_headline(html) if said is not None else html
            if html != before:
                notes.append("left the headline's lines to the screen's width")
            before = html
            html = drop_empty_boxes(html)
            if html != before:
                notes.append("removed empty picture boxes")
            if said is not None:
                before = html
                html = claims_fix.soften_page(html, f"{given}\n{said}")
                if html != before:
                    notes.append("left out handmade claims the person never made")
            listed = structure.use_style_lists(html, style)
            if listed != html:
                notes.append("used the style's lists")
            if style == "shop":
                unstocked = structure.unstock_products(listed)
                if unstocked != listed:
                    notes.append("took stock photos off product cards")
                listed = unstocked
            carded = structure.contact_cards_to_buttons(listed)
            if carded != listed:
                notes.append("wrote contact cards as the contact section's buttons")
            listed = carded
            stepped = structure.products_to_steps(listed)
            if stepped != listed:
                notes.append("wrote steps as steps, not products")
            listed = stepped
            numbered = structure.clean_steps(listed)
            if numbered != listed:
                notes.append("left one number per step")
            listed = numbered
            if style == "shop":
                tiled = structure.normalise_tiles(listed)
                if tiled != listed:
                    notes.append("wrote the tiles in the style's classes")
                listed = tiled
                if said is not None:
                    carried = carry_block(listed, said, site_name, language)
                    if carried != listed:
                        notes.append("left out tiles of kinds the person never named")
                    listed = carried
            boxed = structure.add_containers(listed)
            if boxed != listed:
                notes.append("added containers")
            html = boxed
        if has_base:
            html = link_base_css(html, f.path)
            if html != f.content:
                notes.append("linked base.css")
            before = html
            html = link_brand(html, f.path)
            if html != before:
                notes.append("linked the site name to the home page")
            before = html
            html = menu_toggle(html, language)
            if html != before:
                notes.append("added the menu button")
            before = html
            html = unmark_anchors(html)
            if html != before:
                notes.append("removed aria-current from in-page links")
            if not whatsapp_green:
                before = html
                html = plain_whatsapp_button(html)
                if html != before:
                    notes.append("used the accent button for WhatsApp")
        before = html
        html = _YEAR.sub(lambda m: m.group(1) + str(year), html)
        if html != before:
            notes.append("set the copyright year")
        before = html
        html = _IMG.sub(lambda m: _logo_img(m.group(0), f.path, logos, site_name), html)
        if html != before:
            notes.append("replaced a logo the person did not upload with the name")
        before = html
        html = _ICON_EL.sub(_fill_icon, html)
        if html != before:
            notes.append("drew the icons from our set")
        link = f'<link rel="stylesheet" href="{font_link(fonts)}">'
        if swap and _HAS_FONT_LINK.search(html):
            html = _FONT_LINK_TAG.sub(link, html, count=1)
        elif not keep_fonts and not _HAS_FONT_LINK.search(html) and "</head>" in html.lower():
            html = re.sub(r"</head>", link + "</head>", html, count=1, flags=re.I)
            notes.append("added the web-font link")
        if script.rtl and not re.search(r"<html\b[^>]*\bdir\s*=", html, re.I):
            html = re.sub(r"<html\b", '<html dir="rtl"', html, count=1, flags=re.I)
            notes.append("set right-to-left")
        if script.rtl:
            before = html
            html = ltr_numbers(html)
            if html != before:
                notes.append("kept phone numbers left-to-right")
        if has_base:
            before = html
            html, gone = fix_messaging_links(html, number, site_name)
            if html != before:
                notes.append("pointed Telegram and WhatsApp buttons at their app" + (" (removed those with no number)" if gone else ""))
        before = html
        html = link_phones(html)
        if html != before:
            notes.append("linked phone numbers with tel:")
        if style:
            before = html
            html = structure.one_contact_each(html)
            if html != before:
                notes.append("showed each contact link once per section")
        if style == "shop":
            html = structure.mark_contact_section(html)
            before = html
            html = add_order_band(html, f.path, language, style)
            if html != before:
                notes.append("added the order band")
        if style:
            before = html
            html = contact_card(html, language)
            if html != before:
                notes.append("showed the contact card after the order band, not its buttons again")
        if has_base:
            before = html
            html = structure.same_footer_pages(html, f.path)
            if html != before:
                notes.append("listed every menu page in the footer")
        if has_base:
            before = html
            html = action_bar.add_bar(html, language)
            if html != before:
                notes.append("added the phone action bar")
            before = html
            html = new_tab_links(html, site_url)
            if html != before:
                notes.append("opened links to other sites in a new tab")
        out.append(f.model_copy(update={"content": html}) if html != f.content else f)
    if swap:
        out = _use_fonts(out, fonts)
    if has_base and script.rtl:
        out, rtl_notes = rtl_fix.fix_files(out)
        notes += rtl_notes
    out, pruned = dead_css.remove_dead_css(out)
    if pruned:
        notes.append("removed CSS rules no page uses")
    seen = seen_without_motion(out) if has_base else out
    if seen != out:
        notes.append("showed what fades in to people who turned animation off")
        out = seen
    if has_base:
        heavy = quality.heavy_images(out) if heavy is None else heavy
        out, moved = out_of_hero(out, heavy, off or set())
        if moved:
            notes.append("took pictures with text in them, or that don't fit the business, out of the hero")
        if style == "portfolio" and said is not None:
            out, opened = type_hero_photo(out, heavy | (off or set()) | not_first)
            if opened:
                notes.append("gave the first screen a photo")
        if said is not None:
            out, lit = light_hero(out, heavy | (off or set()))
            if lit:
                notes.append("gave the first screen a photo bright enough to see")
        if style == "shop":
            out, pictured = about_photo(out, heavy | (off or set()))
            if pictured:
                notes.append("gave the About page a photo")
            out, gridded = carry_grid(out, heavy | (off or set()), language)
            if gridded:
                notes.append("filled the shop's photo grid")
        out, apart = first_photo_once(out, heavy | (off or set()))
        if apart:
            notes.append("kept the first screen's photo off the other services")
        out, once = one_picture_each(out, heavy | (off or set()))
        if once:
            notes.append("showed each picture once per page")
        if style == "shop":
            out, filled = fill_tiles(out, heavy | (off or set()))
            if filled:
                notes.append("gave the shop's tiles their photos, those without one last")
        described = true_alts(out, alts or {})
        if described != out:
            notes.append("described the stock photos as they are")
            out = described
        if style:
            site_css = "\n".join(f.content for f in out if f.encoding == "utf8" and extension(f.path) == "css" and f.path != BASE_CSS)
            freed = [f.model_copy(update={"content": free_captions(f.content, site_css)})
                     if f.encoding == "utf8" and extension(f.path) == "html" else f for f in out]
            if freed != out:
                notes.append("kept captions clear of their photo")
                out = freed
        hinted = [f.model_copy(update={"content": image_hints(f.content)})
                  if f.encoding == "utf8" and extension(f.path) == "html" else f for f in out]
        if hinted != out:
            notes.append("told browsers which pictures to load first")
            out = hinted
        if style and said is not None:  # a new site
            out, finished = finish.finish(out, style, said)
            notes += finished
        if style and styles.look_of(out) >= 2:
            out = shown_at_once(out)
            out, remade = look.ready_photo_sections(out)
            if remade:
                notes.append("gave a hand-made photo section the ready one")
            shaped = [f.model_copy(update={"content": _shape(f, first_screen if said is not None else "", styles.look_of(out))})
                      if f.encoding == "utf8" and extension(f.path) == "html" else f for f in out]
            if shaped != out:
                notes.append("fitted the headlines and gave each photo section its own shape")
                out = shaped
        out, whole = show_whole(out, heavy)
        if whole:
            notes.append("showed pictures with text in them whole")
    if has_base:
        tinted = finish.sure_tint(out)
        if tinted != out:
            notes.append("kept the tint readable")
            out = tinted
        out, share_notes = share.apply(
            out, site_name=site_name, language=language, uploaded=uploaded, allow_svg=allow_svg, site_url=site_url
        )
        notes += share_notes
        if allow_scripts:
            out, ld_notes = jsonld.apply(out, site_name=site_name)
            notes += ld_notes
        else:
            out = jsonld.remove(out)
    if has_base and not any(f.path == ROBOTS for f in out):
        out.append(SiteFile(path=ROBOTS, content=ROBOTS_TEXT, encoding="utf8"))
        notes.append("added robots.txt")
    return out, list(dict.fromkeys(notes))


def autofix_food(
    files: list[SiteFile], *, site_name: str = "", logos: set[str] | None = None, uploaded: set[str] | None = None, language: str = "",
    allow_svg: bool = True, allow_scripts: bool = True, alts: dict[str, str] | None = None, site_url: str | None = None,
) -> tuple[list[SiteFile], list[str]]:
    """`autofix` for a site in the handmade food design (agent/food/), new or changed: its pages have their own header,
    buttons and sections, so nothing of the usual layout is put into them. What doesn't depend on the layout is the same:
    the design's stylesheet is linked, no invented logo, phone numbers and links to other sites work, and the share card,
    icon, data for Google and robots.txt are there."""
    out = []
    for f in files:
        if f.encoding != "utf8" or extension(f.path) != "html":
            out.append(f)
            continue
        html = link_base_css(f.content, f.path)
        html = _IMG.sub(lambda m: _logo_img(m.group(0), f.path, logos, site_name), html)
        html = new_tab_links(link_phones(html), site_url)
        out.append(f.model_copy(update={"content": html}) if html != f.content else f)
    notes = ["put links and logos right"] if out != files else []
    out = true_alts(out, alts or {})
    out, more = share.apply(out, site_name=site_name, language=language, uploaded=uploaded, allow_svg=allow_svg, site_url=site_url)
    notes += more
    if allow_scripts:
        out, more = jsonld.apply(out, site_name=site_name)
        notes += more
    else:
        out = jsonld.remove(out)
    if not any(f.path == ROBOTS for f in out):
        out.append(SiteFile(path=ROBOTS, content=ROBOTS_TEXT, encoding="utf8"))
        notes.append("added robots.txt")
    return out, notes


_A_TAG = re.compile(r"""<a\b(?:[^>"']|"[^"]*"|'[^']*')*>""", re.I)
_TARGET = re.compile(r"""\s+target\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)
_REL = re.compile(r"""(\brel\s*=\s*)(["'])(.*?)\2""", re.I | re.S)
_OTHER_SITE = re.compile(r"^(?:https?:)?//", re.I)


def image_hints(html: str) -> str:
    """The first screen's picture is asked for first, pictures further down only when they come near: a phone on a
    slow line shows the first screen sooner. The first screen is section.hero; on a page without one, the first
    <section>. The header's logo is left as it is, and so is a picture whose tag already says how to load it."""
    main = re.search(r"<main\b", html, re.I)
    if not main:
        return html
    ends = [m.end() for m in re.finditer(r"</section\s*>", html[main.end():], re.I)]
    first_end = main.end() + ends[0] if ends else len(html)
    seen = 0

    def hint(m: re.Match) -> str:
        nonlocal seen
        tag, start = m.group(0), m.start()
        if start < main.start():
            return tag
        first = start < first_end
        seen += first
        if re.search(r"\b(?:loading|fetchpriority)\s*=", tag, re.I) or (first and seen > 1):
            return tag
        extra = ' fetchpriority="high"' if first else ' loading="lazy" decoding="async"'
        return re.sub(r"\s*(/?)>$", lambda e: extra + e.group(1) + ">", tag, count=1)

    return _IMG.sub(hint, html)


def new_tab(tag: str) -> str:
    """An <a> start tag made to open in a new tab: target="_blank", and rel with noopener (its other words kept)."""
    tag = _TARGET.sub("", tag)
    rel = _REL.search(tag)
    if rel:
        words = rel.group(3).split()
        if "noopener" not in [w.lower() for w in words]:
            tag = tag[:rel.start(3)] + " ".join([*words, "noopener"]) + tag[rel.end(3):]
        extra = ' target="_blank"'
    else:
        extra = ' target="_blank" rel="noopener"'
    return re.sub(r"\s*(/?)>$", lambda m: extra + m.group(1) + ">", tag, count=1)


def new_tab_links(html: str, site_url: str | None = None) -> str:
    """Every link to another site (http:, https:, //: Telegram, WhatsApp, Instagram, a map) opens in a new tab, so
    the site stays open behind the chat. tel:, mailto:, links within the site and to its own address are left as
    they are; a link that already says so is not changed."""
    own = (urlparse(site_url).hostname or "").lower() if site_url else ""

    def fix(m: re.Match) -> str:
        tag = m.group(0)
        href = _HREF.search(tag)
        target = href.group(2).strip() if href else ""
        if not _OTHER_SITE.match(target):
            return tag
        host = (urlparse(target if target.lower().startswith("http") else "https:" + target).hostname or "").lower()
        if own and host in (own, "www." + own):
            return tag
        has_target = re.search(r"""\btarget\s*=\s*["']?_blank\b""", tag, re.I)
        rel = _REL.search(tag)
        if has_target and rel and "noopener" in rel.group(3).lower().split():
            return tag
        return new_tab(tag)

    return _A_TAG.sub(fix, html)


# ---- a shop without products: the order band -------------------------------------------------------------

ORDER_BAND = {
    "en": ("Order on {services}", "Order by phone", "Send us a message with what you need.", "Call us and tell us what you need.", " or "),
    "fa": ("سفارش در {services}", "سفارش تلفنی", "پیامی بفرستید و بگویید چه می‌خواهید.", "تماس بگیرید و بگویید چه می‌خواهید.", " یا "),
    "ar": ("اطلب عبر {services}", "اطلب بالهاتف", "أرسل لنا رسالة بما تحتاجه.", "اتصل بنا وأخبرنا بما تحتاجه.", " أو "),
    "ru": ("Заказ в {services}", "Заказ по телефону", "Напишите нам, что вам нужно.", "Позвоните и скажите, что вам нужно.", " или "),
    "uk": ("Замовлення в {services}", "Замовлення телефоном", "Напишіть нам, що вам потрібно.", "Зателефонуйте й скажіть, що вам потрібно.", " або "),
    "hy": ("Պատվիրել՝ {services}", "Պատվիրել հեռախոսով", "Գրեք մեզ, թե ինչ է ձեզ պետք։", "Զանգահարեք և ասեք, թե ինչ է ձեզ պետք։", " կամ "),
    "es": ("Pide por {services}", "Pide por teléfono", "Escríbenos lo que necesitas.", "Llámanos y cuéntanos lo que necesitas.", " o "),
    "fr": ("Commandez sur {services}", "Commandez par téléphone", "Écrivez-nous ce dont vous avez besoin.", "Appelez-nous et dites-nous ce dont vous avez besoin.", " ou "),
    "de": ("Bestellen über {services}", "Telefonisch bestellen", "Schreiben Sie uns, was Sie brauchen.", "Rufen Sie an und sagen Sie uns, was Sie brauchen.", " oder "),
    "pt": ("Peça pelo {services}", "Peça por telefone", "Envie-nos uma mensagem com o que precisa.", "Ligue e diga-nos o que precisa.", " ou "),
    "it": ("Ordina su {services}", "Ordina per telefono", "Scrivici di cosa hai bisogno.", "Chiamaci e dicci di cosa hai bisogno.", " o "),
    "tr": ("{services} üzerinden sipariş verin", "Telefonla sipariş verin", "Bize ne istediğinizi yazın.", "Arayın, ne istediğinizi söyleyin.", " veya "),
}


def _band_buttons(html: str, language: str) -> tuple[str, list[str]]:
    """The order buttons for the band (each order link once, with the words of the page's own button for it when
    there is one) and the services they open ("WhatsApp", "Telegram"; empty for a phone)."""
    page_buttons: dict[str, list[str]] = {}
    for n in structure._page_body(structure.tree(html)):  # not the header's one-word button, the footer or the bar
        if "button" in n.classes and (key := structure.contact_key(n.attrs.get("href"))):
            page_buttons.setdefault(key, []).append(html[n.inner:n.close].strip())
    out, services = [], []
    for a in structure.order_links(html):
        href = a.attrs.get("href", "")
        key = structure.contact_key(href)
        kind = key.split(":", 1)[0]
        name = {"whatsapp": "WhatsApp", "telegram": "Telegram"}.get(kind)
        if name:
            services.append(action_bar.label(name, language))
        icon = "phone" if kind == "tel" else "chat"
        own = page_buttons.get(key, [])
        # The page's own words for it, those naming the service first ("Order on WhatsApp", not "Order").
        named = [w for w in own if name and name.lower() in w.lower()]
        words = (named or own or [None])[0] or (
            f'<span class="icon" data-icon="{icon}">{icon_svg(icon)}</span>'
            + (action_bar.label(name, language) if name else action_bar.label("call", language)))
        out.append(f'<a class="button" href="{href}">{words}</a>')
    return "".join(out), services


def add_order_band(html: str, path: str, language: str, style: str) -> str:
    """A shop's home page with no products (agent/structure.needs_order_band) with exactly one section.order-band
    before its contact section, holding the order buttons: written when missing (a filler section with a stock
    photo is not one), given the buttons when it has none, moved before the contact section, a second one taken out."""
    if not structure.needs_order_band(html, path, style):
        return html
    root = structure.tree(html)
    bands = [n for n in structure.top_sections(root) if "order-band" in n.classes]
    buttons, services = _band_buttons(html, language)
    keys = {structure.contact_key(a.attrs.get("href")) for a in structure.order_links(html)}
    if bands:
        band = bands[0]
        contact = structure.contact_section(html, root)
        armed = any(structure.contact_key(a.attrs.get("href")) in keys for a in band.walk() if a.tag == "a")
        if len(bands) == 1 and armed and (contact is None or band.start < contact.start):
            return html  # already right: where the Builder put it
        text = html[band.start:band.end]
        if not armed:
            box = next((c for c in band.children if "container" in c.classes), band)
            at = box.close - band.start
            text = text[:at] + f'<div class="actions">{buttons}</div>' + text[at:]
        html = structure.splice(html, [(b.start, b.end, "") for b in bands])
    else:
        code = (language or "en").strip().lower().replace("_", "-").split("-")[0]
        head, call_head, line, call_line, word_or = ORDER_BAND.get(code, ORDER_BAND["en"])
        names = list(dict.fromkeys(services))
        title = head.format(services=word_or.join(names)) if names else call_head
        text = (f'<section class="order-band"><div class="container"><h2>{title}</h2>'
                f'<p>{line if names else call_line}</p><div class="actions">{buttons}</div></div></section>')
    contact = structure.contact_section(html)
    if contact is not None:
        at = contact.start
    else:
        m = re.search(r"</main\s*>", html, re.I) or re.search(r"<footer\b", html, re.I) or re.search(r"</body\s*>", html, re.I)
        if m is None:
            return html
        at = m.start()
    return html[:at] + text + html[at:]

_ICON_SPAN = re.compile(r"""<span\b[^>]*\bclass\s*=\s*["'][^"']*\bicon\b[^"']*["'][^>]*>.*?</span>""", re.I | re.S)
_KEEP_ATTRS = re.compile(r"""\s(?:target|rel)\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)


def _contact_entry(html: str, a: structure.Node, language: str) -> str:
    """A contact-list entry for a contact button: its icon, then the number, the handle or the address written out."""
    href = a.attrs.get("href", "")
    key = structure.contact_key(href) or ""
    kind, _, value = key.partition(":")
    inner = html[a.inner:a.close]
    icon = _ICON_SPAN.search(inner)
    icon = icon.group(0) if icon else (
        f'<span class="icon" data-icon="{"phone" if kind == "tel" else "mail" if kind == "mailto" else "chat"}">'
        f'{icon_svg("phone" if kind == "tel" else "mail" if kind == "mailto" else "chat")}</span>')
    if kind in ("tel", "whatsapp"):
        shown = re.search(r"<bdi\b.*?</bdi>", inner, re.I | re.S)
        number = shown.group(0) if shown else f'<bdi dir="ltr">+{value}</bdi>'
        words = number if kind == "tel" else f"{action_bar.label('WhatsApp', language)}: {number}"
    elif kind in ("telegram", "instagram"):
        words = f'{action_bar.label(kind.capitalize(), language)}: <bdi dir="ltr">@{value}</bdi>'
    else:
        words = f'<bdi dir="ltr">{value}</bdi>'
    attrs = "".join(_KEEP_ATTRS.findall(html[a.start:a.inner]))
    return f'<li>{icon}<a href="{href}"{attrs}>{words}</a></li>'


def contact_card(html: str, language: str = "en") -> str:
    """Right after the order band, the contact section shows the contact card, not the band's buttons again: when a
    contact button there repeats a band link, each of the section's contact buttons becomes an entry of its contact
    list (made when it has none), and a row of buttons left empty goes."""
    root = structure.tree(html)
    again = structure.repeated_band_buttons(html, root)
    if not again:
        return html
    _, contact = structure.band_then_contact(html, root)
    lists = [n for n in contact.walk() if structure._is_contact_list(html, n)]
    # the whole card: every contact button of the section, not only those the band has (no half list, half buttons)
    again = [a for a in structure._section_contacts(contact) if "button" in a.classes
             and not any(structure._inside(a, lst) for lst in lists)]
    entries = "".join(_contact_entry(html, a, language) for a in again)
    card = "" if lists else f'<ul class="contact-list">{entries}</ul>'
    edits = []
    for a in sorted(again, key=lambda a: a.start):
        box = a.parent if a.parent is not None and "actions" in a.parent.classes else None
        if box is not None and all(c in again for c in box.children):  # a row of nothing but these: it goes
            if not edits or edits[-1][:2] != (box.start, box.end):
                edits.append((box.start, box.end, card))
                card = ""
        else:
            edits.append((a.start, a.end, card))
            card = ""
    if lists:
        edits.append((lists[0].close, lists[0].close, entries))
    return structure.splice(html, edits)


_ARIA_CURRENT = re.compile(r"""\s+aria-current(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?""", re.I)
_CLASS = re.compile(r"""(\bclass\s*=\s*)(["'])(.*?)\2""", re.I | re.S)
# Each colour word with the endings it may take, and no more: "vert" is in "advertising", "green" in
# "greengrocer", سبزی is vegetables, зелень and կանաչի are herbs.
_WA_WORD = r"(?<![^\W\d_])(?:whats\s?app|واتس\s?[اآ]?[پب]|ватс\s?ап\w*|вотс\s?ап\w*|վոթսափ|վատսափ)"
_GREEN_WORD = (r"(?<![^\W\d_])(?:(?:green(?:ish)?|brand(?:ed)?\s+colou?rs?|verdes?|vert(?:e|es|s)?|grün(?:e[mnrs]?)?|"
               r"yeşil|سبز(?:\s?رنگ)?|зел[её]н(?:ый|ая|ое|ые|ого|ой|ому|ую|ым|ыми|ых|ом)|կանաչ(?:ը|ագույն\w*)?)(?!\w)|"
               r"رنگ\s+(?:برند|سازمانی)|(?:و|ب|لل)?(?:ال)?(?:[أا]خضر|خضراء)(?!\w)|фирменн\w+\s+цвет)")
_ASKS_GREEN = re.compile(rf"{_WA_WORD}[^.!?\n]{{0,40}}?{_GREEN_WORD}|{_GREEN_WORD}[^.!?\n]{{0,40}}?{_WA_WORD}", re.I)


_HERO_PICTURE = re.compile(r"<picture\b.*?</picture>|<img\b[^>]*>", re.I | re.S)
_EMPTY_MEDIA = re.compile(r"""<(div|figure)\b[^>]*\bclass\s*=\s*["'][^"']*\bhero__media\b[^"']*["'][^>]*>\s*</\1>""", re.I)
_CLASS_ATTR = re.compile(r"""\bclass\s*=\s*(["'])(.*?)\1""", re.I | re.S)


def _relative(path: str, page: str) -> str:
    return "../" * page.count("/") + path


def out_of_hero(files: list[SiteFile], heavy: set[str], off: set[str]) -> tuple[list[SiteFile], bool]:
    """No picture with large text in it (`heavy`) or that doesn't fit the business (`off`) in a page's hero, as
    an <img> or a <picture>. The first one there gives its place to a stock photo when the site has one. One with
    text that fits the business moves, as it was, into a section of its own straight after the hero (show_whole
    keeps it uncropped); one that doesn't fit is only taken out: no section is built around it. The file itself
    always stays in the site; agent/details.py tells the person about one that doesn't fit."""
    unfit = heavy | off
    stock = next((f.path for f in files if f.encoding == "base64" and f.path.startswith("images/stock-")
                  and f.path not in unfit), None)
    if not unfit:
        return files, False
    out, changed = [], False
    for f in files:
        if f.encoding != "utf8" or extension(f.path) != "html":
            out.append(f)
            continue
        html = f.content
        m = quality._HERO_OPEN.search(html)
        end = quality._SECTION_EDGE.search(html, m.end()) if m else None
        if m is None or end is None:
            out.append(f)
            continue
        region = html[m.start(): end.start()]
        moved: list[str] = []
        used_stock = stock is None or any(
            resolve(f.path, ref) == stock for ref in quality.hero_pictures(html))

        def swap(pic: re.Match) -> str:
            nonlocal used_stock
            el = pic.group(0)
            refs = {resolve(f.path, r) for r in quality.hero_pictures(f'<div class="hero">{el}</div>')}
            if not refs & unfit:
                return el
            if refs & (heavy - off):  # no longer a hero's background where it goes
                moved.append(re.sub(r"\s*\bhero__bg\b", "", el).replace(' class=""', ""))
            if used_stock:
                return ""
            used_stock = True
            img = el if el.lower().startswith("<img") else (_IMG.search(el) or pic).group(0)
            cls = _CLASS_ATTR.search(img)
            # alt="": the stock photo is a mood picture, and the old alt described the picture it replaces
            return f'<img{f" class={cls.group(1)}{cls.group(2)}{cls.group(1)}" if cls else ""} src="{_relative(stock, f.path)}" alt="">'

        new_region = _HERO_PICTURE.sub(swap, region)
        if new_region == region:
            out.append(f)
            continue
        new_region = _EMPTY_MEDIA.sub("", new_region)
        if not re.search(r"<img\b|url\(", new_region, re.I):  # a photo or split hero left with no picture: a plain one
            opening = re.sub(r"\s*\bhero--(?:split|photo)\b", "", new_region[:m.end() - m.start()])
            new_region = opening + new_region[m.end() - m.start():]
        changed = True
        after = end.end() if end.group(0).lower() == "</section>" else end.start()
        sections = "".join(f'<section class="section"><div class="container">{el}</div></section>' for el in moved)
        html = html[:m.start()] + new_region + html[end.start():after] + sections + html[after:]
        out.append(f.model_copy(update={"content": html}))
    return out, changed


WHOLE_START, WHOLE_END = "/* agentack:whole */", "/* end agentack:whole */"
_WHOLE_BLOCK = re.compile(r"\n*" + re.escape(WHOLE_START) + r".*?" + re.escape(WHOLE_END) + r"\n?", re.DOTALL)


def show_whole(files: list[SiteFile], heavy: set[str]) -> tuple[list[SiteFile], bool]:
    """A picture that is mostly text shown whole (object-fit: contain) wherever a page puts it, instead of
    cropped by a cover (base.css's .hero__media, a card, a section), which cuts its words. A generated block at
    the end of the site's styles.css, never base.css; !important, so no rule of the page crops it again; written
    again each time, so it follows the pages."""
    css = next((f for f in files if f.path == STYLES and f.encoding == "utf8"), None)
    if css is None:
        return files, False
    pages = [f.content for f in files if f.encoding == "utf8" and extension(f.path) == "html"]
    shown = sorted(p for p in heavy if any(p.rsplit("/", 1)[-1] in html for html in pages))
    if not shown and not _WHOLE_BLOCK.search(css.content):
        return files, False
    content = _WHOLE_BLOCK.sub("\n", css.content).rstrip("\n") + "\n"
    if shown:
        rules = "\n".join(
            f'img[src$="{p}"] {{ object-fit: contain !important; background: var(--surface); }}'
            for p in shown
        )
        content += f"\n{WHOLE_START}\n{rules}\n{WHOLE_END}\n"
    if content == css.content:
        return files, False
    return [f.model_copy(update={"content": content}) if f is css else f for f in files], bool(shown)


def asks_whatsapp_green(text: str) -> bool:
    """True if the person's words ask for WhatsApp's green: WhatsApp and "green" (or "brand colour")
    named within 40 characters of each other, in one sentence. A green bakery theme is not that."""
    return bool(_ASKS_GREEN.search(re.sub("[ً-ْ]", "", text or "").replace("‌", " ")))


def unmark_anchors(html: str) -> str:
    """aria-current off every link to a part of a page (href with "#"): only a link to a page can be current."""
    def fix(m: re.Match) -> str:
        href = _HREF.search(m.group(0))
        return _ARIA_CURRENT.sub("", m.group(0)) if href and "#" in href.group(2) else m.group(0)

    return _A_TAG.sub(fix, html)


def plain_whatsapp_button(html: str) -> str:
    def fix(m: re.Match) -> str:
        names = m.group(3).split()
        if "button--whatsapp-green" not in names:
            return m.group(0)
        names = [n for n in names if n != "button--whatsapp-green"]
        if "button" not in names:
            names.insert(0, "button")
        return f"{m.group(1)}{m.group(2)}{' '.join(names)}{m.group(2)}"

    return _CLASS.sub(fix, html)


def link_brand(html: str, page: str) -> str:
    """The page with its header .brand made a link to the home page: a <div>/<span> brand becomes an
    <a> (its contents, a logo included, kept), an <a> without href gets one. A brand that already
    links somewhere, or sits in or holds a link home, is left alone."""
    brand = find_brand(html, page)
    if brand is None or brand.linked_home or brand.end is None or brand.start_end == brand.end and brand.tag != "a":
        return html
    start_tag = html[brand.start:brand.start_end]
    href = f' href="{home_href(page)}"'
    if brand.tag == "a":
        if brand.href is not None and brand.href.strip():
            return html  # links elsewhere on purpose: quality reports it
        new = re.sub(r"""\s+href\s*=\s*(["']?)\s*\1""", "", start_tag, flags=re.I)
        new = re.sub(r"\s*/?>$", href + ">", new)
        return html[:brand.start] + new + html[brand.start_end:]
    new = re.sub(r"^<" + brand.tag, "<a", start_tag, flags=re.I)
    new = re.sub(r"\s*/?>$", href + ">", new)
    close = re.match(r"</" + brand.tag + r"\s*>", html[brand.end:], re.I)
    if not close:
        return html
    return (html[:brand.start] + new + html[brand.start_end:brand.end] + "</a>"
            + html[brand.end + close.end():])


# The menu button (base.css draws it). The checkbox stays in the page, visually hidden, so it can be reached by
# keyboard; the three lines turn into an X when it is checked.
MENU_ICON = ('<svg class="nav-toggle__icon" viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" '
             'focusable="false" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round">'
             '<path class="nav-toggle__line" d="M4 6h16"/><path class="nav-toggle__line" d="M4 12h16"/>'
             '<path class="nav-toggle__line" d="M4 18h16"/></svg>')
# A menu button a Builder drew: by its class or id, or a <button> named or acting as one.
_TOGGLE_NAME = re.compile(r"(?:^|[\s_-])(?:menu|nav|navbar|navigation)[-_]?(?:toggle|toggler|btn|button|icon|open|"
                          r"trigger|switch|check|checkbox)(?:$|[\s_-])|hamburger|burger|(?:^|\s)toggle(?:$|\s)", re.I)
_TOGGLE_WORD = re.compile(r"\bmenu\b|منو|القائمة|меню|menú|menü|☰|≡", re.I)


def _is_toggle(html: str, n: structure.Node, nav: structure.Node | None) -> bool:
    a = n.attrs
    named = _TOGGLE_NAME.search(f"{a.get('class', '')} {a.get('id', '')}") or "nav-toggle" in n.classes
    if n.tag == "input":
        return (a.get("type") or "").lower() == "checkbox"
    if n.tag == "label":
        return bool(named or n.find("input") or a.get("for"))
    if n.tag == "button":
        if nav is not None and structure._inside(n, nav) and not named:
            return False
        words = f"{a.get('aria-label', '')} {a.get('title', '')} {structure.text_of(html, n)}"
        return bool(named or "aria-expanded" in a or "aria-controls" in a or _TOGGLE_WORD.search(words)
                    or not structure.text_of(html, n).strip())
    in_nav = nav is not None and structure._inside(n, nav)  # an icon in a menu link is not a menu button
    return bool(named) and not in_nav and n.tag in ("span", "div", "a", "i", "svg")


def menu_toggle(html: str, language: str = "en") -> str:
    """The page with our menu button just before its header's nav.site-nav, and any the Builder drew removed.
    A page without a header nav is left alone."""
    root = structure.tree(html)
    header = next((n for n in root.walk() if "site-header" in n.classes), None) or root.find("header")
    if header is None:
        return html
    nav = next((n for n in header.walk() if n.tag == "nav" and "site-nav" in n.classes), None) or header.find("nav")
    if nav is None:
        return html
    edits: list[tuple[int, int, str]] = []
    for n in header.walk():
        if n is not nav and not structure._inside(nav, n) and _is_toggle(html, n, nav):
            edits.append((n.start, n.end, ""))
    start_tag = html[nav.start:nav.inner]
    new_tag = re.sub(r"""\s+id\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", "", start_tag, flags=re.I)
    new_tag = re.sub(r"^<nav\b", '<nav id="site-nav"', new_tag, flags=re.I)
    if "site-nav" not in nav.classes:
        new_tag = _with_classes(new_tag, ["site-nav"])
    word = i18n.text("menu", i18n.code_of(language) if language else "en")
    button = ('<input type="checkbox" id="nav-toggle" class="nav-toggle" aria-controls="site-nav">'
              f'<label for="nav-toggle" class="nav-toggle__button">{MENU_ICON}'
              f'<span class="visually-hidden">{word}</span></label>')
    edits.append((nav.start, nav.inner, button + new_tag))
    return structure.splice(html, edits)


_STYLESHEET = re.compile(r"""<link\b[^>]*\brel\s*=\s*["']?stylesheet\b[^>]*>""", re.I)
_HREF = re.compile(r"""\bhref\s*=\s*(["'])(.*?)\1""", re.I | re.S)
_STYLE_TAG = re.compile(r"<style\b", re.I)


def link_base_css(html: str, page: str) -> str:
    """The page with exactly one base.css link, placed before its own stylesheets and <style> blocks
    (so styles.css can override it). A page with no <head> is left alone: quality reports it."""
    links = [m for m in _STYLESHEET.finditer(html) if _HREF.search(m.group(0))]
    base = [m for m in links if resolve(page, _HREF.search(m.group(0)).group(2)) == BASE_CSS]
    own = [
        m for m in links
        if m not in base and not _HREF.search(m.group(0)).group(2).lower().startswith(("https:", "http:", "//"))
    ]
    style = _STYLE_TAG.search(html)
    first_own = min([m.start() for m in own] + ([style.start()] if style else []), default=None)
    if len(base) == 1 and (first_own is None or base[0].start() < first_own):
        return html  # already right
    for m in reversed(base):  # take out every misplaced or repeated one, then add one in the right place
        html = html[: m.start()] + html[m.end():]
    links = [m for m in _STYLESHEET.finditer(html) if _HREF.search(m.group(0))]
    own = [m for m in links if not _HREF.search(m.group(0)).group(2).lower().startswith(("https:", "http:", "//"))]
    style = _STYLE_TAG.search(html)
    tag = f'<link rel="stylesheet" href="{"../" * page.count("/")}{BASE_CSS}">'
    first_own = min([m.start() for m in own] + ([style.start()] if style else []), default=None)
    if first_own is not None:
        return html[:first_own] + tag + html[first_own:]
    head_end = re.search(r"</head>", html, re.I)
    if head_end:
        return html[: head_end.start()] + tag + html[head_end.start():]
    return html


_SCRIPT = re.compile(r"\s*<script\b[^>]*>.*?</script\s*>", re.I | re.S)
_REFRESH = re.compile(r"""\s*<meta\b(?=[^>]*\bhttp-equiv\s*=\s*["']?refresh)[^>]*>""", re.I)


def no_scripts(files: list[SiteFile]) -> list[SiteFile]:
    """A new site without its scripts and page refreshes: every site works without them (the Builder's rule 5), so this
    costs nothing, where a refusal costs a fix round."""
    return [f.model_copy(update={"content": _REFRESH.sub("", _SCRIPT.sub("", f.content))})
            if f.encoding == "utf8" and extension(f.path) == "html" else f
            for f in files if extension(f.path) != "js"]


def font_link(families: list[str]) -> str:
    families = families or [script_for("en").heading, script_for("en").body]
    parts = "&".join(f"family={quote_plus(name)}:wght@400;600;700" for name in families[:2])
    return f"https://fonts.googleapis.com/css2?{parts}&display=swap"


def _named_fonts(css: str) -> list[str]:
    """Web-font names the CSS uses: from --font-heading/--font-body first, then font-family rules."""
    names: list[str] = []
    for pattern in (_FONT_VAR, _FONT_FAMILY):
        for m in pattern.finditer(css):
            first = m.group(1).split(",")[0].strip().strip("'\"")
            if first and first.lower() not in _GENERIC and not first.lower().startswith("var("):
                names.append(first)
        if names:
            break
    return list(dict.fromkeys(names))[:2]


def _use_fonts(files: list[SiteFile], fonts: list[str]) -> list[SiteFile]:
    """Point base.css's font tokens at `fonts` (heading, body), after everything else in styles.css."""
    heading, body = fonts[0], fonts[-1]
    rule = (f'\n:root {{ --font-heading: "{heading}", Georgia, serif; --font-body: "{body}", system-ui, sans-serif; }}\n'
            "body { font-family: var(--font-body); } h1, h2, h3, h4, .brand { font-family: var(--font-heading); }\n")
    if not any(f.path == "styles.css" and f.encoding == "utf8" for f in files):
        files = [*files, SiteFile(path="styles.css", content="", encoding="utf8")]
    return [f.model_copy(update={"content": f.content + rule}) if f.path == "styles.css" else f for f in files]


def _fill_icon(m: re.Match) -> str:
    tag, attrs, name = m.group(1), m.group(2), m.group(3).lower()
    drawn = icon_svg(name)
    if drawn is None:
        return m.group(0)  # an unknown name: quality.check_quality reports it
    classes = re.search(r"""\bclass\s*=\s*(["'])(.*?)\1""", attrs, re.I | re.S)
    if classes is None:
        attrs += ' class="icon"'
    elif "icon" not in classes.group(2).split():
        attrs = attrs[: classes.start(2)] + "icon " + attrs[classes.start(2):]
    return f"<{tag}{attrs}>{drawn}</{tag}>"


def _logo_img(tag: str, page: str, logos: set[str], site_name: str) -> str:
    attrs = {m.group(1).lower(): m.group(3) for m in _ATTR.finditer(tag)}
    src = attrs.get("src", "")
    if not _LOGO_WORD.search(" ".join(attrs.values())) or resolve(page, src) in logos:
        return tag
    name = re.sub(r"[<>&\"]", "", site_name).strip()
    return f'<span class="brand-name">{name}</span>' if name else ""


# A phone-like run: optional +, then digits with spaces, dashes, dots or brackets; 7+ digits in all.
_NUMBER = re.compile(r"\+?\d[\d \-().]{5,}\d")
_TAG = re.compile(r"(<[^>]+>)")
_RAW = ("script", "style", "title", "textarea")


def ltr_numbers(html: str) -> str:
    """Wrap phone numbers in page text with <bdi dir="ltr">, for right-to-left pages.
    Only text between tags changes; attributes, scripts, styles and the <title> never do, and a number
    already inside <bdi> or a dir="ltr" element is left alone."""
    parts = _TAG.split(html)
    raw: str | None = None
    previous = ""
    for i, part in enumerate(parts):
        if i % 2:  # a tag
            name = re.match(r"</?\s*([a-zA-Z0-9]+)", part)
            tag = name.group(1).lower() if name else ""
            if raw is None and tag in _RAW and not part.startswith("</"):
                raw = tag
            elif raw == tag and part.startswith("</"):
                raw = None
            previous = part
            continue
        if raw is not None or not part.strip():
            continue
        if re.match(r"<bdi\b", previous, re.I) or re.search(r"""\bdir\s*=\s*["']?ltr""", previous, re.I):
            if not previous.startswith("</"):
                continue
        parts[i] = _NUMBER.sub(_wrap_number, part)
    return "".join(parts)


def _wrap_number(m: re.Match) -> str:
    text = m.group(0)
    if sum(c.isdigit() for c in text) < 7:
        return text
    return f'<bdi dir="ltr">{text}</bdi>'


# ---- a Telegram or WhatsApp button opens that service ----------------------------------------------------

_HREF_NUMBER = re.compile(r"^(?:tel:|https?://(?:wa\.me/|(?:t|telegram)\.me/\+))\s*(\+?[\d\s().\-]+)", re.I)


def _digits_of(href: str) -> str | None:
    """The international number in a link (tel:+…, wa.me/…, t.me/+…) as digits, or None (none, or a national one:
    no use to either app)."""
    m = _HREF_NUMBER.match(href.strip())
    if not m:
        return None
    raw = m.group(1).strip()
    number = tel_href(raw if raw.startswith("+") or href.lower().startswith("tel:") else "+" + raw)
    return number[len("tel:+"):] if number and number.startswith("tel:+") else None


def contact_number(given: str, files: list[SiteFile] = ()) -> str | None:
    """The person's number for Telegram and WhatsApp buttons, as digits: the first international number in their own
    words (`given`: the request and own-words answers), else the first international tel: link on the site (the home
    page first). None when there is neither."""
    for m in _TEL_NUMBER.finditer(given or ""):
        href = tel_href(m.group(0))
        if href and href.startswith("tel:+"):
            return href[len("tel:+"):]
    pages = sorted((f for f in files if f.encoding == "utf8" and extension(f.path) == "html"),
                   key=lambda f: (f.path != "index.html", f.path))
    for f in pages:
        for href in re.findall(r"""\bhref\s*=\s*["'](tel:[^"']+)""", f.content, re.I):
            if digits := _digits_of(href):
                return digits
    return None


def service_href(service: str, digits: str) -> str:
    """https://t.me/+DIGITS for Telegram, https://wa.me/DIGITS for WhatsApp."""
    return f"https://t.me/+{digits}" if service == "telegram" else f"https://wa.me/{digits}"


def fix_messaging_links(html: str, number: str | None = None, site_name: str = "") -> tuple[str, list[str]]:
    """The page with each link that names Telegram or WhatsApp but leads elsewhere (quality.link_service: another
    page, an #anchor, tel:) pointed at that service with the person's `number` (contact_number), else with the
    number the link itself holds. A link with no number at all is removed, with the <li> or <p> holding only it.
    Also the services removed (the details line asks for them). The site's name and links home are never touched
    (quality.brand_or_home): "Telegram Trading" in the header is the logo."""
    edits, removed = [], []
    for n in structure.tree(html).walk():
        if n.tag != "a" or n.end <= n.start or quality.brand_or_home(n, structure.text_of(html, n), site_name):
            continue
        href = n.attrs.get("href") or ""
        words = " ".join([structure.text_of(html, n), n.attrs.get("aria-label") or "", n.attrs.get("title") or ""])
        service = quality.link_service(words, href)
        if service is None:
            continue
        digits = number or _digits_of(href)
        if digits:
            new = service_href(service, digits)
            start_tag = html[n.start:n.inner]
            fixed = new_tab(_HREF.sub(lambda m: f'href={m.group(1)}{new}{m.group(1)}', start_tag, count=1))
            edits.append((n.start, n.inner, fixed))
            continue
        box = n.parent
        alone = box is not None and box.tag in ("li", "p") and structure.text_of(html, box) == structure.text_of(html, n)
        edits.append((box.start, box.end, "") if alone else (n.start, n.end, ""))
        removed.append(service)
    return structure.splice(html, edits), removed


# ---- phone numbers become tel: links -------------------------------------------------------------------

_LINK_ARROUND = ("a", "button")
_TEL_NUMBER = re.compile(r"(?<![\w+])\+?\d[\d \-().]{5,}\d(?!\w)")


def tel_href(text: str) -> str | None:
    """"tel:..." for a phone number as written, or None if it isn't one once normalised: Persian and Arabic-Indic
    digits become 0-9, everything but digits is dropped. Valid: "+" or "00" and then 8 to 15 digits (an
    international number, written tel:+DIGITS), or a leading 0 and 9 to 12 digits in all (a national number
    with no country code, written tel:DIGITS: we can't know the country). Anything else is not a phone number
    (a price, a date, an id)."""
    plus = text.strip().startswith("+")
    digits = "".join(str(unicodedata.decimal(c)) for c in text if c.isdecimal())
    if plus or digits.startswith("00"):
        digits = digits[2:] if not plus and digits.startswith("00") else digits
        return f"tel:+{digits}" if 8 <= len(digits) <= 15 and not digits.startswith("0") else None
    return f"tel:{digits}" if digits.startswith("0") and 9 <= len(digits) <= 12 else None


def link_phones(html: str) -> str:
    """The page with each phone number in its text made a tel: link. The visible text is kept, and so is a
    <bdi dir="ltr"> around it (the link goes around the <bdi>). Left alone: a number inside a link or button
    (a wa.me link, a tel: link), in a script, style, title or textarea, in an attribute, or one that
    isn't valid (see tel_href)."""
    parts = _TAG.split(html)
    raw: str | None = None
    skip = 0  # depth of open links and buttons
    for i, part in enumerate(parts):
        if i % 2:  # a tag
            name = re.match(r"</?\s*([a-zA-Z0-9]+)", part)
            tag = name.group(1).lower() if name else ""
            closing = part.startswith("</")
            if raw is None and tag in _RAW and not closing:
                raw = tag
            elif raw == tag and closing:
                raw = None
            elif tag in _LINK_ARROUND and raw is None:
                skip = max(0, skip - 1) if closing else skip + 1
            continue
        if raw is not None or skip or not part.strip():
            continue
        # A <bdi> holding just the number: the link goes around the whole <bdi>.
        before = parts[i - 1] if i else ""
        after = parts[i + 1] if i + 1 < len(parts) else ""
        if re.match(r"<bdi\b", before, re.I) and re.match(r"</bdi\s*>", after, re.I):
            m = _TEL_NUMBER.fullmatch(part.strip())
            href = tel_href(part) if m else None
            if href:
                parts[i - 1] = f'<a href="{href}">{before}'
                parts[i + 1] = f"{after}</a>"
            continue
        parts[i] = _TEL_NUMBER.sub(lambda m: _link(m), part)
    return "".join(parts)


def _link(m: re.Match) -> str:
    href = tel_href(m.group(0))
    return f'<a href="{href}">{m.group(0)}</a>' if href else m.group(0)


# ---- no invented kinds of goods: one "What we carry" block -----------------------------------------------------------

# (heading, line, chat button, call button) in the page's language.
CARRY = {
    "en": ("What we carry", "Ask us what's in stock today.", "Message us to ask what's in stock", "Call us to ask what's in stock"),
    "fa": ("چه چیزهایی داریم", "بپرسید امروز چه چیزهایی موجود است.", "پیام بدهید و بپرسید چه موجود است", "تماس بگیرید و بپرسید چه موجود است"),
    "ar": ("ما نقدّمه", "اسألنا عمّا هو متوفر اليوم.", "راسلنا لتسأل عمّا هو متوفر", "اتصل بنا لتسأل عمّا هو متوفر"),
    "ru": ("Что у нас есть", "Спросите, что есть в наличии сегодня.", "Напишите нам, чтобы узнать о наличии", "Позвоните, чтобы узнать о наличии"),
    "uk": ("Що в нас є", "Запитайте, що є в наявності сьогодні.", "Напишіть нам, щоб дізнатися про наявність", "Зателефонуйте, щоб дізнатися про наявність"),
    "hy": ("Ինչ ունենք", "Հարցրեք, թե ինչ կա այսօր։", "Գրեք մեզ՝ հարցնելու, թե ինչ կա", "Զանգահարեք՝ հարցնելու, թե ինչ կա"),
    "es": ("Lo que tenemos", "Pregúntanos qué hay disponible hoy.", "Escríbenos para saber qué hay disponible", "Llámanos para saber qué hay disponible"),
    "fr": ("Ce que nous proposons", "Demandez-nous ce qui est disponible aujourd'hui.", "Écrivez-nous pour savoir ce qui est en stock", "Appelez-nous pour savoir ce qui est en stock"),
    "de": ("Was wir führen", "Fragen Sie uns, was heute vorrätig ist.", "Schreiben Sie uns, was vorrätig ist", "Rufen Sie an und fragen Sie, was vorrätig ist"),
    "pt": ("O que temos", "Pergunte-nos o que há em estoque hoje.", "Envie uma mensagem e pergunte o que há em estoque", "Ligue e pergunte o que há em estoque"),
    "it": ("Cosa offriamo", "Chiedici cosa è disponibile oggi.", "Scrivici per sapere cosa è disponibile", "Chiamaci per sapere cosa è disponibile"),
    "tr": ("Neler var", "Bugün stokta ne olduğunu bize sorun.", "Stokta ne olduğunu sormak için yazın", "Stokta ne olduğunu sormak için arayın"),
}


def _code(language: str) -> str:
    return (language or "en").strip().lower().replace("_", "-").split("-")[0]


def _ask_button(html: str, language: str) -> str:
    """One button to ask what is in stock, on the page's first order link; "" with none."""
    links = structure.order_links(html)
    if not links:
        return ""
    _heading, _line, chat, call = CARRY.get(_code(language), CARRY["en"])
    href = links[0].attrs.get("href", "")
    phone = href.lower().startswith("tel:")
    icon = "phone" if phone else "chat"
    return (f'<div class="actions"><a class="button" href="{href}"><span class="icon" data-icon="{icon}">'
            f'{icon_svg(icon)}</span>{call if phone else chat}</a></div>')


def _photo_tile(tag: str) -> str:
    """A tile of the photo grid holding only the picture `tag` (an <img> start tag), as a mood picture."""
    tag = re.sub(r"""\s*\bclass\s*=\s*(["']).*?\1""", "", tag, count=1, flags=re.I | re.S)
    tag = _set_attr(tag, "alt", "") if re.search(r"\salt\s*=", tag, re.I) else tag[:-1].rstrip("/ ") + ' alt="">'
    return f'<li class="tile">{tag.replace("<img", '<img class="tile__media"', 1)}</li>'


def carry_block(html: str, said: str, site_name: str = "", language: str = "en") -> str:
    """Tiles that name only kinds of goods the person named (structure.unnamed_tiles: from their request and
    answers). An invented one goes; with none of theirs left, the section becomes the general photo grid: its own
    heading and line (ours when it has none), the tiles' photos with no words on them, and one button to ask what is
    in stock. With no photo at all, the heading, the line and the button."""
    made_up = set(structure.unnamed_tiles(html, said, site_name))
    if not made_up:
        return html
    root = structure.tree(html)
    edits = []
    for lst in structure._tile_lists(root):
        tiles = [c for c in lst.children if c.end > c.inner]
        kept = [c for c in tiles if (h := c.find("h2", "h3", "h4")) is None or structure.text_of(html, h) not in made_up]
        if kept:
            edits += [(c.start, c.end, "") for c in tiles if c not in kept]
            continue
        heading, line, _chat, _call = CARRY.get(_code(language), CARRY["en"])
        section = structure._section_of(lst)
        head = section.find("h2") if section is not None else None
        words = next((x for x in section.walk() if x.tag == "p" and not structure._inside(x, lst)
                      and not any("actions" in p.classes for p in structure._ancestors(x))
                      and structure.text_of(html, x)), None) if section is not None else None
        pictures = [n for t in tiles if (n := t.find("img")) is not None]
        text = (f"<h2>{html[head.inner:head.close].strip() if head is not None else heading}</h2>"
                f"<p>{html[words.inner:words.close].strip() if words is not None else line}</p>")
        button = _ask_button(html, language)
        if pictures:
            grid = "".join(_photo_tile(html[n.start:n.inner]) for n in pictures)
            body = f'<div class="section__head">{text}</div><ul class="tiles">{grid}</ul>{button}'
        else:
            body = f'<div class="center">{text}{button}</div>'
        if section is None:
            edits.append((lst.start, lst.end, body))
            continue
        start = html[section.start:section.inner]
        edits.append((section.start, section.end, f'{start}<div class="container">{body}</div></section>'))
    return structure.splice(html, edits)


# ---- a shop's photo grid is full ----------------------------------------------------------------------------------
# A live shop with no products showed "What we carry" as three lines of filler beside nothing. On a shop's home page
# with no products, the section on what it carries is a grid of 4 to 6 photos: a grid of photos with no words is
# topped up with the stock photos no page shows, and a section of words alone becomes one, its heading, line and
# button kept (its other words were filler: the person named no kinds).

GRID_MIN, GRID_MAX = 3, 6
_CARRY_HEAD = re.compile(
    r"\bwhat (?:we|you(?:'ll)? can) (?:carry|sell|have|offer|stock|find)\b|\bour (?:products|goods|range|selection|"
    r"collection|shop)\b|\bshop by\b|\bcategor|\bin stock\b|" + "|".join(re.escape(v[0]) for v in CARRY.values()), re.I)
_CARRY_ID = re.compile(r"carry|categor|products|goods|range|what-we", re.I)


def _carry_section(html: str, root) -> object | None:
    main = root.find("main") or root
    for section in structure.top_sections(main):
        if structure._tile_lists(section):
            return section
    for section in structure.top_sections(main):
        if {"hero", "order-band", "section--contact"} & set(section.classes):
            continue
        head = section.find("h2")
        if (head is not None and _CARRY_HEAD.search(structure.text_of(html, head))) or _CARRY_ID.search(section.attrs.get("id", "")):
            return section
    return None


def carry_grid(files: list[SiteFile], unfit: set[str] = frozenset(), language: str = "en") -> tuple[list[SiteFile], bool]:
    """The home page of a shop with no products, with its "What we carry" section a full grid of photos."""
    used = _used(files)
    everywhere = set().union(*used.values()) if used else set()
    spare = [s for s in _stock(files, set(unfit)) if s.path not in everywhere]
    out, changed = [], False
    for f in files:
        if f.encoding != "utf8" or f.path != "index.html" or structure.has_products(f.content):
            out.append(f)
            continue
        html = f.content
        root = structure.tree(html)
        section = _carry_section(html, root)
        if section is None:
            out.append(f)
            continue

        def tag_of(pick: SiteFile) -> str:
            size = _image_size(pick)
            dims = f' width="{size[0]}" height="{size[1]}"' if size else ""
            return f'<img src="{_relative(pick.path, f.path)}" alt=""{dims} loading="lazy">'

        lists = structure._tile_lists(section)
        if lists:
            lst = lists[0]
            tiles = [c for c in lst.children if c.end > c.inner]
            if any(t.find("h2", "h3", "h4") is not None for t in tiles) or len(tiles) >= GRID_MAX or not spare:
                out.append(f)
                continue
            add = spare[:GRID_MAX - len(tiles)]
            spare = spare[len(add):]
            html = html[:lst.close] + "".join(_photo_tile(tag_of(p)) for p in add) + html[lst.close:]
        else:
            own = [n for n in structure.page_pictures(html, root) if structure._inside(n, section)]
            if len(own) + len(spare) < GRID_MIN:
                out.append(f)
                continue
            add = spare[:max(0, GRID_MAX - len(own))]
            spare = spare[len(add):]
            pictures = [html[n.start:n.inner] for n in own][:GRID_MAX] + [tag_of(p) for p in add]
            head = next((x for x in section.walk() if "section__head" in x.classes), None)
            if head is not None:
                top = html[head.start:head.end]
            else:
                h2 = section.find("h2")
                heading, line, _chat, _call = CARRY.get(_code(language), CARRY["en"])
                words = next((x for x in section.walk() if x.tag == "p" and structure.text_of(html, x)
                              and not any(p.tag == "li" or "actions" in p.classes for p in structure._ancestors(x))), None)
                top = (f'<div class="section__head"><h2>{html[h2.inner:h2.close].strip() if h2 is not None else heading}'
                       f'</h2><p>{html[words.inner:words.close].strip() if words is not None else line}</p></div>')
            actions = next((x for x in section.walk() if "actions" in x.classes), None)
            button = html[actions.start:actions.end] if actions is not None else _ask_button(html, language)
            grid = '<ul class="tiles">' + "".join(_photo_tile(p) for p in pictures) + "</ul>"
            start = html[section.start:section.inner]
            html = html[:section.start] + f'{start}<div class="container">{top}{grid}{button}</div></section>' + html[section.end:]
        changed = True
        out.append(f.model_copy(update={"content": html}))
    return out, changed


# ---- tiles that name a kind have its photo -------------------------------------------------------------------------
# A live shop's home page had one photo in four tiles, the blank one the largest, while its gift-box photo was only on
# another page.


def _stems(words: str) -> set[str]:
    """The words' beginnings, and the kinds of goods they name ("pottery" and "Ceramics" are one)."""
    words = words.replace("-", " ").replace("_", " ")
    return {w[:5] for w in re.findall(r"[a-z]{4,}", words.lower())} | {f"goods:{k}" for k in goods(words)}


def fill_tiles(files: list[SiteFile], unfit: set[str] = frozenset()) -> tuple[list[SiteFile], bool]:
    """A named tile shows the stock photo whose file name (its search) shares a word with the tile's name: a photo
    the page doesn't show yet, or one another tile of the grid holds by mistake (a live shop had candles under
    "Ceramics" and pottery under "Candles"), or one the page shows elsewhere (the first screen), which then takes the
    tile's own wrong photo or an unused one. A photo that matches no tile stays where it is; one of another tile's
    goods goes. The tiles left without one go last, so the largest (the first) has a photo."""
    everything, first = {s.path: s for s in _stock(files, set(unfit))}, first_photo(files)
    names = {p: _stems(p.rsplit("/", 1)[-1].removeprefix("stock-")) for p in everything}
    out, changed = [], False
    for f in files:
        if f.encoding != "utf8" or extension(f.path) != "html":
            out.append(f)
            continue
        # On another page the first screen's photo is no service's own (first_photo_once).
        stock = everything if f.path == "index.html" else {p: s for p, s in everything.items() if p != first}
        html = f.content
        root = structure.tree(html)
        shown = [resolve(f.path, structure._src(n)) for n in structure.page_pictures(html, root)]
        edits = []
        for lst in structure._tile_lists(root):
            tiles = [c for c in lst.children if c.end > c.inner]
            if len(tiles) != len(lst.children) or not any(t.find("h2", "h3", "h4") for t in tiles):
                continue
            now, words = [], []
            for t in tiles:
                img, head = t.find("img"), t.find("h2", "h3", "h4")
                now.append(resolve(f.path, structure._src(img)) if img is not None else None)
                words.append(_stems(structure.text_of(html, head)) if head is not None else set())
            free = [p for p in stock if p not in shown or p in now]
            want = [p if p is not None and w & names.get(p, set()) else None for p, w in zip(now, words)]
            for i, w in enumerate(words):
                if want[i] is None and (now[i] is None or now[i] in stock):
                    want[i] = next((p for p in free if p not in want and w & names[p]), None)
            gave = set()  # the tiles' photos now shown elsewhere on the page
            elsewhere = {resolve(f.path, structure._src(n)): n for n in structure.page_pictures(html, root)
                         if not lst.start <= n.start < lst.end and not any(e[0] <= n.start < e[1] for e in edits)}
            for i, w in enumerate(words):
                if want[i] is not None or not (now[i] is None or now[i] in stock):
                    continue
                p = next((p for p in elsewhere if p not in want and w & names.get(p, set())), None)
                spare = now[i] if now[i] is not None and now[i] not in want else next(
                    (q for q in stock if q not in want and q not in gave
                     and (q not in shown or q in now and want[now.index(q)] is not None)), None)  # unused, or just freed
                if p is not None and spare is not None:
                    n, want[i] = elsewhere.pop(p), p
                    edits.append((n.start, n.inner, _show(html[n.start:n.inner], stock[spare], f.path)))
                    gave.add(spare)
            for i, p in enumerate(now):
                others = {x for k, w in enumerate(words) if k != i for x in w if x.startswith("goods:")}
                if want[i] is None and p is not None and p not in want and p not in gave and not names.get(p, set()) & others:
                    want[i] = p
            pictured, plain_ones = [], []
            for t, old, new in zip(tiles, now, want):
                img, head, piece = t.find("img"), t.find("h2", "h3", "h4"), html[t.start:t.end]
                if new != old and new is None:
                    piece = html[t.start:img.start] + html[img.end:t.end]
                elif new != old and img is not None:
                    piece = html[t.start:img.start] + _show(html[img.start:img.inner], stock[new], f.path) + html[img.inner:t.end]
                elif new != old:
                    size = _image_size(stock[new])
                    dims = f' width="{size[0]}" height="{size[1]}"' if size else ""
                    tag = f'<img class="tile__media" src="{_relative(new, f.path)}" alt=""{dims} loading="lazy">'
                    piece = html[t.start:head.start] + tag + html[head.start:t.end]
                (pictured if new is not None else plain_ones).append(piece)
            text = "".join(pictured + plain_ones)
            if pictured and text != "".join(html[t.start:t.end] for t in tiles):
                edits.append((tiles[0].start, tiles[-1].end, text))
        if edits:
            html = structure.splice(html, edits)
            changed = True
        out.append(f.model_copy(update={"content": html}) if html != f.content else f)
    return out, changed


# ---- a studio's first screen has its photo ------------------------------------------------------------------------
# Three live photographer's sites in a row opened with words alone, each paying the Builder to add a photo.


def light_hero(files: list[SiteFile], unfit: set[str] = frozenset()) -> tuple[list[SiteFile], bool]:
    """The home page's first photo is one a visitor can make out: a dark one changes places with a bright stock photo;
    with none, words over it move above it (.hero--wide), so that no shade darkens it further."""
    pictures = {f.path: f for f in files if f.encoding == "base64"}
    out, changed = [], False
    for f in files:
        if f.path == "index.html" and f.encoding == "utf8":
            html = f.content
            root = structure.tree(html)
            hero = next((n for n in root.walk() if "hero" in n.classes), None)
            shown = [n for n in hero.walk() if n.tag == "img"] if hero is not None else []
            path = resolve(f.path, structure._src(shown[0])) if len(shown) == 1 else ""
            if path in pictures and too_dark(base64.b64decode(pictures[path].content)):
                img = shown[0]
                tag = html[img.start:img.inner]
                bright = [s for s in _stock(files, unfit) if s.path != path and not too_dark(base64.b64decode(s.content))] \
                    if path.startswith("images/stock-") else []
                box = next((c for c in hero.children if "container" in c.classes), None)
                if bright:
                    pick = bright[0]
                    edits = [(img.start, img.inner, _show(tag, pick, f.path))]
                    edits += [(n.start, n.inner, _show(html[n.start:n.inner], pictures[path], f.path)) for n in root.walk()
                              if n.tag == "img" and n is not img and resolve(f.path, structure._src(n)) == pick.path]
                    html = structure.splice(html, edits)
                elif "hero--photo" in hero.classes and box is not None and img.parent is hero:
                    start = html[hero.start:hero.inner].replace("hero--photo", "hero--wide")
                    ready = any("hero__content" in c.classes for c in box.children)
                    media = re.sub(r"""\sclass=(["']).*?\1""", "", tag, count=1)
                    html = structure.splice(html, [
                        (hero.start, hero.inner, start), (img.start, img.end, ""), (box.inner, box.inner, "" if ready else '<div class="hero__content">'),
                        (box.close, box.close, f'{"" if ready else "</div>"}<div class="hero__media">{media}</div>')])
                changed = changed or html != f.content
                f = f.model_copy(update={"content": html})
        out.append(f)
    return out, changed


def type_hero_photo(files: list[SiteFile], unfit: set[str] = frozenset()) -> tuple[list[SiteFile], bool]:
    """The home page's .hero--type without a picture gets, below its words, the first stock photo the page doesn't
    show (the first search is the first screen's), as portfolio.md lays it out."""
    stock = [f for f in files if f.encoding == "base64" and f.path.startswith("images/stock-") and f.path not in unfit]
    out, changed = [], False
    for f in files:
        if f.path == "index.html" and f.encoding == "utf8" and stock:
            root = structure.tree(f.content)
            hero = next((n for n in root.walk() if {"hero", "hero--type"} <= set(n.classes)), None)
            box = next((c for c in hero.children if "container" in c.classes), None) if hero is not None else None
            shown = {resolve(f.path, structure._src(n)) for n in structure.page_pictures(f.content, root)}
            pick = next((s for s in stock if s.path not in shown), None)
            if box is not None and pick is not None and "url(" not in f.content[hero.start:hero.end] \
                    and hero.find("img", "picture", "video") is None:
                size = _image_size(pick)
                dims = f' width="{size[0]}" height="{size[1]}"' if size else ""
                media = f'<div class="hero__media"><img src="{_relative(pick.path, f.path)}" alt=""{dims}></div>'
                f = f.model_copy(update={"content": f.content[:box.close] + media + f.content[box.close:]})
                changed = True
        out.append(f)
    return out, changed


# ---- a caption under its photo ------------------------------------------------------------------------------------
# A live build failed for good on one rule: ".item img { height: 100% }" in a box that also holds a caption and hides
# what overflows, so the photo pushed the caption out of the box.

_CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_FULL_HEIGHT = re.compile(r"(?<![-\w])height\s*:\s*100%", re.I)
_FIXED_BOX = re.compile(r"(?<![-\w])(?:height|aspect-ratio)\s*:|display\s*:\s*(?:inline-)?(?:flex|grid)", re.I)
_LIFTED = re.compile(r"position\s*:\s*(?:absolute|fixed)", re.I)


def free_captions(html: str, css: str) -> str:
    """height:auto on a photo that the site's CSS makes as tall as a box it shares with a caption below it."""
    rules = [(sel.strip(), body) for sels, body in _CSS_RULE.findall(re.sub(r"/\*.*?\*/", "", css, flags=re.S))
             for sel in sels.split(",")]

    def bodies(n, parent=None) -> list[str]:
        """The rules whose last part is one of the element's classes, or its tag under one of the parent's classes."""
        found = []
        for sel, body in rules:
            parts = re.split(r"[\s>+~]+", sel)
            last = re.sub(r":[\w-]+(?:\([^)]*\))?", "", parts[-1])
            named = any(last in (f".{c}", f"{n.tag}.{c}") for c in n.classes)
            under = parent is not None and last == n.tag and len(parts) > 1 and any(
                parts[-2].endswith(f".{c}") for c in parent.classes)
            if named or under:
                found.append(body)
        return found

    edits = []
    for img in structure.tree(html).walk():
        box = img.parent
        if img.tag != "img" or box is None or box.tag not in ("a", "figure", "div", "li") or img.attrs.get("style"):
            continue
        rest = [c for c in box.children if c.start > img.start]
        if box.children[0] is not img or not rest or not all(structure.text_of(html, c) for c in rest):
            continue
        own = " ".join(bodies(img, box))
        if (_FULL_HEIGHT.search(own) and not _LIFTED.search(own) and not _FIXED_BOX.search(" ".join(bodies(box)))
                and not any(_LIFTED.search(" ".join([*bodies(c, box), c.attrs.get("style") or ""])) for c in rest)):
            edits.append((img.start, img.inner, _set_attr(html[img.start:img.inner], "style", "height:auto")))
    return structure.splice(html, edits) if edits else html


# ---- no empty picture boxes ----------------------------------------------------------------------------------------
# A live photographer's site had one photo and five grey boxes with a camera icon on each page.

_JOINED_BREAK = re.compile(r"""(\S)(<br\b[^>]*\bbr-wide\b[^>]*>)(?=\S)""", re.I)
_EMPTY_BOX = re.compile(r"(?:^|[-_])placeholder$", re.I)
_LEADS_OUT = re.compile(r"\s*(?:https?:|//|tel:|mailto:)", re.I)
_BOX_TAGS = ("div", "figure", "span", "li", "a", "picture")


_BREAK = re.compile(r"\s*<br\b[^>]*>\s*", re.I)
_LINE = 16  # characters that surely fit on one line of a first screen's headline (h1 is 13 to 18 "0"s wide)


def even_headline(html: str) -> str:
    """The first screen's headline without a line break that makes its lines uneven: one after or before a single word, or
    with a part too long for its line, which breaks again and leaves a word alone ("Bouquets cut / fresh / and plants
    for / your home"). The browser then balances the lines (text-wrap in base.css)."""
    hero = next((n for n in structure.tree(html).walk() if "hero" in n.classes), None)
    head = hero.find("h1") if hero is not None else None
    if head is None or not _BREAK.search(html[head.inner:head.close]):
        return html
    inner = html[head.inner:head.close]
    parts = [re.sub(r"<[^>]+>", "", p).strip() for p in _BREAK.split(inner)]
    if all(len(p) <= _LINE for p in parts) and (len(set(len(p.split()) > 1 for p in parts)) == 1):
        return html
    return html[:head.inner] + _BREAK.sub(" ", inner).strip() + html[head.close:]


_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_HIDDEN = re.compile(r"(?:^|;)\s*(?:opacity\s*:\s*0(?:\.0+)?|visibility\s*:\s*hidden)\s*(?:!important\s*)?(?=;|$)", re.I)
_ANIMATED = re.compile(r"(?:^|;)\s*animation(?:-name)?\s*:\s*(?!none\b)[^;\s]", re.I)


_REVEAL = re.compile(r"\.[\w-]*(?:reveal|fade|stagger|appear|animate|slide-up|rise)[\w-]*", re.I)


def shown_at_once(files: list[SiteFile]) -> list[SiteFile]:
    """Sections that wait for a script to appear stay blank where it is late, blocked or off (a live bakery's opening hours).
    look2.css moves every section by itself, so what a `.reveal` rule hides is simply shown."""
    out = []
    for f in files:
        if f.encoding == "utf8" and extension(f.path) == "css" and f.path != BASE_CSS:
            css = re.sub(r"/\*.*?\*/", "", f.content, flags=re.S)
            css = re.sub(r"@(?:-\w+-)?keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
            hidden = {" ".join(s.split()): None for m in _RULE.finditer(css) if _HIDDEN.search(m[2]) and not _ANIMATED.search(m[2])
                      for s in m[1].split(";")[-1].split(",") if _REVEAL.search(s) and ":" not in s}
            rule = ", ".join(hidden) + " { opacity: 1 !important; visibility: visible !important; transform: none !important; }"
            if hidden and rule not in f.content:
                f = f.model_copy(update={"content": f"{f.content.rstrip()}\n{rule}\n"})
        out.append(f)
    return out


def seen_without_motion(files: list[SiteFile]) -> list[SiteFile]:
    """What starts invisible and fades in is simply there for a person who turned animation off: base.css stops every
    animation for them, so a headline that waits for one would never show."""
    out = []
    for f in files:
        if f.encoding == "utf8" and extension(f.path) == "css" and f.path != BASE_CSS:
            css = re.sub(r"/\*.*?\*/", "", f.content, flags=re.S)
            css = re.sub(r"@(?:-\w+-)?keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", css)
            hidden, animated, seen = {}, set(), set()
            for m in _RULE.finditer(css):
                names = [" ".join(s.split()) for s in m[1].split(";")[-1].split(",")]
                if re.search(r"(?:^|;)\s*opacity\s*:\s*1\s*!important", m[2]):
                    seen.update(names)
                if _HIDDEN.search(m[2]):
                    hidden.update(dict.fromkeys(names))
                if _ANIMATED.search(m[2]):
                    animated.update(names)
            if late := [n for n in hidden if n in animated and n not in seen]:
                f = f.model_copy(update={"content": f.content.rstrip() + "\n@media (prefers-reduced-motion: reduce) { "
                                         + ", ".join(late) + " { opacity: 1 !important; transform: none !important; } }\n"})
        out.append(f)
    return out


def drop_empty_boxes(html: str) -> str:
    """The page without boxes whose class says "placeholder" and that hold no words, picture or drawing beyond an
    icon, nor the boxes around them left with nothing. A gallery's only photo left takes the whole row."""
    root = structure.tree(html)

    def bare(n) -> bool:
        return (n.tag in _BOX_TAGS and n.end > n.inner and not structure.text_of(html, n)
                and not n.attrs.get("id")
                and all(x.tag in (*_BOX_TAGS, "svg") or any(p.tag == "svg" for p in structure._ancestors(x)) for x in n.walk())
                and all("icon" in p.classes for x in n.walk() if x.tag == "svg" for p in [x.parent])
                and not any(_LEADS_OUT.match(x.attrs.get("href") or "") or any(a.startswith("data-") and a != "data-icon" for a in x.attrs)
                            for x in (n, *n.walk()))  # a film, a phone number, a map a script fills
                and "url(" not in html[n.start:n.end])

    edits, gone = [], []
    for n in root.walk():
        if any(_EMPTY_BOX.search(c) for c in n.classes) and bare(n):
            while n.parent is not None and len(n.parent.children) == 1 and bare(n.parent):
                n = n.parent
            edits.append((n.start, n.end, ""))
            gone.append(n)
    for lst in {id(n.parent): n.parent for n in gone if n.parent is not None}.values():
        left = [c for c in lst.children if c not in gone]
        if len(left) == 1 and len(lst.children) > 2 and left[0].find("img") is not None and not left[0].attrs.get("style"):
            only = left[0]  # one photo left of a gallery: the whole row, not its first cell
            edits.append((only.start, only.inner, _set_attr(html[only.start:only.inner], "style", "grid-column:1/-1")))
    return structure.splice(html, edits) if edits else html


# ---- each picture once per page ----------------------------------------------------------------------------------

_SRC_ATTR = re.compile(r"""(\bsrc\s*=\s*)(["'])(.*?)\2""", re.I | re.S)


def _set_attr(tag: str, name: str, value: str) -> str:
    pattern = re.compile(rf"""(\s{name}\s*=\s*)(["']).*?\2""", re.I | re.S)
    if pattern.search(tag):
        return pattern.sub(lambda m: f'{m.group(1)}"{value}"', tag, count=1)
    return re.sub(r"\s*(/?)>$", lambda m: f' {name}="{value}"{m.group(1)}>', tag, count=1)


def _image_size(f: SiteFile) -> tuple[int, int] | None:
    import base64
    import io

    from PIL import Image

    try:
        with Image.open(io.BytesIO(base64.b64decode(f.content))) as img:
            return img.size
    except Exception:  # an unreadable picture: no size, the tag keeps its own
        return None


def _stock(files: list[SiteFile], unfit: set[str]) -> list[SiteFile]:
    return sorted((f for f in files if f.encoding == "base64" and f.path.startswith("images/stock-")
                   and f.path not in unfit), key=lambda f: f.path)


def _used(files: list[SiteFile]) -> dict[str, set[str]]:
    """Each page's pictures, as site paths."""
    return {f.path: {resolve(f.path, structure._src(n)) for n in structure.page_pictures(f.content)}
            for f in files if f.encoding == "utf8" and extension(f.path) == "html"}


def _show(tag: str, f: SiteFile, page: str) -> str:
    """An <img> start tag showing the stock photo `f` instead, as a mood picture (alt=""), sized to it."""
    tag = _set_attr(_set_attr(tag, "src", _relative(f.path, page)), "alt", "")
    if size := _image_size(f):
        if re.search(r"\swidth\s*=", tag, re.I):
            tag = _set_attr(tag, "width", str(size[0]))
        if re.search(r"\sheight\s*=", tag, re.I):
            tag = _set_attr(tag, "height", str(size[1]))
    return tag


def first_photo(files: list[SiteFile]) -> str:
    """The stock photo of the home page's first screen, or ""."""
    home = next((f.content for f in files if f.path == "index.html" and f.encoding == "utf8"), "")
    hero = next((n for n in structure.tree(home).walk() if "hero" in n.classes), None)
    shown = [resolve("index.html", structure._src(n)) or "" for n in hero.walk() if n.tag == "img"] if hero is not None else []
    return next((p for p in shown if p.startswith("images/stock-")), "")


def _drop_picture(html: str, img: structure.Node) -> list[tuple[int, int, str]]:
    """The edits that take a picture out with the box it leaves empty; a .split left with one column is a plain block."""
    box = img
    while box.parent is not None and box.parent.tag in ("div", "figure", "picture", "a") \
            and not structure.text_of(html, box.parent) and len(box.parent.children) == 1:
        box = box.parent
    edits, split = [(box.start, box.end, "")], box.parent
    if split is not None and "split" in split.classes and len([c for c in split.children if c is not box]) == 1:
        names = [c for c in split.classes if c not in ("split", "split--reverse")]
        edits.append((split.start, split.inner, _with_classes(html[split.start:split.inner], names)))
    return edits


def first_photo_once(files: list[SiteFile], unfit: set[str] = frozenset()) -> tuple[list[SiteFile], bool]:
    """The home page's first photo never stands for something else on another page (a live florist's tulips were also
    its "Wedding flowers"): there a stock photo no page uses takes its place, or none. The About page may open with it."""
    first = first_photo(files)
    if not first:
        return files, False
    everywhere = set().union(*_used(files).values())
    spare = [s for s in _stock(files, set(unfit)) if s.path not in everywhere]
    out, changed = [], False
    for f in files:
        if f.encoding == "utf8" and extension(f.path) == "html" and f.path != "index.html" and not _ABOUT.search(f.path):
            html, edits = f.content, []
            for img in structure.page_pictures(html):
                if resolve(f.path, structure._src(img)) == first:
                    edits += [(img.start, img.inner, _show(html[img.start:img.inner], spare.pop(0), f.path))] if spare else _drop_picture(html, img)
            if edits:
                f, changed = f.model_copy(update={"content": structure.splice(html, edits)}), True
        out.append(f)
    return out, changed


def true_alts(files: list[SiteFile], alts: dict[str, str]) -> list[SiteFile]:
    """Each stock photo's alt text is what the photo shows, not what the page would like it to show."""
    out = []
    for f in files:
        if alts and f.encoding == "utf8" and extension(f.path) == "html":
            f = f.model_copy(update={"content": structure.splice(f.content, [
                (n.start, n.inner, _set_attr(f.content[n.start:n.inner], "alt", escape(alts[path])))
                for n in structure.tree(f.content).walk() if n.tag == "img" and (path := resolve(f.path, structure._src(n))) in alts])})
        out.append(f)
    return out


def one_picture_each(files: list[SiteFile], unfit: set[str] = frozenset()) -> tuple[list[SiteFile], bool]:
    """Each picture at most once per page, the hero included: the first use stays, a later one shows a stock photo no
    page uses yet (else one this page doesn't), or goes, with a box left holding nothing; a .split left with one
    column becomes a plain block."""
    stock = _stock(files, set(unfit))
    used, first = _used(files), first_photo(files)
    out, changed = [], False
    for f in files:
        if f.encoding != "utf8" or extension(f.path) != "html" or not structure.repeated_pictures(f.content):
            out.append(f)
            continue
        html = f.content
        seen: set[str] = set()
        edits = []
        for img in structure.page_pictures(html):
            path = resolve(f.path, structure._src(img))
            if path not in seen:
                seen.add(path)
                continue
            everywhere = set().union(*used.values())
            pick = next((s for s in stock if s.path not in everywhere), None) or next(
                (s for s in stock if s.path not in used[f.path] and s.path not in seen and (f.path == "index.html" or s.path != first)), None)
            if pick is not None:
                used[f.path].add(pick.path)
                seen.add(pick.path)
                edits.append((img.start, img.inner, _show(html[img.start:img.inner], pick, f.path)))
                continue
            edits += _drop_picture(html, img)
        html = structure.splice(html, edits)
        changed = True
        out.append(f.model_copy(update={"content": html}))
    return out, changed


def _with_classes(start_tag: str, names: list[str]) -> str:
    if names:
        return _CLASS.sub(lambda m: f'{m.group(1)}{m.group(2)}{" ".join(names)}{m.group(2)}', start_tag, count=1)
    return re.sub(r"""\s*\bclass\s*=\s*(["']).*?\1""", "", start_tag, count=1, flags=re.I | re.S)


# ---- a shop's About page gets a photo -----------------------------------------------------------------------------

_ABOUT = re.compile(r"(?:^|/)about(?:[-_]us)?\.html?$", re.I)


def about_photo(files: list[SiteFile], unfit: set[str] = frozenset()) -> tuple[list[SiteFile], bool]:
    """A shop's About page with no picture gets a stock photo no page uses (agent/pipeline.py searches one more for
    it, within the stock limit) in its first section, under its heading: <img class="section__photo">."""
    used = _used(files)
    everywhere = set().union(*used.values()) if used else set()
    spare = [s for s in _stock(files, set(unfit)) if s.path not in everywhere]
    out, changed = [], False
    for f in files:
        if not spare or f.encoding != "utf8" or not _ABOUT.search(f.path) or used.get(f.path):
            out.append(f)
            continue
        html = f.content
        root = structure.tree(html)
        main = root.find("main") or root
        first = next(iter(structure.top_sections(main)), None)
        if first is None:
            out.append(f)
            continue
        head = next((x for x in first.walk() if "section__head" in x.classes), None) or first.find("h1", "h2")
        box = next((c for c in first.children if "container" in c.classes), first)
        at = head.end if head is not None else box.inner
        pick = spare.pop(0)
        size = _image_size(pick)
        dims = f' width="{size[0]}" height="{size[1]}"' if size else ""
        tag = f'<img class="section__photo" src="{_relative(pick.path, f.path)}" alt=""{dims} loading="lazy">'
        out.append(f.model_copy(update={"content": html[:at] + tag + html[at:]}))
        changed = True
    return out, changed

