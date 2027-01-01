"""
Central email sending module for De'Assist.
All outgoing emails are defined here and called from views.
"""
from django.core.mail import EmailMessage, EmailMultiAlternatives
from django.conf import settings
from datetime import datetime

# The verification link's actual expiry is governed by Django's own
# PASSWORD_RESET_TIMEOUT (it reuses default_token_generator) — derive the
# day count from that setting so this copy can't drift out of sync with it.
VERIFICATION_LINK_EXPIRY_DAYS = max(1, getattr(settings, 'PASSWORD_RESET_TIMEOUT', 259200) // 86400)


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
    """
    Fire-and-forget — silently swallows errors so a mail failure never breaks a request.
    Sent from DEFAULT_FROM_EMAIL (noreply@) but with Reply-To set to a monitored inbox,
    so a client hitting "reply" on a booking confirmation doesn't disappear into the void.
    """
    try:
        email = EmailMessage(
            subject=subject,
            body=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
            reply_to=[settings.SUPPORT_REPLY_TO_EMAIL],
        )
        email.send(fail_silently=True)
    except Exception:
        pass


def _send_html(subject, text_body, html_body, recipient):
    """Same as _send but with an HTML alternative (for emails with a styled
    button, e.g. verification) — clients that can't render HTML fall back to
    the plain-text part automatically."""
    try:
        email = EmailMultiAlternatives(
            subject=subject,
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[recipient],
            reply_to=[settings.SUPPORT_REPLY_TO_EMAIL],
        )
        email.attach_alternative(html_body, 'text/html')
        email.send(fail_silently=True)
    except Exception:
        pass


def _verify_email_bodies(user, link, short_link):
    """Shared plain-text + HTML bodies for the verification email, used by both
    the welcome email and the standalone resend."""
    text_body = (
        f"Please confirm your email address by clicking the link below:\n\n"
        f"  {link}\n\n"
        f"This link expires in {VERIFICATION_LINK_EXPIRY_DAYS} days. "
        "If it doesn't work, copy this shorter link into your browser instead:\n"
        f"  {short_link}\n"
    )
    html_body = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1f2937;">'
        '<p>Please confirm your email address:</p>'
        f'<p style="margin:1.5rem 0;">'
        f'<a href="{link}" '
        'style="background:#0f766e;color:#ffffff;padding:0.75rem 1.5rem;border-radius:8px;'
        'text-decoration:none;font-weight:bold;display:inline-block;">Verify Here</a>'
        '</p>'
        f'<p style="font-size:12px;color:#6b7280;">'
        f'This link expires in {VERIFICATION_LINK_EXPIRY_DAYS} days. '
        "If the button above doesn't work, copy this shorter link into your browser instead:<br>"
        f'<a href="{short_link}">{short_link}</a></p>'
        '</div>'
    )
    return text_body, html_body


# ── Account creation ──────────────────────────────────────────────────────────

def build_verification_link(request, user):
    """Signed, single-use email-verification link (same mechanism Django uses for password reset)."""
    from django.contrib.auth.tokens import default_token_generator
    from django.urls import reverse
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    path = reverse('verify_email', args=[uidb64, token])
    return request.build_absolute_uri(path)


def send_welcome_email(user, request=None):
    if request is None:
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
        return

    from core.shortlinks import build_short_url
    link = build_verification_link(request, user)
    short_link = build_short_url(request, link)
    verify_text, verify_html = _verify_email_bodies(user, link, short_link)

    text_body = (
        f"Hi {user.first_name},\n\n"
        "Your De'Assist account has been created successfully.\n"
        "You can now log in and book your airport assistance service.\n\n"
        f"{verify_text}\n"
        "— The De'Assist Team"
    )
    html_body = (
        f'<p>Hi {user.first_name},</p>'
        "<p>Your De'Assist account has been created successfully. "
        "You can now log in and book your airport assistance service.</p>"
        f'{verify_html}'
        "<p>— The De'Assist Team</p>"
    )
    _send_html(
        subject="Welcome to De'Assist!",
        text_body=text_body,
        html_body=html_body,
        recipient=user.email,
    )


def send_verification_email(user, request):
    """Standalone re-send of the verification link (e.g. from a 'resend' button)."""
    from core.shortlinks import build_short_url
    link = build_verification_link(request, user)
    short_link = build_short_url(request, link)
    verify_text, verify_html = _verify_email_bodies(user, link, short_link)

    text_body = f"Hi {user.first_name},\n\n{verify_text}\n— The De'Assist Team"
    html_body = f'<p>Hi {user.first_name},</p>{verify_html}<p>— The De\'Assist Team</p>'

    _send_html(
        subject="Verify your email — De'Assist",
        text_body=text_body,
        html_body=html_body,
        recipient=user.email,
    )


# ── Password reset ────────────────────────────────────────────────────────────

def build_password_reset_link(request, user):
    """Signed, single-use password-reset link. Reuses Django's default_token_generator,
    which embeds the user's current password hash + last_login into the token, so the
    link is automatically invalidated the moment the password is changed (no separate
    single-use bookkeeping needed)."""
    from django.contrib.auth.tokens import default_token_generator
    from django.urls import reverse
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    uidb64 = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    path = reverse('reset_password_confirm', args=[uidb64, token])
    return request.build_absolute_uri(path)


def send_already_registered_email(user):
    """Sent when someone signs up with an email that already has an account."""
    _send(
        subject="You already have a De'Assist account",
        message=(
            f"Hi {user.first_name},\n\n"
            "Someone, possibly you, tried to create a De'Assist account with this email "
            "address. You already have one, so nothing has changed.\n\n"
            "Sign in as usual, or use \"Forgot password?\" on the sign-in window if you need "
            "a new password.\n\n"
            "If this wasn't you, you can ignore this email.\n\n"
            "— The De'Assist Team"
        ),
        recipient=user.email,
    )


def send_password_reset_email(user, request):
    """Sent when a user requests a password reset via the 'Forgot password?' link."""
    from core.shortlinks import build_short_url
    link = build_password_reset_link(request, user)
    short_link = build_short_url(request, link)

    text_body = (
        f"Hi {user.first_name},\n\n"
        "We received a request to reset your De'Assist password. Click the link "
        "below to choose a new one:\n\n"
        f"  {link}\n\n"
        f"This link expires in {VERIFICATION_LINK_EXPIRY_DAYS} days. "
        "If it doesn't work, copy this shorter link into your browser instead:\n"
        f"  {short_link}\n\n"
        "If you didn't request this, you can safely ignore this email — your "
        "password won't be changed.\n\n"
        "— The De'Assist Team"
    )
    html_body = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#1f2937;">'
        f'<p>Hi {user.first_name},</p>'
        "<p>We received a request to reset your De'Assist password. "
        "Click the button below to choose a new one:</p>"
        f'<p style="margin:1.5rem 0;">'
        f'<a href="{link}" '
        'style="background:#0f766e;color:#ffffff;padding:0.75rem 1.5rem;border-radius:8px;'
        'text-decoration:none;font-weight:bold;display:inline-block;">Reset Password</a>'
        '</p>'
        f'<p style="font-size:12px;color:#6b7280;">'
        f'This link expires in {VERIFICATION_LINK_EXPIRY_DAYS} days. '
        "If the button above doesn't work, copy this shorter link into your browser instead:<br>"
        f'<a href="{short_link}">{short_link}</a></p>'
        "<p>If you didn't request this, you can safely ignore this email — your "
        "password won't be changed.</p>"
        "<p>— The De'Assist Team</p>"
        '</div>'
    )
    _send_html(
        subject="Reset your password — De'Assist",
        text_body=text_body,
        html_body=html_body,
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


# ── New booking → notify the internal admin mailbox ──────────────────────────

def send_new_booking_admin_notice(booking):
    user = booking.user
    _send(
        subject=f"New Booking Submitted — Ref: {booking.booking_number}",
        message=(
            f"A new booking was just submitted.\n\n"
            f"  Client      : {user.get_full_name()} ({user.email})\n"
            f"  Booking Ref : {booking.booking_number}\n"
            f"  Package     : {booking.selected_package.name}\n"
            f"  Total Price : ${booking.total_price}\n"
            + _services_block(booking) +
            f"  Airport     : {booking.pickup_airport.airports_name} ({booking.pickup_airport.airports_code})\n"
            f"  Destination : {booking.destination.city}, {booking.destination.province}\n"
            f"  Pickup      : {_fmt_dt(booking.pickup_date_n_time)}\n"
            + ("  Car seat    : NEEDED — an infant is travelling\n" if booking.needs_car_seat else "") +
            "\n— De'Assist System"
        ),
        recipient=settings.ADMIN_NOTIFY_EMAIL,
    )


# ── Client submitted payment proof → notify the internal admin mailbox ───────

def send_payment_completed_admin_notice(booking):
    user = booking.user
    _send(
        subject=f"Payment Submitted by Client — Ref: {booking.booking_number}",
        message=(
            f"{user.get_full_name()} ({user.email}) has submitted proof of payment.\n\n"
            f"  Booking Ref : {booking.booking_number}\n"
            f"  Package     : {booking.selected_package.name}\n"
            f"  Total Price : ${booking.total_price}\n\n"
            "Please log in to the booking queue to review and confirm the payment.\n\n"
            "— De'Assist System"
        ),
        recipient=settings.ADMIN_NOTIFY_EMAIL,
    )


# ── New inquiry submitted → notify the internal admin mailbox ────────────────

def send_inquiry_admin_notice(inquiry):
    _send(
        subject=f"New Inquiry Submitted — {inquiry.get_subject_display()}",
        message=(
            f"A new inquiry was just submitted on the website.\n\n"
            f"  Name    : {inquiry.first_name} {inquiry.last_name}\n"
            f"  Email   : {inquiry.email}\n"
            f"  Subject : {inquiry.subject}\n\n"
            f"  Message :\n  {inquiry.message}\n\n"
            "Please log in to the inquiry queue to respond.\n\n"
            "— De'Assist System"
        ),
        recipient=settings.ADMIN_NOTIFY_EMAIL,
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


# ── Payment disputed by staff (notify client) ─────────────────────────────────

def send_payment_disputed(payment):
    booking = payment.booking
    user = booking.user
    reason_display = payment.get_dispute_reason_display()
    note_line = f"  Note        : {payment.dispute_note}\n" if payment.dispute_note else ''
    deadline = payment.revalidation_deadline
    _send(
        subject=f"Action Required — Payment Issue on Booking {booking.booking_number}",
        message=(
            f"Hi {user.first_name},\n\n"
            "We reviewed the payment proof you submitted, but we're unable to confirm it "
            f"for the following reason:\n\n"
            f"  Reason      : {reason_display}\n"
            f"{note_line}\n"
            "Please log in and re-submit your proof of payment as soon as possible. "
            f"You have until {_fmt_dt(deadline)} to revalidate — after that, this booking "
            "will be automatically cancelled.\n\n"
            f"  Booking Ref : {booking.booking_number}\n\n"
            "— The De'Assist Team"
        ),
        recipient=user.email,
    )


# ── Booking auto-cancelled after an unresolved payment dispute ───────────────

def send_booking_auto_cancelled(booking):
    user = booking.user
    _send(
        subject=f"Booking Cancelled — Ref: {booking.booking_number}",
        message=(
            f"Hi {user.first_name},\n\n"
            f"Your booking {booking.booking_number} has been automatically cancelled because "
            "the payment issue we flagged wasn't resolved within the 48-hour window.\n\n"
            "If you believe this is a mistake, please contact us or submit a new booking.\n\n"
            "— The De'Assist Team"
        ),
        recipient=user.email,
    )


# ── Payment confirmed by staff → receipt + booking confirmation (notify client) ─

def _addon_lines(booking):
    """[(label, 'name, name')] for the add-on categories the booking actually has."""
    rows = []
    try:
        for label, qs in (
            ('Complementary', booking.complementary_services),
            ('Accommodation', booking.accommodation_services),
            ('Meals',         booking.meal_services),
            ('City tour',     booking.city_tour_services),
        ):
            names = ', '.join(s.name for s in qs)
            if names:
                rows.append((label, names))
    except Exception:
        pass
    return rows


def send_payment_confirmed(booking, request, agent=None):
    """HTML payment receipt + booking confirmation, sent when staff confirm the payment."""
    from django.template.loader import render_to_string
    from django.urls import reverse
    from django.utils import timezone

    from django.templatetags.static import static

    user = booking.user
    payment = booking.payment
    confirmed_at = payment.confirmed_at or timezone.now()

    context = {
        # The same logo file the navbar uses, referenced by its public URL.
        'logo_src':    request.build_absolute_uri(static('img/logo-icon.jpg')),
        'booking':     booking,
        'user':        user,
        'agent':       agent,
        'amount_paid': payment.amount_received if payment.amount_received is not None else booking.total_price,
        'paid_on':     timezone.localtime(confirmed_at).strftime('%b %d, %Y at %I:%M %p'),
        'pickup_time': _fmt_dt(booking.pickup_date_n_time),
        'addons':      _addon_lines(booking),
        'booking_url': request.build_absolute_uri(reverse('Profile')),
    }
    _send_html(
        subject=f"Payment Confirmed — Receipt for Booking {booking.booking_number}",
        text_body=render_to_string('emails/payment_confirmed.txt', context),
        html_body=render_to_string('emails/payment_confirmed.html', context),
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
            f"  Pickup      : {_fmt_dt(booking.pickup_date_n_time)}\n"
            + ("  Car seat    : NEEDED — an infant is travelling\n" if booking.needs_car_seat else "") +
            "\nPlease log in to your dashboard to confirm the appointment.\n\n"
            "— De'Assist Staff"
        ),
        recipient=agent.user.email,
    )
