from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User
import random
import string


def generate_booking_number():
    """Generate a unique 5-char booking number: 3 digits + 2 uppercase letters (shuffled)."""
    while True:
        chars = random.choices(string.digits, k=3) + random.choices(string.ascii_uppercase, k=2)
        random.shuffle(chars)
        number = ''.join(chars)
        if not Booking.objects.filter(booking_number=number).exists():
            return number

class Package(models.Model):
    name = models.CharField(max_length=50)
    description = models.TextField()
    price = models.DecimalField(max_digits=30, decimal_places=2, unique=False)

    def __str__(self):
        return self.name

class Location(models.Model):
    province_code = models.CharField(max_length=5, null=True, blank=True)
    province = models.CharField(max_length=30)
    city = models.CharField(max_length=50)
    
    def __str__(self):
        return f"{self.province} - {self.city}"

class Airport(models.Model):
    province_code = models.ForeignKey(Location, on_delete=models.CASCADE)
    airports_code = models.CharField(max_length=5, null=True, blank=True)
    airports_name = models.CharField(max_length=100, null=True, blank=True)

    def __str__(self):
        return f"{self.airports_name} ({self.airports_code})"

class Booking(models.Model):
    booking_number = models.CharField(max_length=5, unique=True, blank=True)
    selected_package = models.ForeignKey(Package, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    country_of_origin = models.CharField(max_length=100)
    destination = models.ForeignKey(Location, on_delete=models.CASCADE)
    pickup_airport = models.ForeignKey(Airport, on_delete=models.CASCADE)
    pickup_date_n_time = models.DateTimeField()
    num_adults      = models.PositiveSmallIntegerField(default=1)   # 18+
    num_children    = models.PositiveSmallIntegerField(default=0)   # 2–17
    num_infants     = models.PositiveSmallIntegerField(default=0)   # 0–2
    dropoff_address = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmation_status = models.BooleanField(default=False)
    confirmation_time = models.DateTimeField(blank=True, null=True)
    booking_status = models.CharField(max_length=10, blank=True, null=True, default='Pending')

    def save(self, *args, **kwargs):
        if not self.booking_number:
            self.booking_number = generate_booking_number()
        super().save(*args, **kwargs)

    @property
    def has_client_edits(self):
        return self.change_logs.filter(status='Edited').exclude(field_name='').exists()

    def __str__(self):
        return f"Booking: {self.user.first_name} {self.user.last_name} - {self.booking_status}"
    
class Booking_History(models.Model):
    booking        = models.ForeignKey(Booking, on_delete=models.CASCADE, related_name='change_logs')
    booking_number = models.CharField(max_length=5, blank=True)
    status         = models.CharField(max_length=20, blank=True)
    # Per-field change trail
    changed_by     = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='booking_changes')
    field_name     = models.CharField(max_length=100, blank=True)
    old_value      = models.TextField(blank=True)
    new_value      = models.TextField(blank=True)
    edit_session   = models.UUIDField(null=True, blank=True)
    timestamp      = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        if not self.booking_number and self.booking_id:
            self.booking_number = self.booking.booking_number
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Booking History: {self.booking.user.first_name} {self.booking.user.last_name} - Status: {self.status}"
