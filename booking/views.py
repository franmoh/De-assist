from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.contrib import messages
from django.utils import timezone
from django.utils.timezone import localtime

import uuid
import json
import urllib.request
import urllib.parse
import requests as http_requests
from datetime import datetime
from django.conf import settings
from .models import Booking, Booking_History, Package, Location, Airport
from users.models import Profile


def _geocode(query):
    """Return (lat, lon) via Nominatim, or None."""
    url = (
        'https://nominatim.openstreetmap.org/search?'
        + urllib.parse.urlencode({'q': query, 'format': 'json', 'limit': 1})
    )
    req = urllib.request.Request(url, headers={'User-Agent': 'DeAssist-BookingApp/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read())
        if data:
            return float(data[0]['lat']), float(data[0]['lon'])
    except Exception:
        pass
    return None


def _ors_driving(origin_coords, dest_coords):
    """
    Call OpenRouteService Directions API.
    Returns (distance_km, duration_min) or (None, None).
    ORS expects coordinates as longitude,latitude.
    """
    api_key = getattr(settings, 'OPENROUTESERVICE_API_KEY', '')
    if not api_key:
        return None, None

    olat, olon = origin_coords
    dlat, dlon = dest_coords
    try:
        resp = http_requests.get(
            'https://api.openrouteservice.org/v2/directions/driving-car',
            params={'start': f"{olon},{olat}", 'end': f"{dlon},{dlat}"},
            headers={
                'Authorization': api_key,
                'Accept': 'application/json, application/geo+json',
            },
            timeout=8,
        )
        resp.raise_for_status()
        seg = resp.json()['features'][0]['properties']['segments'][0]
        return round(seg['distance'] / 1000, 1), round(seg['duration'] / 60)
    except Exception:
        return None, None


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

    packages  = Package.objects.all().order_by('price')
    locations = Location.objects.all()
    airports  = Airport.objects.all()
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
        package_id     = request.POST.get('package')
        destination_id = request.POST.get('destination')
        airport_id     = request.POST.get('pickup_airport')
        country        = request.POST.get('country_of_origin', '').strip()
        pickup_dt      = request.POST.get('pickup_date_n_time', '').strip()
        dropoff_addr   = request.POST.get('dropoff_address', '').strip()

        errors = []
        if not all([package_id, destination_id, airport_id, country, pickup_dt]):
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

        if not errors:
            try:
                package     = Package.objects.get(id=package_id)
                destination = Location.objects.get(id=destination_id)
                airport     = Airport.objects.get(id=airport_id)
            except (Package.DoesNotExist, Location.DoesNotExist, Airport.DoesNotExist):
                errors.append('Invalid selection. Please try again.')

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
                    'dropoff_address':    'Drop-off Address',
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
                    'dropoff_address':    dropoff_addr,
                }
                def _fmt(field, val):
                    if field == 'selected_package':
                        return f"{val.name} (${val.price})"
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

                # Update existing Pending booking
                edit_booking.selected_package    = package
                edit_booking.country_of_origin   = country
                edit_booking.destination         = destination
                edit_booking.pickup_airport      = airport
                edit_booking.pickup_date_n_time  = pickup_dt
                edit_booking.num_adults          = num_adults
                edit_booking.num_children        = num_children
                edit_booking.num_infants         = num_infants
                edit_booking.dropoff_address     = dropoff_addr
                edit_booking._changed_by = request.user
                edit_booking.save()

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
                    dropoff_address=dropoff_addr,
                    booking_status='Pending',
                )
                Booking_History.objects.create(
                    booking=booking_obj,
                    status='Pending',
                )
                messages.success(request, 'Booking submitted! We will confirm it shortly.')
                from core.emails import send_booking_submitted
                send_booking_submitted(booking_obj)
            return redirect('Profile')

        for error in errors:
            messages.error(request, error)

    # Pre-select package passed via ?package=<id> from the home page
    preselected_package_id = request.GET.get('package', '')
    context = {
        'packages':  packages,
        'locations': locations,
        'airports':  airports,
        'active_booking': active_booking,
        'edit_booking': edit_booking,
        'profile': profile,
        'preselected_package_id': preselected_package_id,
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

    # Enrich the address with destination city so short inputs like "511 Lisgar St" resolve
    if destination_city:
        enriched_address = f"{address}, {destination_city}, Canada"
    else:
        enriched_address = f"{address}, Canada"

    try:
        airport = Airport.objects.select_related('province_code').get(id=airport_id)
        airport_query = f"{airport.airports_name} Canada"

        airport_coords = _geocode(airport_query)
        dest_coords    = _geocode(enriched_address)

        if not airport_coords or not dest_coords:
            return render(request, 'booking/_distance_result.html', {'status': 'not_found'})

        distance_km, duration_min = _ors_driving(airport_coords, dest_coords)
        if distance_km is None:
            return render(request, 'booking/_distance_result.html', {'status': 'no_key'})

        return render(request, 'booking/_distance_result.html', {
            'status': 'ok',
            'distance_km':  distance_km,
            'duration_min': duration_min,
            'origin':       airport.airports_name,
            'destination':  enriched_address,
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
