"""Client for AgenTack's public HTTP API. The only way this service talks to AgenTack."""

import hashlib
import posixpath
import re
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from agent.schemas import SiteFile


class AgenTackError(Exception):
    """`message` is AgenTack's own sentence; `reason` its short word for the broken rule, when it sends one."""

    def __init__(self, status: int, code: str, message: str = "", reason: str = ""):
        super().__init__(f"{status} {code}: {message}" if message else f"{status} {code}")
        self.status = status
        self.code = code
        self.message = message
        self.reason = reason

    @property
    def about_the_account(self) -> str:
        """"site_limit" or "update_limit" when the account is full, which no change to the files can fix, else "".
        A guest's refusal has no `reason`, so its sentence is read too."""
        if self.code == "site_limit_reached" or self.reason == "site_limit" or _FULL.search(self.message):
            return "site_limit"
        return "update_limit" if self.reason == "update_limit" or _NO_UPDATES.search(self.message) else ""


_FULL = re.compile(r"^this key can have at most \d+ sites\b")
_NO_UPDATES = re.compile(r"^this key can update its sites at most \d+ times\b")


@dataclass
class PublishResult:
    site_id: str
    url: str
    version: int | str | None = None
    slug: str = ""


class AgenTackClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ):
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
            transport=transport,
        )

    def verify_key(self) -> dict:
        return self._request("GET", "/v1/account")

    def create_site(self, files: list[SiteFile], name: str | None = None) -> PublishResult:
        body = _body(files)
        if name:
            body["name"] = name
        data = self._request("POST", "/v1/sites", json=body)
        return _result(data, site_id=None)

    def read_site(self, site_id: str) -> tuple[int, list[SiteFile]]:
        """The live version's number and all of its files, exactly as AgenTack keeps them."""
        data = self._request("GET", f"/v1/sites/{quote(site_id, safe='')}/content")
        try:
            version, files = data["version"], [SiteFile(**f) for f in data["files"]]
        except (KeyError, TypeError, ValueError):
            raise AgenTackError(200, "bad_response", "response is missing version or files") from None
        if type(version) is not int or version < 1 or not files:
            raise AgenTackError(200, "bad_response", "response is missing version or files")
        return version, _unstamped(files)

    def site_url(self, site_id: str) -> str:
        return _result(self._request("GET", f"/v1/sites/{quote(site_id, safe='')}"), site_id=site_id).url

    def replace_site(self, site_id: str, files: list[SiteFile], base_version: int | None = None) -> PublishResult:
        """`base_version`: the version the files were made from; 409 site_changed if the site has another by now."""
        # PUT refuses "name"; renaming is PATCH only.
        body = _body(files) if base_version is None else {**_body(files), "base_version": base_version}
        data = self._request("PUT", f"/v1/sites/{quote(site_id, safe='')}", json=body)
        return _result(data, site_id=site_id)

    def rename_site(self, site_id: str, name: str) -> PublishResult:
        data = self._request("PATCH", f"/v1/sites/{quote(site_id, safe='')}", json={"name": name})
        return _result(data, site_id=site_id)

    def _request(self, method: str, path: str, json: dict | None = None) -> dict:
        try:
            resp = self._http.request(method, path, json=json)
        except httpx.TimeoutException:
            raise AgenTackError(0, "agentack_timeout") from None
        except httpx.TransportError:
            raise AgenTackError(0, "agentack_unreachable") from None
        if resp.status_code >= 400:
            code, message, reason = f"http_{resp.status_code}", "", ""
            try:
                err = resp.json()["error"]
                code = str(err.get("code") or code)
                message = str(err.get("message") or "")
                reason = str(err.get("reason") or "")
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
            raise AgenTackError(resp.status_code, code, message, reason)
        try:
            return resp.json()
        except ValueError:
            raise AgenTackError(resp.status_code, "bad_response") from None


# A browser may keep a stylesheet or script for hours but never the page (AgenTack's cache headers): after a change the new
# page met the old CSS. So our pages ask for each by its contents' name. Put on when sent, taken off when read back.
_REF = re.compile(r"""(<(?:link|script)\b[^>]*?\s(?:href|src)=")([^"?#:]+\.(?:css|js))(")""", re.I)
_STAMP = re.compile(r"""(\.(?:css|js))\?v=[0-9a-f]{10}(?=")""", re.I)


def _stamped(files: list[SiteFile]) -> list[SiteFile]:
    if not any(f.path == "base.css" for f in files):  # not one of our sites: its owner's files stay as they are
        return files
    marks = {f.path: hashlib.sha256(f.content.encode()).hexdigest()[:10] for f in files if f.path.endswith((".css", ".js"))}

    def page(f: SiteFile) -> SiteFile:
        def ref(m: re.Match) -> str:
            path = posixpath.normpath(posixpath.join(posixpath.dirname(f.path), m[2].lstrip("/")))
            return f"{m[1]}{m[2]}?v={marks[path]}{m[3]}" if path in marks else m[0]

        return f.model_copy(update={"content": _REF.sub(ref, f.content)})

    return [page(f) if f.encoding == "utf8" and f.path.endswith(".html") else f for f in files]


def _unstamped(files: list[SiteFile]) -> list[SiteFile]:
    return [f.model_copy(update={"content": _STAMP.sub(r"\1", f.content)}) if f.encoding == "utf8" and f.path.endswith(".html") else f
            for f in files]


def _body(files: list[SiteFile]) -> dict:
    # The API schema is strict: send exactly these keys and nothing else.
    return {"files": [{"path": f.path, "content": f.content, "encoding": f.encoding} for f in _stamped(files)]}


def _result(data: dict, site_id: str | None) -> PublishResult:
    data = data.get("site", data) if isinstance(data, dict) else {}
    found_id = data.get("id") or data.get("site_id") or site_id
    url = data.get("url")
    if not found_id or not url:
        raise AgenTackError(200, "bad_response", "response is missing id or url")
    return PublishResult(site_id=str(found_id), url=url, version=data.get("version"), slug=data.get("slug") or "")
