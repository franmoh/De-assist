"""
Central email sending module for De'Assist.
All outgoing emails are defined here and called from views.
"""
from django.core.mail import send_mail
from django.conf import settings
from datetime import datetime


def _fmt_dt(value):
    """Format a pickup datetime that may be a string or a datetime object."""
    if hasattr(value, 'strftime'):
        return value.strftime('%b %d, %Y at %I:%M %p')
    try:
        # datetime-local strings: "2026-06-30T13:58" or "2026-06-30 13:58"
        cleaned = str(value).replace('T', ' ').split('+')[0].split('.')[0].strip()
        return datetime.strptime(cleaned, '%Y-%m-%d %H:%M').strftime('%b %d, %Y at %I:%M %p')
    except Exception:
        return str(value)


def _services_block(booking):
    """Plain-text 'Services & Add-ons' block for a booking. Returns '' if none."""
    lines = []
    try:
        svcs = list(booking.selected_services.all())
    except Exception:
        svcs = []
    if svcs:
        lines.append('  Services    : ' + ', '.join(s.name for s in svcs))
    add_ons = []
    acc = getattr(booking, 'accommodation_type', 'none')
    if acc and acc != 'none':
        add_ons.append(f'Accommodation ({booking.get_accommodation_type_display()})')
    if getattr(booking, 'add_meal', False):
        add_ons.append('Meal')
    if getattr(booking, 'add_city_tour', False):
        add_ons.append('City Tour')
    if add_ons:
        lines.append('  Add-ons     : ' + ', '.join(add_ons))
    return ('\n'.join(lines) + '\n') if lines else ''


def _send(subject, message, recipient):
    """Fire-and-forget — silently swallows errors so a mail failure never breaks a request."""
    try:
        send_mail(
            subject=subject,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[recipient],
            fail_silently=True,
        )
    except Exception:
        pass


# ── Account creation ──────────────────────────────────────────────────────────

def send_welcome_email(user):
    _send(
        subject="Welcome to De'Assist!",
        message=(
            f"Hi {user.first_name},\n\n"
            "Your De'Assist account has been created successfully.\n\n"
            "You can now log in and book your airport assistance service.\n\n"
            "— The De'Assist Team"
        ),
        recipient=user.email,
    )


# ── Booking submitted ─────────────────────────────────────────────────────────

def send_booking_submitted(booking):
    user = booking.user
    _send(
        subject=f"Booking Received — Ref: {booking.booking_number}",
        message=(
            f"Hi {user.first_name},\n\n"
            "We've received your booking request. Here are the details:\n\n"
            f"  Booking Ref : {booking.booking_number}\n"
            f"  Package     : {booking.selected_package.name}\n"
            f"  Total Price : ${booking.total_price}\n"
            + _services_block(booking) +
            f"  Airport     : {booking.pickup_airport.airports_name} ({booking.pickup_airport.airports_code})\n"
            f"  Destination : {booking.destination.city}, {booking.destination.province}\n"
            f"  Pickup      : {_fmt_dt(booking.pickup_date_n_time)}\n\n"
            "Our team will review your booking and send you a payment confirmation shortly.\n\n"
            "— The De'Assist Team"
        ),
        recipient=user.email,
    )


# ── Payment proof submitted → notify all active staff ────────────────────────

def send_proof_submitted_to_staff(booking):
    from django.contrib.auth.models import User
    staff = User.objects.filter(is_active=True, is_staff=True)
    for s in staff:
        _send(
            subject=f"Payment Proof Submitted — Ref: {booking.booking_number}",
            message=(
                f"Hi {s.first_name},\n\n"
                f"{booking.user.get_full_name()} has submitted proof of payment for booking "
                f"{booking.booking_number} ({booking.selected_package.name}).\n\n"
                "Please log in to the booking queue to review and confirm the payment.\n\n"
                "— De'Assist System"
            ),
            recipient=s.email,
        )


# ── Booking confirmed / agent assigned (notify client) ───────────────────────

def send_booking_confirmed(booking, agent=None):
    user = booking.user
    agent_line = (
        f"  Agent       : {agent.user.get_full_name()} ({agent.contact_number})\n"
        if agent else
        "  Agent       : To be assigned\n"
    )
    _send(
        subject=f"Booking Confirmed — Ref: {booking.booking_number}",
        message=(
            f"Hi {user.first_name},\n\n"
            "Great news — your payment has been confirmed and your booking is now active!\n\n"
            f"  Booking Ref : {booking.booking_number}\n"
            f"  Package     : {booking.selected_package.name}\n"
            + _services_block(booking) +
            f"  Airport     : {booking.pickup_airport.airports_name} ({booking.pickup_airport.airports_code})\n"
            f"  Destination : {booking.destination.city}, {booking.destination.province}\n"
            f"  Pickup      : {_fmt_dt(booking.pickup_date_n_time)}\n"
            + agent_line +
            "\nPlease arrive at the airport on time. Your agent will meet you at the arrivals area.\n\n"
            "— The De'Assist Team"
        ),
        recipient=user.email,
    )


# ── Agent assigned to appointment (notify agent) ─────────────────────────────

def send_agent_assigned(appointment):
    agent = appointment.agent
    booking = appointment.appointment
    _send(
        subject=f"New Appointment Assigned — Ref: {appointment.booking_number}",
        message=(
            f"Hi {agent.user.first_name},\n\n"
            "You have been assigned to a new appointment:\n\n"
            f"  Booking Ref : {appointment.booking_number}\n"
            f"  Client      : {booking.user.get_full_name()}\n"
            f"  Package     : {booking.selected_package.name}\n"
            f"  Airport     : {booking.pickup_airport.airports_name} ({booking.pickup_airport.airports_code})\n"
            f"  Destination : {booking.destination.city}, {booking.destination.province}\n"
            f"  Pickup      : {_fmt_dt(booking.pickup_date_n_time)}\n\n"
            "Please log in to your dashboard to confirm the appointment.\n\n"
            "— De'Assist Staff"
        ),
        recipient=agent.user.email,
    )
