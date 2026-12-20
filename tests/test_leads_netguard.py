"""The URL guard for URLs from requests and data: what it refuses, and that it connects to the checked address."""

import socket

import httpx
import pytest

from agent.leads import netguard
from agent.leads.netguard import FetchFailed, SafeFetcher, UnsafeURL, check_url, is_public, website_check

PUBLIC = "93.184.215.14"
PUBLIC6 = "2606:2800:21f:cb07:6820:80da:af6b:8b2c"


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: pytest.fail("tried a real DNS lookup"))


def resolver(table: dict[str, list[str]]):
    def resolve(host: str, port: int) -> list[str]:
        return table.get(host, [])

    return resolve


class Recorder:
    def __init__(self, responses=None):
        self.requests: list[httpx.Request] = []
        self.responses = list(responses or [])

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responses.pop(0) if self.responses else httpx.Response(200, content=b"ok")


def fetcher(table, recorder=None, **kwargs) -> tuple[SafeFetcher, Recorder]:
    recorder = recorder or Recorder()
    return SafeFetcher("test-agent/1.0", resolver=resolver(table), transport=httpx.MockTransport(recorder), **kwargs), recorder


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1", "127.1.2.3", "10.0.0.1", "172.16.0.1", "172.31.255.255", "192.168.1.1", "169.254.169.254",
        "100.64.0.1", "0.0.0.0", "224.0.0.1", "240.0.0.1", "255.255.255.255", "192.0.2.1", "198.18.0.1",
        "::1", "::", "fe80::1", "fc00::1", "fd12:3456::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:169.254.169.254",
        "2002:7f00:1::", "2002:a9fe:a9fe::", "64:ff9b::7f00:1", "64:ff9b::a9fe:a9fe", "2001:db8::1",
        "2001:0:4136:e378:8000:63bf:3fff:fdd2", "not-an-ip",
    ],
)
def test_non_public_addresses(address):
    assert not is_public(address)


@pytest.mark.parametrize("address", [PUBLIC, "8.8.8.8", PUBLIC6, "::ffff:93.184.215.14", "64:ff9b::808:808"])
def test_public_addresses(address):
    assert is_public(address)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://shop.example.com/", "file:///etc/passwd", "gopher://shop.example.com", "javascript:alert(1)",
        "http://shop.example.com:8080/", "https://shop.example.com:22/", "http://user:pw@shop.example.com/",
        "http://user@shop.example.com/", "http:///nohost", "http://shop.example.com:99999/",
        "http://shop example.com/", "http://shop.example.com/\r\nX: y", "",
    ],
)
def test_refused_urls(url):
    with pytest.raises(UnsafeURL):
        check_url(url)


def test_allowed_url_parts():
    t = check_url("https://Bäckerei.example.com/menu?x=1")
    assert (t.scheme, t.host, t.port, t.path) == ("https", "xn--bckerei-5wa.example.com", 443, "/menu?x=1")
    assert check_url("http://shop.example.com:80").port == 80


@pytest.mark.parametrize(
    "addresses",
    [["127.0.0.1"], ["169.254.169.254"], ["10.1.2.3"], [PUBLIC, "192.168.0.5"], ["::1"], ["::ffff:10.0.0.1"], []],
)
def test_names_resolving_to_any_non_public_address_are_refused(addresses):
    f, rec = fetcher({"shop.example.com": addresses})
    with pytest.raises(UnsafeURL):
        f.fetch("https://shop.example.com/")
    assert rec.requests == []


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://[::1]/", "http://169.254.169.254/latest/meta-data/"])
def test_ip_literals_that_are_not_public_are_refused(url):
    f, rec = fetcher({})
    with pytest.raises(UnsafeURL):
        f.fetch(url)
    assert rec.requests == []


def test_connects_to_the_checked_address_with_the_name_as_host_and_sni():
    f, rec = fetcher({"shop.example.com": [PUBLIC]})
    result = f.fetch("https://shop.example.com/menu?x=1")
    sent = rec.requests[0]
    assert result.status == 200 and result.body == b"ok"
    assert sent.url.host == PUBLIC and sent.url.path == "/menu" and sent.url.query == b"x=1"
    assert sent.headers["host"] == "shop.example.com"
    assert sent.extensions["sni_hostname"] == "shop.example.com"
    assert sent.headers["user-agent"] == "test-agent/1.0"
    assert "cookie" not in sent.headers and "authorization" not in sent.headers


def test_ipv6_addresses_are_bracketed():
    f, rec = fetcher({"shop.example.com": [PUBLIC6]})
    f.fetch("http://shop.example.com/")
    assert rec.requests[0].url.host == PUBLIC6


def test_every_redirect_is_checked_again():
    rec = Recorder([httpx.Response(302, headers={"Location": "http://inside.example.com/admin"})])
    f, _ = fetcher({"shop.example.com": [PUBLIC], "inside.example.com": ["10.0.0.7"]}, rec)
    with pytest.raises(UnsafeURL):
        f.fetch("https://shop.example.com/")
    assert len(rec.requests) == 1


def test_a_redirect_to_a_metadata_literal_is_refused():
    rec = Recorder([httpx.Response(301, headers={"Location": "http://169.254.169.254/latest/api/token"})])
    f, _ = fetcher({"shop.example.com": [PUBLIC]}, rec)
    with pytest.raises(UnsafeURL):
        f.fetch("https://shop.example.com/")


def test_a_redirect_to_another_port_is_refused():
    rec = Recorder([httpx.Response(307, headers={"Location": "https://shop.example.com:8443/"})])
    f, _ = fetcher({"shop.example.com": [PUBLIC]}, rec)
    with pytest.raises(UnsafeURL):
        f.fetch("https://shop.example.com/")


def test_relative_redirects_are_followed_up_to_the_cap():
    rec = Recorder([httpx.Response(302, headers={"Location": f"/step{i}"}) for i in range(4)])
    f, _ = fetcher({"shop.example.com": [PUBLIC]}, rec)
    with pytest.raises(FetchFailed, match="too many redirects"):
        f.fetch("https://shop.example.com/")
    assert [r.url.path for r in rec.requests] == ["/", "/step0", "/step1", "/step2"]

    rec = Recorder([httpx.Response(302, headers={"Location": "/menu"})])
    f, _ = fetcher({"shop.example.com": [PUBLIC]}, rec)
    assert f.fetch("https://shop.example.com/").url == "https://shop.example.com/menu"


def test_body_size_is_capped():
    rec = Recorder([httpx.Response(200, content=b"x" * 2000)])
    f, _ = fetcher({"shop.example.com": [PUBLIC]}, rec, max_bytes=1000)
    with pytest.raises(FetchFailed, match="too large"):
        f.fetch("https://shop.example.com/")


def test_one_deadline_for_everything():
    now = [0.0]

    def slow(request):
        now[0] += 6.0  # each hop takes 6 s
        return httpx.Response(302, headers={"Location": "/next"})

    f = SafeFetcher("ua", resolver=resolver({"shop.example.com": [PUBLIC]}), transport=httpx.MockTransport(slow),
                    timeout=10.0, clock=lambda: now[0])
    with pytest.raises(FetchFailed, match="timed out"):
        f.fetch("https://shop.example.com/")


def test_network_errors_are_fetch_failures():
    def broken(request):
        raise httpx.ConnectError("refused")

    f = SafeFetcher("ua", resolver=resolver({"shop.example.com": [PUBLIC]}), transport=httpx.MockTransport(broken))
    with pytest.raises(FetchFailed):
        f.fetch("https://shop.example.com/")


def test_only_get_and_head():
    f, _ = fetcher({"shop.example.com": [PUBLIC]})
    with pytest.raises(ValueError):
        f.fetch("https://shop.example.com/", "POST")


def test_website_check_answers():
    table = {"shop.example.com": [PUBLIC], "gone.example.com": [PUBLIC], "inside.example.com": ["10.0.0.1"]}

    def handler(request):
        if request.headers["host"] == "gone.example.com":
            return httpx.Response(404)
        return httpx.Response(405 if request.method == "HEAD" else 200)

    f = SafeFetcher("ua", resolver=resolver(table), transport=httpx.MockTransport(handler))
    assert website_check(f, "shop.example.com") == "reachable"  # no scheme in OSM: https is assumed
    assert website_check(f, "https://gone.example.com/") == "broken"
    assert website_check(f, "http://inside.example.com/") == "refused"
    assert website_check(f, "https://nowhere.example.com/") == "refused"  # does not resolve
    assert website_check(f, "https://shop.example.com:8080/") == "refused"


def test_system_resolver_failure_is_no_addresses(monkeypatch):
    def fail(*a, **k):
        raise socket.gaierror("no")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert netguard.system_resolver("nowhere.example.com", 443) == []
