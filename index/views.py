from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import HttpResponse
from users.models import Profile
from booking.models import Package
from core import ratelimit


def _is_htmx(request):
    return request.headers.get('HX-Request') == 'true'


def _settlement_context():
    tier_order = {'essential': 0, 'luxury': 1, 'premium': 2}
    packages = sorted(Package.objects.all(), key=lambda p: tier_order.get(p.tier, 99))
    return {'packages': packages}


def index(request):
    # The settlement page is now the site's landing page (2026) — the old
    # hero/carousel landing.html is unused but kept in case this is reverted.
    return render(request, 'index/index.html', _settlement_context())


def settlement(request):
    return render(request, 'index/index.html', _settlement_context())


def seniors(request):
    return render(request, 'index/seniors.html')


def about(request):
    why_we_exist_items = [
        'Finding safe housing',
        'Understanding healthcare',
        'Opening bank accounts',
        'Securing employment',
        'Enrolling children in school',
        'Learning public transportation',
        'Building social connections',
        'Adapting to a new way of life',
    ]
    return render(request, 'index/about.html', {'why_we_exist_items': why_we_exist_items})


def _client_has_active(user):
    """Return True if the client has any active bookings or appointments."""
    from booking.models import Booking
    from appointment.models import Appointment
    has_booking = Booking.objects.filter(
        user=user,
        booking_status__in=['Pending', 'Confirmed']
    ).exists()
    if has_booking:
        return True
    has_appt = Appointment.objects.filter(
        appointment__user=user,
        appointment_status__in=['Confirmed', 'Pending']
    ).exists()
    return has_appt


def _signup_details_error(first_name, last_name, email):
    """Validation for signup step 1 (name + email). Returns an error string or None."""
    from core.validators import EMAIL_ERROR, is_valid_email

    if not all([first_name, last_name, email]):
        return 'All fields are required.'
    # The email doubles as the username (max 150 chars) and names are max 150 too.
    if len(first_name) > 150 or len(last_name) > 150:
        return 'First and last names must be 150 characters or fewer.'
    if len(email) > 150:
        return 'That email address is too long.'
    if not is_valid_email(email):
        return EMAIL_ERROR
    if User.objects.filter(email__iexact=email).exists():
        return 'An account with that email already exists.'
    return None


def signup_details(request):
    """Signup step 1 of 2 (HTMX): validate name + email, then show the password step.
    GET re-shows step 1 pre-filled from the query string (the 'Change' link)."""
    if request.user.is_authenticated or not _is_htmx(request):
        return redirect('index')

    source = request.POST if request.method == 'POST' else request.GET
    values = {
        'form_first_name': source.get('first_name', '').strip(),
        'form_last_name':  source.get('last_name', '').strip(),
        'form_email':      source.get('email', '').strip(),
    }
    if request.method == 'GET':
        return render(request, 'includes/_signup_form.html', values)

    if ratelimit.hit('email_step', request, values['form_email']):
        return render(request, 'includes/_signup_form.html', {**values, 'auth_error': ratelimit.MESSAGE})
    error = _signup_details_error(values['form_first_name'], values['form_last_name'], values['form_email'])
    if error:
        return render(request, 'includes/_signup_form.html', {**values, 'auth_error': error})
    return render(request, 'includes/_signup_password_form.html', values)


def signup(request):
    if request.user.is_authenticated:
        return redirect('Profile')

    if request.method == 'POST':
        first_name  = request.POST.get('first_name', '').strip()
        last_name   = request.POST.get('last_name', '').strip()
        email       = request.POST.get('email', '').strip()
        password    = request.POST.get('password', '')
        password2   = request.POST.get('password2', '')

        from core.recaptcha import verify_recaptcha, CAPTCHA_ERROR

        # Everything is re-checked here even though step 1 already validated the
        # details — the hidden fields in step 2 are client-controlled.
        error = _signup_details_error(first_name, last_name, email)
        error_step = 'details'
        if not error:
            error_step = 'password'
            if not verify_recaptcha(request):
                error = CAPTCHA_ERROR
            elif not password or not password2:
                error = 'All fields are required.'
            elif password != password2:
                error = 'Passwords do not match.'
            else:
                from core.validators import validate_strong_password
                password_errors = validate_strong_password(password)
                if password_errors:
                    error = ' '.join(password_errors)

        # Counted only when an account would actually be created (typos are free).
        if not error and ratelimit.hit('signup', request, email):
            error = ratelimit.MESSAGE

        if error:
            if _is_htmx(request):
                # Send the user back to whichever step the error belongs to
                template = ('includes/_signup_form.html' if error_step == 'details'
                            else 'includes/_signup_password_form.html')
                return render(request, template, {
                    'auth_error':      error,
                    'form_first_name': first_name,
                    'form_last_name':  last_name,
                    'form_email':      email,
                })
            messages.error(request, error)
            return redirect('index')

        # Success
        user = User.objects.create_user(
            username=email, email=email, password=password,
            first_name=first_name, last_name=last_name,
        )
        Profile.objects.create(user=user)
        from core.emails import send_welcome_email
        send_welcome_email(user, request=request)

        if _is_htmx(request):
            # Re-target into the LOGIN form body (not signup), then open login modal
            response = render(request, 'includes/_login_form.html', {
                'auth_success': 'Account created! Please sign in.',
                'form_email':   email,
            })
            # Also reset the (now hidden) signup popup to a blank step 1, so the
            # password just typed isn't left sitting in the page and reopening
            # "Create account" doesn't show a stale filled-in step 2.
            from django.template.loader import render_to_string
            fresh_signup = render_to_string('includes/_signup_form.html', request=request)
            response.content += (
                '<div id="signup-form-body" hx-swap-oob="innerHTML">' + fresh_signup + '</div>'
            ).encode()
            response['HX-Retarget']           = '#login-form-body'
            response['HX-Reswap']             = 'innerHTML'
            response['HX-Trigger-After-Swap'] = 'openLoginModal'
            return response

        messages.success(request, 'Account created! Please sign in.')
        return redirect('index')

    # GET — no standalone page
    return redirect('index')


def _role_redirect(user):
    """Return the URL name to redirect to based on user role."""
    if user.is_staff:
        return 'queue'
    try:
        _ = user.agent  # raises RelatedObjectDoesNotExist if no Agent profile
        return 'agent_dashboard'
    except Exception:
        pass
    # Client: send to profile if they have active bookings/appointments
    if _client_has_active(user):
        return 'Profile'
    return 'index'


def login_email(request):
    """Login step 1 of 2 (HTMX): validate the email, then show the password step.
    GET with ?email= just re-shows step 1 pre-filled (the 'Change' link)."""
    if request.user.is_authenticated or not _is_htmx(request):
        return redirect('index')

    if request.method == 'GET':
        return render(request, 'includes/_login_form.html', {'form_email': request.GET.get('email', '').strip()})

    from core.login_throttle import locked_message
    from core.validators import EMAIL_ERROR, is_valid_email

    email = request.POST.get('email', '').strip()

    def _stay(msg):
        return render(request, 'includes/_login_form.html', {'auth_error': msg, 'form_email': email})

    if ratelimit.hit('email_step', request, email):
        return _stay(ratelimit.MESSAGE)

    # An existing account always proceeds, even if its stored email predates the
    # "@ and ." rule (e.g. an old admin@localhost) — otherwise it would be locked out.
    if not User.objects.filter(email__iexact=email).exists():
        if not is_valid_email(email):
            return _stay(EMAIL_ERROR)
        return _stay('No account found with that email.')

    locked = locked_message(email)
    if locked:
        return _stay(locked)

    return render(request, 'includes/_login_password_form.html', {'form_email': email})


def login(request):
    if request.user.is_authenticated:
        return redirect(_role_redirect(request.user))

    if request.method == 'POST':
        email    = request.POST.get('email', '').strip()
        password = request.POST.get('password', '')

        from core.login_throttle import INVALID, clear_failures, locked_message, record_failure
        from core.recaptcha import verify_recaptcha, CAPTCHA_ERROR

        def _fail(msg):
            if _is_htmx(request):
                return render(request, 'includes/_login_password_form.html', {
                    'auth_error': msg,
                    'form_email': email,
                })
            messages.error(request, msg)
            return redirect('index')

        # A failed CAPTCHA is not a wrong-password guess, so it isn't counted.
        if not verify_recaptcha(request):
            return _fail(CAPTCHA_ERROR)

        # Too many wrong passwords from this address, whichever accounts they were for.
        if ratelimit.is_blocked('login_fail', request):
            return _fail(ratelimit.MESSAGE)

        # Locked out after too many wrong passwords: refuse without even checking
        # the password, so a correct guess during the lock doesn't get through.
        locked = locked_message(email) if email else None
        if locked:
            return _fail(locked)

        lookup   = User.objects.filter(email__iexact=email).first()
        username = lookup.username if lookup else email

        user = authenticate(request, username=username, password=password)

        if user is not None:
            clear_failures(email)
            is_first_login = user.last_login is None
            auth_login(request, user)
            if is_first_login:
                messages.success(request, f'Welcome, {user.first_name}!')
            else:
                messages.success(request, f'Welcome back, {user.first_name}!')
            if _is_htmx(request):
                from django.urls import reverse
                response = HttpResponse()
                response['HX-Redirect'] = reverse(_role_redirect(user))
                return response
            return redirect(_role_redirect(user))
        else:
            # Correct credentials on a deactivated account isn't a wrong-password guess,
            # so it's reported as such and doesn't count towards the lockout.
            inactive_user = lookup
            if inactive_user and not inactive_user.is_active and inactive_user.check_password(password):
                return _fail(
                    'Your account has been deactivated. '
                    'Please contact an administrator for assistance.'
                )

            ratelimit.record('login_fail', request)
            return _fail(record_failure(email) if email else INVALID)

    # GET — no standalone page
    return redirect('index')


def forgot_password(request):
    """Sends a password-reset link if — and only if — the email matches a
    registered account."""
    if request.method == 'POST':
        email = request.POST.get('email', '').strip()

        from core.recaptcha import verify_recaptcha, CAPTCHA_ERROR
        if not verify_recaptcha(request):
            if _is_htmx(request):
                return render(request, 'includes/_forgot_password_form.html', {
                    'auth_error': CAPTCHA_ERROR,
                    'form_email': email,
                })
            messages.error(request, CAPTCHA_ERROR)
            return redirect('index')

        if ratelimit.hit('password_reset', request, email):
            if _is_htmx(request):
                return render(request, 'includes/_forgot_password_form.html', {
                    'auth_error': ratelimit.MESSAGE,
                    'form_email': email,
                })
            messages.error(request, ratelimit.MESSAGE)
            return redirect('index')

        user = User.objects.filter(email=email).first() if email else None

        if user is not None:
            from core.emails import send_password_reset_email
            send_password_reset_email(user, request)
            if _is_htmx(request):
                return render(request, 'includes/_forgot_password_form.html', {
                    'auth_success': "We've sent a password reset link.",
                })
            messages.success(request, "We've sent a password reset link.")
            return redirect('index')

        from core.validators import EMAIL_ERROR, is_valid_email
        error = 'Account does not exist.' if is_valid_email(email) else EMAIL_ERROR
        if _is_htmx(request):
            return render(request, 'includes/_forgot_password_form.html', {
                'auth_error': error,
                'form_email': email,
            })
        messages.error(request, error)
        return redirect('index')

    # GET — no standalone page
    return redirect('index')


def reset_password_confirm(request, uidb64, token):
    """Standalone page reached via the emailed reset link — lets the user set a new password."""
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_str
    from django.utils.http import urlsafe_base64_decode

    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (User.DoesNotExist, ValueError, TypeError, OverflowError):
        user = None

    token_valid = user is not None and default_token_generator.check_token(user, token)

    if not token_valid:
        return render(request, 'index/reset_password.html', {'token_valid': False})

    if request.method == 'POST':
        password  = request.POST.get('password', '')
        password2 = request.POST.get('password2', '')

        error = None
        if password != password2:
            error = 'Passwords do not match.'
        else:
            from core.validators import validate_strong_password
            password_errors = validate_strong_password(password)
            if password_errors:
                error = ' '.join(password_errors)

        if error:
            return render(request, 'index/reset_password.html', {
                'token_valid': True,
                'uidb64': uidb64,
                'token': token,
                'auth_error': error,
            })

        user.set_password(password)
        user.save(update_fields=['password'])
        from core.login_throttle import clear_failures
        clear_failures(user.email)  # a reset also lifts any wrong-password lockout
        messages.success(request, 'Your password has been reset — please sign in.')
        return redirect('index')

    return render(request, 'index/reset_password.html', {
        'token_valid': True,
        'uidb64': uidb64,
        'token': token,
    })


def logout(request):
    if not request.user.is_authenticated:
        return redirect('index')
    first_name = request.user.first_name
    auth_logout(request)
    messages.success(request, f'See you soon, {first_name}!')
    return redirect('index')


def dismiss_toast(request):
    """HTMX endpoint — returns empty content so the toast element is removed."""
    return HttpResponse('')


def verify_email(request, uidb64, token):
    """Confirms the signed link sent by send_welcome_email/send_verification_email."""
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_str
    from django.utils.http import urlsafe_base64_decode

    try:
        uid = force_str(urlsafe_base64_decode(uidb64))
        user = User.objects.get(pk=uid)
    except (User.DoesNotExist, ValueError, TypeError, OverflowError):
        user = None

    if user is not None and default_token_generator.check_token(user, token):
        profile, _ = Profile.objects.get_or_create(user=user)
        profile.email_verified = True
        profile.save(update_fields=['email_verified'])
        messages.success(request, 'Email verified — thanks!')
    else:
        messages.error(request, 'That verification link is invalid or has expired.')

    if request.user.is_authenticated:
        return redirect(_role_redirect(request.user))
    return redirect('index')


@login_required(login_url='/login/')
def resend_verification(request):
    """Client resends their own verification email."""
    if request.method != 'POST':                       # a plain link must not send email
        return redirect(_role_redirect(request.user))
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if profile.email_verified:
        messages.info(request, 'Your email is already verified.')
    elif ratelimit.hit('resend', request):
        messages.error(request, ratelimit.MESSAGE)
    else:
        from core.emails import send_verification_email
        send_verification_email(request.user, request)
        messages.success(request, 'Verification email sent — check your inbox.')
    return redirect(_role_redirect(request.user))
