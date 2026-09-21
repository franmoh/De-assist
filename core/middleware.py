import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver
from django.http import HttpResponse
from django.shortcuts import redirect

LOGIN_TIME_KEY = 'login_at'


@receiver(user_logged_in)
def _stamp_login_time(sender, request, user, **kwargs):
    request.session[LOGIN_TIME_KEY] = time.time()


class SessionAbsoluteTimeoutMiddleware:
    """Logs users out SESSION_ABSOLUTE_TIMEOUT seconds after they signed in,
    regardless of activity. The check is lazy — it only runs when the user makes
    their next request, so there's no background job to maintain."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            login_at = request.session.get(LOGIN_TIME_KEY)
            if login_at is None:
                # Session created before this feature existed — start its clock now.
                request.session[LOGIN_TIME_KEY] = time.time()
            elif time.time() - login_at > settings.SESSION_ABSOLUTE_TIMEOUT:
                logout(request)
                messages.info(request, 'Your session has expired. Please sign in again.')
                if request.headers.get('HX-Request') == 'true':
                    response = HttpResponse()
                    response['HX-Redirect'] = '/'
                    return response
                return redirect('index')
        return self.get_response(request)
