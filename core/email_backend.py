"""
Primary + fallback email backend: sends via SendGrid's SMTP relay; if that fails
(daily/rate limit hit, auth failure, outage), automatically retries the same
message(s) via Brevo.

SendGrid is reached through Django's own SMTP backend talking to SendGrid's
official SMTP relay (smtp.sendgrid.net) — NOT anymail's SendGrid backend, which
django-anymail's maintainers have stopped testing/supporting (SendGrid ended
their free tier's API test access in 2025; see
https://github.com/anymail/django-anymail/issues/432). Brevo goes through
anymail, which fully supports and tests that ESP.
"""
import logging

from django.conf import settings
from django.core.mail.backends.smtp import EmailBackend as SMTPBackend
from anymail.backends.brevo import EmailBackend as BrevoBackend
from anymail.exceptions import AnymailError

logger = logging.getLogger(__name__)


class PrimaryWithFallbackBackend:
    def __init__(self, fail_silently=False, **kwargs):
        self.fail_silently = fail_silently
        # Both inner backends must raise on failure regardless of our own
        # fail_silently — we need the exception to know when to fall back.
        self.primary = SMTPBackend(
            host='smtp.sendgrid.net', port=587,
            username='apikey', password=settings.ANYMAIL.get('SENDGRID_API_KEY', ''),
            use_tls=True, fail_silently=False,
        )
        self.fallback = BrevoBackend(fail_silently=False)

    def open(self):
        return True

    def close(self):
        pass

    def send_messages(self, email_messages):
        if not email_messages:
            return 0
        try:
            return self.primary.send_messages(email_messages)
        except Exception as primary_error:
            logger.warning('SendGrid send failed, falling back to Brevo: %s', primary_error)
            try:
                return self.fallback.send_messages(email_messages)
            except AnymailError as fallback_error:
                logger.error('Brevo fallback also failed: %s', fallback_error)
                if self.fail_silently:
                    return 0
                raise
