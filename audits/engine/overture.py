"""Tanzanian businesses from Overture Maps Places (free, open data).

Overture publishes every place on Earth as GeoParquet files on a public S3
bucket, refreshed monthly. We never download the 12 GB: each file's footer says
which row groups cover which area, so we read only the few row groups that fall
inside Tanzania's box (about 24 of 8,000, a few MB) with HTTP range requests.
Only places whose address says country TZ are kept.

Licence: Overture Places is CDLA Permissive 2.0. Attribution: "Overture Maps
Foundation". Measured Dec 26 2026 (release 2026-12-16.0): 29,702 Tanzanian
places, 11,615 with a phone and no website, 12,417 with a website.
"""

from __future__ import annotations

import io
import logging
import re
import time
from dataclasses import dataclass
from typing import Iterator, List, Optional

import requests

logger = logging.getLogger(__name__)

BUCKET = "https://overturemaps-us-west-2.s3.us-west-2.amazonaws.com"
TZ_BOX = (29.3, -11.8, 40.5, -0.95)          # west, south, east, north
COLUMNS = ["id", "names", "confidence", "websites", "emails", "phones", "brand",
           "addresses", "operating_status", "basic_category", "bbox"]
TIMEOUT = 120
ATTRIBUTION = "Business listings (c) Overture Maps Foundation, CDLA Permissive 2.0."

# Overture basic_category words -> LeadScout business group.
GROUP_WORDS = (
    ("hotels", ("hotel", "lodge", "guest_house", "hostel", "motel", "resort", "accommodation",
                "bed_and_breakfast", "apartment", "campground", "inn", "lodging")),
    ("food", ("restaurant", "cafe", "coffee", "bar", "pub", "food", "bakery", "eatery",
              "grill", "pizza", "fast_food", "ice_cream", "juice", "lounge", "night_club")),
    ("health", ("hospital", "clinic", "pharmacy", "dentist", "doctor", "medical", "health",
                "laboratory", "veterinar", "optic", "physio", "dispensary", "wellness",
                "outpatient", "diagnostics", "animal_or_pet")),
    ("schools", ("school", "college", "university", "academy", "kindergarten", "education",
                 "training", "tutor", "driving", "place_of_learning")),
    ("offices", ("lawyer", "legal", "accountant", "consult", "insurance", "real_estate",
                 "agency", "travel", "tour", "logistics", "office", "architect", "advertising",
                 "marketing", "financial", "bank", "printing", "it_service", "software",
                 "professional_service", "media_service", "design_service", "b2b_",
                 "attorney", "law_firm", "event", "supplier", "rental", "technical_service",
                 "agricultural_service", "manufacturer")),
    ("trades", ("repair", "mechanic", "garage", "plumb", "electric", "construction",
                "carpent", "weld", "tailor", "contractor", "hardware", "car_wash", "home_service",
                "automotive", "auto_dealer", "vehicle_dealer")),
    ("shops", ("store", "shop", "market", "supermarket", "boutique", "salon", "beauty",
               "barber", "spa", "fashion", "electronics", "furniture", "retail", "gym", "fitness")),
)
SKIP_CATEGORIES = re.compile(r"(atm|bus_stop|church|mosque|place_of_worship|government|"
                             r"embassy|police|park|landmark|monument|structure|city|town|"
                             r"religious|civic|social_or_community|historic|beach|airport|"
                             r"stadium|casino|gaming|gas_station)",
                             re.I)
CITY_ALIASES = {
    "dar es salam": "Dar es Salaam", "dar-es-salaam": "Dar es Salaam", "dsm": "Dar es Salaam",
    "zanzibar city": "Zanzibar", "stone town": "Zanzibar", "unguja": "Zanzibar",
}


class OvertureError(Exception):
    pass


@dataclass
class Place:
    overture_id: str
    name: str
    group: str
    category: str
    phone: str
    website: str
    email: str
    city: str
    address: str
    lat: Optional[float]
    lon: Optional[float]
    confidence: float


def group_for(category: str) -> str:
    cat = (category or "").lower()
    for group, words in GROUP_WORDS:
        if any(w in cat for w in words):
            return group
    return ""


def clean_city(locality: str, region: str) -> str:
    raw = (locality or region or "").strip()
    alias = CITY_ALIASES.get(raw.lower())
    if alias:
        return alias
    from .discovery import CITY_BOXES
    for known in CITY_BOXES:
        if known.lower() == raw.lower():
            return known
    return raw.title()[:120] if raw else ""


def _first(values) -> str:
    for v in values or []:
        if v and str(v).strip():
            return str(v).strip()
    return ""


def to_place(row: dict) -> Optional[Place]:
    """One Overture row as a Place, or None when it isn't a usable Tanzanian
    business (no name, not TZ, closed, a chain branch, or not a business)."""
    names = row.get("names") or {}
    name = (names.get("primary") or "").strip()
    if not name:
        return None
    addresses = row.get("addresses") or []
    addr = addresses[0] if addresses else {}
    if (addr.get("country") or "").upper() != "TZ":
        return None
    if (row.get("operating_status") or "open") not in ("open", ""):
        return None
    brand = row.get("brand") or {}
    if brand.get("wikidata") or (brand.get("names") or {}).get("primary"):
        return None
    category = (row.get("basic_category") or "").strip()
    if category and SKIP_CATEGORIES.search(category):
        return None
    group = group_for(category)
    if not group:
        return None
    from .discovery import _clean_website
    website = _clean_website(_first(row.get("websites")))
    phone = _first(row.get("phones"))
    email = _first(row.get("emails"))
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email, re.I):
        email = ""
    if not (phone or website or email):
        return None
    bbox = row.get("bbox") or {}
    return Place(
        overture_id=str(row.get("id"))[:64], name=name[:255], group=group,
        category=category[:80], phone=phone[:40], website=website, email=email[:254],
        city=clean_city(addr.get("locality"), addr.get("region")),
        address=(addr.get("freeform") or "")[:255],
        lat=bbox.get("ymin"), lon=bbox.get("xmin"),
        confidence=float(row.get("confidence") or 0),
    )


# --- reading the public files ------------------------------------------------

class _RangeFile(io.RawIOBase):
    """A remote file read with HTTP range requests, for pyarrow."""

    def __init__(self, session, url, size):
        self.session, self.url, self.size, self.pos = session, url, size, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=0):
        self.pos = offset if whence == 0 else (self.pos + offset if whence == 1 else self.size + offset)
        return self.pos

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.size - self.pos
        if n == 0 or self.pos >= self.size:
            return b""
        end = min(self.size, self.pos + n) - 1
        for attempt in range(4):
            try:
                resp = self.session.get(self.url, headers={"Range": f"bytes={self.pos}-{end}"},
                                        timeout=TIMEOUT)
                resp.raise_for_status()
                break
            except requests.RequestException:
                if attempt == 3:
                    raise
                time.sleep(2 * (attempt + 1))
        self.pos = end + 1
        return resp.content

    def readinto(self, buffer):
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)


def _list(session, prefix: str, delimiter: str = "") -> str:
    params = {"list-type": "2", "prefix": prefix}
    if delimiter:
        params["delimiter"] = delimiter
    resp = session.get(BUCKET + "/", params=params, timeout=60)
    if resp.status_code != 200:
        raise OvertureError(f"listing returned HTTP {resp.status_code}")
    return resp.text


def latest_release(session=None) -> str:
    session = session or requests.Session()
    xml = _list(session, "release/", "/")
    releases = sorted(re.findall(r"<Prefix>release/(\d{4}-\d{2}-\d{2}\.\d+)/</Prefix>", xml))
    if not releases:
        raise OvertureError("no releases listed")
    return releases[-1]


def place_files(session, release: str) -> List[tuple]:
    xml = _list(session, f"release/{release}/theme=places/type=place/")
    keys = re.findall(r"<Key>([^<]+\.parquet)</Key>", xml)
    sizes = [int(s) for s in re.findall(r"<Size>(\d+)</Size>", xml)]
    return list(zip(keys, sizes))


def tanzania_rows(release: str, session=None) -> Iterator[dict]:
    """Yield raw Overture rows inside Tanzania's box, one row group at a time."""
    import pyarrow.parquet as pq

    session = session or requests.Session()
    west, south, east, north = TZ_BOX
    for key, size in place_files(session, release):
        pf = pq.ParquetFile(_RangeFile(session, f"{BUCKET}/{key}", size))
        md = pf.metadata
        paths = [md.schema.column(i).path for i in range(md.num_columns)]
        ix, iy = paths.index("bbox.xmin"), paths.index("bbox.ymin")
        for g in range(md.num_row_groups):
            sx = md.row_group(g).column(ix).statistics
            sy = md.row_group(g).column(iy).statistics
            if sx is not None and sy is not None and sx.has_min_max and sy.has_min_max:
                if sx.max < west or sx.min > east or sy.max < south or sy.min > north:
                    continue
            table = pf.read_row_group(g, columns=[c for c in COLUMNS if c in pf.schema_arrow.names])
            for row in table.to_pylist():
                bbox = row.get("bbox") or {}
                x, y = bbox.get("xmin"), bbox.get("ymin")
                if x is None or y is None or not (west <= x <= east and south <= y <= north):
                    continue
                yield row
