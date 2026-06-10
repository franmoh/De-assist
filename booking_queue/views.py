from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.contrib import messages
from django.utils import timezone

from booking.models import Booking, Booking_History
from appointment.models import Appointment, Appointment_History, generate_secret_code
from payment.models import Payment
from users.models import Agent


def staff_required(user):
    return user.is_authenticated and user.is_staff


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def queue_view(request):
    _bqs = Booking.objects.select_related(
        'user', 'selected_package', 'destination', 'pickup_airport'
    ).order_by('-created_at')

    _aqs = Appointment.objects.select_related(
        'appointment__user', 'appointment__selected_package',
        'appointment__destination', 'appointment__pickup_airport', 'agent'
    ).order_by('-confirmation_time')

    # ── Bookings by status ────────────────────────────────────────────────────
    all_bookings       = _bqs
    pending_bookings   = _bqs.filter(booking_status='Pending')
    confirmed_bookings = _bqs.filter(booking_status='Confirmed')
    cancelled_bookings = _bqs.filter(booking_status='Cancelled')
    completed_bookings = _bqs.filter(booking_status='Completed')

    # ── Appointments by status ────────────────────────────────────────────────
    all_appointments       = _aqs
    confirmed_appointments = _aqs.filter(appointment_status='Confirmed')
    completed_appointments = _aqs.filter(appointment_status='Completed')
    cancelled_appointments = _aqs.filter(appointment_status='Cancelled')

    # Keep for sidebar reassignment trail
    appointment_history = Appointment_History.objects.select_related(
        'appointment__appointment__user',
        'appointment__agent__user',
        'performed_by',
    ).order_by('-timestamp')

    # Keep for active_appointments count in sidebar overview
    active_bookings     = pending_bookings   # sidebar count label
    active_appointments = confirmed_appointments  # sidebar count label

    agents = Agent.objects.select_related('user').all()

    # Default tab: Pending if any exist, else All
    bk_default  = 'pending'   if pending_bookings.exists()   else 'all'
    # Default tab: Confirmed if any active appointments exist, else All
    ap_default  = 'confirmed' if confirmed_appointments.exists() else 'all'

    context = {
        # sidebar
        'active_bookings':     active_bookings,
        'active_appointments': active_appointments,
        'appointment_history': appointment_history,
        'agents':              agents,
        # booking tabs
        'all_bookings':       all_bookings,
        'pending_bookings':   pending_bookings,
        'confirmed_bookings': confirmed_bookings,
        'cancelled_bookings': cancelled_bookings,
        'completed_bookings': completed_bookings,
        # appointment tabs
        'all_appointments':       all_appointments,
        'confirmed_appointments': confirmed_appointments,
        'completed_appointments': completed_appointments,
        'cancelled_appointments': cancelled_appointments,
        # default tab selection
        'bk_default': bk_default,
        'ap_default': ap_default,
    }
    return render(request, 'booking_queue/queue.html', context)


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def confirm_payment(request, booking_id):
    """Staff confirms payment and optionally assigns an agent, then confirms the booking."""
    if request.method != 'POST':
        return redirect('queue')

    booking = get_object_or_404(Booking, id=booking_id)
    agent_id = request.POST.get('agent_id')

    # Update payment record
    try:
        payment = booking.payment
        payment.payment_status = 'Confirmed'
        payment.confirmed_by   = request.user
        payment.confirmed_at   = timezone.now()
        payment.save()
    except Payment.DoesNotExist:
        messages.error(request, 'No payment record found for this booking.')
        return redirect('queue')

    # Assign agent on the appointment if booking is already confirmed,
    # or store it so the signal can pick it up
    if agent_id:
        agent = get_object_or_404(Agent, id=agent_id)
        # If appointment already exists, update agent
        appt = Appointment.objects.filter(appointment=booking).first()
        if appt:
            appt.agent = agent
            appt.save()
        else:
            # Store for signal (will be used when booking status set to Confirmed)
            payment._assigned_agent = agent

    # Confirm the booking — triggers signal → creates Appointment + Appointment_History
    if booking.booking_status == 'Pending':
        booking.booking_status = 'Confirmed'
        booking.save()

    messages.success(request, f'Payment confirmed and booking #{booking.id} is now Confirmed.')
    return redirect('queue')


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def assign_agent(request, booking_id):
    """Assign or reassign agent to an existing appointment."""
    if request.method != 'POST':
        return redirect('queue')

    booking  = get_object_or_404(Booking, id=booking_id)
    agent_id = request.POST.get('agent_id')

    if not agent_id:
        messages.error(request, 'Please select an agent.')
        return redirect('queue')

    agent = get_object_or_404(Agent, id=agent_id)
    appt  = Appointment.objects.filter(appointment=booking).first()

    if appt:
        appt.agent = agent
        appt.secret_code = generate_secret_code()   # new code for new agent
        appt.save()
        Appointment_History.objects.create(appointment=appt, status='Agent Reassigned', performed_by=request.user, agent=agent)
        messages.success(request, f'Agent updated to {agent.user.get_full_name()}.')
    else:
        # No appointment yet (agent was unavailable at confirm time) — create it now
        appt = Appointment.objects.create(
            appointment=booking,
            agent=agent,
            confirmed_by=request.user,
            confirmation_time=timezone.now(),
            appointment_status='Confirmed',
        )
        Appointment_History.objects.create(appointment=appt, status='Confirmed', performed_by=request.user, agent=agent)
        messages.success(request, f'Appointment created and assigned to {agent.user.get_full_name()}.')

    return redirect('queue')


@login_required(login_url='/login/')
def complete_appointment(request, appt_id):
    """Agent submits the client's pickup code → validates and marks appointment Completed."""
    if request.method != 'POST':
        return redirect('agent_dashboard')

    appt = get_object_or_404(Appointment, id=appt_id)

    # Only the assigned agent may complete their own appointment
    try:
        if request.user.agent != appt.agent:
            messages.error(request, 'You can only complete your own appointments.')
            return redirect('agent_dashboard')
    except Exception:
        messages.error(request, 'Access denied.')
        return redirect('index')

    entered_code = request.POST.get('secret_code', '').strip().upper()

    if not entered_code:
        messages.error(request, 'Please enter the pickup code.')
        return redirect('agent_dashboard')

    if entered_code != appt.secret_code:
        messages.error(request, 'Incorrect pickup code. Please ask the client to verify.')
        return redirect('agent_dashboard')

    # Code matches — mark complete
    appt.appointment_status = 'Completed'
    appt.appointment_completion_time = timezone.now()
    appt.save()

    # Also update the booking status
    booking = appt.appointment
    booking.booking_status = 'Completed'
    booking.save()

    Appointment_History.objects.create(
        appointment=appt,
        status='Completed',
        performed_by=request.user,
        agent=appt.agent,
    )

    messages.success(request, f'Pickup confirmed! Appointment for {booking.user.get_full_name()} marked as Completed.')
    return redirect('agent_dashboard')


def admin_required(user):
    return user.is_authenticated and user.is_superuser


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def create_agent(request):
    """Admin-only: create a User account + Agent profile in one form submission."""
    if request.method == 'GET':
        return render(request, 'booking_queue/create_agent.html')

    # ── Account fields ──
    first_name = request.POST.get('first_name', '').strip()
    last_name  = request.POST.get('last_name', '').strip()
    email      = request.POST.get('email', '').strip()
    password   = request.POST.get('password', '')

    # ── Agent fields ──
    agent_id                   = request.POST.get('agent_id', '').strip()
    agent_address              = request.POST.get('agent_address', '').strip()
    contact_number             = request.POST.get('contact_number', '').strip()
    emergency_contact_person   = request.POST.get('emergency_contact_person', '').strip()
    license_number             = request.POST.get('license_number', '').strip()
    license_type               = request.POST.get('license_type', '').strip()
    license_issuing_authority  = request.POST.get('license_issuing_authority', '').strip()
    license_issuing_date       = request.POST.get('license_issuing_date', '')
    license_expiry_date        = request.POST.get('license_expiry_date', '')
    license_status             = request.POST.get('license_status', '').strip()
    agent_photo                = request.FILES.get('agent_photo')
    license_document           = request.FILES.get('license_document')

    # ── Validation ──
    errors = []
    if not all([first_name, last_name, email, password, agent_id, agent_address,
                contact_number, emergency_contact_person, license_number,
                license_type, license_issuing_authority, license_issuing_date,
                license_expiry_date, license_status]):
        errors.append('All required fields must be filled in.')

    if not errors and len(password) < 8:
        errors.append('Password must be at least 8 characters.')

    if not errors and User.objects.filter(email=email).exists():
        errors.append(f'A user with email "{email}" already exists.')

    if not errors and Agent.objects.filter(agent_id=agent_id).exists():
        errors.append(f'Agent ID "{agent_id}" is already in use.')

    if not errors and Agent.objects.filter(license_number=license_number).exists():
        errors.append(f'Licence number "{license_number}" is already in use.')

    if errors:
        for err in errors:
            messages.error(request, err)
        return redirect('create_agent')

    # ── Create User + Agent ──
    user = User.objects.create_user(
        username=email,
        email=email,
        password=password,
        first_name=first_name,
        last_name=last_name,
    )

    agent_kwargs = dict(
        user=user,
        agent_id=agent_id,
        agent_address=agent_address,
        contact_number=contact_number,
        emergency_contact_person=emergency_contact_person,
        license_number=license_number,
        license_type=license_type,
        license_issuing_authority=license_issuing_authority,
        license_issuing_date=license_issuing_date,
        license_expiry_date=license_expiry_date,
        license_status=license_status,
    )
    if agent_photo:
        agent_kwargs['agent_photo'] = agent_photo
    if license_document:
        agent_kwargs['license_document'] = license_document

    Agent.objects.create(**agent_kwargs)

    messages.success(request, f'Agent {first_name} {last_name} ({agent_id}) created successfully.')
    return redirect('create_agent')
