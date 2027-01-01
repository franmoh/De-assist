"""
Address search, geocoding and driving-distance lookups for the booking form.

Reliability design
------------------
* Street addresses (anything starting with a house number) are looked up first in GeoNB,
  the Province of New Brunswick's official civic address geocoder (free, no key; Open
  Government Licence - New Brunswick, attribution shown on the booking form).
* Every lookup goes through *several* providers, tried in order, each with a retry.
  A paid/keyed provider (Geoapify) is used first when ``GEOAPIFY_API_KEY`` is set;
  the free public servers (Photon, Nominatim, OSRM, openstreetmap.de OSRM) are the
  fallbacks, so one provider being down or rate-limiting us never blocks a booking.
* The browser never talks to a mapping provider directly — it asks our own endpoint,
  so there is no CORS/ad-blocker/rate-limit-per-visitor problem, results are cached,
  and providers can be swapped without touching the page.
* Airport positions are fixed constants, not looked up from text on every request.
* Every result is checked against the New Brunswick service area, and a route is
  rejected if it is shorter than the straight-line distance (a sure sign of a bad
  geocode) or absurdly long.
* A successful distance is returned with a signed token, so the booking submit can
  trust it without repeating the lookups (which could fail the second time).
"""
import hashlib
import logging
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from django.conf import settings
from django.core import signing
from django.core.cache import cache

logger = logging.getLogger(__name__)

# New Brunswick (service area): lat_min, lon_min, lat_max, lon_max
NB_BBOX = (44.5, -69.1, 48.1, -63.7)
NB_CENTER = (46.5, -66.1)

SEARCH_CACHE_SECONDS = 60 * 60 * 24
GEOCODE_CACHE_SECONDS = 60 * 60 * 24 * 30
ROUTE_CACHE_SECONDS = 60 * 60 * 24 * 7
TOKEN_MAX_AGE = 60 * 60 * 2          # a confirmed distance stays valid for 2 hours
MAX_ROUTE_KM = 800

HTTP_HEADERS = {'User-Agent': 'DeAssist-BookingApp/1.0 (support@deassist.ca)'}

# Fixed terminal-area positions (lat, lon) — avoids a geocode of the airport name on every
# lookup, which was the least reliable part of the old flow.
AIRPORT_COORDS = {
    'YFC': (45.8689, -66.5372),   # Fredericton International
    'YSJ': (45.3161, -65.8903),   # Saint John
    'YQM': (46.1122, -64.6786),   # Greater Moncton Romeo LeBlanc International
}

_session = requests.Session()
_session.headers.update(HTTP_HEADERS)


class LookupUnavailable(Exception):
    """Every provider failed (network/service problem) — not the same as 'no match'."""


# ── helpers ────────────────────────────────────────────────────────────────────────
def _key(prefix, text):
    return f"geo:{prefix}:{hashlib.sha1(text.encode('utf-8')).hexdigest()}"


def _norm(text):
    return ' '.join((text or '').lower().split())


def in_nb(lat, lon):
    lat_min, lon_min, lat_max, lon_max = NB_BBOX
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    return math.isfinite(lat) and math.isfinite(lon) and lat_min <= lat <= lat_max and lon_min <= lon <= lon_max


def parse_coords(lat, lon):
    """(lat, lon) floats if both parse and fall inside New Brunswick, else None."""
    return (float(lat), float(lon)) if in_nb(lat, lon) else None


def haversine_km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371.0088 * 2 * math.asin(math.sqrt(h))


def _get_json(name, url, params, timeout, attempts=2):
    """GET json with a short retry on timeouts, connection errors, 429 and 5xx."""
    last = None
    for attempt in range(attempts):
        try:
            resp = _session.get(url, params=params, timeout=timeout)
            if resp.status_code == 429 or resp.status_code >= 500:
                raise requests.HTTPError(f'HTTP {resp.status_code}', response=resp)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:                                     # noqa: BLE001
            last = exc
            if attempt + 1 < attempts:
                time.sleep(0.4 * (attempt + 1))
    status = getattr(getattr(last, 'response', None), 'status_code', None)
    logger.warning('%s failed after %d attempts (%s%s): %s', name, attempts,
                   type(last).__name__, f', HTTP {status}' if status else '', last)
    raise LookupUnavailable(name)


def _geoapify_key():
    return getattr(settings, 'GEOAPIFY_API_KEY', '') or ''


# ── place search (autocomplete + geocoding) ────────────────────────────────────────
def _label(props):
    parts = []
    street = props.get('street')
    if not street and props.get('osm_key') == 'highway':      # a street itself: its name is the street
        street = props.get('name')
    if street:                                               # "Rue Crocket Street" -> "Crocket Street"
        street = re.sub(r'^(Rue|Chemin)\s+(?=.*\b(Street|Road|Lane|Avenue|Drive|Court|Crescent|Boulevard|Way|Place|Terrace)\b)', '', street)
    line1 = ' '.join(p for p in [props.get('housenumber'), street] if p)
    if line1:
        parts.append(line1)
    place = props.get('city') or props.get('town') or props.get('village') or props.get('suburb')
    if place:
        parts.append(place)
    if props.get('state'):
        parts.append('New Brunswick' if _is_nb_state(props['state']) else props['state'])
    if props.get('postcode'):
        parts.append(props['postcode'])
    return ', '.join(parts) or props.get('name') or ''


def _is_nb_state(state):
    s = (state or '').lower()
    return 'new brunswick' in s or 'nouveau-brunswick' in s


def _search_geoapify(query, limit):
    lat_min, lon_min, lat_max, lon_max = NB_BBOX
    data = _get_json('Geoapify search', 'https://api.geoapify.com/v1/geocode/autocomplete', {
        'text': query, 'limit': limit, 'lang': 'en', 'format': 'geojson',
        'filter': f'rect:{lon_min},{lat_min},{lon_max},{lat_max}',
        'bias': f'proximity:{NB_CENTER[1]},{NB_CENTER[0]}',
        'apiKey': _geoapify_key(),
    }, timeout=5)
    out = []
    for f in data.get('features', []):
        p = f.get('properties', {})
        if not _is_nb_state(p.get('state')) or p.get('lat') is None:
            continue
        out.append({'label': _label(p) or p.get('formatted'), 'lat': p['lat'], 'lon': p['lon'], 'house': (p.get('housenumber') or '').lower()})
    return out


def _search_photon(query, limit):
    lat_min, lon_min, lat_max, lon_max = NB_BBOX
    data = _get_json('Photon search', 'https://photon.komoot.io/api/', {
        'q': query, 'limit': limit + 6, 'lat': NB_CENTER[0], 'lon': NB_CENTER[1],
        'location_bias_scale': 0.9, 'bbox': f'{lon_min},{lat_min},{lon_max},{lat_max}',
    }, timeout=5)
    out = []
    for f in data.get('features', []):
        p = f.get('properties', {})
        c = (f.get('geometry') or {}).get('coordinates')
        if not c or not _is_nb_state(p.get('state')):
            continue
        out.append({'label': _label(p), 'lat': c[1], 'lon': c[0], 'house': (p.get('housenumber') or '').lower()})
    return out


def _search_nominatim(query, limit):
    lat_min, lon_min, lat_max, lon_max = NB_BBOX
    data = _get_json('Nominatim search', 'https://nominatim.openstreetmap.org/search', {
        'q': query, 'format': 'jsonv2', 'addressdetails': 1, 'limit': limit,
        'countrycodes': 'ca', 'viewbox': f'{lon_min},{lat_max},{lon_max},{lat_min}', 'bounded': 1,
    }, timeout=6)
    out = []
    for r in data:
        a = r.get('address', {})
        props = {
            'housenumber': a.get('house_number'), 'street': a.get('road'),
            'city': a.get('city') or a.get('town') or a.get('village') or a.get('hamlet'),
            'state': a.get('state'), 'postcode': a.get('postcode'), 'name': r.get('name'),
        }
        out.append({'label': _label(props) or r.get('display_name', ''), 'lat': float(r['lat']), 'lon': float(r['lon']), 'house': (a.get('house_number') or '').lower()})
    return out


# ── GeoNB: the province's official civic addresses ──────────────────────────────────
GEONB_URL = 'https://geonb.snb.ca/arcgis/rest/services/Geocoding/GeoNB_Geocoder/GeocodeServer'
GEONB_MIN_SCORE = 80
# PointAddress = the surveyed civic point; StreetAddress = placed from the street's number
# range; StreetAddressExt = extrapolated past that range; StreetName = the street only.
GEONB_TYPES = ('PointAddress', 'Subaddress', 'StreetAddress', 'StreetAddressExt', 'StreetName')


def _titlecase(name):
    name = re.sub(r"[^\W\d_]+('[^\W\d_]+)?", lambda m: m.group(0).capitalize(), name.lower())
    return re.sub(r'\bMc(\w)', lambda m: 'Mc' + m.group(1).upper(), name)


def _geonb_place(candidate):
    """One GeoNB candidate -> our place dict, or None if it is not usable."""
    a, loc = candidate.get('attributes', {}), candidate.get('location') or {}
    kind = a.get('Addr_type')
    if (kind not in GEONB_TYPES or candidate.get('score', 0) < GEONB_MIN_SCORE or not a.get('StName')
            or a.get('StType') == 'Ramp'):                        # highway ramps are not drop-off addresses
        return None
    # Records carry both languages ("Rue CROCKET Street"); show the English form, falling
    # back to the French one for streets that only have that.
    street = _titlecase(a['StName'])
    street = f"{street} {a['StType']}" if a.get('StType') else f"{a.get('StPreType') or ''} {street}".strip()
    street = ' '.join(street.split())
    number = '' if kind == 'StreetName' else str(a.get('AddNum') or '')
    label = ', '.join(p for p in [f'{number} {street}'.strip(), a.get('City'), 'New Brunswick', a.get('Postal')] if p)
    return {'label': label, 'lat': loc.get('y'), 'lon': loc.get('x'), 'house': number.lower(),
            'approximate': kind == 'StreetAddressExt'}


def _geonb_candidates(params, limit):
    data = _get_json('GeoNB search', f'{GEONB_URL}/findAddressCandidates', dict(
        params, f='json', outSR=4326, maxLocations=limit,
        outFields='Addr_type,AddNum,StPreType,StName,StType,City,Postal'), timeout=5)
    if 'error' in data:                                     # ArcGIS reports errors with HTTP 200
        raise LookupUnavailable('GeoNB search')
    return [p for p in map(_geonb_place, data.get('candidates', [])) if p]


def _search_geonb(query, limit):
    places = _geonb_candidates({'SingleLine': query}, limit)
    if not places:                                          # half-typed text: ask for suggestions
        data = _get_json('GeoNB suggest', f'{GEONB_URL}/suggest',
                         {'text': query, 'f': 'json', 'maxSuggestions': 5}, timeout=5)
        picks = data.get('suggestions', [])
        if picks:
            def resolve(s):
                try:
                    return _geonb_candidates({'SingleLine': s['text'], 'magicKey': s['magicKey']}, 1)[:1]
                except LookupUnavailable:
                    return []
            with ThreadPoolExecutor(max_workers=5) as pool:
                places = [p for found in pool.map(resolve, picks) for p in found]
    # Never hand back a different street: every typed street word must be in the label.
    tokens = _street_tokens(query)
    return [p for p in places if all(t in p['label'].lower() for t in tokens)]


def _providers(query=''):
    chain = []
    if _geoapify_key():
        chain.append(_search_geoapify)
    chain += [_search_photon, _search_nominatim]
    # GeoNB knows every civic address but no business or landmark names, so it leads for
    # street addresses and only backs up the others for everything else.
    if _leading_number(query):
        chain.insert(0, _search_geonb)
    else:
        chain.append(_search_geonb)
    return chain


_ABBR = {'st': 'Street', 'ln': 'Lane', 'rd': 'Road', 'ave': 'Avenue', 'av': 'Avenue', 'dr': 'Drive',
         'blvd': 'Boulevard', 'cres': 'Crescent', 'ct': 'Court', 'pl': 'Place', 'pkwy': 'Parkway',
         'hwy': 'Highway', 'trl': 'Trail', 'terr': 'Terrace', 'cir': 'Circle', 'sq': 'Square'}
_GENERIC = set(w.lower() for w in _ABBR.values()) | {'rue', 'chemin', 'route', 'boulevard', 'way', 'the', 'of', 'de', 'du'}


def _leading_number(text):
    m = re.match(r'\s*(\d+[a-zA-Z]?)\b', text or '')
    return m.group(1).lower() if m else ''


def _normalize_query(q):
    """Expand street-type abbreviations ("Ln" -> "Lane") and turn "… in Fredericton" into a
    comma part, so providers see "113 Crocket Street, Fredericton"."""
    q = re.sub(r'\s+in\s+', ', ', q.strip(), flags=re.I)

    def expand(m):
        pre = q[:m.start()].rstrip()
        last = pre.split()[-1] if pre.split() else ''
        if not pre or pre.endswith(','):
            return m.group(0)                                # "St John ..." at the start of a part = Saint
        if m.group(1).lower() == 'st' and re.fullmatch(r'\d+\w?', last):
            return m.group(0)                                # "99 St Andrews ..." = Saint
        return _ABBR[m.group(1).lower()]

    q = re.sub(r'\b(' + '|'.join(_ABBR) + r')\b\.?', expand, q, flags=re.I)
    return re.sub(r'\s+', ' ', q).strip(' ,')


def _query_variants(q):
    """The full query first, then simpler versions — a typed locality ("Penniac, Fredericton")
    or a house number the map doesn't know must not stop us finding the street."""
    n = _normalize_query(q)
    parts = [p.strip() for p in n.split(',') if p.strip()]
    number = _leading_number(n)
    out = [n]
    if len(parts) > 1:
        out.append(', '.join(parts[:-1]))
        out.append(parts[0])
    if number:
        bare = [re.sub(r'^\s*' + re.escape(number) + r'\s*', '', parts[0], flags=re.I)] + parts[1:]
        out.append(', '.join(bare))
        if len(bare) > 1:
            out.append(', '.join(bare[:2]))
            out.append(bare[0])
    seen, uniq = set(), []
    for v in out:
        if v and v.lower() not in seen:
            seen.add(v.lower())
            uniq.append(v)
    return uniq[:6]


def _street_tokens(q):
    first = _normalize_query(q).split(',')[0]
    first = re.sub(r'^\s*\d+[a-zA-Z]?\s*', '', first)
    return [w for w in re.findall(r"[\w'\u00C0-\u017F-]+", first.lower()) if w not in _GENERIC]


def _providers_search(query, limit):
    """Run the provider chain for one query string -> (places, all_failed)."""
    failures = 0
    chain = _providers(query)
    for provider in chain:
        try:
            places = provider(query, limit)
        except LookupUnavailable:
            failures += 1
            continue
        places = [p for p in places if p['label'] and in_nb(p['lat'], p['lon'])]
        if places:
            return places, False
    return [], failures == len(chain)


def _dedupe(places):
    seen, out = set(), []
    for p in places:
        k = p['label'].lower()
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out


def search_places(query, limit=8):
    """Matching New Brunswick places, best first: [{'label', 'lat', 'lon', 'approximate'}, …].

    For a street address the map has no record of (common in OpenStreetMap), the street itself
    is offered as "<number> <street>" with approximate=True, rather than nothing or a wrong street.
    [] means "no match"; LookupUnavailable means every provider failed."""
    query = (query or '').strip()
    if len(query) < 3:
        return []
    key = _key('search3', _norm(query))
    cached = cache.get(key)
    if cached is not None:
        return cached
    number = _leading_number(query)
    tokens = _street_tokens(query) if number else []
    all_failed = True
    result = []
    for variant in _query_variants(query):
        places, failed = _providers_search(variant, limit + 6)
        all_failed = all_failed and failed
        if not places:
            continue
        places = _dedupe(places)
        if not number:
            result = places[:limit]
            break
        relevant = [p for p in places if all(t in p['label'].lower() for t in tokens)]
        exact = [p for p in relevant if p.get('house') == number]
        exact.sort(key=lambda p: p.get('approximate', False))
        streets = [p for p in relevant if not p.get('house')]
        if exact:
            result = [dict(p, approximate=p.get('approximate', False)) for p in exact] + [dict(p, approximate=True, label=f"{number} {p['label']}") for p in streets[:2]]
            break
        if streets:
            result = [dict(p, approximate=True, label=f"{number} {p['label']}") for p in streets]
            break
        # Same street, but only other house numbers are mapped: use the closest one's position
        # as the street's location, shown under the number the client typed.
        others = [p for p in relevant if re.match(r'\d+', p.get('house') or '')]
        if others:
            def gap(p):
                return abs(int(re.match(r'\d+', p['house']).group()) - int(re.match(r'\d+', number).group()))
            others.sort(key=gap)
            result = [dict(p, approximate=True, label=f"{number} " + re.sub(r'^\d+\w*\s+', '', p['label'])) for p in others[:3]]
            break
    if not result:
        if all_failed:
            raise LookupUnavailable('search')
        cache.set(key, [], 60 * 5)
        return []
    result = _dedupe(result)[:limit]
    for p in result:
        p.setdefault('approximate', False)
    cache.set(key, result, SEARCH_CACHE_SECONDS)
    return result


def geocode_address(address, city=''):
    """Best match {'label','lat','lon','approximate'} for a typed address, or None.
    Raises LookupUnavailable when every provider failed."""
    text = address.strip()
    if city and city.lower() not in text.lower():
        text = f'{text}, {city}'
    places = search_places(text, limit=8)
    if not places and city:                                  # retry without our additions
        places = search_places(address.strip(), limit=8)
    return dict(places[0]) if places else None


def airport_position(airport):
    pos = AIRPORT_COORDS.get((airport.airports_code or '').upper())
    if pos:
        return pos
    key = _key('airport', _norm(airport.airports_name))
    cached = cache.get(key)
    if cached:
        return cached
    place = None
    try:
        place = (search_places(f'{airport.airports_name} New Brunswick', limit=1) or [None])[0]
    except LookupUnavailable:
        pass
    if place:
        pos = (place['lat'], place['lon'])
        cache.set(key, pos, GEOCODE_CACHE_SECONDS)
        return pos
    return None


# ── routing ───────────────────────────────────────────────────────────────────────
def _route_geoapify(a, b):
    data = _get_json('Geoapify routing', 'https://api.geoapify.com/v1/routing', {
        'waypoints': f'{a[0]},{a[1]}|{b[0]},{b[1]}', 'mode': 'drive', 'apiKey': _geoapify_key(),
    }, timeout=8)
    p = data['features'][0]['properties']
    return p['distance'] / 1000, p['time'] / 60


def _osrm(base):
    def route(a, b):
        data = _get_json('OSRM routing', f'{base}/{a[1]},{a[0]};{b[1]},{b[0]}', {'overview': 'false'}, timeout=8)
        r = data['routes'][0]
        return r['distance'] / 1000, r['duration'] / 60
    return route


def _route_providers():
    chain = []
    if _geoapify_key():
        chain.append(_route_geoapify)
    chain += [_osrm('https://router.project-osrm.org/route/v1/driving'),
              _osrm('https://routing.openstreetmap.de/routed-car/route/v1/driving')]
    return chain


def driving_distance(a, b):
    """(km rounded to 0.1, minutes) by road between two (lat, lon) points.
    Raises LookupUnavailable if no provider produced a sane answer."""
    key = _key('route', f'{a[0]:.4f},{a[1]:.4f};{b[0]:.4f},{b[1]:.4f}')
    cached = cache.get(key)
    if cached:
        return cached
    straight = haversine_km(a, b)
    for provider in _route_providers():
        try:
            km, minutes = provider(a, b)
        except (LookupUnavailable, KeyError, IndexError, TypeError, ValueError):
            continue
        # A road route can't be shorter than the straight line; reject nonsense answers.
        if km < straight * 0.95 or km > MAX_ROUTE_KM or km <= 0:
            logger.warning('Routing: discarded implausible %.1f km (straight line %.1f km)', km, straight)
            continue
        result = (round(km, 1), max(1, round(minutes)))
        cache.set(key, result, ROUTE_CACHE_SECONDS)
        return result
    raise LookupUnavailable('routing')


# ── signed distance token ─────────────────────────────────────────────────────────
_SALT = 'deassist.booking.distance'


def _address_fingerprint(airport_id, address):
    return hashlib.sha1(f'{airport_id}|{_norm(address)}'.encode('utf-8')).hexdigest()


def make_distance_token(airport_id, address, km, minutes):
    return signing.dumps({'f': _address_fingerprint(airport_id, address), 'km': km, 'min': minutes}, salt=_SALT)


def read_distance_token(token, airport_id, address):
    """km (float) if the token is genuine, fresh and was issued for this airport + address."""
    if not token:
        return None
    try:
        data = signing.loads(token, salt=_SALT, max_age=TOKEN_MAX_AGE)
    except signing.BadSignature:
        return None
    if data.get('f') != _address_fingerprint(airport_id, address):
        return None
    return data.get('km')
