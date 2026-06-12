from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages

from .models import Appointment
from booking.models import Booking


def appointment(request):
    return render(request, "appointment/appointment.html")


@login_required(login_url='/login/')
def agent_dashboard(request):
    # Only users who have an Agent profile may access this
    try:
        agent = request.user.agent
    except Exception:
        messages.error(request, 'Access denied. Agent account required.')
        return redirect('index')

    _appt_qs = Appointment.objects.filter(agent=agent).select_related(
        'appointment__user',
        'appointment__selected_package',
        'appointment__destination',
        'appointment__pickup_airport',
        'appointment__payment',
    )

    # Active: Requested (awaiting approval) + Confirmed (approved, not yet completed)
    my_appointments = _appt_qs.filter(
        appointment_status__in=['Requested', 'Confirmed']
    ).order_by('-confirmation_time')

    # Past: Completed
    past_appointments = _appt_qs.filter(
        appointment_status='Completed'
    ).order_by('-appointment_completion_time')

    # Available: Confirmed bookings with no Appointment yet
    assigned_booking_ids = Appointment.objects.values_list('appointment_id', flat=True)
    available_bookings = Booking.objects.filter(
        booking_status='Confirmed'
    ).exclude(
        id__in=assigned_booking_ids
    ).select_related(
        'user', 'selected_package', 'destination', 'pickup_airport'
    ).order_by('-created_at')

    context = {
        'agent':             agent,
        'my_appointments':   my_appointments,
        'past_appointments': past_appointments,
        'available_bookings': available_bookings,
    }
    return render(request, 'appointment/agent_dashboard.html', context)