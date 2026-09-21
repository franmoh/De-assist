from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib import messages

from .models import Inquiry

INQUIRY_LIMIT_PER_HOUR = 5


def _client_ip(request):
    # Behind a proxy REMOTE_ADDR is the proxy itself; the last X-Forwarded-For
    # entry is the one the proxy appended (earlier ones are client-supplied).
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if forwarded:
        return forwarded.split(',')[-1].strip()
    return request.META.get('REMOTE_ADDR', 'unknown')


def _rate_limited(request):
    key = f'inquiry-rate:{_client_ip(request)}'
    cache.add(key, 0, timeout=3600)
    try:
        return cache.incr(key) > INQUIRY_LIMIT_PER_HOUR
    except ValueError:
        return False


# ── Public: submit inquiry from home page ─────────────────────────────────────

def submit_inquiry(request):
    if request.method == 'POST':

        # Honeypot: real users never see or fill this field, bots usually do.
        # Pretend success so the bot gets no signal to adapt to.
        if request.POST.get('website', '').strip():
            messages.success(request, "Thanks for reaching out! We'll get back to you shortly.")
            return redirect('index')

        if _rate_limited(request):
            messages.error(request, 'Too many messages sent. Please try again later.')
            return redirect('index')

        # reCAPTCHA disabled for now:
        # from core.recaptcha import verify_recaptcha, CAPTCHA_ERROR
        # if not verify_recaptcha(request):
        #     messages.error(request, CAPTCHA_ERROR)
        #     return redirect('index')

        # Block staff, admins, and agents
        if request.user.is_authenticated:
            if request.user.is_staff or request.user.is_superuser:
                messages.error(request, 'Inquiries are for clients only.')
                return redirect('queue')
            try:
                _ = request.user.agent
                messages.error(request, 'Inquiries are for clients only.')
                return redirect('agent_dashboard')
            except Exception:
                pass

        first_name = request.POST.get('first_name', '').strip()
        last_name  = request.POST.get('last_name', '').strip()
        email      = request.POST.get('email', '').strip()
        subject    = request.POST.get('subject', 'other').strip()
        message    = request.POST.get('message', '').strip()

        if not all([first_name, last_name, email, message]):
            messages.error(request, 'Please fill in all required fields.')
            return redirect('index')

        if subject not in dict(Inquiry.SUBJECT_CHOICES):
            subject = 'other'

        inquiry = Inquiry(
            first_name=first_name,
            last_name=last_name,
            email=email,
            subject=subject,
            message=message,
            status='Open',
            user=request.user if request.user.is_authenticated else None,
        )
        from core.validators import is_valid_email
        try:
            if not is_valid_email(email):
                raise ValidationError('invalid email')
            inquiry.full_clean()
        except ValidationError:
            messages.error(request, 'Please check your details and try again.')
            return redirect('index')
        inquiry.save()
        from core.emails import send_inquiry_admin_notice
        send_inquiry_admin_notice(inquiry)
        messages.success(request, "Thanks for reaching out! We'll get back to you shortly.")
        return redirect('index')

    return redirect('index')


# ── Staff only ─────────────────────────────────────────────────────────────────

def staff_required(user):
    return user.is_authenticated and user.is_staff


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def inquiry_queue(request):
    open_inquiries    = Inquiry.objects.filter(status='Open')
    pending_inquiries = Inquiry.objects.filter(status='Pending')
    closed_inquiries  = Inquiry.objects.filter(status='Closed')

    context = {
        'open_inquiries':    open_inquiries,
        'pending_inquiries': pending_inquiries,
        'closed_inquiries':  closed_inquiries,
    }
    return render(request, 'inquiry/inquiry_queue.html', context)


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def update_inquiry(request, inquiry_id):
    """Update status and/or staff notes on an inquiry."""
    if request.method != 'POST':
        return redirect('inquiry_queue')

    inquiry     = get_object_or_404(Inquiry, id=inquiry_id)
    new_status  = request.POST.get('status', '').strip()
    staff_notes = request.POST.get('staff_notes', '').strip()

    if new_status in ['Open', 'Pending', 'Closed']:
        inquiry.status = new_status

    inquiry.staff_notes = staff_notes or inquiry.staff_notes
    inquiry.handled_by  = request.user
    inquiry.save()

    messages.success(request, f'Inquiry #{inquiry.id} updated to {inquiry.status}.')
    return redirect('inquiry_queue')
