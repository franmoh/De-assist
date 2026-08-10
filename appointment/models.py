from django.db import models
from django.contrib.auth.models import User
import random
import string

from booking.models import Booking
from users.models import Agent


def generate_secret_code():
    """Generate a unique 6-char pickup code: 4 digits + 2 uppercase letters (shuffled)."""
    while True:
        chars = random.choices(string.digits, k=4) + random.choices(string.ascii_uppercase, k=2)
        random.shuffle(chars)
        code = ''.join(chars)
        if not Appointment.objects.filter(secret_code=code).exists():
            return code


class Appointment(models.Model):
    booking_number     = models.CharField(max_length=5, blank=True)
    secret_code        = models.CharField(max_length=6, blank=True)
    appointment        = models.ForeignKey(Booking, on_delete=models.CASCADE)
    agent              = models.ForeignKey(Agent, on_delete=models.CASCADE)
    confirmed_by       = models.ForeignKey(User, on_delete=models.CASCADE)
    confirmation_time  = models.DateTimeField()
    appointment_status = models.CharField(max_length=20, default='Confirmed')
    appointment_completion_time = models.DateTimeField(blank=True, null=True)
    agent_confirmed      = models.BooleanField(default=False)
    agent_confirmed_time = models.DateTimeField(blank=True, null=True)

    @property
    def display_code(self):
        """Return secret_code formatted as XXX-XXX for display."""
        if self.secret_code and len(self.secret_code) == 6:
            return f"{self.secret_code[:3]}-{self.secret_code[3:]}"
        return self.secret_code

    def save(self, *args, **kwargs):
        if not self.booking_number and self.appointment_id:
            self.booking_number = self.appointment.booking_number
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Appointment: {self.appointment.user.first_name} {self.appointment.user.last_name} - Agent: {self.agent.agent_id}"
    
class Appointment_History(models.Model):
    booking_number = models.CharField(max_length=5, blank=True)
    appointment    = models.ForeignKey(Appointment, on_delete=models.CASCADE)
    status         = models.CharField(max_length=20)
    timestamp      = models.DateTimeField(auto_now_add=True)
    performed_by   = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='appointment_history_actions')
    agent          = models.ForeignKey('users.Agent', on_delete=models.SET_NULL, null=True, blank=True, related_name='appointment_history_entries')

    def save(self, *args, **kwargs):
        if not self.booking_number and self.appointment_id:
            self.booking_number = self.appointment.booking_number
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Appointment History: {self.appointment.appointment.user.first_name} {self.appointment.appointment.user.last_name} - Status: {self.status}"