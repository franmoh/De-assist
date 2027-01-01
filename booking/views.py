from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.contrib import messages
from django.utils import timezone
from django.utils.timezone import localtime

import hashlib
import json
import time
import logging
import math
import uuid
import urllib.parse
import requests as http_requests
from datetime import datetime
from django.conf import settings
from django.core.cache import cache
from core import ratelimit
from . import geo
from .models import MIN_SUBTOTALS as models_min_subtotals
from .models import Booking, Booking_History, Package, Location, Airport, Service
from users.models import Profile


logger = logging.getLogger(__name__)

_parse_coords = geo.parse_coords


def _resolve_distance(airport, dropoff_addr, destination_city, dropoff_coords=None, token=None, approximate=False):
    """
    Distance from an airport to a drop-off address.

    Returns (distance_km, duration_min, matched_label, stage); stage is 'ok',
    'not_found' (we could not place the address inside New Brunswick) or
    'unavailable' (every mapping provider failed — retrying may work).

    A valid signed `token` (issued by the live preview for this exact airport + address)
    is trusted as-is, so submitting a booking never depends on a second round of lookups.
    """
    km = geo.read_distance_token(token, airport.id, dropoff_addr)
    if km is not None:
        return km, None, (None, False), 'ok'
    try:
        matched = None
        approx = bool(approximate)
        point = dropoff_coords
        if point is None:
            place = geo.geocode_address(dropoff_addr, destination_city)
            if place is None:
                return None, None, None, 'not_found'
            point, matched, approx = (place['lat'], place['lon']), place['label'], place.get('approximate', False)
        origin = geo.airport_position(airport)
        if origin is None:
            return None, None, None, 'unavailable'
        distance_km, duration_min = geo.driving_distance(origin, point)
        return distance_km, duration_min, (matched, approx), 'ok'
    except geo.LookupUnavailable:
        return None, None, None, 'unavailable'


def _server_computed_distance_km(airport, dropoff_addr, destination_city, dropoff_coords=None, token=None):
    """Authoritative distance for pricing — a Decimal km value, or None if it can't be resolved."""
    if not dropoff_addr:
        return None
    distance_km, _m, _info, _stage = _resolve_distance(airport, dropoff_addr, destination_city, dropoff_coords, token)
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
                request.POST.get('distance_token'),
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
                request.session.pop('quote', None)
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
    # A trip priced on the landing page fills in a new booking.
    prefill = None
    if request.method == 'GET' and not edit_booking:
        prefill = request.session.get('quote')

    context = {
        'prefill':            prefill,
        'packages':           packages,
        'locations':          locations,
        'airports':           airports,
        'comp_services':      comp_services,
        'meal_services':      meal_services,
        'city_tour_services': city_tour_services,
        'accommodation_services': accommodation_services,
        'active_booking':     active_booking,
        'edit_booking':       edit_booking,
        'min_subtotals_json': json.dumps({k: float(x) for k, x in models_min_subtotals.items()}),
        'profile':            profile,
        'preselected_package_id': preselected_package_id,
        'posted_service_ids':     request.POST.getlist('services'),
    }
    return render(request, 'booking/booking.html', context)


@login_required(login_url='/login/')
def address_suggest(request):
    """JSON autocomplete for the drop-off address (providers, caching and NB filtering in geo.py)."""
    # Cheap per-user throttle: 90 searches a minute is far beyond real typing.
    bucket = f'suggest-rate:{request.user.pk}:{int(time.time() // 60)}'
    count = cache.get(bucket, 0) + 1
    cache.set(bucket, count, 90)
    if count > 90:
        return JsonResponse({'ok': False, 'results': [], 'error': 'rate'}, status=429)
    try:
        places = geo.search_places(request.GET.get('q', '')[:200])
    except geo.LookupUnavailable:
        return JsonResponse({'ok': False, 'results': []})
    return JsonResponse({'ok': True, 'results': places})


@login_required(login_url='/login/')
def distance_check(request):
    """HTMX: return distance snippet from a selected airport to a drop-off address."""
    airport_id       = request.GET.get('pickup_airport', '').strip()
    address          = request.GET.get('dropoff_address', '').strip()[:250]
    destination_city = request.GET.get('destination_city', '').strip()

    if not airport_id or not address:
        return HttpResponse('')

    try:
        airport = Airport.objects.select_related('province_code').get(id=airport_id)
    except (Airport.DoesNotExist, ValueError):
        return HttpResponse('')
    if ratelimit.hit('distance', request):
        return render(request, 'booking/_distance_result.html', {'status': 'limited'})
    try:
        distance_km, duration_min, matched, stage = _resolve_distance(
            airport, address, destination_city,
            _parse_coords(request.GET.get('dropoff_lat'), request.GET.get('dropoff_lon')),
            approximate=request.GET.get('dropoff_approx') == '1',
        )
    except Exception:
        logger.exception('Distance lookup crashed')
        stage = 'unavailable'

    if stage == 'not_found':
        return render(request, 'booking/_distance_result.html', {'status': 'not_found'})
    if stage != 'ok':
        return render(request, 'booking/_distance_result.html', {'status': 'error'})

    return render(request, 'booking/_distance_result.html', {
        'status': 'ok',
        'distance_km':  distance_km,
        'duration_min': duration_min,
        'origin':       airport.airports_name,
        'destination':  address,
        'matched':      matched[0],
        'approximate':  matched[1],
        'token':        geo.make_distance_token(airport.id, address, distance_km, duration_min),
    })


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
