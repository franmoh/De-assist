"""Public "get your price" box on the landing page. No account needed; limited per IP."""
from datetime import datetime

from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from core import ratelimit
from . import geo
from .models import Airport, Booking, Location, Package


@require_GET
def suggest(request):
    if ratelimit.hit('quote_suggest', request):
        return JsonResponse({'ok': False, 'results': []}, status=429)
    try:
        places = geo.search_places(request.GET.get('q', '')[:200])
    except geo.LookupUnavailable:
        return JsonResponse({'ok': False, 'results': []})
    return JsonResponse({'ok': True, 'results': places})


def _pickup_value(date, time):
    """'YYYY-MM-DDTHH:MM' for the booking form, or '' if missing, malformed or in the past."""
    try:
        when = datetime.strptime(f'{date}T{time}', '%Y-%m-%dT%H:%M')
    except ValueError:
        return ''
    if timezone.make_aware(when) <= timezone.now():
        return ''
    return when.strftime('%Y-%m-%dT%H:%M')


def _prices(distance_km):
    """Trip price for each package: fare, HST and service fee (no meals or extras)."""
    order = {'essential': 0, 'luxury': 1, 'premium': 2}
    rows = []
    for package in sorted(Package.objects.all(), key=lambda p: order.get(p.tier, 99)):
        trip = Booking(selected_package=package, distance_km=distance_km)
        rows.append({'package': package, 'total': trip.subtotal + trip.hst_amount + trip.service_fee})
    return rows


@require_POST
def quote(request):
    from .views import _resolve_distance

    def reply(**context):
        return render(request, 'booking/_quote_result.html', context)

    airport_id = request.POST.get('airport', '')
    address = request.POST.get('address', '').strip()[:250]
    airport = Airport.objects.filter(id=airport_id).first() if airport_id.isdigit() else None
    if airport is None or not address:
        return reply(error='Choose your airport and enter your drop-off address.')
    if ratelimit.hit('quote', request):
        return reply(error=ratelimit.MESSAGE)

    point = geo.parse_coords(request.POST.get('lat'), request.POST.get('lon'))
    distance_km, _minutes, _matched, stage = _resolve_distance(
        airport, address, '', point, approximate=request.POST.get('approx') == '1')
    if stage == 'not_found':
        return reply(error="We couldn't find that address in New Brunswick. Pick it from the suggestions.")
    if stage != 'ok':
        return reply(error="We couldn't reach the mapping service. Please try again in a moment.")

    # Remembered so the booking form is already filled in after sign-in.
    city = next((loc for loc in Location.objects.all() if loc.city.lower() in address.lower()), None)
    request.session['quote'] = {
        'airport': airport.id,
        'address': address,
        'lat': str(point[0]) if point else '',
        'lon': str(point[1]) if point else '',
        'destination': city.id if city else None,
        'pickup': _pickup_value(request.POST.get('date', ''), request.POST.get('time', '')),
    }
    return reply(distance_km=distance_km, rows=_prices(distance_km))
