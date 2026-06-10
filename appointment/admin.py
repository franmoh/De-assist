from django.contrib import admin
from .models import Appointment, Appointment_History


@admin.register(Appointment)
class AppointmentAdmin(admin.ModelAdmin):
    list_display  = ('id', 'appointment', 'agent', 'appointment_status', 'confirmation_time')
    list_filter   = ('appointment_status',)
    list_editable = ('appointment_status',)
    ordering      = ('-confirmation_time',)


@admin.register(Appointment_History)
class AppointmentHistoryAdmin(admin.ModelAdmin):
    list_display = ('appointment', 'status', 'timestamp')
    ordering     = ('-timestamp',)
