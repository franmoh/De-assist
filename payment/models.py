from django.db import models
from django.contrib.auth.models import User
from booking.models import Booking, Package


class Payment(models.Model):
    STATUS_CHOICES = [
        ('Pending',   'Pending'),
        ('Confirmed', 'Confirmed'),
        ('Failed',    'Failed'),
        ('Refunded',  'Refunded'),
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

    def __str__(self):
        return f"Payment #{self.id} — {self.user.get_full_name()} — {self.payment_status}"
