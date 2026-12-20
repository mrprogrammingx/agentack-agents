"""Safe fetching of URLs that come from a request or from third-party data (e.g. a website tag in OSM).

Rules, every one checked again on each redirect:
- http or https only, on port 80 or 443 (or none); no user:password@; a hostname that IDNA can encode.
- The name is resolved here, and EVERY address it resolves to must be public: no loopback, private,
  link-local (169.254.169.254, the cloud metadata service), shared (100.64/10), multicast, reserved or
  unspecified address, also when wrapped in IPv6 (IPv4-mapped, 6to4, NAT64, Teredo).
- The connection goes to the address that was checked, not to a fresh lookup of the name: the request
  URL carries the IP, with the original name as the Host header and the TLS server name (SNI), so the
  certificate is still verified for the name.
- At most MAX_REDIRECTS redirects, followed by hand; a hard cap on body bytes and one deadline for all.
- No proxies from the environment, no cookies, no credentials.

Operator-configured endpoints (Nominatim, Overpass, Bedrock, AgenTack) do not go through this module: they
are checked once at startup (agent/config.py), and some are private on purpose.
"""

import ipaddress
import socket
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

MAX_REDIRECTS = 3
MAX_BYTES = 256 * 1024
TIMEOUT_SECONDS = 10.0
CONNECT_SECONDS = 5.0
REDIRECTS = (301, 302, 303, 307, 308)
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")

Resolver = Callable[[str, int], list[str]]


class UnsafeURL(Exception):
    """The URL may not be fetched; `reason` is short and contains no address."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class FetchFailed(Exception):
    """The URL was allowed, but the fetch did not complete (network, timeout, size)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass
class Fetched:
    status: int
    url: str  # the last URL, after redirects
    headers: dict[str, str]
    body: bytes


def system_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError, OSError):
        return []
    return list(dict.fromkeys(info[4][0] for info in infos))


def is_public(address: str) -> bool:
    """True only for a globally routable unicast address (IPv6 wrappers of IPv4 are unwrapped)."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return is_public(str(ip.ipv4_mapped))
        if ip.sixtofour is not None:
            return is_public(str(ip.sixtofour))
        if ip.teredo is not None:
            return False
        if ip in _NAT64:
            return is_public(str(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)))
        if ip in _NAT64_LOCAL:
            return False
    return bool(
        ip.is_global
        and not (ip.is_multicast or ip.is_reserved or ip.is_private or ip.is_loopback
                 or ip.is_link_local or ip.is_unspecified)
    )


@dataclass
class Target:
    scheme: str
    host: str  # IDNA (ASCII) hostname, or the IP literal
    port: int
    path: str  # path + query, never empty


def check_url(url: str) -> Target:
    """The parts of an allowed URL, or UnsafeURL. Does not resolve the name."""
    if not isinstance(url, str) or len(url) > 2048 or any(c in url for c in "\r\n\t\x00 "):
        raise UnsafeURL("not a plain URL")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise UnsafeURL("not a valid URL") from None
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise UnsafeURL("only http and https")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise UnsafeURL("user names and passwords are not allowed in the URL")
    if port is not None and port not in (80, 443):
        raise UnsafeURL("only ports 80 and 443")
    host = (parts.hostname or "").rstrip(".")
    if not host:
        raise UnsafeURL("no host")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            host = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise UnsafeURL("a host name that can't be encoded") from None
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    return Target(scheme, host, port or (443 if scheme == "https" else 80), path)


def public_addresses(target: Target, resolver: Resolver) -> list[str]:
    """Every address the host resolves to; UnsafeURL unless all of them are public."""
    try:
        ipaddress.ip_address(target.host)
        addresses = [target.host]
    except ValueError:
        addresses = resolver(target.host, target.port)
    if not addresses:
        raise UnsafeURL("the host does not resolve")
    if not all(is_public(a) for a in addresses):
        raise UnsafeURL("the host resolves to a non-public address")
    return addresses


class SafeFetcher:
    def __init__(
        self,
        user_agent: str,
        *,
        resolver: Resolver = system_resolver,
        transport: httpx.BaseTransport | None = None,
        max_bytes: int = MAX_BYTES,
        timeout: float = TIMEOUT_SECONDS,
        max_redirects: int = MAX_REDIRECTS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._user_agent = user_agent
        self._resolver = resolver
        self._transport = transport
        self._max_bytes = max_bytes
        self._timeout = timeout
        self._max_redirects = max_redirects
        self._clock = clock

    def fetch(self, url: str, method: str = "GET") -> Fetched:
        """Fetch `url` under the rules above. Raises UnsafeURL or FetchFailed."""
        if method not in ("GET", "HEAD"):
            raise ValueError("GET or HEAD only")
        deadline = self._clock() + self._timeout
        with httpx.Client(
            transport=self._transport, follow_redirects=False, trust_env=False, verify=True
        ) as client:
            current = url
            for hop in range(self._max_redirects + 1):
                target = check_url(current)
                address = public_addresses(target, self._resolver)[0]
                result = self._one(client, method, target, address, current, deadline)
                location = result.headers.get("location")
                if result.status in REDIRECTS and location:
                    if hop == self._max_redirects:
                        raise FetchFailed("too many redirects")
                    current = urljoin(current, location)  # GET and HEAD stay as they are on any redirect
                    continue
                return result
        raise FetchFailed("too many redirects")  # pragma: no cover

    def _one(self, client: httpx.Client, method: str, target: Target, address: str, url: str, deadline: float) -> Fetched:
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise FetchFailed("timed out")
        ip_host = f"[{address}]" if ":" in address else address
        default_port = 443 if target.scheme == "https" else 80
        netloc = ip_host if target.port == default_port else f"{ip_host}:{target.port}"
        host_header = target.host if target.port == default_port else f"{target.host}:{target.port}"
        path, _, query = target.path.partition("?")
        request_url = urlunsplit((target.scheme, netloc, path, query, ""))
        timeout = httpx.Timeout(min(remaining, self._timeout), connect=min(remaining, CONNECT_SECONDS))
        request = client.build_request(
            method,
            request_url,
            headers={"Host": host_header, "User-Agent": self._user_agent, "Accept": "*/*"},
            extensions={"sni_hostname": target.host, "timeout": timeout.as_dict()},
        )
        try:
            response = client.send(request, stream=True)
        except httpx.TimeoutException:
            raise FetchFailed("timed out") from None
        except httpx.HTTPError:
            raise FetchFailed("could not connect") from None
        try:
            body = bytearray()
            if method == "GET" and response.status_code not in REDIRECTS:
                for chunk in response.iter_bytes():  # decoded bytes: a compressed bomb hits the cap too
                    body.extend(chunk)
                    if len(body) > self._max_bytes:
                        raise FetchFailed("the response is too large")
                    if self._clock() > deadline:
                        raise FetchFailed("timed out")
            headers = {k.lower(): v for k, v in response.headers.items()}
            return Fetched(response.status_code, url, headers, bytes(body))
        except httpx.TimeoutException:
            raise FetchFailed("timed out") from None
        except httpx.HTTPError:
            raise FetchFailed("the connection broke") from None
        finally:
            response.close()


def website_check(fetcher: SafeFetcher, website: str) -> str:
    """reachable | broken | unreachable | refused, for a website value from OpenStreetMap."""
    url = website.strip().split(";")[0].strip()
    if url and "://" not in url:
        url = "https://" + url
    try:
        result = fetcher.fetch(url, "HEAD")
        if result.status in (405, 501):  # some servers refuse HEAD
            result = fetcher.fetch(url, "GET")
    except UnsafeURL:
        return "refused"
    except FetchFailed:
        return "unreachable"
    return "broken" if result.status in (404, 410) or result.status >= 500 else "reachable"
