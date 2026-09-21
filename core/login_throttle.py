"""Locks sign-ins for an email address after repeated wrong passwords.

Attempts 1-2 get the normal "invalid" message; from attempt 3 the user is warned
with a countdown of attempts left; attempt 5 locks the address for LOCK_MINUTES.
A successful login, or completing a password reset, clears the record."""
import math
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from users.models import LoginAttempt

MAX_ATTEMPTS = 5
WARN_FROM = 3
LOCK_MINUTES = 15
# Failures older than this (with no lock in force) are forgotten, so a couple of
# typos spread over days never add up to a lockout.
FAILURE_WINDOW = timedelta(hours=1)

INVALID = 'Invalid email or password. Please try again.'


def _key(email):
    return email.strip().lower()


def _locked_message(locked_until):
    minutes = max(1, math.ceil((locked_until - timezone.now()).total_seconds() / 60))
    unit = 'minute' if minutes == 1 else 'minutes'
    return (
        f'Too many failed attempts — your account is locked. '
        f'Try again in {minutes} {unit}, or reset your password.'
    )


def locked_message(email):
    """The lockout message if this email is currently locked, else None."""
    rec = LoginAttempt.objects.filter(email=_key(email)).first()
    if rec and rec.locked_until and rec.locked_until > timezone.now():
        return _locked_message(rec.locked_until)
    return None


def record_failure(email):
    """Count a failed sign-in and return the message to show the user."""
    now = timezone.now()
    with transaction.atomic():
        rec, _ = LoginAttempt.objects.select_for_update().get_or_create(email=_key(email))
        lock_expired = rec.locked_until is not None and rec.locked_until <= now
        window_expired = rec.locked_until is None and now - rec.updated_at > FAILURE_WINDOW
        if lock_expired or window_expired:
            rec.failed_count = 0
            rec.locked_until = None

        rec.failed_count += 1
        if rec.failed_count >= MAX_ATTEMPTS:
            rec.locked_until = now + timedelta(minutes=LOCK_MINUTES)
            rec.save()
            return _locked_message(rec.locked_until)
        rec.save()

    remaining = MAX_ATTEMPTS - rec.failed_count
    if rec.failed_count >= WARN_FROM:
        unit = 'attempt' if remaining == 1 else 'attempts'
        return (
            f'Invalid email or password. {remaining} {unit} remaining before '
            f'your account is locked for {LOCK_MINUTES} minutes.'
        )
    return INVALID


def clear_failures(email):
    LoginAttempt.objects.filter(email=_key(email)).delete()
