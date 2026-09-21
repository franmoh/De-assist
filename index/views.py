from django.shortcuts import render, redirect
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import HttpResponse
from users.models import Profile
from booking.models import Package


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


def signup(request):
    if request.user.is_authenticated:
        return redirect('Profile')

    if request.method == 'POST':
        first_name  = request.POST.get('first_name', '').strip()
        last_name   = request.POST.get('last_name', '').strip()
        email       = request.POST.get('email', '').strip()
        password    = request.POST.get('password', '')
        password2   = request.POST.get('password2', '')

        # reCAPTCHA disabled for now:
        # from core.recaptcha import verify_recaptcha, CAPTCHA_ERROR
        # if not verify_recaptcha(request):
        #     error = CAPTCHA_ERROR
        error = None
        if not all([first_name, last_name, email, password, password2]):
            error = 'All fields are required.'
        elif password != password2:
            error = 'Passwords do not match.'
        else:
            from core.validators import validate_strong_password
            password_errors = validate_strong_password(password)
            if password_errors:
                error = ' '.join(password_errors)
            elif User.objects.filter(email=email).exists():
                error = 'An account with that email already exists.'

        if error:
            if _is_htmx(request):
                # Return the form partial with the error + pre-filled values
                return render(request, 'includes/_signup_form.html', {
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

    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email
    from core.login_throttle import locked_message

    email = request.POST.get('email', '').strip()

    def _stay(msg):
        return render(request, 'includes/_login_form.html', {'auth_error': msg, 'form_email': email})

    try:
        validate_email(email)
    except ValidationError:
        return _stay('Please enter a valid email address.')

    if not User.objects.filter(email__iexact=email).exists():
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

        # reCAPTCHA disabled for now:
        # from core.recaptcha import verify_recaptcha, CAPTCHA_ERROR
        # if not verify_recaptcha(request):
        #     if _is_htmx(request):
        #         return render(request, 'includes/_login_form.html', {
        #             'auth_error': CAPTCHA_ERROR,
        #             'form_email': email,
        #         })
        #     messages.error(request, CAPTCHA_ERROR)
        #     return redirect('index')

        from core.login_throttle import INVALID, clear_failures, locked_message, record_failure

        def _fail(msg):
            if _is_htmx(request):
                return render(request, 'includes/_login_password_form.html', {
                    'auth_error': msg,
                    'form_email': email,
                })
            messages.error(request, msg)
            return redirect('index')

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

            return _fail(record_failure(email) if email else INVALID)

    # GET — no standalone page
    return redirect('index')


def forgot_password(request):
    """Sends a password-reset link if — and only if — the email matches a
    registered account."""
    if request.method == 'POST':
        email = request.POST.get('email', '').strip()

        # reCAPTCHA disabled for now:
        # from core.recaptcha import verify_recaptcha, CAPTCHA_ERROR
        # if not verify_recaptcha(request):
        #     if _is_htmx(request):
        #         return render(request, 'includes/_forgot_password_form.html', {
        #             'auth_error': CAPTCHA_ERROR,
        #             'form_email': email,
        #         })
        #     messages.error(request, CAPTCHA_ERROR)
        #     return redirect('index')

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

        error = 'Account does not exist.'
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
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if profile.email_verified:
        messages.info(request, 'Your email is already verified.')
    else:
        from core.emails import send_verification_email
        send_verification_email(request.user, request)
        messages.success(request, 'Verification email sent — check your inbox.')
    return redirect(_role_redirect(request.user))
