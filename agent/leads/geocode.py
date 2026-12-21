"""Finding the place of a lead search with Nominatim (OpenStreetMap's geocoder).

Nominatim's usage policy: at most one request per second, a User-Agent that identifies the app, no bulk
use. One Geocoder is shared by every job of the process, so its limiter covers them all. Answers are
cached in memory only (a small LRU), never on disk.
"""

import logging
import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

import httpx

log = logging.getLogger(__name__)

MIN_INTERVAL = 1.0  # seconds between two requests, across all jobs
CACHE_SIZE = 256
MAX_BYTES = 1024 * 1024
KM_PER_DEGREE = 111.32


class GeocodeError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Place:
    name: str  # Nominatim's display_name
    osm_type: str  # node, way or relation ("" if none)
    osm_id: int
    lat: float
    lon: float
    south: float
    north: float
    west: float
    east: float
    others: int = 0  # how many other places matched (the first is used)
    country: str = ""  # ISO 3166-1 alpha-2, upper case: for reading phone numbers written without one

    def area_id(self) -> int | None:
        """The Overpass area of a relation (a city, a district); None for nodes and ways."""
        return 3_600_000_000 + self.osm_id if self.osm_type == "relation" else None

    def size_km(self) -> float:
        """The longer side of the bounding box."""
        mid = math.cos(math.radians((self.south + self.north) / 2))
        return max((self.north - self.south) * KM_PER_DEGREE, (self.east - self.west) * KM_PER_DEGREE * mid)

    def bbox(self, radius_km: float) -> tuple[float, float, float, float]:
        """(south, west, north, east): the place's box, at least `radius_km` around its centre."""
        dlat = radius_km / KM_PER_DEGREE
        dlon = radius_km / (KM_PER_DEGREE * max(0.01, math.cos(math.radians(self.lat))))
        return (
            min(self.south, self.lat - dlat),
            min(self.west, self.lon - dlon),
            max(self.north, self.lat + dlat),
            max(self.east, self.lon + dlon),
        )


class Geocoder:
    def __init__(
        self,
        base_url: str,
        user_agent: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._base = base_url.rstrip("/")
        self._http = httpx.Client(
            timeout=timeout, transport=transport, trust_env=False, follow_redirects=False,
            headers={"User-Agent": user_agent, "Accept-Language": "en"},
        )
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()  # one request at a time, MIN_INTERVAL apart
        self._last: float | None = None
        self._cache: OrderedDict[str, Place | None] = OrderedDict()

    def find(self, place: str) -> Place | None:
        """The best match for `place`, or None if Nominatim knows none. GeocodeError if it can't answer."""
        key = " ".join(place.casefold().split())
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
            if self._last is not None:
                wait = self._last + MIN_INTERVAL - self._clock()
                if wait > 0:
                    self._sleep(wait)
            try:
                data = self._get(place)
            finally:
                self._last = self._clock()
            found = _first(data)
            self._cache[key] = found
            if len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
            return found

    def _get(self, place: str):
        started = time.monotonic()
        try:
            resp = self._http.get(
                f"{self._base}/search", params={"q": place, "format": "jsonv2", "limit": 3, "addressdetails": 1}
            )
        except httpx.HTTPError as exc:
            log.warning("leads.geocode_error kind=%s", type(exc).__name__)
            raise GeocodeError("geocode_unavailable") from None
        log.info("leads.geocode status=%d elapsed=%.1fs", resp.status_code, time.monotonic() - started)
        if resp.status_code != 200 or len(resp.content) > MAX_BYTES:
            raise GeocodeError("geocode_unavailable")
        try:
            data = resp.json()
        except ValueError:
            raise GeocodeError("geocode_unavailable") from None
        if not isinstance(data, list):
            raise GeocodeError("geocode_unavailable")
        return data


def _country(item: dict) -> str:
    address = item.get("address")
    code = str(address.get("country_code") or "") if isinstance(address, dict) else ""
    return code.upper() if len(code) == 2 and code.isalpha() else ""


def _first(data: list) -> Place | None:
    for i, item in enumerate(data):
        try:
            south, north, west, east = (float(v) for v in item["boundingbox"])
            return Place(
                name=str(item.get("display_name") or "")[:300],
                osm_type=str(item.get("osm_type") or ""),
                osm_id=int(item.get("osm_id") or 0),
                lat=float(item["lat"]),
                lon=float(item["lon"]),
                south=south, north=north, west=west, east=east,
                others=len(data) - i - 1,
                country=_country(item),
            )
        except (KeyError, TypeError, ValueError):
            continue
    return None
