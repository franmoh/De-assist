from django.conf import settings


def recaptcha(request):
    """Exposes the public reCAPTCHA site key (empty string = reCAPTCHA disabled)."""
    enabled = bool(settings.RECAPTCHA_SITE_KEY and settings.RECAPTCHA_SECRET_KEY)
    return {'RECAPTCHA_SITE_KEY': settings.RECAPTCHA_SITE_KEY if enabled else ''}
