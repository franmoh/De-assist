from django.contrib import admin
from .models import Payment


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display  = ('id', 'user', 'package', 'price', 'payment_status', 'date_time', 'confirmed_by', 'confirmed_at')
    list_filter   = ('payment_status',)
    list_editable = ('payment_status',)
    ordering      = ('-date_time',)
    readonly_fields = ('date_time',)
