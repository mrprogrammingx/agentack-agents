"""Fake Nominatim and Overpass behind httpx.MockTransport, and sample OpenStreetMap data. No network."""

import json
import threading
from urllib.parse import parse_qs

import httpx

from agent.leads.geocode import Geocoder
from agent.leads.overpass import Overpass

NOMINATIM = "https://nominatim.example.com"
OVERPASS_MAIN = "https://overpass.example.com/api/interpreter"
OVERPASS_MIRROR = "https://overpass-mirror.example.net/api/interpreter"
UA = "agentack-leads-test/1.0 (ops@example.com)"

AUSTIN = {
    "osm_type": "relation",
    "osm_id": 113314,
    "lat": "30.2711286",
    "lon": "-97.7436995",
    "boundingbox": ["30.0985133", "30.5166255", "-97.9367663", "-97.5605288"],
    "display_name": "Austin, Travis County, Texas, United States",
    "address": {"city": "Austin", "state": "Texas", "country_code": "us"},
}
ZIP_78704 = {
    "osm_type": "node",
    "osm_id": 1,
    "lat": "30.24",
    "lon": "-97.76",
    "boundingbox": ["30.23", "30.25", "-97.77", "-97.75"],
    "display_name": "78704, Austin, Texas, United States",
}
TEXAS = {
    "osm_type": "relation",
    "osm_id": 114690,
    "lat": "31.26",
    "lon": "-98.54",
    "boundingbox": ["25.83", "36.50", "-106.64", "-93.50"],
    "display_name": "Texas, United States",
}


def element(osm_id: int, kind: str = "node", **tags) -> dict:
    return {"type": kind, "id": osm_id, "tags": {k.replace("__", ":"): v for k, v in tags.items()}}


BARBERS = [
    element(1, name="Sharp Cuts", shop="hairdresser", phone="+1 512 555 0101", addr__housenumber="12",
            addr__street="Congress Ave", addr__city="Austin", addr__postcode="78701", opening_hours="Tu-Sa 09:00-18:00"),
    element(2, "way", name="=HYPERLINK(\"x\")", shop="hairdresser", email="cuts@example.com"),
    element(3, name="Fade Lab", shop="hairdresser", contact__instagram="https://instagram.com/fadelab"),
    element(4, name="Has Site Barbers", shop="hairdresser", website="https://barbers.example.com"),
    element(5, name="", shop="hairdresser"),  # unnamed: skipped
    element(6, name="Not A Barber", shop="bakery"),  # another category: skipped
    element(1, name="Sharp Cuts", shop="hairdresser"),  # duplicate id: skipped
]


class FakeNominatim:
    def __init__(self, answers: dict[str, list[dict]] | None = None, status: int = 200):
        self.answers = answers if answers is not None else {"austin": [AUSTIN], "78704": [ZIP_78704], "texas": [TEXAS]}
        self.status = status
        self.requests: list[httpx.Request] = []
        self._lock = threading.Lock()

    def handler(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            self.requests.append(request)
        if self.status != 200:
            return httpx.Response(self.status)
        q = request.url.params.get("q", "").casefold()
        found = next((v for k, v in self.answers.items() if k in q), [])
        return httpx.Response(200, json=found)

    def geocoder(self, **kwargs) -> Geocoder:
        kwargs.setdefault("sleep", lambda s: None)
        return Geocoder(NOMINATIM, UA, transport=httpx.MockTransport(self.handler), **kwargs)


class FakeOverpass:
    """Answers per endpoint from a script: a list of (status, elements or raw body) per URL, then OK."""

    def __init__(self, elements: list[dict] | None = None, script: dict[str, list] | None = None):
        self.elements = BARBERS if elements is None else elements
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.requests: list[tuple[str, str]] = []  # (url, query)
        self._lock = threading.Lock()

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        query = parse_qs(request.content.decode())["data"][0]
        with self._lock:
            self.requests.append((url, query))
            steps = self.script.get(url)
            step = steps.pop(0) if steps else None
        if step is not None:
            status, body = step
            if isinstance(body, Exception):
                raise body
            if isinstance(body, (bytes, str)):
                return httpx.Response(status, content=body)
            return httpx.Response(status, json=body)
        return httpx.Response(200, json={"version": 0.6, "elements": self.elements})

    def overpass(self, urls=(OVERPASS_MAIN, OVERPASS_MIRROR), **kwargs) -> Overpass:
        kwargs.setdefault("sleep", lambda s: None)
        kwargs.setdefault("jitter", lambda a, b: 0.0)
        return Overpass(list(urls), UA, transport=httpx.MockTransport(self.handler), **kwargs)


def lead_query(place="Austin", categories=("barber",), website_filter="no_site", ignored=()) -> dict:
    return {"place": place, "categories": list(categories), "website_filter": website_filter, "ignored": list(ignored)}


def dumps(data) -> str:
    return json.dumps(data)
