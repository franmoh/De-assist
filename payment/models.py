from django.db import models
from django.contrib.auth.models import User
from booking.models import Booking, Package


class Payment(models.Model):
    STATUS_CHOICES = [
        ('Pending',   'Pending'),
        ('Confirmed', 'Confirmed'),
        ('Disputed',  'Disputed'),
        ('Failed',    'Failed'),
        ('Refunded',  'Refunded'),
    ]

    DISPUTE_REASON_CHOICES = [
        ('incorrect_amount',   'Incorrect Amount'),
        ('address_disparity',  'Address Disparity'),
        ('other',              'Other'),
    ]

    REFUND_STATUS_CHOICES = [
        ('Not Applicable', 'Not Applicable'),
        ('Requested',      'Requested'),
        ('Processing',     'Processing'),
        ('Refunded',       'Refunded'),
        ('Denied',         'Denied'),
    ]

    booking        = models.OneToOneField(Booking, on_delete=models.CASCADE, related_name='payment')
    user           = models.ForeignKey(User, on_delete=models.CASCADE, related_name='payments')
    package        = models.ForeignKey(Package, on_delete=models.CASCADE)
    price          = models.DecimalField(max_digits=30, decimal_places=2)
    payment_status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='Pending')
    date_time      = models.DateTimeField(auto_now_add=True)
    confirmed_by   = models.ForeignKey(
        User, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='confirmed_payments'
    )
    confirmed_at           = models.DateTimeField(null=True, blank=True)
    user_confirmed_payment = models.BooleanField(default=False)
    proof_of_payment       = models.ImageField(upload_to='payment_proofs/', null=True, blank=True)
    refund_status          = models.CharField(max_length=20, choices=REFUND_STATUS_CHOICES, default='Not Applicable')
    refund_interac         = models.EmailField(max_length=255, blank=True)
    amount_received        = models.DecimalField(max_digits=30, decimal_places=2, null=True, blank=True)

    # Internal record only — deliberately not shown on the client's payment receipt email.
    invoice_number         = models.CharField(max_length=20, unique=True, null=True, blank=True, editable=False)

    # ── Dispute tracking ──
    dispute_reason  = models.CharField(max_length=20, choices=DISPUTE_REASON_CHOICES, blank=True)
    dispute_note    = models.TextField(blank=True)
    disputed_by     = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='disputed_payments',
    )
    disputed_at     = models.DateTimeField(null=True, blank=True)

    REVALIDATION_WINDOW_HOURS = 48

    @property
    def revalidation_deadline(self):
        if not self.disputed_at:
            return None
        from datetime import timedelta
        return self.disputed_at + timedelta(hours=self.REVALIDATION_WINDOW_HOURS)

    @property
    def revalidation_expired(self):
        if self.payment_status != 'Disputed' or not self.revalidation_deadline:
            return False
        from django.utils import timezone
        return timezone.now() >= self.revalidation_deadline

    @staticmethod
    def format_invoice_number(year, pk):
        return f"INV-{year}-{pk:05d}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        if not self.invoice_number:
            # Built from the row's own pk (only known after the first save), so it's
            # unique by construction with no counter to race on.
            self.invoice_number = self.format_invoice_number(self.date_time.year, self.pk)
            type(self).objects.filter(pk=self.pk).update(invoice_number=self.invoice_number)

    def __str__(self):
        return f"Payment #{self.id} — {self.user.get_full_name()} — {self.payment_status}"
