"""Businesses from OpenStreetMap through the Overpass API, and their rows in the CSV.

The query is built from the fixed category list only (no text from the request reaches it). When the
request wants businesses without a website, Overpass filters them out already ("no website, no
contact:website, no url"), so the row cap is spent on leads.

Endpoints come from LEADS_OVERPASS_URLS, the first being the main server. A busy answer (429, 503,
504), a timeout or a runtime error in the answer is retried with exponential backoff and jitter, then
the next mirror is tried. Answers are capped in size; the whole run stops at the job's deadline.
"""

import json
import logging
import random
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx
import phonenumbers

from agent.leads.categories import Category, first_match
from agent.leads.geocode import Place

log = logging.getLogger(__name__)

ATTRIBUTION = "© OpenStreetMap contributors, ODbL 1.0"
QUERY_TIMEOUT = 60  # Overpass's own [timeout:], seconds
READ_TIMEOUT = 90.0
MAX_BYTES = 32 * 1024 * 1024
ATTEMPTS_PER_ENDPOINT = 3
BACKOFF = (2.0, 4.0, 8.0)
BACKOFF_CAP = 30.0
BUSY = (429, 502, 503, 504)
WEBSITE_KEYS = ("website", "contact:website", "url")
SOCIAL_KEYS = ("contact:instagram", "contact:facebook", "contact:tiktok", "instagram", "facebook", "tiktok")
PHONE_KEYS = ("phone", "contact:phone", "contact:mobile", "mobile")
EMAIL_KEYS = ("email", "contact:email")
MOBILE_KEYS = ("contact:mobile", "mobile")
WHATSAPP_KEYS = ("contact:whatsapp", "whatsapp")
# network -> its tags, and the hosts that make a website tag count as that network's link
NETWORKS = {
    "facebook": (("contact:facebook", "facebook"), ("facebook.com", "fb.com")),
    "instagram": (("contact:instagram", "instagram"), ("instagram.com",)),
}
WEBSITE_FILTERS = ("no_site", "link_in_bio_only", "has_site", "any")
# No website tag in OpenStreetMap. Not proof that there is no website: OSM's coverage of small businesses
# is patchy, so the CSV says where the "none" comes from.
NONE_IN_OSM = "none_in_osm"


class OverpassError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_query(categories: list[Category], place: Place, *, radius_km: float, website_filter: str, limit: int) -> str:
    """Overpass QL: every named element of these categories inside the place (its area, or a box)."""
    if website_filter not in WEBSITE_FILTERS:
        raise ValueError(f"unknown website filter: {website_filter}")
    area_id = place.area_id()
    if area_id is not None:
        head, scope = f"area(id:{area_id})->.a;\n", "(area.a)"
    else:
        south, west, north, east = place.bbox(radius_km)
        head, scope = "", f"({south:.6f},{west:.6f},{north:.6f},{east:.6f})"
    without_site = "".join(f"[!{_quote(k)}]" for k in WEBSITE_KEYS) if website_filter in ("no_site", "link_in_bio_only") else ""
    lines = []
    for category in categories:
        for selector in category.selectors:
            tags = "".join(f"[{_quote(k)}={_quote(v)}]" for k, v in selector)
            lines.append(f'  nwr{tags}["name"]{without_site}{scope};')
    return (
        f"[out:json][timeout:{QUERY_TIMEOUT}][maxsize:{MAX_BYTES}];\n{head}(\n" + "\n".join(lines) + f"\n);\nout center tags {limit};"
    )


class Overpass:
    def __init__(
        self,
        urls: list[str],
        user_agent: str,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[float, float], float] = random.uniform,
        clock: Callable[[], float] = time.monotonic,
        max_bytes: int = MAX_BYTES,
    ):
        if not urls:
            raise ValueError("no Overpass endpoint")
        self._urls = urls
        self._http = httpx.Client(
            transport=transport, trust_env=False, follow_redirects=False,
            timeout=httpx.Timeout(READ_TIMEOUT, connect=10.0), headers={"User-Agent": user_agent},
        )
        self._sleep, self._jitter, self._clock = sleep, jitter, clock
        self._max_bytes = max_bytes

    def run(self, query: str, deadline: float) -> list[dict]:
        """The answer's elements. OverpassError("osm_unavailable") when no endpoint answered in time."""
        for index, url in enumerate(self._urls):
            for attempt in range(ATTEMPTS_PER_ENDPOINT):
                if self._clock() >= deadline:
                    raise OverpassError("osm_unavailable")
                result, wait = self._once(url, query, index)
                if result is not None:
                    return result
                if wait is None or attempt == ATTEMPTS_PER_ENDPOINT - 1:
                    break  # this endpoint gave up (or a hard error): the next mirror
                delay = min(BACKOFF_CAP, max(wait, BACKOFF[attempt] + self._jitter(0.0, 1.0)))
                if self._clock() + delay >= deadline:
                    raise OverpassError("osm_unavailable")
                self._sleep(delay)
        raise OverpassError("osm_unavailable")

    def _once(self, url: str, query: str, index: int) -> tuple[list[dict] | None, float | None]:
        """(elements, None) on success; (None, seconds to wait) to retry here; (None, None) for the next one."""
        started = time.monotonic()
        try:
            with self._http.stream("POST", url, data={"data": query}) as resp:
                status = resp.status_code
                body = bytearray()
                if status == 200:
                    for chunk in resp.iter_bytes():
                        body.extend(chunk)
                        if len(body) > self._max_bytes:
                            log.warning("leads.overpass_too_large endpoint=%d", index)
                            return None, None
                retry_after = resp.headers.get("retry-after", "")
        except httpx.TimeoutException:
            log.warning("leads.overpass_error endpoint=%d kind=timeout", index)
            return None, 0.0
        except httpx.HTTPError as exc:
            log.warning("leads.overpass_error endpoint=%d kind=%s", index, type(exc).__name__)
            return None, 0.0
        elapsed = time.monotonic() - started
        log.info("leads.overpass endpoint=%d status=%d elapsed=%.1fs bytes=%d", index, status, elapsed, len(body))
        if status in BUSY:
            try:
                return None, min(BACKOFF_CAP, float(retry_after))
            except ValueError:
                return None, 0.0
        if status != 200:
            return None, None
        try:
            data = json.loads(body)
        except ValueError:
            return None, 0.0
        remark = str(data.get("remark") or "") if isinstance(data, dict) else ""
        if "error" in remark.lower():  # Overpass answers 200 with a remark on a timeout or out of memory
            log.warning("leads.overpass_error endpoint=%d kind=remark", index)
            return None, 0.0
        elements = data.get("elements") if isinstance(data, dict) else None
        if not isinstance(elements, list):
            return None, 0.0
        return [e for e in elements if isinstance(e, dict)], None


def website_status(tags: dict) -> str:
    """none_in_osm | link_in_bio_only | has_site, from the tags alone."""
    if any(str(tags.get(k) or "").strip() for k in WEBSITE_KEYS):
        return "has_site"
    if any(str(tags.get(k) or "").strip() for k in SOCIAL_KEYS):
        return "link_in_bio_only"
    return NONE_IN_OSM


def _keep(status: str, website_filter: str) -> bool:
    if website_filter == "any":
        return True
    if website_filter == "no_site":
        return status in (NONE_IN_OSM, "link_in_bio_only")
    return status == website_filter


def _first_tag(tags: dict, keys: tuple[str, ...]) -> str:
    return next((str(tags[k]).strip() for k in keys if str(tags.get(k) or "").strip()), "")


def _address(tags: dict) -> str:
    street = " ".join(x for x in (tags.get("addr:housenumber"), tags.get("addr:street")) if x)
    unit = f"Unit {tags['addr:unit']}" if tags.get("addr:unit") else ""
    town = tags.get("addr:city") or tags.get("addr:suburb") or tags.get("addr:place") or ""
    tail = " ".join(x for x in (town, tags.get("addr:postcode")) if x)
    return ", ".join(x for x in (street, unit, tail) if x)


def e164(numbers: str, country: str) -> str:
    """The first valid number of an OSM value ("a; b") in E.164, or "". `country` reads national numbers."""
    for number in numbers.split(";"):
        try:
            parsed = phonenumbers.parse(number.strip(), country or None)
        except phonenumbers.NumberParseException:
            continue
        if phonenumbers.is_valid_number(parsed):
            return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
    return ""


def _social(tags: dict, network: str) -> str:
    keys, hosts = NETWORKS[network]
    if value := _first_tag(tags, keys):
        return value
    for key in WEBSITE_KEYS:
        value = str(tags.get(key) or "").strip()
        try:
            host = urlsplit(value if "//" in value else f"//{value}").hostname or ""
        except ValueError:
            continue
        if any(host == h or host.endswith(f".{h}") for h in hosts):
            return value
    return ""


def _contacts(tags: dict, country: str) -> dict:
    phone, mobile = _first_tag(tags, PHONE_KEYS), _first_tag(tags, MOBILE_KEYS)
    found = {
        "phone": phone,
        "email": _first_tag(tags, EMAIL_KEYS),
        "phone_e164": e164(phone, country) or e164(mobile, country),
        "mobile": mobile,
        "whatsapp": _first_tag(tags, WHATSAPP_KEYS),
        "facebook": _social(tags, "facebook"),
        "instagram": _social(tags, "instagram"),
    }
    # One point per way to reach the business; a phone and a mobile number are one way.
    ways = (phone or mobile, found["email"], found["whatsapp"], found["facebook"], found["instagram"])
    found["contact_score"] = sum(1 for way in ways if way)
    found["contact_source"] = "osm" if found["contact_score"] else ""
    return found


def rows_from_osm(
    elements: list[dict], categories: list[Category], website_filter: str, limit: int, country: str = ""
) -> list[dict]:
    """One CSV row per named element of the categories, deduplicated and filtered; the most reachable first."""
    rows, seen = [], set()
    for element in elements:
        kind, osm_id, tags = element.get("type"), element.get("id"), element.get("tags")
        if kind not in ("node", "way", "relation") or not isinstance(osm_id, int) or not isinstance(tags, dict):
            continue
        name = str(tags.get("name") or "").strip()
        category = first_match(categories, tags)
        if not name or category is None or (kind, osm_id) in seen:
            continue
        status = website_status(tags)
        if not _keep(status, website_filter):
            continue
        seen.add((kind, osm_id))
        website = _first_tag(tags, WEBSITE_KEYS) if status == "has_site" else _first_tag(tags, SOCIAL_KEYS)
        rows.append(
            {
                "name": name,
                "category": category.label,
                "source": "OpenStreetMap",
                "link": f"https://www.openstreetmap.org/{kind}/{osm_id}",
                "address_or_area": _address(tags),
                **_contacts(tags, country),
                "website_status": status,
                "website": website,
                "website_check": "",
                "opening_hours": str(tags.get("opening_hours") or "").strip(),
                "attribution": ATTRIBUTION,
            }
        )
    rows.sort(key=lambda r: (-r["contact_score"], r["name"].casefold(), r["link"]))
    return rows[:limit]
