from .models import Location
from unittest import mock

import requests
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from . import geo
from .models import Airport


class FakeResp:
    def __init__(self, payload=None, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f'HTTP {self.status_code}', response=self)

    def json(self):
        return self.payload


PHOTON_OK = {'features': [
    {'properties': {'housenumber': '100', 'street': 'Main St', 'city': 'Moncton', 'state': 'New Brunswick', 'postcode': 'E1C 1B9'},
     'geometry': {'coordinates': [-64.7782, 46.0878]}},
    {'properties': {'street': 'Main St', 'city': 'Halifax', 'state': 'Nova Scotia'},       # outside NB
     'geometry': {'coordinates': [-63.57, 44.65]}},
]}
NOMINATIM_OK = [{'lat': '46.0878', 'lon': '-64.7782', 'name': '', 'display_name': 'x',
                 'address': {'house_number': '100', 'road': 'Main St', 'city': 'Moncton',
                             'state': 'New Brunswick', 'postcode': 'E1C 1B9'}}]
OSRM_OK = {'routes': [{'distance': 9900, 'duration': 900}]}


def router(table):
    """requests.Session.get stand-in: first matching URL fragment wins; an Exception is raised."""
    def get(url, **kw):
        for fragment, answer in table:
            if fragment in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        raise AssertionError(f'unexpected request to {url}')
    return get


@mock.patch('booking.geo.time.sleep', lambda s: None)
class GeoProviderTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_search_keeps_only_new_brunswick(self):
        with mock.patch.object(geo._session, 'get', router([('photon', FakeResp(PHOTON_OK))])):
            places = geo.search_places('100 main st moncton')
        self.assertEqual([p['label'] for p in places], ['100 Main St, Moncton, New Brunswick, E1C 1B9'])

    def test_search_falls_back_when_photon_is_down(self):
        table = [('photon', FakeResp(status=503)), ('nominatim', FakeResp(NOMINATIM_OK))]
        with mock.patch.object(geo._session, 'get', router(table)):
            places = geo.search_places('100 main st moncton')
        self.assertEqual(len(places), 1)
        self.assertAlmostEqual(places[0]['lat'], 46.0878)

    def test_search_retries_a_transient_failure(self):
        calls = {'n': 0}

        def flaky(url, **kw):
            calls['n'] += 1
            return FakeResp(status=502) if calls['n'] == 1 else FakeResp(PHOTON_OK)
        with mock.patch.object(geo._session, 'get', flaky):
            self.assertEqual(len(geo.search_places('main st moncton')), 1)
        self.assertEqual(calls['n'], 2)

    def test_everything_down_raises_unavailable_but_no_match_is_empty(self):
        down = router([('photon', requests.ConnectionError()), ('nominatim', requests.Timeout())])
        with mock.patch.object(geo._session, 'get', down):
            with self.assertRaises(geo.LookupUnavailable):
                geo.search_places('100 main st moncton')
        cache.clear()
        empty = router([('photon', FakeResp({'features': []})), ('nominatim', FakeResp([]))])
        with mock.patch.object(geo._session, 'get', empty):
            self.assertEqual(geo.search_places('zzzzzz nowhere'), [])

    def test_routing_falls_back_to_second_server(self):
        table = [('router.project-osrm.org', FakeResp(status=500)), ('routing.openstreetmap.de', FakeResp(OSRM_OK))]
        with mock.patch.object(geo._session, 'get', router(table)):
            self.assertEqual(geo.driving_distance((46.1122, -64.6786), (46.0878, -64.7782)), (9.9, 15))

    def test_routing_rejects_a_route_shorter_than_the_straight_line(self):
        bogus = {'routes': [{'distance': 1000, 'duration': 60}]}               # 1 km for a ~9 km trip
        table = [('router.project-osrm.org', FakeResp(bogus)), ('routing.openstreetmap.de', FakeResp(OSRM_OK))]
        with mock.patch.object(geo._session, 'get', router(table)):
            km, _ = geo.driving_distance((46.1122, -64.6786), (46.0878, -64.7782))
        self.assertEqual(km, 9.9)

    def test_distance_token_is_bound_to_airport_and_address(self):
        token = geo.make_distance_token(5, '100 Main St, Moncton', 9.9, 15)
        self.assertEqual(geo.read_distance_token(token, 5, '100  main st, moncton'), 9.9)   # case/space-insensitive
        self.assertIsNone(geo.read_distance_token(token, 2, '100 Main St, Moncton'))        # other airport
        self.assertIsNone(geo.read_distance_token(token, 5, '9 Other Rd, Moncton'))         # other address
        self.assertIsNone(geo.read_distance_token(token + 'x', 5, '100 Main St, Moncton'))  # tampered


@mock.patch('booking.geo.time.sleep', lambda s: None)
class LookupEndpointTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('t@example.com', 't@example.com', 'x')
        self.client.force_login(self.user)
        self.airport = Airport.objects.get(airports_code='YQM')

    def test_suggest_endpoint(self):
        with mock.patch.object(geo._session, 'get', router([('photon', FakeResp(PHOTON_OK))])):
            data = self.client.get(reverse('address_suggest'), {'q': '100 main st moncton'}).json()
        self.assertTrue(data['ok'])
        self.assertEqual(len(data['results']), 1)

    def test_suggest_reports_unavailable_instead_of_pretending_no_match(self):
        down = router([('photon', requests.ConnectionError()), ('nominatim', requests.ConnectionError())])
        with mock.patch.object(geo._session, 'get', down):
            data = self.client.get(reverse('address_suggest'), {'q': '100 main st moncton'}).json()
        self.assertFalse(data['ok'])

    def test_distance_for_a_picked_address_uses_fixed_airport_position_and_issues_a_token(self):
        with mock.patch.object(geo._session, 'get', router([('router.project-osrm.org', FakeResp(OSRM_OK))])):
            html = self.client.get(reverse('distance_check'), {
                'pickup_airport': self.airport.id, 'dropoff_address': '100 Main St, Moncton, New Brunswick',
                'destination_city': 'Moncton', 'dropoff_lat': '46.0878', 'dropoff_lon': '-64.7782'}).content.decode()
        self.assertIn('data-km="9.9"', html)
        self.assertIn('data-token="', html)

    def test_distance_for_typed_text_geocodes_inside_new_brunswick_and_shows_the_match(self):
        table = [('photon', FakeResp(PHOTON_OK)), ('router.project-osrm.org', FakeResp(OSRM_OK))]
        with mock.patch.object(geo._session, 'get', router(table)):
            html = self.client.get(reverse('distance_check'), {
                'pickup_airport': self.airport.id, 'dropoff_address': '100 main st', 'destination_city': 'Moncton'}).content.decode()
        self.assertIn('data-km="9.9"', html)
        self.assertIn('Located at', html)

    def test_unknown_address_says_not_found(self):
        empty = router([('photon', FakeResp({'features': []})), ('nominatim', FakeResp([]))])
        with mock.patch.object(geo._session, 'get', empty):
            html = self.client.get(reverse('distance_check'), {
                'pickup_airport': self.airport.id, 'dropoff_address': 'zzzz nowhere', 'destination_city': 'Moncton'}).content.decode()
        self.assertIn("couldn't find that address", html)

    def test_provider_outage_offers_a_retry(self):
        down = router([('photon', requests.ConnectionError()), ('nominatim', requests.ConnectionError())])
        with mock.patch.object(geo._session, 'get', down):
            html = self.client.get(reverse('distance_check'), {
                'pickup_airport': self.airport.id, 'dropoff_address': '100 main st', 'destination_city': 'Moncton'}).content.decode()
        self.assertIn('Try again', html)


@mock.patch('booking.geo.time.sleep', lambda s: None)
class AddressAccuracyTests(TestCase):
    def setUp(self):
        cache.clear()

    def _photon(self, *houses):
        return FakeResp({'features': [
            {'properties': {'housenumber': h, 'street': 'Mountain Road', 'city': 'Moncton', 'state': 'New Brunswick;Nouveau-Brunswick'},
             'geometry': {'coordinates': [-64.8, 46.1]}} for h in houses]})

    def test_exact_street_number_wins_over_a_fuzzy_neighbour(self):
        with mock.patch.object(geo._session, 'get', router([('photon', self._photon('1234', '123'))])):
            place = geo.geocode_address('123 Mountain Rd', 'Moncton')
        self.assertTrue(place['label'].startswith('123 '))
        self.assertFalse(place['approximate'])

    def test_a_missing_street_number_is_flagged_not_silently_accepted(self):
        with mock.patch.object(geo._session, 'get', router([('photon', self._photon('1234'))])):
            place = geo.geocode_address('123 Mountain Rd', 'Moncton')
        self.assertTrue(place['approximate'])

    def test_labels_show_plain_new_brunswick(self):
        with mock.patch.object(geo._session, 'get', router([('photon', self._photon('5'))])):
            place = geo.geocode_address('5 Mountain Rd', 'Moncton')
        self.assertEqual(place['label'], '5 Mountain Road, Moncton, New Brunswick')


class SubmitUsesSignedDistanceTests(TestCase):
    def test_submit_time_distance_needs_no_lookup_when_the_token_is_valid(self):
        from . import views
        airport = Airport.objects.get(airports_code='YSJ')
        token = geo.make_distance_token(airport.id, '1 Market Square, Saint John', 25.8, 33)
        with mock.patch.object(geo._session, 'get', side_effect=AssertionError('no network lookup expected')):
            km = views._server_computed_distance_km(airport, '1 Market Square, Saint John', 'Saint John', None, token)
            self.assertEqual(str(km), '25.8')
            # a token for a different address is ignored, so a tampered form cannot lower the price
            with mock.patch('booking.geo.time.sleep', lambda s: None):
                self.assertIsNone(views._server_computed_distance_km(airport, 'Another Rd, Saint John', 'Saint John', None, token))


class MinimumFareTests(TestCase):
    def _booking(self, tier, km, meals=()):
        from datetime import timedelta
        from decimal import Decimal
        from django.utils import timezone
        from .models import Booking, Package, Location, Service
        u = User.objects.create_user(f'm{tier}{km}@example.com', f'm{tier}{km}@example.com', 'x')
        b = Booking.objects.create(
            selected_package=Package.objects.get(tier=tier), user=u, country_of_origin='N',
            destination=Location.objects.first(), pickup_airport=Airport.objects.first(),
            pickup_date_n_time=timezone.now() + timedelta(days=9), distance_km=Decimal(km))
        if meals:
            b.selected_services.set(Service.objects.filter(category='meal', name__in=meals))
        return b

    def test_a_very_short_trip_pays_the_packages_minimum_base_fare(self):
        from decimal import Decimal as D
        expected = {'essential': (D('20.00'), D('3.00'), D('2.00'), D('25.00')),
                    'luxury':    (D('22.00'), D('3.30'), D('2.20'), D('27.50')),
                    'premium':   (D('24.00'), D('3.60'), D('2.40'), D('30.00'))}
        for tier, want in expected.items():
            b = self._booking(tier, '1.0')
            self.assertEqual((b.subtotal, b.hst_amount, b.service_fee, b.total_price), want, tier)
            self.assertTrue(b.minimum_fare_applied)

    def test_longer_trips_are_unaffected_and_meals_add_on_top(self):
        from decimal import Decimal as D
        b = self._booking('essential', '100')
        self.assertEqual(b.total_price, D('225.00'))
        self.assertFalse(b.minimum_fare_applied)
        self.assertEqual(self._booking('essential', '1', meals=('Jollof Rice',)).total_price, D('41.50'))   # 25 + 15 + 1.50

    def test_advertised_from_price_is_the_minimum_fare(self):
        from .models import Package
        self.assertEqual({p.tier: p.advertised_from for p in Package.objects.all()}, {'essential': 25, 'luxury': 28, 'premium': 30})


@mock.patch('booking.geo.time.sleep', lambda s: None)
class UnmappedHouseNumberTests(TestCase):
    """OpenStreetMap often knows the street but not the house number — we must still find the street."""

    def setUp(self):
        cache.clear()

    @staticmethod
    def _photon(*feats):
        return FakeResp({'features': [
            {'properties': dict({'state': 'New Brunswick'}, **f), 'geometry': {'coordinates': [-66.6, 45.95]}} for f in feats]})

    def test_street_only_result_is_offered_as_an_approximate_address(self):
        street = {'name': 'Crocket Street', 'osm_key': 'highway', 'city': 'Fredericton', 'postcode': 'E3A 5X4'}
        def photon(url, **kw):
            q = kw['params']['q']
            return self._photon(street) if '113' not in q else self._photon({'housenumber': '113', 'street': 'Jaffrey Street', 'city': 'Fredericton'})
        with mock.patch.object(geo._session, 'get', photon):
            places = geo.search_places('113 crocket st in Fredericton')
        self.assertEqual(places[0]['label'], '113 Crocket Street, Fredericton, New Brunswick, E3A 5X4')
        self.assertTrue(places[0]['approximate'])
        self.assertNotIn('Jaffrey', ' '.join(p['label'] for p in places))        # wrong street never offered

    def test_locality_the_map_does_not_know_is_dropped_and_the_street_still_found(self):
        def photon(url, **kw):
            q = kw['params']['q']
            if 'Penniac' in q:
                return self._photon()
            return self._photon({'name': 'Inspiration Lane', 'osm_key': 'highway', 'city': 'Saint Marys Parish'})
        with mock.patch.object(geo._session, 'get', photon), mock.patch.object(geo, '_search_nominatim', lambda q, n: []):
            places = geo.search_places('99 Inspiration Ln, Penniac, Fredericton')
        self.assertTrue(places[0]['label'].startswith('99 Inspiration Lane'))
        self.assertTrue(places[0]['approximate'])

    def test_a_neighbouring_house_number_on_the_same_street_is_used_as_approximate(self):
        feats = self._photon({'housenumber': '1234', 'street': 'Mountain Road', 'city': 'Moncton'})
        with mock.patch.object(geo._session, 'get', router([('photon', feats)])):
            places = geo.search_places('123 Mountain Rd Moncton')
        self.assertEqual(places[0]['label'], '123 Mountain Road, Moncton, New Brunswick')
        self.assertTrue(places[0]['approximate'])

    def test_exact_number_is_not_approximate(self):
        feats = self._photon({'housenumber': '123', 'street': 'Mountain Road', 'city': 'Moncton'}, {'housenumber': '1234', 'street': 'Mountain Road', 'city': 'Moncton'})
        with mock.patch.object(geo._session, 'get', router([('photon', feats)])):
            places = geo.search_places('123 Mountain Rd Moncton')
        self.assertFalse(places[0]['approximate'])
        self.assertTrue(places[0]['label'].startswith('123 Mountain Road'))

    def test_abbreviations_are_expanded(self):
        self.assertEqual(geo._normalize_query('113 crocket st in Fredericton'), '113 crocket Street, Fredericton')
        self.assertEqual(geo._normalize_query('99 Inspiration Ln, Penniac'), '99 Inspiration Lane, Penniac')
        self.assertEqual(geo._normalize_query('St John Regional Hospital'), 'St John Regional Hospital')


def geonb_candidates(*rows):
    return FakeResp({'candidates': [
        {'score': score, 'location': {'x': -66.58, 'y': 46.05},
         'attributes': {'Addr_type': kind, 'AddNum': num, 'StPreType': 'Rue', 'StName': name, 'StType': sttype, 'City': city}}
        for kind, num, name, sttype, city, score in rows]})


@mock.patch('booking.geo.time.sleep', lambda s: None)
class GeoNBTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_official_civic_address_is_used_first_and_shown_in_english(self):
        answer = geonb_candidates(('PointAddress', '113', 'CROCKET', 'Street', 'Fredericton', 98))
        with mock.patch.object(geo._session, 'get', router([('geonb.snb.ca', answer)])):   # any other provider would fail the test
            places = geo.search_places('113 crocket st, Fredericton')
        self.assertEqual(places[0]['label'], '113 Crocket Street, Fredericton, New Brunswick')
        self.assertFalse(places[0]['approximate'])

    def test_ramps_and_other_streets_are_ignored(self):
        answer = geonb_candidates(('StreetName', '', 'MOUNTAIN', 'Ramp', 'Moncton', 90),
                                  ('PointAddress', '123', 'JAFFREY', 'Street', 'Moncton', 98),
                                  ('StreetAddress', '123', 'MOUNTAIN', 'Road', 'Moncton', 98))
        with mock.patch.object(geo._session, 'get', router([('geonb.snb.ca', answer)])):
            places = geo.search_places('123 Mountain Rd Moncton')
        self.assertEqual([p['label'] for p in places], ['123 Mountain Road, Moncton, New Brunswick'])

    def test_half_typed_address_uses_suggestions(self):
        def get(url, params=None, **kw):
            if url.endswith('/suggest'):
                return FakeResp({'suggestions': [{'text': '99 Inspiration Lane, Penniac, NB', 'magicKey': 'k'}]})
            if params.get('magicKey') == 'k':
                return geonb_candidates(('PointAddress', '99', 'INSPIRATION ', 'Lane', 'Penniac', 98))
            return geonb_candidates()
        with mock.patch.object(geo._session, 'get', get):
            places = geo.search_places('99 Insp')
        self.assertEqual(places[0]['label'], '99 Inspiration Lane, Penniac, New Brunswick')

    def test_falls_back_to_other_providers_when_geonb_is_down(self):
        table = [('geonb.snb.ca', requests.ConnectionError()), ('photon', FakeResp(PHOTON_OK))]
        with mock.patch.object(geo._session, 'get', router(table)):
            self.assertEqual(len(geo.search_places('100 main st moncton')), 1)

    def test_landmark_searches_ask_other_providers_first(self):
        with mock.patch.object(geo._session, 'get', router([('photon', FakeResp(PHOTON_OK))])):
            self.assertEqual(len(geo.search_places('Champlain Place Dieppe')), 1)


class LandingQuoteTests(TestCase):
    def setUp(self):
        from .models import Airport, Package
        self.airport = Airport.objects.create(airports_name='Fredericton', airports_code='YFC',
                                              province_code=Location.objects.create(city='Fredericton', province='NB'))
        for tier in ('essential', 'luxury', 'premium'):
            Package.objects.get_or_create(tier=tier, defaults={'name': tier.title()})

    def ask(self, **extra):
        data = dict({'airport': self.airport.id, 'address': '10 Main St, Fredericton', 'lat': '45.9', 'lon': '-66.6',
                     'date': '2099-05-01', 'time': '14:30'}, **extra)
        with mock.patch('booking.views._resolve_distance', return_value=(20, 25, (None, False), 'ok')):
            return self.client.post('/booking/quote/', data, secure=True)

    def test_visitor_sees_a_price_for_each_package_without_an_account(self):
        reply = self.ask()
        # 20 km at $1.80 / $2.00 / $2.20, plus 15% HST and the 10% service fee
        for total in ('45.00', '50.00', '55.00'):
            self.assertContains(reply, total)
        self.assertEqual(self.client.session['quote']['pickup'], '2099-05-01T14:30')

    def test_past_time_is_not_carried_over(self):
        self.ask(date='2001-01-01')
        self.assertEqual(self.client.session['quote']['pickup'], '')

    def test_quote_is_limited_per_ip(self):
        for _ in range(10):
            self.ask()
        self.assertContains(self.ask(), 'Please wait 10 minutes')

    def test_quote_fills_in_the_booking_form_after_sign_in(self):
        self.ask()
        User.objects.create_user('q@example.com', 'q@example.com', 'Right-Pass1!')
        login = self.client.post('/login/', {'email': 'q@example.com', 'password': 'Right-Pass1!'},
                                 HTTP_HX_REQUEST='true', secure=True)
        self.assertEqual(login['HX-Redirect'], '/booking/')
        page = self.client.get('/booking/', secure=True)
        self.assertContains(page, 'value="10 Main St, Fredericton"')
        self.assertContains(page, 'value="2099-05-01T14:30"')

    def test_landing_page_shows_the_price_box(self):
        page = self.client.get('/', secure=True)
        self.assertContains(page, 'Get your price')
        self.assertContains(page, 'Book now')
