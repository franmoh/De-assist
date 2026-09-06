from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q
from .models import Profile, ShortLink
from booking.models import Booking, Booking_History
from appointment.models import Appointment, Appointment_History
from core.validators import is_genuine_image, MAX_UPLOAD_SIZE


@login_required(login_url='/login/')
def Profile_view(request):
    from booking_queue.views import auto_cancel_expired_disputes
    auto_cancel_expired_disputes()

    profile, _ = Profile.objects.get_or_create(user=request.user)

    if request.method == 'POST':
        if 'profile_picture' in request.FILES:
            photo = request.FILES['profile_picture']
            if photo.size > MAX_UPLOAD_SIZE:
                messages.error(request, 'That photo is too large (max 8 MB).')
                return redirect('Profile')
            if not is_genuine_image(photo):
                messages.error(request, 'Please upload a valid image file (JPG, PNG, etc.).')
                return redirect('Profile')
            profile.profile_picture = photo

        profile.phone_number    = request.POST.get('phone_number', '').strip() or None
        profile.whatsapp_number = request.POST.get('whatsapp_number', '').strip() or None
        profile.country         = request.POST.get('country', '').strip() or None

        dob = request.POST.get('date_of_birth', '').strip()
        profile.date_of_birth = dob if dob else None

        profile.save()
        return redirect('Profile')

    # Current = Pending  +  Confirmed bookings where agent hasn't accepted yet
    # (including a Confirmed booking with no Appointment at all yet — not yet assigned).
    active_bookings = Booking.objects.filter(
        user=request.user
    ).filter(
        Q(booking_status='Pending') |
        Q(booking_status='Confirmed', appointment__isnull=True) |
        Q(booking_status='Confirmed', appointment__agent_confirmed=False)
    ).order_by('-created_at')

    # History = Confirmed (agent accepted)  +  Completed  +  Cancelled
    booking_history = Booking.objects.filter(
        user=request.user
    ).filter(
        Q(booking_status__in=['Completed', 'Cancelled']) |
        Q(booking_status='Confirmed', appointment__agent_confirmed=True)
    ).order_by('-created_at')

    active_appointments = Appointment.objects.filter(
        appointment__user=request.user
    ).exclude(appointment_status__in=['Completed', 'Cancelled']).order_by('-confirmation_time')

    appointment_history = Appointment.objects.filter(
        appointment__user=request.user,
        appointment_status='Completed'
    ).select_related(
        'appointment__selected_package', 'appointment__destination',
        'appointment__pickup_airport', 'agent__user'
    ).order_by('-appointment_completion_time')

    # User may book again only when no Pending or Confirmed booking exists
    can_book = not Booking.objects.filter(
        user=request.user,
        booking_status__in=['Pending', 'Confirmed']
    ).exists()

    context = {
        'profile': profile,
        'active_bookings': active_bookings,
        'booking_history': booking_history,
        'active_appointments': active_appointments,
        'appointment_history': appointment_history,
        'can_book': can_book,
    }
    return render(request, 'users/profile.html', context)


@login_required(login_url='/login/')
def upload_photo(request):
    """HTMX endpoint: receive a profile photo upload and return the avatar partial."""
    if request.method != 'POST':
        return redirect('Profile')

    profile, _ = Profile.objects.get_or_create(user=request.user)
    photo = request.FILES.get('profile_picture')

    if photo:
        if photo.size > MAX_UPLOAD_SIZE:
            messages.error(request, 'That photo is too large (max 8 MB).')
            return render(request, 'users/_avatar.html', {'profile': profile})
        if not is_genuine_image(photo):
            messages.error(request, 'Please upload a valid image file (JPG, PNG, etc.).')
            return render(request, 'users/_avatar.html', {'profile': profile})
        profile.profile_picture = photo
        profile.save()

    return render(request, 'users/_avatar.html', {'profile': profile})


def short_redirect(request, code):
    """Public: resolve a shortened link (e.g. the fallback link in the
    verification email) and redirect to its real target."""
    link = get_object_or_404(ShortLink, code=code)
    return redirect(link.target_url)
