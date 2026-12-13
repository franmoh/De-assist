from django.db import models
from django.utils import timezone
from django.contrib.auth.models import User
from decimal import Decimal, ROUND_CEILING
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

# Tax / fee percentages and the shortest real airport trip. The advertised "from" price
# on the package cards is derived from these (see Package.advertised_from), so changing a
# rate or fee here updates the cards automatically.
HST_PCT = Decimal('15')
SERVICE_FEE_PCT = Decimal('10')
# Minimum fare per package: the base fare (before HST and the service fee) is never below
# this, however short the trip. Higher tiers have a higher floor, in line with their per-km rate.
MIN_SUBTOTALS = {
    'essential': Decimal('20.00'),
    'luxury':    Decimal('22.00'),
    'premium':   Decimal('24.00'),
}


class Package(models.Model):
    TIER_CHOICES = [
        ('essential', 'Essential'),
        ('luxury',    'Luxury'),
        ('premium',   'Executive'),
    ]
    name              = models.CharField(max_length=50)
    tier              = models.CharField(max_length=20, choices=TIER_CHOICES, unique=True, default='essential')
    description       = models.TextField(blank=True)
    comp_limit        = models.PositiveSmallIntegerField(null=True, blank=True)  # None = unlimited
    includes_meal     = models.BooleanField(default=False)
    includes_city_tour= models.BooleanField(default=False)
    badge_label       = models.CharField(max_length=30, blank=True)   # e.g. "Most Popular"
    starts_from       = models.PositiveIntegerField(default=0)        # "Starts from $X"

    class Meta:
        ordering = ['id']

    def __str__(self):
        return self.name

    @property
    def advertised_from(self):
        """Whole-dollar "from" price: the minimum fare (a very short trip), which includes
        HST and the service fee. Longer trips cost more; meals and accommodation are extra."""
        total = self.min_subtotal * (1 + (HST_PCT + SERVICE_FEE_PCT) / 100)
        return int(total.to_integral_value(rounding=ROUND_CEILING))

    @property
    def min_subtotal(self):
        return MIN_SUBTOTALS.get(self.tier, MIN_SUBTOTALS['essential'])


class PackageFeature(models.Model):
    """An ordered bullet line shown on a package card (packages page + booking page)."""
    EMPHASIS_CHOICES = [
        ('',     'Normal'),
        ('comp', 'Complementary'),
        ('meal', 'Meal'),
        ('tour', 'City tour'),
    ]
    package  = models.ForeignKey(Package, related_name='features', on_delete=models.CASCADE)
    text     = models.CharField(max_length=150)
    emphasis = models.CharField(max_length=10, choices=EMPHASIS_CHOICES, blank=True, default='')
    order    = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'id']

    def __str__(self):
        return f'{self.package.tier}: {self.text}'


class Service(models.Model):
    CATEGORY_CHOICES = [
        ('main',           'Main Service'),
        ('complementary',  'Complementary'),
        ('free',           'Free'),
        ('meal',           'Meal'),
        ('accommodation',  'Accommodation'),
        ('city_tour',      'City Tour'),
        ('adhoc',          'Adhoc'),
        ('tbd',            'TBD'),
    ]
    name        = models.CharField(max_length=150)
    category    = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    description = models.TextField(blank=True)
    # Informational only (e.g. shown on meal menu cards) — services aren't billed
    # individually, pricing is purely distance-based on the booking itself.
    price       = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    # Optional sub-group label for the booking form (e.g. "Nigerian Menu" /
    # "Canadian Menu" for meal items) — lets the template header/group items
    # without hardcoding which names belong to which cuisine.
    menu_tag    = models.CharField(max_length=50, blank=True)
    is_active   = models.BooleanField(default=True)
    order       = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['order', 'name']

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
    luggage_small   = models.PositiveSmallIntegerField(default=0)   # under 7 kg
    luggage_medium  = models.PositiveSmallIntegerField(default=0)   # under 15 kg
    luggage_large   = models.PositiveSmallIntegerField(default=0)   # under 24 kg
    luggage_jumbo   = models.PositiveSmallIntegerField(default=0)   # over 23 kg
    dropoff_address    = models.CharField(max_length=255, blank=True)
    distance_km        = models.DecimalField(max_digits=8, decimal_places=1, null=True, blank=True)
    vehicle_override   = models.CharField(max_length=30, blank=True, null=True)
    selected_services  = models.ManyToManyField('Service', blank=True, related_name='bookings')
    accommodation_type = models.CharField(
        max_length=10, blank=True, default='none',
        choices=[('none', 'None'), ('short', 'Short-term'), ('long', 'Long-term')],
    )
    add_meal           = models.BooleanField(default=False)
    add_city_tour      = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    confirmation_status = models.BooleanField(default=False)
    confirmation_time = models.DateTimeField(blank=True, null=True)
    booking_status = models.CharField(max_length=10, blank=True, null=True, default='Pending')

    def save(self, *args, **kwargs):
        if not self.booking_number:
            self.booking_number = generate_booking_number()
        super().save(*args, **kwargs)

    @property
    def _auto_vehicle(self):
        pax = self.num_adults + self.num_children
        score = (self.luggage_small * 0.5 + self.luggage_medium * 1
                 + self.luggage_large * 1.5 + self.luggage_jumbo * 2.5)
        if pax <= 4 and score <= 1.5:
            return 'Sedan'
        if pax <= 4 and score <= 3.5:
            return 'Hatchback'
        if pax <= 5 and score <= 5:
            return 'SUV (5-seater)'
        if pax <= 7 and score <= 8:
            return 'SUV (7-seater)'
        return 'Van'

    @property
    def suggested_vehicle(self):
        return self.vehicle_override or self._auto_vehicle

    @property
    def vehicle_is_user_selected(self):
        return bool(self.vehicle_override) and self.vehicle_override != self._auto_vehicle

    @property
    def vehicle_surcharge(self):
        # Vehicle upgrade surcharges have been removed — cost is driven entirely
        # by distance × the package's per-km rate (see km_rate / subtotal).
        return Decimal('0')

    _KM_RATE = {
        'essential': Decimal('1.8'),
        'luxury':    Decimal('2.0'),
        'premium':   Decimal('2.2'),  # Executive
    }

    @property
    def km_rate(self):
        tier = getattr(self.selected_package, 'tier', None)
        return self._KM_RATE.get(tier, Decimal('1.8'))

    @property
    def subtotal(self):
        km = self.distance_km or Decimal('0')
        if not isinstance(km, Decimal):
            km = Decimal(str(km))
        if km <= 0:
            return Decimal('0.00')
        base = (km * self.km_rate).quantize(Decimal('0.01'))
        return max(base, self.min_subtotal)

    @property
    def min_subtotal(self):
        return self.selected_package.min_subtotal

    @property
    def minimum_fare_applied(self):
        km = self.distance_km or Decimal('0')
        return km > 0 and (Decimal(str(km)) * self.km_rate).quantize(Decimal('0.01')) < self.min_subtotal

    @property
    def hst_amount(self):
        return (self.subtotal * HST_PCT / 100).quantize(Decimal('0.01'))

    @property
    def service_fee(self):
        return (self.subtotal * SERVICE_FEE_PCT / 100).quantize(Decimal('0.01'))

    @property
    def food_cost(self):
        # Booking must already be saved (M2M needs a pk) — fine in practice since
        # this is only read after creation, never during the live form preview
        # (that side computes its own equivalent client-side — see booking.html).
        if not self.pk:
            return Decimal('0')
        total = Decimal('0')
        for svc in self.selected_services.filter(category='meal'):
            if svc.price:
                total += svc.price
        return total.quantize(Decimal('0.01'))

    @property
    def food_service_fee(self):
        return (self.food_cost * SERVICE_FEE_PCT / 100).quantize(Decimal('0.01'))

    @property
    def combined_service_fee(self):
        """service_fee + food_service_fee, shown as one "Service Fee" line."""
        return self.service_fee + self.food_service_fee

    def _services_in(self, category):
        if not self.pk:
            return Service.objects.none()
        return self.selected_services.filter(category=category)

    @property
    def meal_services(self):
        return self._services_in('meal')

    @property
    def accommodation_services(self):
        return self._services_in('accommodation')

    @property
    def city_tour_services(self):
        return self._services_in('city_tour')

    @property
    def complementary_services(self):
        return self._services_in('complementary')

    @property
    def total_price(self):
        return self.subtotal + self.hst_amount + self.service_fee + self.food_cost + self.food_service_fee

    @property
    def needs_car_seat(self):
        """Any infant on the booking means a car seat has to be provided."""
        return (self.num_infants or 0) > 0

    @property
    def agent_earnings(self):
        return (self.total_price * 35 / 100).quantize(Decimal('0.01'))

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
