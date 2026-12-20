"""Учёт заходов на сайт и просмотров карточек товаров."""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_ipv46_address
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.geoip import lookup_ip_geo

logger = logging.getLogger(__name__)

FREEZE_MINUTES = 5
RATE_WINDOW_SECONDS = 10
RATE_LIMIT_HITS = 15
BLOCK_DURATION = timedelta(hours=1)
_MIN_RATE_HITS = 2
_MAX_RATE_HITS = 500
_MIN_RATE_WINDOW = 3
_MAX_RATE_WINDOW = 300


def stats_excluded_ips() -> set[str]:
    """IP, которые не учитываются ни в одной цифре статистики сайта."""
    try:
        from core.models import SiteSettings

        raw = SiteSettings.load().stats_excluded_ips or ''
    except Exception:
        logger.exception('Не удалось прочитать список IP для статистики')
        return set()

    found: set[str] = set()
    for line in raw.replace(',', '\n').replace(';', '\n').splitlines():
        ip = line.strip()
        if not ip:
            continue
        try:
            validate_ipv46_address(ip)
        except ValidationError:
            continue
        found.add(ip)
    return found


def stats_visitor_seconds() -> int:
    """Сколько секунд на сайте нужно, чтобы заход считался посетителем, а не отказом."""
    try:
        from core.models import SiteSettings

        seconds = int(getattr(SiteSettings.load(), 'stats_visitor_seconds', None) or 10)
    except Exception:
        logger.exception('Не удалось прочитать порог посетителя из настроек')
        return 10
    return max(1, min(600, seconds))


def get_ddos_rate_limits() -> tuple[int, int]:
    """Актуальные пороги DDoS из настроек сайта (хиты, секунды)."""
    try:
        from core.models import SiteSettings

        settings = SiteSettings.load()
        hits = int(getattr(settings, 'ddos_rate_limit_hits', None) or RATE_LIMIT_HITS)
        window = int(getattr(settings, 'ddos_rate_window_seconds', None) or RATE_WINDOW_SECONDS)
    except Exception:
        logger.exception('Не удалось прочитать DDoS-пороги из настроек')
        return RATE_LIMIT_HITS, RATE_WINDOW_SECONDS

    hits = max(_MIN_RATE_HITS, min(_MAX_RATE_HITS, hits))
    window = max(_MIN_RATE_WINDOW, min(_MAX_RATE_WINDOW, window))
    return hits, window


def save_ddos_rate_limits(hits: int, window_seconds: int) -> tuple[int, int]:
    """Сохраняет пороги DDoS. Возвращает нормализованные значения."""
    from core.models import SiteSettings

    hits = max(_MIN_RATE_HITS, min(_MAX_RATE_HITS, int(hits)))
    window_seconds = max(_MIN_RATE_WINDOW, min(_MAX_RATE_WINDOW, int(window_seconds)))
    settings = SiteSettings.load()
    settings.ddos_rate_limit_hits = hits
    settings.ddos_rate_window_seconds = window_seconds
    settings.save(update_fields=['ddos_rate_limit_hits', 'ddos_rate_window_seconds', 'updated_at'])
    return hits, window_seconds

_BOT_MARKERS = (
    'bot',
    'spider',
    'crawl',
    'slurp',
    'facebookexternalhit',
    'preview',
    'wget',
    'curl',
    'python-requests',
    'httpclient',
    'monitoring',
)


def _is_bot(request) -> bool:
    ua = (request.META.get('HTTP_USER_AGENT') or '').lower()
    if not ua:
        return True
    return any(marker in ua for marker in _BOT_MARKERS)


def _is_staff_user(request) -> bool:
    user = getattr(request, 'user', None)
    return bool(
        user is not None
        and user.is_authenticated
        and (user.is_staff or user.is_superuser)
    )


def _is_uncounted_path(request) -> bool:
    path = (request.path or '/').split('?', 1)[0]
    bare = path.rstrip('/') or '/'
    if bare == '/presence':
        return True
    if path.startswith('/static/') or path.startswith('/media/'):
        return True
    if path in {'/favicon.ico', '/robots.txt'}:
        return True
    if bare.endswith('/inbox-counts'):
        return True
    if path.startswith('/admin/') and bare.endswith('/online'):
        return True
    return False


def _is_page_subrequest(request) -> bool:
    """Картинки, скрипты и fetch со страницы — не заход."""
    dest = (request.headers.get('Sec-Fetch-Dest') or '').lower()
    mode = (request.headers.get('Sec-Fetch-Mode') or '').lower()
    if dest in {'empty', 'script', 'style', 'image', 'font', 'manifest'}:
        return True
    if mode in {'cors', 'no-cors', 'websocket'}:
        return True
    return False


def _should_rate_limit_request(request) -> bool:
    """Каждое открытие страницы — хит. Пинги, картинки и служебные запросы не считаются."""
    if _is_staff_user(request):
        return False
    if _is_uncounted_path(request):
        return False
    if _is_page_subrequest(request):
        return False
    return True


def should_track_site_visit(request) -> bool:
    if request.method != 'GET':
        return False
    path = (request.path or '/').split('?', 1)[0]
    if path.startswith('/admin/'):
        return False
    if _is_uncounted_path(request) or _is_page_subrequest(request):
        return False
    if (request.headers.get('X-Requested-With') or '').lower() == 'xmlhttprequest':
        return False
    if _is_bot(request):
        return False
    # Администраторы тоже учитываются в статистике заходов на витрину
    return True


def client_ip_for_request(request) -> str | None:
    """IP клиента. X-Real-IP от nginx важнее начала X-Forwarded-For: его можно подделать."""
    candidates = []
    xri = (request.META.get('HTTP_X_REAL_IP') or '').strip()
    if xri:
        candidates.append(xri)
    xff = request.META.get('HTTP_X_FORWARDED_FOR')
    if xff:
        parts = [part.strip() for part in xff.split(',') if part.strip()]
        if parts:
            candidates.append(parts[-1])
    candidates.append((request.META.get('REMOTE_ADDR') or '').strip())

    for raw in candidates:
        if not raw:
            continue
        try:
            validate_ipv46_address(raw)
        except ValidationError:
            continue
        return raw[:45]
    return None


def _active_block_q():
    from django.db.models import Q

    return Q(is_manual=True) | Q(blocked_until__gt=timezone.now())


def is_ip_blocked(ip: str | None) -> bool:
    if not ip:
        return False
    from core.models import BlockedIP

    return BlockedIP.objects.filter(ip_address=ip).filter(_active_block_q()).exists()


def active_blocked_ips() -> set[str]:
    from core.models import BlockedIP

    return set(
        BlockedIP.objects.filter(_active_block_q()).values_list('ip_address', flat=True)
    )


def active_blocked_ip_rows() -> list[dict]:
    """Все действующие блокировки, даже если IP нет в таблице заходов."""
    from core.models import BlockedIP, SiteVisit

    blocks = list(BlockedIP.objects.filter(_active_block_q()).order_by('-created_at'))
    if not blocks:
        return []

    geo_by_ip: dict[str, dict] = {}
    visits = (
        SiteVisit.objects.filter(ip_address__in=[block.ip_address for block in blocks])
        .order_by('-visited_at')
        .values('ip_address', 'geo_country', 'geo_city', 'device')
    )
    for row in visits:
        ip = row.get('ip_address')
        if ip and ip not in geo_by_ip:
            geo_by_ip[ip] = row

    rows = []
    for block in blocks:
        geo = geo_by_ip.get(block.ip_address) or {}
        country = (geo.get('geo_country') or '').strip()
        city = (geo.get('geo_city') or '').strip()
        if country and city:
            place = f'{country}, {city}'
        else:
            place = country or city
        rows.append({
            'ip_address': block.ip_address,
            'blocked_until': block.blocked_until,
            'created_at': block.created_at,
            'is_manual': block.is_manual,
            'geo_place': place,
            'device': geo.get('device') or '',
        })
    return rows


def block_ip_manual(ip: str) -> bool:
    """Кладёт IP в чёрный список, пока его не снимут вручную."""
    ip = (ip or '').strip()
    if not ip:
        return False
    try:
        validate_ipv46_address(ip)
    except ValidationError:
        return False
    from core.models import BlockedIP

    BlockedIP.objects.update_or_create(
        ip_address=ip[:45],
        defaults={
            'blocked_until': timezone.now() + timedelta(days=365 * 100),
            'is_manual': True,
        },
    )
    logger.info('IP %s добавлен в чёрный список', ip)
    return True


def unblock_ip(ip: str) -> bool:
    """Снимает блокировку IP и очищает счётчик rate-limit."""
    if not ip:
        return False
    from core.models import BlockedIP, IPRateHit

    deleted, _ = BlockedIP.objects.filter(ip_address=ip).delete()
    IPRateHit.objects.filter(ip_address=ip).delete()
    if deleted:
        logger.info('IP %s разблокирован вручную', ip)
    return deleted > 0


def _block_ip(ip: str) -> None:
    from core.models import BlockedIP

    existing = BlockedIP.objects.filter(ip_address=ip).first()
    if existing and existing.is_manual:
        return
    BlockedIP.objects.update_or_create(
        ip_address=ip,
        defaults={
            'blocked_until': timezone.now() + BLOCK_DURATION,
            'is_manual': False,
        },
    )
    logger.warning('IP %s заблокирован на 1 час (DDoS-порог)', ip)


def _register_rate_hit_and_maybe_block(ip: str) -> bool:
    """Регистрирует хит. Возвращает True, если IP нужно заблокировать."""
    from core.models import IPRateHit

    limit_hits, window_seconds = get_ddos_rate_limits()
    now = timezone.now()
    cutoff = now - timedelta(seconds=window_seconds)
    IPRateHit.objects.filter(hit_at__lt=now - timedelta(minutes=5)).delete()
    IPRateHit.objects.create(ip_address=ip)
    hits = IPRateHit.objects.filter(ip_address=ip, hit_at__gte=cutoff).count()
    if hits >= limit_hits:
        _block_ip(ip)
        return True
    return False


def device_label_for_user_agent(ua: str) -> str:
    ua_lower = (ua or '').lower()
    if not ua_lower:
        return 'Неизвестно'

    if 'iphone' in ua_lower:
        platform = 'iPhone'
    elif 'ipad' in ua_lower:
        platform = 'iPad'
    elif 'android' in ua_lower:
        platform = 'Android'
    elif 'mobile' in ua_lower:
        platform = 'Телефон'
    elif 'windows' in ua_lower:
        platform = 'Windows'
    elif 'mac os' in ua_lower or 'macintosh' in ua_lower:
        platform = 'macOS'
    elif 'linux' in ua_lower:
        platform = 'Linux'
    else:
        platform = 'ПК'

    if 'yabrowser' in ua_lower:
        browser = 'Яндекс'
    elif 'edg/' in ua_lower or 'edge/' in ua_lower:
        browser = 'Edge'
    elif 'opr/' in ua_lower or 'opera' in ua_lower:
        browser = 'Opera'
    elif 'firefox' in ua_lower:
        browser = 'Firefox'
    elif 'samsungbrowser' in ua_lower:
        browser = 'Samsung Internet'
    elif 'chrome' in ua_lower and 'chromium' not in ua_lower:
        browser = 'Chrome'
    elif 'safari' in ua_lower and 'chrome' not in ua_lower:
        browser = 'Safari'
    else:
        browser = 'Браузер'

    return f'{browser} · {platform}'


def device_label_for_request(request) -> str:
    return device_label_for_user_agent(request.META.get('HTTP_USER_AGENT') or '')


def _touch_authenticated_user_visit(request, when) -> None:
    """Обновляет last_site_visit_at у авторизованного пользователя."""
    user = getattr(request, 'user', None)
    if user is None or not user.is_authenticated:
        return
    from accounts.models import Profile

    Profile.objects.filter(user_id=user.pk).update(last_site_visit_at=when)


def presence_key_for_request(request) -> str:
    """Один открытый браузер. Один аккаунт на телефоне и компьютере — это двое."""
    if not request.session.session_key:
        request.session.save()
    if request.session.session_key:
        return f's:{request.session.session_key}'[:64]
    raw = '|'.join(
        [
            request.META.get('REMOTE_ADDR') or '',
            request.META.get('HTTP_USER_AGENT') or '',
        ]
    )
    return 'h:' + hashlib.sha256(raw.encode('utf-8', errors='ignore')).hexdigest()[:40]


def touch_site_presence(request) -> None:
    """Пока вкладка витрины открыта, держит браузер в счётчике «сейчас на сайте»."""
    try:
        if _is_bot(request):
            return
        from django.db import IntegrityError

        from core.models import SitePresence

        key = presence_key_for_request(request)
        if not key:
            return
        ip = client_ip_for_request(request)
        if ip and ip in stats_excluded_ips():
            SitePresence.objects.filter(presence_key=key).delete()
            return
        now = timezone.now()
        updated = SitePresence.objects.filter(presence_key=key).update(last_seen_at=now, ip_address=ip)
        if not updated:
            try:
                SitePresence.objects.create(presence_key=key, ip_address=ip, last_seen_at=now)
            except IntegrityError:
                SitePresence.objects.filter(presence_key=key).update(last_seen_at=now, ip_address=ip)
        SitePresence.objects.filter(last_seen_at__lt=now - timedelta(minutes=2)).delete()
        _touch_open_visit_clock(request, now)
    except Exception:
        logger.exception('Не удалось обновить присутствие на сайте')


def _touch_open_visit_clock(request, now) -> None:
    """Пока вкладка открыта, двигает конец захода. Так человек попадает в «посетители»."""
    from core.models import SiteVisit

    key = visitor_key_for_request(request)
    ip = client_ip_for_request(request)
    if ip and ip in stats_excluded_ips():
        return

    fresh_since = now - timedelta(minutes=FREEZE_MINUTES)
    visit = None
    # Тот же заход, только если человек был на сайте меньше 5 минут назад.
    # Иначе возвращение — новый заход и снова может стать посетителем.
    if ip:
        visit = (
            SiteVisit.objects.filter(ip_address=ip, last_hit_at__gt=fresh_since)
            .order_by('-last_hit_at')
            .only('id')
            .first()
        )
    if visit is None:
        same_person = SiteVisit.objects.filter(visitor_key=key, last_hit_at__gt=fresh_since)
        if ip:
            same_person = same_person.filter(ip_address__isnull=True)
        visit = same_person.order_by('-last_hit_at').only('id').first()
    if visit is None:
        SiteVisit.objects.create(
            visitor_key=key,
            ip_address=ip,
            path='/',
            device=device_label_for_request(request),
            hit_count=1,
        )
        return
    SiteVisit.objects.filter(pk=visit.pk).update(last_hit_at=now)


def record_site_visit(request) -> None:
    """Один заход, пока с этого IP есть активность. Пауза больше 5 минут начинает новый."""
    try:
        if not should_track_site_visit(request):
            return

        from core.models import SiteVisit

        ip = client_ip_for_request(request)
        if ip and is_ip_blocked(ip):
            return

        now = timezone.now()
        freeze_since = now - timedelta(minutes=FREEZE_MINUTES)
        path = (request.path or '/')[:300]
        key = visitor_key_for_request(request)
        device = device_label_for_request(request)

        with transaction.atomic():
            open_visit = None
            if ip:
                open_visit = (
                    SiteVisit.objects.select_for_update()
                    .filter(ip_address=ip, last_hit_at__gt=freeze_since)
                    .order_by('-last_hit_at')
                    .first()
                )
            else:
                open_visit = (
                    SiteVisit.objects.select_for_update()
                    .filter(visitor_key=key, last_hit_at__gt=freeze_since)
                    .order_by('-last_hit_at')
                    .first()
                )

            if open_visit is not None:
                SiteVisit.objects.filter(pk=open_visit.pk).update(
                    hit_count=F('hit_count') + 1,
                    last_hit_at=now,
                    path=path,
                )
                _touch_authenticated_user_visit(request, now)
                return

            geo = lookup_ip_geo(ip) if ip else {}
            SiteVisit.objects.create(
                path=path,
                visitor_key=key,
                ip_address=ip,
                device=device,
                hit_count=1,
                geo_country=geo.get('geo_country', ''),
                geo_region=geo.get('geo_region', ''),
                geo_city=geo.get('geo_city', ''),
            )
            _touch_authenticated_user_visit(request, now)
    except Exception:
        logger.exception('Не удалось записать заход на сайт')


def visitor_key_for_request(request) -> str:
    if getattr(request, 'user', None) is not None and request.user.is_authenticated:
        return f'u:{request.user.pk}'
    if not request.session.session_key:
        request.session.save()
    if request.session.session_key:
        return f's:{request.session.session_key}'
    raw = '|'.join(
        [
            request.META.get('REMOTE_ADDR') or '',
            request.META.get('HTTP_USER_AGENT') or '',
        ]
    )
    return 'h:' + hashlib.sha256(raw.encode('utf-8', errors='ignore')).hexdigest()[:40]


def record_product_view(request, product) -> None:
    """Пишет просмотр карточки. Ошибки не ломают страницу товара."""
    try:
        if product is None or not getattr(product, 'pk', None):
            return
        if _is_bot(request):
            return
        if _is_staff_user(request):
            return

        from core.models import ProductPageView

        key = visitor_key_for_request(request)
        ProductPageView.objects.create(
            product_id=product.pk,
            visitor_key=key,
            ip_address=client_ip_for_request(request),
        )
    except Exception:
        logger.exception('Не удалось записать просмотр product_id=%s', getattr(product, 'pk', None))


SEARCH_STATS_DAYS = 7
SEARCH_QUERY_MAX_LEN = 200


def normalize_search_query(raw: str) -> str:
    text = ' '.join((raw or '').split())
    return text.casefold()[:SEARCH_QUERY_MAX_LEN]


def prune_old_search_queries() -> int:
    """Удаляет только записи старше 7 дней."""
    from core.models import SearchQueryLog

    cutoff = timezone.now() - timedelta(days=SEARCH_STATS_DAYS)
    deleted, _ = SearchQueryLog.objects.filter(created_at__lt=cutoff).delete()
    return deleted


def record_search_query(request, raw: str) -> None:
    """Пишет поисковый запрос с витрины. Ошибки не ломают поиск."""
    try:
        query = ' '.join((raw or '').split())[:SEARCH_QUERY_MAX_LEN]
        if not query:
            return
        if _is_bot(request):
            return
        if _is_staff_user(request):
            return

        from core.models import SearchQueryLog

        prune_old_search_queries()
        SearchQueryLog.objects.create(
            query=query,
            query_norm=normalize_search_query(query),
        )
    except Exception:
        logger.exception('Не удалось записать поисковый запрос')
