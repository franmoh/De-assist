"""Google reCAPTCHA v2 ("I'm not a robot" checkbox) server-side verification.

Keys come from RECAPTCHA_SITE_KEY / RECAPTCHA_SECRET_KEY. With no keys set
(e.g. local dev) the check is skipped so forms keep working; in production set
both keys, otherwise the forms are unprotected."""
import json
import urllib.parse
import urllib.request

from django.conf import settings

VERIFY_URL = 'https://www.google.com/recaptcha/api/siteverify'
CAPTCHA_ERROR = 'Please confirm you are not a robot.'


def recaptcha_enabled():
    return bool(settings.RECAPTCHA_SITE_KEY and settings.RECAPTCHA_SECRET_KEY)


def verify_recaptcha(request):
    """True if reCAPTCHA is disabled, or Google confirms the submitted token."""
    if not recaptcha_enabled():
        return True

    token = request.POST.get('g-recaptcha-response', '')
    if not token:
        return False

    data = urllib.parse.urlencode({
        'secret': settings.RECAPTCHA_SECRET_KEY,
        'response': token,
        'remoteip': request.META.get('REMOTE_ADDR', ''),
    }).encode()
    try:
        with urllib.request.urlopen(VERIFY_URL, data=data, timeout=5) as resp:
            return bool(json.load(resp).get('success'))
    except Exception:
        # Fail closed: if Google can't be reached, don't let unverified submissions through.
        return False
