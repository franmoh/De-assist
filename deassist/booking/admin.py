from django.contrib import admin
from .models import Booking_History, Package, Airport, Booking, Location

# Register your models here.
admin.site.register(Package)
admin.site.register(Airport)
admin.site.register(Booking)
admin.site.register(Location)
admin.site.register(Booking_History)
