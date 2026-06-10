from django.contrib import admin
from .models import Package, Location, Airport, Booking, Booking_History


@admin.register(Booking)
class BookingAdmin(admin.ModelAdmin):
    list_display  = ('id', 'user', 'selected_package', 'destination', 'booking_status', 'created_at')
    list_filter   = ('booking_status',)
    list_editable = ('booking_status',)
    ordering      = ('-created_at',)


@admin.register(Booking_History)
class BookingHistoryAdmin(admin.ModelAdmin):
    list_display = ('booking', 'status', 'timestamp')
    ordering     = ('-timestamp',)


admin.site.register(Package)
admin.site.register(Location)
admin.site.register(Airport)
