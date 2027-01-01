"""Code checks (no LLM): AgenTack's upload rules plus sandbox and link checks.

Guest and Free accounts get the limits AgenTack states for them in GET /v1/account (`limits_from`: number and size of
files, file types), never numbers of our own. What it does not state there is which tags such a site may not hold
(it refuses them when a site is uploaded): `_HTMLScan.trial_tags` follows its scanner tag by tag.
"""

import base64
import binascii
import json
import posixpath
import re
import unicodedata
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from urllib.parse import unquote

from agent import jsscan
from agent.schemas import Issue, SiteFile

MAX_FILES = 100
MAX_FILE_BYTES = 1024 * 1024
MAX_PATH_BYTES = 1024
MAX_SEGMENT_BYTES = 255
# AgenTack's upload rules: fonts, GIF and AVIF on every site; short videos on paid (standard) sites only.
MEDIA_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif", "avif", "ico", "woff2", "woff", "ttf", "otf"}
VIDEO_EXTENSIONS = {"mp4", "webm"}
ALLOWED_EXTENSIONS = {"html", "css", "js", "svg", "txt", "json"} | MEDIA_EXTENSIONS
PAID_EXTENSIONS = ALLOWED_EXTENSIONS | VIDEO_EXTENSIONS
TEXT_EXTENSIONS = {"html", "css", "js", "svg", "txt", "json"}
# Web-font stylesheets a page may load over https (<link rel="stylesheet"> or CSS @import).
FONT_HOSTS = ("fonts.googleapis.com", "fonts.bunny.net")


@dataclass(frozen=True)
class Limits:
    """AgenTack's upload limits for one kind of account, plus the share the person's images may use."""

    kind: str
    max_files: int
    max_file_bytes: int
    max_site_bytes: int  # all files decoded; for full accounts it keeps the upload under 5 MiB of JSON
    max_image_bytes: int
    max_images_bytes: int
    extensions: frozenset[str]
    trial_rules: bool  # a guest or Free site: no scripts, forms, embeds, credential fields or refresh (`_HTMLScan`)

    def describe(self) -> str:
        """The limits in a few lines, for the Builder."""
        lines = [
            f"- At most {self.max_files} files, each under {self.max_file_bytes // 1024} KB, "
            f"and under {self.max_site_bytes // 1_000_000} MB for the whole site.",
            f"- Only these extensions: {', '.join(sorted(self.extensions))}.",
        ]
        if self.trial_rules:
            svg = ("Small .svg files are fine, without scripts or links in them. " if "svg" in self.extensions
                   else "No .svg files. ")
            lines.append(
                "- This is a guest or Free site, and the upload is refused if any page breaks one of these rules: no "
                "JavaScript at all (no <script> of any type, no .js files, no onclick or other on… attributes), no <form>, no "
                "<iframe>, <frame>, <object>, <embed> or <applet>, no password, card-number or one-time-code field, no "
                f"<meta http-equiv=\"refresh\">, UTF-8 only. {svg}Inline <svg> in HTML is fine. "
                "Menus and accordions use HTML and CSS only (<details>, :target, checkbox hacks). Where the plan or the "
                "request wants a form or a script, use a mailto:, tel: or messaging link, or plain HTML, instead."
            )
        return "\n".join(lines)


ACCOUNT_LIMITS = Limits(
    kind="account",
    max_files=MAX_FILES,
    max_file_bytes=MAX_FILE_BYTES,
    max_site_bytes=3_500_000,
    max_image_bytes=MAX_FILE_BYTES,
    max_images_bytes=3_000_000,
    extensions=frozenset(ALLOWED_EXTENSIONS),
    trial_rules=False,
)
PAID_LIMITS = replace(ACCOUNT_LIMITS, kind="paid", extensions=frozenset(PAID_EXTENSIONS))


IMAGE_SHARE = 0.75  # of a guest's or Free account's site size, for pictures; the rest is for the pages


class AccountRulesMissing(ValueError):
    """AgenTack did not say what this guest or Free account may upload."""


def limits_from(account: dict) -> Limits:
    """The upload limits of the account GET /v1/account describes. A guest's or Free account's come from its
    "uploads" (AccountRulesMissing without them: we have no numbers of our own to fall back on); an unknown kind
    is treated as a guest. A paid account (Pro, Scale) has room for as many files, and as much, as its "uploads" say."""
    uploads = account.get("uploads")
    uploads = uploads if isinstance(uploads, dict) else {}
    if account.get("kind") == "standard":
        files, body = uploads.get("max_files"), uploads.get("max_body_bytes")
        return replace(
            PAID_LIMITS,
            max_files=files if type(files) is int and files > 0 else MAX_FILES,
            # The upload is JSON, with pictures a third larger in it than they are.
            max_site_bytes=max(PAID_LIMITS.max_site_bytes, body * 2 // 3) if type(body) is int else PAID_LIMITS.max_site_bytes,
        )
    numbers = [uploads.get(k) for k in ("max_files", "max_file_bytes", "max_site_bytes")]
    types = uploads.get("file_types")
    if not all(type(n) is int and n > 0 for n in numbers) or not isinstance(types, list) or "html" not in types:
        raise AccountRulesMissing("uploads")
    max_files, max_file_bytes, max_site_bytes = numbers
    return Limits(
        kind="free" if account.get("kind") == "kept" else "trial",
        max_files=max_files,
        max_file_bytes=max_file_bytes,
        max_site_bytes=max_site_bytes,
        max_image_bytes=max_file_bytes,
        max_images_bytes=int(max_site_bytes * IMAGE_SHARE),
        extensions=frozenset(str(t).lower().lstrip(".") for t in types),
        trial_rules=True,
    )


def _left(count: object) -> bool:
    used, limit = (count.get("used"), count.get("limit")) if isinstance(count, dict) else (None, None)
    return not (type(used) is int and type(limit) is int and used >= limit)  # limit None: there is none


def site_room(account: dict) -> bool:
    """False when GET /v1/account's "sites" says the account has as many sites as it may have."""
    return _left(account.get("sites"))


def updates_left(account: dict) -> bool:
    """False when its "updates" says so (only guests have a limit)."""
    return _left(account.get("updates"))


def file_bytes(f: SiteFile) -> int:
    if f.encoding == "base64":
        return len(f.content) * 3 // 4 - f.content[-2:].count("=")
    return len(f.content.encode("utf-8"))

_URL_ATTRS = ("href", "src", "srcset", "action", "formaction", "poster", "data", "xlink:href")
_NAVIGATION_TAGS = ("a", "area")  # outbound links are navigation, not resource loads

_FORBIDDEN_JS = [
    (re.compile(r"\bfetch\s*\("), "uses fetch(), which the sandbox blocks"),
    (re.compile(r"\bXMLHttpRequest\b"), "uses XMLHttpRequest, which the sandbox blocks"),
    (re.compile(r"\blocalStorage\b"), "uses localStorage, which the sandbox blocks"),
    (re.compile(r"\bsessionStorage\b"), "uses sessionStorage, which the sandbox blocks"),
    (re.compile(r"\bindexedDB\b"), "uses indexedDB, which the sandbox blocks"),
    (re.compile(r"\bdocument\.cookie\b"), "uses cookies, which the sandbox blocks"),
    (re.compile(r"\bWebSocket\b|\bEventSource\b|\bsendBeacon\b"), "makes network requests"),
    (re.compile(r"^\s*(import|export)\s", re.M), "uses ES module syntax; use classic scripts"),
    (re.compile(r"\bimport\s*\("), "uses dynamic import(); use classic scripts"),
]
_PLACEHOLDER = re.compile(
    r"lorem ipsum|dolor sit amet|\[(?:your|insert|add|company|business)\b[^\]\n]{0,40}\]"
    r"|\b(?:note for (?:the )?(?:store |shop |site )?owner|add your (?:exact |real |own )?"
    r"(?:street |shop )?(?:address|phone|email|hours|opening hours|prices?|details))\b"
    r"|\b(?:number|address|email|phone|link)\b[^.<]{0,30}\bnot (?:yet )?(?:been )?"
    r"(?:configured|set up|added|provided)\b"
    r"|\b(?:will be|to be) (?:shared|added|posted|published|available|announced)(?: here)? soon\b"
    r"|\bcoming soon\b",
    re.I,
)
_CSS_URL = re.compile(r"""url\(\s*(['"]?)(.*?)\1\s*\)""", re.I)
_CSS_IMPORT = re.compile(r"""@import\s+(['"])(.*?)\1""", re.I)


def extension(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def check_site(
    files: list[SiteFile], limits: Limits = ACCOUNT_LIMITS, allowed_urls: frozenset[str] = frozenset()
) -> list[Issue]:
    """Return every problem found. An empty list means the files pass all code checks.

    `allowed_urls` are https addresses the person gave (pictures they may use); they may load.
    """
    issues = upload_problems(files, limits)
    path_set = {f.path for f in files}
    for f in files:
        if f.encoding == "utf8" and extension(f.path) in TEXT_EXTENSIONS and path_problem(f.path, limits.extensions) is None:
            for detail in _content_problems(f, path_set, allowed_urls):
                issue = Issue(category="check", path=f.path, detail=detail)
                if issue not in issues:
                    issues.append(issue)
    return issues


def upload_problems(files: list[SiteFile], limits: Limits = ACCOUNT_LIMITS) -> list[Issue]:
    """What AgenTack would refuse these files for; empty when it takes them."""
    issues: list[Issue] = []

    def add(path: str, detail: str) -> None:
        issue = Issue(category="check", path=path, detail=detail)
        if issue not in issues:
            issues.append(issue)

    if not files:
        add("", "the site has no files")
        return issues
    if len(files) > limits.max_files:
        add("", f"the site has {len(files)} files; the maximum is {limits.max_files}")
    total = sum(file_bytes(f) for f in files)
    if total > limits.max_site_bytes:
        add("", f"the site is {total} bytes in all; the maximum is {limits.max_site_bytes}")

    paths = [f.path for f in files]
    path_set = set(paths)
    if "index.html" not in path_set:
        add("", "index.html is required at the root of the site")
    for p in _collisions(paths):
        add(p, "duplicate file path (names that differ only in capitals are the same)")

    for f in files:
        problem = path_problem(f.path, limits.extensions)
        if problem:
            add(f.path, problem)
            continue
        try:
            data = (
                base64.b64decode(f.content, validate=True)
                if f.encoding == "base64"
                else f.content.encode("utf-8")
            )
        except (binascii.Error, ValueError):
            add(f.path, "content is not valid base64")
            continue
        if len(data) > limits.max_file_bytes:
            add(f.path, f"file is {len(data)} bytes; the maximum is {limits.max_file_bytes}")
        if limits.trial_rules and extension(f.path) == "html":
            for tag in sorted(_scan(data.decode("utf-8", "replace")).trial_tags):
                add(f.path, f"uses {tag}, which guest and Free sites may not contain")
    return issues


def _collisions(paths: list[str]) -> list[str]:
    """Paths AgenTack counts as the same file, or as a file and a folder of one name."""
    seen: set[str] = set()
    out: list[str] = []
    keys = [unicodedata.normalize("NFC", p).casefold() for p in paths]
    folders = {k[:i] for k in keys for i, c in enumerate(k) if c == "/"}
    for path, key in zip(paths, keys):
        if key in seen or key in folders:
            out.append(path)
        seen.add(key)
    return out


def _scan(html: str) -> "_HTMLScan":
    scan = _HTMLScan()
    scan.feed(html)
    scan.close()
    return scan


# Elements a whole page closes: one left open means the file stops part-way.
_MUST_CLOSE = ("html", "body", "header", "nav", "main", "section", "article", "aside", "div", "footer", "ul", "ol")
_CSS_TOKEN = re.compile(r"""/\*.*?\*/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|/\*|["']|[{}]""", re.S)
_CUT_ADVICE = (
    "; write the whole file again, to its end. In visible text write quotation marks as “ ” or « », never a "
    'straight " (a straight quote there can end the file early). Leave out the sentence it stopped in, unless it is the person\'s own'
)


class _Open(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.open = dict.fromkeys(_MUST_CLOSE, 0)

    def handle_starttag(self, tag, attrs):
        if tag in self.open:
            self.open[tag] += 1

    def handle_endtag(self, tag):
        if tag in self.open:
            self.open[tag] -= 1


def _cut_html(text: str) -> str | None:
    end = re.sub(r"(?:\s|<!--(?:(?!-->).)*-->)+\Z", "", text, flags=re.S)
    if not end.lower().endswith("</html>"):
        tail = " ".join(end[-60:].split())
        return f'the page is cut off: it does not end with </html> (it ends "...{tail}")'
    scan = _Open()
    scan.feed(text)
    scan.close()
    left = [f"<{tag}>" for tag, n in scan.open.items() if n > 0]
    return f"the page is incomplete: {', '.join(left)} is never closed" if left else None


def _cut_css(text: str) -> str | None:
    depth = 0
    for m in _CSS_TOKEN.finditer(text):
        token = m.group(0)
        if token in ('/*', '"', "'"):
            return "the stylesheet is cut off: a comment or string never ends"
        depth += {"{": 1, "}": -1}.get(token, 0)
    rest = re.sub(r"/\*.*?\*/", "", text, flags=re.S).rstrip()
    if depth > 0 or (rest and rest[-1] not in "};"):
        return "the stylesheet is cut off in the middle of a rule"
    return None


def incomplete(files: list[SiteFile]) -> list[Issue]:
    """Files that stop part-way: they block publishing. Run on the files as the Builder returned them,
    before any fix in code could close what was left open."""
    out: list[Issue] = []
    for f in files:
        if f.encoding != "utf8":
            continue
        ext = extension(f.path)
        detail = None
        if ext == "html":
            detail = _cut_html(f.content)
            if detail is None:
                scan = _scan(f.content)
                detail = next((f"a script in the page is cut off: {p}" for p in map(jsscan.problem, scan.scripts) if p), None)
        elif ext == "css":
            detail = _cut_css(f.content)
        elif ext == "js" and (problem := jsscan.problem(f.content)):
            detail = f"the script is cut off or does not parse: {problem}"
        if detail:
            out.append(Issue(category="broken", path=f.path, detail=detail + _CUT_ADVICE))
    return out


def path_problem(path: str, extensions=ALLOWED_EXTENSIONS) -> str | None:
    if not path:
        return "empty file path"
    if path.startswith("/") or "\\" in path:
        return "path must be relative and use '/'"
    if len(path.encode("utf-8")) > MAX_PATH_BYTES:
        return f"path is longer than {MAX_PATH_BYTES} bytes"
    for segment in path.split("/"):
        if segment == "":
            return "path has an empty segment"
        if segment in (".", ".."):
            return "path must not contain '.' or '..' segments"
        if segment.startswith("."):
            return "hidden (dot) files are not allowed"
        if len(segment.encode("utf-8")) > MAX_SEGMENT_BYTES:
            return f"a path segment is longer than {MAX_SEGMENT_BYTES} bytes"
    if extension(path) not in extensions:
        return f"extension not allowed; use one of: {', '.join(sorted(extensions))}"
    return None


def _content_problems(
    f: SiteFile, paths: set[str], allowed_urls: frozenset[str] = frozenset()
) -> list[str]:
    ext = extension(f.path)
    problems: list[str] = []
    if _PLACEHOLDER.search(f.content):
        problems.append(
            'contains placeholder text (lorem ipsum, [Your ...] or a note like "Add your address"); '
            "remove it: leave out what the person did not give"
        )

    if ext == "html":
        scan = _scan(f.content)
        if not scan.has_viewport:
            problems.append('missing <meta name="viewport" content="width=device-width, initial-scale=1">')
        if scan.module_script:
            problems.append('uses <script type="module">; use classic <script src> instead')
        if scan.password_input:
            problems.append("contains a password, card-number or one-time-code field; sites must not collect credentials")
        for tag, attr, ref in scan.refs:
            problems += _ref_problems(
                f.path, ref, paths, navigation=tag in _NAVIGATION_TAGS, where=f"<{tag} {attr}>",
                stylesheet=(tag, attr) == ("link", "href"), allowed_urls=allowed_urls,
            )
        for css in scan.styles:
            problems += _css_problems(f.path, css, paths, allowed_urls)
        for script in scan.scripts:
            problems += _js_problems(script)
        for data in scan.ldjson:  # structured data is data, not code: it must only be valid JSON
            try:
                json.loads(data)
            except ValueError:
                problems.append('<script type="application/ld+json"> is not valid JSON; fix it or remove it')
    elif ext == "css":
        problems += _css_problems(f.path, f.content, paths, allowed_urls)
    elif ext == "js":
        problems += _js_problems(f.content)
    return problems


def _js_problems(code: str) -> list[str]:
    problems = [message for pattern, message in _FORBIDDEN_JS if pattern.search(code)]
    if broken := jsscan.problem(code):
        problems.append(f"the script does not run: {broken}; fix or remove that part")
    return problems


def _css_problems(base: str, css: str, paths: set[str], allowed_urls: frozenset[str] = frozenset()) -> list[str]:
    refs = [(m.group(2).strip(), False) for m in _CSS_URL.finditer(css)]
    refs += [(m.group(2).strip(), True) for m in _CSS_IMPORT.finditer(css)]
    problems: list[str] = []
    for ref, is_import in refs:
        if ref:
            problems += _ref_problems(
                base, ref, paths, navigation=False, where="CSS @import" if is_import else "CSS url()",
                stylesheet=True, allowed_urls=allowed_urls,
            )
    return problems


def _is_font_css(low: str) -> bool:
    # The host itself too: Google Fonts' own snippet starts with <link rel="preconnect" href="https://fonts.googleapis.com">.
    return any(
        low == f"https://{host}" or low.startswith(f"https://{host}/")
        for host in (*FONT_HOSTS, "fonts.gstatic.com")
    )


def _ref_problems(
    base: str, ref: str, paths: set[str], *, navigation: bool, where: str,
    stylesheet: bool = False, allowed_urls: frozenset[str] = frozenset(),
) -> list[str]:
    low = ref.lower()
    if low.startswith(("#", "data:", "mailto:", "tel:", "sms:", "javascript:", "about:", "blob:")):
        return []
    if low.startswith(("http://", "https://", "//")):
        if navigation or (stylesheet and _is_font_css(low)) or ref in allowed_urls:
            return []
        return [
            f'{where} loads "{ref}" from the network; only web-font stylesheets from '
            f'{" or ".join(FONT_HOSTS)} and pictures the person linked may load over https'
        ]
    if re.match(r"^[a-z][a-z0-9+.-]*:", low):
        return []
    if low.startswith("/"):
        return [f'{where} uses root-relative "{ref}"; use a relative path without the leading "/"']
    target = resolve(base, ref)
    if target is None or target in paths:
        return []
    return [f'{where} points to "{ref}", but {target} is not a file in the site']


def resolve(base: str, ref: str) -> str | None:
    """Resolve a relative reference from file `base` to a site path. None means "this same file"."""
    ref = unquote(ref.split("#", 1)[0].split("?", 1)[0])
    if not ref:
        return None
    target = posixpath.normpath(posixpath.join(posixpath.dirname(base), ref))
    if ref.endswith("/") or target == ".":
        target = posixpath.normpath(posixpath.join(target, "index.html"))
    return target


_CREDENTIALS = ("password", "cc-number", "one-time-code")  # in an autocomplete attribute


class _HTMLScan(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str, str]] = []
        self.scripts: list[str] = []
        self.ldjson: list[str] = []  # <script type="application/ld+json"> bodies: data, never run, never loaded from anywhere
        self.styles: list[str] = []
        self.has_viewport = False
        self.module_script = False
        self.password_input = False
        self.trial_tags: set[str] = set()  # what AgenTack refuses on a guest or Free site
        self._inside: str | None = None
        self._ld: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "").strip() for k, v in attrs}
        if tag == "meta" and a.get("name", "").lower() == "viewport":
            self.has_viewport = True
        if tag == "script":
            if a.get("type", "").lower() == "module":
                self.module_script = True
            if "src" not in a:
                self._inside = "ldjson" if a.get("type", "").lower() == "application/ld+json" else "script"
                self._ld = []
        if tag == "style":
            self._inside = "style"
        if tag == "input" and (a.get("type", "").lower() == "password"
                               or any(w in a.get("autocomplete", "").lower() for w in _CREDENTIALS)):
            self.password_input = True
            self.trial_tags.add("a password, card-number or one-time-code field")
        if tag in ("script", "form", "iframe", "object", "embed", "frame", "frameset", "applet"):
            self.trial_tags.add(f"<{tag}>")
        if tag == "meta":
            equiv = a.get("http-equiv", "").lower()
            if equiv == "refresh":
                self.trial_tags.add('<meta http-equiv="refresh">')
            charset = a.get("charset", "").lower()
            if equiv == "content-type" and "charset=" in a.get("content", "").lower():
                charset = a["content"].lower().split("charset=", 1)[1].split(";", 1)[0].strip(" '\"")
            if charset and charset not in ("utf-8", "utf8"):
                self.trial_tags.add("a charset other than UTF-8")
        if a.get("style"):
            self.styles.append(a["style"])
        for attr in _URL_ATTRS:
            value = a.get(attr)
            if not value:
                continue
            if attr == "srcset":
                for candidate in value.split(","):
                    if candidate.strip():
                        self.refs.append((tag, attr, candidate.split()[0]))
            else:
                self.refs.append((tag, attr, value))

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            if self._inside == "ldjson":
                self.ldjson.append("".join(self._ld))
            self._inside = None

    def handle_data(self, data: str) -> None:
        if self._inside == "ldjson":
            self._ld.append(data)
        elif self._inside == "script":
            self.scripts.append(data)
        elif self._inside == "style":
            self.styles.append(data)
