import httpx
import pytest

from agent.publisher import AgenTackClient, AgenTackError
from agent.schemas import SiteFile
from tests.fakes import BASE_URL, FakeAgenTack, site

FILES = [SiteFile(**f) for f in site()["files"]]


def test_verify_key_ok_and_invalid():
    fake = FakeAgenTack()
    assert fake.client().verify_key()["id"] == "acct_1"

    bad = AgenTackClient(BASE_URL, "wrong", transport=httpx.MockTransport(fake.handler))
    with pytest.raises(AgenTackError) as exc:
        bad.verify_key()
    assert (exc.value.status, exc.value.code) == (401, "unauthorized")


def test_create_and_replace_site():
    fake = FakeAgenTack()
    client = fake.client()

    created = client.create_site(FILES)
    assert created.site_id == "site_1"
    assert created.url == "https://site_1.sites.example.com/"
    assert created.version == 1

    replaced = client.replace_site("site_1", FILES[:1])
    assert (replaced.site_id, replaced.version) == ("site_1", 2)
    assert fake.writes == [("POST", "/v1/sites"), ("PUT", "/v1/sites/site_1")]


def test_body_has_exactly_the_api_fields():
    fake = FakeAgenTack()
    fake.client().create_site(FILES)
    _, _, body = fake.requests[-1]
    assert set(body) == {"files"}
    assert all(set(f) == {"path", "content", "encoding"} for f in body["files"])


def test_error_body_is_parsed():
    fake = FakeAgenTack()
    fake.fail_next(422, "too_many_files", "at most 100 files")
    with pytest.raises(AgenTackError) as exc:
        fake.client().create_site(FILES)
    assert (exc.value.status, exc.value.code, exc.value.message) == (422, "too_many_files", "at most 100 files")


def test_non_json_error_and_network_failure():
    client = AgenTackClient(BASE_URL, "k", transport=httpx.MockTransport(lambda r: httpx.Response(502, text="bad gw")))
    with pytest.raises(AgenTackError) as exc:
        client.verify_key()
    assert exc.value.code == "http_502"

    def boom(request):
        raise httpx.ConnectError("refused")

    client = AgenTackClient(BASE_URL, "k", transport=httpx.MockTransport(boom))
    with pytest.raises(AgenTackError) as exc:
        client.verify_key()
    assert exc.value.code == "agentack_unreachable"
