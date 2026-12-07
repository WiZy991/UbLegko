"""Определение страны/региона/города по IP (без внешних зависимостей)."""

from __future__ import annotations

import ipaddress
import json
import logging
import time
from threading import Lock
from urllib.error import URLError
from urllib.request import urlopen

logger = logging.getLogger(__name__)

_CACHE_LOCK = Lock()
_CACHE: dict[str, tuple[float, dict[str, str]]] = {}
_OK_TTL = 12 * 60 * 60
_MISS_TTL = 10 * 60
_CACHE_MAX = 8000


def _is_public_ip(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def lookup_ip_geo(ip: str | None) -> dict[str, str]:
    """Возвращает geo_country, geo_region, geo_city и country_code для публичного IP."""
    if not ip or not _is_public_ip(ip):
        return {}

    now = time.monotonic()
    with _CACHE_LOCK:
        hit = _CACHE.get(ip)
        if hit is not None and hit[0] > now:
            return hit[1]

    data = _fetch_ip_geo(ip)
    ttl = _OK_TTL if data else _MISS_TTL
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[ip] = (now + ttl, data)
    return data


def _fetch_ip_geo(ip: str) -> dict[str, str]:
    try:
        url = (
            f'http://ip-api.com/json/{ip}'
            '?fields=status,country,countryCode,regionName,city&lang=ru'
        )
        with urlopen(url, timeout=2) as response:
            data = json.loads(response.read().decode('utf-8'))
    except (URLError, TimeoutError, ValueError, json.JSONDecodeError, OSError):
        logger.debug('Не удалось определить гео для IP %s', ip, exc_info=True)
        return {}

    if data.get('status') != 'success':
        return {}

    return {
        'geo_country': (data.get('country') or '')[:80],
        'geo_region': (data.get('regionName') or '')[:120],
        'geo_city': (data.get('city') or '')[:120],
        'country_code': (data.get('countryCode') or '')[:8],
    }
