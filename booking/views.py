from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone

from .models import Booking, Booking_History, Package, Location, Airport
from users.models import Profile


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

        errors = []
        if not all([package_id, destination_id, airport_id, country, pickup_dt]):
            errors.append('All fields are required.')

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
                }
                new_values = {
                    'selected_package':   package,
                    'country_of_origin':  country,
                    'destination':        destination,
                    'pickup_airport':     airport,
                    'pickup_date_n_time': pickup_dt,
                }
                diffs = []
                for field, label in FIELD_LABELS.items():
                    old_val = getattr(edit_booking, field)
                    new_val = new_values[field]
                    if str(old_val) != str(new_val):
                        diffs.append((label, str(old_val), str(new_val)))

                # Update existing Pending booking
                edit_booking.selected_package    = package
                edit_booking.country_of_origin   = country
                edit_booking.destination         = destination
                edit_booking.pickup_airport      = airport
                edit_booking.pickup_date_n_time  = pickup_dt
                edit_booking._changed_by = request.user
                edit_booking.save()

                for label, old_val, new_val in diffs:
                    Booking_History.objects.create(
                        booking=edit_booking,
                        status='Edited',
                        changed_by=request.user,
                        field_name=label,
                        old_value=old_val,
                        new_value=new_val,
                    )
                if not diffs:
                    # No fields changed — still record a minimal edit entry
                    Booking_History.objects.create(
                        booking=edit_booking,
                        status='Edited',
                        changed_by=request.user,
                        field_name='(no changes)',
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
                    booking_status='Pending',
                )
                Booking_History.objects.create(
                    booking=booking_obj,
                    status='Pending',
                )
                messages.success(request, 'Booking submitted! We will confirm it shortly.')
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
def cancel_booking(request, booking_id):
    booking_obj = get_object_or_404(Booking, id=booking_id, user=request.user)

    if booking_obj.booking_status not in ['Completed', 'Cancelled']:
        booking_obj.booking_status = 'Cancelled'
        booking_obj._changed_by = request.user
        booking_obj.save()   # signal handles Booking_History creation
        messages.success(request, 'Your booking has been cancelled.')
    else:
        messages.error(request, 'This booking cannot be cancelled.')

    return redirect('Profile')
