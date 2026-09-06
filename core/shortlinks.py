"""Minimal self-hosted URL shortener — no external service/API key needed.
Used to give long links (e.g. the email-verification link) a short fallback
form that's easy to read/retype from an email client that doesn't render the
'Verify Here' button."""
import secrets
import string

from users.models import ShortLink

_ALPHABET = string.ascii_letters + string.digits
_CODE_LENGTH = 7


def _generate_code():
    return ''.join(secrets.choice(_ALPHABET) for _ in range(_CODE_LENGTH))


def create_short_link(target_url):
    """Create (or reuse) a ShortLink for target_url and return its code."""
    existing = ShortLink.objects.filter(target_url=target_url).first()
    if existing:
        return existing.code

    for _ in range(5):
        code = _generate_code()
        if not ShortLink.objects.filter(code=code).exists():
            ShortLink.objects.create(code=code, target_url=target_url)
            return code
    # Astronomically unlikely fallback — widen the code once if 5 collisions happen.
    code = _generate_code() + secrets.choice(_ALPHABET)
    ShortLink.objects.create(code=code, target_url=target_url)
    return code


def build_short_url(request, target_url):
    """Create a short link for target_url and return its full short URL."""
    from django.urls import reverse
    code = create_short_link(target_url)
    return request.build_absolute_uri(reverse('short_redirect', args=[code]))
