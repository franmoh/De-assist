from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.utils import timezone
from datetime import timedelta
from decimal import Decimal

from .models import Appointment
from booking.models import Booking


PERIOD_DAYS = {
    'daily':     1,
    'weekly':    7,
    'biweekly':  14,
    'monthly':   30,
    'yearly':    365,
}

def _period_start(period):
    days = PERIOD_DAYS.get(period, 7)
    return timezone.now() - timedelta(days=days)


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

    # Total earnings: 35% of total_price for each completed appointment
    from decimal import Decimal
    total_earnings = sum(
        appt.appointment.agent_earnings for appt in past_appointments
    )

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
        'total_earnings':    total_earnings,
    }
    return render(request, 'appointment/agent_dashboard.html', context)


@login_required(login_url='/login/')
def agent_payouts(request):
    try:
        agent = request.user.agent
    except Exception:
        messages.error(request, 'Access denied. Agent account required.')
        return redirect('index')

    period = request.GET.get('period', 'biweekly')
    if period not in PERIOD_DAYS:
        period = 'weekly'
    since = _period_start(period)

    completed = Appointment.objects.filter(
        agent=agent,
        appointment_status='Completed',
        appointment_completion_time__gte=since,
    ).select_related(
        'appointment__user',
        'appointment__selected_package',
        'appointment__destination',
        'appointment__pickup_airport',
    ).order_by('-appointment_completion_time')

    rows = []
    total_vehicle_surcharge = Decimal('0')
    total_hst = Decimal('0')
    total_revenue = Decimal('0')
    total_earnings = Decimal('0')

    for appt in completed:
        b = appt.appointment
        rows.append({
            'appt':     appt,
            'booking':  b,
            'surcharge':   b.vehicle_surcharge,
            'hst':         b.hst_amount,
            'total':       b.total_price,
            'earnings':    b.agent_earnings,
            'completed_at': appt.appointment_completion_time,
        })
        total_vehicle_surcharge += b.vehicle_surcharge
        total_hst               += b.hst_amount
        total_revenue           += b.total_price
        total_earnings          += b.agent_earnings

    filter_periods = [
        ('daily', 'Daily'), ('weekly', 'Weekly'), ('biweekly', 'Bi-weekly'),
        ('monthly', 'Monthly'), ('yearly', 'Yearly'),
    ]
    context = {
        'agent':                   agent,
        'rows':                    rows,
        'period':                  period,
        'filter_periods':          filter_periods,
        'total_vehicle_surcharge': total_vehicle_surcharge,
        'total_hst':               total_hst,
        'total_revenue':           total_revenue,
        'total_earnings':          total_earnings,
    }
    return render(request, 'appointment/payouts.html', context)