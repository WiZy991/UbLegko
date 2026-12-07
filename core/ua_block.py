"""Блокировка всей страны Украина: любой город, IPv4 и IPv6."""

from __future__ import annotations

import ipaddress
from functools import lru_cache
from pathlib import Path

_DATA = Path(__file__).resolve().parent / 'data'


def _load(name: str) -> tuple:
    path = _DATA / name
    nets = []
    if not path.exists():
        return tuple()
    for line in path.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        try:
            nets.append(ipaddress.ip_network(line, strict=False))
        except ValueError:
            continue
    return tuple(nets)


@lru_cache(maxsize=1)
def _v4():
    return _load('ua.zone')


@lru_cache(maxsize=1)
def _v6():
    return _load('ua6.zone')


_UA_CODES = {'UA'}
_UA_NAMES = {'украина', 'ukraine'}


def is_ukraine_ip(ip: str | None) -> bool:
    if not ip:
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if not addr.is_global:
        return False
    nets = _v6() if addr.version == 6 else _v4()
    if any(addr in net for net in nets):
        return True
    # Если адреса нет в списке, смотрим страну целиком, не город.
    from core.geoip import lookup_ip_geo

    geo = lookup_ip_geo(ip)
    code = (geo.get('country_code') or '').upper()
    country = (geo.get('geo_country') or '').strip().casefold()
    return code in _UA_CODES or country in _UA_NAMES
