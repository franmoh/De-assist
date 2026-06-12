from django.db.models.signals import pre_save, post_save
from django.dispatch import receiver
from django.utils import timezone

from .models import Booking, Booking_History


@receiver(pre_save, sender=Booking)
def booking_pre_save(sender, instance, **kwargs):
    """
    Before saving: detect status change, set confirmation fields if Confirmed.
    Stash the previous status on the instance for post_save to read.
    """
    if not instance.pk:
        instance._status_changed_from = None
        return

    try:
        previous = Booking.objects.get(pk=instance.pk)
    except Booking.DoesNotExist:
        instance._status_changed_from = None
        return

    if previous.booking_status != instance.booking_status:
        instance._status_changed_from = previous.booking_status
        if instance.booking_status == 'Confirmed':
            instance.confirmation_status = True
            instance.confirmation_time   = timezone.now()
    else:
        instance._status_changed_from = None


@receiver(post_save, sender=Booking)
def booking_post_save(sender, instance, created, **kwargs):
    """
    After saving:
    - On creation: create a Payment record (status=Pending).
    - On status change: log Booking_History.
    - On Confirmed: auto-create Appointment + Appointment_History.
    """
    # ── New booking: create a Payment record ──────────────────────────────
    if created:
        _create_payment(instance)
        return

    # ── Status changed ─────────────────────────────────────────────────────
    changed_from = getattr(instance, '_status_changed_from', None)
    if changed_from is None:
        return

    # Log new status in Booking_History
    Booking_History.objects.create(
        booking=instance,
        status=instance.booking_status,
        changed_by=getattr(instance, '_changed_by', None),
        field_name='Status',
        old_value=changed_from or '',
        new_value=instance.booking_status or '',
    )

    # Auto-create Appointment when booking becomes Confirmed
    if instance.booking_status == 'Confirmed':
        _create_appointment(instance)


def _create_payment(booking):
    """Create a Pending Payment linked to the new booking."""
    try:
        from payment.models import Payment
    except ImportError:
        return

    # Avoid duplicate if already exists (safety guard)
    if Payment.objects.filter(booking=booking).exists():
        return

    Payment.objects.create(
        booking=booking,
        user=booking.user,
        package=booking.selected_package,
        price=booking.selected_package.price,
        payment_status='Pending',
    )


def _create_appointment(booking):
    """
    Creates an Appointment and Appointment_History for a confirmed booking.
    Only runs when staff explicitly selected an agent at confirmation time.
    If no agent was chosen, the booking remains unassigned and appears in
    the agents' Available tab for self-assignment.
    """
    from appointment.models import Appointment, Appointment_History, generate_secret_code

    # Don't create a duplicate appointment
    if Appointment.objects.filter(appointment=booking).exists():
        return

    # Only create if staff explicitly selected an agent (stored on booking instance)
    agent = getattr(booking, '_pre_confirmed_agent', None)
    if agent is None:
        return  # No agent chosen — agents will self-assign from their dashboard

    appointment = Appointment.objects.create(
        appointment=booking,
        agent=agent,
        confirmed_by=booking.user,
        confirmation_time=timezone.now(),
        appointment_status='Confirmed',
        secret_code=generate_secret_code(),
    )
    Appointment_History.objects.create(
        appointment=appointment,
        status='Confirmed',
        agent=agent,
    )
