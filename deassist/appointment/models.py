from django.db import models
from django.contrib.auth.models import User

from booking.models import Booking
from users.models import Agent


class Appointment(models.Model):
    appointment = models.ForeignKey(Booking, on_delete=models.CASCADE)
    agent = models.ForeignKey(Agent, on_delete=models.CASCADE)
    confirmed_by = models.ForeignKey(User, on_delete=models.CASCADE)
    confirmation_time = models.DateTimeField()
    appointment_status = models.CharField(max_length=20, default='Confirmed')
    appointment_completion_time = models.DateTimeField(blank=True, null=True)

    def __str__(self):
        return f"Appointment: {self.appointment.user.first_name} {self.appointment.user.last_name} - Agent: {self.agent.agent_id}"
    
class Appointment_History(models.Model):
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE)
    status = models.CharField(max_length=20)
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Appointment History: {self.appointment.appointment.user.first_name} {self.appointment.appointment.user.last_name} - Status: {self.status}"