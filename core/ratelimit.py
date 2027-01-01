"""
Sliding-window rate limits, counted in the database so every web worker shares them.

Each action is limited on two axes at once:
  * per IP address    - stops one machine cycling through many email addresses
  * per email / user  - stops rotating proxies hammering the same address
Either one being exhausted blocks the request. Blocked requests are not counted, so
the window always clears by itself.
"""
import hashlib
import os
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from users.models import RateHit

WINDOW = timedelta(minutes=10)

# action -> {axis: maximum hits per window}
LIMITS = {
    'password_reset': {'ip': 5, 'email': 3},
    'resend':         {'ip': 5, 'user': 2},
    'signup':         {'ip': 3, 'email': 3},
    'login_fail':     {'ip': 10},          # per email: the 5-strike lockout in login_throttle
    'email_step':     {'ip': 10, 'email': 5},   # signup step 1
    'inquiry':        {'ip': 3, 'email': 3},
    'distance':       {'ip': 20, 'user': 15},
    'quote':          {'ip': 10},     # public price box on the landing page
    'quote_suggest':  {'ip': 60},     # its address autocomplete (one call per typing pause)
}

MESSAGE = 'Too many attempts. Please wait 10 minutes and try again.'


def client_ip(request):
    """The visitor's address. PythonAnywhere (and any proxy named in CLIENT_IP_HEADER) puts it
    in a header; without one, that header is client-supplied and must be ignored."""
    header = getattr(settings, 'CLIENT_IP_HEADER', '')
    if not header and os.environ.get('PYTHONANYWHERE_DOMAIN'):
        header = 'HTTP_X_REAL_IP'
    value = request.META.get(header, '') if header else ''
    return value.split(',')[-1].strip() or request.META.get('REMOTE_ADDR', 'unknown')


def _keys(action, request, email=None):
    """(hashed key, limit) for each axis that applies to this request."""
    values = {'ip': client_ip(request)}
    if email:
        values['email'] = email.strip().lower()
    if request.user.is_authenticated:
        values['user'] = str(request.user.pk)
    for axis, limit in LIMITS[action].items():
        if axis in values:
            # Hashed: the table never holds raw IPs or email addresses.
            yield hashlib.sha256(f'{action}|{axis}|{values[axis]}'.encode()).hexdigest(), limit


def _count(key):
    return RateHit.objects.filter(key=key, created_at__gt=timezone.now() - WINDOW).count()


def is_blocked(action, request, email=None):
    """True if a limit is already used up. Does not count this request."""
    return any(_count(key) >= limit for key, limit in _keys(action, request, email))


def record(action, request, email=None):
    RateHit.objects.filter(created_at__lte=timezone.now() - WINDOW).delete()
    RateHit.objects.bulk_create([RateHit(key=key) for key, _ in _keys(action, request, email)])


def hit(action, request, email=None):
    """Count this request; return True (and count nothing) if it is over a limit."""
    if is_blocked(action, request, email):
        return True
    record(action, request, email)
    return False
