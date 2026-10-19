from datetime import timedelta

from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.contrib import messages
from django.http import HttpResponse
from django.utils import timezone
from django.db.models import Q

from booking.models import Booking, Booking_History
from appointment.models import Appointment, Appointment_History, generate_secret_code
from payment.models import Payment
from users.models import Agent
from core.validators import is_genuine_image, is_safe_document, MAX_UPLOAD_SIZE, validate_strong_password


def staff_required(user):
    return user.is_authenticated and user.is_staff


def _agent_hard_blocked(agent):
    """
    Returns (blocked: bool, reason: str) for unrecoverable blocks only.
    Inactive user or non-active licence — these can never be overridden.
    """
    if not agent.user.is_active:
        return True, f"{agent.user.get_full_name()} is currently inactive."
    if agent.license_status.lower() != 'active':
        return True, (
            f"{agent.user.get_full_name()}'s licence is {agent.license_status} "
            f"and cannot be assigned."
        )
    return False, ''


def _conflicting_appointments(agent, pickup_dt, exclude_booking_id=None):
    """
    Active appointments for `agent` within 5 hours of pickup_dt.
    Shared by _agent_conflict_count (needs just the count) and _agent_eligible
    (needs the specific conflicting appointment, for its error message).
    """
    qs = Appointment.objects.filter(
        agent=agent,
        appointment_status__in=['Requested', 'Confirmed'],
    ).select_related('appointment')
    if exclude_booking_id:
        qs = qs.exclude(appointment_id=exclude_booking_id)
    return [
        appt for appt in qs
        if appt.appointment.pickup_date_n_time
        and abs((appt.appointment.pickup_date_n_time - pickup_dt).total_seconds()) < 5 * 3600
    ]


def _agent_conflict_count(agent, pickup_dt, exclude_booking_id=None):
    """Number of active appointments within 5 hours of pickup_dt. 0 = no conflict."""
    return len(_conflicting_appointments(agent, pickup_dt, exclude_booking_id))


def _agent_active_count(agent, exclude_booking_id=None):
    """Total active (Requested/Confirmed) appointments for an agent."""
    qs = Appointment.objects.filter(
        agent=agent,
        appointment_status__in=['Requested', 'Confirmed'],
    )
    if exclude_booking_id:
        qs = qs.exclude(appointment_id=exclude_booking_id)
    return qs.count()


def _best_agent(pickup_dt, preferred_agent, exclude_booking_id=None):
    """
    Returns (agent, note) where note is one of:
      ''                  — preferred agent is fully eligible, use them
      'auto_reassigned'   — preferred had a conflict; a better agent was found
      'conflict_allowed'  — no conflict-free alternative; preferred used anyway

    Hard blocks (inactive / bad licence) on the preferred agent are still raised
    as ValueError so the caller can show a hard error.
    """
    blocked, reason = _agent_hard_blocked(preferred_agent)
    if blocked:
        raise ValueError(reason)

    # Preferred agent has no 5-hour conflict → use them directly
    if _agent_conflict_count(preferred_agent, pickup_dt, exclude_booking_id) == 0:
        return preferred_agent, ''

    # Preferred agent has a conflict — search all other eligible agents
    candidates = (
        Agent.objects.select_related('user')
        .filter(user__is_active=True, license_status='Active')
        .exclude(id=preferred_agent.id)
    )

    best = None
    best_score = None  # (conflict_count, active_count) — lower is better

    for candidate in candidates:
        conflicts = _agent_conflict_count(candidate, pickup_dt, exclude_booking_id)
        active    = _agent_active_count(candidate, exclude_booking_id)
        score     = (conflicts, active)
        if best is None or score < best_score:
            best       = candidate
            best_score = score

    # Found a conflict-free alternative
    if best and best_score[0] == 0:
        return best, 'auto_reassigned'

    # Found an alternative with fewer conflicts — still prefer them
    if best and best_score < (_agent_conflict_count(preferred_agent, pickup_dt, exclude_booking_id),
                              _agent_active_count(preferred_agent, exclude_booking_id)):
        return best, 'auto_reassigned'

    # No better option — allow preferred agent despite conflict
    return preferred_agent, 'conflict_allowed'


def _agent_eligible(agent, pickup_dt, exclude_booking_id=None):
    """Used by approve_request / self_assign to check + explain a single agent's eligibility."""
    blocked, reason = _agent_hard_blocked(agent)
    if blocked:
        return False, reason
    conflicts = _conflicting_appointments(agent, pickup_dt, exclude_booking_id)
    if conflicts:
        existing_dt = conflicts[0].appointment.pickup_date_n_time
        return False, (
            f"{agent.user.get_full_name()} already has an appointment at "
            f"{existing_dt.strftime('%b %d, %Y %H:%M')} — "
            f"less than 5 hours from this booking."
        )
    return True, ''


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def queue_view(request):
    auto_cancel_expired_disputes()

    # Bookings queryset — exclude:
    #   • agent-confirmed bookings (those live in Appointments section)
    #   • completed bookings (those live in Booking History section)
    _bqs = Booking.objects.select_related(
        'user', 'selected_package', 'destination', 'pickup_airport'
    ).exclude(
        booking_status='Confirmed',
        appointment__agent_confirmed=True,
    ).exclude(
        booking_status='Completed',
    ).order_by('-created_at')

    # Appointments queryset — active only (exclude completed)
    _aqs = Appointment.objects.select_related(
        'appointment__user', 'appointment__selected_package',
        'appointment__destination', 'appointment__pickup_airport', 'agent'
    ).exclude(appointment_status='Completed').order_by('-confirmation_time')

    # ── Bookings by status (active only — no completed) ──────────────────────
    all_bookings       = _bqs
    pending_bookings   = _bqs.filter(booking_status='Pending')
    confirmed_bookings = _bqs.filter(booking_status='Confirmed')
    cancelled_bookings = _bqs.filter(booking_status='Cancelled')

    # ── Booking History (completed bookings) ──────────────────────────────────
    booking_history = Booking.objects.select_related(
        'user', 'selected_package', 'destination', 'pickup_airport'
    ).filter(booking_status='Completed').order_by('-created_at')

    # ── Appointments by status (active only) ─────────────────────────────────
    all_appointments        = _aqs
    requested_appointments  = _aqs.filter(appointment_status='Requested')
    confirmed_appointments  = _aqs.filter(appointment_status='Confirmed')
    cancelled_appointments  = _aqs.filter(appointment_status='Cancelled')

    # ── Appointment History (completed appointments) ──────────────────────────
    appointment_completed = Appointment.objects.select_related(
        'appointment__user', 'appointment__selected_package',
        'appointment__destination', 'appointment__pickup_airport', 'agent'
    ).filter(appointment_status='Completed').order_by('-appointment_completion_time')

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
    # Default tab: Requested (needs action) > Confirmed > All
    ap_default = 'requested' if requested_appointments.exists() else ('confirmed' if confirmed_appointments.exists() else 'all')

    context = {
        # sidebar
        'active_bookings':     active_bookings,
        'active_appointments': active_appointments,
        'appointment_history': appointment_history,
        'agents':              agents,
        # booking tabs (active only)
        'all_bookings':       all_bookings,
        'pending_bookings':   pending_bookings,
        'confirmed_bookings': confirmed_bookings,
        'cancelled_bookings': cancelled_bookings,
        # booking history (completed)
        'booking_history':    booking_history,
        # appointment tabs (active only)
        'all_appointments':        all_appointments,
        'requested_appointments':  requested_appointments,
        'confirmed_appointments':  confirmed_appointments,
        'cancelled_appointments':  cancelled_appointments,
        # appointment history (completed)
        'appointment_completed':  appointment_completed,
        # default tab selection
        'bk_default': bk_default,
        'ap_default': ap_default,
        # keep the Confirm Payment modal open + prefilled after a failed submission
        'reopen_payment': request.session.pop('reopen_payment', None),
        'payment_dispute_reasons': Payment.DISPUTE_REASON_CHOICES,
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
    raw_amount = request.POST.get('amount_received', '').strip()

    def _reopen_and_fail(error_msg):
        """Keep the Confirm Payment modal open with what staff already entered."""
        messages.error(request, error_msg)
        request.session['reopen_payment'] = {
            'booking_id':       booking.id,
            'amount_received':  raw_amount,
            'agent_id':         agent_id or '',
        }
        return redirect('queue')

    # Validate amount received
    if not raw_amount:
        return _reopen_and_fail('Please enter the amount received before confirming.')
    try:
        from decimal import Decimal, InvalidOperation
        amount_received = Decimal(raw_amount)
    except InvalidOperation:
        return _reopen_and_fail('Invalid amount entered.')

    expected = booking.total_price
    if amount_received != expected:
        return _reopen_and_fail(
            f'Amount mismatch: received ${amount_received} but the expected total is ${expected}. '
            f'Please verify before confirming.'
        )

    # Update payment record
    try:
        payment = booking.payment
        payment.payment_status  = 'Confirmed'
        payment.confirmed_by    = request.user
        payment.confirmed_at    = timezone.now()
        payment.amount_received = amount_received
        payment.save()
    except Payment.DoesNotExist:
        return _reopen_and_fail('No payment record found for this booking.')

    # Assign agent on the appointment if booking is already confirmed,
    # or store it on the booking instance so the signal can pick it up
    if agent_id:
        preferred = get_object_or_404(Agent, id=agent_id)
        try:
            agent, note = _best_agent(booking.pickup_date_n_time, preferred)
        except ValueError as e:
            return _reopen_and_fail(str(e))

        if note == 'auto_reassigned':
            messages.warning(
                request,
                f'{preferred.user.get_full_name()} had a scheduling conflict — '
                f'automatically reassigned to {agent.user.get_full_name()}.'
            )
        elif note == 'conflict_allowed':
            messages.info(
                request,
                f'No conflict-free agent available — {agent.user.get_full_name()} '
                f'assigned with overlapping schedule.'
            )

        appt = Appointment.objects.filter(appointment=booking).first()
        if appt:
            appt.agent = agent
            appt.save()
        else:
            booking._pre_confirmed_agent = agent

    # Confirm the booking — triggers signal → creates Appointment + Appointment_History
    if booking.booking_status == 'Pending':
        booking.booking_status = 'Confirmed'
        booking._changed_by = request.user
        booking.save()

    # Email client confirmation; email agent their assignment
    from core.emails import send_payment_confirmed, send_agent_assigned
    assigned_agent = agent if agent_id else None
    send_payment_confirmed(booking, request, agent=assigned_agent)
    if assigned_agent:
        appt_obj = Appointment.objects.filter(appointment=booking).first()
        if appt_obj:
            send_agent_assigned(appt_obj)

    request.session.pop('reopen_payment', None)
    messages.success(request, f'Payment confirmed and booking #{booking.id} is now Confirmed.')
    return redirect('queue')


DISPUTE_REASON_LABELS = dict(Payment.DISPUTE_REASON_CHOICES)


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def dispute_payment(request, booking_id):
    """Staff rejects a submitted payment proof, giving the client 48h to revalidate
    before the booking is automatically cancelled."""
    if request.method != 'POST':
        return redirect('queue')

    booking = get_object_or_404(Booking, id=booking_id)
    reason = request.POST.get('dispute_reason', '').strip()
    note = request.POST.get('dispute_note', '').strip()

    if reason not in DISPUTE_REASON_LABELS:
        messages.error(request, 'Please select a valid dispute reason.')
        return redirect('queue')
    if reason == 'other' and not note:
        messages.error(request, 'Please provide a note explaining the issue for "Other".')
        return redirect('queue')

    try:
        payment = booking.payment
    except Payment.DoesNotExist:
        messages.error(request, 'No payment record found for this booking.')
        return redirect('queue')

    payment.payment_status         = 'Disputed'
    payment.dispute_reason         = reason
    payment.dispute_note           = note
    payment.disputed_by            = request.user
    payment.disputed_at            = timezone.now()
    payment.user_confirmed_payment = False  # client must re-submit proof
    payment.save()

    Booking_History.objects.create(
        booking=booking,
        status='Payment Disputed',
        changed_by=request.user,
        field_name='Payment',
        old_value='Awaiting review',
        new_value=f'Disputed — {DISPUTE_REASON_LABELS[reason]}',
    )

    from core.emails import send_payment_disputed
    send_payment_disputed(payment)

    messages.success(
        request,
        f'Payment disputed for booking #{booking.booking_number}. '
        f'Client has until {payment.revalidation_deadline.strftime("%b %d, %Y %H:%M")} to revalidate.'
    )
    return redirect('queue')


def auto_cancel_expired_disputes():
    """
    Cancels any booking whose payment dispute went unresolved past the 48-hour
    window. No background task runner exists in this project, so this is a lazy
    sweep — call it near the top of any view staff/clients hit regularly
    (queue, profile) rather than relying on an exact-time cron trigger.
    """
    from core.emails import send_booking_auto_cancelled

    expired = Payment.objects.filter(
        payment_status='Disputed',
        user_confirmed_payment=False,
    ).select_related('booking')

    for payment in expired:
        if not payment.revalidation_expired:
            continue
        booking = payment.booking
        if booking.booking_status == 'Cancelled':
            continue

        # Booking.post_save signal logs the Pending → Cancelled transition to
        # Booking_History automatically — no manual entry needed here (same
        # pattern as the client-initiated cancel_booking view).
        booking.booking_status = 'Cancelled'
        booking.save()

        payment.payment_status = 'Failed'
        payment.save(update_fields=['payment_status'])

        send_booking_auto_cancelled(booking)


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

    preferred = get_object_or_404(Agent, id=agent_id)
    try:
        agent, note = _best_agent(booking.pickup_date_n_time, preferred, exclude_booking_id=booking.id)
    except ValueError as e:
        messages.error(request, str(e))
        return redirect('queue')

    appt = Appointment.objects.filter(appointment=booking).first()

    from core.emails import send_agent_assigned
    if appt:
        appt.agent = agent
        appt.secret_code = generate_secret_code()
        appt.save()
        Appointment_History.objects.create(appointment=appt, status='Agent Reassigned', performed_by=request.user, agent=agent)
        send_agent_assigned(appt)
        if note == 'auto_reassigned':
            messages.warning(
                request,
                f'{preferred.user.get_full_name()} had a conflict — automatically reassigned to {agent.user.get_full_name()}.'
            )
        elif note == 'conflict_allowed':
            messages.info(
                request,
                f'No conflict-free agent available — {agent.user.get_full_name()} assigned with overlapping schedule.'
            )
        else:
            messages.success(request, f'Agent updated to {agent.user.get_full_name()}.')
    else:
        appt = Appointment.objects.create(
            appointment=booking,
            agent=agent,
            confirmed_by=request.user,
            confirmation_time=timezone.now(),
            appointment_status='Confirmed',
            secret_code=generate_secret_code(),
        )
        Appointment_History.objects.create(appointment=appt, status='Confirmed', performed_by=request.user, agent=agent)
        send_agent_assigned(appt)
        if note == 'auto_reassigned':
            messages.warning(
                request,
                f'{preferred.user.get_full_name()} had a conflict — automatically assigned to {agent.user.get_full_name()} instead.'
            )
        elif note == 'conflict_allowed':
            messages.info(
                request,
                f'No conflict-free agent available — {agent.user.get_full_name()} assigned with overlapping schedule.'
            )
        else:
            messages.success(request, f'Appointment created and assigned to {agent.user.get_full_name()}.')

    return redirect('queue')


@login_required(login_url='/login/')
def self_assign(request, booking_id):
    """Agent requests a confirmed booking. Creates a 'Requested' appointment
    that staff must approve before the agent is officially assigned."""
    if request.method != 'POST':
        return redirect('agent_dashboard')

    try:
        agent = request.user.agent
    except Exception:
        messages.error(request, 'Access denied. Agent account required.')
        return redirect('index')

    booking = get_object_or_404(Booking, id=booking_id, booking_status='Confirmed')

    # Guard: booking already has an appointment (confirmed or pending request)
    if Appointment.objects.filter(appointment=booking).exists():
        messages.error(request, 'This booking already has a pending request or assigned agent.')
        return redirect('agent_dashboard')

    # Guard: agent eligibility (licence, user status, 5-hour gap)
    ok, err = _agent_eligible(agent, booking.pickup_date_n_time)
    if not ok:
        messages.error(request, err)
        return redirect('agent_dashboard')

    # Create a 'Requested' appointment — no secret code until staff approves
    appointment = Appointment.objects.create(
        appointment=booking,
        agent=agent,
        confirmed_by=request.user,
        confirmation_time=timezone.now(),
        appointment_status='Requested',
    )
    Appointment_History.objects.create(
        appointment=appointment,
        status='Requested',
        performed_by=request.user,
        agent=agent,
    )

    messages.success(request, f'Request submitted for booking #{booking.booking_number}. Awaiting staff approval.')
    return redirect('agent_dashboard')


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def approve_request(request, appt_id):
    """Staff approves an agent's booking request → appointment becomes Confirmed."""
    if request.method != 'POST':
        return redirect('queue')

    appt = get_object_or_404(Appointment, id=appt_id, appointment_status='Requested')

    # Re-validate at approval time (booking time may have changed since request)
    ok, err = _agent_eligible(
        appt.agent,
        appt.appointment.pickup_date_n_time,
        exclude_booking_id=appt.appointment_id,
    )
    if not ok:
        messages.error(request, f'Cannot approve: {err}')
        return redirect('queue')

    appt.appointment_status = 'Confirmed'
    appt.confirmed_by       = request.user
    appt.confirmation_time  = timezone.now()
    appt.secret_code        = generate_secret_code()
    appt.save()

    Appointment_History.objects.create(
        appointment=appt,
        status='Approved',
        performed_by=request.user,
        agent=appt.agent,
    )
    Booking_History.objects.create(
        booking=appt.appointment,
        status='Agent Confirmed',
        changed_by=request.user,
        field_name='Agent',
        new_value=appt.agent.user.get_full_name(),
    )

    messages.success(request, f'Request approved — {appt.agent.user.get_full_name()} assigned to booking #{appt.appointment.booking_number}.')
    return redirect('queue')


@login_required(login_url='/login/')
def confirm_assignment(request, appt_id):
    """Agent confirms they accept an appointment assigned to them."""
    if request.method != 'POST':
        return redirect('agent_dashboard')

    appt = get_object_or_404(Appointment, id=appt_id)

    # Only the assigned agent may confirm
    try:
        if request.user.agent != appt.agent:
            messages.error(request, 'You can only confirm your own appointments.')
            return redirect('agent_dashboard')
    except Exception:
        messages.error(request, 'Access denied.')
        return redirect('index')

    if appt.agent_confirmed:
        messages.info(request, 'You have already confirmed this assignment.')
        return redirect('agent_dashboard')

    appt.agent_confirmed      = True
    appt.agent_confirmed_time = timezone.now()
    appt.save()

    booking = appt.appointment
    Booking_History.objects.create(
        booking=booking,
        status='Agent Confirmed',
        changed_by=request.user,
        field_name='Agent',
        new_value=appt.agent.user.get_full_name(),
    )
    Appointment_History.objects.create(
        appointment=appt,
        status='Agent Confirmed',
        performed_by=request.user,
        agent=appt.agent,
    )

    messages.success(request, f'Assignment confirmed for booking #{booking.booking_number}.')
    return redirect('agent_dashboard')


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

    entered_code = request.POST.get('secret_code', '').strip().upper().replace('-', '')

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
    booking._changed_by = request.user
    booking.save()

    Appointment_History.objects.create(
        appointment=appt,
        status='Completed',
        performed_by=request.user,
        agent=appt.agent,
    )

    messages.success(request, f'Pickup confirmed! Appointment for {booking.user.get_full_name()} marked as Completed.')
    return redirect('agent_dashboard')


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def queue_search(request):
    """HTMX: live search bookings and appointments by booking ref or client name."""
    query = request.GET.get('q', '').strip()
    bookings = []
    appointments = []

    if query:
        name_parts = query.split()
        name_q = Q()
        for part in name_parts:
            name_q |= Q(user__first_name__icontains=part) | Q(user__last_name__icontains=part)

        bookings = Booking.objects.select_related(
            'user', 'selected_package', 'destination', 'pickup_airport'
        ).filter(
            Q(booking_number__icontains=query) | name_q
        ).order_by('-created_at')[:20]

        appt_name_q = Q()
        for part in name_parts:
            appt_name_q |= (
                Q(appointment__user__first_name__icontains=part) |
                Q(appointment__user__last_name__icontains=part)
            )

        appointments = Appointment.objects.select_related(
            'appointment__user', 'appointment__selected_package',
            'appointment__destination', 'appointment__pickup_airport', 'agent__user'
        ).filter(
            Q(appointment__booking_number__icontains=query) | appt_name_q
        ).order_by('-confirmation_time')[:20]

    total = len(bookings) + len(appointments)
    return render(request, 'booking_queue/_search_results.html', {
        'query': query,
        'bookings': bookings,
        'appointments': appointments,
        'total': total,
    })


@login_required(login_url='/login/')
def client_profile_card(request, user_id):
    """HTMX: return client profile modal partial for staff and agents.

    Staff/superusers see any client. Agents may only see a client who is either
    (a) tied to one of the agent's own appointments, or (b) the client on a
    Confirmed booking still sitting unassigned in the shared "available bookings"
    pool — since any agent can already see and claim that booking. This blocks an
    agent from paging through arbitrary user_ids to pull other clients' PII.
    """
    from django.contrib.auth.models import User
    from users.models import Profile

    if request.user.is_staff or request.user.is_superuser:
        pass
    elif hasattr(request.user, 'agent'):
        agent = request.user.agent
        has_own_appointment = Appointment.objects.filter(
            agent=agent, appointment__user_id=user_id,
        ).exists()
        assigned_booking_ids = Appointment.objects.values_list('appointment_id', flat=True)
        is_in_available_pool = Booking.objects.filter(
            user_id=user_id, booking_status='Confirmed',
        ).exclude(id__in=assigned_booking_ids).exists()
        if not (has_own_appointment or is_in_available_pool):
            return HttpResponse('', status=403)
    else:
        return HttpResponse('', status=403)

    client = get_object_or_404(User, id=user_id)
    profile, _ = Profile.objects.get_or_create(user=client)
    return render(request, 'booking_queue/_client_profile_card.html', {
        'client': client,
        'profile': profile,
    })


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def agent_card(request, agent_id):
    """HTMX: return agent info modal partial."""
    agent = get_object_or_404(Agent, id=agent_id)
    current_appointments = Appointment.objects.select_related(
        'appointment__user', 'appointment__selected_package',
        'appointment__destination', 'appointment__pickup_airport',
    ).filter(
        agent=agent,
        appointment_status__in=['Requested', 'Confirmed'],
    ).order_by('-confirmation_time')

    return render(request, 'booking_queue/_agent_card.html', {
        'agent': agent,
        'current_appointments': current_appointments,
    })


@login_required(login_url='/login/')
def client_agent_card(request, agent_id):
    """HTMX: simplified agent card for clients — only when they have an active appointment with this agent."""
    agent = get_object_or_404(Agent, id=agent_id)
    has_access = Appointment.objects.filter(
        agent=agent,
        appointment__user=request.user,
        appointment_status__in=['Requested', 'Confirmed'],
    ).exists()
    if not has_access:
        return HttpResponse('', status=403)
    from users.models import Profile
    agent_profile, _ = Profile.objects.get_or_create(user=agent.user)
    return render(request, 'booking_queue/_client_agent_card.html', {
        'agent': agent,
        'agent_profile': agent_profile,
    })


@login_required(login_url='/login/')
@user_passes_test(staff_required, login_url='/login/')
def booking_change_log(request, booking_id):
    """HTMX: return the change trail modal for a booking (staff/admin only)."""
    booking = get_object_or_404(Booking, id=booking_id)
    raw_logs = Booking_History.objects.filter(
        booking=booking,
        status='Edited',
    ).exclude(field_name='').select_related('changed_by').order_by('timestamp')

    # Group rows by edit_session so one save = one entry
    from itertools import groupby
    grouped = []
    for session_id, rows in groupby(raw_logs, key=lambda l: l.edit_session):
        rows = list(rows)
        grouped.append({
            'timestamp': rows[0].timestamp,
            'changed_by': rows[0].changed_by,
            'fields': rows,
        })
    grouped.reverse()  # most recent first

    return render(request, 'booking_queue/_booking_change_log.html', {
        'booking': booking,
        'edits': grouped,
    })


def admin_required(user):
    return user.is_authenticated and user.is_superuser


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def earnings_view(request):
    from decimal import Decimal
    from datetime import timedelta
    from django.utils import timezone
    from appointment.models import Appointment

    PERIOD_DAYS = {'daily': 1, 'weekly': 7, 'biweekly': 14, 'monthly': 30, 'yearly': 365}
    period = request.GET.get('period', 'biweekly')
    if period not in PERIOD_DAYS:
        period = 'biweekly'
    since = timezone.now() - timedelta(days=PERIOD_DAYS[period])

    completed = Booking.objects.filter(
        booking_status='Completed',
        appointment__appointment_completion_time__gte=since,
    ).select_related(
        'user', 'selected_package', 'destination', 'pickup_airport',
    ).prefetch_related(
        'appointment_set__agent__user',
    ).order_by('-created_at')

    rows = []
    total_subtotal   = Decimal('0')
    total_hst        = Decimal('0')
    total_svc        = Decimal('0')
    total_revenue    = Decimal('0')
    total_agent_cut  = Decimal('0')
    total_company    = Decimal('0')

    for booking in completed:
        subtotal    = booking.subtotal
        hst         = booking.hst_amount
        svc         = booking.service_fee
        total       = booking.total_price
        agent_cut   = booking.agent_earnings
        company_cut = (total - agent_cut).quantize(Decimal('0.01'))
        appt        = booking.appointment_set.first()

        rows.append({
            'booking':      booking,
            'agent':        appt.agent if appt else None,
            'subtotal':     subtotal,
            'hst':          hst,
            'svc':          svc,
            'total':        total,
            'agent_cut':    agent_cut,
            'company_cut':  company_cut,
        })

        total_subtotal  += subtotal
        total_hst       += hst
        total_svc       += svc
        total_revenue   += total
        total_agent_cut += agent_cut
        total_company   += company_cut

    # ── Per-agent biweekly payout summary (always 14-day window) ────────────
    biweekly_since = timezone.now() - timedelta(days=14)
    all_agents = Agent.objects.select_related('user').filter(user__is_active=True).order_by('user__first_name')
    agent_payout_rows = []

    for agent in all_agents:
        agent_appts = Appointment.objects.filter(
            agent=agent,
            appointment_status='Completed',
            appointment_completion_time__gte=biweekly_since,
        ).select_related('appointment__selected_package')

        jobs = 0
        billed = Decimal('0')
        earned = Decimal('0')
        for appt in agent_appts:
            b = appt.appointment
            jobs  += 1
            billed += b.total_price
            earned += b.agent_earnings

        agent_payout_rows.append({
            'agent':  agent,
            'jobs':   jobs,
            'billed': billed,
            'earned': earned,
        })

    filter_periods = [
        ('daily', 'Daily'), ('weekly', 'Weekly'), ('biweekly', 'Bi-weekly'),
        ('monthly', 'Monthly'), ('yearly', 'Yearly'),
    ]
    context = {
        'rows':               rows,
        'total_subtotal':     total_subtotal,
        'total_hst':          total_hst,
        'total_svc':          total_svc,
        'total_revenue':      total_revenue,
        'total_agent_cut':    total_agent_cut,
        'total_company':      total_company,
        'period':             period,
        'filter_periods':     filter_periods,
        'agent_payout_rows':  agent_payout_rows,
    }
    return render(request, 'booking_queue/earnings.html', context)


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def manage_users_search(request):
    """HTMX: search clients, staff, and agents by name, email, or phone."""
    query = request.GET.get('q', '').strip()
    clients = staff_users = agents = []

    if query:
        parts = query.split()

        # Build a Q that matches: full "first last" combo, any individual part, or email
        name_q = Q(email__icontains=query)
        if len(parts) >= 2:
            # "David Myles" → first matches parts[0], last matches rest
            name_q |= Q(first_name__icontains=parts[0]) & Q(last_name__icontains=' '.join(parts[1:]))
        for part in parts:
            name_q |= Q(first_name__icontains=part) | Q(last_name__icontains=part)

        agent_q = Q(user__email__icontains=query) | Q(contact_number__icontains=query)
        if len(parts) >= 2:
            agent_q |= (
                Q(user__first_name__icontains=parts[0]) &
                Q(user__last_name__icontains=' '.join(parts[1:]))
            )
        for part in parts:
            agent_q |= Q(user__first_name__icontains=part) | Q(user__last_name__icontains=part)

        clients = User.objects.filter(
            name_q, is_staff=False, is_superuser=False, agent__isnull=True
        ).order_by('first_name')

        staff_users = User.objects.filter(
            name_q, is_staff=True, is_superuser=False
        ).order_by('first_name')

        agents = Agent.objects.select_related('user').filter(
            agent_q
        ).order_by('user__first_name')

    total = len(clients) + len(staff_users) + len(agents)
    return render(request, 'booking_queue/_manage_users_search_results.html', {
        'query': query,
        'clients': clients,
        'staff_users': staff_users,
        'agents': agents,
        'total': total,
    })


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def toggle_user_confirm(request, user_id):
    """HTMX: return confirmation modal partial for activating/deactivating a user."""
    target = get_object_or_404(User, id=user_id)
    return render(request, 'booking_queue/_toggle_confirm.html', {'target': target})


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def toggle_user_active(request, user_id):
    """Admin: activate or deactivate a user account."""
    if request.method != 'POST':
        return redirect('create_user')
    target = get_object_or_404(User, id=user_id)
    if target == request.user:
        messages.error(request, "You cannot deactivate your own account.")
        return redirect('create_user')
    target.is_active = not target.is_active
    target.save()
    state = 'activated' if target.is_active else 'deactivated'
    messages.success(request, f'{target.get_full_name()} has been {state}.')
    return redirect('create_user')


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def promote_to_staff_confirm(request, user_id):
    """HTMX: return the confirmation modal partial for promoting a client to staff."""
    target = get_object_or_404(User, id=user_id)
    return render(request, 'booking_queue/_promote_staff_confirm.html', {'target': target})


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def promote_to_staff(request, user_id):
    """Admin: promote an existing client to a staff account."""
    if request.method != 'POST':
        return redirect('create_user')
    target = get_object_or_404(User, id=user_id)
    if target.is_staff or target.is_superuser or hasattr(target, 'agent'):
        messages.error(request, f'{target.get_full_name()} is already staff or an agent.')
        return redirect('create_user')
    if not getattr(getattr(target, 'profile', None), 'email_verified', False):
        messages.error(request, f'{target.get_full_name()} must verify their email before being made staff.')
        return redirect('create_user')
    target.is_staff = True
    target.save()
    messages.success(request, f'{target.get_full_name()} has been made a staff member.')
    return redirect('create_user')


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def promote_to_agent_confirm(request, user_id):
    """HTMX: return the agent-details modal partial for promoting a client to an agent."""
    target = get_object_or_404(User, id=user_id)
    if not getattr(getattr(target, 'profile', None), 'email_verified', False):
        return HttpResponse(
            '<div style="position:fixed;inset:0;background:rgba(0,0,0,0.5);z-index:9000;'
            'display:flex;align-items:center;justify-content:center;padding:1rem;" '
            'onclick="this.remove()">'
            '<div style="background:#fff;border-radius:1.25rem;box-shadow:0 8px 40px rgba(0,0,0,0.18);'
            'width:100%;max-width:24rem;padding:2rem;text-align:center;">'
            f'<p style="font-size:0.9rem;color:#374151;margin:0;">'
            f'{target.get_full_name()} must verify their email before being made an agent.</p>'
            '</div></div>'
        )
    return render(request, 'booking_queue/_promote_agent_confirm.html', {'target': target})


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def promote_to_agent(request, user_id):
    """Admin: promote an existing client to an agent account, given the required licence details."""
    from users.models import Profile

    target = get_object_or_404(User, id=user_id)
    if request.method != 'POST':
        return redirect('create_user')

    if target.is_staff or target.is_superuser or hasattr(target, 'agent'):
        messages.error(request, f'{target.get_full_name()} is already staff or an agent.')
        return redirect('create_user')
    if not getattr(getattr(target, 'profile', None), 'email_verified', False):
        messages.error(request, f'{target.get_full_name()} must verify their email before being made an agent.')
        return redirect('create_user')

    agent_id                  = request.POST.get('agent_id', '').strip()
    agent_address              = request.POST.get('agent_address', '').strip()
    contact_number             = request.POST.get('contact_number', '').strip()
    emergency_contact_person   = request.POST.get('emergency_contact_person', '').strip()
    license_number             = request.POST.get('license_number', '').strip()
    license_type               = request.POST.get('license_type', '').strip()
    license_issuing_authority  = request.POST.get('license_issuing_authority', '').strip()
    license_issuing_date       = request.POST.get('license_issuing_date', '')
    license_expiry_date        = request.POST.get('license_expiry_date', '')
    license_status              = request.POST.get('license_status', '').strip()
    agent_photo                = request.FILES.get('agent_photo')
    license_document           = request.FILES.get('license_document')

    errors = []
    if not all([agent_id, agent_address, contact_number, emergency_contact_person,
                license_number, license_type, license_issuing_authority,
                license_issuing_date, license_expiry_date, license_status]):
        errors.append('All agent and licence fields are required.')
    if not errors and Agent.objects.filter(agent_id=agent_id).exists():
        errors.append(f'Agent ID "{agent_id}" is already in use.')
    if not errors and Agent.objects.filter(license_number=license_number).exists():
        errors.append(f'Licence number "{license_number}" is already in use.')
    if not errors and agent_photo:
        if agent_photo.size > MAX_UPLOAD_SIZE:
            errors.append('Agent photo is too large (max 8 MB).')
        elif not is_genuine_image(agent_photo):
            errors.append('Agent photo must be a valid image file (JPG, PNG, etc.).')
    if not errors and license_document:
        if license_document.size > MAX_UPLOAD_SIZE:
            errors.append('Licence document is too large (max 8 MB).')
        elif not is_safe_document(license_document):
            errors.append('Licence document must be a PDF, JPG, or PNG file.')

    if errors:
        for err in errors:
            messages.error(request, err)
        return redirect('create_user')

    agent_kwargs = dict(
        user=target,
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
    Profile.objects.get_or_create(user=target)

    messages.success(request, f'{target.get_full_name()} has been made an agent ({agent_id}).')
    return redirect('create_user')


@login_required(login_url='/login/')
@user_passes_test(admin_required, login_url='/login/')
def create_user(request):
    """Admin-only: create a Client, Staff, or Agent account."""
    from users.models import Profile

    if request.method == 'GET':
        from users.models import Profile
        clients = User.objects.filter(
            is_staff=False, is_superuser=False, agent__isnull=True
        ).select_related('profile').order_by('first_name')
        staff_users = User.objects.filter(is_staff=True, is_superuser=False).order_by('first_name')
        agents = Agent.objects.select_related('user').order_by('user__first_name')
        return render(request, 'booking_queue/create_user.html', {
            'clients': clients,
            'staff_users': staff_users,
            'agents': agents,
        })

    user_type  = request.POST.get('user_type', 'client')   # client | staff | agent
    first_name = request.POST.get('first_name', '').strip()
    last_name  = request.POST.get('last_name', '').strip()
    email      = request.POST.get('email', '').strip()
    password   = request.POST.get('password', '')

    errors = []

    # ── Common validation ──
    if not all([first_name, last_name, email, password]):
        errors.append('First name, last name, email and password are required.')
    if not errors:
        errors.extend(validate_strong_password(password))
    if not errors and User.objects.filter(email=email).exists():
        errors.append(f'A user with email "{email}" already exists.')

    # ── Agent-specific validation ──
    agent_id = agent_address = contact_number = emergency_contact_person = ''
    license_number = license_type = license_issuing_authority = ''
    license_issuing_date = license_expiry_date = license_status = ''
    agent_photo = license_document = None

    if user_type == 'agent':
        agent_id                  = request.POST.get('agent_id', '').strip()
        agent_address             = request.POST.get('agent_address', '').strip()
        contact_number            = request.POST.get('contact_number', '').strip()
        emergency_contact_person  = request.POST.get('emergency_contact_person', '').strip()
        license_number            = request.POST.get('license_number', '').strip()
        license_type              = request.POST.get('license_type', '').strip()
        license_issuing_authority = request.POST.get('license_issuing_authority', '').strip()
        license_issuing_date      = request.POST.get('license_issuing_date', '')
        license_expiry_date       = request.POST.get('license_expiry_date', '')
        license_status            = request.POST.get('license_status', '').strip()
        agent_photo               = request.FILES.get('agent_photo')
        license_document          = request.FILES.get('license_document')

        if not errors and not all([agent_id, agent_address, contact_number,
                                   emergency_contact_person, license_number,
                                   license_type, license_issuing_authority,
                                   license_issuing_date, license_expiry_date,
                                   license_status]):
            errors.append('All agent and licence fields are required.')
        if not errors and Agent.objects.filter(agent_id=agent_id).exists():
            errors.append(f'Agent ID "{agent_id}" is already in use.')
        if not errors and Agent.objects.filter(license_number=license_number).exists():
            errors.append(f'Licence number "{license_number}" is already in use.')
        if not errors and agent_photo:
            if agent_photo.size > MAX_UPLOAD_SIZE:
                errors.append('Agent photo is too large (max 8 MB).')
            elif not is_genuine_image(agent_photo):
                errors.append('Agent photo must be a valid image file (JPG, PNG, etc.).')
        if not errors and license_document:
            if license_document.size > MAX_UPLOAD_SIZE:
                errors.append('Licence document is too large (max 8 MB).')
            elif not is_safe_document(license_document):
                errors.append('Licence document must be a PDF, JPG, or PNG file.')

    if errors:
        for err in errors:
            messages.error(request, err)
        return redirect('create_user')

    # ── Create Django User ──
    user = User.objects.create_user(
        username=email, email=email, password=password,
        first_name=first_name, last_name=last_name,
    )

    if user_type == 'staff':
        user.is_staff = True
        user.save()
        Profile.objects.create(user=user)
        messages.success(request, f'Staff account for {first_name} {last_name} created successfully.')

    elif user_type == 'agent':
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
        Profile.objects.create(user=user)
        messages.success(request, f'Agent {first_name} {last_name} ({agent_id}) created successfully.')

    else:  # client
        Profile.objects.create(user=user)
        messages.success(request, f'Client account for {first_name} {last_name} created successfully.')

    from core.emails import send_verification_email
    send_verification_email(user, request)

    return redirect('create_user')
