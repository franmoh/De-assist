from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User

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
    selected_package = models.ForeignKey(Package, on_delete=models.CASCADE)
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    country_of_origin = models.CharField(max_length=100)
    destination = models.ForeignKey(Location, on_delete=models.CASCADE)
    pickup_airport = models.ForeignKey(Airport, on_delete=models.CASCADE)
    pickup_date_n_time = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    confirmation_status = models.BooleanField(default=False)
    confirmation_time = models.DateTimeField(blank=True, null=True)
    booking_status = models.CharField(max_length=10, blank=True, null=True, default='Pending')

    def __str__(self):
        return f"Booking: {self.user.first_name} {self.user.last_name} - {self.booking_status}"
    
class Booking_History(models.Model):
    booking = models.ForeignKey(Booking, on_delete=models.CASCADE)
    status = models.CharField(max_length=20)
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Booking History: {self.booking.user.first_name} {self.booking.user.last_name} - Status: {self.status}"
