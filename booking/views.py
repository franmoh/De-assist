from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.contrib import messages
from django.utils import timezone
from django.utils.timezone import localtime

import hashlib
import logging
import math
import uuid
import urllib.parse
import requests as http_requests
from datetime import datetime
from django.conf import settings
from django.core.cache import cache
from .models import Booking, Booking_History, Package, Location, Airport, Service
from users.models import Profile


logger = logging.getLogger(__name__)

# Looked-up places and routes almost never change, so remember them. This keeps us
# well inside the free public servers' fair-use limits (Nominatim: 1 request/second,
# OSRM demo server: shared) and makes repeat lookups instant.
GEOCODE_CACHE_SECONDS = 60 * 60 * 24 * 30
ROUTE_CACHE_SECONDS = 60 * 60 * 24 * 7

# New Brunswick (service area): lat_min, lon_min, lat_max, lon_max
NB_BBOX = (44.5, -69.1, 48.1, -63.7)

# Nominatim's usage policy asks for an identifying User-Agent with a contact.
HTTP_HEADERS = {'User-Agent': 'DeAssist-BookingApp/1.0 (support@deassist.ca)'}


def _cache_key(prefix, text):
    return f"{prefix}:{hashlib.sha1(text.encode('utf-8')).hexdigest()}"


def _parse_coords(lat, lon):
    """(lat, lon) floats if both parse and fall inside New Brunswick, else None.
    Used for coordinates sent back by the browser's address autocomplete."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    lat_min, lon_min, lat_max, lon_max = NB_BBOX
    if lat_min <= lat <= lat_max and lon_min <= lon <= lon_max:
        return lat, lon
    return None


def _geocode(query):
    """Return (lat, lon) via Nominatim (OpenStreetMap), no API key required."""
    normalized = ' '.join(query.lower().split())
    key = _cache_key('geocode', normalized)
    cached = cache.get(key)
    if cached:
        return cached
    try:
        resp = http_requests.get(
            'https://nominatim.openstreetmap.org/search',
            params={'q': query, 'format': 'json', 'limit': 1, 'countrycodes': 'ca'},
            headers=HTTP_HEADERS,
            timeout=6,
        )
        resp.raise_for_status()
        data = resp.json()
        if data:
            coords = (float(data[0]['lat']), float(data[0]['lon']))
            cache.set(key, coords, GEOCODE_CACHE_SECONDS)
            return coords
        logger.warning('Geocode: Nominatim returned no match (query length %d)', len(query))
    except Exception as exc:
        status = getattr(getattr(exc, 'response', None), 'status_code', None)
        logger.warning('Geocode: Nominatim request failed (%s%s): %s',
                       type(exc).__name__, f', HTTP {status}' if status else '', exc)
    return None


def _osrm_driving(origin_coords, dest_coords):
    """
    Calculate driving distance/duration via OSRM public server — no API key needed.
    Returns (distance_km, duration_min) or (None, None).
    OSRM expects coordinates as longitude,latitude.
    """
    olat, olon = origin_coords
    dlat, dlon = dest_coords
    # Rounded to 4 decimals (~11 m) so near-identical lookups share a cache entry.
    key = _cache_key('osrm', f"{olat:.4f},{olon:.4f};{dlat:.4f},{dlon:.4f}")
    cached = cache.get(key)
    if cached:
        return cached
    coords = f"{olon},{olat};{dlon},{dlat}"
    try:
        resp = http_requests.get(
            f'https://router.project-osrm.org/route/v1/driving/{coords}',
            params={'overview': 'false'},
            headers=HTTP_HEADERS,
            timeout=8,
        )
        resp.raise_for_status()
        routes = resp.json().get('routes', [])
        if not routes:
            logger.warning('Routing: OSRM found no driving route between the two points')
            return None, None
        route = routes[0]
        result = (round(route['distance'] / 1000, 1), round(route['duration'] / 60))
        cache.set(key, result, ROUTE_CACHE_SECONDS)
        return result
    except Exception as exc:
        status = getattr(getattr(exc, 'response', None), 'status_code', None)
        logger.warning('Routing: OSRM request failed (%s%s): %s',
                       type(exc).__name__, f', HTTP {status}' if status else '', exc)
        return None, None


def _enrich_address(dropoff_addr, destination_city):
    """Add the destination city and country for geocoding — but not a second time
    when the address (e.g. picked from the autocomplete) already contains it."""
    addr = dropoff_addr
    if destination_city and destination_city.lower() not in addr.lower():
        addr = f"{addr}, {destination_city}"
    return f"{addr}, Canada"


def _route_distance_duration(airport, dropoff_addr, destination_city, dropoff_coords=None):
    """
    Shared geocode + OSRM lookup — used both for the live HTMX distance preview
    and (authoritatively) when a booking is actually submitted, so the two never
    drift apart.

    dropoff_coords: (lat, lon) the autocomplete already resolved for the address the
    user picked. When present it is used directly, skipping a second, less reliable
    text lookup of the same address.

    Returns (distance_km, duration_min, enriched_address, stage) where stage is
    'ok', 'geocode_failed', or 'osrm_failed' (distance_km/duration_min are None
    for either failure stage).
    """
    enriched_address = _enrich_address(dropoff_addr, destination_city)
    airport_coords = _geocode(f"{airport.airports_name} Canada")
    dest_coords    = dropoff_coords or _geocode(enriched_address)
    if not airport_coords or not dest_coords:
        return None, None, enriched_address, 'geocode_failed'
    distance_km, duration_min = _osrm_driving(airport_coords, dest_coords)
    if distance_km is None:
        return None, None, enriched_address, 'osrm_failed'
    return distance_km, duration_min, enriched_address, 'ok'


def _server_computed_distance_km(airport, dropoff_addr, destination_city, dropoff_coords=None):
    """
    Authoritative distance for pricing — never trust a client-submitted distance_km.
    Returns a Decimal km value, or None if it can't be resolved (missing/invalid
    address, geocoding/OSRM unavailable).
    """
    if not dropoff_addr:
        return None
    distance_km, _duration_min, _addr, _stage = _route_distance_duration(
        airport, dropoff_addr, destination_city, dropoff_coords
    )
    if distance_km is None:
        return None
    from decimal import Decimal
    return Decimal(str(distance_km))


@login_required(login_url='/login/')
def booking(request):
    # Only clients may book — block staff, admins and agents
    if request.user.is_staff or request.user.is_superuser:
        messages.error(request, 'Booking is available for clients only.')
        return redirect('queue')
    try:
        _ = request.user.agent
        messages.error(request, 'Booking is available for clients only.')
        return redirect('agent_dashboard')
    except Exception:
        pass

    packages  = Package.objects.all()
    locations = Location.objects.all()
    airports  = Airport.objects.all()
    from booking.models import Service
    comp_services = Service.objects.filter(category__in=['complementary', 'adhoc', 'tbd'], is_active=True)
    meal_services = Service.objects.filter(category='meal', is_active=True)
    city_tour_services = Service.objects.filter(category='city_tour', is_active=True)
    accommodation_services = Service.objects.filter(category='accommodation', is_active=True)
    profile, _ = Profile.objects.get_or_create(user=request.user)

    # ── Edit mode: ?edit=<booking_id> ────────────────────────────────────────
    edit_id = request.GET.get('edit') or request.POST.get('edit_id')
    edit_booking = None
    if edit_id:
        edit_booking = Booking.objects.filter(
            id=edit_id,
            user=request.user,
            booking_status='Pending',       # only Pending bookings are editable
        ).first()
        if not edit_booking:
            messages.error(request, 'That booking cannot be edited.')
            return redirect('Profile')
        # Block edit if payment proof has already been submitted
        if edit_booking.payment and edit_booking.payment.user_confirmed_payment:
            messages.error(request, 'Booking cannot be edited after payment has been submitted.')
            return redirect('Profile')

    # ── Prevent new booking while a Pending or Confirmed booking exists ──────────
    active_booking = None
    if not edit_booking:
        active_booking = Booking.objects.filter(
            user=request.user,
            booking_status__in=['Pending', 'Confirmed']
        ).first()

    if request.method == 'POST':
        package_id       = request.POST.get('package')
        destination_id   = request.POST.get('destination')
        airport_id       = request.POST.get('pickup_airport')
        # No longer collected on the form — carry over the existing value on edit,
        # otherwise fall back to the client's profile country.
        country          = (edit_booking.country_of_origin if edit_booking else '') or profile.country or ''
        pickup_dt        = request.POST.get('pickup_date_n_time', '').strip()
        dropoff_addr     = request.POST.get('dropoff_address', '').strip()
        vehicle_override  = request.POST.get('vehicle_override', '').strip() or None
        accommodation_type = request.POST.get('accommodation_type', 'none')
        add_meal           = request.POST.get('add_meal') == '1'
        add_city_tour      = request.POST.get('add_city_tour') == '1'
        selected_service_ids = request.POST.getlist('services')
        destination_city     = request.POST.get('destination_city', '').strip()

        VALID_VEHICLES = {'Sedan', 'Hatchback', 'SUV (5-seater)', 'SUV (7-seater)', 'Van'}
        if vehicle_override and vehicle_override not in VALID_VEHICLES:
            vehicle_override = None

        errors = []
        if not all([package_id, destination_id, airport_id, pickup_dt]):
            errors.append('All fields are required.')

        try:
            num_adults   = int(request.POST.get('num_adults', 1))
            num_children = int(request.POST.get('num_children', 0))
            num_infants  = int(request.POST.get('num_infants', 0))
            if num_adults < 0 or num_children < 0 or num_infants < 0:
                raise ValueError
            if num_adults + num_children + num_infants == 0:
                errors.append('At least one passenger is required.')
        except (ValueError, TypeError):
            errors.append('Passenger counts must be valid numbers.')
            num_adults, num_children, num_infants = 1, 0, 0

        try:
            luggage_small  = max(0, int(request.POST.get('luggage_small',  0)))
            luggage_medium = max(0, int(request.POST.get('luggage_medium', 0)))
            luggage_large  = max(0, int(request.POST.get('luggage_large',  0)))
            luggage_jumbo  = max(0, int(request.POST.get('luggage_jumbo',  0)))
        except (ValueError, TypeError):
            luggage_small = luggage_medium = luggage_large = luggage_jumbo = 0

        if not errors:
            try:
                package     = Package.objects.get(id=package_id)
                destination = Location.objects.get(id=destination_id)
                airport     = Airport.objects.get(id=airport_id)
            except (Package.DoesNotExist, Location.DoesNotExist, Airport.DoesNotExist):
                errors.append('Invalid selection. Please try again.')

        # Executive includes every complementary service, so the client never picks them:
        # add them all here regardless of what the form sent.
        if not errors and package.tier == 'premium':
            every_comp = Service.objects.filter(
                category__in=['complementary', 'adhoc', 'tbd'], is_active=True,
            ).values_list('id', flat=True)
            selected_service_ids = sorted(set(selected_service_ids) | {str(i) for i in every_comp})

        # Complementary-service limit is a UI convenience client-side (checkboxes get
        # disabled once the limit is hit) but that never re-validates services that were
        # already selected before an edit — e.g. picked under a higher tier, then the
        # package gets changed down. Enforce the cap authoritatively here.
        if not errors and package.comp_limit is not None:
            comp_selected_count = Service.objects.filter(
                id__in=selected_service_ids,
                category__in=['complementary', 'adhoc', 'tbd'],
            ).count()
            if comp_selected_count > package.comp_limit:
                errors.append(
                    f'{package.name} allows up to {package.comp_limit} complementary '
                    f'service{"s" if package.comp_limit != 1 else ""} — you have '
                    f'{comp_selected_count} selected. Please remove some before submitting.'
                )

        # Distance drives pricing — never trust the client-submitted value.
        # Recompute it server-side the same way the live preview does.
        if not errors:
            distance_km = _server_computed_distance_km(
                airport, dropoff_addr, destination_city or destination.city,
                _parse_coords(request.POST.get('dropoff_lat'), request.POST.get('dropoff_lon')),
            )
            if distance_km is None:
                errors.append(
                    'We couldn\'t verify the distance for that drop-off address. '
                    'Please check it and try again.'
                )

        if not errors:
            if edit_booking:
                # Detect per-field changes before saving
                FIELD_LABELS = {
                    'selected_package':   'Package',
                    'country_of_origin':  'Country of Origin',
                    'destination':        'Destination',
                    'pickup_airport':     'Pickup Airport',
                    'pickup_date_n_time': 'Pickup Date & Time',
                    'num_adults':         'Adults',
                    'num_children':       'Children',
                    'num_infants':        'Infants',
                    'luggage_small':      'Small Luggage',
                    'luggage_medium':     'Medium Luggage',
                    'luggage_large':      'Large Luggage',
                    'luggage_jumbo':      'Jumbo Luggage',
                    'dropoff_address':    'Drop-off Address',
                    'vehicle_override':   'Vehicle',
                }
                new_values = {
                    'selected_package':   package,
                    'country_of_origin':  country,
                    'destination':        destination,
                    'pickup_airport':     airport,
                    'pickup_date_n_time': pickup_dt,
                    'num_adults':         num_adults,
                    'num_children':       num_children,
                    'num_infants':        num_infants,
                    'luggage_small':      luggage_small,
                    'luggage_medium':     luggage_medium,
                    'luggage_large':      luggage_large,
                    'luggage_jumbo':      luggage_jumbo,
                    'dropoff_address':    dropoff_addr,
                    'vehicle_override':   vehicle_override,
                }
                def _fmt(field, val):
                    if field == 'selected_package':
                        return val.name
                    if field != 'pickup_date_n_time':
                        return str(val)
                    # Timezone-aware datetime object from the DB
                    if hasattr(val, 'strftime'):
                        return localtime(val).strftime('%Y-%m-%d · %H:%M')
                    # Raw POST string e.g. "2026-06-12T10:53"
                    try:
                        cleaned = str(val).replace('T', ' ').split('+')[0].split('.')[0].strip()
                        return datetime.strptime(cleaned, '%Y-%m-%d %H:%M:%S').strftime('%Y-%m-%d · %H:%M')
                    except ValueError:
                        try:
                            return datetime.strptime(str(val).replace('T', ' '), '%Y-%m-%d %H:%M').strftime('%Y-%m-%d · %H:%M')
                        except ValueError:
                            return str(val)

                diffs = []
                for field, label in FIELD_LABELS.items():
                    old_val = getattr(edit_booking, field)
                    new_val = new_values[field]
                    if _fmt(field, old_val) != _fmt(field, new_val):
                        diffs.append((label, _fmt(field, old_val), _fmt(field, new_val)))

                # Capture the price before any field mutation so the diff reflects
                # exactly what staff approved previously vs. what this edit now costs.
                old_total_price = edit_booking.total_price

                # Update existing Pending booking
                edit_booking.selected_package    = package
                edit_booking.country_of_origin   = country
                edit_booking.destination         = destination
                edit_booking.pickup_airport      = airport
                edit_booking.pickup_date_n_time  = pickup_dt
                edit_booking.num_adults          = num_adults
                edit_booking.num_children        = num_children
                edit_booking.num_infants         = num_infants
                edit_booking.luggage_small       = luggage_small
                edit_booking.luggage_medium      = luggage_medium
                edit_booking.luggage_large       = luggage_large
                edit_booking.luggage_jumbo       = luggage_jumbo
                edit_booking.dropoff_address     = dropoff_addr
                edit_booking.distance_km         = distance_km
                edit_booking.vehicle_override    = vehicle_override
                edit_booking.accommodation_type  = accommodation_type
                edit_booking.add_meal            = add_meal
                edit_booking.add_city_tour       = add_city_tour
                edit_booking._changed_by = request.user
                edit_booking.save()
                edit_booking.selected_services.set(selected_service_ids)

                # Price line — computed fresh now that the package/distance/etc. are saved.
                # Always shown alongside any other change so staff can see the cost impact
                # (or confirm there was none) of every edit, not just ones that moved the price.
                new_total_price = edit_booking.total_price
                if diffs and old_total_price != new_total_price:
                    diffs.append(('Total Price', f'${old_total_price}', f'${new_total_price}'))
                elif diffs:
                    diffs.append(('Total Price', f'${old_total_price}', f'${new_total_price} (no change)'))

                session = uuid.uuid4()
                for label, old_val, new_val in diffs:
                    Booking_History.objects.create(
                        booking=edit_booking,
                        status='Edited',
                        changed_by=request.user,
                        field_name=label,
                        old_value=old_val,
                        new_value=new_val,
                        edit_session=session,
                    )
                messages.success(request, 'Booking updated successfully.')
            else:
                booking_obj = Booking.objects.create(
                    user=request.user,
                    selected_package=package,
                    country_of_origin=country,
                    destination=destination,
                    pickup_airport=airport,
                    pickup_date_n_time=pickup_dt,
                    num_adults=num_adults,
                    num_children=num_children,
                    num_infants=num_infants,
                    luggage_small=luggage_small,
                    luggage_medium=luggage_medium,
                    luggage_large=luggage_large,
                    luggage_jumbo=luggage_jumbo,
                    dropoff_address=dropoff_addr,
                    distance_km=distance_km,
                    vehicle_override=vehicle_override,
                    accommodation_type=accommodation_type,
                    add_meal=add_meal,
                    add_city_tour=add_city_tour,
                    booking_status='Pending',
                )
                booking_obj.selected_services.set(selected_service_ids)
                Booking_History.objects.create(
                    booking=booking_obj,
                    status='Pending',
                )
                messages.success(request, 'Booking submitted! We will confirm it shortly.')
                from core.emails import send_booking_submitted, send_new_booking_admin_notice
                send_booking_submitted(booking_obj)
                send_new_booking_admin_notice(booking_obj)
            return redirect('Profile')

        for error in errors:
            messages.error(request, error)

    # Pre-select package passed via ?package=<id> from the home page
    preselected_package_id = request.GET.get('package', '')
    context = {
        'packages':           packages,
        'locations':          locations,
        'airports':           airports,
        'comp_services':      comp_services,
        'meal_services':      meal_services,
        'city_tour_services': city_tour_services,
        'accommodation_services': accommodation_services,
        'active_booking':     active_booking,
        'edit_booking':       edit_booking,
        'profile':            profile,
        'preselected_package_id': preselected_package_id,
        'posted_service_ids':     request.POST.getlist('services'),
    }
    return render(request, 'booking/booking.html', context)


@login_required(login_url='/login/')
def distance_check(request):
    """HTMX: return distance snippet from a selected airport to a drop-off address."""
    airport_id       = request.GET.get('pickup_airport', '').strip()
    address          = request.GET.get('dropoff_address', '').strip()
    destination_city = request.GET.get('destination_city', '').strip()

    if not airport_id or not address:
        return HttpResponse('')

    try:
        airport = Airport.objects.select_related('province_code').get(id=airport_id)
        distance_km, duration_min, enriched_address, stage = _route_distance_duration(
            airport, address, destination_city,
            _parse_coords(request.GET.get('dropoff_lat'), request.GET.get('dropoff_lon')),
        )

        if stage == 'geocode_failed':
            return render(request, 'booking/_distance_result.html', {'status': 'not_found'})
        if stage == 'osrm_failed':
            return render(request, 'booking/_distance_result.html', {'status': 'error'})

        return render(request, 'booking/_distance_result.html', {
            'status': 'ok',
            'distance_km':  distance_km,
            'duration_min': duration_min,
            'origin':       airport.airports_name,
            # Show the address as the user typed/selected it (already complete
            # with city/province/postal from the autocomplete) rather than the
            # geocoding-only `enriched_address`, which re-appends the destination
            # city + "Canada" and made this line unreadably long/duplicated.
            'destination':  address,
        })
    except Airport.DoesNotExist:
        return HttpResponse('')
    except Exception:
        return render(request, 'booking/_distance_result.html', {'status': 'error'})


@login_required(login_url='/login/')
def cancel_booking(request, booking_id):
    if request.method != 'POST':
        return redirect('Profile')

    booking_obj = get_object_or_404(Booking, id=booking_id, user=request.user)

    if not request.POST.get('confirmed'):
        messages.error(request, 'Please confirm the cancellation.')
        return redirect('Profile')

    # Only require refund email if client has already submitted payment proof
    payment_submitted = False
    try:
        payment_submitted = booking_obj.payment and booking_obj.payment.user_confirmed_payment
    except Exception:
        pass

    refund_interac = request.POST.get('refund_interac', '').strip()
    if payment_submitted and not refund_interac:
        messages.error(request, 'A refund Interac email is required to cancel.')
        return redirect('Profile')

    if booking_obj.booking_status not in ['Completed', 'Cancelled']:
        booking_obj.booking_status = 'Cancelled'
        booking_obj._changed_by = request.user
        booking_obj.save()

        # Store refund details on the payment record if applicable
        try:
            payment = booking_obj.payment
            if refund_interac:
                payment.refund_interac = refund_interac
                payment.refund_status = 'Requested'
            payment.save()
        except Exception:
            pass

        messages.success(request, 'Your booking has been cancelled.')
    else:
        messages.error(request, 'This booking cannot be cancelled.')

    return redirect('Profile')
