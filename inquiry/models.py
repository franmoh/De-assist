from django.core.validators import MaxLengthValidator
from django.db import models
from django.contrib.auth.models import User


class Inquiry(models.Model):
    STATUS_CHOICES = [
        ('Open',    'Open'),
        ('Pending', 'Pending'),
        ('Closed',  'Closed'),
    ]

    SUBJECT_CHOICES = [
        ('booking',   'New Booking Enquiry'),
        ('modify',    'Modify / Cancel Booking'),
        ('delay',     'Flight Delay'),
        ('other',     'Other'),
    ]

    first_name  = models.CharField(max_length=50)
    last_name   = models.CharField(max_length=50)
    email       = models.EmailField()
    subject     = models.CharField(max_length=20, choices=SUBJECT_CHOICES, default='other')
    message     = models.TextField(validators=[MaxLengthValidator(500)])
    status      = models.CharField(max_length=10, choices=STATUS_CHOICES, default='Open')
    created_at  = models.DateTimeField(auto_now_add=True)
    updated_at  = models.DateTimeField(auto_now=True)

    # Staff fields
    handled_by  = models.ForeignKey(
        User, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='handled_inquiries'
    )
    staff_notes = models.TextField(blank=True, null=True)

    # Optional: link to a registered user if they were logged in
    user = models.ForeignKey(
        User, on_delete=models.SET_NULL,
        null=True, blank=True,
        related_name='inquiries'
    )

    class Meta:
        ordering = ['-created_at']
        verbose_name_plural = 'Inquiries'

    def __str__(self):
        return f"Inquiry #{self.id} — {self.first_name} {self.last_name} [{self.status}]"
