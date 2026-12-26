"""
Find Tanzanian businesses in OpenStreetMap, for free.

OpenStreetMap is a public map that anyone can edit, and many shops, hotels,
clinics and offices list their phone number and website there. The Overpass
API answers questions about that map at no cost, under a fair-use policy:
small queries, a few per hour, an honest User-Agent. That is exactly the size
of this job - one small area and one kind of business per query.

Map data (c) OpenStreetMap contributors, available under the ODbL.

Only public business listings are read: elements tagged as a shop, office,
amenity, craft or tourism business, with a name. Nothing about private people.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import List, Optional

import requests

logger = logging.getLogger(__name__)

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
USER_AGENT = "JamiiTek-LeadScout/1.0 (+https://www.jamiitek.com)"
TIMEOUT = 60
MAX_RESULTS = 250

# Rough boxes around each city centre: (south, west, north, east).
CITY_BOXES = {
    "Dar es Salaam": (-6.95, 39.10, -6.70, 39.35),
    "Arusha": (-3.42, 36.62, -3.33, 36.74),
    "Mwanza": (-2.57, 32.85, -2.47, 32.96),
    "Dodoma": (-6.22, 35.69, -6.13, 35.80),
    "Zanzibar": (-6.22, 39.17, -6.12, 39.25),
    "Moshi": (-3.38, 37.30, -3.31, 37.37),
    "Mbeya": (-8.94, 33.41, -8.88, 33.50),
    "Morogoro": (-6.86, 37.63, -6.79, 37.70),
    "Tanga": (-5.11, 39.06, -5.04, 39.12),
    # Added Dec 26 (William: "natarajia mfumo uniletee maelfu ya wateja").
    "Iringa": (-7.81, 35.65, -7.73, 35.73),
    "Tabora": (-5.06, 32.76, -4.98, 32.85),
    "Kigoma": (-4.92, 29.59, -4.84, 29.68),
    "Mtwara": (-10.31, 40.14, -10.24, 40.22),
    "Lindi": (-10.03, 39.68, -9.97, 39.74),
    "Musoma": (-1.53, 33.77, -1.46, 33.84),
    "Bukoba": (-1.37, 31.78, -1.30, 31.84),
    "Shinyanga": (-3.70, 33.38, -3.63, 33.46),
    "Singida": (-4.85, 34.71, -4.78, 34.79),
    "Songea": (-10.72, 35.61, -10.64, 35.69),
    "Sumbawanga": (-8.00, 31.58, -7.92, 31.66),
    "Geita": (-2.91, 32.19, -2.84, 32.27),
    "Kahama": (-3.88, 32.56, -3.80, 32.64),
    "Babati": (-4.24, 35.72, -4.18, 35.78),
    "Njombe": (-9.37, 34.73, -9.30, 34.81),
    "Kibaha": (-6.80, 38.88, -6.73, 38.96),
}

# Big cities are cut finer so no tile hits the result limit.
GRID_FOR = {"Dar es Salaam": 6, "Arusha": 4, "Mwanza": 4, "Dodoma": 4, "Zanzibar": 4}

# Only places with a way to reach them (or a site to check) are asked for, so
# every answer is usable instead of mostly names with no contact.
CONTACT_KEYS = ('[~"^(phone|contact:phone|mobile|contact:mobile|whatsapp|contact:whatsapp|'
                'website|contact:website|url|email|contact:email)$"~"."]')

# How many tiles each city box is cut into per side. Overpass returns results
# in a fixed order, so one query over a whole city would hand back the same
# first few hundred places every time. Small tiles keep each answer small and
# let the pipeline walk the whole city over the days.
GRID = 3

GROUPS = {
    "hotels": '["tourism"~"^(hotel|guest_house|hostel|motel|apartment)$"]',
    "food": '["amenity"~"^(restaurant|cafe|fast_food|bar|ice_cream)$"]',
    "health": '["amenity"~"^(clinic|dentist|pharmacy|doctors|hospital|veterinary)$"]',
    "shops": '["shop"]',
    "offices": '["office"~"^(company|lawyer|accountant|estate_agent|insurance|'
               'travel_agent|it|consulting|logistics|tax_advisor|architect|'
               'advertising_agency|employment_agency|financial)$"]',
    "schools": '["amenity"~"^(school|college|kindergarten|driving_school|language_school)$"]',
    "trades": '["craft"]',
}

GROUP_LABELS_SW = {
    "hotels": "hoteli au nyumba ya wageni",
    "food": "mgahawa",
    "health": "huduma ya afya",
    "shops": "duka",
    "offices": "ofisi ya huduma",
    "schools": "shule au chuo",
    "trades": "fundi au karakana",
}

# Places run by big chains or the government are not JamiiTek's customers.
SKIP_NAMES = re.compile(
    r"\b(vodacom|airtel|tigo|halotel|ttcl|nmb|crdb|nbc|stanbic|absa|equity bank|"
    r"exim|total ?energies|puma|shell|oryx|kfc|pizza hut|serena|hyatt|hilton|"
    r"radisson|ramada|kempinski|government|serikali|wizara|ministry|police|polisi)\b",
    re.I,
)


@dataclass
class Place:
    osm_ref: str
    name: str
    group: str
    category: str
    website: str = ""
    phone: str = ""
    whatsapp: str = ""
    email: str = ""
    address: str = ""
    city: str = ""
    lat: Optional[float] = None
    lon: Optional[float] = None

    @property
    def contactable(self) -> bool:
        return bool(self.website or self.phone or self.whatsapp or self.email)


def grid_for(city: str) -> int:
    return GRID_FOR.get(city, GRID)


def tiles(city: str) -> List[tuple]:
    south, west, north, east = CITY_BOXES[city]
    n = grid_for(city)
    dy, dx = (north - south) / n, (east - west) / n
    out = []
    for row in range(n):
        for col in range(n):
            out.append((round(south + row * dy, 5), round(west + col * dx, 5),
                        round(south + (row + 1) * dy, 5), round(west + (col + 1) * dx, 5)))
    return out


def plan(cities: List[str], groups: List[str]) -> List[tuple]:
    """Every (city, group, tile) the pipeline will walk through, in order."""
    steps = []
    known_cities = [c for c in cities if c in CITY_BOXES]
    known_groups = [g for g in groups if g in GROUPS]
    most = max((grid_for(c) ** 2 for c in known_cities), default=0)
    for tile_index in range(most):
        for group in known_groups:
            for city in known_cities:
                city_tiles = tiles(city)
                if tile_index < len(city_tiles):
                    steps.append((city, group, city_tiles[tile_index]))
    return steps


def build_query(group: str, box: tuple, limit: int = MAX_RESULTS) -> str:
    bbox = ",".join(str(v) for v in box)
    return (
        f"[out:json][timeout:{TIMEOUT - 10}];"
        f"nwr{GROUPS[group]}[\"name\"]{CONTACT_KEYS}({bbox});"
        f"out center tags {limit};"
    )


def _first(tags: dict, *keys) -> str:
    for key in keys:
        value = (tags.get(key) or "").strip()
        if value:
            return value.split(";")[0].strip()
    return ""


def _clean_website(raw: str) -> str:
    raw = raw.strip()
    if not raw:
        return ""
    if re.search(r"facebook\.|instagram\.|wa\.me|whatsapp\.|linkedin\.|twitter\.|x\.com|"
                 r"tiktok\.|youtube\.|google\.|booking\.com|tripadvisor\.", raw, re.I):
        return ""          # a social page is not a website - that's the pitch
    if not raw.lower().startswith(("http://", "https://")):
        raw = "https://" + raw.lstrip("/")
    return raw[:500]


def parse(payload: dict, *, group: str, city: str) -> List[Place]:
    places = []
    for el in payload.get("elements", []):
        tags = el.get("tags") or {}
        name = (tags.get("name") or "").strip()
        if not name or SKIP_NAMES.search(name):
            continue
        if tags.get("brand") or tags.get("brand:wikidata"):
            continue        # branch of a chain
        lat = el.get("lat") or (el.get("center") or {}).get("lat")
        lon = el.get("lon") or (el.get("center") or {}).get("lon")
        category = (tags.get("shop") or tags.get("amenity") or tags.get("tourism")
                    or tags.get("office") or tags.get("craft") or group)
        street = " ".join(filter(None, [tags.get("addr:housenumber"), tags.get("addr:street")]))
        address = ", ".join(filter(None, [street, tags.get("addr:suburb"),
                                          tags.get("addr:city")]))
        email = _first(tags, "email", "contact:email")
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email, re.I):
            email = ""
        places.append(Place(
            osm_ref=f"{el.get('type')}/{el.get('id')}",
            name=name[:255],
            group=group,
            category=str(category)[:80],
            website=_clean_website(_first(tags, "website", "contact:website", "url")),
            phone=_first(tags, "phone", "contact:phone", "contact:mobile", "mobile")[:40],
            whatsapp=_first(tags, "contact:whatsapp", "whatsapp")[:40],
            email=email[:254],
            address=address[:255],
            city=city,
            lat=lat,
            lon=lon,
        ))
    return places


class DiscoveryError(Exception):
    pass


def search(city: str, group: str, box: tuple) -> List[Place]:
    """Ask Overpass for one kind of business in one tile. Raises DiscoveryError."""
    query = build_query(group, box)
    last_error = "no server answered"
    for url in OVERPASS_URLS:
        try:
            resp = requests.post(url, data={"data": query}, timeout=TIMEOUT,
                                 headers={"User-Agent": USER_AGENT})
        except requests.RequestException as exc:
            last_error = exc.__class__.__name__
            continue
        if resp.status_code == 200:
            try:
                return parse(resp.json(), group=group, city=city)
            except ValueError:
                last_error = "bad JSON"
                continue
        last_error = f"HTTP {resp.status_code}"
        if resp.status_code in (429, 504):
            continue        # busy - try the next server
    raise DiscoveryError(last_error)


# ---------------------------------------------------------------------------
# Phone numbers

def tz_mobile(raw: str) -> str:
    """Turn a Tanzanian mobile number into 2557XXXXXXXX / 2556XXXXXXXX for
    wa.me links. Landlines and foreign numbers give '' - they can't take
    WhatsApp, or we can't be sure they can."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0") and len(digits) == 10:
        digits = "255" + digits[1:]
    elif len(digits) == 9 and digits[0] in "67":
        digits = "255" + digits
    if re.fullmatch(r"255[67]\d{8}", digits):
        return digits
    return ""
