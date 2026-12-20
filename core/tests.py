from django.contrib.auth import get_user_model
from django.contrib.sessions.middleware import SessionMiddleware
from django.test import RequestFactory, TestCase
from django.utils import timezone
from datetime import timedelta

from analytics.stats import count_online_now, format_stay, live_stat_cards, visit_engagement
from core.analytics import record_site_visit, touch_site_presence
from core.models import SitePresence, SiteSettings, SiteVisit


def _browser_request(user):
    request = RequestFactory().get(
        '/',
        HTTP_USER_AGENT='Mozilla/5.0 (compatible; ublegko-test)',
    )
    SessionMiddleware(lambda req: None).process_request(request)
    request.session.save()
    request.user = user
    return request


class OnlinePresenceTests(TestCase):
    def test_same_account_on_phone_and_computer_counts_as_two(self):
        user = get_user_model().objects.create_user('visitor', password='secret')
        touch_site_presence(_browser_request(user))
        touch_site_presence(_browser_request(user))
        self.assertEqual(count_online_now(), 2)

    def test_same_browser_stays_one(self):
        user = get_user_model().objects.create_user('solo', password='secret')
        request = _browser_request(user)
        touch_site_presence(request)
        touch_site_presence(request)
        self.assertEqual(count_online_now(), 1)

    def test_closed_page_drops_out(self):
        SitePresence.objects.create(
            presence_key='s:old',
            last_seen_at=timezone.now() - timedelta(seconds=10),
        )
        self.assertEqual(count_online_now(), 0)


class VisitEngagementTests(TestCase):
    def test_format_stay_switches_to_minutes_after_a_minute(self):
        self.assertEqual(format_stay(42), '42 сек')
        self.assertEqual(format_stay(60), '1 мин')
        self.assertEqual(format_stay(90), '1,5 мин')

    def test_short_stay_is_bounce_and_long_stay_is_visitor(self):
        now = timezone.now()
        short = SiteVisit.objects.create(visitor_key='s:short')
        long = SiteVisit.objects.create(visitor_key='s:long')
        SiteVisit.objects.filter(pk=short.pk).update(
            visited_at=now - timedelta(seconds=4),
            last_hit_at=now - timedelta(seconds=1),
        )
        SiteVisit.objects.filter(pk=long.pk).update(
            visited_at=now - timedelta(seconds=40),
            last_hit_at=now,
        )
        stats = visit_engagement(SiteVisit.objects.all())
        self.assertEqual(stats['bounces'], 1)
        self.assertEqual(stats['visitors'], 1)
        self.assertEqual(stats['avg_time_label'], '40 сек')

    def test_settings_threshold_moves_short_stays_to_bounces(self):
        SiteSettings.load()
        SiteSettings.objects.filter(pk=1).update(stats_visitor_seconds=30)
        now = timezone.now()
        short = SiteVisit.objects.create(visitor_key='s:twenty')
        long = SiteVisit.objects.create(visitor_key='s:forty')
        SiteVisit.objects.filter(pk=short.pk).update(
            visited_at=now - timedelta(seconds=20),
            last_hit_at=now,
        )
        SiteVisit.objects.filter(pk=long.pk).update(
            visited_at=now - timedelta(seconds=40),
            last_hit_at=now,
        )
        stats = visit_engagement(SiteVisit.objects.all())
        self.assertEqual(stats['bounces'], 1)
        self.assertEqual(stats['visitors'], 1)
        self.assertEqual(stats['avg_time_label'], '40 сек')

    def test_average_is_only_people_who_stayed(self):
        now = timezone.now()
        stays = (60, 120, 240, 360, 480, 3)
        for index, seconds in enumerate(stays):
            visit = SiteVisit.objects.create(visitor_key=f's:avg-{index}')
            SiteVisit.objects.filter(pk=visit.pk).update(
                visited_at=now - timedelta(seconds=seconds),
                last_hit_at=now,
            )
        stats = visit_engagement(SiteVisit.objects.all())
        self.assertEqual(stats['visitors'], 5)
        self.assertEqual(stats['bounces'], 1)
        self.assertEqual(stats['avg_time_label'], '4,2 мин')

    def test_listed_ip_is_left_out_of_the_numbers(self):
        SiteSettings.load()
        SiteSettings.objects.filter(pk=1).update(stats_excluded_ips='203.0.113.8')
        now = timezone.now()
        hidden = SiteVisit.objects.create(visitor_key='s:hidden', ip_address='203.0.113.8')
        shown = SiteVisit.objects.create(visitor_key='s:shown', ip_address='203.0.113.9')
        SiteVisit.objects.filter(pk__in=[hidden.pk, shown.pk]).update(
            visited_at=now - timedelta(seconds=30),
            last_hit_at=now,
        )
        SitePresence.objects.create(presence_key='s:hidden', ip_address='203.0.113.8', last_seen_at=now)
        SitePresence.objects.create(presence_key='s:shown', ip_address='203.0.113.9', last_seen_at=now)
        cards = live_stat_cards(RequestFactory().get('/', {'period': 'today'}))
        self.assertEqual(cards['total_site_visits'], 1)
        self.assertEqual(cards['bounces'], 0)
        self.assertEqual(cards['engaged_visitors'], 1)
        self.assertEqual(cards['online_now'], 1)

    def test_visit_without_ip_stays_in_stats_when_list_is_filled(self):
        SiteSettings.load()
        SiteSettings.objects.filter(pk=1).update(stats_excluded_ips='203.0.113.8')
        now = timezone.now()
        blank = SiteVisit.objects.create(visitor_key='s:blank', ip_address=None)
        SiteVisit.objects.filter(pk=blank.pk).update(
            visited_at=now - timedelta(seconds=30),
            last_hit_at=now,
        )
        cards = live_stat_cards(RequestFactory().get('/', {'period': 'today'}))
        self.assertEqual(cards['total_site_visits'], 1)
        self.assertEqual(cards['engaged_visitors'], 1)

    def test_phone_visit_is_not_hidden_behind_excluded_home_ip(self):
        user = get_user_model().objects.create_user('owner', password='secret')
        SiteSettings.load()
        SiteSettings.objects.filter(pk=1).update(stats_excluded_ips='203.0.113.8')
        now = timezone.now()
        home = SiteVisit.objects.create(
            visitor_key=f'u:{user.pk}',
            ip_address='203.0.113.8',
        )
        SiteVisit.objects.filter(pk=home.pk).update(visited_at=now, last_hit_at=now)
        request = _browser_request(user)
        request.META['REMOTE_ADDR'] = '203.0.113.9'
        record_site_visit(request)
        phone = SiteVisit.objects.get(ip_address='203.0.113.9')
        SiteVisit.objects.filter(pk=phone.pk).update(
            visited_at=now - timedelta(seconds=20),
            last_hit_at=now,
        )
        cards = live_stat_cards(RequestFactory().get('/', {'period': 'today'}))
        self.assertEqual(cards['total_site_visits'], 1)
        self.assertEqual(cards['engaged_visitors'], 1)
        self.assertEqual(SiteVisit.objects.get(pk=home.pk).hit_count, 1)

    def test_return_after_five_minutes_is_a_new_visitor(self):
        now = timezone.now()
        first = SiteVisit.objects.create(visitor_key='s:return', ip_address='203.0.113.20')
        SiteVisit.objects.filter(pk=first.pk).update(
            visited_at=now - timedelta(minutes=20),
            last_hit_at=now - timedelta(minutes=20) + timedelta(seconds=3),
        )
        request = _browser_request(get_user_model().objects.create_user('back', password='secret'))
        request.META['REMOTE_ADDR'] = '203.0.113.20'
        record_site_visit(request)
        self.assertEqual(SiteVisit.objects.filter(ip_address='203.0.113.20').count(), 2)
        second = SiteVisit.objects.exclude(pk=first.pk).get(ip_address='203.0.113.20')
        SiteVisit.objects.filter(pk=second.pk).update(
            visited_at=now - timedelta(seconds=15),
            last_hit_at=now,
        )
        cards = live_stat_cards(RequestFactory().get('/', {'period': 'today'}))
        self.assertEqual(cards['total_site_visits'], 2)
        self.assertEqual(cards['bounces'], 1)
        self.assertEqual(cards['engaged_visitors'], 1)

    def test_open_tab_extends_the_visit(self):
        user = get_user_model().objects.create_user('reader', password='secret')
        request = _browser_request(user)
        record_site_visit(request)
        SiteVisit.objects.update(last_hit_at=timezone.now() - timedelta(seconds=5))
        touch_site_presence(request)
        visit = SiteVisit.objects.get()
        self.assertLess((timezone.now() - visit.last_hit_at).total_seconds(), 2)

    def test_late_mobile_ping_still_grows_the_visit(self):
        user = get_user_model().objects.create_user('phone', password='secret')
        request = _browser_request(user)
        record_site_visit(request)
        past = timezone.now() - timedelta(seconds=40)
        SiteVisit.objects.update(visited_at=past, last_hit_at=past)
        touch_site_presence(request)
        touch_site_presence(request)
        visit = SiteVisit.objects.get()
        self.assertGreaterEqual((visit.last_hit_at - visit.visited_at).total_seconds(), 10)

    def test_live_cards_follow_the_open_period(self):
        now = timezone.now()
        visit = SiteVisit.objects.create(visitor_key='s:live')
        SiteVisit.objects.filter(pk=visit.pk).update(
            visited_at=now - timedelta(seconds=20),
            last_hit_at=now,
        )
        request = RequestFactory().get('/admin/analytics/sitestatistics/', {'period': 'today'})
        cards = live_stat_cards(request)
        self.assertEqual(cards['total_site_visits'], 1)
        self.assertEqual(cards['engaged_visitors'], 1)
        self.assertEqual(cards['bounces'], 0)
        self.assertTrue(cards['avg_time_label'])
