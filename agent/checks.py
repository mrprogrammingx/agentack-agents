"""Code checks (no LLM): a local copy of AgenTack's upload rules plus sandbox and link checks."""

import base64
import binascii
import posixpath
import re
from html.parser import HTMLParser
from urllib.parse import unquote

from agent.schemas import Issue, SiteFile

MAX_FILES = 100
MAX_FILE_BYTES = 1024 * 1024
MAX_PATH_BYTES = 1024
MAX_SEGMENT_BYTES = 255
ALLOWED_EXTENSIONS = {"html", "css", "js", "svg", "png", "jpg", "jpeg", "webp", "ico", "txt", "json"}
TEXT_EXTENSIONS = {"html", "css", "js", "svg", "txt", "json"}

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
    r"lorem ipsum|dolor sit amet|\[(?:your|insert|add|company|business)\b[^\]\n]{0,40}\]", re.I
)
_CSS_URL = re.compile(r"""url\(\s*(['"]?)(.*?)\1\s*\)""", re.I)
_CSS_IMPORT = re.compile(r"""@import\s+(['"])(.*?)\1""", re.I)


def extension(path: str) -> str:
    name = path.rsplit("/", 1)[-1]
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def check_site(files: list[SiteFile]) -> list[Issue]:
    """Return every problem found. An empty list means the files pass all code checks."""
    issues: list[Issue] = []

    def add(path: str, detail: str) -> None:
        issue = Issue(category="check", path=path, detail=detail)
        if issue not in issues:
            issues.append(issue)

    if not files:
        add("", "the site has no files")
        return issues
    if len(files) > MAX_FILES:
        add("", f"the site has {len(files)} files; the maximum is {MAX_FILES}")

    paths = [f.path for f in files]
    path_set = set(paths)
    if "index.html" not in path_set:
        add("", "index.html is required at the root of the site")
    for p in {p for p in paths if paths.count(p) > 1}:
        add(p, "duplicate file path")

    for f in files:
        problem = path_problem(f.path)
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
        if len(data) > MAX_FILE_BYTES:
            add(f.path, f"file is {len(data)} bytes; the maximum is {MAX_FILE_BYTES}")
        if f.encoding == "utf8" and extension(f.path) in TEXT_EXTENSIONS:
            for detail in _content_problems(f, path_set):
                add(f.path, detail)
    return issues


def path_problem(path: str) -> str | None:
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
    if extension(path) not in ALLOWED_EXTENSIONS:
        return f"extension not allowed; use one of: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
    return None


def _content_problems(f: SiteFile, paths: set[str]) -> list[str]:
    ext = extension(f.path)
    problems: list[str] = []
    if _PLACEHOLDER.search(f.content):
        problems.append("contains placeholder text (lorem ipsum or [Your ...]); write real content")

    if ext == "html":
        scan = _HTMLScan()
        scan.feed(f.content)
        scan.close()
        if not scan.has_viewport:
            problems.append('missing <meta name="viewport" content="width=device-width, initial-scale=1">')
        if scan.module_script:
            problems.append('uses <script type="module">; use classic <script src> instead')
        if scan.password_input:
            problems.append("contains a password field; sites must not collect credentials")
        for tag, attr, ref in scan.refs:
            problems += _ref_problems(f.path, ref, paths, navigation=tag in _NAVIGATION_TAGS, where=f"<{tag} {attr}>")
        for css in scan.styles:
            problems += _css_problems(f.path, css, paths)
        for script in scan.scripts:
            problems += _js_problems(script)
    elif ext == "css":
        problems += _css_problems(f.path, f.content, paths)
    elif ext == "js":
        problems += _js_problems(f.content)
    return problems


def _js_problems(code: str) -> list[str]:
    return [message for pattern, message in _FORBIDDEN_JS if pattern.search(code)]


def _css_problems(base: str, css: str, paths: set[str]) -> list[str]:
    refs = [m.group(2).strip() for m in _CSS_URL.finditer(css)]
    refs += [m.group(2).strip() for m in _CSS_IMPORT.finditer(css)]
    problems: list[str] = []
    for ref in refs:
        if ref:
            problems += _ref_problems(base, ref, paths, navigation=False, where="CSS url()")
    return problems


def _ref_problems(base: str, ref: str, paths: set[str], *, navigation: bool, where: str) -> list[str]:
    low = ref.lower()
    if low.startswith(("#", "data:", "mailto:", "tel:", "sms:", "javascript:", "about:", "blob:")):
        return []
    if low.startswith(("http://", "https://", "//")):
        if navigation:
            return []
        return [f'{where} loads "{ref}" from the network; everything must be in the site (inline SVG or CSS)']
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


class _HTMLScan(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str, str]] = []
        self.scripts: list[str] = []
        self.styles: list[str] = []
        self.has_viewport = False
        self.module_script = False
        self.password_input = False
        self._inside: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "").strip() for k, v in attrs}
        if tag == "meta" and a.get("name", "").lower() == "viewport":
            self.has_viewport = True
        if tag == "script":
            if a.get("type", "").lower() == "module":
                self.module_script = True
            if "src" not in a:
                self._inside = "script"
        if tag == "style":
            self._inside = "style"
        if tag == "input" and a.get("type", "").lower() == "password":
            self.password_input = True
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
            self._inside = None

    def handle_data(self, data: str) -> None:
        if self._inside == "script":
            self.scripts.append(data)
        elif self._inside == "style":
            self.styles.append(data)
